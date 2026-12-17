"""Prompt routing and shared exports; edit master.py or the matching intent file."""
from .master import (POLICY_VERSION, REQUIRED_PARAMETERS, EXCLUDED_PARAMETERS,
                     CRITICAL_TYPES, OUTPUT_CONTRACT, enforce_applicability,
                     NOT_APPLICABLE_AS_YES, build_audit_prompt, format_conversation_for_audit)
from .claim_submission_procedure import build_claim_submission_procedure_prompt
from .vidal_branch_details import build_vidal_branch_details_prompt
from .ecard_request import build_ecard_request_prompt
from .deduction_clarification import build_deduction_clarification_prompt
from .claim_status import build_claim_status_prompt
from .preauth_status import build_preauth_status_prompt
from .preauth_submission_procedure import build_preauth_submission_procedure_prompt
from .agent import build_agent_simplified_prompt
from . import parameters
from .parameters import COGNITIVE, AGENT, normalize_channel, customer_side

# ============================================================================
# 8. Intent selection and prompt routing
# ============================================================================

import re
from typing import Callable, List, Tuple

# Type alias for intent builder functions
PromptBuilder = Callable[..., str]

# Registry mapping: (intent_name, matcher_function, prompt_builder)
INTENT_REGISTRY: List[Tuple[str, Callable[[str, str], bool], PromptBuilder]] = []


def _customer_text(
    summarised_content: str = "",
    original_email: str = "",
    conversation_summary: str = "",
) -> str:
    """Return customer-side text only for semantic prompt selection."""
    summary_customer_side = customer_side(conversation_summary)
    prepared_parts = [part for part in [summarised_content, summary_customer_side] if part]
    if prepared_parts:
        return "\n".join(prepared_parts).lower()
    return (original_email or "").lower()


# Pre-auth IDs look like BLR-1026-PA-0244565 (or the AT variant of the same authorization).
_PREAUTH_ID_RE = re.compile(r"\b[a-z]{3}[\s-]?\d{4}[\s-]?(?:pa|at)[\s-]?\d{5,8}\b")
# A real deduction request; "deductible" (a policy feature) and paying a deductible
# "out of pocket" are not one.
_REAL_DEDUCTION_RE = re.compile(r"deduct(?!ible)|disallow|approved only")
_OUT_OF_POCKET_RE = re.compile(r"out-of-pocket|out of pocket")


def _is_real_deduction_request(text: str) -> bool:
    if _REAL_DEDUCTION_RE.search(text):
        return True
    return bool(_OUT_OF_POCKET_RE.search(text)) and "deductible" not in text


_PREAUTH_STATUS_TERMS = (
    "status", "update", "pending", "follow up", "follow-up", "reminder", "approval letter",
    "authorization letter", "authorisation letter", "final approval", "not approved",
    "not been approved", "payment", "delay", "expedite", "beyond tat", "query replied",
    "waiting", "soft copy",
)
_PREAUTH_PROCEDURE_TERMS = (
    "procedure", "the process", "process to", "process for", "cashless process", "how to",
    "how do i", "how can i", "steps", "formalit", "guidance", "guide", "documents required", "required documents",
    "documents needed", "avail",
)


def _resolve_preauth_builder(text: str) -> PromptBuilder | None:
    """
    Pick the pre-auth status or pre-auth procedure card from customer text.

    Called only for tickets tagged Pre-Auth/Cashless status or procedure. Returns None when
    the text does not clearly ask for either, so the existing routing decides.
    """
    has_id = bool(_PREAUTH_ID_RE.search(text))
    asks_status = any(term in text for term in _PREAUTH_STATUS_TERMS)
    asks_procedure = any(term in text for term in _PREAUTH_PROCEDURE_TERMS)
    if asks_status and (has_id or not asks_procedure):
        return build_preauth_status_prompt
    if asks_procedure:
        return build_preauth_submission_procedure_prompt
    if has_id:
        return build_preauth_status_prompt
    return None


