"""Every cost-agreement type prints the CRM form's Service description.

Found 2026-12-08: the Service description staff typed was printed by
General, ART, JRP, BFA and Divorce, but silently dropped by Partner Visa,
Skilled Visa, the three Skills Assessment agreements, Visa 482, Visa 870
and the Client Agreement -- each a port of a TS builder that never drew
the field. This runs every registered type so a new one can't regress.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pymupdf
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import tests.test_cost_agreements as T  # noqa: E402
from costagreements.builders.art import ArtCostAgreementData, apply_art_normalisations, build_art_cost_agreement  # noqa: E402
from costagreements.builders.bfa import BfaCostAgreementData, apply_bfa_normalisations, build_bfa_cost_agreement  # noqa: E402
from costagreements.builders.client_agreement import (  # noqa: E402
    ClientAgreementData, apply_client_agreement_normalisations, build_client_agreement,
)
from costagreements.builders.divorce import (  # noqa: E402
    DivorceCostAgreementData, apply_divorce_normalisations, build_divorce_cost_agreement,
)
from costagreements.builders.general import build_general_cost_agreement  # noqa: E402
from costagreements.builders.jrp import JrpCostAgreementData, apply_jrp_normalisations, build_jrp_cost_agreement  # noqa: E402
from costagreements.builders.partner_visa import (  # noqa: E402
    PartnerVisaCostAgreementData, apply_partner_visa_normalisations, build_partner_visa_cost_agreement,
)
from costagreements.builders.skilled_visa import (  # noqa: E402
    SkilledVisaCostAgreementData, apply_skilled_visa_normalisations, build_skilled_visa_cost_agreement,
)
from costagreements.builders.skills_assessment import (  # noqa: E402
    SkillsAssessmentCostAgreementData, apply_skills_assessment_normalisations, build_skills_assessment_cost_agreement,
)
from costagreements.builders.skills_assessment_186 import (  # noqa: E402
    SkillsAssessment186CostAgreementData, apply_skills_assessment_186_normalisations,
    build_skills_assessment_186_cost_agreement,
)
from costagreements.builders.skills_assessment_only import (  # noqa: E402
    SkillsAssessmentOnlyCostAgreementData, apply_skills_assessment_only_normalisations,
    build_skills_assessment_only_cost_agreement,
)
from costagreements.builders.visa_482 import (  # noqa: E402
    Visa482CostAgreementData, apply_visa_482_normalisations, build_visa_482_cost_agreement,
)
from costagreements.builders.visa_870 import (  # noqa: E402
    Visa870CostAgreementData, apply_visa_870_normalisations, build_visa_870_cost_agreement,
)
from costagreements.schema import GeneralCostAgreementData  # noqa: E402
from costagreements.validate import apply_normalisations as apply_general_normalisations  # noqa: E402

# (type, schema, normaliser, builder, minimal payload, default text the form's
#  description replaces -- None where it is added after a numbered line)
TYPES = [
    ("general", GeneralCostAgreementData, apply_general_normalisations, build_general_cost_agreement, T.MINIMAL_PAYLOAD, None),
    ("client_agreement", ClientAgreementData, apply_client_agreement_normalisations, build_client_agreement,
     T.CLIENT_AGREEMENT_MINIMAL_PAYLOAD, "Follow up your case until it is finalized"),
    ("art", ArtCostAgreementData, apply_art_normalisations, build_art_cost_agreement, T.ART_MINIMAL_PAYLOAD, None),
    ("jrp", JrpCostAgreementData, apply_jrp_normalisations, build_jrp_cost_agreement, T.JRP_MINIMAL_PAYLOAD, None),
    ("skills_assessment_only", SkillsAssessmentOnlyCostAgreementData, apply_skills_assessment_only_normalisations,
     build_skills_assessment_only_cost_agreement, T.SKILLS_ASSESSMENT_ONLY_MINIMAL_PAYLOAD,
     "Compiling your application in the required form for lodgment"),
    ("partner_visa", PartnerVisaCostAgreementData, apply_partner_visa_normalisations, build_partner_visa_cost_agreement,
     T.PARTNER_VISA_MINIMAL_PAYLOAD, None),
    ("skilled_visa", SkilledVisaCostAgreementData, apply_skilled_visa_normalisations, build_skilled_visa_cost_agreement,
     T.SKILLED_VISA_MINIMAL_PAYLOAD, None),
    ("skills_assessment", SkillsAssessmentCostAgreementData, apply_skills_assessment_normalisations,
     build_skills_assessment_cost_agreement, T.SKILLS_ASSESSMENT_MINIMAL_PAYLOAD, None),
    ("skills_assessment_186", SkillsAssessment186CostAgreementData, apply_skills_assessment_186_normalisations,
     build_skills_assessment_186_cost_agreement, T.SKILLS_ASSESSMENT_186_MINIMAL_PAYLOAD, None),
    ("bfa", BfaCostAgreementData, apply_bfa_normalisations, build_bfa_cost_agreement, T.BFA_MINIMAL_PAYLOAD, None),
    ("divorce", DivorceCostAgreementData, apply_divorce_normalisations, build_divorce_cost_agreement,
     T.DIVORCE_MINIMAL_PAYLOAD, None),
    ("visa_482", Visa482CostAgreementData, apply_visa_482_normalisations, build_visa_482_cost_agreement,
     T.VISA_482_MINIMAL_PAYLOAD, None),
    ("visa_870", Visa870CostAgreementData, apply_visa_870_normalisations, build_visa_870_cost_agreement,
     T.VISA_870_MINIMAL_PAYLOAD, "Prepare and lodge your Sponsorship Application"),
]
IDS = [t[0] for t in TYPES]

EDITOR_HTML = (
    "<ul><li><p>ZZ First service performed for the client</p></li>"
    "<li><p>ZZ Second service, with s48 &amp; review details</p></li></ul>"
)


def _text(schema, normalise, build, payload) -> str:
    doc = pymupdf.open(stream=build(schema.from_payload(normalise(payload))), filetype="pdf")
    text = " ".join(" ".join(p.get_text() for p in doc).split())
    doc.close()
    return text


@pytest.mark.parametrize("name, schema, normalise, build, base, replaced", TYPES, ids=IDS)
def test_every_type_prints_the_service_description(name, schema, normalise, build, base, replaced):
    text = _text(schema, normalise, build, dict(base, service_bullets=EDITOR_HTML))
    assert "ZZ First service performed for the client" in text, f"{name} dropped the Service description"
    assert "ZZ Second service, with s48 & review details" in text
    assert text.index("ZZ First") < text.index("ZZ Second")
    assert "<li>" not in text and "<p>" not in text


@pytest.mark.parametrize("name, schema, normalise, build, base, replaced", TYPES, ids=IDS)
def test_a_blank_description_changes_nothing(name, schema, normalise, build, base, replaced):
    without = _text(schema, normalise, build, dict(base))
    blank = _text(schema, normalise, build, dict(base, service_bullets="<p></p>"))
    # Doc IDs / timestamps differ per build; compare the body around the scope.
    strip = lambda t: t.split("Doc ID")[0]  # noqa: E731
    assert "(but are not limited to)" not in blank or "(but are not limited to)" in without
    if replaced:
        assert replaced in blank  # the standard list is still there
    assert strip(blank)[:200] == strip(without)[:200]


@pytest.mark.parametrize("name, schema, normalise, build, base, replaced",
                         [t for t in TYPES if t[5]], ids=[t[0] for t in TYPES if t[5]])
def test_a_typed_description_replaces_the_standard_list(name, schema, normalise, build, base, replaced):
    text = _text(schema, normalise, build, dict(base, service_bullets=EDITOR_HTML))
    assert replaced not in text
