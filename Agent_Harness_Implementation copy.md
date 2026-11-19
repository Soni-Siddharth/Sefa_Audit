# Agent Harness Implementation

This document explains how the **SEFA audit agent harness** is implemented in this
repository, what each piece does, and how data flows through the pipeline.

Location: `agent_harness/`

```
agent_harness/
├── __init__.py          # Public exports: SEFAHarness, run
├── harness.py            # SEFAHarness — the 8-step pipeline orchestrator
├── state.py              # AuditAgentState — shared state object passed between steps
├── manifest.json          # Harness metadata (tools, LLM provider, step list)
└── react_harness_ollama.py  # Separate, experimental ReAct-style orchestrator (server lifecycle)
```

Supporting modules used by the harness:

```
config.json                  # Root harness config (data_dir, output_dir, llm_model, batch_size)
config/settings.py           # Loads OLLAMA_*/OPENAI_*/etc. env vars from .env
factories/model_factory.py   # ModelFactory.get_model() — returns an LLM client by name
models/ollama_model.py       # OllamaModel — OpenAI-compatible client for local/cloud Ollama
strategies/sefa_strategy_manager.py  # SEFAProcessor — variance/GR-DR/balance calculations
prompts.md                    # External prompt templates (e.g. cash_prompt)
```

---

## 1. Overview

`SEFAHarness` (in `harness.py`) is the **main entry point**. It runs a fixed,
**8-step linear pipeline** that automates a SEFA (Schedule of Expenditures of
Federal Awards) audit:

1. `load_documents`
2. `extract_tables`
3. `validate_totals`
4. `query_erp`
5. `compare_values`
6. `generate_report`
7. `save_audit_trail`
8. `return_result`

Each step:
- receives a single shared **state object** (`AuditAgentState`),
- reads whatever inputs it needs from that state,
- writes its outputs back onto the state,
- records its own status (`pending → running → completed/failed/skipped`) via a
  `StepRecord`.

The harness calls an **LLM (via Ollama)** at several points to add
AI-assisted analysis (schema checks, anomaly detection, fund classification,
cash-receipt classification, executive summaries) on top of the deterministic
pandas-based calculations.

---

## 2. Core building blocks

### 2.1 `AuditAgentState` (`state.py`)

A `dataclass` that acts as the **"memory" / data bag** flowing through every
step. Key groups of fields:

| Group | Fields | Set by |
|---|---|---|
| Run metadata | `card_id`, `year`, `auditee_name`, `auditee_uei`, `compliance_year`, `meta_path`, `output_dir` | `run()` caller |
| Step tracking | `steps: dict[str, StepRecord]` | `init_steps()` / `record()` |
| Step 1 | `raw_files` (paths for sefa/tb/bb/gl/report1/report2) | `step_load_documents` |
| Step 2 | `sefa_df`, `tb_df`, `bb_df`, `gl_df`, `report1_path`, `report2_path` | `step_extract_tables` |
| Step 3 | `validation_passed`, `validation_issues`, `expense_variance_df`, `beginning_balance_df`, `sefa_major_df` | `step_validate_totals` |
| Step 4 | `tb_filtered`, `gl_filtered`, `unique_gl_codes`, `unique_fund_codes` | `step_query_erp` |
| Step 5 | `gr_dr_df`, `cash_receipt_responses`, `cash_receipt_time` | `step_compare_values` |
| Step 6 | `excel_buffer`, `major_excel_buffer`, `report_path` | `step_generate_report` |
| Step 7 | `audit_trail_path` | `step_save_audit_trail` |
| Step 8 | `final_result` | `step_return_result` |
| LLM | `llm_analysis: dict` — accumulates every LLM response, keyed by step | all steps |
| Risk | `risk_level`, `risk_assessment_df`, `major_programs_result` | steps 3–6 |

`StepRecord` tracks `status`, `started_at`, `finished_at`, `summary`, `error`
for each step, and provides `start()`, `complete()`, `fail()`, `skip()`
helpers. `to_audit_dict()` serializes the whole run (minus DataFrames) for the
audit trail JSON.

### 2.2 `SEFAHarness` (`harness.py`)

```python
harness = SEFAHarness(root="d:/CODE/Sefa-Audit_new")
result  = harness.run(
    card_id="client_001",
    year="2024",
    auditee_name="City of Example",
    compliance_year="2024",
)
```

- `__init__` loads `config.json` (or defaults: `data_dir=uploaded_data`,
  `output_dir=results`, `llm_model=ollama`, `batch_size=20`).
