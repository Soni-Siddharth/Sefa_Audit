from imports import *
import pandas as pd
import os
import re
import json
import hashlib
import logging
import time
import numpy as np
import uuid
import io
import google.generativeai as genai
import openpyxl
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from io import BytesIO
import warnings

# ── Kitaru durable execution ──────────────────────────────────────────────────
try:
    import kitaru
    KITARU_ENABLED = True
    print("[Kitaru] SDK loaded successfully.")
except ImportError:
    kitaru = None
    KITARU_ENABLED = False
    print("[Kitaru] SDK not installed — running without observability. "
          "Install with: pip install kitaru")
# ─────────────────────────────────────────────────────────────────────────────

# Show all columns and rows
pd.set_option('display.max_columns', None)
pd.set_option('display.max_rows', None)

# Show full content of each column
pd.set_option('display.max_colwidth', None)

# Optional: prevent line wrapping
pd.set_option('display.expand_frame_repr', False)


def initialize_logger() -> logging.Logger:
    log_dir = "./logs"
    os.makedirs(log_dir, exist_ok=True)

    log_file = os.path.join(log_dir, "audit_logs.log")

    logger = logging.getLogger("SEFAAudit")
    logger.setLevel(logging.INFO)

    # Remove existing handlers (avoid duplicate logs)
    for handler in logger.handlers[:]:
        logger.removeHandler(handler)
        if isinstance(handler, logging.FileHandler):
            handler.close()

    # File handler
    fh = logging.FileHandler(log_file, mode="a")
    formatter = logging.Formatter(
        "%(asctime)s - %(levelname)s - %(message)s"
    )
    fh.setFormatter(formatter)

    logger.addHandler(fh)
    logger.propagate = False

    logger.info(f"Logger initialized with log file: {log_file}")
    return logger


# Usage
logger = initialize_logger()

# API setup
load_dotenv(find_dotenv(), override=False)
mistral_api_key = os.getenv("MISTRAL_API_KEY")
openai_api_key = os.getenv("OPENAI_API_KEY")
gemini_api_key = os.getenv("GOOGLE_API_KEY")
mistral_model = "mistral-large-2411"

# Ollama config
_ollama_use_cloud   = os.getenv("OLLAMA_USE_CLOUD", "false").lower() == "true"
_ollama_url         = os.getenv("OLLAMA_URL", "http://localhost:11434")
_ollama_api_key     = os.getenv("OLLAMA_API_KEY", "ollama")
_ollama_model       = os.getenv("OLLAMA_CLOUD_MODEL", "gpt-oss:120b-cloud") if _ollama_use_cloud else os.getenv("OLLAMA_MODEL", "qwen2.5:7b-instruct")
_ollama_base_url    = (_ollama_url.rstrip("/") + "/v1") if _ollama_use_cloud else (_ollama_url.rstrip("/") + "/v1")

def initialize_openai():
    pass

def initialize_llm(model_type="ollama"):
    logger.info(f"Initializing LLM with model_type='{model_type}'")
    if model_type == "ollama":
        try:
            from openai import OpenAI as _OpenAI
            client = _OpenAI(base_url=_ollama_base_url, api_key=_ollama_api_key)
            logger.info(f"Ollama client initialized: base_url={_ollama_base_url}, model={_ollama_model}")
            return client
        except ImportError:
            logger.error("openai package not installed — cannot create Ollama client.")
            raise
    elif model_type == "huggingface":
        client = Mistral(api_key=mistral_api_key)
        logger.info("Mistral (HuggingFace) client initialized successfully.")
        return client
    elif model_type == "gemini":
        genai.configure(api_key=gemini_api_key)
        client = genai.GenerativeModel("gemini-2.5-flash")
        logger.info("Gemini client initialized successfully.")
        return client
    else:
        logger.error(f"Unsupported model type requested: {model_type}")
        raise ValueError(f"Unsupported model type: {model_type}")

def get_openai_response(llm, prompt):
    pass

def get_ollama_response(client, prompt):
    logger.info(f"Sending request to Ollama model '{_ollama_model}'.")
    messages = [{"role": "user", "content": prompt}]
    try:
        completion = client.chat.completions.create(
            model=_ollama_model,
            messages=messages,
            temperature=0,
            max_tokens=8192,
        )
        text = completion.choices[0].message.content
        logger.info("Ollama response received.")
        return text
    except Exception as e:
        logger.error(f"Ollama request failed: {e}")
        raise

def get_huggingface_response(chatbot, prompt):
    logger.info("Sending request to Mistral (HuggingFace) model.")
    messages = [{"role": "user", "content": prompt}]
    completion = chatbot.chat.complete(
        model=mistral_model,
        messages=messages,
        temperature=0,
        max_tokens=20992
    )
    logger.info("Received response from Mistral model.")
    return completion.choices[0].message.content

def get_gemini_response(chatbot, prompt, trace_metadata: dict | None = None):
    """
    Call Gemini and log the call metadata via kitaru.log().
    kitaru.log() works anywhere (inside or outside a @flow), so this is
    safe to call from plain Python without any @flow/@checkpoint wrapper.
    Replay/deduplication is handled by the existing cash_receipt_cache.json.
    """
    logger.info("Sending request to Gemini model.")

    # ── Kitaru: structured observability log (works outside @flow) ────────────
    if KITARU_ENABLED and trace_metadata:
        try:
            kitaru.log(
                fund=str(trace_metadata.get("fund", "")),
                cfda=str(trace_metadata.get("cfda", "")),
                batch_start=int(trace_metadata.get("batch_start", 0)),
                batch_end=int(trace_metadata.get("batch_end", 0)),
                batch_rows=int(trace_metadata.get("batch_rows", 0)),
                model="gemini-2.5-flash",
                stage="cash_receipt",
            )
        except Exception as _kit_err:
            logger.warning(f"[Kitaru] kitaru.log() failed: {_kit_err}")
    # ─────────────────────────────────────────────────────────────────────────

    try:
        response = chatbot.generate_content(
            prompt,
            generation_config=genai.types.GenerationConfig(
                temperature=0.0,
                response_mime_type="application/json",
            )
        )
        logger.info("Received response from Gemini model.")
        return response.text
    except Exception as e:
        logger.error(f"Error getting Gemini response: {str(e)}")
        print(f"Error getting Gemini response: {str(e)}")
        return f"Error: {str(e)}"


def normalize_sefa_fund_codes(fund_code):
    if pd.isna(fund_code):
        return []
    return [
        str(int(float(code))) if code.strip().replace('.', '', 1).isdigit() else code.strip()
        for code in re.split(r'[,/&]', str(fund_code))
    ]

def normalize_fund_codes(fund_code):
    if pd.isna(fund_code):
        return []
    return [int(code.strip()) if code.strip().isdigit() else code.strip() for code in re.split(r'[,/]', str(fund_code))]


# Path to cash receipts keywords CSV file
CASH_RECEIPTS_KEYWORDS_FILE = os.path.join("./", "cash_recipts_key_words.csv")
print(f"Cash path:\n{CASH_RECEIPTS_KEYWORDS_FILE}")

CASH_RECEIPT_CACHE_FILENAME = "cash_receipt_cache.json"
LLM_MEMORY_FILENAME = "llm_memory.json"

def _load_cash_receipt_cache(cache_path):
    """Load the cash receipt cache from disk. Returns {} if missing or corrupt."""
    if os.path.exists(cache_path):
        try:
            with open(cache_path, 'r') as f:
                return json.load(f)
        except (json.JSONDecodeError, IOError):
            return {}
    return {}

def _save_cash_receipt_cache(cache_path, cache):
    """Persist the cash receipt cache to disk."""
    with open(cache_path, 'w') as f:
        json.dump(cache, f, indent=2)

def _compute_gl_hash(gl_data_list):
    """Stable hash of GL rows used as cache key — changes when data changes."""
    content = json.dumps(gl_data_list, sort_keys=True, default=str)
    return hashlib.md5(content.encode()).hexdigest()


def load_cash_receipts_keywords():
    """Load keywords from cash_receipts_keywords.csv."""
    logger.info(f"Loading cash receipts keywords from: {CASH_RECEIPTS_KEYWORDS_FILE}")
    try:
        if not os.path.exists(CASH_RECEIPTS_KEYWORDS_FILE):
            logger.warning(f"Cash receipts keywords file not found at {CASH_RECEIPTS_KEYWORDS_FILE}. Proceeding without keyword filtering.")
            print(f"Cash receipts keywords file not found at {CASH_RECEIPTS_KEYWORDS_FILE}")
            print(f"Cash receipts keywords file not found at {CASH_RECEIPTS_KEYWORDS_FILE}. Proceeding without keyword filtering.")
            return []
        df = pd.read_csv(CASH_RECEIPTS_KEYWORDS_FILE)
        # Assume keywords are in the first column; adjust if necessary
        keywords = df.iloc[:, 0].dropna().str.strip().str.lower().tolist()
        if not keywords:
            logger.warning("No keywords found in cash_receipts_keywords.csv. Proceeding without keyword filtering.")
            print("No keywords found in cash_receipts_keywords.csv")
            print("No keywords found in cash_receipts_keywords.csv. Proceeding without keyword filtering.")
        else:
            logger.info(f"Loaded {len(keywords)} cash receipt keywords from {CASH_RECEIPTS_KEYWORDS_FILE}")
            print(f"Loaded {len(keywords)} cash receipt keywords from {CASH_RECEIPTS_KEYWORDS_FILE}")
        return keywords
    except Exception as e:
        logger.error(f"Error loading cash receipts keywords: {str(e)}. Proceeding without keyword filtering.")
        print(f"Error loading cash receipts keywords: {str(e)}")
        print(f"Error loading cash receipts keywords: {str(e)}. Proceeding without keyword filtering.")
        return []

