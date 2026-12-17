"""Single registry of audit parameters for Cognitive-replied and Agent-replied cases.

Every case is audited for one reply channel:
  Cognitive  the reply was sent by the Cognitive bot
  Agent      the reply was sent by a human agent

A parameter is common (audited for both channels, one shared column), Cognitive-only, or
Agent-only. A parameter that does not belong to the case's channel is not asked of the model
and is left out of the score. Its stored value depends on the case's channel
(NOT_AUDITED_VALUE): on a Cognitive case the Agent-only columns are "Yes"
(forced_yes_columns); on an Agent case the Cognitive-only columns are left empty / NULL
(blank_columns).

Per channel, a parameter has:
  name      display name used in prompts, remarks and reports
  weight    share of the quality score (weighted parameters only)
  rule      required     the model must judge it (Yes / No / Not Evaluated)
            conditional  Not Applicable is allowed with a reason
            excluded     outside the current audit scope: always Not Applicable
  severity  weighted     counts towards the weighted score
            fatal        no weight; a No sets the case score to 0 (status CRITICAL)

Agent cases also carry the Co Pilot section (COPILOT_FIELDS): informational text fields with
0% weight, empty on Cognitive cases.

Storage names (OUTPUT_FIELDS, InfoField.field): the ai_non_voice_audit table and the Excel report
use the Salesforce case_audit__c field names with "__c" replaced by "_generated". A common
parameter has one Salesforce field per channel (cog_* for Cognitive), so it is stored in two
columns. The internal column names (Parameter.column) are what the prompts, the model's JSON,
parsing, scoring and checkpoints use; they are renamed only when the output table is built.

Edit weights and names here; helper.py, the prompts and the reports are built from this file.
"""
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

COGNITIVE = "Cognitive"
AGENT = "Agent"
CHANNELS = (COGNITIVE, AGENT)

REQUIRED, CONDITIONAL, EXCLUDED = "required", "conditional", "excluded"
WEIGHTED, FATAL = "weighted", "fatal"

# Agent weights (official Agent Audit sheet, total 100):
#   Email Opening      Salutation 10, Addressed Customer Concern 10                      = 20
#   Email Etiquettes   Grammatical Errors / Sentence Construction 10, Jargon / Slang 10  = 20
#   Process Followed   Followed Up with Correct Department 10, Escalation Matrix 10,
#                      Tagging 8, Follow-up Gap / TAT 8                                  = 36
#   Closing            Closing / Signature 8, FTR 8, Complete & Relevant Information 8   = 24
#   Fatal Errors       0 each: any fatal No sets the overall score to 0%
AGENT_FATAL_WEIGHT = 0
_AF = AGENT_FATAL_WEIGHT

# The Agent parameter judged from response timestamps and the TAT target. Without that data the
# parameter is set to Not Applicable in code (see helper.scope_exclusions).
TIMING_COLUMN = "followup_tat_generated"


@dataclass(frozen=True)
class Spec:
    name: str
    weight: float = 0
    rule: str = REQUIRED
    severity: str = WEIGHTED


@dataclass(frozen=True)
class Parameter:
    column: str
    scope: str                      # 'common', 'cognitive' or 'agent'
    cognitive: Optional[Spec] = None
    agent: Optional[Spec] = None

    @property
    def key(self) -> str:
        """Key used in parameter_remarks / parameter_evidence (column without _generated)."""
        return self.column[:-len("_generated")]

    def spec(self, channel: str) -> Optional[Spec]:
        return self.agent if channel == AGENT else self.cognitive


