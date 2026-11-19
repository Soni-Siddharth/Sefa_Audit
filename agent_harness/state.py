"""
AuditAgentState — shared data bag that flows through every pipeline step.

Each step reads what it needs and writes its outputs back here.
The harness saves a snapshot to audit_trail.json after each step.
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass, field
from typing import Any


@dataclass
class StepRecord:
    """Outcome of a single pipeline step."""
    name: str
    status: str = "pending"          # pending | running | completed | failed | skipped
    started_at: str = ""
    finished_at: str = ""
    error: str = ""
    summary: str = ""

    def start(self) -> None:
        self.status = "running"
        self.started_at = _now()

    def complete(self, summary: str = "") -> None:
        self.status = "completed"
        self.finished_at = _now()
        self.summary = summary

    def fail(self, error: str) -> None:
        self.status = "failed"
        self.finished_at = _now()
        self.error = str(error)

    def skip(self, reason: str = "") -> None:
        self.status = "skipped"
        self.summary = reason


def _now() -> str:
    return datetime.datetime.now().isoformat(timespec="seconds")


@dataclass
class AuditAgentState:
    """Central state object — one instance per pipeline run."""

    # ── Run metadata ──────────────────────────────────────────────────────────
    card_id: str = ""
    year: str = ""
    auditee_name: str = ""
    auditee_uei: str = ""
    compliance_year: str = ""
    meta_path: str = ""             # folder where per-client artefacts live
    output_dir: str = "results"

    # ── Step tracking ─────────────────────────────────────────────────────────
    steps: dict[str, StepRecord] = field(default_factory=dict)

    # ── Step 1 — load_documents ───────────────────────────────────────────────
    raw_files: dict[str, Any] = field(default_factory=dict)
    # keys: "sefa", "tb", "bb", "gl", "report1", "report2"

    # ── Step 2 — extract_tables ───────────────────────────────────────────────
    sefa_df: Any = None             # pd.DataFrame
    tb_df: Any = None
    bb_df: Any = None
    gl_df: Any = None
    report1_path: str = ""
    report2_path: str = ""

    # ── Step 3 — validate_totals ──────────────────────────────────────────────
    validation_passed: bool = False
    validation_issues: list[str] = field(default_factory=list)
    expense_variance_df: Any = None
    beginning_balance_df: Any = None
    sefa_major_df: Any = None

    # ── Step 4 — query_erp ───────────────────────────────────────────────────
    tb_filtered: Any = None         # GL codes matching cash/fund filter
    gl_filtered: Any = None         # keyword-filtered GL entries
    unique_gl_codes: Any = None
    unique_fund_codes: set = field(default_factory=set)

    # ── Step 5 — compare_values ───────────────────────────────────────────────
    gr_dr_df: Any = None
    cash_receipt_responses: dict = field(default_factory=dict)
    cash_receipt_time: float = 0.0

    # ── Step 6 — generate_report ──────────────────────────────────────────────
    excel_buffer: Any = None        # BytesIO for SEFA analysis workbook
    major_excel_buffer: Any = None  # BytesIO for risk/major-programs workbook
    report_path: str = ""

    # ── Step 7 — save_audit_trail ─────────────────────────────────────────────
    audit_trail_path: str = ""

    # ── Step 8 — return_result ────────────────────────────────────────────────
    final_result: dict = field(default_factory=dict)

    # ── LLM responses / AI analysis results ──────────────────────────────────
    llm_analysis: dict = field(default_factory=dict)

    # ── query_previous_results skill ──────────────────────────────────────────
    query_question: str = ""

    # ── query-scoping (fund/CFDA) extracted from the user's query ────────────
    query_filters: dict = field(default_factory=dict)   # e.g. {"fund_code": "100", "cfda": "93.778"}

    # ── Risk + Major programs (used by steps 3–6) ─────────────────────────────
    risk_level: str = "Low"
    risk_assessment_df: Any = None
    major_programs_result: dict = field(default_factory=dict)

    # ── Helpers ───────────────────────────────────────────────────────────────

    def init_steps(self, names: list[str]) -> None:
        self.steps = {n: StepRecord(name=n) for n in names}

    def record(self, step_name: str) -> StepRecord:
        if step_name not in self.steps:
            self.steps[step_name] = StepRecord(name=step_name)
        return self.steps[step_name]

    def to_audit_dict(self) -> dict:
        """Serialisable snapshot for the audit trail JSON."""
        return {
            "card_id": self.card_id,
            "year": self.year,
            "auditee_name": self.auditee_name,
            "compliance_year": self.compliance_year,
            "risk_level": self.risk_level,
            "validation_passed": self.validation_passed,
            "validation_issues": self.validation_issues,
            "cash_receipt_time_seconds": self.cash_receipt_time,
            "steps": {
                name: {
                    "status": rec.status,
                    "started_at": rec.started_at,
                    "finished_at": rec.finished_at,
                    "summary": rec.summary,
                    "error": rec.error,
                }
                for name, rec in self.steps.items()
            },
        }