def load_llm_memory(card_folder):
    """
    Load llm_memory.json from the given card/year folder.
    Returns a dict with key 'examples' (list of confirmed cash receipt dicts).
    Called by server.py REST endpoints and by process_fund() for prompt injection.
    """
    path = os.path.join(card_folder, LLM_MEMORY_FILENAME)
    if os.path.exists(path):
        try:
            with open(path, 'r') as f:
                return json.load(f)
        except Exception as e:
            logger.warning(f"[Memory] Failed to load llm_memory.json from {path}: {e}")
    return {"examples": []}


def save_llm_memory(card_folder, memory_dict):
    """
    Persist llm_memory.json to the given card/year folder.
    Called by server.py REST endpoints.
    """
    import datetime
    path = os.path.join(card_folder, LLM_MEMORY_FILENAME)
    try:
        with open(path, 'w') as f:
            json.dump(memory_dict, f, indent=2)
        logger.info(f"[Memory] Saved llm_memory.json to {path} "
                    f"({len(memory_dict.get('examples', []))} examples).")
    except Exception as e:
        logger.error(f"[Memory] Failed to save llm_memory.json: {e}")


def process_fund(fund, model_type, unique_gl_codes, sefa_df, tb_filtered, gl_df, llm=None, cash_receipt_keywords=None, meta_path=None):

    logger.info(f"Processing fund: {fund} with model_type='{model_type}'")
    if llm is None:
        llm = initialize_llm(model_type=model_type)
    if cash_receipt_keywords is None:
        cash_receipt_keywords = load_cash_receipts_keywords()
    gl_df['AMOUNT'] = pd.to_numeric(gl_df['AMOUNT'], errors='coerce')
    # gl_df.to_csv("gl_full.csv", index=False)
    # print(f"original gl_df: \n {gl_df.head(50).to_string()}")
    logger.info(f"Fund type: {type(fund)}, value: {fund} | GL FUND_CODE dtype: {gl_df['FUND_CODE'].dtype}")
    print(f"The type for fund is: {type(fund)} and value is: {fund}")
    print(f"The type for fund in gl_df is: {gl_df['FUND_CODE'].dtype}")
    # gl_filtered = gl_df[(gl_df['FUND_CODE'] == fund)]
    gl_filtered = gl_df[(gl_df['FUND_CODE'] == str(fund))]

    print(f"GL fund: \n {gl_filtered.head(10).to_string()}")
    gl_filtered = gl_filtered[(gl_filtered['GL_CODE'].isin(unique_gl_codes))]
    print(f"GL Gl_Code: \n {gl_filtered.head(10).to_string()}")
    gl_filtered = gl_filtered[(gl_filtered['AMOUNT'] > 0)]
    print(f"GL Amount: \n {gl_filtered.head(10).to_string()}")

    # ── Filter to Relevant=false entries from existing cache (if any) ────────
    # If the fund already has cached LLM results, only re-send entries the LLM
    # previously marked Relevant=false.  Entries marked true are confirmed and
    # do not need re-evaluation.
    if meta_path and 'GL_DESCRIPTION' in gl_filtered.columns:
        cache_path = os.path.join(meta_path, CASH_RECEIPT_CACHE_FILENAME)
        existing_cache = _load_cash_receipt_cache(cache_path)
        fund_key = str(fund)
        if fund_key in existing_cache:
            cached_responses = existing_cache[fund_key].get('responses', [])
            false_descriptions = set()
            for resp in cached_responses:
                if isinstance(resp, str):
                    try:
                        for e in json.loads(resp):
                            if not e.get('Relevant', True):
                                false_descriptions.add(str(e.get('Description', '')).strip())
                    except Exception:
                        pass
                elif isinstance(resp, dict) and not resp.get('Relevant', True):
                    false_descriptions.add(str(resp.get('Description', '')).strip())
            if false_descriptions:
                gl_filtered = gl_filtered[
                    gl_filtered['GL_DESCRIPTION'].astype(str).str.strip().isin(false_descriptions)
                ]
                logger.info(f"Fund {fund}: Re-evaluating {len(gl_filtered)} entries previously marked Relevant=false.")
                print(f"Fund {fund}: Re-evaluating {len(gl_filtered)} entries previously marked Relevant=false.")
            else:
                logger.info(f"Fund {fund}: No Relevant=false entries in cache; no GL rows to re-send.")
                print(f"Fund {fund}: No Relevant=false entries in cache; skipping LLM call.")
                gl_filtered = gl_filtered.iloc[0:0]  # empty — nothing to re-evaluate
    # ─────────────────────────────────────────────────────────────────────────

    sefa_data = sefa_df[sefa_df['Normalized_Fund'].apply(lambda x: fund in x)].values.tolist()
    tb_data = tb_filtered.loc[tb_filtered["FUND_CODE"] == fund].values.tolist()
    gl_data = gl_filtered.loc[gl_filtered['FUND_CODE'] == str(fund)].values.tolist()
    gl_data_length = len(gl_filtered)
    print(f"the gl codes for the fund: {fund} ade as follows \n {gl_filtered['GL_CODE'].unique()}")
    print(f"The total number of rows for the fund:{fund} are = {gl_data_length}.")
    headers_json = {'SEFA_Headers': sefa_df.columns.tolist(), 'GL_Headers': gl_df.columns.tolist()}
    print(f"The sefa headers are: \n{headers_json['SEFA_Headers']}")
    print(f"The sefa data are: \n{sefa_data}")
    
    # 1. Normalize the current fund to a clean string
    current_fund_str = str(fund).strip()

    # 2. Robustly find matching rows in SEFA (handling list vs single item and string vs int)
    # This ensures '216' matches 216 or '216' or ['216', '001']
    sefa_matches = sefa_df[sefa_df['Normalized_Fund'].apply(
        lambda x: current_fund_str in [str(i).strip() for i in x] if isinstance(x, list) else current_fund_str == str(x).strip()
    )]
    
    sefa_data = sefa_matches.values.tolist()

    # 3. Extract the CFDA specifically for this fund
    target_cfda = "NA"
    if not sefa_matches.empty:
        # Check standard column names for CFDA
        possible_cols = ['CFDA', 'cfda', 'ALN', 'aln']
        for col in possible_cols:
            if col in sefa_matches.columns:
                target_cfda = str(sefa_matches.iloc[0][col])
                break
    
    logger.info(f"Fund: {fund} | Identified CFDA: {target_cfda}")
    print(f"Fund: {fund} | Identified CFDA: {target_cfda}")

    # Load prompt template once before the batch loop
    try:
        with open("prompts.md", "r") as file:
            content = file.read()
            prompt_match = re.search(r'## cash_prompt\n(.*?)(?=##|\\Z)', content, re.DOTALL)
            if prompt_match:
                prompt_template = prompt_match.group(1).strip()
                logger.info("cash_prompt template loaded from prompts.md.")
            else:
                logger.error("cash_prompt section not found in prompts.md.")
                raise ValueError("cash_prompt section not found in prompts.md")
    except FileNotFoundError:
        logger.error("prompts.md file not found. Using fallback prompt.")
        print("prompts.md file not found. Using fallback prompt.")
        prompt_template = "Default prompt instructions not found. Please check prompts.md."
    except Exception as e:
        logger.error(f"Error parsing prompts.md: {e}")
        print(f"Error parsing prompts.md: {e}")
        prompt_template = "Default prompt instructions not found. Please check prompts.md."

    # ── Load LLM memory examples for this fund ──────────────────────────────
    fund_examples = []
    if meta_path:
        try:
            memory = load_llm_memory(meta_path)
            all_examples = memory.get('examples', [])
            # Keep examples matching this fund, or cross-fund examples (no FUND_CODE set)
            fund_str = str(fund).strip()
            fund_examples = [
                ex for ex in all_examples
                if not ex.get('FUND_CODE') or str(ex['FUND_CODE']).strip() == fund_str
            ]
            if fund_examples:
                logger.info(f"Fund {fund}: loaded {len(fund_examples)} memory example(s) for prompt injection.")
                print(f"Fund {fund}: loaded {len(fund_examples)} memory example(s) from llm_memory.json.")
        except Exception as _mem_err:
            fund_examples = []
            logger.warning(f"Fund {fund}: failed to load LLM memory — {_mem_err}")
    # ─────────────────────────────────────────────────────────────────────────

    # Create an empty DataFrame to store all matching rows
    i, batch, responses = 0, 20, []
    while i < gl_data_length:
        batch_start, batch_end = i, min(i + batch, gl_data_length)
        logger.info(f"Processing Fund {fund} - Batch {batch_start} to {batch_end - 1}")
        print(f"Processing Fund {fund} - Batch {batch_start} to {batch_end - 1}")

        # Build memory injection block from user-confirmed examples
        memory_block = ""
        if fund_examples:
            example_lines = "\n".join(
                f"  - FUND {ex.get('FUND_CODE', '?')} | GL: {ex.get('GL_CODE', '?')} | "
                f"DESC: {ex.get('GL_DESCRIPTION', '?')} | AMOUNT: {ex.get('AMOUNT', '?')}"
                for ex in fund_examples[:20]   # cap at 20 examples to stay within token budget
            )
            memory_block = (
                "\n\n### USER-CONFIRMED CASH RECEIPT EXAMPLES (learned from previous audit runs)\n"
                "A human auditor previously confirmed the following GL entries as cash receipts "
                "for this client. If the current batch contains entries with similar GL descriptions, "
                "fund codes, or amounts, you MUST mark them as Relevant=true:\n"
                + example_lines
            )

        prompt = prompt_template.format(
            sefa_headers=headers_json['SEFA_Headers'],
            gl_headers=headers_json['GL_Headers'],
            sefa_data=sefa_data,
            gl_data=gl_data[batch_start:batch_end],
            cash_receipt_keywords=cash_receipt_keywords,
            target_cfda=target_cfda  # <--- CRITICAL ADDITION
        ) + memory_block

        # logger.info(f"Prompt used is: \n{prompt}")

        # ── Kitaru trace metadata for this batch ──────────────────────────────
        _trace_meta = {
            "fund": str(fund),
            "cfda": target_cfda,
            "batch_start": batch_start,
            "batch_end": batch_end,
            "batch_rows": batch_end - batch_start,
        }
        # ─────────────────────────────────────────────────────────────────────

        if model_type == "ollama":
            response = get_ollama_response(llm, prompt)
        elif model_type == "openai":
            response = get_openai_response(llm, prompt)
        elif model_type == "huggingface":
            response = get_huggingface_response(llm, prompt)
        elif model_type == "gemini":
            response = get_gemini_response(llm, prompt, trace_metadata=_trace_meta)
        else:
            logger.error(f"Unsupported model type in process_fund: {model_type}")
            raise ValueError(f"Unsupported model type: {model_type}")

        json_str = response.split("```json", 1)[-1].strip() if "```json" in response else response.strip()
        end_index = json_str.find('```') if '```' in json_str else len(json_str)
        responses.append(json_str[:end_index].strip())
        logger.info(f"Fund {fund} - Batch {batch_start}-{batch_end - 1}: Response received and parsed.")
        print(f"Raw response: {response}")
        # logger.info(f"The Raw responses are: \n{response}")
        i += batch
    logger.info(f"Fund {fund}: All batches processed. Total responses: {len(responses)}.")
    return responses


