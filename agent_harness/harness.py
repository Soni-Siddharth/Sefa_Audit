"""
SEFAHarness -- full 8-step audit automation pipeline.

Pipeline steps
--------------
1.  load_documents   -- discover & load SEFA, TB, BB, GL files + audit reports
2.  extract_tables   -- parse raw files into normalised DataFrames
3.  validate_totals  -- cross-check SEFA x TB totals; flag anomalies via LLM
4.  query_erp        -- filter GL by fund / GL-code; apply cash-receipt keywords
5.  compare_values   -- GR/(DR) calc + LLM-driven cash-receipt classification
6.  generate_report  -- build Excel workbooks (SEFA analysis + risk/major programs)
7.  save_audit_trail -- persist audit trail JSON + step status to disk
8.  return_result    -- assemble and return the final structured result dict

Usage
-----
    from agent_harness.harness import SEFAHarness

    harness = SEFAHarness(root="d:/CODE/Sefa-Audit_new")
    result  = harness.run(
        card_id        = "client_001",
        year           = "2024",
        auditee_name   = "City of Example",
        compliance_year= "2024",
    )

Or from the command line:
    python -c "from agent_harness.harness import run; run()"
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
import time
import datetime
from io import BytesIO
from pathlib import Path
from typing import Any

import pandas as pd
from dotenv import load_dotenv

load_dotenv()

# ── logging ────────────────────────────────────────────────────────────────────
_ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
_log_dir = os.path.join(_ROOT_DIR, "logs")
os.makedirs(_log_dir, exist_ok=True)

log = logging.getLogger("sefa_harness")
if not log.handlers:
    log.setLevel(logging.INFO)
    _fh = logging.FileHandler(os.path.join(_log_dir, "harness.log"), mode="a")
    _fh.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
    log.addHandler(_fh)
    _sh = logging.StreamHandler(sys.stdout)
    _sh.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
    _sh.stream = open(sys.stdout.fileno(), mode="w", encoding="utf-8", buffering=1, closefd=False)
    log.addHandler(_sh)
    log.propagate = False

# ── project root on sys.path so existing modules import cleanly ────────────────
if _ROOT_DIR not in sys.path:
    sys.path.insert(0, _ROOT_DIR)

from agent_harness.state import AuditAgentState  # noqa: E402
from agent_harness.tools import PIPELINE_STEPS, resolve_plan, apply_query_filters  # noqa: E402

_CASH_MAP_KEYWORDS = [
    "cash and cash equivalent",
    "cash and investment",
    "cash and cash equivalents",
    "cash & cash equivalents",
    "cash and investments",
]


def _now() -> str:
    return datetime.datetime.now().isoformat(timespec="seconds")


_SEFA_COL_ALIASES: dict[str, list[str]] = {
    "CFDA":         ["cfda", "aln", "cfda number", "cfda#", "cfda no", "federal program", "program number", "alnno"],
    "FUND_CODE":    ["fund_code", "fund code", "fund", "fund no", "fund number", "fundcode", "fund id"],
    "EXPENDITURES": ["expenditures", "expenditure", "federal expenditures", "total expenditures", "amount", "total"],
    "PROGRAM_NAME": ["program_name", "program name", "program", "name", "federal program name"],
}
_GL_COL_ALIASES: dict[str, list[str]] = {
    "GL_CODE":        ["gl_code", "gl code", "account", "account number", "acct", "gl account", "gl#", "gl no"],
    "FUND_CODE":      ["fund_code", "fund code", "fund", "fund no", "fund number", "fundcode"],
    "AMOUNT":         ["amount", "debit", "credit", "balance", "net amount", "transaction amount"],
    "GL_DESCRIPTION": ["gl_description", "gl description", "description", "desc", "memo", "narrative", "account description"],
    "DATE":           ["date", "transaction date", "posting date", "entry date", "gl date"],
}


def _apply_col_aliases(df: pd.DataFrame, aliases: dict[str, list[str]]) -> pd.DataFrame:
    cols_lower = {c.strip().lower(): c for c in df.columns}
    rename_map: dict[str, str] = {}
    for target, candidates in aliases.items():
        if target not in df.columns:
            for alias in candidates:
                if alias.lower() in cols_lower:
                    rename_map[cols_lower[alias.lower()]] = target
                    break
    if rename_map:
        log.info("Auto-renaming columns: %s", rename_map)
        df = df.rename(columns=rename_map)
    return df


def _normalize_sefa_cols(df: pd.DataFrame) -> pd.DataFrame:
    return _apply_col_aliases(df, _SEFA_COL_ALIASES)


def _normalize_gl_cols(df: pd.DataFrame) -> pd.DataFrame:
    return _apply_col_aliases(df, _GL_COL_ALIASES)


def _read_major_programs_xlsx(path: str, cfda_filter: str | None = None) -> dict:
    """
    Parse the "Risk & Major Programs" sheet of a MAJOR_PROGRAMS.xlsx produced by
    a previous pipeline run. Extracts the overall "Risk Level" and the
    "Final Risk Assessment" section (CFDA -> Type A/B + Risk classification).

    Returns {"risk_level": str|None, "programs": [...], "matched_cfda": dict|None}.
    """
    df = pd.read_excel(path, sheet_name="Risk & Major Programs", header=None)

    risk_level = None
    final_start = None
    for i in range(len(df)):
        c0 = df.iat[i, 0]
        if not isinstance(c0, str):
            continue
        label = c0.strip().lower()
        if label == "risk level":
            val = df.iat[i, 1]
            risk_level = str(val).strip() if pd.notna(val) else None
        elif label == "final risk assessment":
            final_start = i

    programs: list[dict] = []
    if final_start is not None:
        i = final_start + 2  # skip section title row + column-header row
        while i < len(df):
            cfda_val = df.iat[i, 0]
            if pd.isna(cfda_val) or str(cfda_val).strip() == "":
                break
            exp_val = df.iat[i, 1] if df.shape[1] > 1 else None
            type_val = df.iat[i, 2] if df.shape[1] > 2 else None
            risk_val = df.iat[i, 3] if df.shape[1] > 3 else None
            programs.append({
                "cfda": str(cfda_val).strip(),
                "expenditures": exp_val if pd.notna(exp_val) else None,
                "type": str(type_val).strip() if pd.notna(type_val) else None,
                "risk": str(risk_val).strip() if pd.notna(risk_val) else None,
            })
            i += 1

    matched = None
    if cfda_filter:
        cfda_filter_s = str(cfda_filter).strip()
        for p in programs:
            if p["cfda"] == cfda_filter_s:
                matched = p
                break

    return {"risk_level": risk_level, "programs": programs, "matched_cfda": matched}


# ══════════════════════════════════════════════════════════════════════════════
class SEFAHarness:
    """Orchestrates the 8-step SEFA audit pipeline."""

    def __init__(self, root: str = None, config_path: str = None):
        self.root = root or _ROOT_DIR
        self.cfg = self._load_config(config_path)
        self.llm = None   # initialised lazily in run()

    # ── Config ─────────────────────────────────────────────────────────────────

    def _load_config(self, config_path: str = None) -> dict:
        path = config_path or os.path.join(self.root, "config.json")
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                cfg = json.load(f)
                log.info("[Config] Loaded from %s", path)
                return cfg
        log.info("[Config] config.json not found -- using defaults.")
        return {
            "data_dir": "uploaded_data",
            "output_dir": "results",
            "llm_model": "ollama",
            "batch_size": 20,
            "cash_keywords_file": "cash_recipts_key_words.csv",
        }

    # ── LLM init ───────────────────────────────────────────────────────────────

    def _init_llm(self):
        from factories.model_factory import ModelFactory
        model_name = self.cfg.get("llm_model", "ollama")
        log.info("[LLM] Initialising model: %s", model_name)
        self.llm = ModelFactory.get_model(model_name)
        log.info("[LLM] Model ready: %s", self.llm.__class__.__name__)

    def _llm_ask(self, prompt: str, as_json: bool = False) -> str:
        if self.llm is None:
            self._init_llm()
        if as_json and hasattr(self.llm, "predict_json"):
            return self.llm.predict_json(prompt)
        return self.llm.predict(prompt)

    # ══════════════════════════════════════════════════════════════════════════
    # Step 1 -- load_documents
    # ══════════════════════════════════════════════════════════════════════════

    def step_load_documents(self, state: AuditAgentState) -> None:
        """Discover uploaded files from meta_path and populate state.raw_files."""
        rec = state.record("load_documents")
        rec.start()
        log.info("[Step 1] load_documents -- scanning %s", state.meta_path)
        try:
            folder = state.meta_path or os.path.join(
                self.root, self.cfg.get("data_dir", "uploaded_data")
            )
            if not os.path.isdir(folder):
                raise FileNotFoundError(f"Input folder not found: {folder}")

            found: dict[str, str] = {}
            for fname in os.listdir(folder):
                lower = fname.lower()
                fpath = os.path.join(folder, fname)
                if "sefa" in lower and lower.endswith((".xlsx", ".xls", ".csv")):
                    found.setdefault("sefa", fpath)
                elif (lower.startswith("tb") or "trial_bal" in lower) and lower.endswith(
                    (".xlsx", ".xls", ".csv")
                ):
                    found.setdefault("tb", fpath)
                elif (lower.startswith("bb") or "begin" in lower) and lower.endswith(
                    (".xlsx", ".xls", ".csv")
                ):
                    found.setdefault("bb", fpath)
                elif (lower.startswith("gl") or "general_ledger" in lower) and lower.endswith(
                    (".xlsx", ".xls", ".csv")
                ):
                    found.setdefault("gl", fpath)
                elif "report" in lower and lower.endswith(".pdf"):
                    if "report1" not in found:
                        found["report1"] = fpath
                    elif "report2" not in found:
                        found["report2"] = fpath

            state.raw_files = found
            log.info("[Step 1] Files found: %s", list(found.keys()))
            rec.complete(f"Located {len(found)} file(s): {', '.join(found.keys())}")
        except Exception as exc:
            rec.fail(exc)
            log.error("[Step 1] FAILED -- %s", exc)
            raise

    # ══════════════════════════════════════════════════════════════════════════
    # Step 2 -- extract_tables
    # ══════════════════════════════════════════════════════════════════════════

    def step_extract_tables(self, state: AuditAgentState) -> None:
        """Parse raw files into normalised DataFrames."""
        rec = state.record("extract_tables")
        rec.start()
        log.info("[Step 2] extract_tables")
        try:
            rf = state.raw_files

            def _read(path: str) -> pd.DataFrame:
                return pd.read_csv(path) if path.endswith(".csv") else pd.read_excel(path)

            if "sefa" in rf:
                state.sefa_df = _read(rf["sefa"])
                log.info("[Step 2] SEFA: %s rows", len(state.sefa_df))
            if "tb" in rf:
                state.tb_df = _read(rf["tb"])
                log.info("[Step 2] TB: %s rows", len(state.tb_df))
            if "bb" in rf:
                state.bb_df = _read(rf["bb"])
                log.info("[Step 2] BB: %s rows", len(state.bb_df))
            if "gl" in rf:
                state.gl_df = _read(rf["gl"])
                log.info("[Step 2] GL: %s rows", len(state.gl_df))

            state.report1_path = rf.get("report1", "")
            state.report2_path = rf.get("report2", "")

            # Auto-normalize column names to canonical form
            state.sefa_df = _normalize_sefa_cols(state.sefa_df)  if state.sefa_df is not None else None
            state.gl_df   = _normalize_gl_cols(state.gl_df)      if state.gl_df   is not None else None

            # LLM schema sanity-check
            if state.sefa_df is not None and self.llm is not None:
                cols = {
                    "SEFA": state.sefa_df.columns.tolist(),
                    "TB": state.tb_df.columns.tolist() if state.tb_df is not None else [],
                    "GL": state.gl_df.columns.tolist() if state.gl_df is not None else [],
                }
                prompt = (
                    "You are an audit data expert. Given these column names, identify missing "
                    "required columns for a SEFA audit (CFDA, FUND_CODE, GL_CODE, AMOUNT, "
                    'EXPENDITURES). Return JSON: {"issues": ["..."], "ok": true/false}.\n\n'
                    f"Columns: {json.dumps(cols)}"
                )
                try:
                    state.llm_analysis["schema_check"] = self._llm_ask(prompt, as_json=True)
                except Exception as e:
                    log.warning("[Step 2] LLM schema check skipped: %s", e)

            rec.complete(
                f"SEFA={len(state.sefa_df) if state.sefa_df is not None else 0}, "
                f"TB={len(state.tb_df) if state.tb_df is not None else 0}, "
                f"GL={len(state.gl_df) if state.gl_df is not None else 0}"
            )
        except Exception as exc:
            rec.fail(exc)
            log.error("[Step 2] FAILED -- %s", exc)
            raise

    # ══════════════════════════════════════════════════════════════════════════
    # Step 3 -- validate_totals
    # ══════════════════════════════════════════════════════════════════════════

    def step_validate_totals(self, state: AuditAgentState) -> None:
        """Cross-check SEFA vs TB expenditure totals; LLM flags anomalies."""
        rec = state.record("validate_totals")
        rec.start()
        log.info("[Step 3] validate_totals")
        try:
            if state.sefa_df is None or state.tb_df is None:
                rec.skip("SEFA or TB data not available.")
                return

            # Ensure columns are normalized (guards against pre-loaded PKL files)
            state.sefa_df = _normalize_sefa_cols(state.sefa_df)
            state.gl_df   = _normalize_gl_cols(state.gl_df) if state.gl_df is not None else None

            def _norm(c):
                if pd.isna(c):
                    return []
                return [
                    str(int(float(x))) if x.strip().replace(".", "", 1).isdigit() else x.strip()
                    for x in re.split(r"[,/&]", str(c))
                ]

            sefa_proc = state.sefa_df.copy()
            sefa_proc = sefa_proc[sefa_proc["CFDA"].astype(str).str.strip() != ""]
            sefa_proc["Normalized_Fund"] = sefa_proc["FUND_CODE"].apply(_norm)

            try:
                from ui.ui import SEFAProcessor
                processor = SEFAProcessor()
                exp_var, sefa_major = processor.calculate_expense_variance(
                    sefa=sefa_proc, tb=state.tb_df
                )
                state.expense_variance_df = exp_var
                state.sefa_major_df = sefa_major
            except Exception as e:
                log.warning("[Step 3] calculate_expense_variance: %s", e)
                state.validation_issues.append(f"Expense variance error: {e}")

            try:
                if state.bb_df is not None:
                    from ui.ui import SEFAProcessor
                    processor = SEFAProcessor()
                    state.beginning_balance_df = processor.calculate_beginning_balance(
                        sefa=sefa_proc, bb=state.bb_df
                    )
            except Exception as e:
                log.warning("[Step 3] calculate_beginning_balance: %s", e)
                state.validation_issues.append(f"Beginning balance error: {e}")

            # Detect non-zero variance rows
            if state.expense_variance_df is not None and not state.expense_variance_df.empty:
                for col in state.expense_variance_df.columns:
                    if "var" in col.lower() or "diff" in col.lower():
                        n = (
                            pd.to_numeric(state.expense_variance_df[col], errors="coerce")
                            .fillna(0)
                            .abs()
                            .gt(0.01)
                            .sum()
                        )
                        if n:
                            state.validation_issues.append(
                                f"{n} line(s) with non-zero variance in '{col}'"
                            )

            state.validation_passed = len(state.validation_issues) == 0

            # LLM anomaly analysis
            if state.expense_variance_df is not None and self.llm is not None:
                sample = state.expense_variance_df.head(20).to_dict(orient="records")
                prompt = (
                    "You are a senior government auditor. Review this SEFA expense-variance "
                    "sample and identify anomalies or compliance risks. Return JSON: "
                    '{"anomalies": [{"cfda": "...", "issue": "..."}], '
                    '"overall_risk": "Low|Medium|High"}.\n\n'
                    f"Data: {json.dumps(sample, default=str)}"
                )
                try:
                    state.llm_analysis["variance_anomalies"] = self._llm_ask(prompt, as_json=True)
                except Exception as e:
                    log.warning("[Step 3] LLM anomaly analysis skipped: %s", e)

            rec.complete(
                f"passed={state.validation_passed}, issues={len(state.validation_issues)}"
            )
        except Exception as exc:
            rec.fail(exc)
            log.error("[Step 3] FAILED -- %s", exc)
            raise

    # ══════════════════════════════════════════════════════════════════════════
    # Step 4 -- query_erp
    # ══════════════════════════════════════════════════════════════════════════

    def step_query_erp(self, state: AuditAgentState) -> None:
        """Filter GL data by fund codes and cash-receipt keywords (simulated ERP query)."""
        rec = state.record("query_erp")
        rec.start()
        log.info("[Step 4] query_erp")
        try:
            if state.sefa_df is None or state.tb_df is None or state.gl_df is None:
                rec.skip("Missing SEFA / TB / GL data.")
                return

            def _norm_str(code):
                try:
                    return str(int(float(str(code).strip())))
                except (ValueError, TypeError):
                    return str(code).strip()

            tb = state.tb_df.dropna(subset=["FUND_CODE", "GL_CODE"]).copy()
            gl = state.gl_df.dropna(subset=["FUND_CODE", "GL_CODE"]).copy()
            for df in (tb, gl):
                df["FUND_CODE"] = df["FUND_CODE"].apply(_norm_str)
                df["GL_CODE"] = df["GL_CODE"].astype(float).astype(str)

            def _norm_fund(c):
                if pd.isna(c):
                    return []
                return [
                    str(int(float(x))) if x.strip().replace(".", "", 1).isdigit() else x.strip()
                    for x in re.split(r"[,/]", str(c))
                ]

            sefa_copy = state.sefa_df.copy()
            sefa_copy["Normalized_Fund"] = sefa_copy["FUND_CODE"].apply(_norm_fund)
            state.unique_fund_codes = {
                str(c) for codes in sefa_copy["Normalized_Fund"] for c in codes
            }
            log.info("[Step 4] Unique fund codes: %s", state.unique_fund_codes)

            # Filter TB to cash map descriptions
            tb_f = tb[tb["FUND_CODE"].isin(state.unique_fund_codes)]
            if "MAP DESCRIPTION" in tb_f.columns:
                kw_pat = "|".join(_CASH_MAP_KEYWORDS)
                tb_f = tb_f[
                    tb_f["MAP DESCRIPTION"].astype(str).str.contains(kw_pat, case=False, na=False)
                ]
            state.tb_filtered = tb_f
            state.unique_gl_codes = tb_f["GL_CODE"].unique()

            # Keyword filter on GL_DESCRIPTION
            kw_file = os.path.join(
                self.root, self.cfg.get("cash_keywords_file", "cash_recipts_key_words.csv")
            )
            keywords: list[str] = []
            if os.path.exists(kw_file):
                kdf = pd.read_csv(kw_file)
                keywords = kdf.iloc[:, 0].dropna().str.strip().str.lower().tolist()

            gl_copy = gl.drop(columns=["Credit"], errors="ignore")
            if keywords and "GL_DESCRIPTION" in gl_copy.columns:
                pattern = "|".join(rf"\b{re.escape(k)}\b" for k in keywords if k)
                mask = gl_copy["GL_DESCRIPTION"].astype(str).str.contains(
                    pattern, case=False, na=False, regex=True
                )
                state.gl_filtered = gl_copy[mask].drop_duplicates()
            else:
                state.gl_filtered = gl_copy

            log.info("[Step 4] TB filtered=%s, GL filtered=%s", len(tb_f), len(state.gl_filtered))

            # LLM: classify fund codes as federal vs local
            if self.llm is not None:
                funds = sorted(state.unique_fund_codes)[:30]
                prompt = (
                    "You are a federal audit expert. Classify these fund codes as federal grant "
                    "programs vs local/state funds. Return JSON: "
                    '{"federal": ["..."], "non_federal": ["..."], "uncertain": ["..."]}.\n\n'
                    f"Fund codes: {funds}"
                )
                try:
                    state.llm_analysis["fund_classification"] = self._llm_ask(
                        prompt, as_json=True
                    )
                except Exception as e:
                    log.warning("[Step 4] LLM fund classification skipped: %s", e)

            rec.complete(
                f"TB={len(tb_f)}, GL={len(state.gl_filtered)}, "
                f"unique GL codes={len(state.unique_gl_codes)}"
            )
        except Exception as exc:
            rec.fail(exc)
            log.error("[Step 4] FAILED -- %s", exc)
            raise

    # ══════════════════════════════════════════════════════════════════════════
    # Step 5 -- compare_values
    # ══════════════════════════════════════════════════════════════════════════

    def step_compare_values(self, state: AuditAgentState) -> None:
        """GR/(DR) calculation + LLM cash-receipt classification per fund."""
        rec = state.record("compare_values")
        rec.start()
        log.info("[Step 5] compare_values")
        t0 = time.time()
        try:
            # GR/(DR)
            if state.sefa_df is not None and state.tb_df is not None:
                try:
                    from ui.ui import SEFAProcessor

                    def _n(c):
                        if pd.isna(c):
                            return []
                        return [
                            str(int(float(x))) if x.strip().replace(".", "", 1).isdigit() else x.strip()
                            for x in re.split(r"[,/&]", str(c))
                        ]

                    sp = state.sefa_df.copy()
                    sp = sp[sp["CFDA"].astype(str).str.strip() != ""]
                    sp["Normalized_Fund"] = sp["FUND_CODE"].apply(_n)
                    state.gr_dr_df = SEFAProcessor().calculate_gr_dr_tb(sefa=sp, tb=state.tb_df)
                    log.info("[Step 5] GR/(DR): %s rows", len(state.gr_dr_df))
                except Exception as e:
                    log.warning("[Step 5] GR/(DR) failed: %s", e)

            # LLM cash-receipt classification
            if (
                state.tb_filtered is not None
                and state.gl_filtered is not None
                and state.unique_gl_codes is not None
                and self.llm is not None
            ):
                self._run_cash_receipt_llm(state)

            state.cash_receipt_time = time.time() - t0
            rec.complete(
                f"GR/DR rows={len(state.gr_dr_df) if state.gr_dr_df is not None else 0}, "
                f"cash-receipt funds={len(state.cash_receipt_responses)}, "
                f"time={state.cash_receipt_time:.1f}s"
            )
        except Exception as exc:
            rec.fail(exc)
            log.error("[Step 5] FAILED -- %s", exc)
            raise

    def _run_cash_receipt_llm(self, state: AuditAgentState) -> None:
        """Batch-classify GL entries as cash receipts using the Ollama LLM."""
        def _norm(c):
            if pd.isna(c):
                return []
            return [
                int(x.strip()) if x.strip().isdigit() else x.strip()
                for x in re.split(r"[,/]", str(c))
            ]

        sefa_c = state.sefa_df.copy()
        sefa_c["Normalized_Fund"] = sefa_c["FUND_CODE"].apply(_norm)
        sefa_c = sefa_c[["Normalized_Fund", "CFDA"]]

        batch_size = int(self.cfg.get("batch_size", 20))
        gl = state.gl_filtered.copy()
        gl["AMOUNT"] = pd.to_numeric(gl["AMOUNT"], errors="coerce")
        prompt_tpl = self._load_cash_prompt()
        headers = {
            "SEFA_Headers": sefa_c.columns.tolist(),
            "GL_Headers": gl.columns.tolist(),
        }
        all_responses: dict = {}

        for fund in state.tb_filtered["FUND_CODE"].unique():
            fund_key = str(fund)
            gl_fund = gl[
                (gl["FUND_CODE"] == fund_key)
                & gl["GL_CODE"].isin(state.unique_gl_codes)
                & (gl["AMOUNT"] > 0)
            ]
            gl_data = gl_fund.values.tolist()
            if not gl_data:
                continue

            # CFDA lookup
            target_cfda = "NA"
            fund_str = str(fund).strip()
            matches = sefa_c[
                sefa_c["Normalized_Fund"].apply(
                    lambda x: fund_str in [str(i).strip() for i in x]
                    if isinstance(x, list)
                    else fund_str == str(x).strip()
                )
            ]
            if not matches.empty:
                for col in ["CFDA", "cfda", "ALN", "aln"]:
                    if col in matches.columns:
                        target_cfda = str(matches.iloc[0][col])
                        break

            sefa_data = matches.values.tolist()
            tb_data = state.tb_filtered[state.tb_filtered["FUND_CODE"] == fund].values.tolist()
            responses: list[str] = []
            i = 0
            while i < len(gl_data):
                batch = gl_data[i : i + batch_size]
                try:
                    prompt = prompt_tpl.format(
                        sefa_headers=headers["SEFA_Headers"],
                        gl_headers=headers["GL_Headers"],
                        sefa_data=sefa_data,
                        gl_data=batch,
                        cash_receipt_keywords=[],
                        target_cfda=target_cfda,
                    )
                    raw = self._llm_ask(prompt, as_json=True).strip()
                    if "```json" in raw:
                        raw = raw.split("```json", 1)[-1].rsplit("```", 1)[0].strip()
                    responses.append(raw)
                    log.info("[Step 5] Fund %s batch %d: done.", fund, i)
                except Exception as e:
                    log.warning("[Step 5] Fund %s batch %d failed: %s", fund, i, e)
                    responses.append("[]")
                i += batch_size
            all_responses[fund] = responses

        state.cash_receipt_responses = all_responses

    def _load_cash_prompt(self) -> str:
        path = os.path.join(self.root, "prompts.md")
        try:
            with open(path, "r") as f:
                content = f.read()
            m = re.search(r"## cash_prompt\n(.*?)(?=##|\Z)", content, re.DOTALL)
            if m:
                return m.group(1).strip()
        except FileNotFoundError:
            pass
        return (
            "You are an auditor reviewing GL entries for federal grant CFDA: {target_cfda}. "
            "SEFA headers: {sefa_headers}. SEFA data: {sefa_data}. "
            "GL headers: {gl_headers}. GL data: {gl_data}. "
            "Cash-receipt keywords: {cash_receipt_keywords}. "
            'Return JSON array: [{{"GL_CODE": ..., "Relevant": true/false, "Reason": "..."}}]'
        )

    # ══════════════════════════════════════════════════════════════════════════
    # Step 6 -- generate_report
    # ══════════════════════════════════════════════════════════════════════════

    def step_generate_report(self, state: AuditAgentState) -> None:
        """Build Excel output workbooks and save to results/."""
        rec = state.record("generate_report")
        rec.start()
        log.info("[Step 6] generate_report")
        try:
            out_dir = os.path.join(
                self.root, state.output_dir or self.cfg.get("output_dir", "results")
            )
            os.makedirs(out_dir, exist_ok=True)

            cash_df = self._build_cash_df(state)

            try:
                sys.path.insert(0, os.path.join(self.root, "New folder", "main"))
                from app import generate_sefa_excel_output  # type: ignore
            except ImportError:
                # Inline minimal fallback so the step doesn't crash if app is unavailable
                def generate_sefa_excel_output(**kwargs):  # type: ignore
                    from openpyxl import Workbook
                    wb = Workbook()
                    ws = wb.active
                    ws.title = "SEFA ANALYSIS"
                    ws.append(["Auditee:", kwargs.get("auditee_name", "")])
                    buf = BytesIO()
                    wb.save(buf)
                    buf.seek(0)
                    return buf

            sefa_buf: BytesIO = generate_sefa_excel_output(
                sefa_analysis_df=state.gr_dr_df,
                tb_expenses_df=state.expense_variance_df,
                pytb_df=state.beginning_balance_df,
                cash_df=cash_df,
                auditee_name=state.auditee_name,
            )
            state.excel_buffer = sefa_buf

            fname = f"{state.card_id or 'audit'}_{state.year}_sefa_analysis.xlsx"
            out_path = os.path.join(out_dir, fname)
            with open(out_path, "wb") as f:
                f.write(sefa_buf.getvalue())
            state.report_path = out_path
            log.info("[Step 6] Workbook saved: %s", out_path)

            # LLM executive summary
            if self.llm is not None:
                summary_input = {
                    "auditee": state.auditee_name,
                    "year": state.year,
                    "validation_passed": state.validation_passed,
                    "issues": state.validation_issues,
                    "risk": state.risk_level,
                }
                prompt = (
                    "You are a CPA writing an executive summary for a SEFA audit. "
                    "Write a concise (3-5 sentence) plain-language summary of key findings "
                    "and recommended next steps based on this data.\n\n"
                    f"Data: {json.dumps(summary_input, default=str)}"
                )
                try:
                    state.llm_analysis["executive_summary"] = self._llm_ask(prompt)
                except Exception as e:
                    log.warning("[Step 6] Executive summary skipped: %s", e)

            rec.complete(f"Saved {out_path}")
        except Exception as exc:
            rec.fail(exc)
            log.error("[Step 6] FAILED -- %s", exc)
            raise

    def _build_cash_df(self, state: AuditAgentState):
        rows: list[dict] = []
        for fund, responses in state.cash_receipt_responses.items():
            for resp in responses:
                try:
                    parsed = json.loads(resp)
                    if isinstance(parsed, list):
                        for item in parsed:
                            if isinstance(item, dict) and item.get("Relevant"):
                                item["FUND_CODE"] = fund
                                rows.append(item)
                except (json.JSONDecodeError, TypeError):
                    pass
        return pd.DataFrame(rows) if rows else None

    # ══════════════════════════════════════════════════════════════════════════
    # Step 7 -- save_audit_trail
    # ══════════════════════════════════════════════════════════════════════════

    def step_save_audit_trail(self, state: AuditAgentState) -> None:
        """Persist full audit trail JSON to meta_path/audit_trail.json."""
        rec = state.record("save_audit_trail")
        rec.start()
        log.info("[Step 7] save_audit_trail")
        try:
            out_dir = state.meta_path or os.path.join(
                self.root, self.cfg.get("data_dir", "uploaded_data")
            )
            os.makedirs(out_dir, exist_ok=True)
            trail_path = os.path.join(out_dir, "audit_trail.json")

            trail = state.to_audit_dict()
            trail["llm_analysis"] = {
                k: (v[:500] if isinstance(v, str) else v)
                for k, v in state.llm_analysis.items()
            }
            trail["report_path"] = state.report_path

            with open(trail_path, "w", encoding="utf-8") as f:
                json.dump(trail, f, indent=2, default=str)

            state.audit_trail_path = trail_path
            log.info("[Step 7] Audit trail: %s", trail_path)
            rec.complete(f"Saved {trail_path}")
        except Exception as exc:
            rec.fail(exc)
            log.error("[Step 7] FAILED -- %s", exc)
            raise

    # ══════════════════════════════════════════════════════════════════════════
    # Step 8 -- return_result
    # ══════════════════════════════════════════════════════════════════════════

    def step_return_result(self, state: AuditAgentState) -> dict:
        """Assemble and return the final structured result dict."""
        rec = state.record("return_result")
        rec.start()
        log.info("[Step 8] return_result")

        def _head(df, n=5):
            if df is None or (isinstance(df, pd.DataFrame) and df.empty):
                return None
            return df.head(n).to_dict(orient="records")

        result = {
            "card_id": state.card_id,
            "year": state.year,
            "auditee_name": state.auditee_name,
            "compliance_year": state.compliance_year,
            "validation_passed": state.validation_passed,
            "validation_issues": state.validation_issues,
            "risk_level": state.risk_level,
            "expense_variance_sample": _head(state.expense_variance_df),
            "beginning_balance_sample": _head(state.beginning_balance_df),
            "gr_dr_sample": _head(state.gr_dr_df),
            "cash_receipt_funds": list(state.cash_receipt_responses.keys()),
            "cash_receipt_time_seconds": round(state.cash_receipt_time, 2),
            "llm_analysis": state.llm_analysis,
            "report_path": state.report_path,
            "audit_trail_path": state.audit_trail_path,
            "steps": {n: r.status for n, r in state.steps.items()},
        }
        state.final_result = result
        rec.complete("Result assembled.")
        log.info("[Step 8] Pipeline complete. Report: %s", state.report_path)
        return result

    # ══════════════════════════════════════════════════════════════════════════
    # Skill -- query_previous_results (read-only)
    # ══════════════════════════════════════════════════════════════════════════

    def step_query_previous_results(self, state: AuditAgentState) -> None:
        """Read-only: answer a free-text question using saved results from
        previous runs (current-run LLM analysis, audit report, audit trail,
        harness memory). Does not modify pipeline state."""
        rec = state.record("query_previous_results")
        rec.start()
        question = (state.query_question or "").strip()
        log.info("[Skill] query_previous_results -- %r", question)
        try:
            if not question:
                rec.skip("No question provided.")
                return

            context_parts: list[str] = []

            if state.llm_analysis:
                context_parts.append(
                    f"CURRENT RUN ANALYSIS:\n{json.dumps(state.llm_analysis, default=str)[:3000]}"
                )

            out_dir = os.path.join(
                self.root, state.output_dir or self.cfg.get("output_dir", "results")
            )
            report_path = os.path.join(out_dir, "audit_report.json")
            if os.path.exists(report_path):
                with open(report_path, "r", encoding="utf-8") as f:
                    report = json.load(f)
                report = {k: v for k, v in report.items() if k != "_chart_data"}
                context_parts.append(f"SAVED AUDIT REPORT:\n{json.dumps(report, default=str)[:4000]}")

            meta_dir = state.meta_path or os.path.join(
                self.root, self.cfg.get("data_dir", "uploaded_data")
            )
            trail_path = os.path.join(meta_dir, "audit_trail.json")
            if os.path.exists(trail_path):
                with open(trail_path, "r", encoding="utf-8") as f:
                    trail = json.load(f)
                context_parts.append(f"AUDIT TRAIL:\n{json.dumps(trail, default=str)[:3000]}")

            mem_path = os.path.join(meta_dir, "harness_memory.json")
            if os.path.exists(mem_path):
                with open(mem_path, "r", encoding="utf-8") as f:
                    mem = json.load(f)
                mem_key = f"{state.card_id}_{state.year}"
                if mem_key in mem:
                    context_parts.append(f"HARNESS MEMORY:\n{json.dumps(mem[mem_key], default=str)[:1500]}")

            if not context_parts:
                rec.skip("No previous results found (no audit trail, memory, or report).")
                state.llm_analysis["query_answer"] = (
                    "I couldn't find any previous results for this audit -- "
                    "try running the analysis first."
                )
                return

            prompt = (
                "You are a CPA answering questions about a SEFA audit. "
                "Use ONLY the data provided below. Be specific -- cite actual CFDA codes, "
                "dollar amounts, and fund codes where relevant.\n\n"
                f"{chr(10).join(context_parts)}\n\n"
                f"QUESTION: {question}\n\n"
                "Answer in 2-5 clear, professional sentences. If the exact answer is not "
                "in the data, say so."
            )
            answer = self._llm_ask(prompt)
            state.llm_analysis["query_answer"] = answer.strip() if isinstance(answer, str) else answer
            rec.complete("Answered from saved results.")
        except Exception as exc:
            rec.fail(exc)
            log.error("[Skill] query_previous_results FAILED -- %s", exc)

    # ══════════════════════════════════════════════════════════════════════════
    # Skill -- assess_major_programs (CFDA Type A/B, major programs, risk level)
    # ══════════════════════════════════════════════════════════════════════════

    def step_assess_major_programs(self, state: AuditAgentState) -> None:
        """
        Determine each CFDA's Type A/B classification, major-program risk
        determination, and the overall audit risk level for the prior year.

        Tier 1 (existing client): parse an already-existing MAJOR_PROGRAMS.xlsx
        (produced by a previous run of the legacy pipeline).

        Tier 2 (new client -- no MAJOR_PROGRAMS.xlsx yet): compute the Type A/B
        classification and testing thresholds directly from the loaded SEFA data
        via RiskQA.typeAB (pure calculation, no external services), and
        best-effort attempt the legacy assess_risk PDF-based risk level. Wrapped
        so any failure degrades to a skip rather than aborting the plan.
        """
        rec = state.record("assess_major_programs")
        rec.start()
        log.info("[Skill] assess_major_programs")
        question = (state.query_question or "").strip()
        cfda_filter = (state.query_filters or {}).get("cfda")

        try:
            out_dir = os.path.join(
                self.root, state.output_dir or self.cfg.get("output_dir", "results")
            )
            major_path = os.path.join(out_dir, "MAJOR_PROGRAMS.xlsx")
            found_data = False

            if os.path.exists(major_path):
                parsed = _read_major_programs_xlsx(major_path, cfda_filter=cfda_filter)
                state.risk_level = parsed["risk_level"] or state.risk_level
                state.major_programs_result = parsed
                found_data = True
                rec.complete(
                    f"Parsed {major_path}: risk_level={parsed['risk_level']}, "
                    f"{len(parsed['programs'])} program(s)."
                )
            else:
                risk_from_pdfs = None
                if (
                    state.report1_path and state.report2_path
                    and os.path.exists(state.report1_path)
                    and os.path.exists(state.report2_path)
                ):
                    try:
                        from app import assess_risk

                        year1 = year2 = None
                        if state.compliance_year:
                            cy = int(state.compliance_year)
                            year1, year2 = cy - 1, cy - 2

                        risk_result = assess_risk(
                            state.auditee_name,
                            year1,
                            year2,
                            state.report1_path,
                            state.report2_path,
                            state.sefa_df,
                            auditee_uei=state.auditee_uei,
                        )
                        if isinstance(risk_result, dict) and "error" not in risk_result:
                            risk_from_pdfs = risk_result.get("risk")
                            state.risk_assessment_df = risk_result
                    except Exception as exc:
                        log.warning(
                            "[Skill] assess_major_programs: live risk assessment "
                            "unavailable: %s", exc
                        )

                if risk_from_pdfs:
                    state.risk_level = risk_from_pdfs
                    found_data = True

                computed = self._compute_major_programs_live(state, cfda_filter)
                if computed:
                    state.major_programs_result = computed
                    found_data = True

                if computed:
                    source = (
                        "prior-year FAC risk level + live SEFA Type A/B thresholds"
                        if risk_from_pdfs
                        else "live SEFA Type A/B thresholds (no prior-year FAC risk "
                        "data available -- run the full audit pipeline for that)"
                    )
                    rec.complete(
                        f"Computed from {source}: risk_level={state.risk_level}, "
                        f"{len(computed['programs'])} program(s)."
                    )
                elif risk_from_pdfs:
                    rec.complete(f"Computed live risk level from prior-year reports: {state.risk_level}")
                else:
                    rec.skip("No major-programs analysis, prior-year report PDFs, or SEFA data available.")

            if question:
                if found_data:
                    context = {
                        "risk_level": state.risk_level,
                        "major_programs": state.major_programs_result,
                    }
                    prompt = (
                        "You are a CPA answering questions about a SEFA audit's prior-year "
                        "risk assessment and major programs. Use ONLY the data below -- cite "
                        "actual CFDA codes, Type A/B classifications, and risk levels.\n\n"
                        f"DATA:\n{json.dumps(context, default=str)[:4000]}\n\n"
                        f"QUESTION: {question}\n\n"
                        "Answer in 2-5 clear, professional sentences. If listing multiple "
                        "programs, group them with a short bold label per group (e.g. "
                        "'**Type A:**') followed by a '- ' bullet list, one program per line. "
                        "Do not use markdown tables. If the exact answer is not in the data, "
                        "say so."
                    )
                    answer = self._llm_ask(prompt)
                    state.llm_analysis["query_answer"] = (
                        answer.strip() if isinstance(answer, str) else answer
                    )
                else:
                    state.llm_analysis["query_answer"] = (
                        "I don't have prior-year major-programs or risk-level data for "
                        "this client/year."
                    )
        except Exception as exc:
            rec.fail(exc)
            log.error("[Skill] assess_major_programs FAILED -- %s", exc)

    def _compute_major_programs_live(self, state: AuditAgentState, cfda_filter: str | None = None) -> dict | None:
        """
        Compute each CFDA's Type A/B classification and the Type A/B testing
        thresholds directly from `state.sefa_df`, using the pure calculations in
        RiskQA.typeAB (no network/API/Java dependencies). Returns None if SEFA
        data isn't available or doesn't have the required columns.
        """
        if state.sefa_df is None or state.sefa_df.empty:
            return None
        try:
            from RiskQA.typeAB import process_df, threshold_for_type, identify_typeA_typeB, amount_to_be_tested
        except Exception as exc:
            log.warning("[Skill] assess_major_programs: RiskQA.typeAB import failed: %s", exc)
            return None

        sefa = _normalize_sefa_cols(state.sefa_df.copy())
        if "CFDA" not in sefa.columns or "EXPENDITURES" not in sefa.columns:
            return None

        try:
            grouped, total_federal_exp = process_df(sefa)
        except Exception as exc:
            log.warning("[Skill] assess_major_programs: process_df failed: %s", exc)
            return None

        if not total_federal_exp or total_federal_exp <= 0:
            return None

        threshold = threshold_for_type(total_federal_exp)
        type_b_major_floor = threshold * 0.25  # Uniform Guidance 25% of Type A threshold

        programs: list[dict] = []
        for _, row in grouped.iterrows():
            cfda = str(row["CFDA"]).strip()
            exp = float(row["EXPENDITURES"])
            type_ab = identify_typeA_typeB(exp, threshold)
            programs.append({
                "cfda": cfda,
                "expenditures": exp,
                "type": type_ab,
                "major_b_candidate": type_ab == "B" and exp > type_b_major_floor,
            })

        risk_level = state.risk_level or "Low"
        matched = None
        if cfda_filter:
            cfda_filter_s = str(cfda_filter).strip()
            for p in programs:
                if p["cfda"] == cfda_filter_s:
                    matched = p
                    break

        return {
            "risk_level": risk_level,
            "total_federal_expenditures": total_federal_exp,
            "type_a_threshold": threshold,
            "type_b_major_floor": type_b_major_floor,
            "amount_to_be_tested": amount_to_be_tested(risk_level, total_federal_exp),
            "programs": programs,
            "matched_cfda": matched,
            "source": "computed_live_from_sefa",
        }

    # ══════════════════════════════════════════════════════════════════════════
    # Main entry-point
    # ══════════════════════════════════════════════════════════════════════════

    def run(
        self,
        card_id: str = "",
        year: str = "",
        auditee_name: str = "",
        auditee_uei: str = "",
        compliance_year: str = "",
        meta_path: str = "",
        output_dir: str = "",
        skip_steps: list[str] = None,
    ) -> dict:
        """
        Execute the full 8-step pipeline.

        Parameters
        ----------
        card_id, year, auditee_name, auditee_uei, compliance_year
            Client / audit metadata.
        meta_path
            Folder containing uploaded data files. Defaults to <root>/<data_dir>.
        output_dir
            Where Excel reports are written. Defaults to <root>/results.
        skip_steps
            Step names to skip, e.g. ["query_erp"] for unit testing.
        """
        skip_steps = skip_steps or []

        state = AuditAgentState(
            card_id=card_id,
            year=year,
            auditee_name=auditee_name,
            auditee_uei=auditee_uei,
            compliance_year=compliance_year,
            meta_path=meta_path or os.path.join(
                self.root, self.cfg.get("data_dir", "uploaded_data")
            ),
            output_dir=output_dir or self.cfg.get("output_dir", "results"),
        )
        state.init_steps(PIPELINE_STEPS)

        try:
            self._init_llm()
        except Exception as exc:
            log.warning("[Harness] LLM init failed (%s) -- continuing without LLM.", exc)

        log.info(
            "[Harness] Starting pipeline -- card_id=%s, year=%s, auditee=%s",
            card_id, year, auditee_name,
        )

        step_fns = self._step_fns()

        for step_name in PIPELINE_STEPS:
            if step_name in skip_steps:
                state.record(step_name).skip("Explicitly skipped.")
                log.info("[Harness] '%s' skipped.", step_name)
                continue
            log.info("[Harness] --- %s ---", step_name)
            try:
                result = step_fns[step_name](state)
                if step_name == "return_result" and result is not None:
                    state.final_result = result
            except Exception as exc:
                log.error("[Harness] '%s' raised: %s -- aborting.", step_name, exc)
                try:
                    self.step_save_audit_trail(state)
                except Exception:
                    pass
                break

        self._save_memory(state)
        return state.final_result

    def _step_fns(self) -> dict:
        """Mapping of every known tool/skill name to its bound step method."""
        return {
            "load_documents":         self.step_load_documents,
            "extract_tables":          self.step_extract_tables,
            "validate_totals":         self.step_validate_totals,
            "query_erp":                self.step_query_erp,
            "compare_values":           self.step_compare_values,
            "generate_report":          self.step_generate_report,
            "query_previous_results":   self.step_query_previous_results,
            "assess_major_programs":    self.step_assess_major_programs,
            "save_audit_trail":         self.step_save_audit_trail,
            "return_result":            self.step_return_result,
        }

    def _compute_expense_variance_rows(self, state: AuditAgentState) -> list[dict] | None:
        """
        Pull the exact computed figures (SEFA expenditures, TB balance, variance)
        for the CFDA/fund in state.query_filters from state.expense_variance_df --
        this is the "tool calculation" half of answering an expense-variance
        question.

        Returns None if expense_variance_df is empty/unavailable or no rows match
        the requested fund/CFDA filters.
        """
        df = state.expense_variance_df
        if df is None or df.empty:
            return None

        filters = state.query_filters or {}
        fund = filters.get("fund_code")
        cfda = filters.get("cfda")

        def _fund_matches(value, target: str) -> bool:
            parts = re.split(r"[,/&]", str(value))
            return any(p.strip() == str(target).strip() for p in parts)

        rows = df
        if cfda:
            rows = rows[rows["CFDA"].astype(str).str.strip() == str(cfda).strip()]
        if fund:
            rows = rows[rows["FUND_CODE"].apply(lambda v: _fund_matches(v, fund))]

        if rows.empty:
            return None

        var_col = "Variances(EXPENDITURES- TB)"
        return [
            {
                "cfda": row["CFDA"],
                "fund_code": row["FUND_CODE"],
                "sefa_expenditures": float(row["EXPENDITURES"]),
                "tb_balance": float(row["TB_Balance"]),
                "variance": float(row[var_col]),
            }
            for _, row in rows.iterrows()
        ]

    def _format_expense_variance(self, rows: list[dict]) -> str:
        """Deterministic fallback phrasing for _compute_expense_variance_rows() output."""
        return " ".join(
            f"The expense variance for CFDA {r['cfda']} at fund {r['fund_code']} is "
            f"${r['variance']:,.2f}, as the SEFA expense is ${r['sefa_expenditures']:,.2f} "
            f"and the TB expense is ${r['tb_balance']:,.2f}."
            for r in rows
        )

    def _compute_cash_receipt_rows(self, state: AuditAgentState) -> dict | None:
        """
        Pull the GL entries that compare_values's LLM step classified as federal
        cash receipts (state.cash_receipt_responses, via _build_cash_df), scoped
        to state.query_filters, and total their amounts -- this is the "tool
        calculation" half of answering a cash-receipt question.

        Returns None if no cash-receipt classification has run yet, or no
        classified entries match the requested fund/CFDA.
        """
        cash_df = self._build_cash_df(state)
        if cash_df is None or cash_df.empty:
            return None

        filters = state.query_filters or {}
        fund = filters.get("fund_code")
        cfda = filters.get("cfda")

        rows = cash_df
        if fund and "FUND_CODE" in rows.columns:
            rows = rows[rows["FUND_CODE"].astype(str).str.strip() == str(fund).strip()]
        if cfda and "CFDA" in rows.columns:
            rows = rows[rows["CFDA"].astype(str).str.strip() == str(cfda).strip()]

        if rows.empty:
            return None

        def _to_amount(v) -> float:
            try:
                return float(re.sub(r"[^0-9.\-]", "", str(v)) or 0)
            except ValueError:
                return 0.0

        amounts = rows["Amount"].apply(_to_amount) if "Amount" in rows.columns else pd.Series([0.0] * len(rows))
        entries = [
            {
                "cfda": row.get("CFDA"),
                "fund_code": row.get("FUND_CODE"),
                "gl_code": row.get("GL_CODE"),
                "description": row.get("Description"),
                "amount": amt,
            }
            for (_, row), amt in zip(rows.iterrows(), amounts)
        ]

        return {"total": round(float(amounts.sum()), 2), "entries": entries, "filters": filters}

    def _format_cash_receipts(self, data: dict) -> str:
        """Deterministic fallback phrasing for _compute_cash_receipt_rows() output."""
        filters = data["filters"]
        scope = [s for s in (
            f"CFDA {filters['cfda']}" if filters.get("cfda") else None,
            f"fund {filters['fund_code']}" if filters.get("fund_code") else None,
        ) if s]
        scope_str = " and ".join(scope) if scope else "the requested scope"
        n = len(data["entries"])
        return (
            f"The total cash receipts for {scope_str} are ${data['total']:,.2f}, "
            f"based on {n} GL entr{'y' if n == 1 else 'ies'} classified as cash receipts."
        )

    def _answer_scoped_question(self, state: AuditAgentState) -> None:
        """
        For a chat-driven scoped query (state.query_question set), synthesize a
        direct, human-readable answer in state.llm_analysis["query_answer"] from
        whatever DataFrames the executed plan computed (expense variance, beginning
        balance, GR/(DR), validation issues), scoped to state.query_filters.

        No-op if there's no question, an answer was already produced by a skill
        step (e.g. assess_major_programs / query_previous_results), or there's no
        relevant data to draw from.
        """
        question = (state.query_question or "").strip()
        if not question or state.llm_analysis.get("query_answer"):
            return

        # If this run generated the full report, let the existing "Done. Ran: ... ->
        # Show Report" flow handle it instead of synthesizing a text answer.
        report_step = state.steps.get("generate_report")
        if report_step is not None and report_step.status == "completed":
            return

        question_norm = question.lower().replace("-", " ")

        # For cash-receipt questions: the tool pulls the GL entries compare_values's
        # LLM step already classified as federal cash receipts and totals them, then
        # the LLM phrases the final sentence from that data.
        if any(k in question_norm for k in ("cash receipt", "cash inflow")):
            data = self._compute_cash_receipt_rows(state)
            if data:
                prompt = (
                    "You are a CPA answering a question about a SEFA audit's cash-receipt "
                    "classification (GL entries already identified as federal cash receipts). "
                    "The figures below were computed by the audit tool -- use them EXACTLY as "
                    "given, do not recompute or alter any number. Respond in plain prose only "
                    "-- do not include JSON, code blocks, or raw data structures.\n\n"
                    f"DATA:\n{json.dumps(data, default=str)}\n\n"
                    f"QUESTION: {question}\n\n"
                    "Answer in 1-3 clear, professional sentences stating the total cash "
                    "receipts, using the exact dollar figure from the data above."
                )
                try:
                    answer = self._llm_ask(prompt)
                    answer = answer.strip() if isinstance(answer, str) else None
                except Exception as exc:
                    log.warning("[Harness] cash-receipt LLM phrasing failed: %s", exc)
                    answer = None
                state.llm_analysis["query_answer"] = answer or self._format_cash_receipts(data)
                return

        # For expense-variance questions: the tool computes the exact figures
        # (SEFA expenditure, TB balance, variance), then the LLM phrases the
        # final sentence from that data -- falling back to a fixed template if
        # the LLM is unavailable or fails.
        if any(k in question_norm for k in ("variance", "expense", "expenditure")):
            rows = self._compute_expense_variance_rows(state)
            if rows:
                prompt = (
                    "You are a CPA answering a question about a SEFA audit's expense "
                    "variance. The figures below were computed by the audit tool -- "
                    "use them EXACTLY as given, do not recompute or alter any number.\n\n"
                    f"DATA:\n{json.dumps(rows, default=str)}\n\n"
                    f"QUESTION: {question}\n\n"
                    "Answer in 1-2 clear, professional sentences stating the variance, "
                    "the SEFA expense, and the TB expense, using the exact dollar "
                    "figures from the data above."
                )
                try:
                    answer = self._llm_ask(prompt)
                    answer = answer.strip() if isinstance(answer, str) else None
                except Exception as exc:
                    log.warning("[Harness] expense-variance LLM phrasing failed: %s", exc)
                    answer = None
                state.llm_analysis["query_answer"] = answer or self._format_expense_variance(rows)
                return

        context: dict = {}
        if state.query_filters:
            context["filters"] = state.query_filters
        if state.expense_variance_df is not None and not state.expense_variance_df.empty:
            context["expense_variance"] = state.expense_variance_df.head(20).to_dict(orient="records")
        if state.beginning_balance_df is not None and not state.beginning_balance_df.empty:
            context["beginning_balance"] = state.beginning_balance_df.head(20).to_dict(orient="records")
        if state.gr_dr_df is not None and not state.gr_dr_df.empty:
            context["gr_dr"] = state.gr_dr_df.head(20).to_dict(orient="records")
        if state.validation_issues:
            context["validation_issues"] = state.validation_issues

        if not context:
            return

        prompt = (
            "You are a CPA answering a question about a SEFA audit's analysis results. "
            "Use ONLY the data below -- cite the actual figures, CFDA codes, and fund "
            "codes involved. Respond in plain prose only -- do not include JSON, code "
            "blocks, or raw data structures in your answer.\n\n"
            f"DATA:\n{json.dumps(context, default=str)[:4000]}\n\n"
            f"QUESTION: {question}\n\n"
            "Answer in 1-3 clear, professional sentences with the specific figure(s) "
            "requested. If the exact answer is not in the data, say so."
        )
        try:
            answer = self._llm_ask(prompt)
            state.llm_analysis["query_answer"] = answer.strip() if isinstance(answer, str) else answer
        except Exception as exc:
            log.warning("[Harness] _answer_scoped_question: LLM call failed: %s", exc)

    def run_tools(
        self,
        state: AuditAgentState,
        requested_tools: list[str],
        question: str = "",
        progress_cb=None,
        filters: dict | None = None,
    ) -> dict:
        """
        Execute a planned subset of tools/skills against `state`.

        `requested_tools` is expanded into a dependency-complete, canonically
        ordered plan via `resolve_plan()` (auto-includes prerequisites,
        save_audit_trail, and return_result). `progress_cb(state)`, if given,
        is called after each tool -- e.g. to write a status file for polling.
        `filters`, if given (e.g. {"fund_code": "100", "cfda": "93.778"}), scopes
        sefa_df/tb_df/bb_df/gl_df to that fund/CFDA before any tool runs.
        """
        if self.llm is None:
            try:
                self._init_llm()
            except Exception as exc:
                log.warning("[Harness] LLM init failed (%s) -- continuing without LLM.", exc)

        state.query_question = question
        state.query_filters = filters or {}
        apply_query_filters(state)
        plan_steps = resolve_plan(requested_tools, state)
        log.info("[Harness] run_tools plan: %s", plan_steps)

        # Any pre-recorded steps (e.g. via state.init_steps()) that aren't part
        # of this plan would otherwise stay "pending" forever, which would make
        # status.json never look "done" to a polling client -- mark them skipped.
        plan_set = set(plan_steps)
        for name, rec in state.steps.items():
            if name not in plan_set and rec.status == "pending":
                rec.skip("Not part of this plan.")

        if progress_cb is not None:
            try:
                progress_cb(state)
            except Exception as exc:
                log.warning("[Harness] progress_cb failed: %s", exc)

        step_fns = self._step_fns()

        for step_name in plan_steps:
            if step_name not in state.steps:
                state.record(step_name)
            log.info("[Harness] --- %s ---", step_name)
            try:
                result = step_fns[step_name](state)
                if step_name == "return_result" and result is not None:
                    state.final_result = result
            except Exception as exc:
                log.error("[Harness] '%s' raised: %s -- aborting.", step_name, exc)
                try:
                    self.step_save_audit_trail(state)
                except Exception:
                    pass
                break
            if progress_cb is not None:
                try:
                    progress_cb(state)
                except Exception as exc:
                    log.warning("[Harness] progress_cb failed: %s", exc)

        try:
            self._answer_scoped_question(state)
        except Exception as exc:
            log.warning("[Harness] _answer_scoped_question failed: %s", exc)

        self._save_memory(state)
        if state.final_result:
            state.final_result["executed_tools"] = plan_steps
        return state.final_result

    def plan_and_run(self, state: AuditAgentState, query: str, progress_cb=None) -> dict:
        """
        Use the LLM (with deterministic fallback) to decide which tools/skills
        to run for `query` against `state`, then execute them via `run_tools()`.

        The returned dict includes a "plan" key with the planner's decision
        (selected tools, reasoning, and any direct answer/question).
        """
        if self.llm is None:
            try:
                self._init_llm()
            except Exception as exc:
                log.warning("[Harness] LLM init failed (%s) -- continuing without LLM.", exc)

        from agent_harness.planner import plan as _plan
        decision = _plan(query, state, llm=self.llm)
        log.info("[Harness] Plan for %r: %s", query, decision)

        if not decision.get("tools") and decision.get("direct_answer"):
            state.llm_analysis["query_answer"] = decision["direct_answer"]
            result = self.step_return_result(state)
            self._save_memory(state)
            result["executed_tools"] = []
            result["plan"] = decision
            return result

        result = self.run_tools(
            state,
            decision.get("tools", []),
            question=decision.get("question") or query,
            progress_cb=progress_cb,
            filters=decision.get("filters", {}),
        )
        result["plan"] = decision
        return result

    def _save_memory(self, state: AuditAgentState) -> None:
        mem_dir = state.meta_path or os.path.join(
            self.root, self.cfg.get("data_dir", "uploaded_data")
        )
        os.makedirs(mem_dir, exist_ok=True)
        mem_path = os.path.join(mem_dir, "harness_memory.json")
        try:
            existing: dict = {}
            if os.path.exists(mem_path):
                with open(mem_path, "r") as f:
                    existing = json.load(f)
            existing[f"{state.card_id}_{state.year}"] = {
                "auditee_name": state.auditee_name,
                "last_run": _now(),
                "validation_passed": state.validation_passed,
                "risk_level": state.risk_level,
                "report_path": state.report_path,
                "steps": {n: r.status for n, r in state.steps.items()},
            }
            with open(mem_path, "w") as f:
                json.dump(existing, f, indent=2, default=str)
        except Exception as exc:
            log.warning("[Harness] Memory snapshot failed: %s", exc)


# ── Module-level entry-point ───────────────────────────────────────────────────

def run():
    """Entry point referenced in manifest.json. Usable from CLI."""
    root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    harness = SEFAHarness(root=root)
    result = harness.run()
    print(json.dumps(result, indent=2, default=str))
    return result


if __name__ == "__main__":
    run()
