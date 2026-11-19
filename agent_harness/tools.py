"""
agent_harness/tools.py -- tool/skill registry for the SEFA audit harness.

Each pipeline step (and the read-only 'query_previous_results' skill) is
described here as a Tool: a name, a short description for the LLM planner,
its dependencies, and whether it mutates AuditAgentState (vs. read-only).

`resolve_plan()` expands a requested list of tool names into an ordered,
dependency-complete execution plan.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from agent_harness.state import AuditAgentState

# ── Canonical execution order ───────────────────────────────────────────────
# All known tool names, in the order they must run relative to each other.
STEP_ORDER: list[str] = [
    "load_documents",
    "extract_tables",
    "validate_totals",
    "query_erp",
    "compare_values",
    "generate_report",
    "query_previous_results",
    "assess_major_programs",
    "save_audit_trail",
    "return_result",
]

# Backwards-compatible alias -- the original 8-step pipeline (no query skills).
_SKILL_STEPS = {"query_previous_results", "assess_major_programs"}
PIPELINE_STEPS: list[str] = [s for s in STEP_ORDER if s not in _SKILL_STEPS]


@dataclass
class Tool:
    name: str
    description: str
    depends_on: list[str] = field(default_factory=list)
    state_changing: bool = True


TOOL_REGISTRY: dict[str, Tool] = {
    "load_documents": Tool(
        name="load_documents",
        description="Discover SEFA, Trial Balance (TB), Beginning Balance (BB), "
        "General Ledger (GL), and audit report files in the client's upload folder.",
        depends_on=[],
    ),
    "extract_tables": Tool(
        name="extract_tables",
        description="Parse the discovered raw files into normalized pandas DataFrames "
        "(SEFA, TB, BB, GL) and run an LLM schema sanity-check on the column names.",
        depends_on=["load_documents"],
    ),
    "validate_totals": Tool(
        name="validate_totals",
        description="Cross-check SEFA vs Trial Balance expenditure totals (expense "
        "variance), reconcile beginning balances against the prior-year TB, and use "
        "the LLM to flag anomalies/compliance risks in the variance data.",
        depends_on=["extract_tables"],
    ),
    "query_erp": Tool(
        name="query_erp",
        description="Filter the General Ledger by the fund codes used in SEFA and by "
        "cash-receipt keywords (simulated ERP query); use the LLM to classify fund "
        "codes as federal vs. non-federal.",
        depends_on=["extract_tables"],
    ),
    "compare_values": Tool(
        name="compare_values",
        description="Calculate GR/(DR) (grant receipts vs. disbursements) per fund from "
        "SEFA + TB, and use the LLM to classify filtered GL entries as cash receipts "
        "for each fund.",
        depends_on=["query_erp"],
    ),
    "generate_report": Tool(
        name="generate_report",
        description="Build the SEFA analysis Excel workbook (expense variance, "
        "beginning balance, GR/(DR), cash receipts) and have the LLM write an "
        "executive summary of the findings.",
        depends_on=["validate_totals", "compare_values"],
    ),
    "save_audit_trail": Tool(
        name="save_audit_trail",
        description="Persist the full audit trail (step statuses, validation issues, "
        "LLM analysis, report path) to audit_trail.json.",
        depends_on=[],
    ),
    "return_result": Tool(
        name="return_result",
        description="Assemble and return the final structured result dict summarising "
        "this run (validation status, risk level, samples of each output table, "
        "report path, LLM analysis).",
        depends_on=[],
        state_changing=False,
    ),
    "query_previous_results": Tool(
        name="query_previous_results",
        description="Read-only: answer a free-text question about THIS HARNESS'S OWN "
        "previous run (its audit trail, harness memory, and/or audit report) -- "
        "without re-running any pipeline steps. Use this for questions about the "
        "status, steps, or validation issues of an earlier run of this tool, e.g. "
        "'did the last run pass validation?' or 'how many programs were tested?'.",
        depends_on=[],
        state_changing=False,
    ),
    "assess_major_programs": Tool(
        name="assess_major_programs",
        description="Determine each CFDA/ALN program's Type A or B classification, "
        "major-program testing thresholds, and the overall audit risk level. For "
        "clients with a prior analysis, reads the saved major-programs/risk results "
        "and prior-year audit report PDFs; for NEW clients with no prior analysis, "
        "computes the Type A/B classification and thresholds directly from the "
        "uploaded SEFA data. Use this for 'previous year' / 'last year' / 'prior "
        "year' questions, CFDA program type questions, Type A/B questions, major "
        "programs questions, and 'what was the risk level' questions.",
        depends_on=["extract_tables"],
    ),
}


def resolve_plan(requested: list[str], state: AuditAgentState) -> list[str]:
    """
    Expand `requested` tool names into a dependency-complete, canonically
    ordered execution plan against `state`.

    - Unknown tool names are dropped.
    - Dependencies already marked 'completed' in `state.steps` are skipped
      (unless they were explicitly requested, in which case they re-run).
    - If any state-changing tool is included, 'save_audit_trail' is
      auto-appended (if not already present).
    - 'return_result' is always auto-appended at the end (if not already
      present) so the response shape is consistent.
    """
    requested = [t for t in requested if t in TOOL_REGISTRY]

    resolved: set[str] = set()

    def _add(name: str, *, explicit: bool) -> None:
        if name in resolved:
            return
        tool = TOOL_REGISTRY[name]
        for dep in tool.depends_on:
            _add(dep, explicit=False)
        if not explicit:
            rec = state.steps.get(name)
            if rec is not None and rec.status == "completed":
                return
        resolved.add(name)

    for name in requested:
        _add(name, explicit=True)

    if any(TOOL_REGISTRY[n].state_changing for n in resolved):
        resolved.add("save_audit_trail")

    resolved.add("return_result")

    return [n for n in STEP_ORDER if n in resolved]


def apply_query_filters(state: AuditAgentState) -> None:
    """
    Narrow `state.sefa_df`/`tb_df`/`bb_df`/`gl_df` down to a single fund code
    and/or CFDA/ALN, per `state.query_filters` (e.g. {"fund_code": "100", "cfda":
    "93.778"}). No-op if `query_filters` is empty. Only filters on columns that
    are actually present in a given DataFrame.
    """
    filters = state.query_filters or {}
    fund = filters.get("fund_code")
    cfda = filters.get("cfda")
    if not fund and not cfda:
        return

    for attr in ("sefa_df", "tb_df", "bb_df", "gl_df"):
        df = getattr(state, attr)
        if df is None or df.empty:
            continue
        mask = pd.Series(True, index=df.index)
        matched = False
        if fund and "FUND_CODE" in df.columns:
            mask &= df["FUND_CODE"].astype(str).str.strip() == str(fund).strip()
            matched = True
        if cfda and "CFDA" in df.columns:
            mask &= df["CFDA"].astype(str).str.strip() == str(cfda).strip()
            matched = True
        if matched:
            setattr(state, attr, df[mask])
