# -------------------------------------------------------------
# agent_harness/react_harness_ollama.py  –  ReAct loop powered by Ollama
# -------------------------------------------------------------
import asyncio
import json
import logging
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

# ollama_tool.py lives at project root — add root to sys.path so import works
# regardless of where Python is invoked from.
ROOT   = Path(__file__).resolve().parent.parent   # Sefa-Audit_new/
PYTHON = sys.executable                            # same venv interpreter

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ollama_tool import ollama_chat  # noqa: E402  (import after path fix)

# ── logging ───────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(name)s  %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("sefa_react_ollama")


# ── Helper: run a shell command synchronously ────────────────────────────────
def run_bash(command: str, timeout: int = 0) -> dict:
    """Run *command* and return {stdout, stderr, rc}."""
    proc = subprocess.Popen(
        command, shell=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        out, err = proc.communicate(timeout=timeout if timeout else None)
    except subprocess.TimeoutExpired:
        proc.kill()
        out, err = proc.communicate()
        return {"stdout": out, "stderr": err, "rc": -1, "timeout": True}
    return {"stdout": out, "stderr": err, "rc": proc.returncode, "timeout": False}


# ── Helper: async tail -F log watcher ────────────────────────────────────────
async def tail_file(path: Path, stop_event: asyncio.Event):
    """Async generator — yields new lines appended to *path*."""
    last_pos = 0
    while not stop_event.is_set():
        if path.exists():
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                f.seek(last_pos)
                for line in f:
                    yield line.rstrip("\n")
                last_pos = f.tell()
        await asyncio.sleep(0.5)


# ── Core state object ─────────────────────────────────────────────────────────
class HarnessState:
    def __init__(self, root: Path):
        self.root = root
        self.servers = {
            "api": {
                "script": str(root / "server.py"),
                "port":   8764,
                "log":    root / "logs" / "api.log",
            },
            "processor": {
                "script": str(root / "data_processor_server.py"),
                "port":   8765,
                "log":    root / "logs" / "proc.log",
            },
        }
        self.procs:        dict[str, subprocess.Popen] = {}
        self.stage         = "init"
        self.finished      = False
        self.approved      = False
        self.retry_counts: dict[str, int] = {}
        self.max_retries   = 3
        self.report_path:  Path | None = None
        # Rolling context fed to Ollama so it can reason from observations
        self.observations: list[str] = []

    # ── Build prompt for Ollama ───────────────────────────────────────────────
    def build_prompt(self) -> str:
        recent = "\n".join(self.observations[-10:]) if self.observations else "(none yet)"
        return f"""You are an autonomous SEFA audit-pipeline orchestrator.

Current stage : "{self.stage}"
Recent events :
{recent}

Your task is to decide the single best next action.
Respond with ONLY a valid JSON object — no prose, no markdown fences — with exactly these keys:

  "action" : one of ["start_servers","monitor_logs","validate_output","ask_approval","finalize","noop"]
  "input"  : {{}}   (always an empty object for now)
  "thought": a one-sentence reason for your choice

Example:
{{"action":"monitor_logs","input":{{}},"thought":"Servers were just started; now watch logs for completion."}}
"""

    # ── Ask Ollama for the next action ────────────────────────────────────────
    def decide_next(self) -> dict:
        prompt = self.build_prompt()
        try:
            raw = ollama_chat(prompt)
        except RuntimeError as e:
            log.error("Ollama unreachable: %s — using deterministic fallback.", e)
            return self._fallback()

        # Strip accidental markdown fences if model ignores instructions
        clean = raw.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
        try:
            decision = json.loads(clean)
            if not all(k in decision for k in ("action", "input", "thought")):
                raise ValueError("Missing required keys")
            # Safety: if Ollama suggests an action that doesn't match the stage
            # logic at all, fall back rather than looping forever.
            valid_actions = {
                "start_servers", "monitor_logs", "validate_output",
                "ask_approval", "finalize", "noop",
            }
            if decision["action"] not in valid_actions:
                raise ValueError(f"Unknown action: {decision['action']}")
            return decision
        except Exception as e:
            log.error("Ollama returned malformed JSON: %s\nRaw: %s", e, raw)
            return self._fallback()

    def _fallback(self) -> dict:
        """Deterministic fallback — mirrors the rule-based harness."""
        mapping = {
            "init":     "start_servers",
            "monitor":  "monitor_logs",
            "validate": "validate_output",
            "approve":  "ask_approval",
            "finalize": "finalize",
        }
        action = mapping.get(self.stage, "noop")
        return {"action": action, "input": {}, "thought": f"fallback for stage={self.stage}"}

    def observe(self, msg: str):
        """Record an observation so Ollama gets richer context next turn."""
        self.observations.append(msg)
        log.info("OBS: %s", msg)


# ── Action: start servers ─────────────────────────────────────────────────────
async def start_servers(state: HarnessState):
    """Spawn server.py and data_processor_server.py as background processes."""
    log.info("Launching both servers …")
    os.makedirs(ROOT / "logs", exist_ok=True)

    for name, cfg in state.servers.items():
        # Kill any leftover process from a previous retry
        old = state.procs.get(name)
        if old and old.poll() is None:
            old.terminate()
            try:
                old.wait(timeout=3)
            except subprocess.TimeoutExpired:
                old.kill()

        log_fh = open(cfg["log"], "a", encoding="utf-8")
        proc   = subprocess.Popen(
            [PYTHON, cfg["script"]],
            cwd=str(ROOT),
            stdout=log_fh,
            stderr=log_fh,
        )
        state.procs[name] = proc
        msg = f"Spawned {name}  pid={proc.pid}  log={cfg['log']}"
        log.info(msg)
        state.observe(msg)

    await asyncio.sleep(2)   # grace period


# ── Action: monitor logs ──────────────────────────────────────────────────────
async def monitor_logs(state: HarnessState):
    """Tail both log files; advance to 'validate' on first PIPELINE DONE marker."""
    log.info("Monitoring logs …")
    stop_event = asyncio.Event()
    completed  = set()

    async def watch(name: str, cfg: dict):
        async for line in tail_file(cfg["log"], stop_event):
            log.info("[%s] %s", name, line)
            if "=== PIPELINE DONE ===" in line:
                completed.add(name)
                state.observe(f"{name} signaled PIPELINE DONE")
                stop_event.set()
                return
            # Detect unexpected server crash
            proc = state.procs.get(name)
            if proc and proc.poll() is not None:
                msg = f"{name} process died (rc={proc.returncode})"
                state.observe(msg)
                log.error(msg)
                stop_event.set()
                return

    await asyncio.gather(
        watch("api",       state.servers["api"]),
        watch("processor", state.servers["processor"]),
    )

    if completed:
        state.stage = "validate"
    else:
        state.observe("Monitor ended without completion — will retry.")
        state.stage = "init"


# ── Action: validate output ───────────────────────────────────────────────────
async def validate_output(state: HarnessState):
    """Find the most recently generated SEFA_ANALYSIS.xlsx and size-check it."""
    candidate = _find_latest_excel(state.root)

    if candidate is None:
        retries = state.retry_counts.get("validate", 0) + 1
        state.retry_counts["validate"] = retries
        msg = f"No Excel found (attempt {retries}/{state.max_retries})"
        state.observe(msg)
        log.warning(msg)
        if retries >= state.max_retries:
            log.error("Max retries reached — aborting.")
            state.finished = True
        else:
            state.stage = "init"
        return

    size = candidate.stat().st_size
    if size < 5_000:
        msg = f"Report too small ({size} bytes) — retrying"
        state.observe(msg)
        log.warning(msg)
        state.stage = "init"
        return

    state.report_path          = candidate
    state.retry_counts["validate"] = 0
    msg = f"Report valid: {candidate} ({size} bytes)"
    state.observe(msg)
    log.info(msg)
    state.stage = "approve"


def _find_latest_excel(root: Path) -> "Path | None":
    """Return the most recently modified SEFA_ANALYSIS.xlsx under uploaded_data/."""
    candidates = list(root.glob("uploaded_data/*/*/result/SEFA_ANALYSIS.xlsx"))
    if candidates:
        return max(candidates, key=lambda p: p.stat().st_mtime)
    fallback = root / "results" / "SEFA_ANALYSIS.xlsx"
    return fallback if fallback.exists() else None


# ── Action: ask approval ──────────────────────────────────────────────────────
async def ask_approval(state: HarnessState):
    """Prompt operator via console (blocking input() wrapped in executor)."""
    path = state.report_path or "unknown"
    print(f"\n{'='*60}\n  Report ready: {path}\n{'='*60}")
    answer = await asyncio.get_event_loop().run_in_executor(
        None, lambda: input("Approve final report? (y/n) ").strip().lower()
    )
    if answer == "y":
        state.approved = True
        state.stage    = "finalize"
        state.observe("User approved the report.")
    else:
        state.observe("User rejected the report — restarting pipeline.")
        log.info("Rejected — restarting.")
        state.retry_counts["validate"] = 0
        state.stage = "init"


# ── Action: finalize ──────────────────────────────────────────────────────────
async def finalize(state: HarnessState):
    """Copy approved report to finalized/ with a timestamp filename."""
    if not state.report_path or not state.report_path.exists():
        log.error("report_path missing at finalize — aborting.")
        state.finished = True
        return

    dst_dir = ROOT / "finalized"
    os.makedirs(dst_dir, exist_ok=True)
    dst = dst_dir / f"SEFA_{int(time.time())}.xlsx"
    shutil.copy2(state.report_path, dst)
    msg = f"Report saved to {dst}"
    state.observe(msg)
    log.info(msg)
    state.finished = True


# ── Main ReAct loop ───────────────────────────────────────────────────────────
def run():
    state = HarnessState(ROOT)

    async def loop():
        while not state.finished:
            decision = state.decide_next()
            log.info("THOUGHT : %s", decision["thought"])
            log.info("ACTION  : %s", decision["action"])
            action = decision["action"]

            if   action == "start_servers":   await start_servers(state);  state.stage = "monitor"
            elif action == "monitor_logs":    await monitor_logs(state)
            elif action == "validate_output": await validate_output(state)
            elif action == "ask_approval":    await ask_approval(state)
            elif action == "finalize":        await finalize(state)
            elif action == "noop":            await asyncio.sleep(1)
            else:
                log.error("Unknown action '%s' — stopping.", action)
                break

        log.info("=== Harness finished (approved=%s) ===", state.approved)

    asyncio.run(loop())


if __name__ == "__main__":
    run()