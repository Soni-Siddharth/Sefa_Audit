# Agent Harness Implementation

This document explains **exactly how and where** the SEFA audit agent harness
is implemented in this repository — file by file, function by function — and
how data flows through the pipeline. It also flags a couple of implementation
issues found while tracing the code.

---

## 0. Implementation map (file → what's there)

| File | Lines | What's implemented |
|---|---|---|
| `agent_harness/__init__.py` | 1–4 | Re-exports `SEFAHarness`, `run` |
| `agent_harness/harness.py` | 1–914 | **Main orchestrator** — `SEFAHarness` class, all 8 pipeline steps, column-alias normalization, LLM dispatch, logging setup |
| `agent_harness/state.py` | 1–145 | `StepRecord` (per-step status) and `AuditAgentState` (shared data bag) dataclasses |
| `agent_harness/manifest.json` | 1–22 | Static metadata: entry point, allowed tools, LLM provider/env names, ordered step list |
| `agent_harness/react_harness_ollama.py` | 1–331 | **Separate** experimental async ReAct loop driving a server-based pipeline |
| `server.py` | 1154–2075 | **Production integration** — Flask endpoints that actually invoke `SEFAHarness` (`/run_agent`) plus three standalone LLM endpoints (`/agent_detect_headers`, `/agent_chat`, `/build_report` + `/query_report` via `_ollama_call`). See §14. |
| `config.json` | 1–15 | Root config: `data_dir`, `output_dir`, `llm_model`, `batch_size`, `cash_keywords_file`, `schedule` |
| `config/settings.py` | 1–38 | Loads `.env` into module-level constants (`OLLAMA_*`, `OPENAI_API_KEY`, etc.) |
| `factories/model_factory.py` | 8–48 | `ModelFactory.get_model(name)` — returns `OllamaModel` / `LLaMA3Model` / `OpenAIModel` / `HuggingfaceAIModel` |
| `models/ollama_model.py` | 10–99 | `OllamaModel` — OpenAI-SDK-based client for Ollama's `/v1` endpoint (local or cloud) |
| `models/base_model.py` | – | Abstract base class the model wrappers implement |
| `prompts.md` | 1–95 | External prompt templates: `## cash_prompt` (used by step 5), `## ai_header_prompt` (used elsewhere, not by the harness) |
| `ollama_tool.py` | 109–327 | Standalone `ollama_chat()` HTTP helper — used **only** by `react_harness_ollama.py`, not by `SEFAHarness` |
| `ui/ui.py` | 14–145 | **Actual** `SEFAProcessor` class (`calculate_expense_variance`, `calculate_beginning_balance`, `calculate_gr_dr_tb`) used by steps 3 & 5 |
| `strategies/sefa_strategy_manager.py` | 1–70 | `SEFAStrategyManager` (header detection) — **does not** contain `SEFAProcessor` (see §9 Known Issues) |
| `strategies/Group_Map.py`, `strategies/cal_bb.py`, `strategies/gr_dr_tb.py` | – | Calculation engines used internally by `SEFAProcessor` (`Group_and_map`, `CAL_BB`, `CAL_TB`) |
| `app.py` | 901–… | `generate_sefa_excel_output()` — multi-sheet Excel report builder, used by step 6 |
| `imports.py` | 1–28 | Central import hub (`from ui.ui import SEFAProcessor`, model SDKs, etc.) used by `app.py` |
| `cash_recipts_key_words.csv` | – | Keyword list used by step 4 to filter GL descriptions |
| `logs/harness.log` | – | Output log file written by `harness.py` |
| `<meta_path>/audit_trail.json` | – | Output of step 7 |
| `<meta_path>/harness_memory.json` | – | Output of `_save_memory()` |

---

## 1. Directory layout

```
agent_harness/
├── __init__.py              # Public exports: SEFAHarness, run
├── harness.py                # SEFAHarness — the 8-step pipeline orchestrator
├── state.py                  # AuditAgentState — shared state object
├── manifest.json              # Harness metadata
└── react_harness_ollama.py    # Separate, experimental ReAct-style orchestrator

config.json                    # Root harness config
config/settings.py             # .env loader
factories/model_factory.py     # LLM client factory
models/ollama_model.py         # Ollama client (OpenAI-compatible /v1 API)
models/base_model.py           # Abstract model interface
prompts.md                      # External prompt templates
ollama_tool.py                  # Standalone Ollama HTTP helper (react harness only)
ui/ui.py                         # SEFAProcessor (real implementation of calc methods)
strategies/sefa_strategy_manager.py  # SEFAStrategyManager (header detection — different class!)
strategies/Group_Map.py, cal_bb.py, gr_dr_tb.py  # Calculation engines
app.py                           # generate_sefa_excel_output()
```

---

## 2. Overview

`SEFAHarness` (`agent_harness/harness.py`) is the **main entry point**. It runs
a fixed, **8-step linear pipeline** that automates a SEFA (Schedule of
Expenditures of Federal Awards) audit:

1. `load_documents`
2. `extract_tables`
3. `validate_totals`
4. `query_erp`
5. `compare_values`
6. `generate_report`
7. `save_audit_trail`
8. `return_result`

(`PIPELINE_STEPS`, `harness.py:72-81`)

Each step:
- receives the single shared **state object** (`AuditAgentState`),
- reads whatever inputs it needs from that state,
- writes its outputs back onto the state,
- records its own status (`pending → running → completed/failed/skipped`) via
  a `StepRecord` (`state.py:16-41`).

The harness calls an **LLM (via Ollama)** at several points to add
AI-assisted analysis on top of the deterministic pandas-based calculations.

---

## 3. Module-level setup (`harness.py:1-131`)

