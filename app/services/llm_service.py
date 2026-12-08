"""Grounded answer generation: Gemini by default, or deterministic template fallback.

Provider choice (LLM_PROVIDER in .env): "gemini" (default) uses Gemini when its key is set;
otherwise answers use the deterministic fallback. "auto" can use Groq as a fallback, while
"groq" explicitly selects it. "none" forces deterministic answers (used by tests).

Guardrails applied to every LLM answer (falls back to the deterministic answer on failure):
  - an Arabic question must get an answer containing Arabic script;
  - an unverified (Wikidata) answer must not contain clock times or money amounts, and
    always ends with the "no verified hours/prices" notice;
  - tier "none" never calls the LLM (nothing to ground on).
"""
from __future__ import annotations

import logging
import json
import re
from typing import List, Optional, Tuple

import httpx

from app.core.config import get_settings
from app.schemas import AttractionDetailResponse, OpeningHourSchema, TicketPriceSchema
from app.services.query_parsing import ARABIC_RE
from app.services.rag_service import OPERATIONAL_NUMBERS_RE, RetrievalResult, RetrievedChunk

log = logging.getLogger("rehlaguide.llm")

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"

SYSTEM_PROMPT = """You are RehlaGuide, a bilingual (English/Arabic) assistant for tourism in Egypt.

LANGUAGE
- Reply ONLY in the language given in <user_language> ("en" = English, "ar" = Modern Standard Arabic).
  Attraction names may be given in both languages.

GROUNDING
- Use ONLY the information inside the context blocks. Never use outside knowledge for facts,
  numbers, opening hours, prices, dates or closures. If the context does not answer part of
  the question, say so plainly.
- Conversation history may resolve pronouns or preserve context, but it is not a source of
  facts. Re-check every factual claim against the current context blocks.
- Traveler preferences are user-provided preferences, not verified facts about attractions.
  Use them only to tailor which grounded places to mention.
- Be concise: short paragraphs or bullet points, no more than ~200 words unless listing several sites.

WHEN <data_tier_used> IS "verified"
- Take opening hours, ticket prices and open/closed status ONLY from <verified_operational_data>.
  Quote prices with their currency exactly as given; do not convert currencies.
- If an attraction's Status is CLOSED, say so first and give the closure reason.
- Use <verified_narrative_chunks> for history, highlights, visitor tips and accessibility.
- End with the source URL(s) and the last_verified_at date for the hours/prices you cited.

WHEN <data_tier_used> IS "unverified_fallback"
- Share only the historical / cultural / architectural information in
  <unverified_supplementary_chunks>.
- State clearly that this information comes from RehlaGuide's supplementary, unverified
  catalog (Wikidata) and that the site is not one of RehlaGuide's verified attractions.
- NEVER state, estimate or guess opening hours, visiting times, ticket prices or fees for
  these sites, even if asked directly. Explain that verified opening hours and ticket prices
  are not available for this site and that only historical context is available for
  unverified sites; suggest checking official sources before visiting.

WHEN <data_tier_used> IS "none"
- Politely say the attraction is not in the RehlaGuide knowledge base.
"""

DAYS_AR = {"Mon": "الاثنين", "Tue": "الثلاثاء", "Wed": "الأربعاء", "Thu": "الخميس",
           "Fri": "الجمعة", "Sat": "السبت", "Sun": "الأحد"}

UNVERIFIED_NOTICE = {
    "en": ("Note: verified opening hours and ticket prices are not available for this site. "
           "Only historical context is available for unverified sites, so please check official "
           "sources before visiting."),
    "ar": ("ملاحظة: مواعيد الزيارة وأسعار التذاكر المُتحقق منها غير متوفرة لهذا الموقع، "
           "وتتوفر المعلومات التاريخية فقط للمواقع غير المُتحقق منها، لذا يُرجى مراجعة المصادر "
           "الرسمية قبل الزيارة."),
}
# Phrases proving the notice is present in an LLM answer.
_NOTICE_MARKERS = {
    "en": re.compile(r"not available|unavailable|no verified|not verified", re.IGNORECASE),
    "ar": re.compile(r"غير متوفر|غير متاح|لا تتوفر|لا يتوفر"),
}
_LATIN_RE = re.compile(r"[A-Za-z]")
_OPENING_HOURS_QUESTION = re.compile(
    r"\b(when (does|do|is) .*open|what time .*open|opening hours|hours of .*|what are .* hours)\b|"
    r"متى .*?(يفتح|تفتح)|مواعيد (الزيارة|العمل)|ما مواعيد",
    re.IGNORECASE,
)


