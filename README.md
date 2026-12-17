# Vidal Health — Non-Voice AI Quality Audit

Audits email replies on Salesforce cases with an AI model (Gemini through the Vidal AI Gateway).
Each case is audited by who replied:

- **Cognitive**: the Cognitive bot replied. Audited on the 10 Cognitive SOP parameters.
- **Agent**: a human agent replied. Audited on the Agent Quality Parameter Checklist
  (11 weighted + 5 fatal parameters).

Results are stored in the MySQL table `ai_non_voice_audit` and in an Excel report.

---

## Quick start

1. Install: `pip install -r requirements.txt`
2. Credentials: copy `.env.example` to `.env` and fill it in.

   | Keys | Used for |
   |---|---|
   | `VIDAL_API_KEY`, `API_ENDPOINT`, `GEMINI_MODEL` | AI Gateway (the audit model) |
   | `TRINO_URL`, `TRINO_USER`, `TRINO_PASS` | Data fetch for `python main.py trino` |
   | `MYSQL_HOST`, `MYSQL_USER`, `MYSQL_PASS`, `MYSQL_DB` (= `monitoring`) | Audit output |

3. Output table: run `ai_non_voice_audit.sql` once. If the table already exists from an older
   version, run the files in `migrations/` it has not had yet, in date order, instead.