| Lines | What |
|---|---|
| `33-47` | Imports + `load_dotenv()` so `.env` (`OLLAMA_*`, etc.) is available |
| `50-64` | Logger `sefa_harness` configured: writes to `logs/harness.log` **and** stdout (UTF-8, line-buffered) |
| `67-68` | Project root (`_ROOT_DIR`, two levels up from `harness.py`) inserted into `sys.path` so `from strategies...` / `from ui...` imports resolve |
| `70` | Imports `AuditAgentState` from `agent_harness/state.py` |
| `72-81` | `PIPELINE_STEPS` — the ordered list of 8 step names |
| `83-89` | `_CASH_MAP_KEYWORDS` — phrases like *"cash and cash equivalent(s)"* used in step 4 to filter the TB by `MAP DESCRIPTION` |
| `92-93` | `_now()` — ISO timestamp helper |
| `96-108` | `_SEFA_COL_ALIASES` / `_GL_COL_ALIASES` — maps of canonical column name → list of accepted header spellings |
| `111-123` | `_apply_col_aliases(df, aliases)` — case-insensitive rename of whatever headers exist to the canonical names |
| `126-131` | `_normalize_sefa_cols()` / `_normalize_gl_cols()` — thin wrappers calling `_apply_col_aliases` with the SEFA/GL alias maps |

**Canonical columns produced:**
- SEFA → `CFDA`, `FUND_CODE`, `EXPENDITURES`, `PROGRAM_NAME`
- GL → `GL_CODE`, `FUND_CODE`, `AMOUNT`, `GL_DESCRIPTION`, `DATE`

---

## 4. `SEFAHarness` class (`harness.py:135-914`)

### 4.1 Construction & config (`135-159`)

```python
harness = SEFAHarness(root="d:/CODE/Sefa-Audit_new")
```

- `__init__` (`138-141`): stores `root`, calls `_load_config()`, sets
  `self.llm = None` (lazy init).
- `_load_config()` (`145-159`): reads `<root>/config.json` if present;
  otherwise falls back to:
  ```python
  {"data_dir": "uploaded_data", "output_dir": "results",
   "llm_model": "ollama", "batch_size": 20,
   "cash_keywords_file": "cash_recipts_key_words.csv"}
  ```

### 4.2 LLM init & dispatch (`163-175`)

- `_init_llm()` (`163-168`): `self.llm = ModelFactory.get_model(self.cfg["llm_model"])`
  → with the default config this is `ModelFactory.get_model("ollama")`
  → `factories/model_factory.py:21-23` → `OllamaModel()` (`models/ollama_model.py:10`).
- `_llm_ask(prompt, as_json=False)` (`170-175`): lazily calls `_init_llm()` if
  needed, then calls `self.llm.predict_json(prompt)` (if `as_json=True` and
  the method exists) or `self.llm.predict(prompt)`. **This is the single call
  site every pipeline step uses for LLM access.**

---

## 5. The 8 pipeline steps — implementation detail

### Step 1 — `step_load_documents` (`harness.py:181-223`)

- Resolves the input folder: `state.meta_path` or
  `<root>/<cfg.data_dir>` (default `uploaded_data`).
- `os.listdir(folder)` and classify each file by name pattern into
  `state.raw_files: dict`:
  | Key | Match rule | Lines |
  |---|---|---|
  | `sefa` | `"sefa"` in lowercase filename, ext in `.xlsx/.xls/.csv` | 197-198 |
  | `tb` | starts with `"tb"` or contains `"trial_bal"` | 199-202 |
  | `bb` | starts with `"bb"` or contains `"begin"` | 203-206 |
  | `gl` | starts with `"gl"` or contains `"general_ledger"` | 207-210 |
  | `report1`/`report2` | filename contains `"report"`, ext `.pdf`, first two found | 211-215 |
- Raises `FileNotFoundError` if the folder doesn't exist (`190-191`) →
  caught by `run()`, audit trail is still written.

### Step 2 — `step_extract_tables` (`harness.py:229-286`)

- `_read(path)` (`237-238`): `pd.read_csv` or `pd.read_excel` based on
  extension.
- Reads `sefa_df`, `tb_df`, `bb_df`, `gl_df` from `state.raw_files` (`240-251`).
- Stores `report1_path` / `report2_path` (`253-254`).
- Normalizes columns: `_normalize_sefa_cols(sefa_df)`,
  `_normalize_gl_cols(gl_df)` (`257-258`).
- **LLM call #1 — schema check** (`261-276`): if `sefa_df` exists and
  `self.llm` is set, builds a prompt listing SEFA/TB/GL column names and asks
  the LLM to return
  `{"issues": [...], "ok": true/false}`. Stored at
  `state.llm_analysis["schema_check"]`.

### Step 3 — `step_validate_totals` (`harness.py:292-380`)

- Skips (`rec.skip(...)`) if `sefa_df` or `tb_df` is `None` (`298-300`).
- Re-normalizes columns defensively (`303-304`) — guards against pre-loaded
  pickle files that bypass step 2.
- `_norm(c)` (`306-312`): splits a fund-code cell on `,`/`/`/`&` and
  normalizes numeric-looking tokens to int strings.
- Filters SEFA to rows with non-empty `CFDA`, adds `Normalized_Fund` column
  (`314-316`).
- **Calculation #1 — expense variance** (`318-328`):
  ```python
  from strategies.sefa_strategy_manager import SEFAProcessor
  processor = SEFAProcessor()
  exp_var, sefa_major = processor.calculate_expense_variance(sefa=sefa_proc, tb=state.tb_df)
  ```
  → `state.expense_variance_df`, `state.sefa_major_df`.
  ⚠️ See **Known Issue #1** — this import currently fails.
- **Calculation #2 — beginning balance** (`330-339`), only if `bb_df` exists:
  ```python
  from strategies.sefa_strategy_manager import SEFAProcessor
  processor.calculate_beginning_balance(sefa=sefa_proc, bb=state.bb_df)
  ```
  → `state.beginning_balance_df`. Same import issue applies.