# --------------------------------------------------------------------------- public API
def resolve_provider() -> str:
    s = get_settings()
    if s.llm_provider == "none":
        return "deterministic"
    if s.llm_provider == "gemini":
        return "gemini" if s.gemini_api_key else "deterministic"
    if s.llm_provider == "groq":
        return "groq" if s.groq_api_key else "deterministic"
    if s.gemini_api_key:
        return "gemini"
    if s.groq_api_key:
        return "groq"
    return "deterministic"


def build_user_prompt(
    result: RetrievalResult,
    conversation_history: Optional[List[dict]] = None,
    traveler_profile: Optional[dict] = None,
) -> str:
    history_json = json.dumps(conversation_history or [], ensure_ascii=False)
    profile_json = json.dumps(traveler_profile or {}, ensure_ascii=False)
    return (
        f"<user_language>{result.language}</user_language>\n"
        f"<data_tier_used>{result.tier}</data_tier_used>\n\n"
        f"<conversation_history_json>{history_json}</conversation_history_json>\n"
        f"<traveler_preferences_json>{profile_json}</traveler_preferences_json>\n\n"
        f"{result.context_blocks()}\n\n"
        f"<question_json>{json.dumps(result.query, ensure_ascii=False)}</question_json>"
    )


def provider_chain() -> List[str]:
    """Providers to try in order. Gemini mode has no Groq fallback."""
    primary = resolve_provider()
    if primary == "deterministic":
        return []
    chain = [primary]
    s = get_settings()
    if s.llm_provider == "auto" and primary == "gemini" and s.groq_api_key:
        chain.append("groq")
    return chain


def generate_answer(
    result: RetrievalResult,
    conversation_history: Optional[List[dict]] = None,
    traveler_profile: Optional[dict] = None,
) -> Tuple[str, str]:
    """Returns (answer_text, provider_used)."""
    fallback = deterministic_answer(result)
    if result.tier == "none":
        return fallback, "deterministic"
    # For catalog discovery, the verified records are already the complete answer.
    # Returning them directly avoids a generated answer adding places or claims that
    # are not in the catalog.
    if result.tier == "verified" and result.match_method == "discovery":
        return fallback, "deterministic"
    if result.tier == "verified" and result.attractions and _OPENING_HOURS_QUESTION.search(result.query):
        return _opening_hours_answer(result), "deterministic"
    prompt = build_user_prompt(result, conversation_history, traveler_profile)
    for provider in provider_chain():
        try:
            text = _call_provider(provider, SYSTEM_PROMPT, prompt).strip()
        except Exception as exc:  # network, quota, overload, malformed response...
            log.warning("LLM provider %s failed (%s: %s)", provider, type(exc).__name__, exc)
            continue
        checked = apply_guardrails(text, result)
        if checked is not None:
            return checked, provider
        log.warning("LLM answer from %s failed guardrails", provider)
    return fallback, "deterministic"


def _opening_hours_answer(result: RetrievalResult) -> str:
    """Answer a direct opening-hours follow-up without repeating the full attraction card."""
    attraction = result.attractions[0]
    language = result.language
    name = attraction.name_en if language == "en" else attraction.name_ar
    hours = attraction.opening_hours
    if not hours:
        return (
            f"Verified opening hours for {name} are not available in the catalog."
            if language == "en" else f"مواعيد الزيارة المُتحقق منها لـ {name} غير متوفرة في قاعدة البيانات."
        )
    lines = [_hours_line(item, language) for item in hours[:6]]
    sources = list(dict.fromkeys(item.source_url for item in hours if item.source_url))
    verified = sorted({item.last_verified_at.isoformat() for item in hours if item.last_verified_at})
    if language == "en":
        answer = f"{name} opening hours: " + "; ".join(lines) + "."
        if not attraction.is_open:
            answer = f"{name} is currently closed. " + answer
        if attraction.closure_reason:
            answer += f" Closure reason: {attraction.closure_reason}."
        if sources:
            answer += f" Source: {', '.join(sources)}"
        if verified:
            answer += f" (last verified {verified[-1]})"
        return answer
    answer = f"مواعيد زيارة {name}: " + "؛ ".join(lines) + "."
    if not attraction.is_open:
        answer = f"{name} مغلق حاليًا. " + answer
    if attraction.closure_reason:
        answer += f" سبب الإغلاق: {attraction.closure_reason}."
    if sources:
        answer += f" المصدر: {'، '.join(sources)}"
    if verified:
        answer += f" (آخر تحقق: {verified[-1]})"
    return answer


