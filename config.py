from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import os
import warnings
from dotenv import load_dotenv

# Load local .env if present
load_dotenv()

warnings.filterwarnings('ignore')
ist = ZoneInfo("Asia/Kolkata")

def get_keysecret(secret_name):
    """
    Fetches secret from environment variable or .env.
    (Azure Key Vault commented out)
    """
    # vault_url = os.getenv("AZURE_VAULT_URL")
    # if vault_url:
    #     try:
    #         from azure.keyvault.secrets import SecretClient 
    #         from azure.identity import DefaultAzureCredential
    #         credential = DefaultAzureCredential()
    #         secret_client = SecretClient(vault_url=vault_url, credential=credential)
    #         val = secret_client.get_secret(secret_name).value
    #         if val:
    #             return val
    #     except Exception as e:
    #         pass

    # Fallback to local environment variable / .env
    return (
        os.getenv(secret_name)
        or os.getenv(secret_name.upper().replace("-", "_"))
        or None
    )

JobPlatform = 'Vidal'
repo_name = 'Non_Voice_Audit_Automation'

# --- Trino / Delta Lake Configuration ---
trinoUser = get_keysecret('TrinoMisUser') or os.getenv('TRINO_USER', 'audit_user')
trinoPass = get_keysecret('TrinoMisPass') or os.getenv('TRINO_PASS', '')
trinoUrl = os.getenv('TRINO_URL', 'trino.vidalhealthtpa.com')


# --- Vidal Health AI Gateway Configuration ---
# Read from .env (API_ENDPOINT, GEMINI_MODEL); the literals are only defaults when unset.
api_endpoint = os.getenv("API_ENDPOINT") or "https://ai-gateway.vidalhealthtpa.com"
api_key = get_keysecret('tcl-call-analytics-gemini-key') or os.getenv("VIDAL_API_KEY") or os.getenv("API_KEY") or ""
gemini_model_name = (
    os.getenv("GEMINI_MODEL")
    or os.getenv("GEMINI_MODEL_NAME")
    or "gemini/gemini-3.1-flash-lite"
)

# --- Dates & Paths ---
current_date = datetime.now(ist)
date_path = current_date.strftime("%Y/%m/%d/%H/")
t_minus_1_date = (current_date - timedelta(days=1)).date()
data_date = t_minus_1_date.strftime('%Y-%m-%d')

audit_limit = 50

# --- MySQL Monitoring DB Configuration ---
mysqlhost = get_keysecret('MySQLHOST') or os.getenv('MYSQL_HOST', 'localhost')
monitoringdbuser = get_keysecret('MONITORINGDBUSER') or os.getenv('MYSQL_USER', 'root')
monitoringdbpasswd = get_keysecret('MONITORINGDBPASSWD') or os.getenv('MYSQL_PASS', '')
monitoringDb = get_keysecret('configtableDBname') or os.getenv('MYSQL_DB', 'monitoring')

monitoringDB_cred = {
    'host': mysqlhost,
    'user': monitoringdbuser,
    'password': monitoringdbpasswd,
    'database': monitoringDb
}

# Assignees list (empty by default; no dummy emails assigned)
assignees = []

# Official 10 Parameters Weightages (Vidal Health Cognitive Audit SOP)
PARAMETER_WEIGHTS = {
    "intent_identification": 15.0,
    "nftr_movement_accuracy": 15.0,
    "tagging_accuracy": 10.0,
    "complete_resolution_provided": 10.0,
    "document_accuracy_validation": 10.0,
    "vings_api_fetch": 10.0,
    "data_fetch_validation": 5.0,
    "queue_routing": 10.0,
    "medical_validation": 10.0,
    "ftr_nftr_accuracy": 5.0
}