# Order = output column order.
PARAMETERS: Tuple[Parameter, ...] = (
    # ---- Common (one column, evaluated for both channels) ------------------------------------
    Parameter("intent_identification_generated", "common",
              cognitive=Spec("Intent Identification", 15),
              agent=Spec("Addressed Customer Concern", 10)),
    Parameter("nftr_movement_accuracy_generated", "common",
              cognitive=Spec("NFTR Movement Accuracy", 15),
              agent=Spec("Followed Up with Correct Department", 10, CONDITIONAL)),
    Parameter("tagging_accuracy_generated", "common",
              cognitive=Spec("Tagging Accuracy", 10),
              agent=Spec("Tagging (Category & Sub Category)", 8)),
    Parameter("complete_resolution_provided_generated", "common",
              cognitive=Spec("Complete Resolution Provided", 10),
              agent=Spec("Correct & Complete Resolution", _AF, REQUIRED, FATAL)),
    # ---- Cognitive-only ---------------------------------------------------------------------
    Parameter("document_accuracy_validation_generated", "cognitive",
              cognitive=Spec("Document Accuracy Validation", 10, EXCLUDED)),
    Parameter("vings_api_fetch_generated", "cognitive",
              cognitive=Spec("VINGS API Fetch Validation", 10, EXCLUDED)),
    # ---- Common ----------------------------------------------------------------------------
    Parameter("data_fetch_validation_generated", "common",
              cognitive=Spec("Data Fetch Validation", 5, EXCLUDED),
              agent=Spec("Complete & Relevant Information", 8)),
    # ---- Cognitive-only ---------------------------------------------------------------------
    Parameter("queue_routing_generated", "cognitive",
              cognitive=Spec("Queue Routing", 10, EXCLUDED)),
    Parameter("medical_validation_generated", "cognitive",
              cognitive=Spec("Medical Validation", 10, CONDITIONAL)),
    Parameter("ftr_nftr_accuracy_generated", "cognitive",
              cognitive=Spec("FTR / NFTR Accuracy", 5)),
    # ---- Agent-only: weighted (Quality Parameter Checklist 1-11) -----------------------------
    Parameter("salutation_generated", "agent",
              agent=Spec("Salutation", 10)),
    Parameter("grammar_sentence_construction_generated", "agent",
              agent=Spec("Grammatical Errors / Sentence Construction", 10)),
    Parameter("jargon_slang_generated", "agent",
              agent=Spec("Used Jargon / Slang", 10)),
    Parameter("escalation_matrix_generated", "agent",
              agent=Spec("Escalation Matrix Followed", 10, CONDITIONAL)),
    Parameter(TIMING_COLUMN, "agent",
              agent=Spec("Follow-up Gap / TAT Followed", 8, CONDITIONAL)),
    Parameter("closing_signature_generated", "agent",
              agent=Spec("Closing of the Mail / Signature", 8)),
    Parameter("first_time_response_generated", "agent",
              agent=Spec("FTR (First Time Response)", 8)),
    # ---- Agent-only: fatal, 0% weight (Quality Parameter Checklist 18-22; Yes = no fatal error)
    Parameter("acknowledgement_generated", "agent",
              agent=Spec("Acknowledgement Done", _AF, REQUIRED, FATAL)),
    Parameter("accountability_generated", "agent",
              agent=Spec("Took Accountability", _AF, REQUIRED, FATAL)),
    Parameter("process_adherence_generated", "agent",
              agent=Spec("Process Adherence / Appropriate Actions Taken", _AF, REQUIRED, FATAL)),
    Parameter("resolution_in_mail_generated", "agent",
              agent=Spec("Addressed Customer's Resolution in Mail", _AF, REQUIRED, FATAL)),
)

BY_COLUMN: Dict[str, Parameter] = {p.column: p for p in PARAMETERS}
ALL_COLUMNS: List[str] = [p.column for p in PARAMETERS]


# ============================================================================
# Channel helpers
# ============================================================================

def normalize_channel(value: Any) -> str:
    """Agent for 'agent' / 'human' / 'manual' style values; Cognitive otherwise (default)."""
    text = str(value or "").strip().lower()
    if text in ("", "nan", "none", "null"):
        return COGNITIVE
    return AGENT if any(term in text for term in ("agent", "human", "manual")) else COGNITIVE


def other_channel(channel: str) -> str:
    return COGNITIVE if channel == AGENT else AGENT


def parameters_for(channel: str) -> List[Parameter]:
    """Parameters audited for this channel, in output order."""
    return [p for p in PARAMETERS if p.spec(channel) is not None]


def columns_for(channel: str) -> List[str]:
    return [p.column for p in parameters_for(channel)]


# What the other channel's own parameter columns hold for a case of this channel.
# Cognitive case: the Agent-only columns are Yes. Agent case: the Cognitive-only columns are
# empty (None -> blank in Excel, NULL in MySQL).
NOT_AUDITED_VALUE: Dict[str, Optional[str]] = {COGNITIVE: "Yes", AGENT: None}


