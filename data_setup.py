"""
Step 1 of the audit pipeline: Data Setup (Audit Base creation).

One function per stage; each can be run and checked on its own:
    1.1 fetch_audit_data   Trino: T-1 SRs ready for audit, one row per email pair   queries/audit_data.sql
    1.2 clean_emails       basic cleanup, then the AI cleaning prompt on each email  prompts/cleaning.py
                           (customer email and cognitive reply separately)
    1.3 build_audit_base   cleaned query, cleaned reply and the cleaned thread in one cell
    1.4 save_audit_base    CSV snapshot in "audit base/" + MySQL ai_non_voice_audit_base

Run:  python main.py setup [--date YYYY-MM-DD] [--limit N] [--no-db]

The output uses the column names the audit already reads (see COLUMN_ALIASES in
helper.py): email_thread -> conversation (reported as is), summary = cleaned thread
(reported as enhanced_conversation), original_email / cognitive_reply = the cleaned
emails the audit judges. The ready CSV can be audited as is:
    python main.py "audit base/<file>.csv"
"""
import argparse
import hashlib
import html
import json
import os
import re
import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from html.parser import HTMLParser
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

try:
    from tqdm import tqdm
except ImportError:  # progress bar is optional
    def tqdm(iterable, *args, **kwargs):
        return iterable

from config import data_date as DEFAULT_DATA_DATE, gemini_model_name, ist, monitoringDB_cred
from helper import check_api_connection, trigger_api, trino_query
from logger import logs
from prompts import cleaning

# ============================================================================
# Settings
# ============================================================================

PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
AUDIT_DATA_QUERY_FILE = os.path.join(PROJECT_DIR, 'queries', 'audit_data.sql')
BASE_DIR = os.path.join(PROJECT_DIR, 'audit base')
BASE_TABLE = 'ai_non_voice_audit_base'

CLEANING_WORKERS = int(os.getenv('CLEANING_WORKERS', '5'))   # parallel AI cleaning calls
CLEANING_ATTEMPTS = 2            # an empty AI answer is asked once more
TRINO_RETRIES = 2

# Query output: required columns (query names) and renames to the audit's names.
REQUIRED_COLS = ['case_number', 'pair_id', 'cust_body', 'cog_body', 'email_thread']
QUERY_RENAMES = {
    'corporate_name': 'corporate',
    'pair_start': 'email_datetime',
    'audit_status__c': 'audit_status',
    'cust_subject': 'email_subject',
    'cust_from': 'from_address',
    'cust_to': 'to_address',
    'cust_body': 'raw_customer_email',
    'cog_subject': 'reply_subject',
    'cog_from': 'reply_from_address',
    'cog_to': 'reply_to_address',
    'cog_body': 'raw_cognitive_reply',
}
# Which raw column each cleaning role reads.
ROLE_COLUMNS = {
    'customer': ('raw_customer_email', 'email_subject'),
    'reply': ('raw_cognitive_reply', 'reply_subject'),
}

# ---------------------------------------------------------------------------------------------
# AGENT REPLIES (disabled until the Agent audit query is provided). The audit side already
# handles Agent cases when the input carries reply_channel = 'Agent' (see prompts/parameters.py).
# Planned hooks, to enable together with the Agent query:
#
# AGENT_AUDIT_DATA_QUERY_FILE = os.path.join(PROJECT_DIR, 'queries', 'agent_audit_data.sql')
# QUERY_RENAMES.update({
#     'reply_channel': 'reply_channel',   # 'Cognitive' / 'Agent'; set per query if not returned
#     'agent_name': 'reply_by',           # replying agent (fills assigned_to in the audit output)
#     'reply_created': 'reply_datetime',  # agent reply time, for Follow-up Gap / TAT
#     'tat_hours': 'tat_hours',           # TAT target in hours
# })
# fetch_audit_data(): run both query files, tag rows with reply_channel, concatenate.
# clean_emails(): use role 'agent_reply' (prompts/cleaning.py) for Agent rows so the
#     greeting and signature survive cleaning.
# assemble_cleaned_thread(): label Agent replies 'Agent Reply:' instead of 'Cognitive Reply:'.
# BASE_TABLE_COLUMNS / ai_non_voice_audit_base.sql: add reply_channel, reply_by,
#     reply_datetime, tat_hours.
# ---------------------------------------------------------------------------------------------

