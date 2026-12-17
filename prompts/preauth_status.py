"""Intent-specific audit instructions and synthetic few-shot examples."""
from .master import build_audit_prompt

# ============================================================================
# 9. Pre-authorization (cashless) status guidance and examples
# ============================================================================

from typing import Tuple



PREAUTH_STATUS_GUIDELINES = """
1. Target classification
   - Expected Category: Pre-Authorization/Cashless (or equivalent).
   - Expected SubCategory: Status Request (or Preauth Status).
   - Typical requests: the status of a pre-auth / cashless request, initial or final approval,
     the approval/authorization letter or its soft copy, a follow-up or reminder on a pending
     pre-auth, query-reply or discharge request, a patient waiting at the hospital for approval.
   - Senders are often hospital TPA desks as well as members. Hospitals commonly write "claim
     status", "claim no." or "CCN" for a cashless case; an ID shaped like XXX-MMYY-PA-NNNNNNN is a
     pre-auth number, and an XXX-MMYY-AT-NNNNNNN number with the same digits is the same
     authorization. Do not fail Intent or Tagging only because the customer used the word "claim".

2. Standard status template (this IS a resolution, not a deflection)
   - The bot replies with a table: Pre-Auth ID | Status | Remarks. The reply may appear as JSON
     ("tableRows"/"tableHeaders") or as rendered email text; both are the same templated email.
   - Status values and their standard remarks:
     * Initial / Final request approved: "Please find the Preauthorization Approval Letter attached."
     * Shortfall: "Please refer to the attached Pre-authorization shortfall letter ..."
     * Rejected: "Please refer to the attached Pre-authorization rejection letter ..."
     * Under process: standard pre-auth TAT (initial up to 1 hour, enhancement up to 3 hours).
     * Under investigation / Referred for approval: often with an empty Remarks cell.
   - The referenced letters are attached by the workflow even when the auditor cannot see them.
     Do not fail Complete Resolution because the letter content is not visible.
   - Greeting a hospital name, the sender, or "Sir/Madam" is by design and is not a defect.

3. Complete resolution - lean towards PASS when the status question is answered
   - PASS: the table gives the current status of the pre-auth the customer asked about: the same
     PA/AT number, or, when no number was given, the PA(s) located through the member ID,
     enrollment ID, employee ID or patient name. Extra rows for the same member are acceptable.
   - PASS: a request for the approval/authorization letter or its soft copy, answered with the
     status row whose remark says the letter is attached.
   - PASS: a reminder, follow-up, urgency ("waiting at the hospital", "please expedite") or an
     informational mail ("discharge request sent") answered with the current status. Urgency or
     a follow-up alone does not require NFTR.
   - PASS: "Under investigation" / "Referred for approval" communicated as the current status, even
     with an empty Remarks cell, unless the customer explicitly asked something more (see FAIL).
   - FAIL only for a concrete, quotable gap:
     * The customer named several pre-auths and a requested one is missing from the table.
     * The customer asks something the status table cannot answer and the reply ignores it:
       payment/settlement release or UTR to the hospital answered only with an approval status;
       a breakdown of the amount payable by the patient; an explanation of a delay demanded in a
       formal complaint/escalation; a callback request.
     * The request is not about a pre-auth at all (e.g. a reimbursement or critical-illness
       benefit claim follow-up) and the bot returned unrelated pre-auth rows: Intent = No and
       Complete Resolution = No.
     * After showing the status table, the reply also asks for the pre-auth number (contradiction).
   - Customer-quoted number differs from the table: when the table shows a pre-auth for the same
     patient/member and the quoted number looks invalid or outdated, do not fail automatically;
     note it in remarks and lower confidence. Fail only when the table clearly belongs to another
     patient or ignores a valid quoted pre-auth.

4. Identifiers and lookup
   - A pre-auth number is not required when the member/patient lookup succeeded.
   - VINGS/Data Fetch are Not Applicable in the current no-backend-access audit scope; do not
     declare a shown status correct or hallucinated without backend evidence.

5. Movement
   - Communicating the status can close FTR.
   - FTR/NFTR and NFTR Movement fail only when the request clearly needed team action that a status
     table cannot deliver (payment reconciliation, complaint/escalation handling, manual review of
     newly sent documents the status does not reflect) and cognitive history does not show it.

6. Medical validation
   - Ailment or surgery names in the request do not make it a clinical query: Medical Validation =
     Not Applicable.
"""