def request_json_plan(system_prompt: str, user_prompt: str) -> Optional[str]:
    """Ask the configured provider for a JSON tool plan; return None for fallback routing."""
    for provider in provider_chain():
        try:
            return _call_provider_json(provider, system_prompt, user_prompt).strip()
        except Exception as exc:
            log.warning("LLM tool planner %s failed (%s: %s)", provider, type(exc).__name__, exc)
    return None


def apply_guardrails(text: str, result: RetrievalResult) -> Optional[str]:
    """Validated/patched answer, or None if it must be replaced by the deterministic one."""
    if not text:
        return None
    if result.language == "ar" and not ARABIC_RE.search(text):
        return None
    if result.language == "en" and not _LATIN_RE.search(text):
        return None
    if result.tier == "unverified_fallback":
        if OPERATIONAL_NUMBERS_RE.search(text):
            return None  # an hour or price leaked into an unverified answer
        if not _NOTICE_MARKERS[result.language].search(text):
            text = f"{text}\n\n{UNVERIFIED_NOTICE[result.language]}"
    return text


# --------------------------------------------------------------------------- providers
def _call_provider(provider: str, system: str, user: str) -> str:
    s = get_settings()
    with httpx.Client(timeout=s.llm_timeout_seconds) as client:
        if provider == "gemini":
            r = client.post(
                GEMINI_URL.format(model=s.gemini_model),
                headers={"x-goog-api-key": s.gemini_api_key or ""},
                json={
                    "systemInstruction": {"parts": [{"text": system}]},
                    "contents": [{"role": "user", "parts": [{"text": user}]}],
                    "generationConfig": {"temperature": s.llm_temperature},
                },
            )
            r.raise_for_status()
            parts = r.json()["candidates"][0]["content"]["parts"]
            return "".join(p.get("text", "") for p in parts)
        if provider == "groq":
            r = client.post(
                GROQ_URL,
                headers={"Authorization": f"Bearer {s.groq_api_key}"},
                json={
                    "model": s.groq_model,
                    "temperature": s.llm_temperature,
                    "messages": [{"role": "system", "content": system},
                                 {"role": "user", "content": user}],
                },
            )
            r.raise_for_status()
            return r.json()["choices"][0]["message"]["content"]
    raise ValueError(f"unknown provider {provider!r}")


def _call_provider_json(provider: str, system: str, user: str) -> str:
    """Provider adapter for constrained JSON routing, before executing local tools."""
    s = get_settings()
    with httpx.Client(timeout=s.llm_timeout_seconds) as client:
        if provider == "gemini":
            response = client.post(
                GEMINI_URL.format(model=s.gemini_model),
                headers={"x-goog-api-key": s.gemini_api_key or ""},
                json={
                    "systemInstruction": {"parts": [{"text": system}]},
                    "contents": [{"role": "user", "parts": [{"text": user}]}],
                    "generationConfig": {"temperature": 0, "responseMimeType": "application/json"},
                },
            )
            response.raise_for_status()
            parts = response.json()["candidates"][0]["content"]["parts"]
            return "".join(part.get("text", "") for part in parts)
        if provider == "groq":
            response = client.post(
                GROQ_URL,
                headers={"Authorization": f"Bearer {s.groq_api_key}"},
                json={
                    "model": s.groq_model,
                    "temperature": 0,
                    "response_format": {"type": "json_object"},
                    "messages": [
                        {"role": "system", "content": system},
                        {"role": "user", "content": user},
                    ],
                },
            )
            response.raise_for_status()
            return response.json()["choices"][0]["message"]["content"]
    raise ValueError(f"unknown provider {provider!r}")


