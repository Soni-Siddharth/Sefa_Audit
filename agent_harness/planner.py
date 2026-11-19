"""
agent_harness/planner.py -- decide which tools/skills to run for a free-text
user query.

`plan()` asks the LLM (if available) to pick a subset of tools from
TOOL_REGISTRY based on the user's query and the current pipeline state.
If the LLM is unreachable or returns something unusable, `_fallback_plan()`
does deterministic keyword matching instead.
"""

from __future__ import annotations

import json
import logging
import re

from agent_harness.state import AuditAgentState
from agent_harness.tools import PIPELINE_STEPS, TOOL_REGISTRY

log = logging.getLogger("sefa_harness")


def _state_summary(state: AuditAgentState) -> dict:
    return {
        "completed_steps": [
            name for name, rec in state.steps.items() if rec.status == "completed"
        ],
        "sefa_loaded": state.sefa_df is not None,
        "tb_loaded": state.tb_df is not None,
        "bb_loaded": state.bb_df is not None,
        "gl_loaded": state.gl_df is not None,
        "validation_passed": state.validation_passed,
        "risk_level": state.risk_level,
        "report_generated": bool(state.report_path),
    }


def _registry_description() -> str:
    lines = []
    for name in PIPELINE_STEPS + ["query_previous_results", "assess_major_programs"]:
        tool = TOOL_REGISTRY[name]
        deps = f" (depends on: {', '.join(tool.depends_on)})" if tool.depends_on else ""
        lines.append(f'- "{tool.name}"{deps}: {tool.description}')
    return "\n".join(lines)


def _build_prompt(query: str, state: AuditAgentState) -> str:
    return (
        "You are the planning module of a SEFA federal-audit automation agent. "
        "Given a user's request and the current pipeline state, decide which tools "
        "(from the list below) should run, in any order -- dependencies will be "
        "resolved automatically.\n\n"
        "Available tools:\n"
        f"{_registry_description()}\n\n"
        f"Current state: {json.dumps(_state_summary(state))}\n\n"
        f"User request: {query!r}\n\n"
        "Rules:\n"
        "- If the request asks to run the full audit/analysis, select all of: "
        f"{json.dumps(PIPELINE_STEPS)}.\n"
        "- If the request asks for only part of the analysis (e.g. 'just re-check "
        "cash receipts', 'revalidate totals', 'rebuild the report'), select only the "
        "relevant tool(s) -- their dependencies will be added automatically.\n"
        "- If the request asks about a specific fund or CFDA/ALN (e.g. 'expense "
        "variance for fund 100', 'beginning balance for CFDA 93.778', 'cash receipts "
        "for fund 200'), select only the relevant tool(s) AND extract the fund code "
        'and/or CFDA/ALN number into "filters" (e.g. {"fund_code": "100", "cfda": '
        'null}) so the analysis is scoped to just that fund/program.\n'
        "- If the request asks about a PREVIOUS YEAR / LAST YEAR / PRIOR YEAR -- e.g. "
        "'what was the risk level last year?', 'what type (A or B) is CFDA 14.85?', "
        "'what are the major programs?', 'is this a Type A or Type B program?' -- "
        'select only ["assess_major_programs"] and put the user\'s question into '
        '"question". This data comes from the prior-year audit report PDFs and the '
        "major-programs/risk analysis, NOT from this tool's own run history.\n"
        "- If the request is a QUESTION about THIS tool's own previous run/report "
        "(e.g. 'did the last run pass validation?', 'how many programs were tested "
        "in this run?'), select only "
        '["query_previous_results"] and put the user\'s question (verbatim or '
        'lightly cleaned up) into "question".\n'
        "- If you can answer the request directly without running any tool or "
        'looking anything up, leave "tools" empty and put your answer in '
        '"direct_answer".\n\n'
        "Return ONLY valid JSON, no markdown fences, in this exact shape:\n"
        '{"tools": ["..."], "reasoning": "<one sentence>", '
        '"direct_answer": null, "question": "", '
        '"filters": {"fund_code": null, "cfda": null}}'
    )


def _clean_json(raw: str) -> str:
    clean = raw.strip()
    if "```json" in clean:
        clean = clean.split("```json", 1)[-1].rsplit("```", 1)[0].strip()
    elif "```" in clean:
        clean = clean.split("```", 1)[-1].rsplit("```", 1)[0].strip()
    return clean