# Columns written to MySQL; must match ai_non_voice_audit_base.sql.
BASE_TABLE_COLUMNS = [
    'data_date', 'case_number', 'pair_id',
    'case_id', 'audit_id', 'audit_createddate', 'audit_status', 'category', 'sub_category',
    'case_created_datetime', 'email_datetime', 'corporate', 'nftr_ftr_flag', 'nftr',
    'common_extracted_details', 'cognitive_history',
    'email_subject', 'from_address', 'to_address', 'reply_from_address', 'reply_to_address',
    'raw_customer_email', 'raw_cognitive_reply', 'email_thread',
    'original_email', 'cognitive_reply', 'cleaned_email_thread',
    'clean_status', 'setup_flags', 'prompt_version', 'base_status',
]

# Same separator the audit uses between sections of a conversation cell.
SECTION_SEPARATOR = "\n\n" + "-" * 40 + "\n\n"


class SetupError(RuntimeError):
    """Expected stop (missing query, connection down, bad input); shown without a traceback."""


# ============================================================================
# Small helpers
# ============================================================================

def _is_missing(value: Any) -> bool:
    if value is None:
        return True
    try:
        if pd.isna(value):
            return True
    except (TypeError, ValueError):
        return False
    return str(value).strip().lower() in ('', 'nan', 'none', 'nat')


def _text(value: Any) -> str:
    return '' if _is_missing(value) else str(value).strip()


def _validate_date(value: Optional[str]) -> str:
    value = value or DEFAULT_DATA_DATE
    try:
        return datetime.strptime(value, '%Y-%m-%d').strftime('%Y-%m-%d')
    except ValueError:
        raise SetupError(f"Invalid date '{value}', expected YYYY-MM-DD")


def _nftr_from_flag(flag: Any) -> Optional[int]:
    return {'NFTR': 1, 'FTR': 0}.get(_text(flag).upper())


# ============================================================================
# Query and Trino
# ============================================================================

def read_query_template(path: str, placeholders: List[str]) -> str:
    """Reads a query file; fails clearly while it is empty or misses a placeholder."""
    if not os.path.exists(path):
        raise SetupError(f"Query file not found: {path}")
    with open(path, encoding='utf-8') as f:
        sql = f.read()
    body = re.sub(r'--[^\n]*', '', sql).strip()
    name = os.path.basename(path)
    if not body:
        raise SetupError(f"queries/{name} has no query yet. Paste the query into it first.")
    for key in placeholders:
        if '{' + key + '}' not in body:
            raise SetupError(f"queries/{name} must use the {{{key}}} placeholder (see the file header).")
    sql = sql.strip()
    if body.rstrip().endswith(';'):
        sql = sql[:sql.rfind(';')]
    return sql


def render_query(template: str, **params: str) -> str:
    for key, value in params.items():
        template = template.replace('{' + key + '}', value)
    return template


def run_trino(sql: str, stage: str) -> pd.DataFrame:
    df = trino_query(sql, retry=TRINO_RETRIES)
    if df is None:
        raise SetupError(f"{stage}: Trino query failed (error printed above).")
    return df


def check_trino_connection() -> bool:
    logs.add('CHK', 'Checking Trino connection...')
    ok = trino_query('SELECT 1') is not None
    logs.add('PAS' if ok else 'ERR', 'Trino connected.' if ok else 'Trino connection failed.')
    return ok


# ============================================================================
# 1.1 Audit data
# ============================================================================

def fetch_audit_data(data_date: str, limit: Optional[int] = None) -> pd.DataFrame:
    """SRs ready for audit on data_date with their emails, one row per customer/reply pair."""
    sql = render_query(read_query_template(AUDIT_DATA_QUERY_FILE, ['data_date']), data_date=data_date)
    df = run_trino(sql, '1.1 Audit data fetch')
    missing = [c for c in REQUIRED_COLS if c not in df.columns]
    if missing:
        raise SetupError(f"audit_data.sql did not return column(s) {missing}. Returned: {list(df.columns)}.")

    df = df.rename(columns=QUERY_RENAMES)
    for col in ('case_number', 'pair_id'):
        df[col] = df[col].map(_text)
    df = df[(df['case_number'] != '') & (df['pair_id'] != '')]
    dupes = df.duplicated(['case_number', 'pair_id'])
    if dupes.any():
        logs.add('MSG', f'1.1 Dropped {int(dupes.sum())} duplicate pair rows (kept the first of each).')
    df = df[~dupes]

    if limit:
        keep = df['case_number'].drop_duplicates().head(limit)
        df = df[df['case_number'].isin(keep)]
    logs.add('MSG', f"1.1 SRs ready for audit on {data_date}: {df['case_number'].nunique()} "
                    f"({len(df)} email pairs)")
    return df.reset_index(drop=True)