def not_audited_columns(channel: str) -> List[str]:
    """The other channel's own parameters: not asked of the model, not scored."""
    return [p.column for p in PARAMETERS if p.spec(channel) is None]


def not_audited_value(channel: str) -> Optional[str]:
    """Value stored in not_audited_columns(channel): "Yes", or None (empty)."""
    return NOT_AUDITED_VALUE[normalize_channel(channel)]


def forced_yes_columns(channel: str) -> List[str]:
    """Not-audited parameters stored as Yes for this channel (Agent-only columns on a Cognitive case)."""
    return not_audited_columns(channel) if not_audited_value(channel) == "Yes" else []


def blank_columns(channel: str) -> List[str]:
    """Not-audited parameters left empty for this channel (Cognitive-only columns on an Agent case)."""
    return not_audited_columns(channel) if not_audited_value(channel) is None else []


def _columns_where(channel: str, rule: Optional[str] = None, severity: Optional[str] = None) -> frozenset:
    return frozenset(
        p.column for p in parameters_for(channel)
        if (rule is None or p.spec(channel).rule == rule)
        and (severity is None or p.spec(channel).severity == severity)
    )


def excluded_columns(channel: str) -> frozenset:
    return _columns_where(channel, rule=EXCLUDED)


def required_columns(channel: str) -> frozenset:
    return _columns_where(channel, rule=REQUIRED)


def conditional_columns(channel: str) -> frozenset:
    return _columns_where(channel, rule=CONDITIONAL)


def fatal_columns(channel: str) -> frozenset:
    return _columns_where(channel, severity=FATAL)


def display_name(column: str, channel: str) -> str:
    param = BY_COLUMN[column]
    spec = param.spec(channel) or param.spec(other_channel(channel))
    return spec.name


def scored_parameters(channel: str) -> List[Tuple[str, str, float]]:
    """(column, display name, weight) for every parameter that counts in the channel's score."""
    return [(p.column, p.spec(channel).name, p.spec(channel).weight)
            for p in parameters_for(channel) if p.spec(channel).weight]


def forced_yes_remark(channel: str) -> str:
    return f"Not applicable to {channel} replies (audited only for {other_channel(channel)} replies)."


# ============================================================================
# Storage columns: Salesforce case_audit__c field names ("__c" -> "_generated")
# ============================================================================
# (output column, internal column, channel). Order = output column order.
# Names are kept exactly as Salesforce has them, including its truncations
# (grammatical_errors_sentence_constructio, took_accountability_for_resolving_the_cu,
# process_adherence_appropriate_actions_t). The values are unchanged: Yes means the check
# passed, so for acknowledgement_not_done_generated Yes means the acknowledgement WAS done.
OUTPUT_FIELDS: Tuple[Tuple[str, str, str], ...] = (
    # ---- Cognitive (cog_*) ------------------------------------------------------------------
    ("cog_intent_identification_generated", "intent_identification_generated", COGNITIVE),
    ("cog_nftr_movement_accuracy_generated", "nftr_movement_accuracy_generated", COGNITIVE),
    ("cog_tagging_accuracy_generated", "tagging_accuracy_generated", COGNITIVE),
    ("cog_complete_resolution_provided_generated", "complete_resolution_provided_generated", COGNITIVE),
    ("cog_document_accuracy_validation_generated", "document_accuracy_validation_generated", COGNITIVE),
    ("cog_vings_api_fetch_generated", "vings_api_fetch_generated", COGNITIVE),
    ("cog_data_fetch_validation_generated", "data_fetch_validation_generated", COGNITIVE),
    ("cog_queue_routing_generated", "queue_routing_generated", COGNITIVE),
    ("cog_medical_validation_generated", "medical_validation_generated", COGNITIVE),
    ("cog_ftr_nftr_accuracy_generated", "ftr_nftr_accuracy_generated", COGNITIVE),
    # ---- Agent: weighted, Agent Audit sheet order ------------------------------------------
    ("salutation_generated", "salutation_generated", AGENT),
    ("addressed_customer_concern_generated", "intent_identification_generated", AGENT),
    ("grammatical_errors_sentence_constructio_generated", "grammar_sentence_construction_generated", AGENT),
    ("used_jargon_slang_generated", "jargon_slang_generated", AGENT),
    ("followed_up_with_correct_department_generated", "nftr_movement_accuracy_generated", AGENT),
    ("escalation_matrix_followed_generated", "escalation_matrix_generated", AGENT),
    ("tagging_generated", "tagging_accuracy_generated", AGENT),
    ("follow_up_gap_tat_followed_generated", TIMING_COLUMN, AGENT),
    ("closing_of_the_mail_signature_generated", "closing_signature_generated", AGENT),
    ("ftr_first_time_response_generated", "first_time_response_generated", AGENT),
    ("complete_relevant_information_generated", "data_fetch_validation_generated", AGENT),
    # ---- Agent: fatal ------------------------------------------------------------------------
    ("acknowledgement_not_done_generated", "acknowledgement_generated", AGENT),
    ("correct_complete_resolution_generated", "complete_resolution_provided_generated", AGENT),
    ("took_accountability_for_resolving_the_cu_generated", "accountability_generated", AGENT),
    ("process_adherence_appropriate_actions_t_generated", "process_adherence_generated", AGENT),
    ("addressed_customer_s_resolution_in_mail_generated", "resolution_in_mail_generated", AGENT),
)
OUTPUT_PARAMETER_COLUMNS: List[str] = [out for out, _, _ in OUTPUT_FIELDS]