log_dir = "./"

# Persistent storage for compliance info
COMPLIANCE_INFO_FILE = os.path.join(log_dir, "compliance_info.json")
COMPLIANCE_DIR = os.path.join(log_dir, "compliance_files")
os.makedirs(COMPLIANCE_DIR, exist_ok=True)

def load_compliance_info():
    """Load compliance info from JSON file if it exists."""
    if os.path.exists(COMPLIANCE_INFO_FILE):
        with open(COMPLIANCE_INFO_FILE, "r") as f:
            return json.load(f)
    return {"year": "", "file_path": ""}

def save_compliance_info(year, file_path):
    """Save compliance info to JSON file."""
    info = {"year": year, "file_path": file_path}
    with open(COMPLIANCE_INFO_FILE, "w") as f:
        json.dump(info, f)
    logger.info(f"Saved compliance info: year={year}, file_path={file_path}")
    print(f"Saved compliance info: year={year}, file_path={file_path}")

def fetch_compliance_report(year):
    """Fetch compliance report from the specified URL."""
    logger.info(f"Fetching compliance report for year: {year}")
    url = f"https://www.fac.gov/assets/compliance/{year}-Compliance-Supplement.pdf"
    file_path = os.path.join(COMPLIANCE_DIR, f"compliance_{year}.pdf")
    if os.path.exists(file_path):
        logger.info(f"Compliance report for {year} already exists at {file_path}")
        print(f"Compliance report for {year} already exists at {file_path}")
        return file_path
    response = requests.get(url)
    if response.status_code == 200:
        with open(file_path, "wb") as file:
            file.write(response.content)
        logger.info(f"Downloaded {year}-Compliance-Supplement.pdf successfully to {file_path}")
        print(f"Downloaded {year}-Compliance-Supplement.pdf successfully to {file_path}")
        return file_path
    else:
        logger.error(f"Failed to fetch compliance report for {year}: HTTP {response.status_code}")
        print(f"Failed to fetch compliance report for {year}: HTTP {response.status_code}")
        return None


# def assess_risk(auditee_name, year1, year2, uploaded_file1, uploaded_file2, sefa_df, auditee_uei=None):
#     if not (uploaded_file1 and uploaded_file2 and sefa_df is not None):
#         print("Risk Assessment failed: Missing required files or SEFA data.")
#         return {"error": "All files must be provided."}
    
#     risk = "Low"  # Default risk, will be set to "High" if issues are found
#     data = {"Question": [], "Prior Audit Period": [], "Two Audit Period Ago": []}
#     result1, result2 = [], []
    
#     try:
#         # Get due date process results
#         print(f"due_date_process returned: {due_date_process(auditee_name, auditee_uei if auditee_uei else None, year1, year2)}")
#         qa1, qa2 = due_date_process(auditee_name, auditee_uei if auditee_uei else None, year1, year2)
#         if isinstance(qa1, dict) and "error" in qa1:
#             return {"error": qa1["error"]}
#         if isinstance(qa2, dict) and "error" in qa2:
#             return {"error": qa2["error"]}
#         # Append due date results, handling None
#         result1.append(qa1 if qa1 is not None else "No data found")
#         result2.append(qa2 if qa2 is not None else "No data found")
#         if qa1 is None or qa2 is None:
#             print("due_date_process returned None values")
#             return {"error": "Failed to validate due dates"}
#         print(f"qa1: {qa1}, qa2: {qa2}")
#         print(f"QA: {QA}")
#         print(f"result1: {result1}, result2: {result2}")
#         data["Question"].append(QA[0])
#         data["Prior Audit Period"].append(result1[0])
#         data["Two Audit Period Ago"].append(result2[0])
        
#         # Set risk to High and return if either qa1 or qa2 is "No" or None
#         if qa1 == "No" or qa2 == "No" or qa1 is None or qa2 is None:
#             risk = "High"
#             print("Risk assessed as High due to due date issues.")
#             print(f"Risk Assessment completed: Risk level = {risk}")
#             return {"risk": risk, "data": pd.DataFrame(data)}
        
#         # Process audit reports
#         ans1 = process(uploaded_file1)
#         ans2 = process(uploaded_file2)
#         result1.extend(ans1)
#         result2.extend(ans2)
        
#         # Process remaining questions, stop at first "No"
#         for i, (res1, res2) in enumerate(zip(result1[1:], result2[1:]), start=1):
#             data["Question"].append(QA[i])
#             data["Prior Audit Period"].append(res1)
#             data["Two Audit Period Ago"].append(res2)
#             if res1 == "No" or res2 == "No":
#                 risk = "High"
#                 print("Risk assessed as High due to audit report issues.")
#                 print(f"Risk Assessment completed: Risk level = {risk}")
#                 return {"risk": risk, "data": pd.DataFrame(data)}
        
#         print(f"Risk Assessment completed: Risk level = {risk}")
#         return {"risk": risk, "data": pd.DataFrame(data)}
    
#     except Exception as e:
#         print(f"Risk Assessment failed: {str(e)}")
#         return {"error": f"Error in risk assessment: {str(e)}"}

def assess_risk(auditee_name, year1, year2, uploaded_file1, uploaded_file2, sefa_df, auditee_uei=None):
    logger.info(f"Starting Risk Assessment for auditee='{auditee_name}', year1={year1}, year2={year2}")
    if not (uploaded_file1 and uploaded_file2 and sefa_df is not None):
        logger.error("Risk Assessment failed: Missing required files or SEFA data.")
        print("Risk Assessment failed: Missing required files or SEFA data.")
        return {"error": "All files must be provided."}
    
    risk = "Low"
    data = {"Question": [], "Prior Audit Period": [], "Two Audit Period Ago": []}
    result1, result2 = [], []
    
    try:
        # Bug 1 fixed: single call
        qa1, qa2 = due_date_process(auditee_name, auditee_uei or None, str(year1), str(year2))
        logger.info(f"due_date_process returned: qa1={qa1}, qa2={qa2}")
        print(f"due_date_process returned: qa1={qa1}, qa2={qa2}")

        # Bug 2 fixed: consistent None handling — treat None as missing data, not a hard error
        result1.append(qa1 if qa1 is not None else "No data found")
        result2.append(qa2 if qa2 is not None else "No data found")

        data["Question"].append(QA[0])
        data["Prior Audit Period"].append(result1[0])
        data["Two Audit Period Ago"].append(result2[0])
        
        # Bug 3 fixed: clean condition, no redundant None check
        if qa1 != "Yes" or qa2 != "Yes":
            risk = "High"
            logger.warning(f"Risk assessed as High due to due date issues. qa1={qa1}, qa2={qa2}")
            print("Risk assessed as High due to due date issues.")
            return {"risk": risk, "data": pd.DataFrame(data)}
        
        # Process audit reports
        ans1 = process(uploaded_file1)
        ans2 = process(uploaded_file2)
        result1.extend(ans1)
        result2.extend(ans2)
        
        for i, (res1, res2) in enumerate(zip(result1[1:], result2[1:]), start=1):
            data["Question"].append(QA[i])
            data["Prior Audit Period"].append(res1)
            data["Two Audit Period Ago"].append(res2)
            if res1 == "No" or res2 == "No":
                risk = "High"
                logger.warning(f"Risk assessed as High at question index {i}: res1={res1}, res2={res2}")
                print("Risk assessed as High due to audit report issues.")
                return {"risk": risk, "data": pd.DataFrame(data)}
        
        logger.info(f"Risk Assessment completed: Risk level = {risk}")
        print(f"Risk Assessment completed: Risk level = {risk}")
        return {"risk": risk, "data": pd.DataFrame(data)}
    
    except Exception as e:
        logger.error(f"Risk Assessment failed with exception: {str(e)}")
        print(f"Risk Assessment failed: {str(e)}")
        return {"error": f"Error in risk assessment: {str(e)}"}

