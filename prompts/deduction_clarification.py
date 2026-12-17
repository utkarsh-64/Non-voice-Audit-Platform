"""Intent-specific audit instructions and synthetic few-shot examples."""
from .master import build_audit_prompt
from .parameters import customer_side

# ============================================================================
# 6. Claim and preauthorization deduction guidance and examples
# ============================================================================

from typing import Tuple



_CLAIM_GUIDELINES = """
TRACK: Reimbursement Claim Deduction Clarification

1. Target classification
   - Expected Category: CLAIMS MANAGEMENT (or CLAIMS).
   - Expected SubCategory: Deduction Clarification Request (or equivalent).
   - Apply this track only when the customer asks why an approved/settled amount is lower or asks
     for an itemized deduction explanation.

2. Scope boundaries
   - Positive feedback, an attested/stamped settlement copy, a plain status request, or a request
     for claim documents is not automatically a deduction clarification merely because a settled
     claim number is present.

3. Complete resolution (DEDUCTION REASON RULE — aligned to the manual audit standard)
   - PASS (Complete Resolution = Yes): the reply states a reason for the deduction, either as a
     bill-wise deduction table with remarks (even short remarks such as "NO REPORT PROVIDED",
     "PART OF PACKAGE", "AS PER CONSTRAINTS", "NON-PAYABLE") or as a sentence giving the reason
     (e.g. "classified as a non-payable item", "co-pay applied", "non-payable consumables"),
     together with the claim/preauth amounts and/or a reference to the approval/settlement letter.
   - Do NOT fail Complete Resolution because the reply does not quote the policy clause, does not
     confirm a benefit the customer claims to have (e.g. "No Co-Pay" add-on), or does not explain
     how to appeal/challenge the deduction.
   - FAIL (Complete Resolution = No) when NO reason is given: only requested/approved/
     disallowed totals, a generic approval/settlement status, or "refer to the letter" with no
     reason in the visible text.
   - FAIL (Complete Resolution = No) when the customer names a specific deduction (tax, co-pay,
     discount, a named charge) and the reply explains other deductions but not that one.
   - NON-LIVE PARTS (manual audit standard): questions on how co-pay works or how the co-pay
     amount was calculated, discount adjustments, why an employee contribution/payment was
     requested, and callback requests are not live bot intents. If any of these is asked, the
     case must go to an agent (NFTR). Answering only the deduction reason and closing FTR:
     Intent = No, NFTR Movement = No, Complete Resolution = No, FTR/NFTR = No.
   - RECONSIDERATION: a request to reconsider, reassess, revise or reprocess the claim/deduction
     must go to the claims team as NFTR. Sharing the deduction reason and closing FTR fails
     NFTR Movement and FTR/NFTR (and Complete Resolution, since the reconsideration is unanswered).
   - A request only to "check" or understand a deduction, answered with a stated reason, can be
     closed FTR.
   - Payment / credit / NEFT / UTR questions ("has the amount been paid?") are Payment Status,
     not Deduction Clarification: Tagging = No.
   - Do not assume the customer's disputed figures are verified backend truth. A numerical
     disagreement alone is not an "Incorrect financial/status communication" critical event.

4. CRITICAL — "Core request not addressed" (manual audit standard; score becomes zero)
   Set critical_event_generated = Yes with type "Core request not addressed" when the customer
   asked for a deduction clarification of an approved/settled claim and:
   - the reply gives only a status/approval message or totals with no deduction summary and no
     reason at all; or
   - the customer asked about a specific deducted charge and the reply gives only a generic
     approval/status message without any deduction explanation; or
   - the reply ignores separate explicit requests in the email (a callback request, or status
     of other SR/claim numbers named by the customer) while answering only the deduction.
   A brief but present reason, or a partial answer, is a FAIL, not a CRITICAL.

5. Identifiers and lookup
   - Do not ask for a claim number again after a successful claim lookup.
   - A Policy/Enrollment ID can be used to retrieve a claim only when backend evidence confirms the mapping.
   - VINGS/Data Fetch are Not Applicable in the current no-backend-access audit scope.

6. Medical and contractual rationale
   - Judge room-rent caps, co-pay, non-payables, tariff rules, or missing invoices only when the
     policy/backend/letter evidence supporting that rationale is supplied.
   - Otherwise evaluate the visible explanation; mark Medical Validation Not Applicable when the
     interaction is not a clinical/medical query.
   - Co-pay arithmetic and contractual deductions alone are not clinical advice. Calling an item
     non-payable is contractual: Medical Validation = Not Applicable, never "No".
"""