def _resolve_builder_from_customer_text(text: str) -> PromptBuilder | None:
    """
    Select an intent card from the customer request before consulting CRM tags.

    Special/unhandled intents deliberately use the master prompt so a possibly wrong
    CRM tag cannot force the auditor into an unrelated intent card.
    """
    if not text.strip():
        return None

    master_only_terms = [
        "positive feedback",
        "we value your feedback",
        "excellent rating",
        "attested copy",
        "attested letter",
        "vidal stamp",
        "stamped copy",
        "claims dump",
        "claim dump",
        "mis report",
        "bulk data",
        "call me back",
        "callback",
        "link not working",
        "link is not working",
        "portal not working",
        "portal is not working",
        "unable to upload",
        "technical issue",
    ]
    if any(term in text for term in master_only_terms):
        return build_audit_prompt

    if any(term in text for term in ["e-card", "ecard", "health card", "mediclaim card"]):
        return build_ecard_request_prompt
    if any(term in text for term in ["deduct", "disallow", "approved only", "out-of-pocket", "out of pocket"]):
        return build_deduction_clarification_prompt
    if any(term in text for term in [
        "branch address", "courier address", "postal address", "where to send", "branch details",
        "where to submit", "where i need to submit", "where i have to submit", "where should i submit",
        "where can i submit", "where do i submit", "where should i send", "where do i send",
        "where i need to send", "submit the hard cop", "send the hard cop", "submit hard cop",
        "send hard cop", "submit the original", "send the original",
    ]):
        return build_vidal_branch_details_prompt
    if any(term in text for term in ["how to submit", "submission procedure", "submit a claim", "documents required", "claim procedure"]):
        return build_claim_submission_procedure_prompt
    if any(term in text for term in ["claim status", "status of my claim", "track my claim", "any update regarding claim"]):
        return build_claim_status_prompt
    return None


def register_intent(name: str, matcher: Callable[[str, str], bool], builder: PromptBuilder) -> None:
    """
    Registers a specialized intent prompt builder.
    matcher receives (category_lower, subcategory_lower) and returns True if it handles the interaction.
    """
    INTENT_REGISTRY.append((name, matcher, builder))


# -------------------------------------------------------------------------
# Built-in Intent Registrations
# -------------------------------------------------------------------------

def _match_vidal_branch_details(cat: str, sub: str) -> bool:
    return (
        "branch" in sub
        or "branch" in cat
        or "vidal branch" in sub
        or "address" in sub
    )


def _match_claim_submission_procedure(cat: str, sub: str) -> bool:
    return (
        "submission" in sub
        or "procedure" in sub
        or "claim process" in sub
        or "how to claim" in sub
    )


def _match_ecard_request(cat: str, sub: str) -> bool:
    return (
        "ecard" in sub
        or "e-card" in sub
        or "card" in sub
        or "ecard" in cat
        or "membership" in cat
    )


def _match_deduction_clarification(cat: str, sub: str) -> bool:
    """
    Matches both Reimbursement Claim and Cashless Pre-Auth deduction clarification.
    Track detection (Claim vs Preauth) is handled internally by the unified builder.
    """
    return (
        "deduction" in sub
        or "deduction" in cat
        or (
            "clarification" in sub
            and (
                "claim" in cat or "claim" in sub
                or "preauth" in cat or "pre-auth" in cat or "cashless" in cat
            )
        )
    )


def _match_claim_status(cat: str, sub: str) -> bool:
    return (
        "status" in sub
        or "claim" in sub
        or "claim" in cat
    )


def _is_preauth_tag(cat: str, sub: str) -> bool:
    return any(
        term in cat or term in sub
        for term in ["preauth", "pre-auth", "pre auth", "pre-authori", "pre authori", "cashless"]
    )