- **Variance scan** (`342-355`): for every column in `expense_variance_df`
  whose name contains `"var"` or `"diff"`, counts rows where
  `abs(value) > 0.01` and appends a message to `state.validation_issues`.
- `state.validation_passed = len(validation_issues) == 0` (`357`).
- **LLM call #2 — anomaly analysis** (`360-372`): sends the first 20 rows of
  `expense_variance_df` and asks for
  `{"anomalies": [{"cfda":..., "issue":...}], "overall_risk": "Low|Medium|High"}`.
  Stored at `state.llm_analysis["variance_anomalies"]`.

### Step 4 — `step_query_erp` (`harness.py:386-477`)

- Skips if `sefa_df`/`tb_df`/`gl_df` is `None` (`392-394`).
- `_norm_str(code)` (`396-400`): coerces fund/GL codes to comparable strings
  (handles `"123.0"` → `"123"`).
- Drops rows missing `FUND_CODE`/`GL_CODE` from `tb`/`gl`, normalizes those
  columns (`402-406`).
- `_norm_fund(c)` (`408-414`): splits SEFA `FUND_CODE` on `,`/`/`.
- Builds `state.unique_fund_codes` from SEFA's normalized fund codes
  (`416-421`).
- **TB filter** (`424-430`): `tb_filtered` = TB rows whose `FUND_CODE` is in
  `unique_fund_codes` **and** `MAP DESCRIPTION` matches one of
  `_CASH_MAP_KEYWORDS` (regex OR).
- `state.unique_gl_codes = tb_filtered["GL_CODE"].unique()` (`431`).
- **GL keyword filter** (`433-450`): loads `cash_recipts_key_words.csv` (path
  from `cfg.cash_keywords_file`), builds a `\b<kw>\b` regex OR pattern, and
  filters `gl_df.drop(columns=["Credit"])` by `GL_DESCRIPTION` match →
  `state.gl_filtered`. If no keyword file/column, `gl_filtered = gl_copy`
  unfiltered.
- **LLM call #3 — fund classification** (`455-468`): sends up to 30 fund codes
  and asks the LLM to bucket them into
  `{"federal": [...], "non_federal": [...], "uncertain": [...]}`. Stored at
  `state.llm_analysis["fund_classification"]`.

### Step 5 — `step_compare_values` (`harness.py:483-529`) + helpers (`531-626`)

- **Calculation #3 — GR/(DR)** (`491-509`):
  ```python
  from strategies.sefa_strategy_manager import SEFAProcessor
  state.gr_dr_df = SEFAProcessor().calculate_gr_dr_tb(sefa=sp, tb=state.tb_df)
  ```
  ⚠️ Same import issue as Known Issue #1.
- **LLM call #4 — cash-receipt classification** (`512-518`), only if
  `tb_filtered`, `gl_filtered`, `unique_gl_codes` are populated and `self.llm`
  is set → calls `_run_cash_receipt_llm(state)`.

#### `_run_cash_receipt_llm` (`harness.py:531-608`)

For each unique fund code in `tb_filtered["FUND_CODE"]`:
1. (`556-564`) Selects `gl_filtered` rows matching that fund, with
   `GL_CODE in unique_gl_codes` and `AMOUNT > 0`. Skips the fund if empty.
2. (`566-580`) Looks up the matching SEFA row(s) via `Normalized_Fund` and
   extracts `CFDA`/`ALN` → `target_cfda`.
3. (`585-606`) Iterates GL rows in batches of `cfg.batch_size` (default 20),
   formats `_load_cash_prompt()` with `sefa_headers`, `gl_headers`,
   `sefa_data`, `gl_data`, `target_cfda`, calls
   `self._llm_ask(prompt, as_json=True)`, strips ```` ```json ```` fences, and
   appends the raw response string. On exception, appends `"[]"`.
4. Stores `state.cash_receipt_responses[fund] = [response_str, ...]`.

#### `_load_cash_prompt` (`harness.py:610-626`)

- Reads `<root>/prompts.md`, regex-extracts the section between
  `## cash_prompt` and the next `##` (or end of file) → `prompts.md:1-81`.
- Falls back to a short built-in template if the file is missing.

The `## cash_prompt` template (`prompts.md:1-81`) instructs the LLM (acting as
a CPA) to identify federal-grant cash receipts in the GL batch, applying ~30
inclusion/exclusion rules (keyword matching, JV reclass phrases, expense-term
exclusion, confidence scoring) and to return a JSON array of
`{"CFDA","FUND_CODE","GL_CODE","Amount","Relevant","reason","confidence",...}`.

`state.cash_receipt_time` (`520`) records total wall-clock time for step 5's
LLM work.

### Step 6 — `step_generate_report` (`harness.py:632-716`)

- `_build_cash_df(state)` (`703-716`): parses every response string in
  `state.cash_receipt_responses`, keeps only items where `Relevant is True`,
  attaches `FUND_CODE`, returns a `DataFrame` (or `None` if nothing relevant).
- **Excel generation** (`645-667`):
  ```python
  sys.path.insert(0, os.path.join(self.root, "New folder", "main"))
  from app import generate_sefa_excel_output
  ```
  - The `"New folder/main"` path **does not exist** in this repo, but
    `_ROOT_DIR` was already added to `sys.path` at module load
    (`harness.py:67-68`), and `app.py` lives at `<root>/app.py`, so
    `from app import generate_sefa_excel_output` resolves to
    **`app.py:901`** regardless. (See Known Issue #2 about `app.py`'s heavy
    imports.)
  - If the import fails for any reason, an inline fallback
    (`650-659`) builds a minimal one-sheet `openpyxl` workbook so the step
    doesn't crash.
  - Calls `generate_sefa_excel_output(sefa_analysis_df=state.gr_dr_df,
    tb_expenses_df=state.expense_variance_df, pytb_df=state.beginning_balance_df,
    cash_df=cash_df, auditee_name=state.auditee_name)` → `BytesIO`.