def type_a_b(sefa_df, uploaded_file1, uploaded_file2, compliance_year, compliance_file, risk, results):
    try:
        df, total_federal_exp = process_df(sefa_df)
        aln_list = df['CFDA'].tolist()
        amount = amount_to_be_tested(risk, total_federal_exp)
        logger.info(f"Total federal expenditures: {total_federal_exp}, Amount to be tested: {amount}")
        compliance_year = compliance_year
        try:
            tb1, cfda_name, collection_pdf1 = get_compliance_db(compliance_file, compliance_year)
            if isinstance(tb1, pd.DataFrame):
                print(f"Columns in tb1: {tb1.columns.tolist()}")
                logger.info(f"Compliance database loaded successfully with columns: {tb1.columns.tolist()}")
            else:
                print(f"tb1 is not a DataFrame, type: {type(tb1)}")
                logger.info(f"Compliance database loaded but tb1 is not a DataFrame, type: {type(tb1)}")
            if isinstance(collection_pdf1, pd.DataFrame):
                print(f"Columns in collection_pdf1: {collection_pdf1.columns.tolist()}")
                logger.info(f"Compliance database loaded successfully with columns: {collection_pdf1.columns.tolist()}")
            else:
                print(f"collection_pdf1 is not a DataFrame, type: {type(collection_pdf1)}")
                logger.info(f"Compliance database loaded but collection_pdf1 is not a DataFrame, type: {type(collection_pdf1)}")
        except Exception as e:
            print(f"Error in get_compliance_db: {str(e)}")
            logger.error(f"Error loading compliance database: {str(e)}")
            tb1, cfda_name, collection_pdf1 = None, None, None
            print("Failed to process compliance database. Proceeding with empty high-risk ALN list.")
            logger.error("Failed to process compliance database. Proceeding with empty high-risk ALN list.")
        try:
            high_risk_aln = get_high_riskALN(tb1) if not tb1.empty else []
        except Exception as e:
            logger.error(f"Error in get_high_riskALN: {str(e)}. Using empty list.")
            print(f"Error in get_high_riskALN: {str(e)}")
            high_risk_aln = []
            print(f"Could not retrieve high-risk ALNs: {str(e)}. Using empty list.")
        threshold = threshold_for_type(total_federal_exp)
        df['Type A or B'] = df.apply(lambda row: identify_typeA_typeB(row['EXPENDITURES'], threshold), axis=1)
        sefa_major_type = df.copy()
        print(f"sefa_major_type initial rows: {sefa_major_type.head().to_string()}")
        sefa_major_type['Type B above $187,500'] = np.where(
            (sefa_major_type['Type A or B'] == 'B') & (sefa_major_type['EXPENDITURES'] > 187500),
            'Yes',
            np.where(sefa_major_type['Type A or B'] == 'B', 'No', '')
        )

        # --- Clean and split cfda_name ---
        cfda_name["Title"] = cfda_name["Title"].str.replace("\n", " ", regex=False)

        def split_cfda_name(text):
            text = text.strip()
            pattern = r'^((\d{2,3}(?:\.\d{3})?)-(.+?))\s+4-\d{2,3}(?:\.\d{3})?$'
            match = re.match(pattern, text)
            if match:
                return pd.Series([match.group(2), match.group(3).strip()])
            simple_pattern = r'^(\d{2,3})\s(.+)$'
            simple_match = re.match(simple_pattern, text)
            if simple_match:
                return pd.Series([simple_match.group(1), simple_match.group(2).strip()])
            return pd.Series([None, None])

        cfda_name[['CFDA', 'Name']] = cfda_name['Title'].apply(split_cfda_name)
        cfda_name = cfda_name[['CFDA', 'Name']]

        # --- Prepare for merge ---
        sefa_major_type["CFDA_str"] = sefa_major_type["CFDA"].astype(str)
        cfda_name["CFDA_str"] = cfda_name["CFDA"].astype(str)

        # Merge to ensure all float CFDAs get their Name
        sefa_major_type = sefa_major_type.merge(
            cfda_name[["CFDA_str", "Name"]],
            on="CFDA_str",
            how="left"
        )

        # --- Insert integer rows only once ---
        seen_integers = set()
        new_rows = []

        for idx, row in sefa_major_type.iterrows():
            try:
                cfda_float = float(row["CFDA_str"])
                cfda_int = str(int(cfda_float))
                if cfda_int not in seen_integers:
                    seen_integers.add(cfda_int)
                    match = cfda_name[cfda_name["CFDA_str"] == cfda_int]
                    name_val = match.iloc[0]["Name"] if not match.empty else None
                    new_rows.append({
                        "CFDA_str": cfda_int,
                        "Name": name_val,
                        "EXPENDITURES": None,
                        "Type A or B": None,
                        "Type B above $187,500": None
                    })
            except ValueError:
                pass

            new_rows.append(row.to_dict())

        # --- Finalize ---
        sefa_major_type = pd.DataFrame(new_rows)
        # Remove old CFDA column if it exists
        sefa_major_type = sefa_major_type.drop(columns=["CFDA_str"], errors="ignore")
        # sefa_major_type = sefa_major_type.rename(columns={"CFDA_str": "CFDA"})
        cols = ["CFDA"] + [c for c in sefa_major_type.columns if c != "CFDA"]
        sefa_major_type = sefa_major_type[cols]
        # sefa_major_type.to_csv('sefa_major_type.csv', index=False)
        logger.info("sefa_major_type saved to CSV. Proceeding to compute Type A/B programs.")
        print(f"sefa_major_type.to_string(): {sefa_major_type.to_string()}")

        typeA = typeA_list(df)
        typeB = typeB_list(df)
        newB = typeB.copy()
        newB.rename(columns={'CFDA': 'ALN', 'EXPENDITURES': 'Expenditures'}, inplace=True)
        newB.drop(columns=['Type A or B'], inplace=True)
        newB.to_csv('typeB.csv', index=False)
        typeA_list_program = typeA['CFDA'].astype(str).tolist()
        sefa_major = results.get("sefa_major", pd.DataFrame())
        sefa_major_programs = sefa_major['CFDA'].astype(str).tolist() if 'CFDA' in sefa_major.columns else []
        audited_programs1 = major_programs(uploaded_file1)
        audited_programs2 = major_programs(uploaded_file2)
        low_risk_typeA = []
        high_risk_A_from_report = create_llm_high_risk(uploaded_file1, typeA_list_program)
        for program in typeA_list_program:
            programs_to_check = program.split("/") if "/" in program else [program]
            if (any(p in audited_programs1 or p in audited_programs2 for p in programs_to_check) and
                    program not in high_risk_aln and
                    program not in high_risk_A_from_report and
                    program in sefa_major_programs):
                low_risk_typeA.append(program)
        low_risk_typeA_df = typeA[typeA['CFDA'].astype(str).isin(low_risk_typeA)]
        low_risk_typeA_df.rename(columns={'CFDA': 'ALN', 'EXPENDITURES': 'Expenditures'}, inplace=True)
        low_risk_typeA_df.drop(columns=['Type A or B'], inplace=True)
        low_risk_typeA_df.to_csv('low_risk_typeA.csv', index=False)
        high_risk_typeB_df = func(threshold, tb1, 'low_risk_typeA.csv', 'typeB.csv', amount)
        high_risk_typeB = [] if high_risk_typeB_df is None else high_risk_typeB_df['program_name'].tolist()
        final_df = df.copy()
        final_df['Risk'] = final_df.apply(
            lambda row: 'Low Risk Type A' if (row['Type A or B'] == 'A' and str(row['CFDA']) in low_risk_typeA) else
                        'High Risk Type A' if (row['Type A or B'] == 'A') else
                        'High Risk Type B' if (row['Type A or B'] == 'B' and row['CFDA'] in high_risk_typeB) else '',
            axis=1
        )
        tested_df = final_df.copy()
        risk_priority = {"High Risk Type A": 1, "High Risk Type B": 2}
        tested_df["Priority"] = tested_df["Risk"].map(risk_priority)
        tested_df = tested_df.sort_values(by=["Priority", "EXPENDITURES"], ascending=[True, False]).drop(columns=["Priority"])
        selected_rows = []
        current_sum = 0
        for _, row in tested_df.iterrows():
            if current_sum >= amount and (row["Risk"] != "High Risk Type A" and row["Risk"] != "High Risk Type B"):
                break
            current_sum += int(row["EXPENDITURES"])
            selected_rows.append(row)
        selected_df = pd.DataFrame(selected_rows)
        selected_df = selected_df.rename(columns={'CFDA': 'ALN'})
        total_expenditures = selected_df['EXPENDITURES'].sum()
        minimum_amount = amount
        summary_row1 = pd.DataFrame({
            'ALN': ['Total federal expenditures being tested'],
            'EXPENDITURES': [total_expenditures],
            'Type A or B': [''],
            'Risk': ['']
        })
        summary_row2 = pd.DataFrame({
            'ALN': ['Minimum amount of federal expenditures that need to be tested'],
            'EXPENDITURES': [minimum_amount],
            'Type A or B': [''],
            'Risk': ['']
        })
        empty_row = pd.DataFrame({
            'ALN': [''],
            'EXPENDITURES': [''],
            'Type A or B': [''],
            'Risk': ['']
        })
        programs_to_be_tested_df = pd.concat([selected_df, empty_row, summary_row1, summary_row2], ignore_index=True)
        # df.to_excel('output.xlsx', index=False)
        logger.info(f"type_a_b completed. Total federal expenditures: {total_federal_exp}, Amount tested: {current_sum}.")
        return {
            "total_federal_expenditures": total_federal_exp,
            "amount_to_be_tested": amount,
            "high_risk_aln_from_compliance_reports": high_risk_aln,
            "low_risk_typeA_df": low_risk_typeA_df,
            "high_risk_typeB_df": high_risk_typeB_df,
            "final_risk_assessment_df": final_df,
            "programs_to_be_tested_df": programs_to_be_tested_df,
            "total_expenditures_being_tested": current_sum,
            "sefa_major_df": sefa_major_type
        }
    except Exception as e:
        logger.error(f"Error in type_a_b: {str(e)}")
        print(f"Error processing SEFA DataFrame: {str(e)}")
        print(f"Error in type_a_b: {str(e)}")
        return {"error": f"Error processing the SEFA DataFrame: {str(e)}"}