# --------------------------------------------------------------------------- deterministic answers
def deterministic_answer(result: RetrievalResult) -> str:
    if result.tier == "verified" and result.attractions and result.match_method == "discovery":
        return _discovery_answer(result)
    if result.tier == "verified" and result.attractions:
        return _verified_answer(result)
    if result.tier == "unverified_fallback" and result.unverified_chunks:
        return _unverified_answer(result)
    if result.tier == "none" and result.filters.cities and re.search(
        r"\b(beach|beaches|coast|coastal|cafe|cafes|coffee|breakfast)\b|شاطئ|شواطئ|مقهى|مقاهي|قهوة|إفطار|فطور",
        result.query,
        re.IGNORECASE,
    ):
        city = result.filters.city_label or result.filters.cities[0]
        if result.language == "ar":
            return (
                f"لا أملك قائمة شاطئ موثقة في {city}، لذلك لا أستطيع تأكيد ساعات الشاطئ أو أسعاره. "
                "يمكنك البحث عن المقاهي من صفحة «مطاعم ومقاهي». ولإنشاء جدول، احفظ الأماكن المتاحة أولًا ثم استخدم مخطط الرحلة."
            )
        return (
            f"I don’t have a verified beach listing for {city}, so I can’t confirm beach hours or fees. "
            "You can find cafés on the Restaurants & cafés page. To build a timed itinerary, save the available places first and use the trip planner."
        )
    return _none_answer(result.language)


def _discovery_answer(result: RetrievalResult) -> str:
    """List only verified catalog matches for place discovery requests."""
    if result.language == "ar":
        lines = ["أماكن تطابق بحثك من دليل RehlaGuide الموثق:"]
        for place in result.attractions:
            name = place.name_ar or place.name_en
            status = "مفتوح" if place.is_open else "مغلق حاليًا"
            lines.append(
                f"- **{name}** — {place.city} · {place.category} · "
                f"حوالي {place.visit_duration_minutes} دقيقة · {status}"
            )
        return "\n".join(lines)
    lines = ["Here are verified catalog places matching your search:"]
    for place in result.attractions:
        status = "Open" if place.is_open else "Currently closed"
        lines.append(
            f"- **{place.name_en}** — {place.city} · {place.category} · "
            f"about {place.visit_duration_minutes} minutes · {status}"
        )
    return "\n".join(lines)


def _excerpt(chunk: Optional[RetrievedChunk], max_chars: int = 380) -> str:
    if chunk is None:
        return ""
    text = chunk.text
    if text.startswith(("Attraction:", "المعلم:", "Monument:", "الموقع:")) and "\n\n" in text:
        text = text.split("\n\n", 1)[1]  # drop the injected context header line
    lines = [ln for ln in text.splitlines() if not re.fullmatch(r"\s*\*\*[^*]+\*\*\s*:?\s*", ln)]
    flat = re.sub(r"\*\*|^\s*[*\-]\s+", "", "\n".join(lines), flags=re.MULTILINE)
    flat = re.sub(r"\s+", " ", flat).strip()
    if len(flat) <= max_chars:
        return flat
    cut = flat[:max_chars]
    end = max(cut.rfind(". "), cut.rfind("؟ "), cut.rfind("! "))
    return (cut[: end + 1] if end > 80 else cut.rsplit(" ", 1)[0] + "…").strip()


def _days(h: OpeningHourSchema, lang: str) -> str:
    if lang == "en":
        return h.opening_days_raw
    if len(h.open_days_list) == 7:
        return "يوميًا"
    if not h.open_days_list:
        return "الأيام غير محددة"
    return "، ".join(DAYS_AR[d] for d in h.open_days_list)


def _hours_line(h: OpeningHourSchema, lang: str) -> str:
    closed = h.opening_hour_raw.strip().lower() == "closed"
    if lang == "en":
        if closed:
            return f"{h.area_or_session}: closed on {h.opening_days_raw}"
        s = f"{h.area_or_session}: {h.opening_days_raw}, {h.opening_hour_raw} – {h.closing_hour_raw}"
        if h.last_entry_24h:
            s += f" (last entry {h.last_entry_hour_raw})"
        return s
    if closed:
        return f"{h.area_or_session}: مغلق ({_days_from_raw(h)})"
    if h.open_time_24h == "00:00" and h.close_time_24h == "23:59":
        span = "مفتوح على مدار 24 ساعة"
    elif h.open_time_24h and h.close_time_24h:
        span = f"من {h.open_time_24h} إلى {h.close_time_24h}"
    else:
        span = f"{h.opening_hour_raw} – {h.closing_hour_raw}"
    s = f"{h.area_or_session}: {_days(h, 'ar')}، {span}"
    if h.last_entry_24h:
        s += f" (آخر دخول {h.last_entry_24h})"
    return s