# ============================================================================
# 1.2 Cleaning
# ============================================================================

class _TextExtractor(HTMLParser):
    """HTML to plain text; keeps line breaks and table cells (deduction tables matter)."""
    BLOCK = {'p', 'div', 'br', 'tr', 'li', 'ul', 'ol', 'table', 'blockquote',
             'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'hr'}
    SKIP = {'style', 'script', 'head', 'title'}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: List[str] = []
        self._skip = 0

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


_HTML_RE = re.compile(r'<\s*/?\s*(html|body|div|p|br|table|tr|td|span|font|b|strong|ul|li)\b', re.I)


def basic_clean(value: Any) -> str:
    """Deterministic cleanup before the AI: HTML to text, entities, whitespace."""
    text = _text(value)
    if not text:
        return ''
    if text.startswith('{'):
        try:
            json.loads(text)
            return text  # cognitive JSON template: the audit unpacks it later
        except ValueError:
            pass
    if _HTML_RE.search(text):
        parser = _TextExtractor()
        parser.feed(text)
        parser.close()
        text = ''.join(parser.parts)
    else:
        text = html.unescape(text)
    text = text.replace('\xa0', ' ').replace('\r\n', '\n').replace('\r', '\n')
    lines = [re.sub(r'[ \t]+', ' ', line).strip() for line in text.split('\n')]
    lines = [line[2:] if line.startswith('| ') else line for line in lines]
    return re.sub(r'\n{3,}', '\n\n', '\n'.join(lines)).strip()


class EmailCleaner:
    """Runs the AI cleaning prompt per email, with a per-date cache so reruns don't pay twice."""

    def __init__(self, cache_path: Optional[str] = None, workers: int = CLEANING_WORKERS):
        raw = '\x1f'.join([cleaning.EMAIL_CLEANING_PROMPT, *cleaning.EXTRACTION_INSTRUCTIONS.values(),
                           *cleaning.SENDER_NAMES.values(), gemini_model_name])
        self.version = hashlib.sha256(raw.encode('utf-8')).hexdigest()[:12]
        self.workers = max(1, workers)
        self.cache_path = cache_path
        self._lock = threading.Lock()
        self.cache: Dict[str, str] = self._load_cache()

    @property
    def uses_ai(self) -> bool:
        return bool(cleaning.EMAIL_CLEANING_PROMPT.strip())

    def _load_cache(self) -> Dict[str, str]:
        if not self.cache_path or not os.path.exists(self.cache_path):
            return {}
        try:
            with open(self.cache_path, encoding='utf-8') as f:
                data = json.load(f)
            return data.get('entries', {}) if data.get('version') == self.version else {}
        except (OSError, ValueError):
            return {}

    def save_cache(self):
        if not self.cache_path:
            return
        os.makedirs(os.path.dirname(self.cache_path), exist_ok=True)
        tmp = self.cache_path + '.tmp'
        with self._lock:
            payload = {'version': self.version, 'entries': dict(self.cache)}
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(payload, f, ensure_ascii=False)
        os.replace(tmp, self.cache_path)

    def clean(self, role: str, subject: Any, body: Any) -> Tuple[str, str]:
        """
        Returns (text, status):
          CLEANED    the prompt's extraction
          NO_OUTPUT  the model returned nothing twice (no meaningful message, or the call
                     failed); the basic-cleaned email is kept so the case stays auditable
          NO_PROMPT  no prompt configured; basic cleanup only
          EMPTY      the email has no body
        """
        text = basic_clean(body)
        if not text:
            return '', 'EMPTY'
        if not self.uses_ai:
            return text, 'NO_PROMPT'

        prompt = cleaning.build_cleaning_prompt(role, _text(subject), text)
        key = hashlib.sha256(prompt.encode('utf-8')).hexdigest()
        with self._lock:
            if key in self.cache:
                return self.cache[key], 'CLEANED'
        for _ in range(CLEANING_ATTEMPTS):
            output = _text(trigger_api(prompt).get('response'))
            if output:
                with self._lock:
                    self.cache[key] = output
                return output, 'CLEANED'
        return text, 'NO_OUTPUT'


def clean_emails(df: pd.DataFrame, cleaner: EmailCleaner) -> Dict[Tuple[int, str], Tuple[str, str]]:
    """Cleans the customer email and the cognitive reply of every row in parallel.
    Key: (row position, role)."""
    rows = df.to_dict('records')
    tasks = [(i, role) for i in range(len(rows)) for role in ROLE_COLUMNS]
    results: Dict[Tuple[int, str], Tuple[str, str]] = {}
    if not tasks:
        return results

    def run(i: int, role: str) -> Tuple[str, str]:
        body_col, subject_col = ROLE_COLUMNS[role]
        subject = rows[i].get(subject_col) or rows[i].get('email_subject')
        return cleaner.clean(role, subject, rows[i].get(body_col))

    try:
        with ThreadPoolExecutor(max_workers=cleaner.workers) as pool:
            futures = {pool.submit(run, i, role): (i, role) for i, role in tasks}
            for future in tqdm(as_completed(futures), total=len(futures), desc='Cleaning emails'):
                i, role = futures[future]
                try:
                    results[(i, role)] = future.result()
                except Exception as e:
                    logs.add('ERR', f"1.2 Cleaning failed for {rows[i]['case_number']} ({role}): {e}")
                    results[(i, role)] = (basic_clean(rows[i].get(ROLE_COLUMNS[role][0])), 'NO_OUTPUT')
    finally:
        cleaner.save_cache()

    logs.add('MSG', f'1.2 Emails cleaned: {dict(Counter(status for _, status in results.values()))}')
    return results


# ============================================================================
# 1.3 Audit Base rows
# ============================================================================

def assemble_cleaned_thread(row: Dict[str, Any], customer_text: str, reply_text: str) -> str:
    """
    The single cleaned cell. Uses the audit's own labels ("Customer Email:" / "Cognitive
    Reply:"): the audit reads customer-side identifiers from the text before
    "Cognitive Reply:", so the label keeps the reply's claim numbers out of that side.
    """
    def side(label: str, from_col: str, to_col: str, text: str) -> str:
        lines = [label]
        for name, col in (('From', from_col), ('To', to_col)):
            if _text(row.get(col)):
                lines.append(f"{name}: {_text(row.get(col))}")
        return '\n'.join(lines) + '\n\n' + text

    sections = []
    if _text(row.get('email_subject')):
        sections.append(f"Email Subject: {_text(row.get('email_subject'))}")
    if customer_text:
        sections.append(side('Customer Email:', 'from_address', 'to_address', customer_text))
    if reply_text:
        sections.append(side('Cognitive Reply:', 'reply_from_address', 'reply_to_address', reply_text))
    return SECTION_SEPARATOR.join(sections)


def build_audit_base(df: pd.DataFrame, cleaned: Dict[Tuple[int, str], Tuple[str, str]],
                     data_date: str, prompt_version: str) -> pd.DataFrame:
    pairs_per_sr = df['case_number'].value_counts()
    rows = []
    for i, row in enumerate(df.to_dict('records')):
        customer_text, customer_status = cleaned.get((i, 'customer'), ('', 'EMPTY'))
        reply_text, reply_status = cleaned.get((i, 'reply'), ('', 'EMPTY'))

        flags: List[str] = []
        if pairs_per_sr[row['case_number']] > 1:
            flags.append('MULTIPLE_PAIRS')
        if not customer_text:
            flags.append('CUSTOMER_EMAIL_MISSING')
        if not reply_text:
            flags.append('REPLY_MISSING')
        if 'NO_OUTPUT' in (customer_status, reply_status):
            flags.append('CLEANING_NO_OUTPUT')

        out = dict(row)  # every column the query returned
        if not _text(out.get('email_subject')):
            out['email_subject'] = _text(out.get('reply_subject'))
        if 'nftr_ftr_flag' in out:
            out['nftr'] = _nftr_from_flag(out['nftr_ftr_flag'])
        out.update({
            'data_date': data_date,
            'original_email': customer_text,
            'cognitive_reply': reply_text,
            'cleaned_email_thread': assemble_cleaned_thread(out, customer_text, reply_text),
            'clean_status': f'customer={customer_status};reply={reply_status}',
            'setup_flags': ';'.join(flags),
            'prompt_version': prompt_version,
            'base_status': 'PENDING' if customer_text and reply_text else 'SKIPPED',
        })
        rows.append(out)

    base = pd.DataFrame(rows)
    ordered = [c for c in BASE_TABLE_COLUMNS if c in base.columns]
    return base[ordered + [c for c in base.columns if c not in ordered]]


# ============================================================================
# 1.4 Save / load
# ============================================================================

def to_audit_input(df: pd.DataFrame) -> pd.DataFrame:
    """Shapes base rows for the audit: the cleaned thread is used as is (no second cleaning)."""
    df = df.copy()
    df['summary'] = df['cleaned_email_thread']  # reported as enhanced_conversation
    if 'conversation' in df.columns:  # email_thread already maps to conversation
        df = df.drop(columns=['conversation'])
    return df


def _db_value(value: Any) -> Any:
    if _is_missing(value) and not isinstance(value, str):
        return None
    if isinstance(value, pd.Timestamp):
        if value.tzinfo is not None:
            value = value.tz_convert(ist).tz_localize(None)
        return value.to_pydatetime()
    if isinstance(value, datetime) and value.tzinfo is not None:
        return value.astimezone(ist).replace(tzinfo=None)
    if hasattr(value, 'item') and not isinstance(value, (str, bytes)):
        return value.item()  # numpy scalar to python
    return value


def _mysql_connect():
    try:
        import mysql.connector
    except ImportError:
        raise SetupError('mysql-connector-python is not installed.')
    return mysql.connector.connect(port=3306, **monitoringDB_cred)


def upsert_audit_base(df: pd.DataFrame) -> int:
    """Insert new rows; on rerun update them, except rows Step 2 already marked AUDITED."""
    cols = [c for c in BASE_TABLE_COLUMNS if c in df.columns]
    left_out = [c for c in df.columns if c not in BASE_TABLE_COLUMNS]
    if left_out:
        logs.add('MSG', f'1.4 Columns kept in CSV only (not in {BASE_TABLE}): {left_out}')

    keep_audited = [f"{c} = IF(base_status = 'AUDITED', {c}, VALUES({c}))"
                    for c in cols if c not in ('case_number', 'pair_id', 'base_status')]
    keep_audited.append("base_status = IF(base_status = 'AUDITED', base_status, VALUES(base_status))")
    sql = (f"INSERT INTO {BASE_TABLE} ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))}) "
           f"ON DUPLICATE KEY UPDATE {', '.join(keep_audited)}")  # base_status last: IFs read the old value
    data = [tuple(_db_value(v) for v in row) for row in df[cols].itertuples(index=False, name=None)]

    conn = _mysql_connect()
    try:
        cursor = conn.cursor()
        cursor.executemany(sql, data)
        conn.commit()
        cursor.close()
    finally:
        conn.close()
    return len(data)


def save_audit_base(base_df: pd.DataFrame, data_date: str, save_to_db: bool = True,
                    out_dir: str = BASE_DIR) -> Dict[str, Any]:
    """CSV snapshot (ready rows + skipped rows separately) and MySQL upsert."""
    os.makedirs(out_dir, exist_ok=True)
    stamp = datetime.now(ist).strftime('%H%M%S')
    result: Dict[str, Any] = {'ready_csv': None, 'skipped_csv': None, 'db_rows': None, 'db_error': None}

    ready = to_audit_input(base_df[base_df['base_status'] == 'PENDING'])
    result['ready_csv'] = os.path.join(out_dir, f'AuditBase_{data_date}_{stamp}.csv')
    ready.to_csv(result['ready_csv'], index=False, encoding='utf-8-sig')

    skipped = base_df[base_df['base_status'] != 'PENDING']
    if len(skipped):
        result['skipped_csv'] = os.path.join(out_dir, f'AuditBase_{data_date}_{stamp}_skipped.csv')
        skipped.to_csv(result['skipped_csv'], index=False, encoding='utf-8-sig')

    if save_to_db:
        try:
            result['db_rows'] = upsert_audit_base(base_df)
        except Exception as e:
            result['db_error'] = str(e)
    return result


def load_audit_base(data_date: Optional[str] = None, status: str = 'PENDING',
                    limit: Optional[int] = None) -> pd.DataFrame:
    """For Step 2: Audit Base rows from MySQL, in the shape the audit reads."""
    where, params = ['base_status = %s'], [status]
    if data_date:
        where.append('data_date = %s')
        params.append(_validate_date(data_date))
    sql = f"SELECT * FROM {BASE_TABLE} WHERE {' AND '.join(where)} ORDER BY data_date, case_number, email_datetime"
    if limit:
        sql += f" LIMIT {int(limit)}"
    conn = _mysql_connect()
    try:
        df = pd.read_sql(sql, conn, params=params)
    finally:
        conn.close()
    return to_audit_input(df)


# ============================================================================
# Orchestration
# ============================================================================

def run_data_setup(data_date: Optional[str] = None, limit: Optional[int] = None,
                   save_to_db: bool = True, out_dir: str = BASE_DIR) -> pd.DataFrame:
    data_date = _validate_date(data_date)
    logs.add('MSG', f'Data Setup started for {data_date}')

    # Fail fast on anything missing, before any slow call.
    read_query_template(AUDIT_DATA_QUERY_FILE, ['data_date'])
    cleaner = EmailCleaner(cache_path=os.path.join(out_dir, f'cleaning_cache_{data_date}.json'))
    if not cleaner.uses_ai:
        logs.add('MSG', 'prompts/cleaning.py has no prompt: emails get basic cleanup only (NO_PROMPT).')
    if not check_trino_connection():
        raise SetupError('Trino is not reachable. Check TRINO_URL / TRINO_USER / TRINO_PASS in .env.')
    if cleaner.uses_ai and not check_api_connection():
        raise SetupError('AI Gateway is not reachable, so emails cannot be cleaned.')

    df = fetch_audit_data(data_date, limit)                                # 1.1
    if df.empty:
        logs.add('MSG', f'No SRs ready for audit on {data_date}. Nothing to set up.')
        return pd.DataFrame(columns=BASE_TABLE_COLUMNS)

    cleaned = clean_emails(df, cleaner)                                    # 1.2
    base_df = build_audit_base(df, cleaned, data_date, cleaner.version)    # 1.3
    saved = save_audit_base(base_df, data_date, save_to_db, out_dir)       # 1.4

    _report(base_df, data_date, saved, save_to_db)
    if saved['db_error']:
        raise SetupError(f"MySQL save failed: {saved['db_error']} (CSV snapshot was written).")
    return base_df


def _report(base_df: pd.DataFrame, data_date: str, saved: Dict[str, Any], save_to_db: bool):
    ready = int((base_df['base_status'] == 'PENDING').sum())
    flag_counts = Counter(f for flags in base_df['setup_flags'] for f in flags.split(';') if f)
    lines = [f"Data Setup {data_date}: {base_df['case_number'].nunique()} SRs, {len(base_df)} pairs | "
             f"{ready} ready | {len(base_df) - ready} skipped"]
    if flag_counts:
        lines.append('  Flags: ' + ', '.join(f'{k} {v}' for k, v in flag_counts.most_common()))
    lines.append(f"  Ready CSV: {saved['ready_csv']}")
    if saved['skipped_csv']:
        lines.append(f"  Skipped CSV: {saved['skipped_csv']}")
    if save_to_db:
        lines.append(f"  MySQL {BASE_TABLE}: " + (f"{saved['db_rows']} rows saved" if saved['db_rows'] is not None
                                                  else f"FAILED - {saved['db_error']}"))
    else:
        lines.append('  MySQL: skipped (--no-db)')
    for line in lines:
        logs.add('END' if line is lines[-1] else 'MSG', line)


def run_setup_cli(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog='python main.py setup',
                                     description='Step 1: build the Audit Base for one date.')
    parser.add_argument('--date', help='audit date YYYY-MM-DD (default: T-1 in IST)')
    parser.add_argument('--limit', type=int, help='only take the first N SRs (for testing)')
    parser.add_argument('--no-db', action='store_true', help='write the CSV snapshot only, skip MySQL')
    args = parser.parse_args(argv)
    try:
        run_data_setup(args.date, args.limit, save_to_db=not args.no_db)
        return 0
    except SetupError as e:
        logs.add('ERR', f'Data Setup stopped: {e}')
        return 1


if __name__ == '__main__':
    raise SystemExit(run_setup_cli())
