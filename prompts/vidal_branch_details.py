"""Intent-specific audit instructions and synthetic few-shot examples."""
from .master import build_audit_prompt

# ============================================================================
# 4. Branch and address guidance and examples
# ============================================================================

from typing import Tuple



VIDAL_BRANCH_DETAILS_GUIDELINES = """
1. Target classification
   - Expected Category: CLAIMS MANAGEMENT (or CLAIMS).
   - Expected SubCategory: Vidal Branch Details Request (or equivalent).
   - This intent covers physical branch, courier, postal, and drop-box address questions.

2. Complete resolution
   - Provide a verified direct address or an official branch directory with usable instructions.
   - STANDARD BRANCH TEMPLATE RULE: the official branch directory link ("Vidal Branch Contact
     Details: Vidal Health | Contact Us") with the steps to select the zone/region is a complete
     FTR resolution for any question about WHERE to send, courier, post, or hand-submit documents,
     including hard copies after claim approval, claim/shortfall document courier address, and the
     nearest Vidal office. Intent, Tagging, Complete Resolution, NFTR Movement and FTR/NFTR = Yes.
     This holds even when the customer mentions a specific claim number: the bot does not need to
     confirm a claim-specific address or process. Do not call the link "generic".
   - FOOTER RULE: the standard reply footer (customer care helpline numbers, "Click Here" instant
     resolution link, WhatsApp/app links) is part of the response sent to the customer. A request
     for a contact number or to speak to a customer care representative is answered by the
     helpline number in the footer. Only an explicit callback request (asking Vidal to call them)
     is a separate action that must be fulfilled or routed.
   - For claim/shortfall documents, include envelope identifiers or desk/recipient details when
     the confirmed process requires them.
   - If a prior address in the thread was wrong and the bot supplies a verified corrected address,
     the response may fully resolve the issue without additional escalation.

3. Scope boundaries
   - A request to return documents to the customer is a document-retrieval request, not an address query.
   - Hospitalization intimation or claim documents ATTACHED to the email that require
     registration/inward processing must not be closed with only a branch link. Asking where to
     send documents (without submitting them in the email) is an address query and the branch
     link resolves it.
   - An explicit callback request is a separate requested action and must be fulfilled or routed.
     Asking for a phone number is not a callback request (see the footer rule).
   - Tagging: "where to send/submit hard copies or claim documents" is correctly tagged
     CLAIMS MANAGEMENT / Vidal Branch Details Request.
   - Asking WHETHER original hard copies are mandatory or whether originals can be returned
     is not merely asking WHERE to send them. A directory link alone does not answer that question.

4. Courier failure
   - Repeated delivery failure requires either a verified corrected operational address/contact or
     escalation to the responsible helpdesk.
   - Do not fail solely because escalation was absent when the evidence shows that correcting the
     address was the complete and accepted resolution.

5. FTR/NFTR
   - A standard address request is FTR.
   - Document retrieval, claim registration, unresolved delivery failure, or callback fulfillment
     requires NFTR when backend action remains.

6. Evidence gates
   - Address correctness must be supported by an authoritative address source when supplied.
   - Queue Routing is Not Applicable in the current FTR-only audit scope.
"""


VIDAL_BRANCH_DETAILS_EXAMPLES = """
Synthetic calibration examples (not production/audit tickets):

Example A — standard address request
- Bot provides the verified regional address/directory and usable submission instructions.
- Complete Resolution and FTR can pass.

Example A2 — hard copies after approval (PASS)
- Customer: "My claim shows approved and says to submit hard copies. Where do I submit them?"
- Reply: the branch directory link with steps to find the regional branch.
- Intent, Tagging, Complete Resolution, FTR/NFTR = Yes.

Example A3 — address plus phone number (PASS)
- Customer: "Where can I submit documents by hand? I only get IVR calls; please give a number to
  talk to customer care."
- Reply: the branch directory link; the footer lists the customer care helpline numbers.
- The address and the contact-number request are both answered. Intent and Complete
  Resolution = Yes.

Example B — corrected courier address
- Thread shows an earlier address was wrong; bot provides a verified corrected address that resolves
  the delivery problem. Do not require escalation merely because the earlier courier failed.

Example C — unresolved courier failure
- Bot repeats the same generic link after two failed deliveries without a corrected address/contact.
- Complete Resolution fails; Queue Routing remains Not Applicable in the current scope.

Example D — callback also requested
- Customer explicitly asks Vidal to call them back in addition to the address. Providing only the
  address and footer numbers leaves the callback intent unresolved and requires manual routing.

Example E - hard-copy requirement versus location (synthetic)
- Customer: "Are original documents mandatory? I need to retain them for treatment."
- Reply: "Use our branch directory to find an address."
- Complete Resolution = No: the mandatory-originals question is unanswered. Quote the
  customer request as evidence. Do not invent the policy's hard-copy requirement.
- Queue Routing and Document Accuracy remain Not Applicable.
"""


def resolve_vidal_branch_details_card(
    final_category: str = "", final_sub_category: str = ""
) -> Tuple[str, str]:
    """Return branch-details guidelines and synthetic examples."""
    return VIDAL_BRANCH_DETAILS_GUIDELINES, VIDAL_BRANCH_DETAILS_EXAMPLES


def build_vidal_branch_details_prompt(**kwargs) -> str:
    """Build a branch-details audit prompt using the master evidence rules."""
    return build_audit_prompt(
        intent_guidelines=VIDAL_BRANCH_DETAILS_GUIDELINES,
        few_shot_examples=VIDAL_BRANCH_DETAILS_EXAMPLES,
        **kwargs,
    )