_FUND_RE = re.compile(r"fund\s*(?:code)?\s*#?\s*(\d+)", re.IGNORECASE)
_CFDA_RE = re.compile(r"(?:cfda|aln)(?:\s*(?:number|no|#))?\s*#?\s*([\d]+(?:\.[\d]+)?)", re.IGNORECASE)


def _extract_filters(query: str) -> dict:
    """Best-effort regex extraction of a fund code and/or CFDA/ALN number
    mentioned in `query`, e.g. 'expense variance for fund 100' or
    'beginning balance for CFDA 93.778'."""
    filters: dict = {}
    m = _FUND_RE.search(query)
    if m:
        filters["fund_code"] = m.group(1)
    m = _CFDA_RE.search(query)
    if m:
        filters["cfda"] = m.group(1)
    return filters


def _fallback_plan(query: str) -> dict:
    """Deterministic keyword-based plan, used when the LLM is unavailable
    or returns something we can't parse."""
    q = query.lower().replace("-", " ")
    filters = _extract_filters(query)

    full_run_kw = ["full", "all", "complete", "run analysis", "run audit", "run the audit", "run pipeline"]
    if any(k in q for k in full_run_kw):
        return {"tools": list(PIPELINE_STEPS), "reasoning": "Fallback: full pipeline requested.", "direct_answer": None, "question": "", "filters": filters}

    major_kw = [
        "previous year", "last year", "prior year", "previous audit", "last audit",
        "type a", "type b", "major program", "risk level", "risk assessment",
        "cfda type", "program type",
    ]
    if any(k in q for k in major_kw):
        return {"tools": ["assess_major_programs"], "reasoning": "Fallback: question about prior-year risk/major-programs.", "direct_answer": None, "question": query, "filters": filters}

    history_kw = ["previous run", "last run", "this run", "history", "earlier", "how many", "validation issue"]
    if any(k in q for k in history_kw):
        return {"tools": ["query_previous_results"], "reasoning": "Fallback: question about a previous run.", "direct_answer": None, "question": query, "filters": filters}

    if any(k in q for k in ["validate", "variance", "totals", "beginning balance"]):
        return {"tools": ["validate_totals"], "reasoning": "Fallback: validation/variance request.", "direct_answer": None, "question": "", "filters": filters}

    if any(k in q for k in ["cash receipt", "cash inflow", "gr/(dr)", "gr/dr", "gr (dr)", "disbursement", "compare"]):
        return {"tools": ["compare_values"], "reasoning": "Fallback: cash-receipt/GR-DR request.", "direct_answer": None, "question": "", "filters": filters}

    if any(k in q for k in ["erp", "general ledger", "gl ", "fund code"]):
        return {"tools": ["query_erp"], "reasoning": "Fallback: ERP/GL filter request.", "direct_answer": None, "question": "", "filters": filters}

    if any(k in q for k in ["report", "excel", "workbook", "generate"]):
        return {"tools": ["generate_report"], "reasoning": "Fallback: report-generation request.", "direct_answer": None, "question": "", "filters": filters}

    return {"tools": list(PIPELINE_STEPS), "reasoning": "Fallback: no specific match, defaulting to full pipeline.", "direct_answer": None, "question": "", "filters": filters}


def plan(query: str, state: AuditAgentState, llm=None) -> dict:
    """
    Decide which tools to run for `query` against `state`.

    Returns: {"tools": [...], "reasoning": str, "direct_answer": str|None,
              "question": str, "filters": dict}
    """
    if llm is not None:
        try:
            prompt = _build_prompt(query, state)
            if hasattr(llm, "predict_json"):
                raw = llm.predict_json(prompt)
            else:
                raw = llm.predict(prompt)

            decision = json.loads(_clean_json(raw))

            tools = decision.get("tools") or []
            if not isinstance(tools, list):
                raise ValueError("'tools' must be a list")
            tools = [t for t in tools if t in TOOL_REGISTRY]

            filters = decision.get("filters") or {}
            if not isinstance(filters, dict):
                filters = {}
            filters = {k: v for k, v in filters.items() if k in ("fund_code", "cfda") and v}
            if not filters:
                filters = _extract_filters(query)

            return {
                "tools": tools,
                "reasoning": str(decision.get("reasoning", "")),
                "direct_answer": decision.get("direct_answer"),
                "question": str(decision.get("question", "") or ""),
                "filters": filters,
            }
        except Exception as exc:
            log.warning("[Planner] LLM planning failed (%s) -- using fallback.", exc)

    return _fallback_plan(query)