# Helper function to format values for Excel
def to_excel_value(value, column_name=None):
    if column_name in ['FUND_CODE', 'GL_CODE', 'Map_No']:
        try:
            # Remove commas, decimals, and convert to int, then to str
            value_str = str(value).replace(',', '').strip()
            if '.' in value_str:
                value_str = value_str.split('.')[0]
            return str(int(float(value_str)))
        except Exception:
            return str(value).strip()
    if isinstance(value, list):
        return " - ".join(str(v) for v in value if v)
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, str):
        value = value.strip()
        if not value:
            return ""
        if any(sep in value for sep in [',', '-', 'to']) and not value.startswith('$'):
            return value
        if '$' in value or '(' in value or '%' in value or ',' in value:
            try:
                parsed = float(value.replace('$', '').replace(',', '').replace('%', '').replace('(', '-').replace(')', ''))
                return parsed
            except Exception:
                return value
        return value
    return str(value) if value is not None else ""
# Helper function to apply number formatting to Excel sheet
def apply_number_formatting(sheet):
    for row in sheet.iter_rows(min_row=1, max_row=sheet.max_row, min_col=1, max_col=sheet.max_column):
        for cell in row:
            if isinstance(cell.value, (int, float)) and cell.value is not None:
                cell.number_format = '#,##0.00'

def extract_json_from_response(response):
    json_objects = []
    logger.info("Extracting JSON from model response.")
    print(f"Raw response received: {response}")
    cleaned_response = response.strip()
    if "```json" in cleaned_response:
        cleaned_response = cleaned_response.split("```json", 1)[-1].rsplit("```", 1)[0].strip()
    elif "```" in cleaned_response:
        cleaned_response = cleaned_response.split("```", 1)[-1].rsplit("```", 1)[0].strip()
    try:
        json_data = json.loads(cleaned_response)
        json_objects.extend(json_data if isinstance(json_data, list) else [json_data])
        logger.info(f"Successfully parsed JSON from response. Objects extracted: {len(json_objects)}.")
    except json.JSONDecodeError as e:
        logger.warning(f"Failed to parse full response as JSON: {e}. Attempting regex fallback.")
        print(f"Failed to parse full response as JSON: {e}")
        json_strs = re.findall(r'\{(?:[^{}]|\{[^{}]*\})*\}', cleaned_response, re.DOTALL)
        for json_str in json_strs:
            try:
                json_objects.append(json.loads(json_str))
            except json.JSONDecodeError as e:
                logger.error(f"Error decoding individual JSON object: {e} - Raw string snippet: {json_str[:100]}")
                print(f"Error decoding individual JSON object: {e} - Raw string: {json_str}")
    return json_objects