def output_value(internal_value: Optional[str], field_channel: str, case_channel: str) -> Optional[str]:
    """Value stored in a field of field_channel for a case of case_channel.

    The case's own fields hold its result. The other channel's fields hold
    not_audited_value(case_channel): Yes on a Cognitive case, empty on an Agent case."""
    case_channel = normalize_channel(case_channel)
    return internal_value if field_channel == case_channel else not_audited_value(case_channel)


# ============================================================================
# Co Pilot section (Agent cases only, 0% weight)
# ============================================================================

@dataclass(frozen=True)
class InfoField:
    column: str        # internal name: model JSON key / input column
    name: str
    source: str        # 'model': written by the AI auditor; 'input': copied from the case data
    mandatory: bool    # the Agent audit sheet's Mandatory column
    field: str         # storage column: Salesforce case_audit__c field, "__c" -> "_generated"


COPILOT_FIELDS: Tuple[InfoField, ...] = (
    InfoField("agent_tagging_status", "Agent Tagging Status", "input", False,
              "agent_tagging_status_generated"),
    InfoField("cognitive_response_status", "Cognitive Response Status", "input", False,
              "cognitive_response_status_generated"),
    InfoField("copilot_response_status", "Co Pilot Response Status", "input", False,
              "copilot_response_status_generated"),
    InfoField("case_type", "Case Type", "input", False, "audit_agent_case_type_generated"),
    InfoField("correct_category", "Correct Category", "model", True,
              "audit_agent_correct_category_generated"),
    InfoField("correct_sub_category", "Correct Sub-Category", "model", True,
              "audit_agent_correct_sub_category_generated"),
    InfoField("correct_resolution", "Correct Resolution", "model", False,
              "audit_agent_correct_resolution_generated"),
)
COPILOT_COLUMNS: List[str] = [f.column for f in COPILOT_FIELDS]
COPILOT_MODEL_COLUMNS: List[str] = [f.column for f in COPILOT_FIELDS if f.source == "model"]
COPILOT_INPUT_COLUMNS: List[str] = [f.column for f in COPILOT_FIELDS if f.source == "input"]
COPILOT_OUTPUT_COLUMNS: List[str] = [f.field for f in COPILOT_FIELDS]


# ============================================================================
# Reply section labels
# ============================================================================

REPLY_LABELS = {COGNITIVE: "Cognitive Reply:", AGENT: "Agent Reply:"}
_REPLY_LABEL_SPLIT_RE = re.compile(r"(?:Cognitive|Agent) Reply:")


def customer_side(summary: str) -> str:
    """The part of a cleaned conversation cell before the reply section (either label)."""
    return _REPLY_LABEL_SPLIT_RE.split(str(summary or ""), 1)[0]


def has_reply_label(text: str) -> bool:
    return bool(_REPLY_LABEL_SPLIT_RE.search(str(text or "")))