- Saves to `<output_dir>/<card_id>_<year>_sefa_analysis.xlsx`
  (`670-674`) → `state.report_path`.
- **LLM call #5 — executive summary** (`677-695`): sends
  `{auditee, year, validation_passed, issues, risk}` and asks for a 3–5
  sentence plain-language summary. Stored at
  `state.llm_analysis["executive_summary"]`.

### Step 7 — `step_save_audit_trail` (`harness.py:722-750`)

- Output dir = `state.meta_path` or `<root>/<cfg.data_dir>` (`728-730`).
- `trail = state.to_audit_dict()` (`734`, defined in `state.py:123-145`) —
  run metadata, `risk_level`, `validation_passed/issues`,
  `cash_receipt_time_seconds`, and per-step `{status, started_at, finished_at,
  summary, error}`.
- Adds `llm_analysis` (string values truncated to 500 chars, `736-738`) and
  `report_path` (`739`).
- Writes JSON to `<meta_path>/audit_trail.json` → `state.audit_trail_path`.
- This step is **also called defensively** from `run()` (`867-870`) if any
  earlier step raises, so a partial trail is always produced.

### Step 8 — `step_return_result` (`harness.py:756-788`)

- `_head(df, n=5)` (`762-765`): returns first 5 rows as records, or `None`.
- Assembles and returns:
  ```python
  {
    "card_id", "year", "auditee_name", "compliance_year",
    "validation_passed", "validation_issues", "risk_level",
    "expense_variance_sample": _head(expense_variance_df),
    "beginning_balance_sample": _head(beginning_balance_df),
    "gr_dr_sample": _head(gr_dr_df),
    "cash_receipt_funds": list(cash_receipt_responses.keys()),
    "cash_receipt_time_seconds": round(cash_receipt_time, 2),
    "llm_analysis": {...all 5 LLM outputs...},
    "report_path", "audit_trail_path",
    "steps": {step_name: status, ...},
  }
  ```
  → also stored at `state.final_result`.

---

## 6. `run()` — the orchestration loop (`harness.py:794-874`)

```python
def run(self, card_id="", year="", auditee_name="", auditee_uei="",
        compliance_year="", meta_path="", output_dir="", skip_steps=None) -> dict
```

1. (`821-832`) Builds a fresh `AuditAgentState`, defaults `meta_path` to
   `<root>/<cfg.data_dir>` and `output_dir` to `<cfg.output_dir>`, calls
   `state.init_steps(PIPELINE_STEPS)` (`state.py:115-116`).
2. (`834-837`) `_init_llm()` — if it raises (e.g. Ollama unreachable), logs a
   warning and **continues with `self.llm = None`**; every `_llm_ask` call
   site is gated on `self.llm is not None`, so the pipeline runs fully without
   AI commentary.
3. (`844-871`) Iterates `PIPELINE_STEPS` in order:
   - If the step name is in `skip_steps`, calls `state.record(step).skip(...)`
     and continues (no execution).
   - Otherwise calls the matching `step_*` method.
   - If a step raises: logs the error, calls `step_save_audit_trail(state)`
     (best-effort, also wrapped in try/except), and **`break`s** — remaining
     steps stay `pending`.
4. (`873`) `_save_memory(state)`.
5. (`874`) Returns `state.final_result`.

### `_save_memory` (`harness.py:876-898`)

- Writes/updates `<meta_path>/harness_memory.json`, keyed by
  `f"{card_id}_{year}"`, recording `auditee_name`, `last_run` timestamp,
  `validation_passed`, `risk_level`, `report_path`, and per-step statuses.
- This is the harness's lightweight **cross-run memory**.

### Module-level entry point (`harness.py:903-914`)

```python
def run():
    harness = SEFAHarness(root=_ROOT_DIR)
    result = harness.run()
    print(json.dumps(result, indent=2, default=str))
    return result
```
Referenced as `entry_point: "harness.run"` in `manifest.json:5`. Also
re-exported from `agent_harness/__init__.py:1,3`.

---

## 7. `AuditAgentState` (`agent_harness/state.py`)

### `StepRecord` (`16-41`)
Per-step status tracker: `name`, `status` (`pending|running|completed|failed|skipped`),
`started_at`, `finished_at`, `error`, `summary`, with `start()`, `complete(summary)`,
`fail(error)`, `skip(reason)` methods.

### `AuditAgentState` (`48-145`)

| Group | Fields | Lines |
|---|---|---|
| Run metadata | `card_id`, `year`, `auditee_name`, `auditee_uei`, `compliance_year`, `meta_path`, `output_dir` | 53-59 |
| Step tracking | `steps: dict[str, StepRecord]` | 62 |
| Step 1 outputs | `raw_files` | 65-66 |
| Step 2 outputs | `sefa_df`, `tb_df`, `bb_df`, `gl_df`, `report1_path`, `report2_path` | 69-74 |
| Step 3 outputs | `validation_passed`, `validation_issues`, `expense_variance_df`, `beginning_balance_df`, `sefa_major_df` | 77-81 |
| Step 4 outputs | `tb_filtered`, `gl_filtered`, `unique_gl_codes`, `unique_fund_codes` | 84-87 |
| Step 5 outputs | `gr_dr_df`, `cash_receipt_responses`, `cash_receipt_time` | 90-92 |
| Step 6 outputs | `excel_buffer`, `major_excel_buffer`, `report_path` | 95-97 |
| Step 7 outputs | `audit_trail_path` | 100 |
| Step 8 outputs | `final_result` | 103 |
| LLM | `llm_analysis: dict` | 106 |
| Risk | `risk_level`, `risk_assessment_df`, `major_programs_result` | 109-111 |