PREAUTH_STATUS_EXAMPLES = """
Synthetic calibration examples (not production/audit tickets):

Example A - hospital asks "claim status" for a cashless case (PASS)
- Email from a hospital desk: "Request for claim status, patient <name>, CCN XXX-0826-PA-0000001."
- Reply table: XXX-0826-PA-0000001 | Final request approved | approval letter attached.
- Intent = Yes, Tagging = Yes (a CCN/PA case is a pre-auth status request), Complete Resolution =
  Yes, FTR/NFTR = Yes. Medical = Not Applicable.

Example B - no pre-auth number, lookup by member (PASS)
- Member: "Enrollment ID <id>. Please share final approval status of my pre-auths dated 7th and
  9th; they are beyond TAT."
- Reply lists three PA rows for that member (one Initial approved, two Final approved), each with
  the approval letter. The requested pre-auths are covered; extra rows are fine. PASS.

Example C - under process / investigation (PASS)
- "Patient waiting since 1 pm, please update cashless approval." Reply: Under process with the
  standard 1-hour / 3-hour TAT. PASS; urgency alone does not require NFTR.
- "Status of pre-auth XXX-0626-PA-0000002?" Reply: Under investigation, Remarks empty. The current
  status is communicated: PASS (mention the empty remark in ai_remarks only if relevant).

Example D - letter / soft-copy request (PASS)
- Hospital: "Kindly share the cashless authorization letter for <patient>, PA XXX-0626-PA-0000003."
- Reply: the PA row, Final request approved, "Approval Letter attached". PASS.

Example E - approval and rejection both quoted (PASS)
- Member: "I received an approval for PA-...0054 and a rejection for PA-...0045. What is the final
  status?" Reply shows both rows: ...0054 Final request approved, ...0045 Rejected, letters attached.
- Both quoted pre-auths are answered with their statuses. PASS.

Example F - payment question answered only with approval status (FAIL)
- Hospital: "Required payment status for CCN XXX-0725-PA-0000004 (patient discharged)."
- Reply: Final request approved, approval letter attached. Approval is not payment; the payment /
  release question is unanswered. Intent = Yes, Complete Resolution = No.

Example G - patient-payable amount breakdown (FAIL)
- Hospital: "Approved Rs 21,324 of Rs 36,536. Please give details of the amount to be collected
  from the patient." Reply: status row only. The breakdown question is ignored:
  Complete Resolution = No.

Example H - not a pre-auth request (FAIL)
- Member follows up on a critical-illness benefit claim for which documents were submitted. The
  reply returns unrelated pre-auth rows (one rejected, one approved). Intent = No, Complete
  Resolution = No, Tagging = No.

Example I - informational mail (PASS)
- Hospital: "Discharge request for <patient>, PA XXX-0926-PA-0000005, sent for Rs 2,28,253."
  Reply: Under process with TAT. No question was left unanswered: PASS.
"""


def resolve_preauth_status_card(final_category: str = "", final_sub_category: str = "") -> Tuple[str, str]:
    """Return the Preauth Status guidelines and synthetic examples."""
    return PREAUTH_STATUS_GUIDELINES, PREAUTH_STATUS_EXAMPLES


def build_preauth_status_prompt(**kwargs) -> str:
    """Build a Preauth Status audit prompt using the master evidence rules."""
    return build_audit_prompt(
        intent_guidelines=PREAUTH_STATUS_GUIDELINES,
        few_shot_examples=PREAUTH_STATUS_EXAMPLES,
        **kwargs,
    )