def generate_sefa_excel_output(
    sefa_analysis_df,
    tb_expenses_df,
    pytb_df,
    cash_df=None,
    sefa_pbc_df=None,
    tb_original_df=None,   # NEW PARAM
    auditee_name="SEFA Analysis",
    processing_time=None
):
    """
    Generate a multi-sheet Excel file with formatting similar to the investment tool, but for SEFA app data.
    Sheet names: 'SEFA ANALYSIS', 'TB EXPENSES', 'PYTB', 'CASH RECEIPT', 'SEFA-PBC'
    """
    wb = Workbook()
    header_font = Font(bold=True)
    header_fill = PatternFill(start_color="D3D3D3", end_color="D3D3D3", fill_type="solid")
    client_fill = PatternFill(start_color="C0C0C0", end_color="C0C0C0", fill_type="solid")
    row_fill_even = PatternFill(start_color="F8F9F9", end_color="F8F9F9", fill_type="solid")
    row_fill_odd = PatternFill(start_color="FFFFFF", end_color="FFFFFF", fill_type="solid")

    # Helper to add a header
    def add_header(sheet, auditee_name, row):
        sheet.append(["Auditee Name:", auditee_name])
        sheet.cell(row=row, column=1).font = header_font
        sheet.cell(row=row, column=1).fill = client_fill
        row += 1
        sheet.append([])
        return row + 1

    # # SEFA ANALYSIS
    # sefa_sheet = wb.active
    # sefa_sheet.title = "SEFA ANALYSIS"
    # row = 1
    # row = add_header(sefa_sheet, auditee_name, row)
    # if sefa_analysis_df is not None and not sefa_analysis_df.empty:
    #     headers = list(sefa_analysis_df.columns)
    #     for col_idx, header in enumerate(headers, 1):
    #         cell = sefa_sheet.cell(row=row, column=col_idx, value=header)
    #         cell.font = header_font
    #         cell.fill = header_fill
    #     row += 1
    #     for i, data_row in sefa_analysis_df.iterrows():
    #         for col_idx, header in enumerate(headers, 1):
    #             value = to_excel_value(data_row[header], header)  # Pass column name
    #             cell = sefa_sheet.cell(row=row, column=col_idx, value=value)
    #             if row % 2 == 0:
    #                 cell.fill = row_fill_even
    #             else:
    #                 cell.fill = row_fill_odd
    #             # Apply integer format for specific columns
    #             if header in ['FUND_CODE', 'GL_CODE', 'Map_No']:
    #                 cell.number_format = '0'
    #         row += 1
    #     apply_number_formatting(sefa_sheet)
    #     for col in sefa_sheet.columns:
    #         max_length = max(len(str(cell.value or '')) for cell in col)
    #         sefa_sheet.column_dimensions[col[0].column_letter].width = min(max_length + 2, 60)
    # print("SEFA ANALYSIS sheet created.")

    # SEFA ANALYSIS
    sefa_sheet = wb.active
    sefa_sheet.title = "SEFA ANALYSIS"
    row = 1
    row = add_header(sefa_sheet, auditee_name, row)

    # if sefa_analysis_df is not None and not sefa_analysis_df.empty:
    #     headers = list(sefa_analysis_df.columns)
    #     headers.extend(["GR/(DR)"])  # add 2 new columns

    #     # Write headers
    #     for col_idx, header in enumerate(headers, 1):
    #         cell = sefa_sheet.cell(row=row, column=col_idx, value=header)
    #         cell.font = header_font
    #         cell.fill = header_fill
    #     row += 1

    #     # Write data rows
    #     for _, data_row in sefa_analysis_df.iterrows():
    #         for col_idx, header in enumerate(headers, 1):
    #             if header == "GR/(DR)":
    #                 try:
    #                     bb = float(data_row.get("BEGINNING_BALANCE", 0) or 0)
    #                     exp = float(data_row.get("TB_Balance", 0) or 0)
    #                     cr = float(data_row.get("Cash_Receipt", 0) or 0)
    #                     value = bb + exp - cr
    #                 except Exception:
    #                     value = None

    #             else:
    #                 value = to_excel_value(data_row[header], header)

    #             cell = sefa_sheet.cell(row=row, column=col_idx, value=value)
    #             if row % 2 == 0:
    #                 cell.fill = row_fill_even
    #             else:
    #                 cell.fill = row_fill_odd

    #             # Apply integer format for FUND_CODE, GL_CODE, Map_No
    #             if header in ['FUND_CODE', 'GL_CODE', 'Map_No']:
    #                 cell.number_format = '0'

    #         row += 1

    #     apply_number_formatting(sefa_sheet)

    #     # Auto column width
    #     for col in sefa_sheet.columns:
    #         max_length = max(len(str(cell.value or '')) for cell in col)
    #         sefa_sheet.column_dimensions[col[0].column_letter].width = min(max_length + 2, 60)

    # print("SEFA ANALYSIS sheet created.")

    if sefa_analysis_df is not None and not sefa_analysis_df.empty:
        headers = list(sefa_analysis_df.columns)
        headers.extend(["GR/(DR)", "GR/(DR) Variance"])  # add 2 new columns

        # Write headers
        for col_idx, header in enumerate(headers, 1):
            cell = sefa_sheet.cell(row=row, column=col_idx, value=header)
            cell.font = header_font
            cell.fill = header_fill
        row += 1

        # Write data rows
        for _, data_row in sefa_analysis_df.iterrows():
            calculated_grdr = None

            for col_idx, header in enumerate(headers, 1):
                if header == "GR/(DR)":
                    try:
                        bb = float(data_row.get("BEGINNING_BALANCE", 0) or 0)
                        exp = float(data_row.get("TB_Balance", 0) or 0)
                        cr = float(data_row.get("Cash_Receipt", 0) or 0)
                        calculated_grdr = bb + exp - cr
                        value = calculated_grdr
                    except Exception:
                        calculated_grdr = None
                        value = None

                elif header == "GR/(DR) Variance":
                    try:
                        grdr_tb = float(data_row.get("GR/(DR) as TB", 0) or 0)
                        value = (calculated_grdr or 0) - grdr_tb
                    except Exception:
                        value = None

                else:
                    value = to_excel_value(data_row[header], header)

                cell = sefa_sheet.cell(row=row, column=col_idx, value=value)
                if row % 2 == 0:
                    cell.fill = row_fill_even
                else:
                    cell.fill = row_fill_odd

                # Apply integer format for FUND_CODE, GL_CODE, Map_No
                if header in ['FUND_CODE', 'GL_CODE', 'Map_No']:
                    cell.number_format = '0'

            row += 1

        apply_number_formatting(sefa_sheet)

        # Auto column width
        for col in sefa_sheet.columns:
            max_length = max(len(str(cell.value or '')) for cell in col)
            sefa_sheet.column_dimensions[col[0].column_letter].width = min(max_length + 2, 60)

    print("SEFA ANALYSIS sheet created.")
    logger.info("SEFA ANALYSIS sheet created.")

    # ORIGINAL TB
    if tb_original_df is not None and not tb_original_df.empty:
        original_tb_sheet = wb.create_sheet("ORIGINAL TB")
        row = 1
        row = add_header(original_tb_sheet, auditee_name, row)

        headers = list(tb_original_df.columns)
        for col_idx, header in enumerate(headers, 1):
            cell = original_tb_sheet.cell(row=row, column=col_idx, value=header)
            cell.font = header_font
            cell.fill = header_fill
        row += 1

        for i, data_row in tb_original_df.iterrows():
            for col_idx, header in enumerate(headers, 1):
                value = to_excel_value(data_row[header], header)
                if header in ['FUND_CODE', 'GL_CODE', 'Map_No']:
                    cell = original_tb_sheet.cell(row=row, column=col_idx, value=str(value))
                else:
                    cell = original_tb_sheet.cell(row=row, column=col_idx, value=value)

                if row % 2 == 0:
                    cell.fill = row_fill_even
                else:
                    cell.fill = row_fill_odd
            row += 1

        apply_number_formatting(original_tb_sheet)

        # Auto column width
        for col in original_tb_sheet.columns:
            max_length = max(len(str(cell.value or '')) for cell in col)
            original_tb_sheet.column_dimensions[col[0].column_letter].width = min(max_length + 2, 60)

        print("ORIGINAL TB sheet created.")
        logger.info("ORIGINAL TB sheet created.")
    # TB EXPENSES
    tb_sheet = wb.create_sheet("TB EXPENSES")
    row = 1
    row = add_header(tb_sheet, auditee_name, row)
    if tb_expenses_df is not None and not tb_expenses_df.empty:
        headers = list(tb_expenses_df.columns)
        for col_idx, header in enumerate(headers, 1):
            cell = tb_sheet.cell(row=row, column=col_idx, value=header)
            cell.font = header_font
            cell.fill = header_fill
        row += 1
        for i, data_row in tb_expenses_df.iterrows():
            for col_idx, header in enumerate(headers, 1):
                value = to_excel_value(data_row[header], header)
                # For FUND_CODE, GL_CODE, Map_No: write as string to avoid Excel formatting
                if header in ['FUND_CODE', 'GL_CODE', 'Map_No']:
                    cell = tb_sheet.cell(row=row, column=col_idx, value=str(value))
                else:
                    cell = tb_sheet.cell(row=row, column=col_idx, value=value)
                if row % 2 == 0:
                    cell.fill = row_fill_even
                else:
                    cell.fill = row_fill_odd
            row += 1
        apply_number_formatting(tb_sheet)
        for col in tb_sheet.columns:
            max_length = max(len(str(cell.value or '')) for cell in col)
            tb_sheet.column_dimensions[col[0].column_letter].width = min(max_length + 2, 60)
    print("TB EXPENSES sheet created.")
    logger.info("TB EXPENSES sheet created.")
    # PYTB
    pytb_sheet = wb.create_sheet("PYTB")
    row = 1
    row = add_header(pytb_sheet, auditee_name, row)
    if pytb_df is not None and not pytb_df.empty:
        headers = list(pytb_df.columns)
        for col_idx, header in enumerate(headers, 1):
            cell = pytb_sheet.cell(row=row, column=col_idx, value=header)
            cell.font = header_font
            cell.fill = header_fill
        row += 1
        for i, data_row in pytb_df.iterrows():
            for col_idx, header in enumerate(headers, 1):
                value = to_excel_value(data_row[header], header)
                if header in ['FUND_CODE', 'GL_CODE', 'Map_No']:
                    cell = pytb_sheet.cell(row=row, column=col_idx, value=str(value))
                else:
                    cell = pytb_sheet.cell(row=row, column=col_idx, value=value)
                if row % 2 == 0:
                    cell.fill = row_fill_even
                else:
                    cell.fill = row_fill_odd
            row += 1
        apply_number_formatting(pytb_sheet)
        for col in pytb_sheet.columns:
            max_length = max(len(str(cell.value or '')) for cell in col)
            pytb_sheet.column_dimensions[col[0].column_letter].width = min(max_length + 2, 60)
    print("PYTB sheet created.")
    logger.info("PYTB sheet created.")
    # CASH RECEIPT (optional)
    if cash_df is not None and not cash_df.empty:
        cash_sheet = wb.create_sheet("CASH RECEIPT")
        row = 1
        row = add_header(cash_sheet, auditee_name, row)
        headers = list(cash_df.columns)
        for col_idx, header in enumerate(headers, 1):
            cell = cash_sheet.cell(row=row, column=col_idx, value=header)
            cell.font = header_font
            cell.fill = header_fill
        row += 1
        for i, data_row in cash_df.iterrows():
            for col_idx, header in enumerate(headers, 1):
                value = to_excel_value(data_row[header])
                cell = cash_sheet.cell(row=row, column=col_idx, value=value)
                if row % 2 == 0:
                    cell.fill = row_fill_even
                else:
                    cell.fill = row_fill_odd
            row += 1
        apply_number_formatting(cash_sheet)
        for col in cash_sheet.columns:
            max_length = max(len(str(cell.value or '')) for cell in col)
            cash_sheet.column_dimensions[col[0].column_letter].width = min(max_length + 2, 60)
    print("CASH RECEIPT sheet created.")
    logger.info("CASH RECEIPT sheet created.")
    # SEFA-PBC (optional)
    if sefa_pbc_df is not None and not sefa_pbc_df.empty:
        pbc_sheet = wb.create_sheet("SEFA-PBC")
        row = 1
        row = add_header(pbc_sheet, auditee_name, row)
        headers = list(sefa_pbc_df.columns)
        for col_idx, header in enumerate(headers, 1):
            cell = pbc_sheet.cell(row=row, column=col_idx, value=header)
            cell.font = header_font
            cell.fill = header_fill
        row += 1
        for i, data_row in sefa_pbc_df.iterrows():
            for col_idx, header in enumerate(headers, 1):
                value = to_excel_value(data_row[header])
                cell = pbc_sheet.cell(row=row, column=col_idx, value=value)
                if row % 2 == 0:
                    cell.fill = row_fill_even
                else:
                    cell.fill = row_fill_odd
            row += 1
        apply_number_formatting(pbc_sheet)
        for col in pbc_sheet.columns:
            max_length = max(len(str(cell.value or '')) for cell in col)
            pbc_sheet.column_dimensions[col[0].column_letter].width = min(max_length + 2, 60)
    print("SEFA-PBC sheet created.")
    logger.info("SEFA-PBC sheet created.")
    logger.info("Excel workbook generation complete. Returning buffer.")
    # Optionally add processing time
    if processing_time is not None:
        sefa_sheet.append(["Total Time Taken to Analyze Results:", f"{processing_time:.2f} seconds"])
        sefa_sheet.cell(row=sefa_sheet.max_row, column=1).font = header_font

    excel_buffer = BytesIO()
    wb.save(excel_buffer)
    excel_buffer.seek(0)
    return excel_buffer