- `run()`:
  1. Builds a fresh `AuditAgentState` and calls `state.init_steps(PIPELINE_STEPS)`.
  2. Calls `_init_llm()` — instantiates the LLM client via `ModelFactory`. If
     this fails (e.g. Ollama unreachable), the harness logs a warning and
     **continues without LLM** (all LLM calls become no-ops).
  3. Iterates `PIPELINE_STEPS` in order, calling the matching `step_*` method.
     - Steps in `skip_steps` are marked `skipped` and not executed (useful
       for unit testing individual steps).
     - If a step raises, the harness logs the error, attempts to write the
       audit trail (`step_save_audit_trail`) with whatever state exists so
       far, and **breaks out of the loop** (pipeline aborts; remaining steps
       stay `pending`).
  4. Calls `_save_memory(state)` to append a small per-run summary to
     `<meta_path>/harness_memory.json` (last run time, validation result, risk
     level, report path, step statuses) — this is a lightweight cross-run
     memory keyed by `f"{card_id}_{year}"`.
  5. Returns `state.final_result`.

Logging: a module-level logger `sefa_harness` writes to both
`logs/harness.log` and stdout.

---

## 3. The 8 pipeline steps in detail

### Step 1 — `load_documents`
Scans `state.meta_path` (defaults to `<root>/uploaded_data`) and classifies
files by filename pattern into `state.raw_files`:
- `sefa` → filename contains "sefa"
- `tb` → starts with "tb" or contains "trial_bal"
- `bb` → starts with "bb" or contains "begin"
- `gl` → starts with "gl" or contains "general_ledger"
- `report1` / `report2` → PDFs containing "report" (first two found)

Fails (raises) if `meta_path` doesn't exist.

### Step 2 — `extract_tables`
Reads each discovered file into a DataFrame (`pd.read_csv`/`pd.read_excel`)
and stores it as `sefa_df` / `tb_df` / `bb_df` / `gl_df`. Applies column-name
normalization via `_normalize_sefa_cols` / `_normalize_gl_cols`, which use
alias maps (`_SEFA_COL_ALIASES`, `_GL_COL_ALIASES`) to rename messy
spreadsheet headers to canonical names: `CFDA`, `FUND_CODE`, `EXPENDITURES`,
`PROGRAM_NAME` (SEFA) and `GL_CODE`, `FUND_CODE`, `AMOUNT`, `GL_DESCRIPTION`,
`DATE` (GL).

**LLM call**: if `sefa_df` exists, sends the column lists for SEFA/TB/GL to
the LLM asking it to flag missing required columns. Result stored at
`state.llm_analysis["schema_check"]`.

### Step 3 — `validate_totals`
Skipped if `sefa_df` or `tb_df` is missing.
- Filters SEFA rows with a non-empty `CFDA`, normalizes `FUND_CODE` into a
  list (`Normalized_Fund`, splitting on `,`/`/`/`&`).
- Calls `SEFAProcessor.calculate_expense_variance(sefa, tb)` →
  `state.expense_variance_df`, `state.sefa_major_df`.
- If `bb_df` is present, calls
  `SEFAProcessor.calculate_beginning_balance(sefa, bb)` →
  `state.beginning_balance_df`.
- Scans variance/diff columns in `expense_variance_df` for values with
  `abs() > 0.01` and records them as `validation_issues`.
- `state.validation_passed = (len(validation_issues) == 0)`.

**LLM call**: sends the first 20 rows of `expense_variance_df` and asks the
LLM to identify anomalies/compliance risks and an overall risk rating
(`Low|Medium|High`). Stored at `state.llm_analysis["variance_anomalies"]`.

### Step 4 — `query_erp`
Skipped if any of `sefa_df`/`tb_df`/`gl_df` is missing. Simulates an ERP
query against the GL:
- Normalizes `FUND_CODE`/`GL_CODE` in `tb_df` and `gl_df` to comparable
  string forms.
- Computes `state.unique_fund_codes` from SEFA's normalized fund codes.
- `tb_filtered` = TB rows whose `FUND_CODE` is one of those funds **and**
  whose `MAP DESCRIPTION` matches a cash-related keyword
  (`_CASH_MAP_KEYWORDS`, e.g. "cash and cash equivalent...").
- `unique_gl_codes` = the GL codes present in `tb_filtered`.
- `gl_filtered` = GL rows whose `GL_DESCRIPTION` matches keywords loaded from
  `cash_recipts_key_words.csv` (configurable via `cash_keywords_file`).