Helper methods (`115-145`):
- `init_steps(names)` — pre-populates `steps` with `StepRecord` per name.
- `record(step_name)` — get-or-create a `StepRecord`.
- `to_audit_dict()` — JSON-serializable snapshot (used by step 7).

---

## 8. LLM integration (Ollama)

### `factories/model_factory.py:8-48`
`ModelFactory.get_model(name)` dispatches on a lowercase string:
- `"ollama"` (`21-23`) → `OllamaModel()` — **default, used by the harness**.
- `"llama3"` (`25-27`) → legacy `LLaMA3Model`.
- `"openai"` (`29-35`) → `OpenAIModel(api_key=...)`, requires `OPENAI_API_KEY`.
- `"huggingface"` (`37-43`) → `HuggingfaceAIModel(api_key=...)`, requires
  `HUGGINGFACE_API_KEY`.
- Anything else → `ValueError`.

### `models/ollama_model.py:10-99` — `OllamaModel`
Wraps the **OpenAI Python SDK** (`OpenAI(base_url=..., api_key=...)`) pointed
at Ollama's OpenAI-compatible `/v1` endpoint.

- `__init__` (`22-48`): resolves config from `.env`:
  | Env var | Effect |
  |---|---|
  | `OLLAMA_USE_CLOUD` | `"true"` → use cloud URL + `OLLAMA_CLOUD_MODEL` |
  | `OLLAMA_URL` | base URL (`http://localhost:11434` local / `https://ollama.com` cloud); `/v1` appended if missing |
  | `OLLAMA_MODEL` | local model name (default `qwen2.5:7b-instruct`) |
  | `OLLAMA_CLOUD_MODEL` | cloud model name (default `gpt-oss:120b-cloud`) |
  | `OLLAMA_API_KEY` | bearer token (`"ollama"` for local) |
- `predict(prompt)` (`52-65`): `chat.completions.create(..., temperature=0)`,
  returns `choices[0].message.content`.
- `predict_json(prompt)` (`69-84`): same but with
  `response_format={"type": "json_object"}`; on any exception, falls back to
  `predict()`.
- `chat(messages, temperature)` (`86-98`): multi-turn helper (not currently
  called by `harness.py`, available for future use).

### `config/settings.py:1-38`
`load_dotenv()` + module constants for every provider
(`OPENAI_API_KEY`, `OLLAMA_*`, `GOOGLE_API_KEY`, `MISTRAL_API_KEY`,
`HUGGINGFACE_API_KEY`). `OLLAMA_ACTIVE_MODEL` (`28`) resolves to
`OLLAMA_CLOUD_MODEL` or `OLLAMA_MODEL` depending on `OLLAMA_USE_CLOUD`.
⚠️ Note: line 14 has a **hard-coded fallback OpenAI key literal** as the
`os.getenv` default — see Known Issue #3.

### `agent_harness/manifest.json`
```json
{
  "name": "sefa_harness",
  "entry_point": "harness.run",
  "tools": ["bash", "read", "write", "edit", "web_search"],
  "llm": {"provider": "ollama", "model_env": "OLLAMA_ACTIVE_MODEL", "url_env": "OLLAMA_URL"},
  "pipeline_steps": [ ... PIPELINE_STEPS ... ]
}
```
Static description for any external tooling that discovers/registers the
harness; not read by `harness.py` itself.

---

## 9. Known issues found while tracing the implementation

### Issue #1 — `SEFAProcessor` import points to the wrong module
`harness.py` lines **319, 333, 493** all do:
```python
from strategies.sefa_strategy_manager import SEFAProcessor
```
But `strategies/sefa_strategy_manager.py` only defines **`SEFAStrategyManager`**
(header-detection class, `strategies/sefa_strategy_manager.py:8-70`) — there is
**no `SEFAProcessor` in that module**. The real `SEFAProcessor` (with
`calculate_expense_variance`, `calculate_beginning_balance`,
`calculate_gr_dr_tb`) is defined in **`ui/ui.py:14-145`** and is normally
accessed via `imports.py:15` (`from ui.ui import SEFAProcessor`).

Effect: every call site is wrapped in `try/except`, so the harness doesn't
crash, but:
- Step 3 (`harness.py:326-328`): logs `"[Step 3] calculate_expense_variance: <ImportError>"`,
  appends `"Expense variance error: ..."` to `validation_issues`, and
  `expense_variance_df`/`sefa_major_df` stay `None`.
- Step 3 beginning balance (`337-339`): same — `beginning_balance_df` stays `None`.
- Step 5 (`508-509`): logs a warning, `gr_dr_df` stays `None`.

**Net result:** with the current code, steps 3 & 5's pandas calculations never
actually run — only the LLM-based analyses (steps 2, 3-LLM, 4, 5-LLM, 6) and
the file-discovery/extraction (steps 1-2) execute meaningfully. The Excel
report in step 6 will be built with `tb_expenses_df=None` and
`pytb_df=None`/`sefa_analysis_df=None`.

**Fix** would be changing the three import lines to
`from ui.ui import SEFAProcessor`.

### Issue #2 — `app.py` has heavy/optional dependencies
`step_generate_report` (`harness.py:646-647`) does `from app import
generate_sefa_excel_output`. `app.py` (via `imports.py`) imports
`google.generativeai`, `transformers`, `huggingface_hub`, `mistralai`,
`langchain_openai`, `torch`, and optionally `kitaru`. If any of these aren't
installed in the active environment, the import raises and the harness
silently uses the **inline minimal fallback** (`harness.py:650-659`), which
produces a near-empty single-sheet workbook (just "Auditee:" + name) instead
of the full multi-sheet report from `app.py:901`.

### Issue #3 — hard-coded API key literal as a default
`config/settings.py:12-15` uses a literal `sk-proj-...` string as the
`os.getenv("OPENAI_API_KEY", <literal>)` default. This means if
`OPENAI_API_KEY` is unset, that hard-coded key is used. Treat this as
sensitive and consider removing the literal default / rotating the key.

