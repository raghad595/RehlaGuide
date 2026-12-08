"""Forty cases ensuring supplementary RAG text cannot assert operating facts.

Run with:
    .venv\Scripts\python.exe -m pytest -v tests\test_rag_safety.py
"""
import pytest

from app.services.rag_service import sanitize_unverified_text

OPERATIONAL_SENTENCES = [
    "Opening hours are unknown.",
    "Open daily throughout the year.",
    "Open from dawn.",
    "Closing time changes seasonally.",
    "Ticket prices are not listed.",
    "Admission costs should be checked.",
    "Entry fee information is missing.",
    "Entrance fee details are unavailable.",
    "The price is not confirmed.",
    "A fee may apply.",
    "The museum opens at 9 am.",
    "It closes at 5:30 pm.",
    "General hours: 09:00 to 17:00.",
    "Entry is EGP 100.",
    "Tickets cost 200 pounds.",
    "Admission is $10.",
    "Entry costs €12.",
    "ساعات العمل غير معروفة.",
    "التذاكر متاحة عند المدخل.",
    "رسوم الدخول غير مؤكدة.",
]

HISTORICAL_SENTENCES = [
    "Built during the Middle Kingdom.",
    "The complex stands on the East Bank of the Nile.",
    "Its columns are decorated with carved reliefs.",
    "The structure reflects several architectural periods.",
    "A broad courtyard connects the main halls.",
    "The settlement grew around the ancient harbor.",
    "The temple was dedicated to Amun-Ra.",
    "Visitors can see inscriptions on the walls.",
    "The monument forms part of a larger archaeological landscape.",
    "Local traditions shaped the site's history.",
    "The building uses sandstone blocks.",
    "A processional avenue linked nearby sacred spaces.",
    "The collection includes objects from multiple eras.",
    "The island setting creates a distinctive landscape.",
    "Archaeologists documented the site in the modern period.",
    "The complex contains chapels and courtyards.",
    "Its history spans several dynasties.",
    "The site is associated with ancient Egyptian religion.",
    "The museum displays regional cultural heritage.",
    "The monument is known for its monumental gateway.",
]


@pytest.mark.parametrize("sentence", OPERATIONAL_SENTENCES)
def test_supplementary_rag_removes_operational_claims(sentence):
    assert sanitize_unverified_text(sentence) == ""


@pytest.mark.parametrize("sentence", HISTORICAL_SENTENCES)
def test_supplementary_rag_keeps_non_operational_context(sentence):
    assert sanitize_unverified_text(sentence) == sentence