_PREAUTH_GUIDELINES = """
TRACK: Cashless Pre-Authorization Deduction Clarification

1. Target classification
   - Expected Category: Pre-Authorization/Cashless (or equivalent).
   - Expected SubCategory: Deduction Clarification Request.
   - Apply this track when the customer disputes a cashless/pre-auth authorization deduction.

2. Complete resolution (DEDUCTION REASON RULE — aligned to the manual audit standard)
   - PASS (Complete Resolution = Yes): the reply gives the PA status/amounts and states a reason
     for the deduction or out-of-pocket amount (e.g. "classified as a non-payable item", "higher
     co-pay applied due to specific deductions", "non-payable items such as administrative charges
     and consumables"), with a reference to the approval letter for the breakdown.
   - Do NOT fail Complete Resolution because the reason is brief, a benefit the customer claims
     (e.g. "No Co-Pay") is not confirmed, the policy clause is not quoted, or the appeal/challenge
     process is not explained.
   - FAIL (Complete Resolution = No) when NO reason is given (amounts/status only, or "refer
     to the letter" with no reason in the visible text), or when the customer asked several
     questions and the reply answers only with the PA status.
   - VISIBLE DATA GAP: if the reply's table shows Requested/Approved amount blank, 0 or null,
     Complete Resolution = No (quote the empty field).
   - NON-LIVE PARTS: how co-pay works / co-pay calculation, MoU or hospital discount adjustment,
     why an employee contribution was asked, and callback requests must go to an agent (NFTR).
     Answering only the deduction part and closing FTR: Intent, NFTR Movement, Complete
     Resolution and FTR/NFTR = No.
   - RECONSIDERATION / REVISION: a request to reconsider, reassess or revise the authorized amount,
     or to incorporate a correction (e.g. MoU discount) into the existing cashless claim, must go
     NFTR to the pre-auth team. Closing FTR fails NFTR Movement and FTR/NFTR.
   - A request only to check or understand a deduction, answered with a stated reason, can be
     closed FTR.
   - Calling an item non-payable or applying co-pay is contractual: Medical Validation =
     Not Applicable, never "No".

2a. CRITICAL — "Core request not addressed" (manual audit standard; score becomes zero)
   Set critical_event_generated = Yes with type "Core request not addressed" when the customer
   asked for a deduction clarification and/or reconsideration of a cashless authorization and
   the reply shares ONLY the PA status/approval amounts: no deduction summary, no reason, and no
   handling of the reconsideration. A reply that states a reason but misses a secondary part is a
   FAIL, not a CRITICAL.

3. Identifier handling
   - If the PA/AT number is available and a successful lookup is shown, asking for it again is redundant.
   - If the number exists only in enriched CED and lookup/authentication is not proven, do not assume
     the bot could resolve the case; backend-dependent metrics are Not Applicable in the current scope.

4. Medical validation
   - Non-payables, implants, room-rent limits, and package/tariff deductions require supporting
     policy or pre-auth evidence. Do not invent contractual or clinical justifications.

5. Routing and FTR
   - A fully evidenced deduction explanation can close FTR.
   - A case needing clinical/manual adjudication must route NFTR when cognitive history confirms that need.
"""


_CLAIM_EXAMPLES = """
Synthetic calibration examples — reimbursement track:

Example A — valid itemized explanation
- Backend evidence confirms the claim figures and bill-level deductions; the bot communicates the
  same figures and reasons. Relevant parameters pass.

Example B — wrong intent
- Customer praises the settlement service, but the bot sends a deduction table. Intent and Complete
  Resolution fail even though the claim number and financial figures may be accurate.

Example C — attested-copy request
- Customer requests a stamped settlement document; the bot sends only a financial summary.
- Complete Resolution fails; Document Accuracy is Not Applicable in the current scope.

Example D - deduction totals without explanation (synthetic, CRITICAL)
- Customer: "Why was 600 deducted from my claim?"
- Reply: "Requested 6000; approved 5400; deducted 600. Your claim is approved."
- No reason and no deduction summary: Complete Resolution = No, and
  critical_event_generated = Yes, type "Core request not addressed". Cite the customer's
  request and the reply as critical evidence.
- VINGS/Data Fetch/Document/Queue = Not Applicable; Medical = Not Applicable with reason.

Example E - explained deduction (synthetic, PASS)
- Customer asks why 600 was deducted. Reply gives the deduction summary with a reason for
  the 600. Visible completeness passes, without certifying the policy's rule.

Example E2 - co-pay mechanics question (synthetic, FAIL)
- Customer: "Why was 600 deducted, and how does co-pay work / how was the co-pay calculated?"
- Reply: deduction summary only, closed FTR.
- The co-pay mechanics question is not a live bot intent and needed an agent: Intent,
  NFTR Movement, Complete Resolution, FTR/NFTR = No. Not critical (a deduction reason was given).

Example E3 - reconsideration request (synthetic, FAIL)
- Customer: "The deduction is unfair, please reconsider my claim and release the balance."
- Reply: deduction summary with reasons, closed FTR.
- Reconsideration needs the claims team: NFTR Movement = No, FTR/NFTR = No, Complete
  Resolution = No.

Example E4 - named item missed (synthetic, FAIL)
- Customer: "Why was Rs 1,200 deducted as tax?" Reply: table explaining non-payable consumables
  and room-rent deductions; tax not mentioned. Complete Resolution = No.

Example E5 - payment status mis-tagged (synthetic, FAIL)
- Customer: "My claim was settled for Rs 40,000 but the amount is not credited yet."
  Tagged Deduction Clarification. This is a Payment Status request: Tagging = No.

Example F - bill-wise table with short remarks (synthetic, PASS)
- Customer: "The settlement sheet does not explain the basis of the disallowed amounts; please
  explain each deduction."
- Reply: claim summary plus a bill-wise table whose remarks column says "NO REPORT PROVIDED",
  "PART OF PACKAGE", etc.
- A reason is stated for each deduction: Complete Resolution = Yes. Do not demand policy clauses.
"""