4. Query: paste the Trino query into `queries/audit_cases.sql` (columns: see [Input](#input)).

## Running

```bash
python main.py trino                      # scheduled run: Trino -> audit -> MySQL + Excel
python main.py trino --date 2026-12-16    # {data_date} in the query (default: yesterday, IST)
python main.py "path/to/cases.csv"        # manual run on a CSV / Excel file -> audit -> MySQL + Excel
python main.py trino --resume             # continue an interrupted run from the checkpoint
python -m unittest discover -s tests -v   # offline tests (no Trino, AI or MySQL needed)
```

- Trino and manual runs use the same audit and write the same outputs.
- Trino runs skip rows whose `audit_id` is already in `ai_non_voice_audit` (`case_number` when the
  query returns no `audit_id`). Manual runs audit every row.
- `python main.py` with no arguments runs `trino` when `TRINO_USER` is set, otherwise the sample file.
- An empty query file or a failed Trino query stops the run with a message. If the MySQL save
  fails, the error is logged and the Excel report is still written.

From Python:

```python
from helper import AuditPipeline
AuditPipeline().run(source='trino', run_date='2026-12-16')
AuditPipeline().run(source='csv', file_path='cases.csv')
```

---

## How a run works

```text
Input        Trino (queries/audit_cases.sql) or a CSV / Excel file
Normalize    column aliases; channel per row (Cognitive / Agent)
Prepare      split email_thread into customer email + reply, clean, extract claim / pre-auth / policy IDs
Prompt       Cognitive: intent card or master SOP prompt (prompts/master.py)
             Agent: prompts/agent.py, with the intent card as domain reference
Evaluate     AI Gateway -> JSON; checked for required parameters and verifiable quotes; up to 3 attempts
Score        weighted score + status per case
Publish      MySQL ai_non_voice_audit, audit outputs/Audit_ddmmyyyy_hrminsec.xlsx,
             terminal scorecard, log_file.txt
```

---

## Project structure

```text
main.py                       command line entry point
helper.py                     pipeline: loading, preparation, AI calls, validation, scoring, reports, MySQL
config.py                     settings; credentials come from .env
logger.py                     log_file.txt
.env.example                  credentials template
queries/
  audit_cases.sql             Trino query for `python main.py trino` (paste it here)
  audit_data.sql              Step 1 data setup query (Cognitive only)
ai_non_voice_audit.sql        DDL: audit output table
ai_non_voice_audit_auditor_validation.sql   DDL: human auditor validation table (not written by this code)
ai_non_voice_audit_base.sql   DDL: Step 1 Audit Base table
migrations/                   changes for an existing ai_non_voice_audit table, run in date order:
                              2026-12-10_agent_audit, 2026-12-15_copilot_section,
                              2026-12-16_salesforce_field_names
data_setup.py                 Step 1 data setup (optional, see below)
prompts/
  parameters.py               parameter registry: channels, names, weights, rules, output field names
  master.py                   Cognitive master SOP prompt, shared rules and output contract
  agent.py                    Agent prompt (Quality Parameter Checklist, lenient rules)
  __init__.py                 intent routing
  claim_status.py, claim_submission_procedure.py, deduction_clarification.py, ecard_request.py,
  vidal_branch_details.py, preauth_status.py, preauth_submission_procedure.py      intent cards
  cleaning.py                 Step 1 email cleaning prompt
tests/                        offline tests
audit outputs/                Excel reports
audit base/                   Step 1 output
Sample Cases/                 local input files
```

To change weights or parameter names, edit `prompts/parameters.py`; prompts, scoring and reports
are built from it.

---

## Input

The Trino query and manual files use the same columns. Alternative names are accepted
(e.g. `ticket_id`, `Case Number`, `conversation`, `reply_channel`).

| Column | Need | Use |
|---|---|---|
| `case_number` | required | case id |
| `category`, `sub_category` | required | CRM tags being audited; also used to pick the intent card |
| `email_thread` | required | customer email and reply in one cell, split on `Reply by Cognitive` / `Reply by Agent (<name>)` or labels such as `Customer Email:` / `Cognitive Reply:` / `Agent Reply:`; the AI extractor is the fallback. Or give `original_email` + `cognitive_reply` / `agent_reply` separately |
| `agent_name` | recommended | `Cognitive User` = Cognitive, any other name = Agent. Fills `assigned_to` |
| `audit_type` | recommended | `Cognitive` / `Agent`, used when `agent_name` is empty. If the two disagree, `agent_name` wins (review flag CHANNEL_MISMATCH). Neither given = Cognitive |
| `nftr_ftr_flag` | optional | `NFTR` / `FTR` |
| `audit_id`, `corporate_name`, `email_datetime` | optional | copied to the output; `audit_id` also prevents re-audits on Trino runs |
| `email_datetime`, `reply_datetime`, `tat_hours` | optional | Agent Follow-up Gap / TAT; without all three it is Not Applicable |
| `agent_tagging_status`, `cognitive_response_status`, `copilot_response_status`, `case_type` | optional | Agent Co Pilot section, copied to the output |
| `common_extracted_details`, `cognitive_history`, `emails_txt` | optional | extra evidence for the model |

Other columns (`case_id`, `audit_seq`, `pair_id`, `agent_email`, ...) are accepted and not used.

---

## Parameters

### Cognitive replies

| Parameter | Weight | Scope | Output field |
|---|---:|---|---|
| Intent Identification | 15% | required | `cog_intent_identification_generated` |
| NFTR Movement Accuracy | 15% | required | `cog_nftr_movement_accuracy_generated` |
| Tagging Accuracy | 10% | required | `cog_tagging_accuracy_generated` |
| Complete Resolution Provided | 10% | required | `cog_complete_resolution_provided_generated` |
| Document Accuracy Validation | 10% | out of scope (N/A) | `cog_document_accuracy_validation_generated` |
| VINGS API Fetch Validation | 10% | out of scope (N/A) | `cog_vings_api_fetch_generated` |
| Data Fetch Validation | 5% | out of scope (N/A) | `cog_data_fetch_validation_generated` |
| Queue Routing | 10% | out of scope (N/A) | `cog_queue_routing_generated` |
| Medical / Clinical Validation | 10% | conditional (N/A needs a reason) | `cog_medical_validation_generated` |
| FTR / NFTR Accuracy | 5% | required | `cog_ftr_nftr_accuracy_generated` |
| Category / Sub-category check | 0% | informational, both channels | `category_subcategory_accuracy_generated` |

The four checks are out of scope because the auditor has no VINGS / backend, queue history or
attachment access.

### Agent replies

| Section | Parameter | Weight | Output field |
|---|---|---:|---|
| Email Opening | Salutation | 10% | `salutation_generated` |
| Email Opening | Addressed Customer Concern | 10% | `addressed_customer_concern_generated` |
| Email Etiquettes | Grammatical Errors / Sentence Construction | 10% | `grammatical_errors_sentence_constructio_generated` |
| Email Etiquettes | Used Jargon / Slang | 10% | `used_jargon_slang_generated` |
| Process Followed | Followed Up with Correct Department (conditional) | 10% | `followed_up_with_correct_department_generated` |
| Process Followed | Escalation Matrix Followed (conditional) | 10% | `escalation_matrix_followed_generated` |
| Process Followed | Tagging (Category & Sub Category) | 8% | `tagging_generated` |
| Process Followed | Follow-up Gap / TAT Followed (conditional) | 8% | `follow_up_gap_tat_followed_generated` |
| Closing | Closing of the Mail / Signature | 8% | `closing_of_the_mail_signature_generated` |
| Closing | FTR (First Time Response) | 8% | `ftr_first_time_response_generated` |
| Closing | Complete & Relevant Information | 8% | `complete_relevant_information_generated` |
| Fatal | Acknowledgement Done | fatal | `acknowledgement_not_done_generated` (Yes = done) |
| Fatal | Correct & Complete Resolution | fatal | `correct_complete_resolution_generated` |
| Fatal | Took Accountability | fatal | `took_accountability_for_resolving_the_cu_generated` |
| Fatal | Process Adherence / Appropriate Actions Taken | fatal | `process_adherence_appropriate_actions_t_generated` |
| Fatal | Addressed Customer's Resolution in Mail | fatal | `addressed_customer_s_resolution_in_mail_generated` |

- **Fatal**: no weight. Any fatal No sets the score to 0% and the status to CRITICAL; it needs a
  quote verified against the email, otherwise it becomes Not Evaluated (review flag EVIDENCE_UNVERIFIED).
- **Lenient rules** (`LENIENT_AUDIT_RULES` in `prompts/agent.py`): if the reply correctly resolves
  at least one of the customer's queries, the resolution parameters pass and each missed query is
  written as an observation. They fail only when nothing is resolved or the information is wrong.
  Minor slips (1–2 grammar slips, generic greeting, footer without call-centre details / app link)
  are observations too. `ai_remarks` lists failures first, then `Observation - <Parameter>: <gap>`.
  Observations never change the score.
- **Follow-up Gap / TAT** is judged only when `email_datetime`, `reply_datetime` and `tat_hours`
  are all supplied (calendar hours); otherwise Not Applicable.
- Agent replies are not AI-cleaned, so the greeting and signature stay visible to the model.

### Co Pilot section (Agent rows only, 0% weight)

| Output field | Filled by |
|---|---|
| `agent_tagging_status_generated`, `cognitive_response_status_generated`, `copilot_response_status_generated`, `audit_agent_case_type_generated` | copied from the input when supplied |
| `audit_agent_correct_category_generated`, `audit_agent_correct_sub_category_generated` | AI: the tags the case should carry (mandatory) |
| `audit_agent_correct_resolution_generated` | AI: the correct resolution when the agent's was wrong or incomplete, else empty |

### The other channel's fields

Each row fills only its own channel's fields, and only those count in the score:

- Cognitive row: the Agent fields are stored as Yes; the Co Pilot fields are empty (NULL).
- Agent row: the `cog_*` fields are empty (NULL).

---

## Scoring and status

Values: **Yes** (passed), **No** (defect, with a remark and a verified quote), **Not Applicable**,
**Not Evaluated** (not enough evidence). Not Applicable is stored as Yes and earns full weight
(`NOT_APPLICABLE_AS_YES` in `prompts/master.py`).

`accuracy` = (Yes + N/A weight) / (Yes + N/A + No weight) × 100, over the case's own channel
parameters. Not Evaluated is left out. A case with no real Yes/No judgement scores 0. A fatal No
or a critical event sets it to 0.

| Status | Rule |
|---|---|
| AUDIT ERROR | the AI output stayed invalid after all attempts |
| CRITICAL | a validated critical event, or an Agent fatal parameter is No |
| FAIL | at least one parameter is No |
| REQUIRES REVIEW | no defect found, but a parameter or the critical-event check is Not Evaluated |
| PASS | every applicable parameter passed and the critical-event check is No |

A critical event is limited to evidenced severe impact (sensitive-data disclosure, wrong
member / claim / policy, contradicted financial or status information, unsafe medical guidance).
It needs a type, a reason and two verified quotes (the reply and the customer email / history).
Missing backend, attachment or queue access is never a critical event.

---

## Output

### MySQL `ai_non_voice_audit`

One row per audited case; the full column list is in `ai_non_voice_audit.sql`.

- Case details: `audit_date`, `case_number`, `audit_id`, `assigned_to`, `category`,
  `sub_category`, `email_datetime`, `corporate`, `nftr`, `reply_channel`, `conversation` (as
  received), `enhanced_conversation` (cleaned).
- Parameter and Co Pilot fields (tables above). They use the Salesforce `case_audit__c` field
  names with `__c` replaced by `_generated`, truncations included. Prompts, model JSON and
  checkpoints keep internal names; the rename happens only when the output is built.
- Result: `critical_event_generated`, `critical_event_reason`, `confidence_score` (0–100),
  `review_flag`, `ai_remarks`, `status`, `accuracy`.

`review_flag` codes: CHANNEL_MISMATCH, SPLIT_FAILED, REPLY_MISSING, TRUNCATED, ID_MISMATCH,
EVIDENCE_UNVERIFIED, LOW_CONFIDENCE (below 70), PARSE_ERROR.

### Excel report

`audit outputs/Audit_ddmmyyyy_hrminsec.xlsx` (IST time; an existing file is never overwritten):

- **Non-Voice Audit Report**: the same columns as the MySQL table.
- **Intent Summary**: per category / sub-category: cases, average model confidence, average
  quality score, PASS / FAIL / CRITICAL / REQUIRES REVIEW counts, with the batch score and
  model confidence in the top row and a total row at the end.

### Checkpoint

Results are saved to `audit_checkpoint.json` every 10 cases. `--resume` restores validated
results and audits the rest. A change to the input rows, prompts or model makes those rows
audit again; invalid, incomplete and 0%-confidence results are always retried.

---

## Prompts and intent routing

`prompts/__init__.py` picks one intent card per case, from the customer's text first and the CRM
tags second (the tags are being audited, so they are not trusted on their own):

| Intent card | For |
|---|---|
| `claim_submission_procedure.py` | claim submission procedure (9-point checklist, portal flow) |
| `vidal_branch_details.py` | branch / courier address requests |
| `ecard_request.py` | e-card requests (active policy year, 30–45 day endorsement window) |
| `deduction_clarification.py` | claim (reimbursement) and pre-auth (cashless) deductions |
| `claim_status.py` | claim status (status-specific TATs, shortfall letters) |
| `preauth_status.py` | pre-auth / cashless status requests |
| `preauth_submission_procedure.py` | pre-auth / cashless procedure requests |
| `master.py` | everything else (feedback, attested copies, data dumps, callbacks, portal issues) |

Agent cases use `prompts/agent.py`, with the same intent card as the domain reference.

---

## Step 1: Data Setup (optional)

```bash
python main.py setup [--date YYYY-MM-DD] [--limit N] [--no-db]
```

Fetches Ready-for-Audit SRs with `queries/audit_data.sql`, cleans each email with
`prompts/cleaning.py`, and saves an Audit Base CSV in `audit base/` and the MySQL table
`ai_non_voice_audit_base`. The CSV can be audited with `python main.py "audit base/<file>.csv"`.
It covers Cognitive replies only; the Agent hooks in `data_setup.py` are commented out. The
scheduled run above does not need it.

---

## Open items and limits

- Co Pilot status fields are copied as received; their meanings are not confirmed yet.
- `acknowledgement_not_done_generated`: Yes is stored when the acknowledgement was done;
  Salesforce's meaning of Yes for this field is still to be confirmed.
- The lenient Agent rules are new; review their results after the first runs.
- Follow-up Gap / TAT needs `email_datetime`, `reply_datetime` and `tat_hours` in the query.
- A verified quote proves the evidence exists, not that the model judged it correctly.
  `confidence_score` is the model's own estimate; there is no human-labelled benchmark yet.

---

## Architecture diagram

```plantuml
@startuml Non_Voice_Audit_Simple_Architecture
title Non-Voice Audit - Simple Architecture

skinparam shadowing false
skinparam componentStyle rectangle
skinparam defaultFontName Arial
skinparam ArrowColor #34495E
skinparam rectangle {
  BackgroundColor #F4F8FC
  BorderColor #2C3E50
}

rectangle "Input\nTrino query / CSV / Excel" as input
rectangle "Load & Prepare\nchannel, split email, extract IDs" as prepare
rectangle "AI Audit Engine\nCognitive or Agent prompt + intent card" as audit
cloud "Vidal AI Gateway\nGemini" as ai
rectangle "Validate & Score\nweighted score, fatal / critical = 0" as score
rectangle "Output\nMySQL ai_non_voice_audit + Excel" as output

input --> prepare
prepare --> audit
audit --> ai : case
ai --> audit : audit JSON
audit --> score
score --> output

@enduml
```
