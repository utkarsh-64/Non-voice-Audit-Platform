"""Non-voice audit implementation.

Sections: constants, integrations, input loading, conversation preparation,
checkpoint recovery, response validation, scoring, reporting, evaluation, orchestration.
Start the application through main.py. Configure connections through config.py.
"""
from logger import Logger, logs
from prompts import (POLICY_VERSION, REQUIRED_PARAMETERS, EXCLUDED_PARAMETERS,
                     CRITICAL_TYPES, OUTPUT_CONTRACT, resolve_audit_prompt,
                     enforce_applicability, NOT_APPLICABLE_AS_YES, build_agent_simplified_prompt)
from prompts.parameters import (
    COGNITIVE, AGENT, CHANNELS, FATAL, TIMING_COLUMN, ALL_COLUMNS, BY_COLUMN, REPLY_LABELS,
    normalize_channel, parameters_for, columns_for, forced_yes_columns, forced_yes_remark,
    excluded_columns, required_columns, conditional_columns, fatal_columns, display_name,
    scored_parameters, customer_side, not_audited_columns, not_audited_value,
    COPILOT_MODEL_COLUMNS, COPILOT_INPUT_COLUMNS,
    COPILOT_FIELDS, COPILOT_OUTPUT_COLUMNS, OUTPUT_FIELDS, output_value,
)


# ============================================================================
# 1. Audit columns, weights, and field mappings
# ============================================================================

from datetime import datetime, timedelta
import os
from typing import Any, Dict, Optional

try:
    from zoneinfo import ZoneInfo
    ist = ZoneInfo("Asia/Kolkata")
except Exception:
    try:
        import pytz
        ist = pytz.timezone('Asia/Kolkata')
    except Exception:
        ist = None

# Date defaults
current_date = datetime.now(ist) if ist else datetime.now()
date_path = current_date.strftime("%Y/%m/%d/%H/")
t_minus_1_date = (current_date - timedelta(days=1)).date()
data_date = t_minus_1_date.strftime("%Y-%m-%d")

# Non-Voice Audit output table (ai_non_voice_audit), aligned with the voice audit table.
# `id` is the table's auto-increment key and is not produced here.
# `audit_id` is passed through from the input when present; the backend owns it.
# Parameter and Co Pilot columns use the Salesforce case_audit__c field names with "__c"
# replaced by "_generated" (OUTPUT_FIELDS / COPILOT_FIELDS in prompts/parameters.py).
audit_cols = [
    'audit_date',
    'case_number',
    'audit_id',
    'assigned_to',
    'category',
    'sub_category',
    'email_datetime',
    'corporate',
    'nftr',
    'reply_channel',
    'conversation',
    'enhanced_conversation',
    # Cognitive fields (diagnostic category check kept in its old place; no Salesforce field)
    'cog_intent_identification_generated',
    'category_subcategory_accuracy_generated',
    'cog_nftr_movement_accuracy_generated',
    'cog_tagging_accuracy_generated',
    'cog_complete_resolution_provided_generated',
    'cog_document_accuracy_validation_generated',
    'cog_vings_api_fetch_generated',
    'cog_data_fetch_validation_generated',
    'cog_queue_routing_generated',
    'cog_medical_validation_generated',
    'cog_ftr_nftr_accuracy_generated',
    # Agent fields: weighted (Agent Audit sheet order), then fatal
    'salutation_generated',
    'addressed_customer_concern_generated',
    'grammatical_errors_sentence_constructio_generated',
    'used_jargon_slang_generated',
    'followed_up_with_correct_department_generated',
    'escalation_matrix_followed_generated',
    'tagging_generated',
    'follow_up_gap_tat_followed_generated',
    'closing_of_the_mail_signature_generated',
    'ftr_first_time_response_generated',
    'complete_relevant_information_generated',
    'acknowledgement_not_done_generated',
    'correct_complete_resolution_generated',
    'took_accountability_for_resolving_the_cu_generated',
    'process_adherence_appropriate_actions_t_generated',
    'addressed_customer_s_resolution_in_mail_generated',
    # Co Pilot section (Agent cases only, 0% weight; empty on Cognitive cases)
    'agent_tagging_status_generated',
    'cognitive_response_status_generated',
    'copilot_response_status_generated',
    'audit_agent_case_type_generated',
    'audit_agent_correct_category_generated',
    'audit_agent_correct_sub_category_generated',
    'audit_agent_correct_resolution_generated',
    'critical_event_generated',
    'critical_event_reason',
    'confidence_score',
    'review_flag',
    'ai_remarks',
    'status',
    'accuracy',
]

# Optional input fields copied to the output unchanged.
PASSTHROUGH_COLS = ['audit_id', 'assigned_to', 'email_datetime', 'corporate']

# Excel cells hold at most 32,767 characters; flag conversations close to that limit.
TRUNCATION_THRESHOLD = 32000
LOW_CONFIDENCE_THRESHOLD = 70

# Required Input Columns
EXACT_INPUT_COLS = [
    'ticket_id',
    'summarised_content',
    'summary',
    'conversation',
    'original_email',
    'common_extracted_details',
    'cognitive_reply',
    'final_category',
    'final_sub_category',
    'cognitive_history',
    'nftr',
    'reply_channel',
]

# Optional input fields that change the audit; part of the checkpoint input fingerprint.
CONTEXT_INPUT_COLS = ['emails_txt', 'reply_by', 'email_datetime', 'reply_datetime', 'tat_hours']

# Parameters, weights and channels live in prompts/parameters.py.
# PARAMETERS_LIST / non_voice_score_mapping are the Cognitive view, kept for older callers.
PARAMETERS_LIST = scored_parameters(COGNITIVE)
non_voice_score_mapping = {col: weight for col, _, weight in PARAMETERS_LIST}


def channel_of(data: Any) -> str:
    """Reply channel of a case dict / row; Cognitive when absent."""
    try:
        return normalize_channel(data.get('reply_channel')) if data is not None else COGNITIVE
    except AttributeError:
        return COGNITIVE


def channel_parameters(channel: str):
    """(column, display name, weight, spec) for every parameter audited for the channel."""
    return [(p.column, p.spec(channel).name, p.spec(channel).weight, p.spec(channel))
            for p in parameters_for(channel)]


def scope_exclusions(channel: str, case_data: Optional[Dict[str, Any]] = None) -> Dict[str, str]:
    """Parameters set to Not Applicable in code for this case, with the remark to store."""
    exclusions = {col: 'Outside current audit scope' for col in excluded_columns(channel)}
    if channel == AGENT and not (case_data or {}).get('timing_available'):
        exclusions[TIMING_COLUMN] = ('Timing data not supplied (customer email time, reply time and '
                                     'TAT target); TAT cannot be assessed for this case.')
    return exclusions



# ============================================================================
# 3. AI Gateway requests
# ============================================================================

import os
import re
from typing import Dict, Any
from openai import OpenAI


try:
    from config import api_endpoint, api_key, gemini_model_name
except Exception:
    api_endpoint = os.getenv("API_ENDPOINT", "https://ai-gateway.vidalhealthtpa.com")
    api_key = os.getenv("VIDAL_API_KEY") or os.getenv("API_KEY", "")
    gemini_model_name = os.getenv("GEMINI_MODEL") or os.getenv("GEMINI_MODEL_NAME") or "gemini/gemini-3.1-flash-lite"


def check_api_connection() -> bool:
    """
    Tests connection to Vidal Health AI Gateway and records status in log_file.txt.
    """
    logs.add('CHK', 'Checking Vidal Health AI Gateway connection...')
    try:
        endpoint = globals().get('api_endpoint') or os.getenv("API_ENDPOINT", "https://ai-gateway.vidalhealthtpa.com")
        key = globals().get('api_key') or os.getenv("VIDAL_API_KEY") or os.getenv("API_KEY", "")
        model = globals().get('gemini_model_name') or os.getenv("GEMINI_MODEL_NAME", "gemini/gemini-3.1-flash-lite")

        if not key:
            logs.add('ERR', 'API Connection Failed: VIDAL_API_KEY is missing in Key Vault and .env')
            return False

        client = OpenAI(
            api_key=key,
            base_url=endpoint,
            timeout=15.0
        )

        response = client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": "ping"}],
            max_tokens=5
        )

        if response and response.choices and len(response.choices) > 0:
            logs.add('PAS', f'API Connected Successfully: {model} @ {endpoint}')
            return True
        else:
            logs.add('ERR', 'API Connected but returned an empty response.')
            return False

    except Exception as e:
        logs.add('ERR', f'API Connection Failed: {e}')
        return False


def trigger_api(prompt: str) -> Dict[str, str]:
    """
    Triggers Vidal Health AI Gateway directly using the OpenAI SDK.
    """
    try:
        endpoint = globals().get('api_endpoint') or os.getenv("API_ENDPOINT", "https://ai-gateway.vidalhealthtpa.com")
        key = globals().get('api_key') or os.getenv("VIDAL_API_KEY") or os.getenv("API_KEY", "")
        model = globals().get('gemini_model_name') or os.getenv("GEMINI_MODEL_NAME", "gemini/gemini-3.1-flash-lite")

        if not key:
            logs.add('ERR', 'Vidal API key is missing. Please set VIDAL_API_KEY or Key Vault secret.')
            return {"response": ""}

        client = OpenAI(
            api_key=key,
            base_url=endpoint
        )

        system_message = "You are an expert customer service non-voice / email quality analyst for Vidal Health TPA."
        user_message = f"{prompt}"

        response = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": system_message},
                {"role": "user", "content": user_message}
            ],
            temperature=0.2
        )

        content = response.choices[0].message.content or ""
        content = content.strip()

        if content.startswith("```"):
            content = (
                content.replace("```json", "")
                       .replace("```", "")
                       .strip()
            )

        return {"response": content}

    except Exception as e:
        logs.add('ERR', f'Error in triggering API: {e}')
        return {"response": ""}


# ============================================================================
# 4. Trino queries and previously audited cases
# ============================================================================

import os
import re
import time
from typing import Optional
import pandas as pd

try:
    import trino
except ImportError:
    trino = None

try:
    import mysql.connector
except ImportError:
    mysql = None

try:
    from config import (
        mysqlhost, monitoringdbuser, monitoringdbpasswd, monitoringDb,
        trinoUrl, trinoUser, trinoPass
    )
except Exception:
    mysqlhost = os.getenv("MYSQL_HOST", "localhost")
    monitoringdbuser = os.getenv("MYSQL_USER", "root")
    monitoringdbpasswd = os.getenv("MYSQL_PASS", "")
    monitoringDb = os.getenv("MYSQL_DB", "monitoring")
    trinoUrl = os.getenv("TRINO_URL", "trino.vidalhealthtpa.com")
    trinoUser = os.getenv("TRINO_USER", "")
    trinoPass = os.getenv("TRINO_PASS", "")


base_query = '''
with cognitive_history as (SELECT
    ct.caseid,
    array_join(
        array_agg(
            concat(
                ct.field,
                ': ',
                coalesce(ct.oldvalue, 'NULL'),
                ' -> ',
                coalesce(ct.newvalue, 'NULL')
            )
            ORDER BY ct.createddate
        ),
        '\\n'
    ) AS field_changes
FROM deltalake.dl_central_sfdc.casehistory_txn ct
LEFT JOIN deltalake.dl_central_sfdc."user" u
    ON u.id = ct.createdbyid
WHERE u.name = 'Cognitive User'
GROUP BY ct.caseid)
select 
c.case_number, 
c.category,
c.sub_category ,
a.salutation__c as salutation,
a.addressed_customer_concern__c as addressed_customer_concern,
a.grammatical_errors_sentence_constructio__c as grammatical_errors_sentence_construction,
a.used_jargon_slang__c as used_jargon_slang,
a.followed_up_with_correct_department__c as followed_up_with_correct_department,
a.escalation_matrix_followed__c as escalation_matrix_followed,
a.tagging__c as tagging,
a.follow_up_gap_tat_followed__c as follow_up_gap_tat,
a.closing_of_the_mail_signature__c as closing_of_the_mail_signature,
a.ftr_first_time_response__c as ftr_first_time_response,
a.complete_relevant_information__c as complete_relevant_information,
a.correct_complete_resolution__c as correct_complete_resolution,
a.acknowledgement_not_done__c as acknowledgement_not_done,
a.took_accountability_for_resolving_the_cu__c as took_accountability_for_resolving_the_customer_concern,
a.process_adherence_appropriate_actions_t__c as process_adherence_appropriate_actions,
a.addressed_customer_s_resolution_in_mail__c as addressed_customer_resolution_in_mail,
a.documentation_sr_creation_if_required__c as documentation_sr_creation_if_required,
a.remarks__c,
ch.field_changes as cognitive_history,
null as audit_status,
null as audit_remarks
from deltalake.dl_central_sfdc.case_audit__c a
left join deltalake.dl_standard_customerservicemart."case" c on c.id =a.case__c
left join cognitive_history ch on ch.caseid = c.id
order by c.case_number 
limit 50
'''


def monitoring_read(query: str) -> pd.DataFrame:
    """
    Executes a MySQL query on the monitoring database and returns a DataFrame.
    """
    if mysql is None:
        return pd.DataFrame()
    conn = None
    try:
        conn = mysql.connector.connect(
            host=mysqlhost,
            user=monitoringdbuser,
            password=monitoringdbpasswd,
            database=monitoringDb,
            port=3306
        )
        df = pd.read_sql(query, conn)
        return df
    except Exception as e:
        print("ERR", f"Error executing monitoring query: {e}")
        return pd.DataFrame()
    finally:
        if conn is not None and conn.is_connected():
            conn.close()


def already_audited_cases() -> str:
    """
    Returns comma-separated string of already audited case numbers.
    """
    try:
        query1 = 'select case_number from monitoring.ai_non_voice_audit'
        df = monitoring_read(query1)
        if df.empty or 'case_number' not in df.columns:
            return "''"
        case_numbers = ",".join(f"'{x}'" for x in df["case_number"].dropna().astype(str).unique())
        return case_numbers if case_numbers else "''"
    except Exception as e:
        print("ERR", f"Error in extracting already audited non-voice cases: {e}")
        return "''"


def trino_query(query: str, retry: int = 0) -> Optional[pd.DataFrame]:
    """
    Connect to Trino deployment using Basic Authentication and run query.
    """
    if trino is None:
        print("MSG", "Trino driver not installed.")
        return None
    try:
        conn = trino.dbapi.connect(
            host=trinoUrl,
            port=443,
            http_scheme='https',
            auth=trino.auth.BasicAuthentication(trinoUser, trinoPass),
            verify=False
        )
        cur = conn.cursor()
        cur.execute(query)
        columns = [x[0] for x in cur.description]
        df = pd.DataFrame(cur.fetchall(), columns=columns)
        return df
    except Exception as e:
        print("ERR", f"Failed while executing Trino query: {e}")
        print("ERR", query)
        if retry > 0:
            if str(e).startswith(('error 500', 'error 502')):
                timeout = 15
                print("MSG", f"Trino server restart detected.. Retrying in {timeout} seconds...")
                time.sleep(timeout)
            print("MSG", "Attempting to rerun query --")
            return trino_query(query, retry=retry - 1)
        else:
            return None


# Trino run (python main.py trino): the query that fetches the cases to audit.
AUDIT_QUERY_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'queries', 'audit_cases.sql')
OUTPUT_TABLE = 'ai_non_voice_audit'


def read_audit_query(run_date: str, path: str = AUDIT_QUERY_FILE) -> str:
    """The query in queries/audit_cases.sql, with {data_date} (optional) filled in."""
    if not os.path.exists(path):
        raise FileNotFoundError(f"Query file not found: {path}")
    with open(path, encoding='utf-8') as f:
        sql = f.read().strip()
    body = re.sub(r'--[^\n]*', '', sql).strip()
    if not body:
        raise ValueError(f"{path} has no query yet. Paste the Trino query into it first.")
    if body.endswith(';'):  # Trino rejects a trailing semicolon
        sql = sql[:sql.rfind(';')]
    return sql.replace('{data_date}', run_date)


def drop_already_audited(df: pd.DataFrame) -> pd.DataFrame:
    """Leaves out rows already stored in the output table (by audit_id, else case_number)."""
    key = next((c for c in ('audit_id', 'case_number') if c in df.columns), None)
    if key is None or df.empty:
        return df
    done = monitoring_read(f'SELECT DISTINCT {key} FROM {OUTPUT_TABLE}')
    if done.empty or key not in done.columns:
        return df
    seen = set(done[key].dropna().astype(str).str.strip())
    keep = ~df[key].astype(str).str.strip().isin(seen)
    if (~keep).any():
        print('MSG', f'Skipped {int((~keep).sum())} row(s) already in {OUTPUT_TABLE}.')
    return df[keep]


# ============================================================================
# 5. MySQL storage
# ============================================================================

import os
import pandas as pd

try:
    import mysql.connector
except ImportError:
    mysql = None

try:
    from config import mysqlhost, monitoringdbuser, monitoringdbpasswd, monitoringDb
except Exception:
    mysqlhost = os.getenv("MYSQL_HOST", "localhost")
    monitoringdbuser = os.getenv("MYSQL_USER", "root")
    monitoringdbpasswd = os.getenv("MYSQL_PASS", "")
    monitoringDb = os.getenv("MYSQL_DB", "monitoring")


def save_df_to_mysql(df: pd.DataFrame, table_name: str) -> dict:
    """
    Appends a pandas DataFrame to a MySQL table.
    Returns structured result dict: {"success": bool, "rows": int, "message": str}.
    """
    if mysql is None:
        msg = "MySQL connector not installed."
        print("MSG", msg)
        return {
            "success": False,
            "rows": 0,
            "message": msg
        }

    cursor = None
    conn = None
    try:
        conn = mysql.connector.connect(
            host=mysqlhost,
            user=monitoringdbuser,
            password=monitoringdbpasswd,
            database=monitoringDb,
            port=3306
        )
        cursor = conn.cursor()

        columns = ", ".join(df.columns)
        placeholders = ", ".join(["%s"] * len(df.columns))
        insert_query = f"INSERT INTO {table_name} ({columns}) VALUES ({placeholders})"

        data = [
            tuple(None if pd.isna(x) else x for x in row)
            for row in df.to_numpy()
        ]

        cursor.executemany(insert_query, data)
        conn.commit()
        msg = f"Successfully appended {len(df)} rows to {table_name}"
        print("MSG", msg)
        return {
            "success": True,
            "rows": len(df),
            "message": msg
        }
    except Exception as e:
        err_msg = f"Error while appending dataframe to MySQL: {e}"
        print("ERR", err_msg)
        return {
            "success": False,
            "rows": 0,
            "message": err_msg
        }
    finally:
        try:
            if cursor:
                cursor.close()
            if conn:
                conn.close()
        except Exception:
            pass


# ============================================================================
# 7. Input loading and normalization
# ============================================================================

import os
from typing import Optional, Dict, Tuple
import pandas as pd


try:
    from config import audit_limit
except Exception:
    audit_limit = 50


