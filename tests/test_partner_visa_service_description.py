"""Partner Visa: the form's Service description is printed under
"A. Scope of Work".

Reported 2026-12-08: staff filled in the Service description for a Partner
Visa (Subclass 820/801) takeover, and the PDF showed only the fixed
"1. You have instructed us..." line -- the builder ignored the field
entirely (a port of the original TS builder, which never drew it).
"""
from __future__ import annotations

import sys
from pathlib import Path

import pymupdf

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from costagreements.builders.partner_visa import (  # noqa: E402
    PartnerVisaCostAgreementData,
    apply_partner_visa_normalisations,
    build_partner_visa_cost_agreement,
)

BASE = {
    "date": "08/12/2026",
    "our_ref": "WZL-1234",
    "client_name": "Thi Hien TO",
    "client_address": "9/29 Longfield Street, Cabramatta NSW 2166",
    "capacity": "solicitor",
    "visa_subclass": "820/801",
    "professional_fee": "6000",
    "disbursement_lodgement_fee": "0",
    "processing_time": "Depends upon DoHA Global Processing Times",
    "rep_name": "Thi Phuong Chi Trinh",
}

LINE_1 = "Professional Fees – Partner Visa (Subclass 820/801) Takeover"
LINE_2 = (
    "Legal representation and takeover of lodged Subclass 820 Partner Visa application "
    "(notification of representation via Form 956, comprehensive review of lodged application, "
    "preparation and compilation of supporting relationship, sponsorship and statutory "
    "declaration evidence, legal submission, and lodgement of supporting documents via ImmiAccount)."
)
# Exactly what the CRM's rich-text editor sends for the two bullets in the report.
EDITOR_HTML = f"<ul><li><p>{LINE_1}</p></li><li><p>{LINE_2}</p></li></ul>"
INTRO = "The services to be performed under this agreement include (but are not limited to):"


def _scope_section(payload: dict) -> str:
    data = PartnerVisaCostAgreementData.from_payload(apply_partner_visa_normalisations(payload))
    doc = pymupdf.open(stream=build_partner_visa_cost_agreement(data), filetype="pdf")
    text = " ".join(" ".join(p.get_text() for p in doc).split())
    doc.close()
    start = text.index("A. Scope of Work")
    return text[start:text.index("Professional Fees I will charge", start)]


def test_the_service_description_is_printed_under_scope_of_work():
    scope = _scope_section(dict(BASE, service_bullets=EDITOR_HTML))
    assert "1. You have instructed us to prepare and act for your Temporary Partner Visa (Subclass 820/801)." in scope
    assert INTRO in scope
    assert LINE_1 in scope
    assert LINE_2 in scope
    assert scope.index(LINE_1) < scope.index(LINE_2)  # in the order typed


def test_editor_markup_is_not_printed():
    scope = _scope_section(dict(BASE, service_bullets=EDITOR_HTML))
    for tag in ("<ul>", "<li>", "<p>", "</p>"):
        assert tag not in scope


def test_an_empty_description_leaves_the_section_as_before():
    for empty in ("", "<p></p>", None):
        scope = _scope_section(dict(BASE, service_bullets=empty))
        assert INTRO not in scope
        assert "1. You have instructed us" in scope


def test_plain_text_from_a_translated_draft_works_too():
    scope = _scope_section(dict(BASE, service_bullets=f"• {LINE_1}\n• {LINE_2}\n"))
    assert LINE_1 in scope and LINE_2 in scope
    assert "• •" not in scope  # the typed bullet isn't doubled


def test_special_characters_are_printed_not_read_as_markup():
    scope = _scope_section(dict(BASE, service_bullets="<p>Review of s48 bar & <b>prior</b> refusal</p>"))
    assert "Review of s48 bar & prior refusal" in scope
