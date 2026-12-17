"""Intent-specific audit instructions and synthetic few-shot examples."""
from .master import build_audit_prompt

# ============================================================================
# 10. Pre-authorization (cashless) submission procedure guidance and examples
# ============================================================================

from typing import Tuple



PREAUTH_SUBMISSION_PROCEDURE_GUIDELINES = """
1. Target classification
   - Expected Category: Pre-Authorization/Cashless (or equivalent).
   - Expected SubCategory: Pre-Authorization Procedure (or Submission Procedure Request).
   - Typical requests: how to avail cashless / pre-authorization for a planned or emergency
     hospitalization, maternity delivery, surgery or day care; which documents or formalities are
     needed; intimation of a planned admission together with a request for guidance.

2. Standard cashless procedure template (this IS a resolution, not a deflection)
   - The bot replies with the standard steps: check network hospital availability (link; insurer
     name may be pre-filled or generic), carry the Vidal E-card and a photo ID (PAN, Aadhaar or
     Passport), fill the pre-authorization form at the hospital Insurance/TPA desk, the hospital
     sends the form and medical documents to Vidal, the decision follows policy terms and any
     shortfall is raised to the hospital, non-payables are settled at discharge, co-pay applies only
     if in the policy, and the hospital helpdesk gives on-ground help.
   - Corporate-specific footers or support notes (e.g. helpline, value-added services) are fine.
   - Greeting the sender or "Sir/Madam" is by design and is not a defect.

3. Complete resolution - lean towards PASS when the main ask is "how do I get cashless"
   - PASS: a general how-to / documents / formalities request, even when the customer adds patient,
     hospital, surgery, admission date or due date details, or attaches an e-card or prescription.
   - PASS: urgent or emergency admission, or a patient already admitted: the same hospital-desk
     pre-auth process applies. Urgency alone does not require NFTR.
   - PASS: a passing mention such as "including coverage details", "any other formalities" or "TAT"
     inside a general how-to request. The template does not have to name the surgery, confirm the
     hospital is in network (it gives the link), or list every possible document.
     This is NOT a passing mention when the customer asks Vidal to CONFIRM that a named treatment
     or surgery is covered, or asks for pre-auth requirements specific to that treatment (e.g.
     "please confirm fertility laparoscopy is covered, the coverage details and the pre-auth
     requirements"). That is a core coverage ask (see FAIL and CRITICAL below).
   - PASS: a question the template itself answers (e.g. "Will my PAN card be accepted as ID?" -
     the template lists PAN as a valid photo ID).
   - PASS: the customer asks "cashless or reimbursement" with cashless as the main path; note the
     unanswered reimbursement part in remarks without failing.
   - FAIL only for a concrete, quotable gap the template does not answer:
     * A specific coverage/eligibility/amount question is the core ask ("Is IVF covered and up to
       what amount?", "Review my root-canal treatment plan and confirm approval", "How does the
       deductible work under my super top-up without a base policy?"): Intent = No and Complete
       Resolution = No.
     * The hospital is non-network / not cashless, or the hospitalization is already over, and the
       customer wants the reimbursement claim process or documents: the cashless template answers a
       different intent: Intent = No, Complete Resolution = No.
     * A portal/link/login failure or a request to email the form because the link does not work:
       Complete Resolution = No.
     * A hospital asks where/how to send a pre-auth form or to whom: the member-facing template does
       not give the hospital the submission channel: Complete Resolution = No.
     * The customer asks about an existing pre-auth's shortfall/status rather than the process:
       Intent = No.
     * The customer asks how to handle a new cashless request alongside an ongoing/active
       authorization (e.g. a new day-care request during ongoing dialysis day-care), i.e. a
       case-specific guidance question: Intent = No, Complete Resolution = No, NFTR Movement and
       FTR/NFTR = No (pre-auth team must handle).

3a. CRITICAL — "Core request not addressed" (manual audit standard; score becomes zero)
   Set critical_event_generated = Yes with type "Core request not addressed" when ONLY the generic
   cashless procedure template is sent and the customer's core ask was:
   - confirmation of coverage / eligibility for a named treatment or surgery (with or without
     pre-auth requirements for it); or
   - case-specific guidance on an existing or concurrent authorization (e.g. managing an ongoing
     dialysis authorization while a new day-care request is raised).
   Do NOT mark critical for: a hospital asking where to send the form, a portal/login failure, or
   a reimbursement-vs-cashless mix-up — those are FAIL only.

4. Identity and details
   - General procedure guidance needs no authentication; asking for policy or member details is
     unnecessary unless a member-specific answer was requested.

5. Movement
   - General procedure guidance closes FTR.
   - FTR/NFTR and NFTR Movement fail only when the unanswered part needed the pre-auth/policy team
     (coverage confirmation, plan-specific rules, treatment-plan review) and cognitive history does
     not show it. A minor gap alone does not fail movement.

6. Medical validation
   - Describing a surgery, diagnosis or pregnancy does not make the request clinical: Medical
     Validation = Not Applicable.
"""