def _match_preauth_status(cat: str, sub: str) -> bool:
    return _is_preauth_tag(cat, sub) and "status" in sub


def _match_preauth_submission_procedure(cat: str, sub: str) -> bool:
    return _is_preauth_tag(cat, sub) and (
        "procedure" in sub or "submission" in sub or "process" in sub
    )


# Active registrations (order matters — first match wins).
# Pre-auth cards come first: they match only Pre-Auth/Cashless status or procedure tags,
# which the claim cards below would otherwise capture via "status"/"procedure".
register_intent("preauth_status", _match_preauth_status, build_preauth_status_prompt)
register_intent("preauth_submission_procedure", _match_preauth_submission_procedure, build_preauth_submission_procedure_prompt)
register_intent("claim_submission_procedure", _match_claim_submission_procedure, build_claim_submission_procedure_prompt)
register_intent("vidal_branch_details", _match_vidal_branch_details, build_vidal_branch_details_prompt)
register_intent("ecard_request", _match_ecard_request, build_ecard_request_prompt)
register_intent("deduction_clarification", _match_deduction_clarification, build_deduction_clarification_prompt)
register_intent("claim_status", _match_claim_status, build_claim_status_prompt)


def resolve_audit_prompt(
    ticket_id: str,
    final_category: str,
    final_sub_category: str,
    nftr_bool: bool,
    summarised_content: str,
    original_email: str,
    cognitive_reply_display: str,
    common_extracted_details: str = "",
    identifier_context: str = "",
    conversation_summary: str = "",
    cognitive_history: str = "",
    emails_txt: str = "",
    **kwargs
) -> str:
    """
    Dispatches using customer-text semantics first, then category/sub-category as a
    compatibility fallback. This avoids treating the CRM tag under audit as intent ground truth.
    """
    cat_lower = (final_category or "").strip().lower()
    sub_lower = (final_sub_category or "").strip().lower()

    call_kwargs = dict(
        ticket_id=ticket_id,
        final_category=final_category,
        final_sub_category=final_sub_category,
        nftr_bool=nftr_bool,
        summarised_content=summarised_content,
        original_email=original_email,
        cognitive_reply_display=cognitive_reply_display,
        common_extracted_details=common_extracted_details,
        identifier_context=identifier_context,
        conversation_summary=conversation_summary,
        cognitive_history=cognitive_history,
        emails_txt=emails_txt,
        **kwargs
    )

    customer_text = _customer_text(
        summarised_content=summarised_content,
        original_email=original_email,
        conversation_summary=conversation_summary,
    )
    semantic_builder = _resolve_builder_from_customer_text(customer_text)

    # Pre-auth status / procedure: only for tickets carrying those Pre-Auth/Cashless tags, so
    # every other ticket keeps its existing routing. Master-only and real deduction requests still win.
    defer_to_semantic = semantic_builder is build_audit_prompt or (
        semantic_builder is build_deduction_clarification_prompt
        and _is_real_deduction_request(customer_text)
    )
    if (
        (_match_preauth_status(cat_lower, sub_lower)
         or _match_preauth_submission_procedure(cat_lower, sub_lower))
        and not defer_to_semantic
    ):
        preauth_builder = _resolve_preauth_builder(customer_text)
        if preauth_builder is None and semantic_builder is build_deduction_clarification_prompt:
            # Only a "deductible" mention matched the deduction keywords: follow the pre-auth tag.
            preauth_builder = (
                build_preauth_status_prompt if _match_preauth_status(cat_lower, sub_lower)
                else build_preauth_submission_procedure_prompt
            )
        if preauth_builder is not None:
            return preauth_builder(**call_kwargs)

    if semantic_builder is not None:
        return semantic_builder(**call_kwargs)

    for name, matcher, builder in INTENT_REGISTRY:
        if matcher(cat_lower, sub_lower):
            return builder(**call_kwargs)

    # Master fallback prompt
    return build_audit_prompt(**call_kwargs)
