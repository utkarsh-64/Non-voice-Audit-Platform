"""Intent-specific audit instructions and synthetic few-shot examples."""
from .master import build_audit_prompt

# ============================================================================
# 3. Claim submission guidance and examples
# ============================================================================

from typing import Tuple



CLAIM_SUBMISSION_PROCEDURE_GUIDELINES = """
1. Target classification
   - Expected Category: CLAIMS MANAGEMENT (or CLAIMS).
   - Expected SubCategory: Submission Procedure Request (or equivalent).
   - This intent covers instructions, documents, timelines, and portal navigation for a new claim.

2. Scope boundaries
   - A portal/link failure is a Technical Support intent, not merely a procedure request.
   - Shortfall-document upload for an existing claim is not a fresh "Submit New Claim" request.
   - A coverage/eligibility or clinical question must be answered/routed separately; a generic
     submission guide does not resolve it. E.g. "Enquiry on treatment coverage limit and T&C — how
     can I claim my spouse's dental treatment and my baby's vaccination?" answered only with the
     standard submission procedure: Intent Identification = No, Complete Resolution = No (the
     coverage/limit question is ignored).
   - Ignore automated Out-of-Office text when the thread contains a substantive human request.

3. Complete guidance
   - Provide the applicable corporate/TPA submission channel and navigation.
   - Provide only the document checklist and timeline applicable to the actual claim type
     (IPD, OPD, maternity, pre/post hospitalization, or shortfall).
   - Reference official claim forms/link when forms are requested or required.
   - Do not impose a universal 30-day window or Rs 2 lakh hard-copy rule unless the supplied
     corporate/policy evidence confirms it.

4. Missing details and authentication
   - A targeted clarification is valid when corporate/policy context cannot be identified or the
     sender cannot be authenticated.
   - Do not treat any populated CED value as automatically sufficient. Consider registered email,
     lookup success, and the minimum inputs required for the applicable corporate workflow.

5. Routing
   - Technical failures require IT/App Support or the defined operations queue.
   - Submitted claim documents requiring inward processing must be acknowledged/routed when the
     workflow requires it; simply sending instructions may be incomplete.
   - General procedure guidance can be resolved FTR.

6. Evidence gates
   - Mark backend, routing, and attachment parameters Not Applicable in the current audit scope.
"""


CLAIM_SUBMISSION_PROCEDURE_EXAMPLES = """
Synthetic calibration examples (not production/audit tickets):

Example A — valid procedure response
- Customer asks how to submit a new hospitalization claim; corporate context is known.
- Bot supplies the correct portal path, applicable checklist, forms, and confirmed timeline.
- The interaction can pass and close FTR.

Example B — technical failure
- Customer says the upload link is not working.
- A generic procedure guide that ignores the error fails Intent and Complete Resolution and must
  route NFTR when routing evidence is available.

Example C — authentication/context missing
- Customer writes from an unregistered address with no corporate, policy, or employee details.
- A concise request for the minimum identifying details is valid.

Example D — Out-of-Office in a thread
- The newest quoted block is an automatic Out-of-Office response, but the thread contains a prior
  human request for submission guidance. Audit the response against the human request.
"""


def resolve_claim_submission_procedure_card(
    final_category: str = "", final_sub_category: str = ""
) -> Tuple[str, str]:
    """Return submission-procedure guidelines and synthetic examples."""
    return CLAIM_SUBMISSION_PROCEDURE_GUIDELINES, CLAIM_SUBMISSION_PROCEDURE_EXAMPLES


def build_claim_submission_procedure_prompt(**kwargs) -> str:
    """Build a submission-procedure audit prompt using the master evidence rules."""
    return build_audit_prompt(
        intent_guidelines=CLAIM_SUBMISSION_PROCEDURE_GUIDELINES,
        few_shot_examples=CLAIM_SUBMISSION_PROCEDURE_EXAMPLES,
        **kwargs,
    )