def generate_major_combined_excel(
    risk_df,
    risk_level,
    sefa_major,
    major_results,
    auditee_name="SEFA Analysis"
):
    def write_section(title, df):
        nonlocal row
        ws.cell(row=row, column=1, value=title)
        ws.cell(row=row, column=1).font = header_font
        row += 1

        if df is not None and not df.empty:
            for col_idx, header in enumerate(df.columns, 1):
                cell = ws.cell(row=row, column=col_idx, value=header)
                cell.font = header_font
                cell.fill = header_fill
            row += 1

            for _, data_row in df.iterrows():
                for col_idx, header in enumerate(df.columns, 1):
                    cell = ws.cell(row=row, column=col_idx, value=data_row[header])

                    # Apply international number format for EXPENDITURES column
                    if header.lower() in ["expenditures", "expenditure"] and pd.notnull(data_row[header]):
                        cell.number_format = '#,##0.00'  # Comma for thousands, 2 decimal places

                row += 1
        else:
            ws.cell(row=row, column=1, value="No data available.")
            row += 1

        row += 1


    wb = Workbook()
    ws = wb.active
    ws.title = "Risk & Major Programs"

    header_font = Font(bold=True)
    section_fill = PatternFill(start_color="C0C0C0", end_color="C0C0C0", fill_type="solid")
    header_fill = PatternFill(start_color="D3D3D3", end_color="D3D3D3", fill_type="solid")

    row = 1
    # Auditee Name
    ws.cell(row=row, column=1, value="Auditee Name:")
    ws.cell(row=row, column=2, value=auditee_name)
    ws.cell(row=row, column=1).font = header_font
    ws.cell(row=row, column=1).fill = section_fill
    row += 3

    write_section("SEFA Major Programs (Input)", sefa_major)
    # --- Risk Assessment Section ---
    ws.cell(row=row, column=1, value="Risk Assessment")
    ws.cell(row=row, column=1).font = header_font
    ws.cell(row=row, column=1).fill = section_fill
    row += 2

    ws.cell(row=row, column=1, value="Risk Level")
    ws.cell(row=row, column=2, value=risk_level)
    ws.cell(row=row, column=1).font = header_font
    row += 1

    if risk_df is not None and not risk_df.empty:
        # Write headers
        for col_idx, header in enumerate(risk_df.columns, 1):
            cell = ws.cell(row=row, column=col_idx, value=header)
            cell.font = header_font
            cell.fill = header_fill
        row += 1
        # Write data
        for _, data_row in risk_df.iterrows():
            for col_idx, header in enumerate(risk_df.columns, 1):
                ws.cell(row=row, column=col_idx, value=data_row[header])
            row += 1
    else:
        ws.cell(row=row, column=1, value="No Risk Assessment data available.")
        row += 2

    row += 3

    # --- Major Programs Section ---
    ws.cell(row=row, column=1, value="Major Programs Analysis")
    ws.cell(row=row, column=1).font = header_font
    ws.cell(row=row, column=1).fill = section_fill
    row += 2

    

    write_section("Low Risk Type A Programs", major_results.get("low_risk_typeA_df"))
    write_section("High Risk Type B Programs", major_results.get("high_risk_typeB_df"))
    write_section("Final Risk Assessment", major_results.get("final_risk_assessment_df"))
    write_section("Programs to be Tested", major_results.get("programs_to_be_tested_df"))

    # Optionally: Add summary values
    ws.cell(row=row, column=1, value="Total Federal Expenditures")
    cell = ws.cell(row=row, column=2, value=major_results.get("total_federal_expenditures", ""))
    if isinstance(cell.value, (int, float)):
        cell.number_format = '#,##0.00'
    row += 1

    ws.cell(row=row, column=1, value="Amount to be Tested")
    cell = ws.cell(row=row, column=2, value=major_results.get("amount_to_be_tested", ""))
    if isinstance(cell.value, (int, float)):
        cell.number_format = '#,##0.00'
    row += 1

    # Adjust column widths
    for col in ws.columns:
        max_length = max(len(str(cell.value or "")) for cell in col)
        ws.column_dimensions[col[0].column_letter].width = min(max_length + 2, 60)

    excel_buffer = BytesIO()
    wb.save(excel_buffer)
    excel_buffer.seek(0)
    return excel_buffer

def save_status(status_path, status):
    """Helper to save status to JSON file."""
    with open(status_path, 'w') as f:
        json.dump(status, f, indent=4)


