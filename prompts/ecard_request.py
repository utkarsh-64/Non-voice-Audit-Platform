"""Intent-specific audit instructions and synthetic few-shot examples."""
from .master import build_audit_prompt

# ============================================================================
# 5. E-card guidance and examples
# ============================================================================

from typing import Tuple



ECARD_REQUEST_GUIDELINES = """
1. Target classification
   - Expected Category: ECARD & MEMBERSHIP MANAGEMENT (or equivalent).
   - Expected SubCategory: ECARD REQUEST for card delivery; ECARD UPDATES only for
     correction/update requests.
   - Member addition, endorsement, name/DOB correction, and enrollment changes require the
     appropriate Enrollment/Endorsement intent and backend movement.

2. Successful E-card resolution (STANDARD E-CARD TEMPLATE RULE — overrides generic template rules)
   - The reply "If any E-card is missing from the PDF we shared, please note that for newly added
     or modified members, the E-card will become available approximately 30 to 45 days from the
     date of addition or modification." (E-card template, templateName starting "tmp-20683279") is
     a supplementary note that is sent WITH the E-card PDF attached. The auditor cannot see the
     attachment, so treat this template as proof that the E-card was shared.
   - For a plain request for the sender's own and/or family members' E-card (e.g. "send my
     insurance card", "need E-card for me and my dependents", "share card details for me and my
     family", "not able to download the E-card", "card for policy year 2026-27"), this template is
     a complete FTR resolution: Intent Identification = Yes, NFTR Movement Accuracy = Yes,
     Complete Resolution = Yes, FTR/NFTR Accuracy = Yes. Do not call it a generic deflection.
   - This also applies when the customer mentions urgency/hospitalization/surgery, a portal
     discrepancy, or an expired/previous-year card: the E-card was shared, so do not fail Intent,
     NFTR Movement, Complete Resolution, or FTR/NFTR for urgency or for not routing the case.
   - It also applies when the customer cannot download the card because of a portal/OTP/
     registration problem (e.g. OTP not delivered, mobile number not registered, portal shows
     "no records", new joiner): sending the E-card PDF with the template gives the customer the
     card, so the case passes (manual audit standard).
   - Exceptions where the template does NOT resolve the request (Complete Resolution = No, and
     NFTR Movement / FTR-NFTR = No when backend action is needed):
     a) The customer states they already received the other cards and names a specific member
        whose card is missing (e.g. "received for self, spouse and child but not for my mother").
        Repeating the template does not address that member (NFTR to Enrollment).
     b) The request is not an E-card delivery request (enrollment/endorsement change, name/DOB
        correction, member addition).
   - Document Accuracy is Not Applicable in this scope. Do not convert missing attachment
     inspection into a Complete Resolution defect. Evaluate what the visible reply answers.

3. Identifier and authentication rules
   - A registered sender plus a verified active employee/member record may be sufficient even if
     the policy number was not typed in the email.
   - Do not request Employee ID again when it is already present and usable.
   - Do not guess registration, authorization, active membership, or VINGS outcomes. The backend
     and document-validation parameters are Not Applicable in the current audit scope.

4. Emergency handling
   - If the standard E-card template was sent, the card was shared; urgency alone is not a defect
     (see section 2).
   - If the bot neither shares the E-card (no E-card template) nor routes an urgent
     hospitalization/surgery request, that is a defect.
   - Merely requesting more details and closing FTR is a defect when sufficient identifiers and
     an urgent need are already verified.

5. FTR/NFTR
   - Routine retrieval of an available active E-card is FTR. The standard E-card template counts
     as retrieval of the E-card.
   - Endorsement work, unavailable/invalid documents, unresolved urgent requests, and member
     corrections require NFTR to the responsible team.

6. Privacy and evidence
   - Share E-cards only with an authorized employee, HR, broker, or registered intermediary.
   - Mark VINGS/Data Fetch/Document Accuracy/Queue Routing Not Applicable in the current scope.
"""


ECARD_REQUEST_EXAMPLES = """
Synthetic calibration examples (not production/audit tickets):

Example A — standard E-card template (PASS)
- Customer: "Please send my insurance card and my family's cards." (or "I am not able to download
  my E-card", or "Please share the card for the new policy year").
- Reply: the standard note "If any E-card is missing from the PDF we shared, ... 30 to 45 days ...".
- The E-card PDF is sent with this template. Intent, NFTR Movement, Complete Resolution, and
  FTR/NFTR = Yes. Document Accuracy/VINGS/Data Fetch/Queue = Not Applicable.

Example B — urgent request answered with the template (PASS)
- Customer: "I am admitted in hospital today and need my E-card urgently; the portal shows it as
  expired." Reply: the standard E-card template.
- The card was shared; urgency alone is not a defect. Relevant parameters pass.

Example C — download/OTP problem answered with the template (PASS)
- Customer: "The portal says no records to show and the OTP never reaches me; my mobile number
  seems unregistered. I joined last month." Reply: the standard E-card template.
- The E-card PDF was shared, so the customer has the card. Intent, NFTR Movement, Complete
  Resolution, and FTR/NFTR = Yes.

Example C2 — urgent surgery with portal discrepancy (PASS)
- Customer: "My surgery is tomorrow and the portal shows a different card; please send it urgently."
  Reply: the standard E-card template. The card was shared; no routing is required. All pass.

Example D — specific member missing (FAIL)
- Customer: "I received cards for myself, my spouse and child, but not for my mother."
  Reply: the standard E-card template.
- The missing member is not addressed and needs an Enrollment check. Complete Resolution,
  NFTR Movement, and FTR/NFTR = No.

Example F — redundant clarification
- Employee ID and successful active-member lookup are present, but the bot asks for Employee ID
  again. Complete Resolution fails; fail movement only with a distinct evidenced follow-up effect.

Example E - newly added dependent (synthetic)
- Customer asks for a newly added dependent's card. Reply explains the enrollment is pending
  and provides a relevant next step. Do not assume an active card exists from a name/ID alone.
- Assess the visible explanation; backend and document checks remain Not Applicable.
"""


def resolve_ecard_request_card(final_category: str = "", final_sub_category: str = "") -> Tuple[str, str]:
    """Return the E-card guidelines and synthetic examples."""
    return ECARD_REQUEST_GUIDELINES, ECARD_REQUEST_EXAMPLES


def build_ecard_request_prompt(**kwargs) -> str:
    """Build an E-card audit prompt using the master evidence rules."""
    return build_audit_prompt(
        intent_guidelines=ECARD_REQUEST_GUIDELINES,
        few_shot_examples=ECARD_REQUEST_EXAMPLES,
        **kwargs,
    )