_DAY_NAMES_AR = {"monday": "الاثنين", "tuesday": "الثلاثاء", "wednesday": "الأربعاء", "thursday": "الخميس",
                 "friday": "الجمعة", "saturday": "السبت", "sunday": "الأحد", "every day": "يوميًا"}


def _days_from_raw(h: OpeningHourSchema) -> str:
    """Translate day names inside a raw string (closed rows have an empty open_days_list)."""
    s = h.opening_days_raw
    for en, ar in _DAY_NAMES_AR.items():
        s = re.sub(en, ar, s, flags=re.IGNORECASE)
    return s


def _price(value: Optional[float], raw: Optional[str], lang: str) -> str:
    if value is None:
        return raw or ("not specified" if lang == "en" else "غير محدد")
    if value == 0:
        return "free" if lang == "en" else "مجانًا"
    amount = f"{value:,.0f}" if value == int(value) else f"{value:,.2f}"
    return f"EGP {amount}" if lang == "en" else f"{amount} جنيه"


def _ticket_line(t: TicketPriceSchema, lang: str) -> str:
    if lang == "en":
        s = f"{t.ticket_type} — Egyptians: {t.price_for_locals_raw}; foreigners: {t.price_for_foreigners_raw}"
        if t.children_ticket_price_raw:
            s += f"; children: {t.children_ticket_price_raw}"
        return s
    s = (f"{t.ticket_type} — للمصريين: {_price(t.price_locals_egp, t.price_for_locals_raw, 'ar')} | "
         f"للأجانب: {_price(t.price_foreigners_egp, t.price_for_foreigners_raw, 'ar')}")
    if t.children_ticket_price_raw:
        s += f" | للأطفال: {_price(t.price_children_egp, t.children_ticket_price_raw, 'ar')}"
    return s


def _attraction_card(a: AttractionDetailResponse, chunk: Optional[RetrievedChunk], lang: str) -> str:
    max_rows = 4
    hours = a.opening_hours[:max_rows]
    tickets = a.ticket_prices[:3]
    verified_dates = sorted({str(x.last_verified_at) for x in [*a.opening_hours, *a.ticket_prices] if x.last_verified_at})
    sources = list(dict.fromkeys(
        [*(h.source_url for h in hours if h.source_url), *(t.source_url for t in tickets if t.source_url)]
    ))[:2] or ([a.official_url] if a.official_url else [])
    about = _excerpt(chunk)
    if lang == "en":
        status = "Open" if a.is_open else f"CURRENTLY CLOSED — {a.closure_reason or 'reason not specified'}"
        out = [f"**{a.name_en}** ({a.city} · {a.category}) — Status: {status}"]
        out += [f"- Opening hours: {_hours_line(h, 'en')}" for h in hours]
        if len(a.opening_hours) > max_rows:
            out.append(f"- …plus {len(a.opening_hours) - max_rows} more sessions/areas")
        out += [f"- Tickets: {_ticket_line(t, 'en')}" for t in tickets]
        out.append(f"- Suggested visit: about {a.visit_duration_minutes} minutes")
        if about:
            out.append(f"- About: {about}")
        out.append(f"Source: {', '.join(sources) or 'n/a'}"
                   + (f" (last verified {verified_dates[-1]})" if verified_dates else ""))
        return "\n".join(out)
    status = "مفتوح" if a.is_open else f"مغلق حاليًا — {a.closure_reason or 'السبب غير محدد'}"
    out = [f"**{a.name_ar}** ({a.name_en}) — الحالة: {status}"]
    out += [f"- مواعيد الزيارة: {_hours_line(h, 'ar')}" for h in hours]
    if len(a.opening_hours) > max_rows:
        out.append(f"- …بالإضافة إلى {len(a.opening_hours) - max_rows} فترات/أقسام أخرى")
    out += [f"- التذاكر: {_ticket_line(t, 'ar')}" for t in tickets]
    out.append(f"- مدة الزيارة المقترحة: حوالي {a.visit_duration_minutes} دقيقة")
    if about:
        out.append(f"- نبذة: {about}")
    out.append(f"المصدر: {'، '.join(sources) or 'غير متوفر'}"
               + (f" (آخر تحقق: {verified_dates[-1]})" if verified_dates else ""))
    return "\n".join(out)