# Standard column aliases mapping to unified internal schema
COLUMN_ALIASES: Dict[str, str] = {
    'Ticket ID': 'ticket_id',
    'Ticket_id': 'ticket_id',
    'ticket_id': 'ticket_id',
    'case_number': 'ticket_id',
    'Case Number': 'ticket_id',
    'Case_Number': 'ticket_id',
    'CaseNumber': 'ticket_id',
    
    'Summarised Content': 'summarised_content',
    'summarised_content': 'summarised_content',
    'Summarized Content': 'summarised_content',
    'summarized_content': 'summarised_content',
    'Email Subject': 'summarised_content',
    'email_subject': 'summarised_content',
    'Subject': 'summarised_content',
    'subject': 'summarised_content',
    
    'summary': 'summary',
    'Summary': 'summary',
    'email_summary': 'summary',
    'Email Summary': 'summary',
    
    'Original Email': 'original_email',
    'original_email': 'original_email',
    'Customer Query': 'original_email',
    'customer_query': 'original_email',
    'Query': 'original_email',
    'query': 'original_email',
    'Email': 'original_email',
    'email': 'original_email',
    'customer_email': 'original_email',

    'Common Extracted Details': 'common_extracted_details',
    'common_extracted_details': 'common_extracted_details',
    'Common_Extracted_Details': 'common_extracted_details',
    'common_extracted_detail': 'common_extracted_details',
    'Extracted Details': 'common_extracted_details',
    'extracted_details': 'common_extracted_details',
    
    'Cognitive Reply': 'cognitive_reply',
    'cognitive_reply': 'cognitive_reply',
    'Cognitive_response': 'cognitive_reply',
    'cognitive_response': 'cognitive_reply',
    'Cognitive Response': 'cognitive_reply',
    'Response': 'cognitive_reply',
    'response': 'cognitive_reply',
    'Reply': 'cognitive_reply',
    'reply': 'cognitive_reply',
    # Agent reply columns land in the same reply field (see AGENT_REPLY_COLUMNS)
    'Agent Reply': 'cognitive_reply',
    'agent_reply': 'cognitive_reply',
    'Agent Response': 'cognitive_reply',
    'agent_response': 'cognitive_reply',

    # Reply channel: Cognitive (bot) or Agent (human); Cognitive when absent
    'Reply Channel': 'reply_channel',
    'reply_channel': 'reply_channel',
    'Channel': 'reply_channel',
    'channel': 'reply_channel',
    'Reply Type': 'reply_channel',
    'reply_type': 'reply_channel',
    'Replied By Type': 'reply_channel',
    'replied_by_type': 'reply_channel',
    'Audit Type': 'reply_channel',
    'audit_type': 'reply_channel',
    # Name of the user who replied: 'Cognitive User' (bot) or the agent's name.
    # Decides the channel together with reply_channel (see resolve_reply_channels);
    # fills assigned_to when that is empty.
    'Reply By': 'reply_by',
    'reply_by': 'reply_by',
    'Replied By': 'reply_by',
    'replied_by': 'reply_by',
    'Agent Name': 'reply_by',
    'agent_name': 'reply_by',
    # Response timing for Follow-up Gap / TAT (Agent cases); TAT target in hours
    'Reply Datetime': 'reply_datetime',
    'reply_datetime': 'reply_datetime',
    'Reply Date': 'reply_datetime',
    'reply_date': 'reply_datetime',
    'Response Datetime': 'reply_datetime',
    'response_datetime': 'reply_datetime',
    'TAT Hours': 'tat_hours',
    'tat_hours': 'tat_hours',
    'TAT (hours)': 'tat_hours',
    'SLA Hours': 'tat_hours',
    'sla_hours': 'tat_hours',
    # Co Pilot section (Agent cases): copied to the output unchanged
    'Agent Tagging Status': 'agent_tagging_status',
    'agent_tagging_status': 'agent_tagging_status',
    'Cognitive Response Status': 'cognitive_response_status',
    'cognitive_response_status': 'cognitive_response_status',
    'Co Pilot Response Status': 'copilot_response_status',
    'Copilot Response Status': 'copilot_response_status',
    'copilot_response_status': 'copilot_response_status',
    'co_pilot_response_status': 'copilot_response_status',
    'Case Type': 'case_type',
    'case_type': 'case_type',

    'Final Category': 'final_category',
    'final_category': 'final_category',
    'Category': 'final_category',
    'category': 'final_category',
    'sfdc_category': 'final_category',
    
    'Final Sub Category': 'final_sub_category',
    'final_sub_category': 'final_sub_category',
    'Final_Sub_Category': 'final_sub_category',
    'SubCategory': 'final_sub_category',
    'subcategory': 'final_sub_category',
    'sub_category': 'final_sub_category',
    'sfdc_subcategory': 'final_sub_category',

    # Merged cell: customer email and cognitive reply in one field
    'Conversation': 'conversation',
    'conversation': 'conversation',
    'Email Conversation': 'conversation',
    'email_conversation': 'conversation',
    'Email Thread': 'conversation',
    'email_thread': 'conversation',
    'Email and Reply': 'conversation',
    'email_and_reply': 'conversation',
    'Transcript': 'conversation',
    'transcript': 'conversation',

    # Optional pass-through fields
    'Audit ID': 'audit_id',
    'audit_id': 'audit_id',
    'Assigned To': 'assigned_to',
    'assigned_to': 'assigned_to',
    'Email Datetime': 'email_datetime',
    'email_datetime': 'email_datetime',
    'Email Date': 'email_datetime',
    'Created Date': 'email_datetime',
    'created_date': 'email_datetime',
    'CreatedDate': 'email_datetime',
    'start_datetime': 'email_datetime',
    'Corporate': 'corporate',
    'corporate': 'corporate',
    'Corporate Name': 'corporate',
    'corporate_name': 'corporate',

    'Cognitive History': 'cognitive_history',
    'cognitive_history': 'cognitive_history',
    'Cognitive_History': 'cognitive_history',
    'emails_txt': 'emails_txt',
    'Emails': 'emails_txt',
    
    'NFTR': 'nftr',
    'nftr': 'nftr'
}

AGENT_REPLY_COLUMNS = ('Agent Reply', 'agent_reply', 'Agent Response', 'agent_response')

# Replying-user names that mean the Cognitive bot replied; any other name is a human agent.
COGNITIVE_USER_NAMES = ('cognitive user', 'cognitive')


def _blank(value: Any) -> bool:
    try:
        if value is None or pd.isna(value):
            return True
    except (TypeError, ValueError):
        pass
    return str(value).strip().lower() in ('', 'nan', 'none', 'null', 'nat')


def channel_from_reply_by(name: Any) -> Optional[str]:
    """Cognitive for 'Cognitive User', Agent for any other name, None when no name is given."""
    if _blank(name):
        return None
    return COGNITIVE if str(name).strip().lower() in COGNITIVE_USER_NAMES else AGENT


def resolve_reply_channels(stated: pd.Series, names: pd.Series, default: str) -> Tuple[list, list]:
    """
    Channel of each case from two signals: the replying user's name (agent_name:
    'Cognitive User' or the agent's name) and the stated channel (audit_type / reply_channel).
    The name decides, since it is who actually wrote the reply; without a name the stated
    channel decides; without both, the file default. When the two disagree, channel_check
    describes the conflict (review flag CHANNEL_MISMATCH).
    """
    channels, checks = [], []
    for raw, name in zip(stated, names):
        by_type = None if _blank(raw) else normalize_channel(raw)
        by_name = channel_from_reply_by(name)
        channel = by_name or by_type or default
        check = ''
        if by_name and by_type and by_name != by_type:
            check = (f"audit type '{str(raw).strip()}' ({by_type}) but replied by "
                     f"'{str(name).strip()}' ({by_name}); audited as {channel}")
        channels.append(channel)
        checks.append(check)
    return channels, checks


def normalize_case_dataframe(df: pd.DataFrame) -> pd.DataFrame:
    """
    Centralized normalizer for case DataFrames across all data sources (Excel, CSV, Trino).
    Performs:
    1. Standard column renaming via alias dictionary.
    2. Fallbacks for missing ticket_id, category, subcategory, summary.
    3. Robust boolean conversion for NFTR / FTR fields.
    4. Text cleaning (whitespace stripping, filling NaN).
    5. Preserves standardized columns and additional context fields.
    """
    if df is None or df.empty:
        return pd.DataFrame(columns=EXACT_INPUT_COLS)

    df = df.copy()
    # A file whose reply column is named as an agent reply, without a channel column, is Agent.
    agent_reply_file = any(c in df.columns for c in AGENT_REPLY_COLUMNS)

    # 1. Standardize column casing & aliases mapping
    df = df.rename(columns=COLUMN_ALIASES)

    # 1b. Reply channel from the replying user's name and the stated channel (audit_type);
    # Cognitive unless the input says Agent.
    empty = pd.Series([None] * len(df), index=df.index, dtype='object')
    channels, checks = resolve_reply_channels(
        df['reply_channel'] if 'reply_channel' in df.columns else empty,
        df['reply_by'] if 'reply_by' in df.columns else empty,
        AGENT if agent_reply_file else COGNITIVE,
    )
    df['reply_channel'] = channels
    df['channel_check'] = checks
    if any(checks):
        logs.add('WRN', f"{sum(1 for c in checks if c)} case(s) where audit type and replying user "
                        f"disagree; audited by the replying user (review flag CHANNEL_MISMATCH).")

    # 2. Standardize ticket_id (generate fallback if missing)
    if 'ticket_id' not in df.columns:
        df['ticket_id'] = [f"SR_{i+1:05d}" for i in range(len(df))]
    else:
        # Fill empty ticket IDs
        df['ticket_id'] = [
            f"SR_{i+1:05d}" if pd.isna(val) or str(val).strip() in ['', 'nan', 'None'] else str(val).strip()
            for i, val in enumerate(df['ticket_id'])
        ]

    # 3. Standardize final_category and final_sub_category
    if 'final_category' not in df.columns:
        df['final_category'] = 'Cognitive'
    else:
        df['final_category'] = df['final_category'].fillna('Cognitive').astype(str).str.strip()
        df['final_category'] = df['final_category'].replace({'': 'Cognitive', 'nan': 'Cognitive', 'None': 'Cognitive'})

    if 'final_sub_category' not in df.columns:
        df['final_sub_category'] = ''
    else:
        df['final_sub_category'] = df['final_sub_category'].fillna('').astype(str).str.strip()

    # 4. Fallback for summarised_content if missing
    if 'summarised_content' not in df.columns:
        if 'intent' in df.columns:
            df['summarised_content'] = df['intent']
        elif 'summary' in df.columns:
            df['summarised_content'] = df['summary']
        else:
            df['summarised_content'] = ''

    # 5. Populate summary column: keep existing or default to empty string
    if 'summary' not in df.columns:
        df['summary'] = ''

    # 6. Fallback and strict boolean conversion for NFTR
    if 'nftr' in df.columns:
        df['nftr'] = df['nftr'].apply(
            lambda x: True if str(x).strip().lower() in ['true', '1', 'yes', 't', 'y'] else False
        ).astype(bool)
    elif 'nftr_ftr_flag' in df.columns:
        # Text flag from the audit query: 'NFTR' or 'FTR'
        df['nftr'] = df['nftr_ftr_flag'].map(lambda x: str(x).strip().upper() == 'NFTR').astype(bool)
    elif 'is_ftr' in df.columns:
        df['nftr'] = df['is_ftr'].apply(
            lambda x: False if str(x).strip().lower() in ['1', 'true', 'yes', 't', 'y'] else True
        ).astype(bool)
    elif 'FTR' in df.columns:
        df['nftr'] = df['FTR'].apply(
            lambda x: False if str(x).strip().lower() in ['1', 'true', 'yes', 't', 'y'] else True
        ).astype(bool)
    else:
        df['nftr'] = False

    # 7. Text columns cleaning
    str_cols = [
        'ticket_id',
        'summarised_content',
        'summary',
        'conversation',
        'original_email',
        'common_extracted_details',
        'cognitive_reply',
        'final_category',
        'final_sub_category',
        'cognitive_history',
        'emails_txt'
    ]
    for col in str_cols:
        if col not in df.columns:
            df[col] = ''
        df[col] = df[col].fillna('').astype(str).str.strip()

    # Return standard input columns plus any extra contextual fields present
    available_cols = [c for c in EXACT_INPUT_COLS if c in df.columns]
    extra_cols = [c for c in df.columns if c not in EXACT_INPUT_COLS]
    return df[available_cols + extra_cols]


def load_raw_file(file_path: str) -> pd.DataFrame:
    """
    Reads raw interaction data from Excel or CSV file without transformations.
    """
    if not os.path.exists(file_path):
        raise FileNotFoundError(f"Input file not found: {file_path}")

    if file_path.endswith(('.xlsx', '.xls')):
        return pd.read_excel(file_path)
    elif file_path.endswith('.csv'):
        return pd.read_csv(file_path)
    else:
        raise ValueError(f"Unsupported file format for: {file_path}")


def load_input_data(file_path: str) -> pd.DataFrame:
    """
    Loads Excel or CSV interaction records into a standard DataFrame with exact columns:
    ticket_id (Varchar), summarised_content (Varchar), summary (Varchar),
    original_email (Varchar), common_extracted_details (Varchar), cognitive_reply (Varchar),
    final_category (Varchar), final_sub_category (Varchar), cognitive_history (Varchar), nftr (Boolean).
    """
    raw_df = load_raw_file(file_path)
    return normalize_case_dataframe(raw_df)