**LLM call**: sends up to 30 fund codes and asks the LLM to classify each as
federal / non-federal / uncertain. Stored at
`state.llm_analysis["fund_classification"]`.

### Step 5 — `compare_values`
- Computes the **GR/(DR)** (gross receipts / disbursements) table via
  `SEFAProcessor.calculate_gr_dr_tb(sefa, tb)` → `state.gr_dr_df`.
- If `tb_filtered` / `gl_filtered` / `unique_gl_codes` are populated and the
  LLM is available, calls `_run_cash_receipt_llm(state)`.

#### `_run_cash_receipt_llm`
For each unique fund code in `tb_filtered`:
1. Selects matching rows from `gl_filtered` (matching `FUND_CODE`, `GL_CODE`
   in `unique_gl_codes`, `AMOUNT > 0`).
2. Looks up the corresponding `CFDA`/`ALN` from SEFA via the normalized fund
   mapping.
3. Loads the **cash-receipt prompt template** from `prompts.md`
   (`## cash_prompt` section — falls back to a built-in template if the file
   is missing).
4. Sends the GL rows to the LLM **in batches** (`batch_size`, default 20),
   asking it to return a JSON array of entries with
   `{"GL_CODE", "Relevant", "Reason", ...}` — the prompt instructs the LLM to
   identify which GL entries represent **federal grant cash receipts**, with
   detailed inclusion/exclusion rules and confidence scores.
5. Strips ```` ```json ```` fences if present, and stores raw responses per
   fund in `state.cash_receipt_responses[fund] = [response_str, ...]`.

`state.cash_receipt_time` records total wall-clock time for this LLM work.

### Step 6 — `generate_report`
- Builds `cash_df` from `state.cash_receipt_responses` by parsing each JSON
  response and keeping only items where `"Relevant" == True`.
- Imports `generate_sefa_excel_output` from `New folder/main/app.py` (added to
  `sys.path`). If that import fails, falls back to a minimal inline
  `openpyxl` workbook generator so the step doesn't crash.
- Calls `generate_sefa_excel_output(sefa_analysis_df=gr_dr_df,
  tb_expenses_df=expense_variance_df, pytb_df=beginning_balance_df,
  cash_df=cash_df, auditee_name=...)` → `BytesIO` workbook.
- Writes the workbook to `<output_dir>/<card_id>_<year>_sefa_analysis.xlsx`
  and stores the path at `state.report_path`.

**LLM call**: sends a small JSON summary (auditee, year, validation result,
issues, risk level) and asks for a 3–5 sentence executive summary. Stored at
`state.llm_analysis["executive_summary"]`.

### Step 7 — `save_audit_trail`
Serializes `state.to_audit_dict()` (run metadata, risk level, validation
results, per-step status/timestamps/errors) plus a truncated
`llm_analysis` (strings capped at 500 chars) and `report_path`, and writes it
to `<meta_path>/audit_trail.json`. Stores the path at
`state.audit_trail_path`.

This step is also called defensively from `run()` if any earlier step raises,
so a partial audit trail is always produced.

### Step 8 — `return_result`
Assembles the final dict returned from `run()`:
- run metadata (`card_id`, `year`, `auditee_name`, `compliance_year`)
- `validation_passed`, `validation_issues`, `risk_level`
- 5-row samples of `expense_variance_df`, `beginning_balance_df`, `gr_dr_df`
- `cash_receipt_funds` (list of fund codes processed) and
  `cash_receipt_time_seconds`
- the full `llm_analysis` dict
- `report_path`, `audit_trail_path`
- `steps`: `{step_name: status}` for every pipeline step

---

## 4. LLM integration (Ollama)

### 4.1 `ModelFactory` (`factories/model_factory.py`)
`ModelFactory.get_model("ollama")` returns an `OllamaModel` instance. Other
supported names: `llama3` (legacy LangChain wrapper), `openai`,
`huggingface`.

### 4.2 `OllamaModel` (`models/ollama_model.py`)
Wraps the **OpenAI-compatible `/v1` API** that Ollama exposes, using the
`openai` Python SDK's `OpenAI` client:

- `predict(prompt)` → plain chat completion, `temperature=0`.
- `predict_json(prompt)` → same, but requests
  `response_format={"type": "json_object"}`; falls back to `predict()` if the
  server doesn't support JSON mode.
- `chat(messages, temperature)` → multi-turn chat helper.

Configuration is read from `.env` (via `config/settings.py` /
`load_dotenv()`):

| Variable | Purpose |
|---|---|
| `OLLAMA_USE_CLOUD` | `"true"` → use Ollama Cloud instead of local |
| `OLLAMA_URL` | Base URL (`http://localhost:11434` local, or `https://ollama.com` cloud); `/v1` is appended automatically |
| `OLLAMA_MODEL` | Local model name (default `qwen2.5:7b-instruct`) |
| `OLLAMA_CLOUD_MODEL` | Cloud model name (default `gpt-oss:120b-cloud`) |
| `OLLAMA_API_KEY` | Bearer token (`"ollama"` for local, real key for cloud) |