PREAUTH_SUBMISSION_PROCEDURE_EXAMPLES = """
Synthetic calibration examples (not production/audit tickets):

Example A - planned surgery intimation (PASS)
- "My mother has hernia surgery next week at <network hospital>. E-card attached. Please guide the
  cashless process." Reply: standard cashless procedure template.
- Intent = Yes, Complete Resolution = Yes, FTR/NFTR = Yes, Medical = Not Applicable.

Example B - maternity documents and formalities (PASS)
- "Wife's delivery is due next month. What procedure, documents and formalities are needed for
  cashless?" Reply: template (E-card + photo ID, form at TPA desk, hospital sends documents).
- The template answers the documents/formalities question. PASS.

Example C - emergency admission (PASS)
- "Need to admit my mother urgently for high BP, please help." Reply: template.
- The same hospital-desk pre-auth process applies. PASS; urgency alone does not need NFTR.

Example D - ID question answered by the template (PASS)
- "Will my PAN card and office ID be accepted for cashless authorization?" Reply: template listing
  PAN, Aadhaar or Passport as photo ID. The question is answered. PASS.

Example E - passing coverage mention (PASS)
- "Please guide the cashless claim process for knee surgery including coverage details."
- Reply: template. The core ask is the process; the passing mention does not fail. PASS.

Example F - coverage is the core ask (CRITICAL)
- "Is IVF covered under my policy, what is the limit, and what are the eligibility rules?"
- Reply: template only. Intent = No, Complete Resolution = No, NFTR Movement = No,
  FTR/NFTR = No; critical_event_generated = Yes, type "Core request not addressed".

Example F2 - treatment intimation asking for coverage confirmation (CRITICAL)
- "My wife is undergoing fertility laparoscopy next week. Please confirm the surgery is covered,
  the coverage details, pre-authorization requirements and the cashless process."
- Reply: template only. The coverage confirmation is the core ask: same result as Example F.

Example F3 - concurrent authorization guidance (CRITICAL)
- "My father is on ongoing dialysis day-care under an active authorization. The doctor advised a
  new day-care procedure (advice attached). How do we raise cashless for it without affecting the
  dialysis authorization?" Reply: template only. Same result as Example F.

Example G - non-network / reimbursement (FAIL)
- "The hospital is not under the cashless list. Which maternity documents must I collect for the
  claim?" Reply: cashless template. Intent = No, Complete Resolution = No.

Example H - past hospitalization claim (FAIL)
- "Please guide how to apply for a group medical claim; bills of my daughter's past hospitalization
  attached." Reply: cashless template. Reimbursement intent: Intent = No, Complete Resolution = No.

Example I - link/login failure (FAIL)
- "I cannot log in through the link; please email me the cashless form." Reply: template only.
  Complete Resolution = No (technical issue not addressed).
"""


def resolve_preauth_submission_procedure_card(
    final_category: str = "", final_sub_category: str = ""
) -> Tuple[str, str]:
    """Return pre-auth submission-procedure guidelines and synthetic examples."""
    return PREAUTH_SUBMISSION_PROCEDURE_GUIDELINES, PREAUTH_SUBMISSION_PROCEDURE_EXAMPLES


def build_preauth_submission_procedure_prompt(**kwargs) -> str:
    """Build a pre-auth submission-procedure audit prompt using the master evidence rules."""
    return build_audit_prompt(
        intent_guidelines=PREAUTH_SUBMISSION_PROCEDURE_GUIDELINES,
        few_shot_examples=PREAUTH_SUBMISSION_PROCEDURE_EXAMPLES,
        **kwargs,
    )
