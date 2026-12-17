"""Intent-specific audit instructions and synthetic few-shot examples."""
from .master import build_audit_prompt

# ============================================================================
# 7. Claim status guidance and examples
# ============================================================================

from typing import Tuple



CLAIM_STATUS_GUIDELINES = """
1. Target classification
   - Expected Category: CLAIMS MANAGEMENT (or CLAIMS).
   - Expected SubCategory: Status Request (or Claim Status).
   - Infer the intent from the customer's substantive request before comparing these tags.

2. Scope boundaries
   - This card applies to tracking the progress, stage, shortfall, approval, settlement,
     rejection, or payout of an existing claim.
   - Do not force feedback, attested/stamped-document requests, bulk/MIS requests,
     deduction explanations, technical failures, or callback requests into Claim Status.

3. Complete resolution
   - Shortfall: state the missing documents and reference the shortfall letter when evidence
     shows one is available.
   - Under Process: provide the applicable TAT when known.
   - Referred to insurer / Under Verification: provide the applicable review timeline when known.
   - Approved / Settled: provide the confirmed status and relevant payment/settlement details.
   - If a table already identifies a claim and gives its status, an additional sentence asking
     for the claim number is contradictory and may fail Complete Resolution. Do not also fail
     NFTR Movement or FTR/NFTR unless that sentence actually caused follow-up or wrong movement.

4. Identifier, authentication, and lookup rules
   - A successful claim lookup means the bot must not ask for the same lookup key again.
   - A populated CED alone does not prove successful lookup or authorization.
   - If the sender is unregistered, identity cannot be matched, or VINGS explicitly returns no
     claim for the available enrollment, a targeted clarification request can be correct.
   - VINGS/Data Fetch are Not Applicable in the current no-backend-access audit scope.

5. Shortfall documents and movement
   - If backend evidence shows submitted documents were already received and the claim is Under
     Process, communicating that status can be valid FTR.
   - If new documents still require unrecorded manual review, the case must move NFTR to Claims.

6. Evidence gates
   - VINGS, Data Fetch, Document Accuracy, and Queue Routing are excluded from the current scope.
"""


CLAIM_STATUS_EXAMPLES = """
Synthetic calibration examples (not production/audit tickets):

Example A — valid status response
- Customer asks for an update on a named claim.
- Backend evidence confirms Under Process; bot supplies the same claim number, status, and TAT.
- Intent, Complete Resolution, and FTR/NFTR can pass. VINGS and Data Fetch remain
  Not Applicable under the current audit scope, even in this illustrative example.

Example B — contradictory boilerplate
- Bot returns the correct claim status in a table, then asks for the claim number.
- Complete Resolution fails for contradiction.
- NFTR/FTR parameters pass unless case history proves the contradiction caused wrong movement.

Example D — reply addressed to the sender, patient is someone else (PASS)
- Email: "Patient name - <family member>. Claim number - <claim>. Please update my claim status."
- Reply: "Dear <sender name>, ... the status details are as follows: Claim Number ..., Status: Settled."
- The bot replies to the registered sender by design. This is not a wrong recipient or
  unauthorized disclosure: critical_event_generated = No, Complete Resolution = Yes.

Example C — lookup evidence missing
- Bot supplies a status, but no backend snapshot is available to the auditor.
- Judge visible intent/resolution normally; mark VINGS/Data Fetch Not Applicable.
"""


def resolve_claim_status_card(final_category: str = "", final_sub_category: str = "") -> Tuple[str, str]:
    """Return the Claim Status guidelines and synthetic examples."""
    return CLAIM_STATUS_GUIDELINES, CLAIM_STATUS_EXAMPLES


def build_claim_status_prompt(**kwargs) -> str:
    """Build a Claim Status audit prompt using the master evidence rules."""
    return build_audit_prompt(
        intent_guidelines=CLAIM_STATUS_GUIDELINES,
        few_shot_examples=CLAIM_STATUS_EXAMPLES,
        **kwargs,
    )