class InputProvider:
    """
    Provides normalized case records from various data sources.
    Flow: InputProvider -> Load raw data -> Shared schema normalizer -> Standardized cases
    """

    def __init__(self, limit: int = audit_limit):
        self.limit = limit

    def load(self, source: str = 'excel', file_path: Optional[str] = None,
             run_date: Optional[str] = None) -> pd.DataFrame:
        """
        Loads interaction data from Trino Delta Lake, CSV, or Excel file and normalizes using shared normalizer.
        """
        if source == 'trino':
            # queries/audit_cases.sql; rows already in the output table are left out.
            run_date = datetime.strptime(run_date or data_date, '%Y-%m-%d').strftime('%Y-%m-%d')
            print('MSG', f'Querying cases from Trino (queries/audit_cases.sql, data_date {run_date})...')
            raw_df = trino_query(read_audit_query(run_date), retry=2)
            if raw_df is None:
                raise RuntimeError('Trino query failed (error above). Check TRINO_* in .env and the query.')
            raw_df = drop_already_audited(raw_df)

        elif source == 'trino_base':
            print('MSG', 'Querying interactions from Trino Delta Lake using base_query...')
            audited = already_audited_cases()
            query = base_query
            if audited and audited != "''":
                # Inject exclusion if not already in query
                if 'not in' not in query:
                    query += f" AND c.case_number NOT IN ({audited})"
            raw_df = trino_query(query)
            if raw_df is not None and not raw_df.empty:
                raw_df['emails_txt'] = pd.Series(dtype='object')

        elif source == 'trino_report':
            print('MSG', 'Querying interactions from Trino Delta Lake non_voice_report...')
            case_numbers = already_audited_cases()
            exclusion_clause = f"and ticket_id not in ({case_numbers})" if case_numbers and case_numbers != "''" else ""
            non_voice_query = f"""
                with base as (
                    select 
                        cast(current_date as varchar) as audit_date,
                        case_number as ticket_id, 
                        audit_id,
                        email_subject as summarised_content,
                        customer_query as original_email,
                        cognitive_response as cognitive_reply,
                        category as final_category, 
                        sub_category as final_sub_category, 
                        case when is_ftr = 0 then true else false end as nftr,
                        row_number() over(partition by case_number order by start_datetime desc) as rn
                    from deltalake.dl_standard_customerservicemart.non_voice_report
                    where 
                        audit_status = 'Ready for Audit'
                        and cast(start_datetime as date) = date('{data_date}')
                )
                select *
                from base
                where rn = 1
                {exclusion_clause}
                limit {self.limit}
            """
            raw_df = trino_query(non_voice_query)

        else:
            if not file_path or not os.path.exists(file_path):
                raise FileNotFoundError(f"Input file not found: {file_path}")
            print('MSG', f'Loading interactions from file: {file_path}')
            raw_df = load_raw_file(file_path)

        if raw_df is None or len(raw_df) == 0:
            return pd.DataFrame()

        # Shared schema normalizer
        return self.normalize(raw_df)

    def normalize(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        Normalize all sources through the shared functions in this module.
        """
        return normalize_case_dataframe(df)


# ============================================================================
# 8. Email cleaning and identifier extraction
# ============================================================================

import re
import json
from html.parser import HTMLParser
from typing import Dict, List, Any, Optional, Tuple


def clean_identifier(val: str) -> str:
    """Strips leading/trailing punctuation and noise from extracted identifiers."""
    if not val:
        return ""
    val = val.strip().strip("'\"()[]:,-.")
    return val


def extract_entities(text: str) -> Dict[str, List[str]]:
    """
    Extracts structured identifiers: claim_numbers, policy_numbers, enrollment_ids, preauth_numbers.
    """
    entities = {
        "claim_numbers": [],
        "preauth_numbers": [],
        "policy_numbers": [],
        "enrollment_ids": []
    }
    if not text or not isinstance(text, str):
        return entities

    # 1. Claim Numbers: 3 letters - 4 digits - CL - 5-8 digits (e.g. GUR-0626-CL-0162099, BLR 0726 CL 0366675)
    cl_raw = re.findall(r'\b[A-Za-z]{3}[\s\-]?[0-9]{4}[\s\-]?CL[\s\-]?[0-9]{5,8}\b', text, re.IGNORECASE)
    entities["claim_numbers"] = list(dict.fromkeys([re.sub(r'\s+', '-', m.upper()) for m in cl_raw]))

    # 2. Pre-Auth Numbers: 3 letters - 4 digits - PA - 5-8 digits
    pa_raw = re.findall(r'\b[A-Za-z]{3}[\s\-]?[0-9]{4}[\s\-]?PA[\s\-]?[0-9]{5,8}\b', text, re.IGNORECASE)
    entities["preauth_numbers"] = list(dict.fromkeys([re.sub(r'\s+', '-', m.upper()) for m in pa_raw]))

    # 3. Enrollment ID / UHID / Member ID
    # Pattern A: Vidal standard format: e.g. GUR-CG-F0372-00926-0024835-B or BLR RL O0247 20726 0145500 C
    enroll_patterns = re.findall(
        r'\b[A-Za-z]{3}[\s\-][A-Za-z0-9]{2,4}[\s\-][A-Za-z0-9]{4,6}[\s\-][0-9]{3,6}[\s\-][0-9]{5,8}(?:[\s\-][A-Za-z0-9])?\b',
        text, re.IGNORECASE
    )
    # Pattern B: Explicitly labeled
    labeled_enroll = re.findall(
        r'(?:Enrollment\s*(?:ID|No)?|UHID|Member\s*ID)[:\s]+([A-Za-z0-9\-\/\s]{6,40})',
        text, re.IGNORECASE
    )
    all_enroll = []
    for m in enroll_patterns:
        cleaned = re.sub(r'\s+', '-', m.strip().upper())
        if cleaned not in entities["claim_numbers"] and cleaned not in entities["preauth_numbers"]:
            all_enroll.append(cleaned)

    for le in labeled_enroll:
        first_token = le.strip().split('\n')[0].strip()
        first_token = re.split(r'\s{2,}|,\s*|\s+(?:under|for|Claim|Policy|Patient|Name|DOA|DOD|Company|User|Contact|which)', first_token)[0].strip()
        cleaned = clean_identifier(first_token)
        # Avoid generic false positives
        if len(cleaned) >= 6 and cleaned.lower() not in ['number', 'details', 'enrollment', 'patient'] and cleaned not in entities["claim_numbers"]:
            all_enroll.append(cleaned)
    entities["enrollment_ids"] = list(dict.fromkeys(all_enroll))

    # 4. Policy Numbers
    # Format A: Labeled Policy Number / Policy No
    labeled_pol = re.findall(
        r'(?:Policy\s*(?:Number|No)?\.?)[:\s]+([A-Za-z0-9\-\/\s]{6,40})',
        text, re.IGNORECASE
    )
    all_pol = []
    for lp in labeled_pol:
        first_token = lp.strip().split('\n')[0].strip()
        first_token = re.split(r'\s{2,}|,\s*|\s+(?:under|for|Claim|Patient|DOA|DOD|Name|Company|User|Contact|which|is|was|has)', first_token)[0].strip()
        cleaned = clean_identifier(first_token)
        if len(cleaned) >= 6 and cleaned.lower() not in ['number', 'details', 'submission', 'patient'] and cleaned not in entities["claim_numbers"] and cleaned not in entities["enrollment_ids"]:
            all_pol.append(cleaned)

    # Format B: Numeric/Slash format like 143601/48/2027/175 or 140306/28/25/P1/17880849
    slash_pols = re.findall(r'\b[0-9]{5,9}\/[0-9]{2}\/[0-9]{4}\/[0-9]{2,6}\b', text)
    slash_pols2 = re.findall(r'\b[0-9]{5,9}\/[0-9]{2}\/[0-9]{2}\/[A-Za-z0-9]+\/[0-9]{6,10}\b', text)
    for sp in slash_pols + slash_pols2:
        if sp not in all_pol:
            all_pol.append(sp)

    entities["policy_numbers"] = list(dict.fromkeys(all_pol))
    return entities


def build_identifier_context_block(q_entities: Dict[str, List[str]], r_entities: Dict[str, List[str]]) -> str:
    """
    Constructs a readable markdown block clarifying customer-provided vs bot-retrieved identifiers.
    """
    lines = [
        "==================================================",
        "EXTRACTED IDENTIFIERS & VINGS LOOKUP CLARIFICATION",
        "=================================================="
    ]

    cl_q = ", ".join(q_entities.get("claim_numbers", [])) or "None provided in customer email"
    pol_q = ", ".join(q_entities.get("policy_numbers", [])) or "None provided in customer email"
    enr_q = ", ".join(q_entities.get("enrollment_ids", [])) or "None provided in customer email"
    pa_q = ", ".join(q_entities.get("preauth_numbers", [])) or "None provided in customer email"

    cl_r = ", ".join(r_entities.get("claim_numbers", [])) or "None"
    pa_r = ", ".join(r_entities.get("preauth_numbers", [])) or "None"

    lines.append("1. Customer-Provided Identifiers in Query:")
    lines.append(f"   - Claim Number(s): {cl_q}")
    lines.append(f"   - Policy Number(s): {pol_q}")
    lines.append(f"   - Enrollment ID / UHID(s): {enr_q}")
    lines.append(f"   - Pre-Auth Number(s): {pa_q}")
    lines.append("")
    lines.append("2. Bot-Retrieved Identifiers in Response:")
    lines.append(f"   - Claim Number(s): {cl_r}")
    lines.append(f"   - Pre-Auth Number(s): {pa_r}")
    lines.append("")
    lines.append("3. VINGS CROSS-REFERENCE & LOOKUP RULES (CRITICAL):")

    if (q_entities.get("policy_numbers") or q_entities.get("enrollment_ids")) and not q_entities.get("claim_numbers") and r_entities.get("claim_numbers"):
        lines.append(
            "   * IMPORTANT CONTEXT: The customer provided a Policy Number / Enrollment ID / UHID without an internal Claim Number, "
            "and the Cognitive Bot returned a Claim Number. Treat this as a candidate policy-to-claim mapping, not proof of a successful or accurate VINGS lookup. "
            "Do not treat it as a verified lookup; VINGS/Data Fetch are Not Applicable in the current no-backend-access scope. "
            "DO NOT expect the Claim Number to match the Policy Number or Enrollment ID string! They are different entity types. "
            "Do not fail VINGS/Data Fetch merely because the two identifier strings differ."
        )
    elif q_entities.get("claim_numbers") and r_entities.get("claim_numbers"):
        lines.append(
            "   * Customer provided Claim Number and Bot retrieved Claim Number. Verify they refer to the same claim."
        )
    else:
        lines.append(
            "   * Evaluate whether the bot appropriately retrieved records corresponding to the customer's identifier or correctly identified insufficient info."
        )

    return "\n".join(lines)



def clean_email(row: Dict[str, Any]) -> str:
    """
    Extracts the latest meaningful customer inquiry or cognitive bot reply
    from an email message row based on sender user name.
    """

    try:
        name = str(row.get("name", "")).strip().lower()
        subject = row.get("subject", "")
        email_body = row.get("textbody", "")

        if not email_body or not str(email_body).strip():
            return ""

        if name == "platform integration user":
            extraction_instruction = """
            Extract ONLY the latest meaningful email message written by the CUSTOMER.
            The email body may contain multiple emails, customer queries, TPA replies, forwarded messages,
            automated notifications, and system-generated content.
            - Identify and extract the latest actual message written by the customer.
            - Ignore replies written by the TPA, agents, or other internal teams.
            - Ignore automated notifications, signatures, disclaimers, and previous conversation history.
            """
        elif name == "cognitive user":
            extraction_instruction = """
            Extract ONLY the latest meaningful reply written by the TPA/agent TO THE CUSTOMER.
            The email body may contain the customer's original query, previous messages, TPA replies,
            and automated content.
            - Identify and extract the latest actual response written by the TPA/agent to the customer.
            - Ignore previous customer messages, internal notes, signatures, and disclaimers.
            """
        else:
            return str(email_body).strip()

        prompt = f"""
            You are an expert email extraction assistant for a Health Insurance Third-Party Administrator (TPA).
            Your task is to extract the correct email message based on the email sender/source.

            ## Extraction Rules
            {extraction_instruction}

            1. Preserve the extracted message exactly as written (do not paraphrase or summarize).
            2. Remove headers, signatures, confidentiality notices, and legal disclaimers.
            3. Preserve all claim numbers, policy numbers, member IDs, hospital names, dates, and amounts.
            4. If no meaningful message can be identified, return an empty string.

            ## Output
            Return ONLY the extracted email message as plain text. Do NOT return Markdown, JSON, or explanations.

            ## Input
            Source/User: {name}
            Subject: {subject}
            Email Body:
            {email_body}
        """
        output = trigger_api(prompt)
        return output.get("response", "").strip()

    except Exception as e:
        print("ERR", f"Error in cleaning email: {e}")
        return str(row.get("textbody", "")).strip()


# Section labels that may separate the customer email from the cognitive reply in a merged cell.
_REPLY_LABEL_RES = [
    re.compile(r'(?im)^[\s\-=*_#\[]*(?:cognitive|bot|tpa|vidal|agent)\s+(?:reply|response)\s*\]?\s*:?\s*$'),
    re.compile(r'(?im)^[\s\-=*_#\[]*(?:cognitive|bot|tpa|vidal|agent)\s+(?:reply|response)\s*\]?\s*:'),
    re.compile(r'(?im)^[\s\-=*_#\[]*(?:reply|response)\s*\]?\s*:'),
]
_CUSTOMER_LABEL_RE = re.compile(
    r'(?im)^[\s\-=*_#\[]*(?:customer\s+(?:email|mail|query|message)|original\s+(?:email|mail|message)'
    r'|user\s+query|customer)\s*\]?\s*:'
)
_SEPARATOR_CHARS = ' \t\r\n-=_*'

# email_thread of the audit data query: the customer email, a "Reply by Cognitive" /
# "Reply by Agent (<name>)" line, then the reply. Each part opens with Subject: / From: /
# To: / Cc: lines and "Email: <body>"; the body ends with the quoted history of older mails.
_REPLY_BY_RE = re.compile(r'(?im)^[ \t\-=*_#\[]*reply\s+by\s+(?:cognitive|agent)\b[^\n]*$')
_THREAD_HEADER_RE = re.compile(r'(?i)^(subject|from|to|cc|email)\s*:\s?(.*)$')
_THREAD_SUBJECT_RE = re.compile(r'(?im)^[ \t]*subject\s*:[ \t]*(\S[^\n]*)$')
# Start of the quoted history inside a body: "-----Original Message-----", an Outlook rule,
# a quoted "From:" header (Sent:/Date:/To: on the same or the next lines), "On ... wrote:",
# or the Cognitive "thread::<id>::" tag.
_QUOTED_HISTORY_RE = re.compile(
    r'(?im)^[ \t>]*(?:-{2,}[ \t]*original message[ \t]*-{2,}|_{5,}[ \t]*$'
    r'|from:[ \t].*(?:\n.*){0,3}?(?:sent|date|to)[ \t]*:|on[ \t].+wrote:[ \t]*$)'
    r'|thread::[\w\-]+::'
)


def _tidy_text(text: str) -> str:
    lines = [line.strip() for line in str(text or '').replace('\r\n', '\n').replace('\r', '\n').split('\n')]
    return re.sub(r'\n{3,}', '\n\n', '\n'.join(lines)).strip()


_HTML_TAG_RE = re.compile(r'<\s*/?\s*(html|body|div|p|br|table|tr|td|span|font|b|strong|ul|li)\b', re.I)


class _HtmlText(HTMLParser):
    """HTML to plain text; keeps line breaks and table cells (deduction tables matter)."""
    BLOCK = {'p', 'div', 'br', 'tr', 'li', 'ul', 'ol', 'table', 'blockquote',
             'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'hr'}
    SKIP = {'style', 'script', 'head', 'title'}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self._skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self._skip += 1
        elif tag in ('td', 'th'):
            self.parts.append(' | ')
        elif tag in self.BLOCK:
            self.parts.append('\n')

    def handle_startendtag(self, tag, attrs):
        if tag in self.BLOCK:
            self.parts.append('\n')

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            self._skip = max(0, self._skip - 1)
        elif tag in self.BLOCK:
            self.parts.append('\n')

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def html_to_text(text: str) -> str:
    """Email body as plain text: HTML bodies are converted, plain text is returned unchanged."""
    text = str(text or '')
    if not _HTML_TAG_RE.search(text):
        return text
    parser = _HtmlText()
    parser.feed(text)
    parser.close()
    lines = [re.sub(r'[ \t\xa0]+', ' ', line).strip() for line in ''.join(parser.parts).split('\n')]
    return '\n'.join(line[2:] if line.startswith('| ') else line for line in lines)


def _thread_part_body(part: str) -> str:
    """Body of one thread part: leading Subject/From/To/Cc lines dropped, text after 'Email:'."""
    lines = str(part or '').strip().split('\n')
    for i, line in enumerate(lines):
        m = _THREAD_HEADER_RE.match(line.strip())
        if not m:
            return _tidy_text('\n'.join(lines[i:]))
        if m.group(1).lower() == 'email':
            return _tidy_text(html_to_text('\n'.join([m.group(2)] + lines[i + 1:])))
    return ''


def strip_quoted_history(body: str) -> str:
    """The newest message of a body: everything from the first quoted older mail is cut."""
    m = _QUOTED_HISTORY_RE.search(body or '')
    if m and body[:m.start()].strip():
        return _tidy_text(body[:m.start()])
    return _tidy_text(body)


def thread_subject(conversation: str) -> str:
    """Subject of the latest customer email (first Subject: line of the thread)."""
    m = _THREAD_SUBJECT_RE.search(str(conversation or ''))
    return m.group(1).strip() if m else ''


def split_conversation(conversation: str) -> Tuple[str, str, str]:
    """
    Splits a merged email+reply cell into (customer_email, cognitive_reply, split_method).

    split_method is 'marker' when explicit section labels were found, 'llm' when the
    AI extractor separated them, and 'failed' when the reply could not be isolated
    (the whole text is then returned as the customer email).
    """
    text = str(conversation or '').strip()
    if not text or text.lower() in ('nan', 'none'):
        return '', '', 'failed'

    # 0. email_thread layout: "Reply by Cognitive" / "Reply by Agent (<name>)". The customer
    # email keeps its quoted history (context for the extractor); the reply is cut to the
    # message actually sent, since an Agent reply is audited as is.
    reply_by = _REPLY_BY_RE.search(text)
    if reply_by:
        customer = _thread_part_body(text[:reply_by.start()].strip(_SEPARATOR_CHARS))
        reply = strip_quoted_history(_thread_part_body(text[reply_by.end():]))
        if customer and reply:
            return customer, reply, 'marker'

    # 1. Deterministic split on explicit labels
    reply_m = None
    for pattern in _REPLY_LABEL_RES:
        reply_m = pattern.search(text)
        if reply_m:
            break
    if reply_m:
        cust_m = _CUSTOMER_LABEL_RE.search(text)
        if cust_m and cust_m.start() > reply_m.start():
            # Reply first, customer email quoted below it
            reply = text[reply_m.end():cust_m.start()]
            customer = text[cust_m.end():]
        else:
            customer = text[cust_m.end() if cust_m else 0:reply_m.start()]
            reply = text[reply_m.end():]
        customer = customer.strip(_SEPARATOR_CHARS)
        reply = reply.strip(_SEPARATOR_CHARS)
        if customer and reply:
            return customer, reply, 'marker'

    # 2. AI extraction fallback: same extractor used for raw SFDC email bodies
    customer = clean_email({"name": "Platform Integration User", "subject": "", "textbody": text})
    reply = clean_email({"name": "Cognitive User", "subject": "", "textbody": text})
    if customer and reply and customer.strip() != reply.strip():
        return customer.strip(), reply.strip(), 'llm'

    return text, '', 'failed'


def build_conversation_summary(
    customer_email: str = "",
    cognitive_reply: str = "",
    subject: str = "",
    fallback_summary: str = "",
    already_clean: bool = False,
    channel: str = COGNITIVE,
) -> str:
    """
    Builds a single cell string for the entire conversation:
    - Top part: Cleaned customer message
    - Bottom part: Cleaned message sent by cognitive bot ("Cognitive Reply:"), or the agent's
      reply as sent ("Agent Reply:"; not AI-cleaned, so its greeting and signature stay visible)
    - If email / reply is not available: fallback summary based on available data.
    """
    cust_clean = ""
    cog_clean = ""

    # 1. Process customer message
    cust_str = str(customer_email).strip() if customer_email else ""
    cog_str = str(cognitive_reply).strip() if cognitive_reply else ""
    if already_clean:
        # Parts were already extracted by the AI splitter; avoid a second extraction pass.
        cust_clean = cust_str if cust_str.lower() not in ["nan", "none"] else ""
        cog_clean = cog_str if cog_str.lower() not in ["nan", "none"] else ""
        cust_str = cog_str = ""

    if cust_str and cust_str.lower() not in ["nan", "none"]:
        cust_row = {
            "name": "Platform Integration User",
            "subject": subject or "Customer Query",
            "textbody": cust_str
        }
        extracted = clean_email(cust_row)
        cust_clean = extracted if extracted else cust_str

    # 2. Process cognitive reply (an agent reply is kept as sent)
    if channel == AGENT and cog_str and cog_str.lower() not in ["nan", "none"]:
        cog_clean = cog_str
    elif cog_str and cog_str.lower() not in ["nan", "none"]:
        cog_row = {
            "name": "Cognitive User",
            "subject": subject or "TPA Response",
            "textbody": cog_str
        }
        extracted = clean_email(cog_row)
        cog_clean = extracted if extracted else cog_str

    # 3. Assemble sections: Email Subject, Customer Email, Cognitive Reply
    sections = []
    if subject and str(subject).strip() and str(subject).strip().lower() not in ["nan", "none"]:
        clean_subj = str(subject).strip()
        if not clean_subj.lower().startswith("email subject:"):
            sections.append(f"Email Subject: {clean_subj}")
        else:
            sections.append(clean_subj)

    if cust_clean:
        sections.append(f"Customer Email:\n{cust_clean}")

    if cog_clean:
        sections.append(f"{REPLY_LABELS.get(channel, REPLY_LABELS[COGNITIVE])}\n{cog_clean}")

    if sections:
        return "\n\n----------------------------------------\n\n".join(sections)

    # 4. Fallback if mail not provided
    if fallback_summary and str(fallback_summary).strip() and str(fallback_summary).strip().lower() not in ["nan", "none"]:
        return str(fallback_summary).strip()

    return ""


# ============================================================================
# 9. Conversation preparation
# ============================================================================

import re
import json
from typing import Dict, Any, Optional
import pandas as pd



def _parse_datetime(value: Any) -> Optional[pd.Timestamp]:
    text = str(value or '').strip()
    if not text or text.lower() in ('nan', 'none', 'nat', 'null'):
        return None
    try:
        stamp = pd.Timestamp(value)
    except (ValueError, TypeError):
        return None
    if pd.isna(stamp):
        return None
    return stamp.tz_localize(None) if stamp.tzinfo is not None else stamp


def _parse_hours(value: Any) -> Optional[float]:
    try:
        hours = float(str(value).strip())
    except (TypeError, ValueError):
        return None
    return hours if hours == hours and hours > 0 else None  # rejects NaN and non-positive


def build_timing_context(row: Any) -> Tuple[str, bool, Optional[float]]:
    """
    Response-timing block for Follow-up Gap / TAT (Agent cases).
    Returns (text, timing_available, response_gap_hours). Timing is available only when the
    customer email time, the reply time and the TAT target (hours) are all supplied.
    The gap is in calendar hours; business-hour rules arrive with the Agent query.
    """
    email_dt = _parse_datetime(row.get('email_datetime'))
    reply_dt = _parse_datetime(row.get('reply_datetime'))
    tat_hours = _parse_hours(row.get('tat_hours'))
    gap = None
    if email_dt is not None and reply_dt is not None and reply_dt >= email_dt:
        gap = round((reply_dt - email_dt).total_seconds() / 3600, 2)
    if gap is None or tat_hours is None:
        return '', False, gap
    verdict = 'within' if gap <= tat_hours else 'BEYOND'
    text = (f"- Customer email received: {email_dt:%Y-%m-%d %H:%M}\n"
            f"- Agent reply sent: {reply_dt:%Y-%m-%d %H:%M}\n"
            f"- Response gap: {gap} hours (calendar hours)\n"
            f"- TAT target: {tat_hours:g} hours\n"
            f"- The reply was sent {verdict} the TAT target.")
    return text, True, gap


class ConversationPreprocessor:
    """
    Prepares and normalizes customer queries and cognitive bot / agent responses.
    """

    @staticmethod
    def unpack_cognitive_template(cognitive_reply: str) -> str:
        """
        Extracts human-readable content from JSON templates while preserving raw payload.
        """
        display_text = cognitive_reply
        try:
            parsed = json.loads(cognitive_reply)
            if isinstance(parsed, dict) and "parameters" in parsed:
                params = parsed.get("parameters", {})
                extracted_lines = []
                if params.get("person_name"):
                    extracted_lines.append(f"Customer Name: {params.get('person_name')}")

                table_headers = params.get("tableHeaders", [])
                table_rows = params.get("tableRows", [])
                if table_rows and isinstance(table_rows, list):
                    extracted_lines.append("Table / Response Details:")
                    for r in table_rows:
                        if isinstance(r, list):
                            if table_headers and len(table_headers) == len(r):
                                row_str = ", ".join(f"{h}: {val}" for h, val in zip(table_headers, r))
                            else:
                                row_str = " | ".join(str(val) for val in r)
                            extracted_lines.append(f"  - {row_str}")

                if params.get("leave_details"):
                    extracted_lines.append(f"Leave / WFH Approval Details: {params.get('leave_details')}")

                if params.get("documents"):
                    docs = params.get("documents")
                    docs_str = ", ".join(str(d) for d in docs) if isinstance(docs, list) else str(docs)
                    extracted_lines.append(f"Requested Documents: {docs_str}")

                if params.get("additional_remark"):
                    extracted_lines.append(f"Additional Remark: {params.get('additional_remark')}")

                if extracted_lines:
                    display_text = (
                        f"{cognitive_reply}\n\n"
                        f"[EXTRACTED CUSTOMER-FACING CONTENT FROM TEMPLATE]:\n"
                        + "\n".join(extracted_lines)
                    )
        except Exception:
            pass

        return display_text

    @classmethod
    def prepare_case(cls, row: pd.Series, source: str = 'excel') -> Dict[str, Any]:
        """
        Prepares a single case for audit, extracting identifiers, multi-turn conversation,
        and building unified conversation summaries.
        """
        ticket_id = str(row.get('ticket_id', '')).strip()
        channel = channel_of(row)
        reply_by = str(row.get('reply_by', '') or '').strip()
        if reply_by.lower() in ('nan', 'none'):
            reply_by = ''
        final_category = str(row.get('final_category', 'Cognitive')).strip()
        final_sub_category = str(row.get('final_sub_category', '')).strip()
        nftr_bool = bool(row.get('nftr', False))

        summarised_content = str(row.get('summarised_content', '')).strip()
        original_email = str(row.get('original_email', '')).strip()
        cognitive_reply = str(row.get('cognitive_reply', '')).strip()
        common_extracted_details = str(row.get('common_extracted_details', '')).strip()
        cognitive_history = str(row.get('cognitive_history', '')).strip()
        emails_txt = str(row.get('emails_txt', '')).strip()

        # Merged email+reply cell: split it unless both parts were supplied separately.
        conversation = str(row.get('conversation', '')).strip()
        if conversation.lower() in ('nan', 'none'):
            conversation = ''
        split_method = 'separate_fields'
        if conversation and not (original_email and cognitive_reply):
            split_customer, split_reply, split_method = split_conversation(conversation)
            original_email = original_email or split_customer
            cognitive_reply = cognitive_reply or split_reply
        elif not conversation:
            conversation = "\n\n".join(part for part in (original_email, cognitive_reply) if part)

        # Unpack cognitive JSON template
        cognitive_reply_display = cls.unpack_cognitive_template(cognitive_reply)

        # Build conversation summary
        curr_summary = str(row.get('summary', '')).strip()
        if not curr_summary or curr_summary.lower() in ['nan', 'none', '']:
            subj_m = re.search(r'EMAIL SUBJECT:\s*([^\n\r]+)', summarised_content, re.IGNORECASE)
            subj = subj_m.group(1).strip() if subj_m else (thread_subject(conversation) or 'Customer Inquiry')
            conv_summary = build_conversation_summary(
                customer_email=original_email,
                cognitive_reply=cognitive_reply_display,
                subject=subj,
                fallback_summary=summarised_content,
                already_clean=(split_method == 'llm'),
                channel=channel,
            )
            curr_summary = conv_summary if conv_summary else summarised_content

        # Pre-extract entities & build context.
        # IMPORTANT: q_entities must be derived only from customer-authored/query
        # content. ``curr_summary`` may contain the Cognitive Reply and CED may
        # contain backend-enriched identifiers. Including either source here can
        # incorrectly label a bot-retrieved claim number as customer-provided and
        # cause false "unnecessary clarification" audit failures.
        customer_side_summary = customer_side(curr_summary)
        customer_query_text = f"{customer_side_summary}\n{summarised_content}"
        q_entities = extract_entities(customer_query_text)
        r_entities = extract_entities(cognitive_reply)
        identifier_context = build_identifier_context_block(q_entities, r_entities)

        # Customer quoted one claim/preauth number and the reply answers about a different one.
        id_mismatch = any(
            q_entities.get(key) and r_entities.get(key)
            and not set(q_entities[key]) & set(r_entities[key])
            for key in ("claim_numbers", "preauth_numbers")
        )

        timing_context, timing_available, response_gap_hours = (
            build_timing_context(row) if channel == AGENT else ('', False, None)
        )

        return {
            "reply_channel": channel,
            "reply_by": reply_by,
            "channel_check": str(row.get('channel_check', '') or '').strip(),
            "timing_context": timing_context,
            "timing_available": timing_available,
            "response_gap_hours": response_gap_hours,
            "conversation": conversation,
            "split_method": split_method,
            "id_mismatch": id_mismatch,
            "ticket_id": ticket_id,
            "final_category": final_category,
            "final_sub_category": final_sub_category,
            "nftr_bool": nftr_bool,
            "summarised_content": summarised_content or curr_summary,
            "summary": curr_summary,
            "original_email": original_email,
            "cognitive_reply": cognitive_reply,
            "cognitive_reply_display": cognitive_reply_display,
            "common_extracted_details": common_extracted_details,
            "cognitive_history": cognitive_history,
            "emails_txt": emails_txt,
            "identifier_context": identifier_context
        }


# ============================================================================
# 10. Checkpoint recovery and versioning
# ============================================================================

import hashlib
import json
import os
from pathlib import Path
import tempfile



def audit_version(model=""):
    root = Path(__file__).resolve().parent
    files = [root / name for name in ('helper.py', 'logger.py', 'main.py', 'config.py')]
    files += sorted((root / 'prompts').glob('*.py'))
    digest = hashlib.sha256((POLICY_VERSION + model).encode())
    for path in files:
        digest.update(str(path.relative_to(root)).encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


class CheckpointManager:
    def __init__(self, checkpoint_path='audit_checkpoint.json', interval=10, logger=None, version=None):
        self.checkpoint_path = Path(checkpoint_path)
        self.interval = max(1, interval)
        self.logger = logger
        self.version = version or audit_version()
        self.keys = {}
        self.run_id = ''

    def _warn(self, message):
        if self.logger:
            self.logger.add('WRN', message)

    def prepare(self, df, resume=False):
        """Return restored result rows only for this exact input and audit version."""
        self.keys = {}
        occurrences = {}
        for index, row in df.iterrows():
            record = {col: str(row.get(col, '')) for col in EXACT_INPUT_COLS + CONTEXT_INPUT_COLS}
            digest = hashlib.sha256(json.dumps(record, sort_keys=True).encode()).hexdigest()
            ordinal = occurrences.get(digest, 0)
            occurrences[digest] = ordinal + 1
            self.keys[index] = f'{digest}:{ordinal}'
        self.run_id = hashlib.sha256(json.dumps(sorted(self.keys.values())).encode()).hexdigest()
        if not resume or not self.checkpoint_path.exists():
            return []
        try:
            payload = json.loads(self.checkpoint_path.read_text(encoding='utf-8'))
            if payload.get('version') != self.version or payload.get('run_id') != self.run_id:
                self._warn('Checkpoint input or audit version differs; auditing the batch again.')
                return []
            saved = payload.get('results', {})
            restored = []
            for index, key in self.keys.items():
                result = saved.get(key)
                if self.is_complete(result):
                    restored.append({**result, '_index': index})
            return restored
        except (ValueError, OSError, AttributeError, TypeError):
            self._warn('Checkpoint is unreadable; auditing the batch again.')
            return []

    @staticmethod
    def is_complete(result):
        if not isinstance(result, dict) or result.get('is_valid') is not True:
            return False
        try:
            if float(str(result.get('confidence_score', '0')).rstrip('%')) <= 0:
                return False
        except (TypeError, ValueError):
            return False
        if result.get('critical_event_generated') not in ('Yes', 'No'):
            return False
        channel = channel_of(result)
        if any(result.get(col) not in ('Yes', 'No') for col in required_columns(channel)):
            return False
        return all(result.get(col) in ('Yes', 'No', 'Not Applicable') for col in conditional_columns(channel))

    def save_checkpoint(self, base_df, audit_results, current_index, total_cases, force=False):
        if not force and (current_index + 1) % self.interval and current_index + 1 != total_cases:
            return
        if not audit_results:
            return
        if not self.keys:
            self.prepare(base_df)
        payload = {
            'version': self.version, 'run_id': self.run_id,
            'results': {
                self.keys[result['_index']]: {k: v for k, v in result.items() if k != '_index'}
                for result in audit_results
            },
        }
        temporary = None
        try:
            self.checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
            fd, temporary = tempfile.mkstemp(prefix='.checkpoint_', dir=self.checkpoint_path.parent)
            with os.fdopen(fd, 'w', encoding='utf-8') as stream:
                json.dump(payload, stream, ensure_ascii=False, allow_nan=False)
            os.replace(temporary, self.checkpoint_path)
        except (OSError, ValueError, TypeError):
            self._warn('Checkpoint save failed; the previous checkpoint was preserved.')
        finally:
            if temporary and os.path.exists(temporary):
                os.unlink(temporary)


# ============================================================================
# 11. Response parsing and evidence validation
# ============================================================================

import re
import json
import html
from typing import Dict, Any, Tuple, Optional


# Every parameter column of both channels (prompts/parameters.py)
AUDIT_PARAMETER_COLS = list(ALL_COLUMNS)


class AIResponseParser:
    """
    Centralized parser and validator for AI audit responses.

    Channel-aware: only the case's channel parameters are validated; the other channel's own
    parameters are set to Yes (forced_yes_columns) and never scored.
    """

    # The Agent prompt calls the reply "agent_reply"; evidence is checked against the same field.
    _SOURCE_ALIASES = {'agent_reply': 'cognitive_reply_display', 'agent_reply_display': 'cognitive_reply_display'}

    @classmethod
    def _canonicalize_sources(cls, parsed_json: Dict[str, Any]) -> None:
        def fix(entries):
            if isinstance(entries, list):
                for entry in entries:
                    if isinstance(entry, dict) and entry.get('source') in cls._SOURCE_ALIASES:
                        entry['source'] = cls._SOURCE_ALIASES[entry['source']]
        evidence = parsed_json.get('parameter_evidence')
        if isinstance(evidence, dict):
            for entries in evidence.values():
                fix(entries)
        fix(parsed_json.get('critical_event_evidence'))

    @staticmethod
    def _evidence_text(value):
        text = html.unescape(str(value or ""))
        text = re.sub(r'<[^>]+>', ' ', text)
        return re.sub(r"\s+", " ", text).strip()

    @classmethod
    def validate_evidence(cls, entries, case_data, minimum=1):
        """Check references against supplied text; this does not prove semantic correctness."""
        allowed = {
            "original_email", "cognitive_reply_display", "cognitive_reply",
            "summarised_content", "final_category", "final_sub_category",
            "cognitive_history", "emails_txt",
        }
        if not isinstance(entries, list) or len(entries) < minimum:
            return False
        distinct = set()
        for entry in entries:
            if not isinstance(entry, dict) or not isinstance(entry.get('source'), str) or entry.get("source") not in allowed:
                return False
            source = entry["source"]
            quote = cls._evidence_text(entry.get("quote"))
            if len(quote) < 4:
                return False
            if case_data is not None and quote not in cls._evidence_text(case_data.get(source, "")):
                return False
            distinct.add((source, quote))
        return len(distinct) >= minimum

    @staticmethod
    def _reply_is_empty(case_data) -> bool:
        """True when the case data shows no cognitive reply was sent to the customer."""
        if not isinstance(case_data, dict):
            return False
        return not any(
            str(case_data.get(key, "") or "").strip().lower() not in ("", "none", "nan", "null")
            for key in ("cognitive_reply", "cognitive_reply_display")
        )

    @staticmethod
    def _specific_reason(value):
        return isinstance(value, str) and len(value.strip()) >= 15 and value.strip().lower() not in {
            "defect detected", "insufficient evidence", "all parameters satisfied",
            "not applicable", "outside current scope",
        }

    @staticmethod
    def clean_raw_response(raw_text: str) -> str:
        """Removes markdown code fences and extraneous leading/trailing whitespace."""
        if not raw_text:
            return ""
        text = raw_text.strip()
        # Remove ```json ... ``` or ``` ... ```
        if text.startswith("```"):
            text = re.sub(r'^```(?:json)?\s*', '', text, flags=re.IGNORECASE)
            text = re.sub(r'\s*```$', '', text)
            text = text.strip()
        return text

    @staticmethod
    def extract_json_object(text: str) -> Optional[Dict[str, Any]]:
        """
        Extracts and parses JSON object from text, handling possible embedded commentary.
        """
        cleaned = AIResponseParser.clean_raw_response(text)
        if not cleaned:
            return None

        # 1. Direct parse attempt
        try:
            parsed = json.loads(cleaned)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            pass

        # 2. Extract substring between first { and last }
        start_idx = cleaned.find("{")
        end_idx = cleaned.rfind("}")
        if start_idx != -1 and end_idx != -1 and end_idx > start_idx:
            json_substr = cleaned[start_idx:end_idx + 1]
            try:
                parsed = json.loads(json_substr)
                if isinstance(parsed, dict):
                    return parsed
            except Exception:
                pass

        return None

    @staticmethod
    def normalize_metric_value(val: Any) -> str:
        """
        Normalizes a parameter evaluation into one of four explicit states:
        - 'Yes' : Parameter satisfied / passed
        - 'No' : Parameter failed / defect detected
        - 'Not Applicable' : Parameter is outside the case/current audit scope
        - 'Not Evaluated' : Missing, malformed, or evaluation failure
        """
        if val is None:
            return "Not Evaluated"

        val_str = str(val).strip().lower()

        if val_str in ["yes", "true", "1", "pass", "passed", "satisfied"]:
            return "Yes"
        elif val_str in ["no", "false", "0", "fail", "failed", "defect"]:
            return "No"
        elif val_str in ["not applicable", "n/a", "na", "not_applicable"]:
            return "Not Applicable"
        else:
            return "Not Evaluated"

    @staticmethod
    def normalize_confidence(conf_val: Any) -> str:
        """
        Normalizes confidence score into standard percentage string (e.g., '95%').
        Defaults to '0%' if missing/invalid on failure or '90%' default.
        """
        if conf_val is None:
            return "0%"
        raw = str(conf_val).replace('%', '').strip()
        try:
            num = float(raw)
            if 0 < num <= 1.0:
                num = num * 100.0
            num = max(0.0, min(100.0, num))
            return f"{round(num)}%"
        except Exception:
            return "0%" if not raw else f"{raw}%"

    @staticmethod
    def validate_confidence(conf_val: Any) -> Tuple[bool, str, Optional[float]]:
        """
        Validates that confidence_score is numeric and within range [0, 100] or [0.0, 1.0].
        Returns (is_valid, error_msg, normalized_float).
        """
        if conf_val is None:
            return False, "confidence_score is missing", None
        raw = str(conf_val).replace('%', '').strip()
        try:
            num = float(raw)
            if 0 < num <= 1.0:
                num = num * 100.0
            if 0.0 <= num <= 100.0:
                return True, "", round(num, 1)
            else:
                return False, f"confidence_score '{conf_val}' out of range [0, 100%]", None
        except Exception:
            return False, f"confidence_score '{conf_val}' is not numeric", None

    @classmethod
    def validate_response(cls, parsed_json: Dict[str, Any], case_data: Optional[Dict[str, Any]] = None) -> Tuple[bool, str]:
        """
        Validates parsed AI response against prompt evaluation rules:
        1. All 10 required audit parameters are present.
        2. Parameter names and values are valid.
        3. confidence_score is numeric and within range [0, 100%].
        4. Failed parameters require individual explanations and source evidence.
        5. Critical-event overrides include a type and evidence-based reason.
        6. Interaction/ticket matches case_data when present.
        """
        if not isinstance(parsed_json, dict):
            return False, "Parsed AI response is not a valid JSON dictionary"

        channel = channel_of(case_data)
        params = channel_parameters(channel)
        exclusions = scope_exclusions(channel, case_data)

        # 1. Verify presence of every parameter audited for this channel
        missing_params = [col for col, _, _, _ in params if col not in parsed_json]
        if missing_params:
            return False, f"Missing required audit parameters: {', '.join(missing_params)}"

        # 2. Validate confidence_score
        raw_conf = parsed_json.get("confidence_score")
        conf_valid, conf_err, _ = cls.validate_confidence(raw_conf)
        if not conf_valid:
            return False, conf_err

        # 3. Validate parameter remarks for failed parameters
        param_remarks = parsed_json.get("parameter_remarks", {})
        if not isinstance(param_remarks, dict):
            param_remarks = {}

        for col_name, display_name, _, spec in params:
            if col_name in exclusions:
                continue
            norm_val = cls.normalize_metric_value(parsed_json.get(col_name))
            if norm_val == 'Not Evaluated' and parsed_json.get(col_name) != 'Not Evaluated':
                return False, f"Invalid evaluation state for '{display_name}'"
            if norm_val == "Not Applicable" and col_name in required_columns(channel) and not NOT_APPLICABLE_AS_YES:
                return False, f"Required parameter '{display_name}' cannot be Not Applicable"
            p_key = col_name.replace("_generated", "")
            p_rem = param_remarks.get(p_key) or param_remarks.get(display_name, "")
            if norm_val == "No":
                if not cls._specific_reason(p_rem):
                    return False, f"Defect for '{display_name}' requires a specific parameter remark"
                # Evidence is optional after repair_response(); any evidence still present must verify.
                evidence = parsed_json.get("parameter_evidence", {})
                if not isinstance(evidence, dict):
                    return False, "parameter_evidence must be an object"
                if evidence.get(p_key) and not cls.validate_evidence(evidence.get(p_key), case_data):
                    return False, f"Defect for '{display_name}' has unverifiable source/quote evidence"
                # A fatal defect zeroes the score: it must be proven by a verified quote.
                if spec.severity == FATAL and not evidence.get(p_key):
                    return False, f"Fatal defect for '{display_name}' requires verifiable source/quote evidence"
            elif norm_val in {"Not Applicable", "Not Evaluated"}:
                if not cls._specific_reason(p_rem):
                    return False, f"'{display_name}' requires a reason for {norm_val}"

        # 4. Validate severity override fields. A critical event must be explicit and evidenced.
        critical_val = parsed_json.get("critical_event_generated")
        if not isinstance(critical_val, str) or critical_val not in {"Yes", "No"}:
            return False, "critical_event_generated must explicitly be Yes or No"
        if any(key not in parsed_json for key in (
            "critical_event_type", "critical_event_reason", "critical_event_evidence"
        )):
            return False, "Critical-event type, reason, and evidence fields are required"
        if critical_val == "Yes":
            critical_type = str(parsed_json.get("critical_event_type", "") or "").strip()
            critical_reason = str(parsed_json.get("critical_event_reason", "") or "").strip()
            if critical_type not in CRITICAL_TYPES:
                return False, "critical_event_type must be a supported severe-event type"
            if not cls._specific_reason(critical_reason):
                return False, "critical_event_generated is Yes but critical_event_reason lacks evidence"
            evidence = parsed_json["critical_event_evidence"]
            if cls._reply_is_empty(case_data):
                # No response was sent: there is nothing to quote from the reply.
                if not cls.validate_evidence(evidence, case_data, minimum=1):
                    return False, "Critical event requires a verifiable customer-request reference"
                if not {entry['source'] for entry in evidence}.intersection({
                    'original_email', 'emails_txt', 'cognitive_history'
                }):
                    return False, "Critical evidence must include original email/history"
            else:
                if not cls.validate_evidence(evidence, case_data, minimum=2):
                    return False, "Critical event requires two verifiable source/quote references"
                sources = {entry['source'] for entry in evidence}
                if not sources.intersection({'cognitive_reply', 'cognitive_reply_display'}) or not sources.intersection({
                    'original_email', 'emails_txt', 'cognitive_history'
                }):
                    return False, "Critical evidence must include reply and original email/history"
        elif parsed_json['critical_event_reason'] or parsed_json['critical_event_evidence'] or parsed_json['critical_event_type'] not in ('None', ''):
            return False, "Non-critical result must not contain a critical reason or evidence"

        # 5. Check ticket_id consistency if provided in response
        if case_data and isinstance(case_data, dict):
            resp_ticket = str(parsed_json.get("ticket_id") or parsed_json.get("case_number") or "").strip()
            expected_ticket = str(case_data.get("ticket_id", "")).strip()
            if resp_ticket and expected_ticket and resp_ticket != expected_ticket:
                # If both are valid tickets and mismatch, flag inconsistency
                if resp_ticket.lower() != expected_ticket.lower():
                    return False, f"Ticket ID in AI response ('{resp_ticket}') does not match expected case ('{expected_ticket}')"

        return True, ""

    @classmethod
    def repair_response(cls, parsed_json: Dict[str, Any], case_data: Optional[Dict[str, Any]] = None) -> List[str]:
        """
        Lenient repair of minor model-output gaps so a usable audit is not discarded.

        Keeps the model's verdicts. Fills missing/short remarks with defaults, drops evidence
        quotes that cannot be verified, converts a Not Applicable required parameter to
        Not Evaluated, and downgrades an unsupported CRITICAL flag to No. Returns notes describing
        each repair. Structural problems (missing parameters, invalid confidence, missing or
        malformed critical flag) are left for validate_response() to reject.
        """
        notes: List[str] = []
        channel = channel_of(case_data)
        params = channel_parameters(channel)
        exclusions = scope_exclusions(channel, case_data)

        # Canonicalize remark keys: accept '<key>', '<key>_generated', either display name, any case.
        raw_remarks = parsed_json.get("parameter_remarks")
        raw_remarks = raw_remarks if isinstance(raw_remarks, dict) else {}
        lowered = {str(k).strip().lower(): v for k, v in raw_remarks.items()}
        remarks: Dict[str, Any] = {}
        for col_name, display_name, _, _ in params:
            p_key = col_name.replace("_generated", "")
            other_spec = BY_COLUMN[col_name].spec(AGENT if channel == COGNITIVE else COGNITIVE)
            candidates = (p_key, col_name, display_name) + ((other_spec.name,) if other_spec else ())
            for candidate in candidates:
                value = lowered.get(candidate.lower())
                if isinstance(value, str) and value.strip():
                    remarks[p_key] = value.strip()
                    break
        for key, value in raw_remarks.items():
            remarks.setdefault(key, value)
        parsed_json["parameter_remarks"] = remarks

        evidence = parsed_json.get("parameter_evidence")
        evidence = dict(evidence) if isinstance(evidence, dict) else {}
        for key in list(evidence):
            if key.endswith("_generated"):
                evidence.setdefault(key.replace("_generated", ""), evidence.pop(key))
        ai_remarks = str(parsed_json.get("ai_remarks", "") or "")

        for col_name, display_name, _, spec in params:
            if col_name in exclusions or col_name not in parsed_json:
                continue
            p_key = col_name.replace("_generated", "")
            norm_val = cls.normalize_metric_value(parsed_json.get(col_name))

            if norm_val == "Not Applicable" and col_name in required_columns(channel) and not NOT_APPLICABLE_AS_YES:
                parsed_json[col_name] = "Not Evaluated"
                norm_val = "Not Evaluated"
                if not cls._specific_reason(remarks.get(p_key)):
                    remarks[p_key] = "Model marked a required check Not Applicable; manual review needed."
                notes.append(f"{display_name}: Not Applicable converted to Not Evaluated")

            if norm_val == "No":
                if not cls._specific_reason(remarks.get(p_key)):
                    fragment = next((part.split(":", 1)[1].strip() for part in ai_remarks.split(";")
                                     if ":" in part and display_name.lower() in part.lower()), "")
                    remarks[p_key] = fragment if cls._specific_reason(fragment) else \
                        "Defect identified by the AI auditor (no specific remark returned)."
                    notes.append(f"{display_name}: remark filled")
                entries = evidence.get(p_key)
                if entries:
                    kept = [e for e in (entries if isinstance(entries, list) else [])
                            if cls.validate_evidence([e], case_data)]
                    if len(kept) != (len(entries) if isinstance(entries, list) else 1):
                        notes.append(f"{display_name}: unverifiable evidence quote dropped")
                    evidence[p_key] = kept
                if spec.severity == FATAL and not evidence.get(p_key):
                    # A fatal No zeroes the score; without a verified quote it goes to review instead.
                    parsed_json[col_name] = "Not Evaluated"
                    remarks[p_key] = ("Fatal defect reported without a verifiable quote; manual review needed. "
                                      f"Model remark: {remarks.get(p_key, '')}")
                    notes.append(f"{display_name}: fatal No sent to review (unverifiable evidence)")
            elif norm_val == "Not Applicable":
                if not cls._specific_reason(remarks.get(p_key)):
                    remarks[p_key] = ("Non-clinical query; no medical judgment involved."
                                      if col_name == "medical_validation_generated"
                                      else "Not applicable to this interaction.")
            elif norm_val == "Not Evaluated":
                if not cls._specific_reason(remarks.get(p_key)):
                    remarks[p_key] = "Insufficient visible evidence to evaluate; manual review needed."

        parsed_json["parameter_evidence"] = {k: v for k, v in evidence.items() if v}

        # Critical-event fields: keep strict evidence for CRITICAL, but downgrade instead of discarding.
        critical_val = parsed_json.get("critical_event_generated")
        if isinstance(critical_val, str) and critical_val in {"Yes", "No"}:
            parsed_json.setdefault("critical_event_type", "None")
            parsed_json.setdefault("critical_event_reason", "")
            parsed_json.setdefault("critical_event_evidence", [])
            if critical_val == "Yes":
                entries = parsed_json.get("critical_event_evidence")
                entries = [e for e in (entries if isinstance(entries, list) else [])
                           if cls.validate_evidence([e], case_data)]
                sources = {e.get("source") for e in entries}
                reply_empty = cls._reply_is_empty(case_data)
                supported = (
                    str(parsed_json.get("critical_event_type", "")).strip() in CRITICAL_TYPES
                    and cls._specific_reason(str(parsed_json.get("critical_event_reason", "") or ""))
                    and cls.validate_evidence(entries, case_data, minimum=1 if reply_empty else 2)
                    and (reply_empty or sources.intersection({"cognitive_reply", "cognitive_reply_display"}))
                    and sources.intersection({"original_email", "emails_txt", "cognitive_history"})
                )
                if supported:
                    parsed_json["critical_event_evidence"] = entries
                else:
                    critical_val = "No"
                    parsed_json["critical_event_generated"] = "No"
                    notes.append("Critical event downgraded to No: insufficient verifiable evidence")
            if critical_val == "No":
                parsed_json["critical_event_type"] = "None"
                parsed_json["critical_event_reason"] = ""
                parsed_json["critical_event_evidence"] = []

        return notes

    @classmethod
    def make_not_evaluated_result(cls, reason: str, raw_parsed: Optional[Dict[str, Any]] = None,
                                  channel: str = COGNITIVE) -> Dict[str, Any]:
        """
        Creates a standardized 'Not Evaluated' result dictionary with clear failure reasons.
        The channel's own parameters are Not Evaluated (excluded ones Not Applicable); the other
        channel's own parameters are Yes.
        """
        channel = normalize_channel(channel)
        failure_dict: Dict[str, Any] = {
            "reply_channel": channel,
            "is_parsed": raw_parsed is not None,
            "is_valid": False,
            "validation_error": reason,
            "confidence_score": "0%",
            "critical_event_generated": "Not Evaluated",
            "critical_event_type": "",
            "critical_event_reason": reason,
            "critical_event_evidence": [],
            "parameter_evidence": {},
            "ai_remarks": f"[NOT EVALUATED] {reason}",
            "parameter_remarks": {},
            "failed_parameters": [],
            "not_evaluated_parameters": list(AUDIT_PARAMETER_COLS),
            "passed_count": 0,
            "raw_parsed": raw_parsed or {}
        }
        not_audited, excluded = set(not_audited_columns(channel)), excluded_columns(channel)
        for col in AUDIT_PARAMETER_COLS:
            failure_dict[col] = (not_audited_value(channel) if col in not_audited
                                 else ("Not Applicable" if col in excluded else "Not Evaluated"))
        failure_dict['not_evaluated_parameters'] = [c for c in columns_for(channel) if c not in excluded]
        failure_dict["category_subcategory_accuracy_generated"] = "Not Evaluated"
        for col in COPILOT_MODEL_COLUMNS:
            failure_dict[col] = None
        return failure_dict

    @staticmethod
    def copilot_values(parsed_json: Dict[str, Any], channel: str) -> Dict[str, Optional[str]]:
        """Co Pilot section written by the model (Agent cases only; None on Cognitive cases)."""
        values: Dict[str, Optional[str]] = {}
        for col in COPILOT_MODEL_COLUMNS:
            raw = parsed_json.get(col) if channel == AGENT else None
            text = str(raw).strip() if raw is not None else ''
            values[col] = None if text.lower() in ('', 'none', 'null', 'nan', 'n/a', 'na') else text
        return values

    @classmethod
    def parse(cls, raw_response: str, case_data: Optional[Dict[str, Any]] = None, error_context: str = "") -> Dict[str, Any]:
        """
        Parses and validates raw AI response into validated dictionary of 10 parameters,
        confidence, remarks, and validation status.

        NEVER treats missing results as 'Yes'. If parsing or validation fails,
        returns parameters as 'Not Evaluated' with a clear reason.
        """
        parsed_json = cls.extract_json_object(raw_response)
        channel = channel_of(case_data)

        if not parsed_json:
            reason = error_context or "AI Gateway returned empty or unparseable response"
            return cls.make_not_evaluated_result(reason=reason, channel=channel)

        # Apply fixed scope before validating model judgments; excluded defects cannot count.
        parsed_json = dict(parsed_json)
        remarks = parsed_json.get('parameter_remarks')
        parsed_json['parameter_remarks'] = dict(remarks) if isinstance(remarks, dict) else {}
        for col, remark in scope_exclusions(channel, case_data).items():
            parsed_json[col] = 'Not Applicable'
            parsed_json['parameter_remarks'][col.replace('_generated', '')] = remark
        # The other channel's own parameters are not audited for this case: Yes on a Cognitive
        # case, empty on an Agent case.
        for col in not_audited_columns(channel):
            parsed_json[col] = not_audited_value(channel)
        cls._canonicalize_sources(parsed_json)

        # Repair minor output gaps (short remarks, unverifiable quotes, unsupported CRITICAL)
        repair_notes = cls.repair_response(parsed_json, case_data=case_data)

        # Validate parsed result against SOP quality requirements
        is_valid, validation_error = cls.validate_response(parsed_json, case_data=case_data)
        if not is_valid:
            return cls.make_not_evaluated_result(reason=f"Validation failed: {validation_error}",
                                                 raw_parsed=parsed_json, channel=channel)

        # Process valid JSON response
        result: Dict[str, Any] = {
            "reply_channel": channel,
            "is_parsed": True,
            "is_valid": True,
            "validation_error": "",
            "validation_notes": "; ".join(repair_notes),
            "raw_parsed": parsed_json
        }

        # Normalize confidence
        raw_conf = parsed_json.get("confidence_score")
        result["confidence_score"] = cls.normalize_confidence(raw_conf)

        # Remarks & Parameter Remarks
        param_remarks = parsed_json.get("parameter_remarks")
        if not isinstance(param_remarks, dict):
            param_remarks = {}
        result["parameter_remarks"] = param_remarks
        result["parameter_evidence"] = parsed_json.get("parameter_evidence", {})

        passed_count = 0
        failed_params = []
        fatal_params = []
        not_eval_params = []
        not_applicable_params = []

        not_audited = set(not_audited_columns(channel))
        for col_name in AUDIT_PARAMETER_COLS:
            result[col_name] = (not_audited_value(channel) if col_name in not_audited
                                else cls.normalize_metric_value(parsed_json.get(col_name)))
        result.update(cls.copilot_values(parsed_json, channel))
        if channel == AGENT and result.get('correct_category') is None and result['tagging_accuracy_generated'] == 'Yes':
            # Tagging judged correct: the existing tags are the correct ones.
            result['correct_category'] = str((case_data or {}).get('final_category', '') or '').strip() or None
            if result.get('correct_sub_category') is None:
                result['correct_sub_category'] = str((case_data or {}).get('final_sub_category', '') or '').strip() or None

        for col_name, display_name, _, spec in channel_parameters(channel):
            norm_val = result[col_name]
            if norm_val == "Yes":
                passed_count += 1
            elif norm_val == "No":
                failed_params.append(display_name)
                if spec.severity == FATAL:
                    fatal_params.append(display_name)
            elif norm_val == "Not Applicable":
                not_applicable_params.append(display_name)
            else:
                not_eval_params.append(display_name)

        result["passed_count"] = passed_count
        result["failed_parameters"] = failed_params
        result["fatal_parameters"] = fatal_params
        result["not_evaluated_parameters"] = not_eval_params
        result["not_applicable_parameters"] = not_applicable_params

        result["critical_event_generated"] = cls.normalize_metric_value(
            parsed_json.get("critical_event_generated", "No")
        )
        result["critical_event_type"] = str(parsed_json.get("critical_event_type", "") or "").strip()
        result["critical_event_reason"] = str(parsed_json.get("critical_event_reason", "") or "").strip()
        result["critical_event_evidence"] = parsed_json["critical_event_evidence"]

        # Auxiliary diagnostic intent classification parameter (0% weight, not counted in quality score)
        raw_cat_val = parsed_json.get("category_subcategory_accuracy_generated")
        if raw_cat_val is not None:
            result["category_subcategory_accuracy_generated"] = cls.normalize_metric_value(raw_cat_val)
        else:
            result["category_subcategory_accuracy_generated"] = result.get("tagging_accuracy_generated", "Not Evaluated")

        # Build remarks from validated parameter decisions, excluding out-of-scope claims.
        # Agent cases also report observations: gaps the model noted on a parameter it passed
        # (e.g. claim status given, shortfall reason not given); they never affect the score.
        notes, observations = [], []
        for col, name, _, spec in channel_parameters(channel):
            reason = param_remarks.get(col.replace('_generated', '')) or param_remarks.get(name, '')
            if result[col] in {'No', 'Not Evaluated'}:
                prefix = "FATAL " if spec.severity == FATAL and result[col] == 'No' else ""
                notes.append(f"{prefix}{name}: {reason}")
            elif channel == AGENT and result[col] == 'Yes':
                observation = cls.observation_text(reason)
                if observation:
                    observations.append(f"Observation - {name}: {observation}")
        if result['critical_event_generated'] == 'Yes':
            notes.append(f"Critical event: {result['critical_event_reason']}")
        result['ai_remarks'] = '; '.join(notes + observations)
        return result

    _OBSERVATION_RE = re.compile(r'observation\s*:\s*(.+)', re.IGNORECASE | re.DOTALL)

    @classmethod
    def observation_text(cls, remark: Any) -> str:
        """The note after 'Observation:' in a passed parameter's remark, or ''."""
        match = cls._OBSERVATION_RE.search(str(remark or ''))
        return ' '.join(match.group(1).split()) if match else ''


# ============================================================================
# 12. Scoring and batch metrics
# ============================================================================

from typing import Dict, Any, List, Optional
import pandas as pd


SCORE_WEIGHT_MAPPING = {col: weight for col, _, weight in PARAMETERS_LIST}

def calculate_case_score(row: pd.Series) -> Dict[str, Any]:
    """
    Calculates total weighted quality score and audit status for a single interaction.

    Explicitly respects the four-state evaluation:
    - 'Yes': Awards parameter weight
    - 'No': Included in the applicable denominator and recorded as a defect
    - 'Not Applicable': Excluded from the score denominator
    - 'Not Evaluated': Excluded from the evaluated score and flags the case for review

    The percentage is normalized over evaluated, applicable parameters. Final status is
    severity/rule driven and is not inferred from percentage thresholds.

    Only the case's reply-channel parameters count (prompts/parameters.py); the other channel's
    own parameters are stored as Yes and ignored here. A fatal parameter (Agent) carries no
    weight: a No sets the score to 0 and the status to CRITICAL; Not Evaluated sends the case
    to review.
    """
    channel = channel_of(row)
    passed_weight = 0
    evaluated_weight = 0
    applicable_weight = 0
    judged_weight = 0  # weight the AI actually judged Yes/No (N/A excluded)
    passed_params = []
    failed_params = []
    fatal_params = []
    not_applicable_params = []
    unevaluated_params = []

    for col_name, display_name, weight, spec in channel_parameters(channel):
        raw_val = row.get(col_name)
        val = str(raw_val).strip().lower() if pd.notna(raw_val) else "not evaluated"
        if val in ['not applicable', 'n/a', 'na', 'not_applicable']:
            val = 'Not Applicable'
        val = enforce_applicability(col_name, val, channel).lower()

        # A fatal parameter has 0 weight; a No zeroes the score below.
        if spec.severity == FATAL and val in ["no", "false", "0", "fail", "failed", "defect"]:
            fatal_params.append(display_name)

        if val in ["yes", "true", "1", "pass", "passed", "satisfied"]:
            passed_weight += weight
            evaluated_weight += weight
            applicable_weight += weight
            judged_weight += weight
            passed_params.append(display_name)
        elif val in ["no", "false", "0", "fail", "failed", "defect"]:
            evaluated_weight += weight
            applicable_weight += weight
            judged_weight += weight
            failed_params.append(display_name)
        elif val in ["not applicable", "n/a", "na", "not_applicable"]:
            not_applicable_params.append(display_name)
            if NOT_APPLICABLE_AS_YES:
                # N/A earns full weight, exactly like Yes.
                passed_weight += weight
                evaluated_weight += weight
                applicable_weight += weight
        else:
            applicable_weight += weight
            unevaluated_params.append(display_name)

    # Without at least one real Yes/No judgment the case has no score (N/A alone is not an audit).
    normalized_score = round((passed_weight / evaluated_weight) * 100) if judged_weight and evaluated_weight else 0
    critical_event = str(row.get("critical_event_generated", "No") or "No").strip().lower() in [
        "yes", "true", "1", "critical"
    ]
    audit_failed = str(row.get("is_valid", True)).strip().lower() in ("false", "0")
    if (critical_event or fatal_params) and not audit_failed:
        # SOP critical / fatal override: the case scores zero (manual audit standard).
        normalized_score = 0

    # SOP outcome classification. A technical audit failure is reported separately from
    # REQUIRES REVIEW. Critical evidence takes precedence; a proven defect remains FAIL even
    # when another applicable parameter could not be evaluated.
    if audit_failed:
        status = "AUDIT ERROR"
    elif critical_event or fatal_params:
        status = "CRITICAL"
    elif failed_params:
        status = "FAIL"
    elif unevaluated_params or str(row.get('critical_event_generated', '')).lower() not in ['yes', 'no']:
        status = "REQUIRES REVIEW"
    elif evaluated_weight > 0:
        status = "PASS"
    else:
        status = "REQUIRES REVIEW"

    return {
        "quality_score": f"{normalized_score}%",
        "total_score": f"{normalized_score}%",
        "status": status,
        "numeric_score": normalized_score,
        "passed_weight": passed_weight,
        "evaluated_weight": evaluated_weight,
        "applicable_weight": applicable_weight,
        "passed_parameters": passed_params,
        "failed_parameters": failed_params,
        "fatal_parameters": fatal_params,
        "not_applicable_parameters": not_applicable_params,
        "unevaluated_parameters": unevaluated_params,
        "critical_event": critical_event,
        "reply_channel": channel,
    }


def calculate_batch_metrics(df: pd.DataFrame) -> Dict[str, Any]:
    """
    Computes batch-level compliance and quality metrics across all audited interactions.
    """
    total_cases = len(df)
    if total_cases == 0:
        return {
            "total_cases": 0,
            "batch_overall_score": "N/A",
            "batch_average_quality": 0.0,
            "overall_confidence": "N/A",
            "pass_count": 0,
            "fail_count": 0,
            "critical_count": 0,
            "review_count": 0,
            "error_count": 0,
            "parameter_compliance": {},
            "channel_metrics": {},
            "intent_metrics": {}
        }

    # 1. Overall Batch Quality Score (average of numeric quality scores)
    numeric_scores = []
    for val in df.get('total_score', []):
        try:
            num = float(str(val).replace('%', '').strip())
            numeric_scores.append(num)
        except Exception:
            pass
    batch_avg_quality = round(sum(numeric_scores) / len(numeric_scores), 1) if numeric_scores else 0.0
    batch_score_display = f"{batch_avg_quality}%"

    # 2. Overall Model Confidence Score (average of AI certainty scores)
    conf_scores = []
    for c in df.get('confidence_score', []):
        try:
            num = float(str(c).replace('%', '').strip())
            conf_scores.append(num)
        except Exception:
            pass
    overall_conf = f"{round(sum(conf_scores) / len(conf_scores), 1)}%" if conf_scores else "N/A"

    # 3. Status Counts
    statuses = df.get('audit_status', pd.Series(dtype='object'))
    pass_count = int((statuses == 'PASS').sum())
    fail_count = int((statuses == 'FAIL').sum())
    crit_count = int((statuses == 'CRITICAL').sum())
    review_count = int((statuses == 'REQUIRES REVIEW').sum())
    error_count = int((statuses == 'AUDIT ERROR').sum())

    # 4. Parameter Compliance Rates, per reply channel (only that channel's cases and parameters)
    channels = df['reply_channel'].map(normalize_channel) if 'reply_channel' in df.columns \
        else pd.Series([COGNITIVE] * len(df), index=df.index)
    compliance = {}
    channel_metrics = {}
    for channel in CHANNELS:
        ch_df = df[channels == channel]
        if ch_df.empty:
            continue
        ch_compliance = {}
        for col_name, display_name, weight, spec in channel_parameters(channel):
            if col_name not in ch_df.columns:
                continue
            yes_count = (ch_df[col_name] == 'Yes').sum()
            no_count = (ch_df[col_name] == 'No').sum()
            not_eval_count = (ch_df[col_name] == 'Not Evaluated').sum()
            not_applicable_count = (ch_df[col_name] == 'Not Applicable').sum()
            if NOT_APPLICABLE_AS_YES:
                yes_count += not_applicable_count
            evaluated_count = yes_count + no_count
            yes_rate = round((yes_count / evaluated_count) * 100, 1) if evaluated_count > 0 else 0.0
            ch_compliance[col_name] = {
                "display_name": display_name,
                "weight": weight,
                "severity": spec.severity,
                "yes_count": int(yes_count),
                "no_count": int(no_count),
                "not_evaluated_count": int(not_eval_count),
                "not_applicable_count": int(not_applicable_count),
                "evaluated_count": int(evaluated_count),
                "compliance_rate": f"{yes_rate}%"
            }
        compliance[channel] = ch_compliance

        ch_scores = []
        for val in ch_df.get('total_score', []):
            try:
                ch_scores.append(float(str(val).replace('%', '').strip()))
            except Exception:
                pass
        ch_status = ch_df.get('audit_status', pd.Series(dtype='object'))
        channel_metrics[channel] = {
            "count": int(len(ch_df)),
            "avg_quality": f"{round(sum(ch_scores) / len(ch_scores), 1)}%" if ch_scores else "N/A",
            "pass_count": int((ch_status == 'PASS').sum()),
            "fail_count": int((ch_status == 'FAIL').sum()),
            "critical_count": int((ch_status == 'CRITICAL').sum()),
            "review_count": int((ch_status == 'REQUIRES REVIEW').sum()),
            "error_count": int((ch_status == 'AUDIT ERROR').sum()),
        }

    # 5. Intent-wise Confidence and Quality Breakdown (by Channel, Category & SubCategory)
    intent_metrics = {}
    cat_col = 'final_category' if 'final_category' in df.columns else ('Category' if 'Category' in df.columns else None)
    subcat_col = 'final_sub_category' if 'final_sub_category' in df.columns else ('SubCategory' if 'SubCategory' in df.columns else None)

    if (cat_col or subcat_col) and len(df) > 0:
        df = df.assign(_channel=channels)
        if cat_col and subcat_col:
            grouped = df.groupby(['_channel', cat_col, subcat_col], dropna=False)
        elif cat_col:
            grouped = df.groupby(['_channel', cat_col], dropna=False)
        else:
            grouped = df.groupby(['_channel', subcat_col], dropna=False)

        for key, group in grouped:
            channel_str = key[0]
            if cat_col and subcat_col:
                _, cat_val, subcat_val = key
                cat_str = str(cat_val).strip() if pd.notna(cat_val) else "General"
                subcat_str = str(subcat_val).strip() if pd.notna(subcat_val) else "General"
            elif cat_col:
                cat_str = str(key[1]).strip() if pd.notna(key[1]) else "General"
                subcat_str = "General"
            else:
                cat_str = "General"
                subcat_str = str(key[1]).strip() if pd.notna(key[1]) else "General"

            if cat_str.lower() in ['nan', 'none', '']:
                cat_str = "General"
            if subcat_str.lower() in ['nan', 'none', '']:
                subcat_str = "General"

            if cat_str == "General" and subcat_str == "General" and len(group) == 0:
                continue

            composite_key = f"{channel_str}: " + (f"{cat_str} / {subcat_str}" if cat_str != "General" else subcat_str)

            cnt = len(group)
            c_vals = []
            for c in group.get('confidence_score', []):
                try:
                    c_vals.append(float(str(c).replace('%', '').strip()))
                except Exception:
                    pass
            avg_c = f"{round(sum(c_vals) / len(c_vals), 1)}%" if c_vals else "N/A"

            q_vals = []
            for q in group.get('total_score', []):
                try:
                    q_vals.append(float(str(q).replace('%', '').strip()))
                except Exception:
                    pass
            avg_q = f"{round(sum(q_vals) / len(q_vals), 1)}%" if q_vals else "N/A"

            p_cnt = int((group.get('audit_status', pd.Series(dtype='object')) == 'PASS').sum())
            f_cnt = int((group.get('audit_status', pd.Series(dtype='object')) == 'FAIL').sum())
            crit_cnt = int((group.get('audit_status', pd.Series(dtype='object')) == 'CRITICAL').sum())

            intent_metrics[composite_key] = {
                "channel": channel_str,
                "category": cat_str,
                "sub_category": subcat_str,
                "count": cnt,
                "avg_confidence": avg_c,
                "avg_quality": avg_q,
                "pass_count": p_cnt,
                "fail_count": f_cnt,
                "critical_count": crit_cnt
            }

    return {
        "total_cases": total_cases,
        "batch_overall_score": batch_score_display,
        "batch_average_quality": batch_avg_quality,
        "overall_confidence": overall_conf,
        "pass_count": pass_count,
        "fail_count": fail_count,
        "critical_count": crit_count,
        "review_count": review_count,
        "error_count": error_count,
        "parameter_compliance": compliance,     # {channel: {column: info}}
        "channel_metrics": channel_metrics,     # {channel: counts and average quality}
        "intent_metrics": intent_metrics
    }


def fix_generated_columns(df: pd.DataFrame) -> pd.DataFrame:
    """
    Standardizes Yes/No/Not Applicable/Not Evaluated values and calculates final scores.
    Guarantees non-ambiguous states, explicit remarks for defects/failures,
    and computes the batch overall quality score.
    """
    try:
        df = df.copy()
        yes_no_cols = list(AUDIT_PARAMETER_COLS)
        if 'reply_channel' not in df.columns:
            df['reply_channel'] = COGNITIVE
        df['reply_channel'] = df['reply_channel'].map(normalize_channel)

        # Normalize values without turning missing/errors into "Yes"
        for col in yes_no_cols:
            if col in df.columns:
                df[col] = df[col].apply(
                    lambda x: "Yes" if str(x).strip().lower() in ["yes", "true", "1", "pass", "passed", "satisfied"]
                    else ("No" if str(x).strip().lower() in ["no", "false", "0", "fail", "failed", "defect"]
                    else ("Not Applicable" if str(x).strip().lower() in ["not applicable", "n/a", "na", "not_applicable"]
                    else "Not Evaluated"))
                )

        if 'critical_event_generated' not in df.columns:
            df['critical_event_generated'] = 'Not Evaluated'
        else:
            df['critical_event_generated'] = df['critical_event_generated'].apply(
                lambda x: "Yes" if str(x).strip().lower() == "yes" else (
                    "No" if str(x).strip().lower() == "no" else "Not Evaluated"
                )
            )

        for col in yes_no_cols:
            if col not in df.columns:
                df[col] = 'Not Evaluated'
            df[col] = [enforce_applicability(col, value, channel)
                       for value, channel in zip(df[col], df['reply_channel'])]

        for index, row in df.iterrows():
            score_info = calculate_case_score(row)
            df.at[index, 'total_score'] = score_info['total_score']
            df.at[index, 'audit_status'] = score_info['status']
            df.at[index, 'status'] = 'Direct Audit'

            # A fatal parameter (Agent) is reported as a critical event with its reason.
            if score_info['fatal_parameters'] and str(row.get('is_valid', True)).strip().lower() not in ('false', '0'):
                remarks = row.get('parameter_remarks') if isinstance(row.get('parameter_remarks'), dict) else {}
                channel = score_info['reply_channel']
                fatal_notes = []
                for col in fatal_columns(channel):
                    name = display_name(col, channel)
                    if name in score_info['fatal_parameters']:
                        reason = str(remarks.get(col.replace('_generated', ''), '') or '').strip()
                        fatal_notes.append(f"{name} - {reason}" if reason else name)
                fatal_reason = "; ".join(fatal_notes)
                prior_type = str(row.get('critical_event_type', '') or '').strip()
                prior_reason = str(row.get('critical_event_reason', '') or '').strip()
                had_critical = str(row.get('critical_event_generated', '')).strip() == 'Yes'
                df.at[index, 'critical_event_generated'] = 'Yes'
                df.at[index, 'critical_event_type'] = (f"{prior_type}; Fatal parameter"
                                                       if had_critical and prior_type not in ('', 'None')
                                                       else 'Fatal parameter')
                df.at[index, 'critical_event_reason'] = (f"{prior_reason}; Fatal: {fatal_reason}"
                                                         if had_critical and prior_reason else fatal_reason)

            # Guarantee explicit remarks for FAIL / CRITICAL / REQUIRES REVIEW cases
            cur_remarks = str(df.at[index, 'ai_remarks']).strip() if 'ai_remarks' in df.columns and pd.notna(df.at[index, 'ai_remarks']) else ""
            if score_info['status'] in ['FAIL', 'CRITICAL', 'REQUIRES REVIEW', 'AUDIT ERROR']:
                if not cur_remarks or cur_remarks.lower() in [
                    'none', 'nan', 'all 10 parameters satisfied',
                    'all applicable parameters satisfied', ''
                ]:
                    defect_notes = []
                    if score_info['failed_parameters']:
                        defect_notes.append(f"Defect in parameter(s): {', '.join(score_info['failed_parameters'])}")
                    if score_info['unevaluated_parameters']:
                        defect_notes.append(f"Not evaluated in parameter(s): {', '.join(score_info['unevaluated_parameters'])}")
                    if score_info['critical_event']:
                        critical_reason = str(row.get('critical_event_reason', '') or '').strip()
                        defect_notes.append(f"Critical event: {critical_reason or 'SOP critical override'}")
                    df.at[index, 'ai_remarks'] = f"[{score_info['status']}] {'; '.join(defect_notes)}"

            # Format and normalize individual case confidence_score (distinct from quality score).
            # A missing model confidence is reported as N/A, never filled with an invented value.
            cur_conf = df.at[index, 'confidence_score'] if 'confidence_score' in df.columns else None
            if pd.isna(cur_conf) or not str(cur_conf).strip():
                df.at[index, 'confidence_score'] = 'N/A'
            else:
                clean_conf = str(cur_conf).replace('%', '').strip()
                try:
                    c_val = float(clean_conf)
                    if 0 < c_val <= 1.0:
                        df.at[index, 'confidence_score'] = f"{round(c_val * 100)}%"
                    else:
                        df.at[index, 'confidence_score'] = f"{round(c_val)}%"
                except Exception:
                    df.at[index, 'confidence_score'] = str(cur_conf)

        # Ensure batch_overall_score is not retained as a row-level column
        if 'batch_overall_score' in df.columns:
            df.drop(columns=['batch_overall_score'], inplace=True)

        return df
    except Exception as e:
        print("ERR", f"Error in fix_generated_columns: {e}")
        return df


# ============================================================================
# 13. Excel reports and output publishers
# ============================================================================

import os
from datetime import datetime, timedelta
from pathlib import Path
from io import BytesIO
import tempfile
from typing import Dict, Any, List, Optional, Tuple
import pandas as pd



AUDIT_OUTPUT_DIR = Path(__file__).resolve().parent / 'audit outputs'


def reserve_audit_report_path(output_dir=None, timestamp=None):
    """Reserve a unique report name without overwriting an existing workbook."""
    directory = Path(output_dir) if output_dir is not None else AUDIT_OUTPUT_DIR
    directory.mkdir(parents=True, exist_ok=True)
    timestamp = timestamp or (datetime.now(ist) if ist else datetime.now())
    while True:
        path = directory / f"Audit_{timestamp:%d%m%Y_%H%M%S}.xlsx"
        try:
            with path.open('xb'):
                pass
            return path.resolve()
        except FileExistsError:
            # Keep the requested format even for two exports within the same second.
            timestamp += timedelta(seconds=1)


def _save_report_bytes(content: bytes, output_file: str):
    """Replace the destination only after the complete workbook has been written."""
    destination = os.path.abspath(output_file)
    parent = os.path.dirname(destination)
    os.makedirs(parent, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".audit_export_", suffix=".xlsx", dir=parent)
    try:
        with os.fdopen(fd, "wb") as report:
            report.write(content)
        os.replace(temporary, destination)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def export_audit_report_excel(df: pd.DataFrame, output_file: str, overall_confidence: str, batch_overall_score: str = ""):
    """
    Exports audit report DataFrame to Excel with clean column headers in Row 1 on Sheet 1
    ('Non-Voice Audit Report') and an executive scorecard banner with intent-wise model confidence
    and quality breakdown on Sheet 2 ('Intent Summary').
    """
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE

    # Email bodies can contain XML-forbidden control characters. Sanitize the export
    # copy before either writer runs; preserve normal tabs, newlines, and source data.
    df = df.copy()
    for column in df.columns:
        df[column] = df[column].map(
            lambda value: ILLEGAL_CHARACTERS_RE.sub("", value) if isinstance(value, str) else value
        )

    try:
        import openpyxl
        from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
        from openpyxl.utils import get_column_letter

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Non-Voice Audit Report"

        # Ensure batch_overall_score column is removed from table rows (it is displayed on Sheet 2 summary)
        df = df.drop(columns=[c for c in ['batch_overall_score', 'overall_score', 'batch_score'] if c in df.columns], errors='ignore')

        num_cols = len(df.columns)
        if num_cols == 0:
            wb.create_sheet(title="Intent Summary")
            wb["Intent Summary"].append(["No cases available for intent summary"])
            content = BytesIO()
            wb.save(content)
            _save_report_bytes(content.getvalue(), output_file)
            return

        # Border definition
        thin_border = Border(
            left=Side(style='thin', color='D9D9D9'),
            right=Side(style='thin', color='D9D9D9'),
            top=Side(style='thin', color='D9D9D9'),
            bottom=Side(style='thin', color='D9D9D9')
        )

        # 1. Row 1: Table Column Headers (Clean headers without merged banner)
        header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
        header_fill = PatternFill(start_color="1F497D", end_color="1F497D", fill_type="solid")
        header_align = Alignment(horizontal="center", vertical="center", wrap_text=True)

        for col_idx, col_name in enumerate(df.columns, 1):
            cell = ws.cell(row=1, column=col_idx, value=col_name)
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = header_align
            cell.border = thin_border
        ws.row_dimensions[1].height = 25

        # 2. Row 2+: Data Rows
        data_font = Font(name="Calibri", size=10)
        data_align = Alignment(vertical="center")
        center_align = Alignment(horizontal="center", vertical="center")

        for row_idx, row_data in enumerate(df.itertuples(index=False), 2):
            for col_idx, val in enumerate(row_data, 1):
                cell = ws.cell(row=row_idx, column=col_idx)
                col_name = df.columns[col_idx - 1]

                if pd.isna(val):
                    cell.value = ""
                elif isinstance(val, bool):
                    cell.value = bool(val)
                    cell.alignment = center_align
                else:
                    cell.value = val
                    if col_name in ['audit_date', 'case_number', 'audit_id', 'accuracy', 'confidence_score', 'status', 'nftr', 'email_datetime'] or (
                            col_name.endswith('_generated') and col_name not in COPILOT_OUTPUT_COLUMNS):
                        cell.alignment = center_align
                    else:
                        cell.alignment = data_align

                cell.font = data_font
                cell.border = thin_border
            ws.row_dimensions[row_idx].height = 20

        # Auto-adjust column widths for Sheet 1 across all rows
        for col in ws.columns:
            col_letter = get_column_letter(col[0].column)
            vals = [str(cell.value or '') for cell in col]
            max_len = max((len(v) for v in vals), default=10)
            ws.column_dimensions[col_letter].width = min(max(max_len + 3, 12), 45)

        # 3. Sheet 2: Executive Intent-wise Confidence & Quality Summary
        cat_col = next((c for c in ('category', 'final_category', 'Category') if c in df.columns), None)
        subcat_col = next((c for c in ('sub_category', 'final_sub_category', 'SubCategory') if c in df.columns), None)
        status_col = 'status' if 'status' in df.columns else 'audit_status'
        score_col = 'accuracy' if 'accuracy' in df.columns else 'total_score'
        ws_summary = wb.create_sheet(title="Intent Summary")

        channel_col = 'reply_channel' if 'reply_channel' in df.columns else None

        # Summary Banner displaying Overall Batch Quality and Model Confidence.
        ws_summary.merge_cells(start_row=1, start_column=1, end_row=1, end_column=11)
        sum_banner = ws_summary.cell(row=1, column=1)
        if batch_overall_score and str(batch_overall_score).strip() not in ["N/A", ""]:
            sum_banner.value = f"OVERALL BATCH QUALITY SCORE: {batch_overall_score}   |   OVERALL MODEL CONFIDENCE: {overall_confidence}"
        else:
            sum_banner.value = f"OVERALL MODEL CONFIDENCE: {overall_confidence}"
        sum_banner.font = Font(name="Calibri", size=13, bold=True, color="1F497D")
        sum_banner.alignment = Alignment(horizontal="center", vertical="center")
        sum_banner.fill = PatternFill(start_color="DCE6F1", end_color="DCE6F1", fill_type="solid")
        ws_summary.row_dimensions[1].height = 28

        sum_headers = [
            "Channel", "Category", "Intent / SubCategory", "Cases Audited", "Avg Model Confidence",
            "Avg Quality Score", "PASS Count", "FAIL Count", "CRITICAL Count", "REQUIRES REVIEW Count",
            "AUDIT ERROR Count"
        ]
        for c_idx, h_name in enumerate(sum_headers, 1):
            c = ws_summary.cell(row=2, column=c_idx, value=h_name)
            c.font = header_font
            c.fill = header_fill
            c.alignment = header_align
            c.border = thin_border
        ws_summary.row_dimensions[2].height = 25

        s_row = 3
        summary_df = df.assign(_channel=df[channel_col].map(normalize_channel) if channel_col else COGNITIVE)
        if cat_col and subcat_col:
            grouped = summary_df.groupby(['_channel', cat_col, subcat_col], dropna=False)
        elif cat_col:
            grouped = summary_df.groupby(['_channel', cat_col], dropna=False)
        elif subcat_col:
            grouped = summary_df.groupby(['_channel', subcat_col], dropna=False)
        else:
            grouped = summary_df.groupby(['_channel'], dropna=False) if len(df) else []

        for key, group in grouped:
            key = key if isinstance(key, tuple) else (key,)
            channel_str = str(key[0])
            if cat_col and subcat_col:
                _, cat_val, subcat_val = key
                cat_str = str(cat_val).strip() if pd.notna(cat_val) else "General"
                subcat_str = str(subcat_val).strip() if pd.notna(subcat_val) else "General"
            elif cat_col:
                cat_str = str(key[1]).strip() if pd.notna(key[1]) else "General"
                subcat_str = "General"
            elif subcat_col:
                cat_str = "General"
                subcat_str = str(key[1]).strip() if pd.notna(key[1]) else "General"
            else:
                cat_str = subcat_str = "General"

            if cat_str.lower() in ['nan', 'none', '']:
                cat_str = "General"
            if subcat_str.lower() in ['nan', 'none', '']:
                subcat_str = "General"

            if cat_str == "General" and subcat_str == "General" and len(group) == 0:
                continue

            cnt = len(group)
            c_vals = [
                float(str(c).replace('%', '').strip())
                for c in group.get('confidence_score', [])
                if pd.notna(c) and str(c).replace('%', '').strip().replace('.', '', 1).isdigit()
            ]
            avg_c = f"{round(sum(c_vals) / len(c_vals), 1)}%" if c_vals else "N/A"

            q_vals = [
                float(str(q).replace('%', '').strip())
                for q in group.get(score_col, [])
                if pd.notna(q) and str(q).replace('%', '').strip().replace('.', '', 1).isdigit()
            ]
            avg_q = f"{round(sum(q_vals) / len(q_vals), 1)}%" if q_vals else "N/A"

            g_status = group.get(status_col, pd.Series(dtype='object'))
            p_cnt = int((g_status == 'PASS').sum())
            f_cnt = int((g_status == 'FAIL').sum())
            crit_cnt = int((g_status == 'CRITICAL').sum())
            review_cnt = int((g_status == "REQUIRES REVIEW").sum())
            err_cnt = int((g_status == "AUDIT ERROR").sum())
            row_vals = [channel_str, cat_str, subcat_str, cnt, avg_c, avg_q, p_cnt, f_cnt, crit_cnt, review_cnt, err_cnt]
            for c_idx, val in enumerate(row_vals, 1):
                cell = ws_summary.cell(row=s_row, column=c_idx, value=val)
                cell.font = data_font
                cell.border = thin_border
                if c_idx > 3:
                    cell.alignment = center_align
                else:
                    cell.alignment = data_align
            ws_summary.row_dimensions[s_row].height = 20
            s_row += 1

        # Summary Total / Batch Average row
        total_cases = len(df)
        all_c = [
            float(str(c).replace('%', '').strip())
            for c in df.get('confidence_score', [])
            if pd.notna(c) and str(c).replace('%', '').strip().replace('.', '', 1).isdigit()
        ]
        tot_avg_c = f"{round(sum(all_c) / len(all_c), 1)}%" if all_c else overall_confidence
        tot_avg_q = batch_overall_score if (batch_overall_score and str(batch_overall_score).strip() not in ["N/A", ""]) else "N/A"
        all_status = df.get(status_col, pd.Series(dtype='object'))
        tot_p = int((all_status == 'PASS').sum())
        tot_f = int((all_status == 'FAIL').sum())
        tot_crit = int((all_status == 'CRITICAL').sum())
        tot_review = int((all_status == "REQUIRES REVIEW").sum())
        tot_err = int((all_status == "AUDIT ERROR").sum())
        summary_total_row = ["TOTAL / BATCH AVERAGE", "", "", total_cases, tot_avg_c, tot_avg_q, tot_p, tot_f, tot_crit, tot_review, tot_err]
        bold_font = Font(name="Calibri", size=10, bold=True)
        summary_fill = PatternFill(start_color="F2F2F2", end_color="F2F2F2", fill_type="solid")
        for c_idx, val in enumerate(summary_total_row, 1):
            cell = ws_summary.cell(row=s_row, column=c_idx, value=val)
            cell.font = bold_font
            cell.fill = summary_fill
            cell.border = thin_border
            if c_idx > 3:
                cell.alignment = center_align
            else:
                cell.alignment = data_align
        ws_summary.merge_cells(start_row=s_row, start_column=1, end_row=s_row, end_column=3)
        ws_summary.row_dimensions[s_row].height = 22

        for col in ws_summary.columns:
            col_letter = get_column_letter(col[0].column)
            vals = [str(cell.value or '') for cell in col[1:]]
            max_len = max((len(v) for v in vals), default=10)
            ws_summary.column_dimensions[col_letter].width = min(max(max_len + 4, 14), 45)

        content = BytesIO()
        wb.save(content)

    except Exception as e:
        print("ERR", f"Excel formatting failed ({type(e).__name__}); using the two-sheet fallback")
        metrics = calculate_batch_metrics(df)
        summary = pd.DataFrame(list(metrics.get("intent_metrics", {}).values()))
        if summary.empty:
            summary = pd.DataFrame([{"Category": "General", "Cases Audited": len(df)}])
        content = BytesIO()
        with pd.ExcelWriter(content, engine="openpyxl") as writer:
            df.to_excel(writer, sheet_name="Non-Voice Audit Report", index=False)
            summary.to_excel(writer, sheet_name="Intent Summary", index=False)

    _save_report_bytes(content.getvalue(), output_file)



class ScoreEngine:
    """
    Applies scoring rules, compliance weighting, and batch metrics.
    """

    @staticmethod
    def process_scores(df: pd.DataFrame) -> Tuple[pd.DataFrame, Dict[str, Any]]:
        """
        Calculates case-level and batch-level quality metrics.
        Returns processed DataFrame and batch metrics dictionary.
        """
        # Standardize columns and compute final weighted scores
        scored_df = fix_generated_columns(df)

        current_dt = datetime.now(ist).strftime('%Y-%m-%d') if ist else datetime.now().strftime('%Y-%m-%d')
        if 'ticket_id' not in scored_df.columns:
            scored_df['ticket_id'] = [f"SR_{i+1:05d}" for i in range(len(scored_df))]

        # Compute batch metrics (used for executive banner and scorecard summary)
        metrics = calculate_batch_metrics(scored_df)
        if 'batch_overall_score' in scored_df.columns:
            scored_df.drop(columns=['batch_overall_score'], inplace=True)

        return ScoreEngine.build_output_table(scored_df, current_dt), metrics

    @staticmethod
    def _to_number(value: Any) -> Optional[float]:
        try:
            return float(str(value).replace('%', '').strip())
        except (TypeError, ValueError):
            return None

    @staticmethod
    def build_output_table(scored_df: pd.DataFrame, audit_date: str) -> pd.DataFrame:
        """
        Maps internal audit results to the ai_non_voice_audit table schema (audit_cols).
        Applies the N/A-as-Yes output policy to every _generated column, and renames the
        parameter and Co Pilot columns to their Salesforce field names (OUTPUT_FIELDS,
        COPILOT_FIELDS). A common parameter fills the field of the case's channel.
        """
        def column(name, default=None):
            if name in scored_df.columns:
                return scored_df[name]
            return pd.Series([default] * len(scored_df), index=scored_df.index, dtype='object')

        out = pd.DataFrame(index=scored_df.index)
        out['audit_date'] = audit_date
        out['case_number'] = column('ticket_id')
        for name in PASSTHROUGH_COLS:
            out[name] = column(name).map(
                lambda v: None if pd.isna(v) or str(v).strip().lower() in ('', 'nan', 'none', 'nat') else v
            )
        # The replying agent's name fills assigned_to when the input has no assignee.
        reply_by = column('reply_by').map(
            lambda v: None if pd.isna(v) or str(v).strip().lower() in ('', 'nan', 'none', 'nat') else v
        )
        out['assigned_to'] = out['assigned_to'].where(out['assigned_to'].notna(), reply_by)
        out['category'] = column('final_category')
        out['sub_category'] = column('final_sub_category')
        out['nftr'] = column('nftr', False).map(lambda v: bool(v) if pd.notna(v) else None)
        out['reply_channel'] = column('reply_channel', COGNITIVE).map(normalize_channel)
        out['conversation'] = column('conversation', '')
        out['enhanced_conversation'] = column('enhanced_conversation', '')

        channels = out['reply_channel']

        def parameter_values(col):
            values = column(col, 'Not Evaluated').fillna('Not Evaluated')
            if NOT_APPLICABLE_AS_YES:
                values = values.replace('Not Applicable', 'Yes')
            return values.astype(object)

        # Diagnostic category check: no Salesforce field, same name and values for both channels.
        out['category_subcategory_accuracy_generated'] = parameter_values('category_subcategory_accuracy_generated')
        # Salesforce fields: the case's own fields hold its result; the other channel's fields hold
        # Yes (Cognitive case) or empty (Agent case).
        for out_col, col, field_channel in OUTPUT_FIELDS:
            values = parameter_values(col)
            out[out_col] = pd.Series([output_value(v, field_channel, ch) for v, ch in zip(values, channels)],
                                     index=out.index, dtype=object)

        # Co Pilot section: Agent cases only.
        is_agent = channels == AGENT
        for info in COPILOT_FIELDS:
            values = column(info.column).map(
                lambda v: None if v is None or pd.isna(v) or str(v).strip().lower() in ('', 'nan', 'none', 'nat') else v
            )
            out[info.field] = values.astype(object).where(is_agent, None)

        critical = column('critical_event_generated', 'Not Evaluated')
        out['critical_event_generated'] = critical
        reasons = []
        for flag, ctype, reason in zip(critical, column('critical_event_type', ''), column('critical_event_reason', '')):
            if str(flag) != 'Yes':
                reasons.append('')
                continue
            ctype = '' if pd.isna(ctype) or str(ctype).strip() in ('', 'None') else str(ctype).strip()
            reason = '' if pd.isna(reason) else str(reason).strip()
            reasons.append(f"{ctype}: {reason}" if ctype and reason else (ctype or reason))
        out['critical_event_reason'] = reasons

        out['confidence_score'] = column('confidence_score').map(
            lambda v: None if ScoreEngine._to_number(v) is None else int(round(ScoreEngine._to_number(v)))
        )
        out['review_flag'] = column('review_flag', '').fillna('')
        out['ai_remarks'] = column('ai_remarks', '').fillna('')
        out['status'] = column('audit_status')
        out['accuracy'] = column('total_score').map(ScoreEngine._to_number)

        return out[audit_cols].reset_index(drop=True)


# =========================================================================
# Independent Report Publishers
# =========================================================================

class BasePublisher:
    """Abstract base class for all output destinations."""
    name: str = "BasePublisher"

    def publish(self, df: pd.DataFrame, **kwargs) -> Dict[str, Any]:
        raise NotImplementedError


class ExcelPublisher(BasePublisher):
    """Generates local Excel report with detailed audit records on Sheet 1 and Intent Summary scorecard on Sheet 2."""
    name = "ExcelPublisher"

    def __init__(self, output_dir=None):
        self.output_dir = output_dir

    def publish(self, df: pd.DataFrame, **kwargs) -> Dict[str, Any]:
        overall_conf = kwargs.get("overall_conf", "N/A")
        batch_score = kwargs.get("batch_score", "N/A")
        output_file = None

        try:
            output_file = reserve_audit_report_path(self.output_dir)
            export_audit_report_excel(df, str(output_file), overall_conf, batch_score)
            return {
                "publisher": self.name,
                "success": True,
                "status": "success",
                "rows": len(df),
                "output_file": str(output_file),
                "message": f"Local audit report saved to: {output_file} ({len(df)} rows)"
            }
        except Exception as e:
            # Remove only our empty reservation; a completed workbook is never removed.
            if output_file is not None and output_file.exists() and output_file.stat().st_size == 0:
                output_file.unlink()
            return {
                "publisher": self.name,
                "success": False,
                "status": "error",
                "rows": 0,
                "output_file": str(output_file) if output_file is not None else None,
                "message": f"Excel export failed: {e}"
            }


class MySQLPublisher(BasePublisher):
    """Appends audited records to MySQL monitoring database."""
    name = "MySQLPublisher"

    def __init__(self, table_name: str = OUTPUT_TABLE):
        self.table_name = table_name

    def publish(self, df: pd.DataFrame, **kwargs) -> Dict[str, Any]:
        try:
            res = save_df_to_mysql(df, self.table_name)
            is_success = res.get("success", False) if isinstance(res, dict) else True
            msg = res.get("message", f"Appended {len(df)} records to MySQL table: {self.table_name}") if isinstance(res, dict) else str(res)
            return {
                "publisher": self.name,
                "success": is_success,
                "status": "success" if is_success else "error",
                "rows": res.get("rows", len(df) if is_success else 0) if isinstance(res, dict) else len(df),
                "message": msg
            }
        except Exception as e:
            return {
                "publisher": self.name,
                "success": False,
                "status": "error",
                "rows": 0,
                "message": f"MySQL save failed: {e}"
            }


class ReportPublisher:
    """
    Manages multi-destination report delivery.
    Ensures publishers execute independently without altering audit data.
    """

    def __init__(self, publishers: Optional[List[BasePublisher]] = None):
        self.publishers = publishers or [
            ExcelPublisher(),
            MySQLPublisher()
        ]

    def publish_all(self, df: pd.DataFrame, **kwargs) -> List[Dict[str, Any]]:
        """
        Executes each publisher independently and returns delivery statuses.
        """
        results = []
        for pub in self.publishers:
            try:
                res = pub.publish(df, **kwargs)
                results.append(res)
            except Exception as e:
                results.append({
                    "publisher": pub.name,
                    "status": "error",
                    "message": f"Unexpected publisher error: {e}"
                })
        return results


# ============================================================================
# 14. AI audit evaluation and retries
# ============================================================================

from typing import Dict, Any, Optional
import json



def build_simplified_audit_prompt(case_data: Dict[str, Any]) -> str:
    """
    Builds a concise, robust fallback prompt when initial audit attempts return malformed output.
    Focuses directly on returning clean JSON evaluation for the 10 parameters.
    Agent cases use the Agent fallback prompt (prompts/agent.py).
    """
    if channel_of(case_data) == AGENT:
        return build_agent_simplified_prompt(case_data)
    ticket_id = case_data.get("ticket_id", "N/A")
    category = case_data.get("final_category", "Cognitive")
    sub_category = case_data.get("final_sub_category", "")
    customer_query = case_data.get("original_email", "") or case_data.get("summary", "")
    reply = case_data.get("cognitive_reply_display", "") or case_data.get("cognitive_reply", "")
    ced = case_data.get("common_extracted_details", "")
    nftr = case_data.get("nftr_bool", False)
    history = case_data.get("cognitive_history", "")

    return f"""You are a customer service quality auditor for Vidal Health TPA.
Evaluate the interaction below against the 10 Non-Voice SOP parameters.

Case Reference: {ticket_id}
Category: {category} | SubCategory: {sub_category}
NFTR Flag: {nftr}
Common Extracted Details: {ced}
Cognitive History: {history}

[CUSTOMER EMAIL]
{customer_query}

[COGNITIVE RESPONSE]
{reply}

EVIDENCE RULES:
{OUTPUT_CONTRACT}
- Infer customer intent independently from Category/SubCategory; those tags are audit targets.
- Current scope is FTR-only cases without attachments, VINGS/backend access, queue validation,
  or SFDC corporate-name visibility. Mark Document Accuracy, VINGS API Fetch, Data Fetch,
  and Queue Routing as "Not Applicable".
- Use "Not Evaluated" only when a parameter is applicable but visible evidence is insufficient.
- CED values do not prove the customer supplied them or that VINGS lookup succeeded.
- Do not multiply one visible defect across parameters without a distinct impact for each failure.
- Set critical_event_generated to "Yes" only for direct evidence of severe customer impact:
  unauthorized sensitive-data disclosure, wrong member/claim/policy response, visibly contradicted
  financial/status information, unsafe medical guidance, or equivalent material harm. Never infer
  CRITICAL from unavailable backend systems or from a low score.

REQUIRED EVALUATION:
Return ONLY a valid JSON object with EXACTLY these keys. Every evaluation value must be
"Yes", "No", "Not Applicable", or "Not Evaluated":
{{
  "intent_identification_generated": "Yes/No/Not Applicable/Not Evaluated",
  "category_subcategory_accuracy_generated": "Yes/No/Not Applicable/Not Evaluated",
  "nftr_movement_accuracy_generated": "Yes/No/Not Applicable/Not Evaluated",
  "tagging_accuracy_generated": "Yes/No/Not Applicable/Not Evaluated",
  "complete_resolution_provided_generated": "Yes/No/Not Applicable/Not Evaluated",
  "document_accuracy_validation_generated": "Not Applicable",
  "vings_api_fetch_generated": "Not Applicable",
  "data_fetch_validation_generated": "Not Applicable",
  "queue_routing_generated": "Not Applicable",
  "medical_validation_generated": "Yes/No/Not Applicable/Not Evaluated",
  "ftr_nftr_accuracy_generated": "Yes/No/Not Applicable/Not Evaluated",
  "critical_event_generated": "Yes/No",
  "critical_event_type": "None or concise event type",
  "critical_event_reason": "Direct evidence or empty string",
  "critical_event_evidence": [],
  "parameter_evidence": {{}},
  "confidence_score": "70%",
  "parameter_remarks": {{
    "intent_identification": "Reason (required if No / Not Evaluated)",
    "nftr_movement_accuracy": "Reason (required if No / Not Evaluated)",
    "tagging_accuracy": "Reason (required if No / Not Evaluated)",
    "complete_resolution_provided": "Reason (required if No / Not Evaluated)",
    "medical_validation": "Reason, e.g. 'Non-clinical query; no medical judgment involved.'",
    "ftr_nftr_accuracy": "Reason (required if No / Not Evaluated)"
  }},
  "ai_remarks": "Summary of observed defects only"
}}

OUTPUT RULES:
- Output JSON ONLY without markdown fences or introductory text.
- Use exactly the parameter_remarks keys shown above (without the _generated suffix).
- If a parameter fails ('No'), you MUST provide a specific reason (at least one full sentence) in parameter_remarks.
- Evidence quotes must be copied exactly from the CUSTOMER EMAIL or COGNITIVE RESPONSE text."""


class AuditEngine:
    """
    Evaluates customer service cases against SOP parameters using AI Gateway.
    Implements a resilient 3-step retry mechanism:
    1. Primary prompt call
    2. Retry same prompt on empty/malformed output
    3. Retry simplified prompt on persistent failure
    Fallback: Standardized 'Not Evaluated' status.
    """

    def __init__(self, logger=None, max_attempts: int = 3):
        self.logger = logger
        self.max_attempts = max_attempts

    def audit_case(self, case_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        Executes AI audit for a prepared case dictionary with retry behavior.
        Flow:
        Attempt 1 (Standard Prompt) -> Attempt 2 (Retry Standard) -> Attempt 3 (Simplified Prompt) -> Not Evaluated
        """
        ticket_id = case_data.get("ticket_id", "Unknown")
        channel = channel_of(case_data)

        # 1. Resolve master prompt dynamically via registry
        try:
            primary_prompt = resolve_audit_prompt(
                ticket_id=case_data["ticket_id"],
                final_category=case_data["final_category"],
                final_sub_category=case_data["final_sub_category"],
                nftr_bool=case_data["nftr_bool"],
                summarised_content=case_data["summarised_content"],
                original_email=case_data["original_email"],
                cognitive_reply_display=case_data["cognitive_reply_display"],
                common_extracted_details=case_data["common_extracted_details"],
                identifier_context=case_data.get("identifier_context", ""),
                conversation_summary=case_data["summary"],
                cognitive_history=case_data.get("cognitive_history", ""),
                emails_txt=case_data.get("emails_txt", ""),
                reply_channel=channel,
                reply_by=case_data.get("reply_by", ""),
                timing_context=case_data.get("timing_context", ""),
            )
        except Exception as prompt_err:
            if self.logger:
                self.logger.add('ERR', f"[{ticket_id}] Failed to resolve prompt: {prompt_err}")
            return AIResponseParser.make_not_evaluated_result(reason=f"Prompt resolution error: {prompt_err}",
                                                              channel=channel)

        last_error = "Unknown error"

        # Attempt 1: Standard Prompt Call
        try:
            api_res = trigger_api(primary_prompt)
            raw_response = api_res.get("response", "").strip()
            parsed = AIResponseParser.parse(
                raw_response,
                case_data=case_data,
                error_context="AI Gateway returned empty response on attempt 1"
            )
            if parsed.get("is_parsed") and parsed.get("is_valid"):
                return parsed
            last_error = parsed.get("validation_error") or "Malformed or invalid response"
        except Exception as e:
            last_error = str(e)

        # Attempt 2: Retry Same Prompt
        if self.logger:
            self.logger.add('WRN', f"[{ticket_id}] AI evaluation failed on attempt 1 ({last_error}). Retrying same prompt (Attempt 2/3)...")

        try:
            api_res = trigger_api(primary_prompt)
            raw_response = api_res.get("response", "").strip()
            parsed = AIResponseParser.parse(
                raw_response,
                case_data=case_data,
                error_context="AI Gateway returned empty response on attempt 2"
            )
            if parsed.get("is_parsed") and parsed.get("is_valid"):
                if self.logger:
                    self.logger.add('PAS', f"[{ticket_id}] Retry attempt 2 succeeded.")
                return parsed
            last_error = parsed.get("validation_error") or "Malformed or invalid response on attempt 2"
        except Exception as e:
            last_error = str(e)

        # Attempt 3: Retry Simplified Prompt
        if self.logger:
            self.logger.add('WRN', f"[{ticket_id}] AI evaluation failed on attempt 2 ({last_error}). Retrying with simplified fallback prompt (Attempt 3/3)...")

        try:
            simplified_prompt = build_simplified_audit_prompt(case_data)
            api_res = trigger_api(simplified_prompt)
            raw_response = api_res.get("response", "").strip()
            parsed = AIResponseParser.parse(
                raw_response,
                case_data=case_data,
                error_context="AI Gateway returned empty response on simplified prompt retry"
            )
            if parsed.get("is_parsed") and parsed.get("is_valid"):
                if self.logger:
                    self.logger.add('PAS', f"[{ticket_id}] Simplified prompt retry attempt 3 succeeded.")
                return parsed
            last_error = parsed.get("validation_error") or "Simplified prompt response failed validation"
        except Exception as e:
            last_error = str(e)

        # All 3 attempts exhausted: Return standardized Not Evaluated result
        exhausted_reason = f"AI Gateway evaluation failed after 3 attempts: {last_error}"
        if self.logger:
            self.logger.add('ERR', f"[{ticket_id}] All 3 evaluation attempts failed. Marking case as 'Not Evaluated' (Requires Review).", remarks=last_error)

        return AIResponseParser.make_not_evaluated_result(reason=exhausted_reason, channel=channel)


# ============================================================================
# 15. Pipeline orchestration
# ============================================================================

import os
import json
from typing import Optional, Dict, Any
import pandas as pd

try:
    from tqdm import tqdm
except ImportError:
    def tqdm(iterable, *args, **kwargs):
        return iterable



try:
    from config import audit_limit
except Exception:
    audit_limit = 50




def build_review_flag(case_data: Dict[str, Any], output: Dict[str, Any]) -> str:
    """
    Returns semicolon-separated validation codes for QA follow-up; empty when the case is clean.
      SPLIT_FAILED         merged cell could not be separated into email and reply
      REPLY_MISSING        no cognitive reply available to audit
      TRUNCATED            conversation is near Excel's 32,767-character cell limit
      ID_MISMATCH          claim/preauth number in reply differs from the one the customer gave
      EVIDENCE_UNVERIFIED  AI quotes could not be found in the source and were dropped
      LOW_CONFIDENCE       AI confidence below LOW_CONFIDENCE_THRESHOLD
      PARSE_ERROR          AI output stayed invalid after all retries
      CHANNEL_MISMATCH     audit_type and agent_name disagree; audited by agent_name
    """
    codes = []
    if case_data.get('channel_check'):
        codes.append('CHANNEL_MISMATCH')
    if case_data.get('split_method') == 'failed':
        codes.append('SPLIT_FAILED')
    if not str(case_data.get('cognitive_reply', '')).strip():
        codes.append('REPLY_MISSING')
    if len(str(case_data.get('conversation', ''))) >= TRUNCATION_THRESHOLD:
        codes.append('TRUNCATED')
    if case_data.get('id_mismatch'):
        codes.append('ID_MISMATCH')
    notes = str(output.get('validation_notes', '')).lower()
    if 'unverifiable evidence' in notes or 'insufficient verifiable evidence' in notes:
        codes.append('EVIDENCE_UNVERIFIED')
    if not output.get('is_valid', False):
        codes.append('PARSE_ERROR')
    else:
        try:
            if float(str(output.get('confidence_score', '')).replace('%', '').strip()) < LOW_CONFIDENCE_THRESHOLD:
                codes.append('LOW_CONFIDENCE')
        except ValueError:
            codes.append('LOW_CONFIDENCE')
    return ';'.join(codes)


class AuditPipeline:
    """
    High-level orchestrator for the end-to-end non-voice quality audit process.
    """

    def __init__(self, limit: int = audit_limit, checkpoint_interval: int = 10, resume: bool = False):
        self.limit = limit
        self.input_provider = InputProvider(limit=self.limit)
        self.preprocessor = ConversationPreprocessor()
        self.audit_engine = AuditEngine(logger=logs)
        self.score_engine = ScoreEngine()
        self.publisher = ReportPublisher()
        self.checkpoint_mgr = CheckpointManager(
            checkpoint_path="audit_checkpoint.json",
            interval=checkpoint_interval,
            logger=logs,
            version=audit_version(gemini_model_name),
        )
        self.resume = resume

    def run(self, source: str = 'excel', file_path: str = 'Book3.xlsx',
            run_date: Optional[str] = None) -> Optional[pd.DataFrame]:
        """
        Executes the full quality audit workflow.
        """
        try:
            if hasattr(logs, 'resuming'):
                logs.resuming = self.resume
            logs.add('BEG', 'Starting Non-Voice Audit Pipeline (Cognitive + Agent replies)')
            print('MSG', 'Starting Non-Voice Quality Audit (Cognitive + Agent replies)\n')

            # 1. Check API connectivity
            is_connected = check_api_connection()
            if is_connected:
                print('MSG', 'AI Gateway connection verified successfully.\n')
            else:
                print('WRN', 'AI Gateway connection check failed. Operating in fallback mode.\n')

            # 2. Stage 1 & 2: Load and normalize source data
            df = self.input_provider.load(source=source, file_path=file_path, run_date=run_date)
            if df is None or len(df) == 0:
                print('MSG', 'No cases found to audit.')
                logs.add('END', 'Pipeline finished with 0 cases.')
                return None

            print('MSG', f'Number of Cases to Audit: {len(df)}\n')

            # Restore actual results, not just ticket IDs. Reset indices for stable row merging.
            df = df.reset_index(drop=True)
            audit_results = self.checkpoint_mgr.prepare(df, resume=self.resume)
            completed_indices = {result['_index'] for result in audit_results}
            if completed_indices:
                logs.add('INF', f"Resuming audit: restored {len(completed_indices)} validated results.")

            # 3. Stage 3, 4, 5 & 6: Preprocess & Audit Each Case
            # Collect audit results in a list instead of mutating DataFrame on each step

            for index, row in tqdm(df.iterrows(), total=len(df), desc='Non-Voice Audit'):
                ticket_val = str(row.get('ticket_id', f'SR_{index+1}')).strip()

                # Results for this exact input row have already been restored.
                if index in completed_indices:
                    continue

                try:
                    case_data = self.preprocessor.prepare_case(row, source=source)
                    ticket_val = case_data['ticket_id']
                    cat_info = case_data['final_category']
                    sub_info = case_data['final_sub_category']

                    # Execute AI evaluation (with 3-stage retry mechanism in AuditEngine)
                    output = self.audit_engine.audit_case(case_data)

                    # Build row result dictionary (collected without in-place DataFrame mutation)
                    conf = output.get('confidence_score', '0%')
                    case_rem = output.get('ai_remarks', '')
                    cat_sub_val = output.get(
                        'category_subcategory_accuracy_generated',
                        output.get('tagging_accuracy_generated', 'Not Evaluated')
                    )

                    channel = case_data['reply_channel']
                    row_result = {
                        '_index': index,
                        'ticket_id': ticket_val,
                        'reply_channel': channel,
                        'reply_by': case_data.get('reply_by', ''),
                        'summary': case_data['summary'],
                        'summarised_content': case_data['summarised_content'],
                        'common_extracted_details': case_data['common_extracted_details'],
                        'conversation': case_data['conversation'],
                        'enhanced_conversation': case_data['summary'],
                        'review_flag': build_review_flag(case_data, output),
                        'confidence_score': conf,
                        'ai_remarks': case_rem,
                        'category_subcategory_accuracy_generated': cat_sub_val,
                        'critical_event_generated': output.get('critical_event_generated', 'No'),
                        'critical_event_type': output.get('critical_event_type', ''),
                        'critical_event_reason': output.get('critical_event_reason', ''),
                        'is_valid': output.get('is_valid', False),
                        'validation_error': output.get('validation_error', ''),
                        'parameter_remarks': output.get('parameter_remarks', {}),
                        'parameter_evidence': output.get('parameter_evidence', {}),
                        'critical_event_evidence': output.get('critical_event_evidence', []),
                    }

                    passed_count = 0
                    total_weight = 0
                    passed_weight = 0
                    failed_params = []
                    fatal_params = []
                    not_eval_params = []
                    not_applicable_params = []
                    param_remarks = output.get("parameter_remarks", {})
                    if not isinstance(param_remarks, dict):
                        param_remarks = {}

                    not_audited = set(not_audited_columns(channel))
                    for col_name in AUDIT_PARAMETER_COLS:
                        row_result[col_name] = (not_audited_value(channel) if col_name in not_audited
                                                else output.get(col_name, "Not Evaluated"))
                    for col_name in COPILOT_MODEL_COLUMNS:
                        row_result[col_name] = output.get(col_name)

                    for col_name, display_name, weight, spec in channel_parameters(channel):
                        val = row_result[col_name]
                        is_fatal = spec.severity == FATAL
                        if val == "Yes":
                            passed_count += 1
                            total_weight += weight
                            passed_weight += weight
                        elif val == "No":
                            total_weight += weight
                            p_key = col_name.replace("_generated", "")
                            rem = param_remarks.get(p_key) or param_remarks.get(display_name) or "Defect detected"
                            failed_params.append(f"{'FATAL ' if is_fatal else ''}{display_name} ({rem})")
                            if is_fatal:
                                fatal_params.append(display_name)
                        elif val == "Not Applicable":
                            not_applicable_params.append(display_name)
                            if NOT_APPLICABLE_AS_YES:
                                total_weight += weight
                                passed_weight += weight
                        else:
                            not_eval_params.append(display_name)

                    audit_results.append(row_result)

                    score_pct = round((passed_weight / total_weight) * 100.0) if total_weight > 0 else 0
                    if fatal_params:
                        score_pct = 0

                    # Construct single unified log line for the case
                    cat_tag = f"{cat_info}/{sub_info}" if sub_info else f"{cat_info}"
                    if len(cat_tag) > 28:
                        cat_tag = cat_tag[:25] + "..."

                    evaluated_count = passed_count + len(failed_params)
                    case_msg = f"Case [{index+1}/{len(df)}] {ticket_val} [{channel}] ({cat_tag}) | {passed_count}/{evaluated_count} Applicable Passed ({score_pct}%) | Conf: {conf}"

                    if output.get('critical_event_generated') == 'Yes':
                        log_type = 'ERR'
                        log_remarks = f"CRITICAL: {output.get('critical_event_reason', 'SOP critical override')}"
                        if fatal_params:
                            log_remarks += f" | FATAL: {'; '.join(fatal_params)}"
                    elif fatal_params:
                        log_type = 'ERR'
                        log_remarks = f"FATAL (score 0): {'; '.join(failed_params)}"
                    elif failed_params:
                        log_type = 'ERR'
                        log_remarks = f"FAILED: {'; '.join(failed_params)}"
                    elif not_eval_params:
                        log_type = 'WRN'
                        log_remarks = f"REQUIRES REVIEW: {', '.join(not_eval_params)} ({output.get('validation_error', 'Evaluation incomplete')})"
                    elif evaluated_count > 0:
                        log_type = 'PAS'
                        log_remarks = f"All {evaluated_count} applicable parameters satisfied; {len(not_applicable_params)} not applicable"
                    else:
                        log_type = 'WRN'
                        log_remarks = "No applicable parameters were evaluated"

                    # Exactly 1 log line per case
                    logs.add(log_type, case_msg, remarks=log_remarks)

                except Exception as row_err:
                    print('ERR', f'Error auditing row {index}: {row_err}')
                    channel = channel_of(row)
                    error_result = {
                        '_index': index,
                        'ticket_id': ticket_val,
                        'reply_channel': channel,
                        'summary': str(row.get('summary', '')),
                        'summarised_content': str(row.get('summarised_content', '')),
                        'common_extracted_details': str(row.get('common_extracted_details', '')),
                        'conversation': str(row.get('conversation', '')) or "\n\n".join(
                            str(row.get(c, '')) for c in ('original_email', 'cognitive_reply') if str(row.get(c, '')).strip()
                        ),
                        'enhanced_conversation': '',
                        'review_flag': 'PARSE_ERROR',
                        'confidence_score': "0%",
                        'ai_remarks': f"[NOT EVALUATED] Row processing error: {row_err}",
                        'category_subcategory_accuracy_generated': "Not Evaluated",
                        'critical_event_generated': "Not Evaluated",
                        'critical_event_type': "",
                        'critical_event_reason': f"Row processing error: {row_err}",
                        'is_valid': False,
                    }
                    not_audited = set(not_audited_columns(channel))
                    for col_name in AUDIT_PARAMETER_COLS:
                        error_result[col_name] = (not_audited_value(channel) if col_name in not_audited
                                                  else "Not Evaluated")
                    audit_results.append(error_result)

                    logs.add(
                        'ERR',
                        f"Case [{index+1}/{len(df)}] {ticket_val} | NOT EVALUATED (0%) | Row Processing Error",
                        remarks=f"Error: {row_err}"
                    )

                # Periodic checkpoint save (every 10 cases, saves only completed records)
                self.checkpoint_mgr.save_checkpoint(df, audit_results, index, len(df))

            # Merge collected audit results back into the DataFrame in one batch operation
            if audit_results:

                results_df = pd.DataFrame(audit_results).set_index('_index')
                for col in results_df.columns:
                    df[col] = results_df[col]

            # Save finalized checkpoint
            self.checkpoint_mgr.save_checkpoint(df, audit_results, len(df) - 1, len(df), force=True)

            # 4. Stage 7: Score calculation and batch aggregation
            final_df, metrics = self.score_engine.process_scores(df)

            # 5. Print Terminal Scorecard
            self._print_terminal_scorecard(final_df, metrics)

            # 6. Stage 8: Independent Multi-Destination Publishing
            publish_results = self.publisher.publish_all(
                final_df,
                overall_conf=metrics['overall_confidence'],
                batch_score=metrics['batch_overall_score']
            )

            for pub_res in publish_results:
                status = pub_res.get('status', 'info')
                msg = pub_res.get('message', '')
                if status == 'success':
                    print('MSG', msg)
                    logs.add('PAS', msg)
                elif status == 'error':
                    print('ERR', msg)
                    logs.add('ERR', msg)
                else:
                    print('MSG', msg)

            logs.add('END', 'Non-Voice Cognitive Audit Pipeline Completed Successfully')
            print('MSG', 'Non-Voice Quality Audit Completed Successfully')
            return final_df

        except Exception as e:
            print('ERR', f'Error in non-voice audit pipeline: {e}')
            logs.add('ERR', f'Pipeline failed: {e}')
            return None


    def _print_terminal_scorecard(self, df: pd.DataFrame, metrics: Dict[str, Any]):
        """Prints formatted terminal compliance scorecard."""
        total = metrics['total_cases']
        pass_count = metrics['pass_count']
        fail_count = metrics['fail_count']
        crit_count = metrics['critical_count']
        review_count = metrics['review_count']
        overall_conf = metrics['overall_confidence']
        batch_score = metrics['batch_overall_score']

        print("\n" + "=" * 70)
        print("               VIDAL HEALTH NON-VOICE AUDIT SCORECARD")
        print("=" * 70)
        print(f"Total Cases Audited:        {total}")
        if total > 0:
            print(f"PASS (All applicable checks passed): {pass_count} ({round(pass_count/total*100, 1)}%)")
            print(f"FAIL (Confirmed non-critical defect): {fail_count} ({round(fail_count/total*100, 1)}%)")
            print(f"CRITICAL (Evidenced severe event): {crit_count} ({round(crit_count/total*100, 1)}%)")
            if review_count > 0:
                print(f"REQUIRES REVIEW (Unevaluated): {review_count} ({round(review_count/total*100, 1)}%)")
            error_count = metrics.get('error_count', 0)
            if error_count > 0:
                print(f"AUDIT ERROR (AI output invalid): {error_count} ({round(error_count/total*100, 1)}%)")
        print(f"OVERALL MODEL CONFIDENCE:   {overall_conf}")
        print(f"BATCH OVERALL QUALITY SCORE: {batch_score}")
        channel_metrics = metrics.get('channel_metrics', {})
        for channel, compliance in metrics.get('parameter_compliance', {}).items():
            ch = channel_metrics.get(channel, {})
            print("-" * 70)
            print(f"{channel.upper()} REPLIES: {ch.get('count', 0)} cases | Avg quality {ch.get('avg_quality', 'N/A')} | "
                  f"PASS {ch.get('pass_count', 0)} | FAIL {ch.get('fail_count', 0)} | "
                  f"CRITICAL {ch.get('critical_count', 0)} | REVIEW {ch.get('review_count', 0)}")
            print(f"PARAMETER COMPLIANCE BREAKDOWN ({channel}):")
            for info in compliance.values():
                weight = f"{info['weight']:g}%" + (" FATAL" if info.get('severity') == FATAL else "")
                rate = info['compliance_rate']
                print(f"  • {info['display_name'][:45].ljust(45)} ({weight.rjust(9)}): {rate.rjust(6)}")

        # Intent-wise Confidence and Quality Breakdown
        intent_metrics = metrics.get('intent_metrics', {})
        if intent_metrics:
            print("-" * 79)
            print("INTENT-WISE MODEL CONFIDENCE & QUALITY BREAKDOWN:")
            print(f"  {'Channel':<11} | {'Category':<20} | {'Intent / SubCategory':<25} | {'Cases':<5} | {'Confidence':<10} | {'Quality':<7}")
            print("  " + "-" * 89)
            for intent_key, info in intent_metrics.items():
                channel_name = info.get('channel', COGNITIVE)
                cat_name = info.get('category', 'General')
                subcat_name = info.get('sub_category', intent_key)
                print(f"  • {channel_name.ljust(9)[:9]} | {cat_name.ljust(20)[:20]} | {subcat_name.ljust(25)[:25]} | {str(info['count']).rjust(5)} | {info['avg_confidence'].rjust(10)} | {info['avg_quality'].rjust(7)}")
                logs.add('MSG', f"Channel: {channel_name} | Category: {cat_name} | Intent: {subcat_name} | Cases: {info['count']} | Confidence: {info['avg_confidence']} | Quality: {info['avg_quality']}")

        print("=" * 70)
        print(f"       >>> BATCH OVERALL QUALITY SCORE: {batch_score} <<<")
        print("=" * 70 + "\n")
        logs.add('MSG', f'Batch Audit Completed | Overall Confidence: {overall_conf} | Batch Score: {batch_score}')
