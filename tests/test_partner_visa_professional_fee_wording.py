"""Partner Visa: optional wording for row 1 of "C. Estimate of Professional
Fees and Internal Expenses", in place of "Professional Cost".

Asked for 2026-12-08: for an 820 takeover the firm wants the row to read
"1. Professional Fees – Legal representation and takeover of lodged
Subclass 820 Partner Visa application (...)".
"""
from __future__ import annotations

import sys
from pathlib import Path

import pymupdf

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from costagreements.builders.partner_visa import (  # noqa: E402
    PartnerVisaCostAgreementData,
    _professional_fee_row_text,
    apply_partner_visa_normalisations,
    build_partner_visa_cost_agreement,
    validate_partner_visa_cost_agreement,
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

WORDING = (
    "Professional Fees – Legal representation and takeover of lodged Subclass 820 Partner Visa "
    "application (notification of representation via Form 956, comprehensive review of lodged "
    "application, preparation and compilation of supporting relationship, sponsorship and statutory "
    "declaration evidence, legal submission, and lodgement of supporting documents via ImmiAccount)."
)


def _estimate_section(payload: dict) -> str:
    data = PartnerVisaCostAgreementData.from_payload(apply_partner_visa_normalisations(payload))
    doc = pymupdf.open(stream=build_partner_visa_cost_agreement(data), filetype="pdf")
    text = " ".join(" ".join(p.get_text() for p in doc).split())
    doc.close()
    start = text.index("C. Estimate of Professional Fees and Internal Expenses")
    return text[start:text.index("Cost Summary", start)]


def test_the_wording_replaces_professional_cost():
    section = _estimate_section(dict(BASE, professional_fee_label=WORDING))
    assert "1. " + WORDING in section
    assert "1. Professional Cost" not in section
    assert "$6,000.00 inclusive of GST" in section  # the amount is still there
    assert "2. Disbursement Lodgement Fee" in section


def test_blank_wording_keeps_the_standard_row():
    for blank in ("", "   ", None):
        section = _estimate_section(dict(BASE, professional_fee_label=blank))
        assert "1. Professional Cost" in section


def test_a_number_typed_by_staff_is_not_doubled():
    assert _professional_fee_row_text("1. Professional Fees – Takeover") == "1. Professional Fees – Takeover"
    assert _professional_fee_row_text("Professional Fees") == "1. Professional Fees"


def test_line_breaks_and_special_characters():
    assert _professional_fee_row_text("Fees & charges\n<incl. GST>") == "1. Fees &amp; charges<br/>&lt;incl. GST&gt;"
    section = _estimate_section(dict(BASE, professional_fee_label="Fees & charges <incl. GST>"))
    assert "1. Fees & charges <incl. GST>" in section


def test_long_wording_stays_on_one_page_with_the_amount():
    data = PartnerVisaCostAgreementData.from_payload(dict(BASE, professional_fee_label=WORDING))
    doc = pymupdf.open(stream=build_partner_visa_cost_agreement(data), filetype="pdf")
    page = next(p for p in doc if "Estimate of Professional Fees" in p.get_text())
    assert "ImmiAccount)." in page.get_text() and "$6,000.00 inclusive of GST" in page.get_text()
    doc.close()


def test_the_field_is_optional_for_validation():
    assert validate_partner_visa_cost_agreement(BASE) == []
    assert validate_partner_visa_cost_agreement(dict(BASE, professional_fee_label=WORDING)) == []