def _verified_answer(result: RetrievalResult) -> str:
    lang = result.language
    best_chunk = {}
    for c in result.verified_chunks:
        best_chunk.setdefault(c.payload.get("attraction_id"), c)
    intro = ("Here is what RehlaGuide's verified data says:" if lang == "en"
             else "إليك المعلومات من بيانات RehlaGuide المُتحقق منها:")
    cards = [_attraction_card(a, best_chunk.get(a.attraction_id), lang) for a in result.attractions]
    return intro + "\n\n" + "\n\n".join(cards)


def _unverified_answer(result: RetrievalResult) -> str:
    lang = result.language
    by_site: dict = {}
    for c in result.unverified_chunks:
        key = c.payload.get("wikidata_qid") or c.payload.get("name_en")
        by_site.setdefault(key, c)
    blocks: List[str] = []
    for c in by_site.values():
        p = c.payload
        name = (p.get("name_ar") if lang == "ar" else p.get("name_en")) or p.get("name_en") or p.get("name_ar") or "?"
        lines = [f"**{name}**"]
        labels = (("instance_of", "Type", "النوع"), ("inception", "Built", "تاريخ الإنشاء"),
                  ("architectural_styles", "Architectural style", "الطراز المعماري"),
                  ("heritage", "Heritage status", "التصنيف التراثي"))
        facts = [f"{en if lang == 'en' else ar}: {p[k]}" for k, en, ar in labels if p.get(k)]
        if facts:
            lines.append(" · ".join(facts))
        parts = [x.strip() for x in (p.get("description"), p.get("summary")) if x and x.strip()]
        parts = [x if x[-1] in ".!?؟" else x + "." for x in parts]  # Wikidata descriptions lack a period
        prose = " ".join(parts)
        if prose:
            lines.append(prose[0].upper() + prose[1:] if lang == "en" else prose)
        elif not facts:
            lines.append(_excerpt(c, 600))
        # `located_in` is already in the chunk's language (and includes the governorate);
        # `city` is the English normalized label, so only fall back to it when nothing else exists.
        loc = p.get("located_in") or p.get("city") or ""
        if p.get("latitude") is not None and p.get("longitude") is not None:
            loc = f"{loc} ({p['latitude']}, {p['longitude']})".strip()
        if loc:
            lines.append(("Location: " if lang == "en" else "الموقع: ") + loc)
        if p.get("source_url"):
            lines.append(("Source: " if lang == "en" else "المصدر: ") + p["source_url"])
        blocks.append("\n".join(x for x in lines if x))
    intro = (
        "This site is not one of RehlaGuide's verified attractions. The historical context below comes "
        "from RehlaGuide's supplementary, unverified catalog (Wikidata):"
        if lang == "en" else
        "هذا الموقع ليس ضمن المعالم المُتحقق منها في RehlaGuide. المعلومات التاريخية التالية مأخوذة من "
        "الكتالوج التكميلي غير المُتحقق منه (ويكي بيانات - Wikidata):"
    )
    return intro + "\n\n" + "\n\n".join(blocks) + "\n\n" + UNVERIFIED_NOTICE[lang]


def _none_answer(lang: str) -> str:
    if lang == "en":
        return ("Sorry, I couldn't find that attraction in the RehlaGuide knowledge base. RehlaGuide "
                "currently covers verified attractions in Cairo, Giza, Alexandria, Luxor, Aswan, South "
                "Sinai, Fayoum, Siwa (Matrouh) and the Red Sea. Try asking about one of them, for example "
                "the Pyramids of Giza, Karnak Temple or Abu Simbel.")
    return ("عذرًا، لم أجد هذا المعلم في قاعدة معارف RehlaGuide. تغطي RehlaGuide حاليًا معالم مُتحققًا منها "
            "في القاهرة والجيزة والإسكندرية والأقصر وأسوان وجنوب سيناء والفيوم وسيوة (مطروح) والبحر الأحمر. "
            "جرّب السؤال عن أحدها، مثل أهرامات الجيزة أو معبد الكرنك أو معابد أبو سمبل.")