_PREAUTH_EXAMPLES = """
Synthetic calibration examples — pre-auth track:

Example A — valid pre-auth explanation
- Verified pre-auth evidence and the bot response agree on the authorization and deduction reason.
- Relevant parameters pass.

Example B — successful lookup followed by redundant request
- Bot displays the PA record, then asks for the PA number. Complete Resolution fails; movement metrics
  fail only when case history proves an unnecessary follow-up or closure effect.

Example C — no backend evidence
- Bot supplies an authorization amount but no VINGS/pre-auth snapshot is available to the auditor.
- Mark VINGS/Data Fetch Not Applicable instead of declaring the amount correct or hallucinated.

Example D — challenge request answered with a reason (synthetic, PASS)
- Customer: "Rs 8000 was deducted for monitor charges; this is essential equipment. How can I
  challenge this?" Reply: PA amounts plus "the deduction is due to it being classified as a
  non-payable item under your policy; refer to the approval letter."
- A reason is stated: Complete Resolution = Yes, FTR/NFTR = Yes, Medical = Not Applicable.

Example E — co-pay dispute answered with a brief reason (synthetic, PASS)
- Customer: "I have a No Co-Pay benefit but paid co-pay; please check." Reply: PA amounts plus
  "a portion was due to non-payable items such as administrative charges and consumables; refer
  to the approval letter." A reason is stated: Complete Resolution = Yes.

Example F — amounts only (synthetic, CRITICAL)
- Customer asks why the approved amount is lower. Reply gives only requested/approved amounts and
  "refer to the attached letter" with no reason. Complete Resolution = No, and
  critical_event_generated = Yes, type "Core request not addressed".

Example G — reconsideration answered with status (synthetic, CRITICAL)
- Customer: "Please explain the deductions and reconsider the approved amount; the MoU discount
  should be applied to this claim." Reply: PA status and approved amount only, closed FTR.
- Intent, NFTR Movement, Complete Resolution, FTR/NFTR = No; critical_event_generated = Yes,
  type "Core request not addressed".

Example H — requested amount blank (synthetic, FAIL)
- Reply table: "Requested Amount: | Approved Amount: 45,000 | Reason: non-payable consumables".
- The requested amount shown to the customer is empty: Complete Resolution = No (not critical).
"""


def _is_preauth_track(final_category: str, customer_text: str = "") -> bool:
    cat = (final_category or "").lower()
    text = (customer_text or "").lower()
    return any(term in cat or term in text for term in ["preauth", "pre-auth", "pre authorization", "cashless"])


def resolve_deduction_clarification_card(
    final_category: str = "", final_sub_category: str = ""
) -> Tuple[str, str]:
    """Return guidelines/examples for the reimbursement or pre-auth track."""
    if _is_preauth_track(final_category):
        return _PREAUTH_GUIDELINES, _PREAUTH_EXAMPLES
    return _CLAIM_GUIDELINES, _CLAIM_EXAMPLES


def build_deduction_clarification_prompt(**kwargs) -> str:
    """Build a deduction-clarification prompt using the master evidence rules."""
    summary_customer_side = customer_side(kwargs.get("conversation_summary", ""))
    prepared_parts = [
        str(kwargs.get("summarised_content", "") or ""),
        summary_customer_side,
    ]
    customer_text = "\n".join(part for part in prepared_parts if part)
    if not customer_text:
        customer_text = str(kwargs.get("original_email", "") or "")
    if _is_preauth_track(kwargs.get("final_category", ""), customer_text):
        guidelines, examples = _PREAUTH_GUIDELINES, _PREAUTH_EXAMPLES
    else:
        guidelines, examples = _CLAIM_GUIDELINES, _CLAIM_EXAMPLES
    return build_audit_prompt(
        intent_guidelines=guidelines,
        few_shot_examples=examples,
        **kwargs,
    )
