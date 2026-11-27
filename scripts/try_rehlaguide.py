"""Interactive terminal client for manually testing the RehlaGuide API (Phases 1-3).

1) Start the API in one terminal:
       .venv\\Scripts\\python.exe -m uvicorn app.main:app --port 8000
2) In a second terminal:
       .venv\\Scripts\\python.exe scripts/try_rehlaguide.py

Type normal messages (English or Arabic) to chat. One session id is kept across turns, so
the agent remembers your city, days, pace, closures, etc. Commands:

    /new                 start a fresh session (forget everything)
    /session             show what the agent remembers about you
    /close LXR001 [why]  admin: mark an attraction closed (PATCH /attractions/{id}/status)
    /open LXR001         admin: reopen it
    /replan              replan the active itinerary against current open/closed status
    /ids [city]          list verified attraction ids (optionally for one city)
    /stats               analytics summary
    /raw                 toggle printing the raw JSON response
    /quit                exit
"""
from __future__ import annotations

import json
import sys
import uuid

import httpx

BASE = "http://127.0.0.1:8000"
if len(sys.argv) > 1 and sys.argv[1].startswith("http"):
    BASE = sys.argv[1].rstrip("/")

try:  # Arabic output on Windows terminals
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stdin.reconfigure(encoding="utf-8")
except Exception:
    pass

BOLD, DIM, CYAN, GREEN, YELLOW, RED, RESET = "\033[1m", "\033[2m", "\033[36m", "\033[32m", "\033[33m", "\033[31m", "\033[0m"


def show_itinerary(it: dict) -> None:
    print(f"\n{BOLD}{CYAN}Itinerary {it['itinerary_id']} — {it['destination_city']} · {it['pace']} · "
          f"{it['visitor_group']} · {it['language']}{RESET}")
    if it.get("replan_summary"):
        print(f"{YELLOW}Changes: {it['replan_summary']}{RESET}")
    for d in it["days"]:
        date = f" ({d['date']})" if d.get("date") else ""
        print(f"\n  {BOLD}{d['day_title']}{RESET}{date}  {DIM}start {d['day_start_time']} · "
              f"active {d['total_active_minutes']} min{RESET}")
        rows = [(s["start_time"], "stop", s) for s in d["stops"]] + [(b[:5], "break", b) for b in d.get("break_windows", [])]
        for _, kind, item in sorted(rows, key=lambda r: r[0]):
            if kind == "break":
                print(f"    {DIM}{item}{RESET}")
                continue
            s = item
            travel = f"+{s['transit_from_prev_minutes']}m travel, " if s["transit_from_prev_minutes"] else ""
            trimmed = f" {YELLOW}[trimmed]{RESET}" if s.get("shortened_visit") else ""
            print(f"    {GREEN}{s['start_time']}-{s['end_time']}{RESET} {s['attraction_id']} {s['name_en']} "
                  f"{DIM}({travel}{s['visit_duration_minutes']}m){RESET}{trimmed}")
            print(f"      {DIM}hours: {s['applicable_opening_hours']} | ticket: {s['applicable_ticket_price']}{RESET}")
        if d.get("unscheduled_notes"):
            print(f"    {DIM}{d['unscheduled_notes']}{RESET}")
    if it.get("overflow_suggestions"):
        print(f"\n  {DIM}Didn't fit: " + "; ".join(o.split(" (")[0] for o in it["overflow_suggestions"]) + RESET)


def main() -> int:
    client = httpx.Client(base_url=BASE, timeout=90)
    try:
        client.get("/health").raise_for_status()
    except Exception as exc:
        print(f"{RED}Cannot reach the API at {BASE} ({exc}).{RESET}\nStart it first:\n"
              "  .venv\\Scripts\\python.exe -m uvicorn app.main:app --port 8000")
        return 1
    sid = f"manual-{uuid.uuid4().hex[:8]}"
    raw = False
    print(f"{BOLD}RehlaGuide test console{RESET} — session {sid} — /help for commands, /quit to exit")
    while True:
        try:
            msg = input(f"\n{BOLD}you>{RESET} ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if not msg:
            continue
        cmd, *args = msg.split(maxsplit=2)
        try:
            if cmd == "/quit":
                return 0
            if cmd == "/help":
                print(__doc__.split("Commands:")[1])
                continue
            if cmd == "/raw":
                raw = not raw
                print(f"raw JSON {'on' if raw else 'off'}")
                continue
            if cmd == "/new":
                sid = f"manual-{uuid.uuid4().hex[:8]}"
                print(f"new session {sid}")
                continue
            if cmd == "/session":
                r = client.get(f"/api/v1/itineraries/session/{sid}")
                if r.status_code == 404:
                    print("no session yet - say something first")
                    continue
                prefs = r.json()["preferences"]
                prefs.pop("active_itinerary", None)
                history = prefs.pop("conversation_history", [])
                print(json.dumps(prefs, ensure_ascii=False, indent=2))
                print(f"{DIM}({len(history)} turns in memory){RESET}")
                continue
            if cmd in ("/close", "/open"):
                if not args:
                    print("usage: /close LXR001 [reason]   |   /open LXR001")
                    continue
                body = {"is_open": cmd == "/open"}
                if cmd == "/close":
                    body["closure_reason"] = args[1] if len(args) > 1 else "Closed for testing"
                r = client.patch(f"/api/v1/attractions/{args[0]}/status", json=body)
                print(f"{r.status_code}: {args[0]} is_open={r.json().get('is_open') if r.status_code == 200 else r.text}")
                continue
            if cmd == "/replan":
                r = client.post("/api/v1/itineraries/replan", json={"session_id": sid})
                if r.status_code != 200:
                    print(f"{RED}{r.status_code} {r.text}{RESET}")
                    continue
                print(f"{YELLOW}{r.json()['changes_explanation']}{RESET}")
                show_itinerary(r.json()["itinerary"])
                continue
            if cmd == "/ids":
                params = {"city": args[0]} if args else {}
                for a in client.get("/api/v1/attractions", params=params).json():
                    state = "" if a["is_open"] else f" {RED}CLOSED{RESET}"
                    print(f"  {a['attraction_id']}  {a['name_en']} ({a['city']}){state}")
                continue
            if cmd == "/stats":
                print(json.dumps(client.get("/api/v1/analytics/summary").json(), ensure_ascii=False, indent=2))
                continue

            r = client.post("/api/v1/chat", json={"session_id": sid, "message": msg})
            if r.status_code != 200:
                print(f"{RED}{r.status_code} {r.text}{RESET}")
                continue
            data = r.json()
            if raw:
                print(json.dumps(data, ensure_ascii=False, indent=2))
            meta = (f"intent={data['intent']} · tier={data['data_tier_used']} · llm={data['llm_provider']} · "
                    f"cache_hit={data['cache_hit']} · {data['latency_ms']} ms")
            print(f"{DIM}[{meta}]{RESET}\n{BOLD}rehla>{RESET} {data['assistant_message']}")
            if data.get("itinerary"):
                show_itinerary(data["itinerary"])
        except httpx.HTTPError as exc:
            print(f"{RED}request failed: {exc}{RESET}")


if __name__ == "__main__":
    sys.exit(main())