def process_all_data(meta_path, card_id, year, sefa_df, tb_df, bb_df, gl_df, report1_file, report2_file, year1, year2, auditee_name, auditee_uei=None, compliance_year=None):
    status_path = os.path.join(meta_path, 'status.json')
    
    # Load existing status or create a new one
    if os.path.exists(status_path):
        with open(status_path, 'r') as f:
            try:
                status = json.load(f)
            except json.JSONDecodeError:
                status = {}
    else:
        status = {}
    status = {
        "Step-1: Expense Variation": "Pending",
        "Step-2: Beginning Balance": "Pending",
        "Step-3: Cash Receipt": "Pending",
        "Step-4: Risk Assessment": "Pending",
        "Step-5: Major Programs": "Pending"
    }

    logger = logging.getLogger("SEFAAudit")
    logger.info(f"process_all_data started: card_id={card_id}, year={year}, auditee='{auditee_name}'")
    sefa_processor = SEFAProcessor()
    model_type = "ollama"
    logger.info(f"model_type: {model_type}")
    print(f"model_type: {model_type}")

    results = {
        "Expense Variation": None,
        "Beginning Balance": None,
        "GR/(DR)": None,
        "Cash Receipt": None,
        "Risk Assessment": None,
        "Major Programs": None,
        "sefa_major": None
    }

    logger.info(f"Processing DataFrames: SEFA={sefa_df.shape}, TB={tb_df.shape}, BB={bb_df.shape}, GL={gl_df.shape}")
    print(f"Processing DataFrames: SEFA={sefa_df.shape}, TB={tb_df.shape}, BB={bb_df.shape}, GL={gl_df.shape}")

    # Filter SEFA DataFrame
    if 'Exception' in sefa_df.columns:
        sefa_df_processed = sefa_df[sefa_df['Exception'] == False].copy()
        if sefa_df_processed.empty:
            logger.warning("All SEFA CFDA codes are exceptions. Skipping processing.")
            warnings.warn("All SEFA CFDA codes are marked as exceptions. No data to process.")
            status["Expense Variation"] = "Skipped - all SEFA CFDA codes are exceptions"
            save_status(status_path, status)
            return results
    else:
        sefa_df_processed = sefa_df.copy()
        logger.warning("Exception column not found in SEFA DataFrame. Proceeding without filtering exceptions.")

    sefa_df_processed = sefa_df_processed[
        (sefa_df_processed['CFDA'].str.strip() != '') &
        (sefa_df_processed['CFDA'].str.lower() != 'NaN') &
        (sefa_df_processed['FUND_CODE'].str.strip() != '') &
        (sefa_df_processed['FUND_CODE'].str.lower() != 'NaN')
    ]
    sefa_df_processed['Normalized_Fund'] = sefa_df_processed['FUND_CODE'].apply(lambda x: normalize_sefa_fund_codes(x))

    # Expense Variation
    try:
        expense_var, sefa_major = sefa_processor.calculate_expense_variance(sefa=sefa_df_processed, tb=tb_df)
        results["Expense Variation"] = {"expense_var": expense_var}
        results["sefa_major"] = sefa_major
        status["Step-1: Expense Variation"] = "Completed"
        logger.info("Step-1: Expense Variation completed successfully.")
        print("Expense Variation processed successfully:", expense_var.head())
    except Exception as e:
        print(f"Error in Expense Variation: {str(e)}")
        logger.error(f"Error in Expense Variation: {str(e)}")
        status["Step-1: Expense Variation"] = f"Failed - {str(e)}"
    save_status(status_path, status)

    # Beginning Balance
    try:
        results["Beginning Balance"] = sefa_processor.calculate_beginning_balance(sefa=sefa_df_processed, bb=bb_df)
        logger.info("Step-2: Beginning Balance processed successfully.")
        status["Step-2: Beginning Balance"] = "Completed"
        print("Beginning Balance processed successfully:", results["Beginning Balance"].head())
    except Exception as e:
        logger.error(f"Error in Beginning Balance: {str(e)}")
        warnings.warn(f"Error in Beginning Balance: {str(e)}")
        status["Step-2: Beginning Balance"] = f"Failed - {str(e)}"
    save_status(status_path, status)

    # GR/(DR) Calculation
    try:
        # sefa_df_processed = sefa_processor.calculate_gr_dr_tb(sefa=sefa_df_processed, tb=tb_df)
        # tb_df.to_csv("tb_df.csv", index=False)
        results["GR/(DR)"] = sefa_processor.calculate_gr_dr_tb(sefa=sefa_df_processed, tb=tb_df)
        # print(tb_df['FUND_CODE'].type)
        logger.info("Step-GR/(DR): GR/(DR) calculation completed successfully.")
        print("GR/(DR) calculation results:", results["GR/(DR)"].head())
        print("GR/(DR) calculation completed successfully.")
        
    except Exception as e:
        logger.error(f"Error in GR/(DR) calculation: {str(e)}")
        warnings.warn(f"Error in GR/(DR) calculation: {str(e)}")

    # Cash Receipt
    try:
        start_time = time.time()
        sefa_df_copy = sefa_df_processed.copy()
        sefa_df_copy['Normalized_Fund'] = sefa_df_copy['FUND_CODE'].apply(normalize_fund_codes)
        sefa_df_copy = sefa_df_copy[['Normalized_Fund', 'CFDA']]

        print(f"TB DataFrame before processing: {tb_df.head()}")
        print(f"GL DataFrame before processing: {gl_df.head()}")

        def to_int_safe(value):
            try:
                float_val = float(value)
                if float_val.is_integer():
                    return int(float_val)
                return str(value).strip()
            except (ValueError, TypeError):
                return str(value).strip()

        # tb_df['FUND_CODE'] = tb_df['FUND_CODE'].apply(to_int_safe)
        # tb_df['GL_CODE'] = tb_df['GL_CODE'].apply(to_int_safe)
        # gl_df['FUND_CODE'] = gl_df['FUND_CODE'].apply(to_int_safe)
        # gl_df['GL_CODE'] = gl_df['GL_CODE'].apply(to_int_safe)

        tb_df = tb_df.dropna(subset=['FUND_CODE', 'GL_CODE'])
        gl_df = gl_df.dropna(subset=['FUND_CODE', 'GL_CODE'])

        tb_df['FUND_CODE'] = tb_df['FUND_CODE'].astype(str)
        gl_df['FUND_CODE'] = gl_df['FUND_CODE'].astype(str)
        print(f"the tb_df FUND_CODE type after conversion: {tb_df['FUND_CODE'].dtype}")
        print(f"the gl_df FUND_CODE type after conversion: {gl_df['FUND_CODE'].dtype}")

        # Corrected code to handle any code format
        tb_df['GL_CODE']   = tb_df['GL_CODE'].astype(float).astype(str)
        gl_df['GL_CODE']   = gl_df['GL_CODE'].astype(float).astype(str)
        tb_df['GL_CODE']   = tb_df['GL_CODE'].astype(str)
        gl_df['GL_CODE']   = gl_df['GL_CODE'].astype(str)

        def normalize_fund_code_str(code):
            try:
                return str(int(float(str(code).strip())))
            except (ValueError, TypeError):
                return str(code).strip()

        # Replace the simple astype(str) lines:
        gl_df['FUND_CODE'] = gl_df['FUND_CODE'].apply(normalize_fund_code_str)
        tb_df['FUND_CODE'] = tb_df['FUND_CODE'].apply(normalize_fund_code_str)

        # gl_df.to_csv('gl_df.csv', index=False)

        unique_fund_codes = set(str(code) for codes_list in sefa_df_copy['Normalized_Fund'] for code in codes_list)
        # unique_fund_codes = {str(code) for codes_list in sefa_df_copy['Normalized_Fund'] for code in codes_list}
        print(f"Unique fund codes extracted: {unique_fund_codes}")
        tb_filtered = tb_df[tb_df['FUND_CODE'].isin(unique_fund_codes)]
        # tb_filtered = tb_filtered[tb_filtered['MAP DESCRIPTION'].str.contains(
        #     'cash and cash equivalent|cash and investment|cash and cash equivalents|cash & cash equivalents|cash and investments', case=False, na=False, regex=True
        # )]
        map_keywords = ['cash and cash equivalent', 'cash and investment', 'cash and cash equivalents', 'cash & cash equivalents', 'cash and investments']  # Update this list as needed

        keyword_pattern = '|'.join(map_keywords)
        tb_filtered = tb_filtered[tb_filtered['MAP DESCRIPTION'].astype(str).str.contains(keyword_pattern, case=False, na=False)]
        # tb_filtered.to_csv("tb_filtered_cash.csv", index=False)

        unique_gl_codes = tb_filtered['GL_CODE'].unique()
        tb_unique_fund = tb_filtered['FUND_CODE'].unique()
        gl_df = gl_df.drop(['Credit'], axis=1, errors='ignore')

        # 2. Main Execution
        cash_receipt_keywords = load_cash_receipts_keywords()

        print(f"Cash keywords: \n{cash_receipt_keywords}")

        try:
            print("Reading Excel file...")
            gl_filtered = gl_df.copy()

            # Create empty DataFrame structure
            filtered_gl_for_keywords = pd.DataFrame(columns=gl_filtered.columns)

            # 3. Perform Filtering
            if cash_receipt_keywords and 'GL_DESCRIPTION' in gl_filtered.columns:
                # Clean and escape keywords for Regex
                # clean_keywords = [re.escape(k.strip()) for k in cash_receipt_keywords if k.strip()]
                clean_keywords = [rf'\b{re.escape(k.strip())}\b' for k in cash_receipt_keywords if k.strip()]
                if clean_keywords:
                    print("Filtering data...")
                    # Join keywords with OR operator (|)
                    pattern = '|'.join(clean_keywords)
                    
                    # Create mask (case insensitive)
                    mask = gl_filtered['GL_DESCRIPTION'].astype(str).str.contains(pattern, case=False, na=False, regex=True)
                    
                    # Apply mask
                    filtered_gl_for_keywords = gl_filtered[mask].drop_duplicates()
                    
                    print(f"Found {len(filtered_gl_for_keywords)} matching rows.")
                else:
                    print("Keywords list was empty after cleaning.")
            else:
                if not cash_receipt_keywords:
                    print("Skipping filter: No keywords loaded.")
                if 'GL_DESCRIPTION' not in gl_filtered.columns:
                    print("Skipping filter: 'GL_DESCRIPTION' column missing.")

        except Exception as e:
            logger.error(f"Unexpected error during GL keyword filtering: {e}")
            print(f"An unexpected error occurred: {e}")

        # Initialize LLM and load keywords once for all funds
        shared_llm = initialize_llm(model_type="ollama")
        shared_keywords = cash_receipt_keywords  # already loaded above

        # Load per-client/year cache from disk
        cache_path = os.path.join(meta_path, CASH_RECEIPT_CACHE_FILENAME)
        cache = _load_cash_receipt_cache(cache_path)

        all_responses = {}
        total_funds = len(tb_unique_fund)
        logger.info(f"Starting Cash Receipt processing for {total_funds} fund(s).")
        for idx, fund in enumerate(tb_unique_fund):
            fund_key = str(fund)
            if fund_key == "4":
                break
            try:
                logger.info(f"Cash Receipt: processing fund {idx + 1}/{total_funds}: {fund}")
                responses = process_fund(fund, model_type, unique_gl_codes, sefa_df_copy, tb_filtered, filtered_gl_for_keywords, llm=shared_llm, cash_receipt_keywords=shared_keywords, meta_path=meta_path)
                all_responses[fund] = responses
                cache[fund_key] = {'responses': responses}
                try:
                    _save_cash_receipt_cache(cache_path, cache)
                    logger.info(f"Cash Receipt: fund {fund} saved to cache.")
                    print(f"Cash Receipt: fund {fund} — saved to cache.")
                except Exception as save_err:
                    logger.error(f"Cash Receipt: failed to save cache for fund {fund}: {save_err}", exc_info=True)
                    print(f"Cache save failed for fund {fund}: {save_err}")
            except Exception as fund_err:
                logger.error(f"Cash Receipt: error processing fund {fund}: {fund_err}", exc_info=True)
                print(f"Cash Receipt: skipping fund {fund} due to error: {fund_err}")
                all_responses[fund] = []

        end_time = time.time()
        cash_receipt_time = end_time - start_time
        results["Cash Receipt"] = all_responses
        results["Cash Receipt Time (seconds)"] = cash_receipt_time
        status["Step-3: Cash Receipt"] = "Completed"
        logger.info(f"Cash Receipt processed successfully. Time taken: {cash_receipt_time:.2f} seconds.")
    except Exception as e:
        print(f"Error in Cash Receipt processing: {str(e)}")
        logger.error(f"Error in Cash Receipt processing: {str(e)}")
        warnings.warn(f"Error in Cash Receipt processing: {str(e)}")
        status["Step-3: Cash Receipt"] = f"Failed - {str(e)}"
    save_status(status_path, status)

    # Risk Assessment
    if auditee_name and year1 and year1 and sefa_df_processed is not None and report1_file and report2_file:
        try:
            logger.info("Step-4: Starting Risk Assessment.")
            risk_assessment = assess_risk(auditee_name, year1, year2, report1_file, report2_file, sefa_df_processed, auditee_uei if auditee_uei else None)
            results["Risk Assessment"] = risk_assessment
            risk = risk_assessment.get("risk", "Low")
            # pass
            status["Step-4: Risk Assessment"] = "Completed"
            logger.info(f"Step-4: Risk Assessment completed. Risk level = {risk}")
            print("Risk Assessment processed successfully.")
        except Exception as e:
            logger.error(f"Step-4: Error in Risk Assessment: {str(e)}")
            print(f"Error in Risk Assessment: {str(e)}")
            status["Step-4: Risk Assessment"] = f"Failed - {str(e)}"
            risk = "Low"
    else:
        logger.warning("Step-4: Risk Assessment skipped — missing auditee info or required files.")
        print("Auditee information or required files missing. Proceeding with default risk 'Low' for Major Programs.")
        status["Risk Assessment"] = "Skipped - Missing auditee info or files."
        risk = "Low"
    save_status(status_path, status)

    # Major Programs
    compliance_file = None
    if compliance_year:
        compliance_file_path = fetch_compliance_report(compliance_year)
        if compliance_file_path:
            compliance_file = compliance_file_path
            save_compliance_info(compliance_year, compliance_file_path)
            logger.info(f"Compliance Supplement for {compliance_year} fetched successfully.")
            print(f"Compliance Supplement for {compliance_year} fetched successfully!")
        else:
            logger.warning(f"Failed to fetch Compliance Supplement for {compliance_year}.")
            print(f"Failed to fetch Compliance Supplement for {compliance_year}.")

    if sefa_df_processed is not None and report1_file and report2_file and compliance_file:
        try:
            logger.info("Step-5: Starting Major Programs analysis.")
            results["Major Programs"] = type_a_b(sefa_df_processed, report1_file, report2_file, compliance_year, compliance_file, risk, results)
            # pass
            status["Step-5: Major Programs"] = "Completed"
            logger.info("Step-5: Major Programs processed successfully.")
            print("Major Programs processed successfully.")
        except Exception as e:
            logger.error(f"Step-5: Error in Major Programs: {str(e)}")
            print(f"Error in Major Programs: {str(e)}")
            status["Step-5: Major Programs"] = f"Failed - {str(e)}"
    else:
        logger.warning("Step-5: Major Programs skipped — missing required inputs.")
        status["Major Programs"] = "Skipped - Missing inputs"
    save_status(status_path, status)

    logger.info("process_all_data completed. Returning results.")
    def make_json_serializable(obj):
        if isinstance(obj, pd.DataFrame):
            return obj.to_dict(orient="records")  # or "list" / "split"
        if isinstance(obj, pd.Series):
            return obj.to_list()
        return obj

    logger.info(
        "Final results:\n%s",
        json.dumps(results, indent=4, default=make_json_serializable)
    )
    return results