`harness._llm_ask(prompt, as_json=False)` is the single call site every step
uses; it lazily initializes `self.llm` and dispatches to `predict_json` or
`predict`.

---

## 5. Configuration

### `config.json` (root)
```json
{
  "data_dir": "uploaded_data",
  "output_dir": "results",
  "llm_model": "ollama",
  "batch_size": 20,
  "cash_keywords_file": "cash_recipts_key_words.csv",
  "schedule": "manual"
}
```
Loaded by `SEFAHarness._load_config()`. If missing, the same defaults are used
in code.

### `agent_harness/manifest.json`
Static metadata describing the harness for tooling/discovery purposes:
entry point (`harness.run`), allowed tools, LLM provider/env var names, and
the ordered list of pipeline steps.

---

## 6. Running the harness

```python
from agent_harness.harness import SEFAHarness

harness = SEFAHarness(root="d:/CODE/Sefa-Audit_new")
result = harness.run(
    card_id="client_001",
    year="2024",
    auditee_name="City of Example",
    compliance_year="2024",
    meta_path="d:/CODE/Sefa-Audit_new/uploaded_data/client_001/2024",
)
```

Or from the command line (uses defaults from `config.json` and
`<root>/uploaded_data`):
```
python -c "from agent_harness.harness import run; run()"
```

To skip steps (e.g. for testing):
```python
harness.run(card_id="t1", year="2024", skip_steps=["query_erp", "compare_values"])
```

Outputs:
- Excel report → `<output_dir>/<card_id>_<year>_sefa_analysis.xlsx`
- Audit trail JSON → `<meta_path>/audit_trail.json`
- Cross-run memory → `<meta_path>/harness_memory.json`
- Logs → `logs/harness.log` (and stdout)

---

## 7. The experimental ReAct harness (`react_harness_ollama.py`)

A **separate, optional orchestrator** that is *not* part of the 8-step
`SEFAHarness` pipeline above. It implements an async **ReAct-style loop**
(`HarnessState` + `decide_next()`) that:

1. Asks the Ollama model (via `ollama_tool.ollama_chat`) to choose the next
   action from `{start_servers, monitor_logs, validate_output, ask_approval,
   finalize, noop}` based on a rolling list of `observations`.
2. If Ollama is unreachable or returns invalid JSON, falls back to a
   deterministic stage→action mapping (`_fallback`).
3. Action handlers:
   - `start_servers` — spawns `server.py` and `data_processor_server.py` as
     subprocesses, logging to `logs/api.log` / `logs/proc.log`.
   - `monitor_logs` — tails both logs until a `=== PIPELINE DONE ===` marker
     or a process crash is seen.
   - `validate_output` — locates the most recent
     `uploaded_data/*/*/result/SEFA_ANALYSIS.xlsx` (or
     `results/SEFA_ANALYSIS.xlsx`) and checks it's > 5KB; retries up to
     `max_retries` (3) on failure.
   - `ask_approval` — blocking console prompt (`y/n`) to approve the report.
   - `finalize` — copies the approved report to `finalized/SEFA_<timestamp>.xlsx`.

This loop drives the **server-based** pipeline (HTTP servers doing the actual
work) rather than calling `SEFAHarness` directly, and is intended as an
LLM-driven orchestration layer on top of that server architecture.

---

## 8. Error handling & observability summary

- Every step wraps its body in try/except; on failure it calls
  `rec.fail(exc)`, logs the error, and re-raises — the main `run()` loop
  catches this, persists the audit trail, and stops the pipeline.
- LLM calls are individually wrapped in try/except and only *log a warning*
  on failure — they never abort a step. The pipeline is fully functional
  (minus AI commentary) even if Ollama is down.
- All DataFrame-producing steps can be individually skipped via `skip_steps`,
  and downstream steps degrade gracefully (e.g. `query_erp` skips if SEFA/TB/GL
  are missing; `compare_values` only runs the LLM portion if step 4's outputs
  exist).