### Issue #4 — `react_harness_ollama.py` is a parallel, unused-by-`SEFAHarness` orchestrator
It does not call `SEFAHarness` at all; it spawns/monitors `server.py` and
`data_processor_server.py` as subprocesses and uses `ollama_tool.ollama_chat()`
(a separate, simpler HTTP client than `OllamaModel`) to choose the next action.
See §10.

### Issue #5 — four independent Ollama client implementations
The codebase constructs an Ollama/OpenAI-compatible client in **four**
separate places, each re-reading the same `.env` vars slightly differently:
1. `models/ollama_model.py:22-48` (`OllamaModel.__init__`) — used by
   `ModelFactory`/`SEFAHarness`.
2. `ollama_tool.py:145-165` — used only by `react_harness_ollama.py`.
3. `server.py:1546-1559` (`_ollama_call`) — used by `/build_report` and
   `/query_report`.
4. `server.py:1359-1360`/`1497-1498` — calls `ModelFactory.get_model('ollama')`
   (so reuses #1, but as a fresh instance per request with no shared config).

Only #1 honors `OLLAMA_USE_CLOUD` consistently with `config/settings.py`;
#2-3 re-implement the same `OLLAMA_USE_CLOUD`/`OLLAMA_URL`/`OLLAMA_*_MODEL`
fallback logic independently, so changing `.env` defaults requires updating
multiple files to stay consistent.

---

## 10. The experimental ReAct harness (`agent_harness/react_harness_ollama.py`)

A **separate, optional orchestrator**, not part of the `SEFAHarness` 8-step
pipeline. Implements an async ReAct-style loop.

| Component | Lines | Purpose |
|---|---|---|
| `HarnessState` | 66-154 | Tracks `stage`, `procs`, `observations`, `retry_counts`, `report_path`, `approved`, `finished` |
| `HarnessState.build_prompt()` | 92-109 | Builds a prompt asking Ollama to pick `action ∈ {start_servers, monitor_logs, validate_output, ask_approval, finalize, noop}` |
| `HarnessState.decide_next()` | 112-137 | Calls `ollama_tool.ollama_chat(prompt)` (`ollama_tool.py:171-194`), strips ```` ```json ```` fences, validates JSON shape and `action` value; on any error → `_fallback()` |
| `HarnessState._fallback()` | 139-149 | Deterministic `stage → action` mapping used if Ollama is unreachable/invalid |
| `start_servers()` | 158-185 | Spawns `server.py` and `data_processor_server.py` via `subprocess.Popen`, logs to `logs/api.log` / `logs/proc.log` |
| `monitor_logs()` | 189-221 | `tail_file()` (52-62) both logs until `"=== PIPELINE DONE ==="` or process death |
| `validate_output()` / `_find_latest_excel()` | 225-264 | Finds newest `uploaded_data/*/*/result/SEFA_ANALYSIS.xlsx` (or `results/SEFA_ANALYSIS.xlsx`), checks size > 5KB, retries up to `max_retries=3` |
| `ask_approval()` | 268-283 | Blocking console `input("Approve final report? (y/n)")` |
| `finalize()` | 287-301 | Copies approved report to `finalized/SEFA_<timestamp>.xlsx` |
| `run()` / `loop()` | 305-327 | Main async loop: `decide_next()` → dispatch action → repeat until `state.finished` |

### `ollama_tool.py:109-294` (used only here)
- `_load_env()` (117-136): manual `.env` parser (doesn't use `python-dotenv`).
- `ollama_chat(prompt, model, temperature, max_tokens)` (171-194): dispatches
  to `_cloud_chat` or `_local_chat` based on `OLLAMA_USE_CLOUD`.
- `_cloud_chat` (201-254): POSTs to `https://ollama.com/v1/chat/completions`
  with `Authorization: Bearer <OLLAMA_API_KEY>`.
- `_local_chat` (261-293): POSTs to `http://127.0.0.1:11434/api/generate`
  (note: this is Ollama's **native** `/api/generate` endpoint, not the
  OpenAI-compatible one that `OllamaModel` uses).
- Lines 1-107 are a commented-out earlier version of the same module, kept for
  reference.

---

## 11. Configuration reference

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
Read by `_load_config()` (`harness.py:145-159`).

### `.env` variables consumed
| Variable | Read by | Default |
|---|---|---|
| `OLLAMA_USE_CLOUD` | `models/ollama_model.py:28`, `config/settings.py:21`, `ollama_tool.py:145` | `false` (ollama_model) / `true` (ollama_tool) |
| `OLLAMA_URL` | `models/ollama_model.py:38`, `config/settings.py:22` | `http://localhost:11434` |
| `OLLAMA_MODEL` | `models/ollama_model.py:34`, `config/settings.py:24` | `qwen2.5:7b-instruct` |
| `OLLAMA_CLOUD_MODEL` | `models/ollama_model.py:32`, `config/settings.py:25`, `ollama_tool.py:149-152` | `gpt-oss:120b-cloud` |
| `OLLAMA_API_KEY` | `models/ollama_model.py:45`, `ollama_tool.py:147` | `"ollama"` / `""` |
| `OLLAMA_LOCAL_MODEL` | `ollama_tool.py:154-157` | `llama3.1:8b` |
| `OLLAMA_TIMEOUT` | `ollama_tool.py:163-165` | `300` |
| `OPENAI_API_KEY`, `HUGGINGFACE_API_KEY`, `GOOGLE_API_KEY`, `MISTRAL_API_KEY`, `LLAMA3_API_KEY` | `config/settings.py` | various |

---

## 12. Running the harness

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

CLI (uses `config.json` defaults and `<root>/uploaded_data`):
```
python -c "from agent_harness.harness import run; run()"
```

Skip steps for testing:
```python
harness.run(card_id="t1", year="2024", skip_steps=["query_erp", "compare_values"])
```

**Outputs:**
- Excel report → `<output_dir>/<card_id>_<year>_sefa_analysis.xlsx`
- Audit trail JSON → `<meta_path>/audit_trail.json`
- Cross-run memory → `<meta_path>/harness_memory.json`
- Logs → `logs/harness.log` (and stdout)

---

## 13. Error handling & observability summary

- Every step wraps its body in `try/except`; on failure calls `rec.fail(exc)`,
  logs, and re-raises — `run()` then writes the audit trail and stops
  (remaining steps stay `pending`).
- All LLM calls are individually wrapped — failures only log a warning, never
  abort a step. The pipeline runs end-to-end (minus AI commentary, and minus
  whatever Issue #1 already disables) even with Ollama offline.
- Steps degrade gracefully when inputs are missing (`rec.skip(reason)`),
  e.g. step 4 skips if SEFA/TB/GL aren't all present; step 5's LLM portion
  only runs if step 4 produced `tb_filtered`/`gl_filtered`/`unique_gl_codes`.

---

## 14. `server.py` — where the agent harness actually runs in this tool

`agent_harness/` and `react_harness_ollama.py` are library/experimental code.
**The thing that is actually wired up and exercised by the running app is
`server.py`** (a Flask app, started with `app.run(host='0.0.0.0', port=8764)`
at `server.py:2074-2075` — this is the `"api"` server that
`react_harness_ollama.HarnessState.servers["api"]` (`react_harness_ollama.py:70-74`)
expects to spawn and monitor).

There are **four** distinct AI/agent integration points in `server.py`, only
the first of which calls into `agent_harness/`:

### 14.1 `/run_agent/<card_id>/<year>` — the real `SEFAHarness` invocation (`server.py:1153-1317`)

This is **the only place `SEFAHarness` is actually instantiated and run**.

- `HARNESS_STEP_LABELS` (`1159-1168`) — maps each `PIPELINE_STEPS` name to a
  `"Step-N: <Name>"` label, matching the legacy `/process` pipeline's
  `status.json` format so the existing UI status modal works unchanged for
  the agent pipeline too.
- `_write_harness_status(card_folder, state)` (`1171-1183`) — converts
  `state.steps` (a `dict[str, StepRecord]`) into
  `{"Step-N: <Name>": "Completed"/"Running"/...}` and writes it to
  `<card_folder>/status.json`.
- `run_agent(card_id, year)` (`1186-1317`), `POST /run_agent/<card_id>/<year>`:
  1. (`1201-1203`) Resolves `card_folder = uploaded_data/<card_id>/<year>/`;
     404s if it doesn't exist.
  2. (`1206-1219`) Reads optional `compliance_year` from the request body and
     `auditee_name`/`auditee_uei` from `<card_folder>/meta.json`.
  3. Defines `_run()` (`1221-1314`), executed in a **background thread**
     (`1316`) so the HTTP response (`{"started": true, ...}`, `1317`) returns
     immediately — the frontend then polls `GET /status/<card_id>/<year>`
     (`server.py:1135-1150`, returns the `status.json` written above).
  4. Inside `_run()`:
     - (`1224-1234`) **Loads pre-processed DataFrames from `.pkl` files**
       already produced by the legacy `/process` pipeline:
       `SEFA_1.pkl → sefa_df`, `TB_2.pkl → tb_df`, `PYTB_3.pkl → bb_df`,
       `GL_4.pkl → gl_df`, plus `py_report_5.pdf` / `2_Year_Previous_Report.pdf`.
     - (`1238-1242`) `harness = SEFAHarness(root=root)` then
       `harness._init_llm()` — instantiates the Ollama client up front (so any
       init failure surfaces immediately rather than lazily per-step).
     - (`1244-1264`) Builds an `AuditAgentState` with `meta_path=card_folder`
       and `output_dir=<card_folder>/result`, then **injects the pre-loaded
       DataFrames directly** (`state.sefa_df = sefa_df`, etc.) and sets
       `state.raw_files = {}`.
     - (`1266-1273`) Marks **steps 1 & 2 as already `completed`** via
       `state.record('load_documents').complete(...)` /
       `state.record('extract_tables').complete(...)` — `step_load_documents`
       and `step_extract_tables` are **never called** here because the data
       is already loaded from `.pkl`.
     - (`1275-1300`) Runs **steps 3-8 only**, calling each
       `harness.step_*` method directly in a loop, writing
       `_write_harness_status()` after every step. On any exception: logs via
       the `sefa_harness` logger, writes status, calls
       `harness.step_save_audit_trail(state)`, and breaks.
     - (`1302`) `harness._save_memory(state)`.
     - (`1304-1310`) Copies `state.excel_buffer` to
       `<card_folder>/result/SEFA_ANALYSIS.xlsx`.

  **Net effect**: `/run_agent` runs a **6-step subset** of the 8-step
  pipeline (`validate_totals → query_erp → compare_values → generate_report →
  save_audit_trail → return_result`), reusing data already extracted by an
  earlier (non-harness) `/process` step. Because of **Known Issue #1**, the
  `validate_totals`/`compare_values` pandas calculations
  (`expense_variance_df`, `beginning_balance_df`, `gr_dr_df`) still won't
  populate here either — only the LLM analyses, cash-receipt classification,
  and report generation actually produce output.

### 14.2 `/agent_detect_headers/<card_id>/<year>/<slot>` (`server.py:1320-1415`)

**Bypasses `SEFAHarness` entirely** — calls `ModelFactory.get_model('ollama')`
(`1359-1360`) directly to ask the LLM to map raw spreadsheet columns (SEFA or
GL) to canonical target columns (`CFDA`, `FUND_CODE`, `GL_CODE`, `AMOUNT`,
etc.) and identify the header row, returning
`{"mapping": {...}, "header_row": int, "confidence": ..., "notes": ...}`.
Used by the upload UI to suggest column mappings before the legacy `/process`
pipeline runs.

### 14.3 `/agent_chat` (`server.py:1418-1525`)

**Also bypasses `SEFAHarness`** — a conversational assistant. Calls
`ModelFactory.get_model('ollama')` then `llm.chat(messages)`
(`1497-1509`, using `OllamaModel.chat` from `models/ollama_model.py:86-98`),
with a large system prompt (`1462-1494`) that defines an intent-classification
+ UI-action schema (`use_client`, `create_client`, `add_year`, `run_agent`,
`build_report`, `detect_headers`, etc.). The frontend dispatches the returned
`action` to the corresponding endpoint (e.g. an `action.type == "run_agent"`
response triggers a call to §14.1's `/run_agent`).

### 14.4 `_ollama_call()` helper + `/build_report`, `/query_report` (`server.py:1546-1559`, `1827-2071`)

- `_ollama_call(prompt, max_tokens)` (`1546-1559`) is a **third, independent**
  Ollama client — it builds its own `openai.OpenAI(base_url=..., api_key=...)`
  directly from env vars (duplicating logic already in
  `models/ollama_model.py`), rather than going through `ModelFactory`/`OllamaModel`.
- `/build_report/<card_id>/<year>` (`1827-2003`): reads
  `result/SEFA_ANALYSIS.xlsx` + `MAJOR_PROGRAMS.xlsx` via
  `_parse_result_files()` (`1562-…`), builds a large structured `data_summary`
  + prompt (`1860-1976`) instructing the LLM (as a "licensed CPA") to produce a
  full JSON audit report (`executive_summary`, `sections`, `recommendations`,
  etc.), calls `_ollama_call(prompt, max_tokens=6000)` (`1979`), and saves the
  result to `result/audit_report.json`.
- `/get_report/<card_id>/<year>` (`2006-2021`): returns the saved
  `audit_report.json`, or just chart data if the narrative hasn't been built.
- `/query_report/<card_id>/<year>` (`2024-2071`): free-form Q&A over the saved
  report / parsed Excel metrics via `_ollama_call(prompt, max_tokens=1024)`
  (`2068`).

### 14.5 Summary table — agent/LLM endpoints in `server.py`

| Endpoint | Lines | Uses `SEFAHarness`? | LLM access path |
|---|---|---|---|
| `POST /run_agent/<card_id>/<year>` | 1186-1317 | **Yes** — runs steps 3-8 | `harness._llm_ask()` → `OllamaModel` |
| `POST /agent_detect_headers/<card_id>/<year>/<slot>` | 1320-1415 | No | `ModelFactory.get_model('ollama')` directly |
| `POST /agent_chat` | 1418-1525 | No | `ModelFactory.get_model('ollama')` → `.chat()` |
| `POST /build_report/<card_id>/<year>` | 1827-2003 | No | `_ollama_call()` (own `OpenAI` client) |
| `GET /query_report/<card_id>/<year>` | 2024-2071 | No | `_ollama_call()` |
| `GET /status/<card_id>/<year>` | 1135-1150 | reads harness output | – (just reads `status.json`) |

---

## 15. Is the harness used by the AI Agent chat bot, or the manual process?

There are **two distinct pipelines** in the frontend (`index.html`), and only
one of them ever calls `SEFAHarness`.

| Pipeline | UI trigger | Frontend fn | Backend | Uses `SEFAHarness`? |
|---|---|---|---|---|
| **"Manual" pipeline** | "Process Files" button | `processFiles()` (`index.html:3494`) | WebSocket → `data_processor_server.py` (port 8765) → `ui.ui.SEFAProcessor` + `app.process_all_data` | **No** |
| **"AI Agent" pipeline** | "Run AI Agent" button | `runAgentPipeline()` (`index.html:5642-5682`) | `POST /run_agent` → `server.py:1186-1317` | **Yes** — the only caller of `SEFAHarness` |

### 15.1 The chat bot does NOT call `/run_agent` directly

`/agent_chat` (`server.py:1418-1525`, §14.3) can return
`action.type === "run_agent"` when it detects a "run analysis" intent. But the
frontend's handler for that action (`index.html:5611-5616`):

```js
else if (action.type === 'run_agent') {
  if (!currentCardId || !currentYear) {
    _agentAddMsg('No client/year selected. Navigate to a client and year first.', 'bot'); return;
  }
  await processFiles();
}
```

— calls **`processFiles()`**, i.e. the **manual** WebSocket pipeline, not
`runAgentPipeline()` / `SEFAHarness`.

### 15.2 The harness is reached from the manual flow only as a WS-failure fallback

If `processFiles()`'s WebSocket to `data_processor_server.py` (port 8765)
errors out or closes unexpectedly (`index.html:3651-3671`,
`ws.onerror` / `ws.onclose`), the frontend shows
*"Falling back to AI Agent pipeline…"* and calls `runAgentPipeline()` →
`/run_agent` → `SEFAHarness`.

### 15.3 Bottom line

- `SEFAHarness` is invoked from **exactly one place**: `POST /run_agent`
  (`server.py:1186-1317`), reached via:
  1. The **manual** "Run AI Agent" button (`runAgentPipeline()`) — a
     deliberate, explicit user action.
  2. An **automatic fallback** if the "Process Files" WebSocket pipeline
     dies mid-run.
- The **AI Agent chat bot's** "run analysis" intent routes to the **manual**
  `processFiles()`/WebSocket pipeline (`data_processor_server.py`), not to
  `SEFAHarness` — it only reaches the harness indirectly, via the same
  WS-failure fallback as #2 above.
- In other words: the chat bot and the "manual process" button both normally
  drive the **same non-harness pipeline**; the agent harness is a
  separate, parallel code path reached via its own button or as a safety net.
