import asyncio
import websockets
import json
import os
import pandas as pd
from ui.ui import SEFAProcessor
import re
from app import process_all_data, generate_sefa_excel_output, generate_major_combined_excel, extract_json_from_response

# Store state for each connection
class ConnectionState:
    def __init__(self):
        self.meta = None
        self.files = {}
        self.expecting_file = None
        # Approval flow — holds pending cash receipt data awaiting user decision
        self.pending_cash_data = None
        self.pending_skipped_gl = []   # keyword-filtered rows the LLM skipped
        self.pending_results = None
        self.awaiting_approval = False
        self.has_rerun = False          # True after the first LLM re-run; 2nd rejection skips re-run


async def process_data(meta, files):
    """Run the full pipeline and return raw results (without saving Excel yet)."""
    print("\n--- Data Received at Processor Server ---")
    print("Meta:", json.dumps(meta, indent=2))
    print("Files received:", list(files.keys()))
    print("----------------------------------------\n")
    card_id = meta.get('cardId')
    year = meta.get('year')
    if card_id and year:
        try:
            results = _run_pipeline(card_id, year)
            return results
        except Exception as e:
            print(f"Error running pipeline: {e}")
            return {"error": str(e)}
    return {"error": "Missing cardId or year"}


def _run_pipeline(card_id, year, base_dir='uploaded_data'):
    """Run process_all_data and return structured results (without writing Excel)."""
    return extract_head_to_result(card_id, year, base_dir=base_dir, dry_run=True)


async def handler(websocket):
    state = ConnectionState()
    try:
        async for message in websocket:
            if isinstance(message, str):
                print(f"[Processor] Received TEXT message: {message[:200]} (length={len(message)})")
            else:
                print(f"[Processor] Received BINARY message of length {len(message)}")

            # ── Parse JSON or handle binary chunk ────────────────────────────
            try:
                msg = json.loads(message)
            except (json.JSONDecodeError, ValueError, UnicodeDecodeError):
                # Not JSON → binary file chunk
                if state.expecting_file:
                    state.files[state.expecting_file] = message
                    print(f"[Processor] Stored file: {state.expecting_file} (size={len(message)})")
                    state.expecting_file = None
                else:
                    await websocket.send(json.dumps({"error": "Unexpected binary data."}))
                continue   # skip the message-processing block below

            # ── Process the parsed JSON message ──────────────────────────────
            # ---- Per-entry decision response ----
            if state.awaiting_approval and 'entry_decisions' in msg:
                decisions          = msg['entry_decisions']   # [{id, decision}, ...]
                manually_added_ids = msg.get('manually_added', [])   # skipped GL indices chosen by user

                print(f"[Processor] Per-entry decisions: {len(decisions)} rows, "
                      f"{len(manually_added_ids)} manually added from skipped GL.")

                # Split LLM-identified rows into approved/rejected
                approved_ids = {d['id'] for d in decisions if d['decision'] == 'approved'}
                rejected_ids = {d['id'] for d in decisions if d['decision'] == 'rejected'}

                preview_rows  = state.pending_cash_data or []
                approved_rows = [preview_rows[i] for i in sorted(approved_ids) if i < len(preview_rows)]
                rejected_rows = [preview_rows[i] for i in sorted(rejected_ids) if i < len(preview_rows)]

                print(f"[Processor] Approved: {len(approved_rows)}, Rejected (will re-run): {len(rejected_rows)}")

                # ── Process manually-added skipped GL entries ──────────────────
                skipped_pool        = state.pending_skipped_gl or []
                manually_added_set  = set(manually_added_ids)
                manually_added_rows = [
                    skipped_pool[i] for i in manually_added_ids
                    if i < len(skipped_pool)
                ]
                # Always compute remaining unselected skipped entries — used both
                # for re-run rounds and the final-check round before saving.
                remaining_skipped_gl = [
                    row for i, row in enumerate(skipped_pool)
                    if i not in manually_added_set
                ]

                if manually_added_rows:
                    print(f"[Processor] User manually added {len(manually_added_rows)} skipped entries.")
                    _save_to_llm_memory(
                        manually_added_rows,
                        state.pipeline_card_id,
                        state.pipeline_year,
                    )

                # Accumulate approved rows across rounds (LLM-approved + manually added)
                if not hasattr(state, 'accumulated_approved'):
                    state.accumulated_approved = []
                state.accumulated_approved.extend(approved_rows)
                state.accumulated_approved.extend(manually_added_rows)

                if rejected_rows:
                    if not state.has_rerun:
                        # First rejection → run the LLM re-calculation once
                        rerun_rows = _rerun_rejected_entries(
                            rejected_rows,
                            state.accumulated_approved,
                            state.pending_results,
                            state.pipeline_card_id,
                            state.pipeline_year,
                        )
                        state.has_rerun = True
                        print(f"[Processor] Re-run produced {len(rerun_rows)} new rows to review.")

                        if rerun_rows:
                            state.pending_cash_data  = rerun_rows
                            state.pending_skipped_gl = remaining_skipped_gl
                            reflagged_count = sum(1 for r in rerun_rows if r.get("_previously_rejected") == "true")
                            await websocket.send(json.dumps({
                                "status":  "awaiting_approval",
                                "message": (
                                    f"Re-processed {len(rejected_rows)} rejected entries. "
                                    f"Please review {len(rerun_rows)} new result(s)."
                                    + (f" ⚠️ {reflagged_count} were previously rejected but the AI found them again."
                                       if reflagged_count else "")
                                ),
                                "cash_preview":          rerun_rows,
                                "skipped_gl":            remaining_skipped_gl,
                                "rerun_reflagged_count": reflagged_count,
                                "is_final_check":        False,
                            }))
                            continue
                        else:
                            print("[Processor] Re-run returned no new rows — going to final-check.")
                    else:
                        # Second (or later) rejection — no more LLM calls.
                        # The rejected rows are simply dropped; fall through to final-check
                        # so the user can still pick from any remaining skipped GL entries.
                        print(f"[Processor] Second rejection ({len(rejected_rows)} rows dropped). "
                              "Skipping re-run — proceeding to final-check.")

                # ── Final-check round ─────────────────────────────────────────
                # If there are still unselected skipped GL entries, give the user
                # one last chance to pick from them before we save.
                if remaining_skipped_gl:
                    state.pending_cash_data  = []
                    state.pending_skipped_gl = remaining_skipped_gl
                    print(f"[Processor] Sending final-check round with {len(remaining_skipped_gl)} remaining skipped entries.")
                    await websocket.send(json.dumps({
                        "status":       "awaiting_approval",
                        "message":      "All LLM entries reviewed. Check any remaining GL entries below before saving.",
                        "cash_preview": [],
                        "skipped_gl":   remaining_skipped_gl,
                        "is_final_check": True,
                    }))
                    continue

                # All done — save and finish
                final_rows = state.accumulated_approved
                _save_excel_from_state(state, approved_rows=final_rows if final_rows else None)
                state.awaiting_approval    = False
                state.accumulated_approved = []
                manual_msg = (f" ({len(manually_added_rows)} added from your manual selection.)"
                              if manually_added_rows else "")
                await websocket.send(json.dumps({
                    "status":  "processed",
                    "message": (
                        f"Done. {len(final_rows)} total approved entr"
                        f"{'y' if len(final_rows)==1 else 'ies'} saved.{manual_msg}"
                    ),
                }))
                break

            # ---- Legacy single-decision fallback (kept for compatibility) ----
            elif state.awaiting_approval and 'approval' in msg:
                decision = msg['approval']   # 'approved' | 'rejected'
                if decision == 'approved':
                    print("[Processor] Cash Receipt APPROVED by user. Saving Excel…")
                    _save_excel_from_state(state)
                    await websocket.send(json.dumps({
                        "status": "processed",
                        "message": "Cash receipt approved and saved."
                    }))
                else:
                    print("[Processor] Cash Receipt REJECTED by user. Saving without cash data…")
                    _save_excel_from_state(state, approved_rows=None)
                    await websocket.send(json.dumps({
                        "status": "processed",
                        "message": "Processing complete without cash receipt data."
                    }))
                state.awaiting_approval = False
                break

            # ---- Normal handshake ----
            elif 'meta' in msg and 'files' in msg:
                state.meta = msg['meta']
                state.files_expected = {f['name']: f['slot'] for f in msg['files']}
            elif 'slot' in msg and 'name' in msg:
                state.expecting_file = msg['name']
            else:
                await websocket.send(json.dumps({"error": "Unknown JSON message."}))

            # All expected files received — run pipeline and ask for approval
            if (not state.awaiting_approval and
                    state.meta and
                    hasattr(state, 'files_expected') and
                    len(state.files) == len(state.files_expected)):

                card_id = state.meta.get('cardId')
                year    = state.meta.get('year')
                print(f"[Processor] All files received. Starting pipeline for {card_id}/{year}…")

                pipeline_output = extract_head_to_result(card_id, year, dry_run=True)

                # Store state for post-approval saving
                state.pending_results = pipeline_output
                state.pipeline_card_id = card_id
                state.pipeline_year    = year

                # Build approval payload — LLM-identified rows + skipped GL rows
                cash_preview = _build_cash_preview(pipeline_output)

                # Always compute skipped_gl (keyword-matched rows LLM didn't flag).
                # This is shown even when LLM found zero relevant entries.
                skipped_gl = _build_skipped_gl(
                    pipeline_output, cash_preview or [],
                    card_id, year,
                )

                if cash_preview is not None or skipped_gl:
                    # Show the review modal — either LLM found entries, or there are
                    # keyword-matched entries the user can manually include.
                    is_final_check = (cash_preview is None)  # LLM found nothing → straight to skipped panel
                    state.awaiting_approval  = True
                    state.pending_cash_data  = cash_preview or []
                    state.pending_skipped_gl = skipped_gl
                    state.accumulated_approved = []

                    await websocket.send(json.dumps({
                        "status":         "awaiting_approval",
                        "message":        (
                            "The AI found no cash receipt entries. Review the keyword-matched GL entries below and add any that apply."
                            if is_final_check else
                            "Cash receipt processing complete. Please review and approve."
                        ),
                        "cash_preview":   cash_preview or [],
                        "skipped_gl":     skipped_gl,
                        "is_final_check": is_final_check,
                    }))
                else:
                    # No LLM entries and no keyword-matched GL at all — save directly
                    _save_excel_from_state(state, approved_rows=None)
                    await websocket.send(json.dumps({
                        "status":  "processed",
                        "message": "Processing complete. No cash receipt data to review."
                    }))
                    break

    except Exception as e:
        await websocket.send(json.dumps({"error": str(e)}))


def _build_cash_preview(pipeline_output):
    """Return a JSON-serialisable list of cash receipt rows for the approval modal."""
    if pipeline_output is None:
        return None
    cash_responses = pipeline_output.get("cash_responses")   # populated by dry_run path
    if not cash_responses:
        return None
    preview_rows = []
    for fund, responses in cash_responses.items():
        for response in responses:
            json_objects = extract_json_from_response(response)
            relevant = [obj for obj in json_objects if obj.get("Relevant", False)]
            for row in relevant:   # no cap — user must review every entry
                row_safe = {str(k): str(v) for k, v in row.items()}
                row_safe["_fund"] = str(fund)
                preview_rows.append(row_safe)
    return preview_rows if preview_rows else None

def _build_skipped_gl(pipeline_output, cash_preview, card_id, year, base_dir='uploaded_data'):
    """
    Return only the GL entries the LLM evaluated and marked Relevant=false,
    read directly from cash_receipt_cache.json.
    These are shown to the user for manual selection.

    Returns a list of dicts with keys:
      FUND_CODE, GL_CODE, GL_DESCRIPTION, AMOUNT, Date, _source.
    """
    import traceback

    cache_path = os.path.join(base_dir, str(card_id), str(year), 'cash_receipt_cache.json')
    print(f"[Processor] _build_skipped_gl: loading cache from {cache_path}")

    try:
        if not os.path.exists(cache_path):
            print(f"[Processor] _build_skipped_gl: cache file not found — returning []")
            return []

        with open(cache_path, 'r') as f:
            cache = json.load(f)

        skipped = []
        for fund_key, fund_data in cache.items():
            responses = fund_data.get('responses', [])
            for resp in responses:
                entries = []
                if isinstance(resp, str):
                    try:
                        entries = json.loads(resp)
                    except Exception:
                        continue
                elif isinstance(resp, dict):
                    entries = [resp]
                elif isinstance(resp, list):
                    entries = resp

                for entry in entries:
                    if not isinstance(entry, dict):
                        continue
                    if entry.get('Relevant', True):
                        continue  # skip Relevant=true entries
                    skipped.append({
                        'FUND_CODE':      str(entry.get('FUND_CODE', fund_key)).strip(),
                        'GL_CODE':        str(entry.get('GL_CODE', '')).strip(),
                        'GL_DESCRIPTION': str(entry.get('Description', '')).strip(),
                        'AMOUNT':         str(entry.get('Amount', '')).strip(),
                        'Date':           '',
                        '_source':        'skipped_gl',
                    })

        print(f"[Processor] _build_skipped_gl: {len(skipped)} Relevant=false entries from cache.")
        return skipped

    except Exception as e:
        print(f"[Processor] _build_skipped_gl: ERROR — {e}")
        traceback.print_exc()
        return []


LLM_MEMORY_FILENAME = "llm_memory.json"


def _load_llm_memory(card_id, year, base_dir='uploaded_data'):
    """Load persisted LLM memory for this client/year. Returns {'examples': [...]}."""
    path = os.path.join(base_dir, str(card_id), str(year), LLM_MEMORY_FILENAME)
    try:
        if os.path.exists(path):
            with open(path, 'r') as f:
                return json.load(f)
    except Exception as e:
        print(f"[Memory] Failed to load llm_memory.json: {e}")
    return {"examples": []}


def _save_to_llm_memory(manually_added_rows, card_id, year, base_dir='uploaded_data'):
    """
    Append user-confirmed manually-added GL entries to llm_memory.json.
    Future process_fund() calls will inject these as positive examples in the prompt,
    improving the LLM's recall for similar entries.
    """
    import datetime
    path   = os.path.join(base_dir, str(card_id), str(year), LLM_MEMORY_FILENAME)
    memory = _load_llm_memory(card_id, year, base_dir)

    # Deduplicate by (FUND_CODE, GL_DESCRIPTION)
    existing_keys = {
        (ex.get('FUND_CODE', ''), ex.get('GL_DESCRIPTION', '').strip().lower())
        for ex in memory['examples']
    }

    added = 0
    for row in manually_added_rows:
        fund = str(row.get('FUND_CODE', row.get('_fund', ''))).strip()
        desc = str(row.get('GL_DESCRIPTION', '')).strip()
        key  = (fund, desc.lower())
        if key not in existing_keys:
            memory['examples'].append({
                'FUND_CODE':      fund,
                'GL_CODE':        str(row.get('GL_CODE', '')).strip(),
                'GL_DESCRIPTION': desc,
                'AMOUNT':         str(row.get('AMOUNT', '')),
                'Date':           str(row.get('Date', '')),
                'added_at':       datetime.datetime.utcnow().isoformat(),
                'source':         'user_manual_add',
            })
            existing_keys.add(key)
            added += 1

    try:
        with open(path, 'w') as f:
            json.dump(memory, f, indent=2)
        print(f"[Memory] Saved {added} new example(s) to llm_memory.json "
              f"({len(memory['examples'])} total).")
    except Exception as e:
        print(f"[Memory] Failed to write llm_memory.json: {e}")




def _save_excel_from_state(state, approved_rows=None):
    """
    Persist Excel files after user per-entry review.

    Parameters
    ----------
    approved_rows : list | None
        Flat list of approved row dicts (may include re-run rows). 
        Pass None or [] to save without any cash receipt data.
    """
    try:
        extract_head_to_result(
            state.pipeline_card_id,
            state.pipeline_year,
            dry_run=False,
            pipeline_output=state.pending_results,
            approved_rows=approved_rows,
        )
    except Exception as e:
        print(f"[Processor] Error saving Excel: {e}")


def _rerun_rejected_entries(rejected_rows, already_approved, pipeline_output, card_id, year, base_dir='uploaded_data'):
    """
    Re-run the LLM only for the funds that appear in *rejected_rows*.

    Parameters
    ----------
    rejected_rows : list[dict]
        Preview-row dicts for entries the user rejected.
    already_approved : list[dict]
        All rows already approved across all rounds (used to deduplicate re-run output
        so we don't show the same row again just because the fund was partially rejected).
    pipeline_output : dict
        Cached dry-run results from the original pipeline run.
    card_id, year : str
        Used to locate files on disk.

    Returns a list of NEW relevant row dicts (strings, with '_fund' key) that are
    not already in *already_approved*. Rows whose key matches a previously-rejected
    entry are tagged with ``_previously_rejected = "true"`` so the UI can warn the
    user that the AI is surfacing the same entry again.
    These are sent back to the UI for review.
    """
    from app import (
        process_fund, extract_json_from_response, initialize_llm,
        load_cash_receipts_keywords, normalize_fund_codes,
    )
    import re as _re

    if not rejected_rows:
        return []

    # Collect the unique funds we need to re-process
    funds_to_rerun = list({str(r.get('_fund', '')) for r in rejected_rows if r.get('_fund')})
    if not funds_to_rerun:
        return []

    print(f"[Processor] Re-running LLM for funds: {funds_to_rerun}")

    # ── Deduplication helpers ─────────────────────────────────────────────
    def _row_key(row):
        return (
            str(row.get('CFDA', '')).strip(),
            str(row.get('FUND_CODE', '')).strip(),
            str(row.get('Amount', '')).strip(),
            str(row.get('GL_DESCRIPTION', '')).strip(),
        )

    approved_keys = {_row_key(r) for r in already_approved}
    # Keys of entries the user explicitly rejected — used to tag re-fetched rows
    rejected_keys = {_row_key(r) for r in rejected_rows}

    # ── Load raw DataFrames from disk ─────────────────────────────────────
    folder = os.path.join(base_dir, str(card_id), str(year))
    sefa_df_raw = pipeline_output.get("_sefa_df")
    tb_df_raw   = pipeline_output.get("_tb_df")

    # Always reload GL fresh from disk to guarantee full, unfiltered data
    gl_df = pd.read_pickle(os.path.join(folder, 'GL_4.pkl'))

    # ── Replicate process_all_data's SEFA / TB / GL preparation ──────────
    # 1. Build sefa_df_copy with Normalized_Fund exactly as process_all_data does
    sefa_df_copy = sefa_df_raw.copy()
    sefa_df_copy['CFDA']      = sefa_df_copy['CFDA'].astype(str)
    sefa_df_copy['FUND_CODE'] = sefa_df_copy['FUND_CODE'].astype(str)
    sefa_df_copy = sefa_df_copy[
        (sefa_df_copy['CFDA'].str.strip() != '') &
        (sefa_df_copy['CFDA'].str.lower() != 'nan') &
        (sefa_df_copy['FUND_CODE'].str.strip() != '') &
        (sefa_df_copy['FUND_CODE'].str.lower() != 'nan')
    ]
    sefa_df_copy['Normalized_Fund'] = sefa_df_copy['FUND_CODE'].apply(normalize_fund_codes)
    sefa_df_copy = sefa_df_copy[['Normalized_Fund', 'CFDA']]

    # 2. Normalise FUND_CODE / GL_CODE types — mirrors process_all_data exactly
    def _normalize_fund_code_str(code):
        try:
            return str(int(float(str(code).strip())))
        except (ValueError, TypeError):
            return str(code).strip()

    tb_df = tb_df_raw.copy() if tb_df_raw is not None else pd.DataFrame()
    tb_df = tb_df.dropna(subset=['FUND_CODE', 'GL_CODE'])
    tb_df['FUND_CODE'] = tb_df['FUND_CODE'].astype(str).apply(_normalize_fund_code_str)
    tb_df['GL_CODE']   = tb_df['GL_CODE'].astype(float).astype(str)

    gl_df = gl_df.dropna(subset=['FUND_CODE', 'GL_CODE'])
    gl_df['FUND_CODE'] = gl_df['FUND_CODE'].astype(str).apply(_normalize_fund_code_str)
    gl_df['GL_CODE']   = gl_df['GL_CODE'].astype(float).astype(str)
    # Drop Credit column if present — mirrors process_all_data line
    gl_df = gl_df.drop(['Credit'], axis=1, errors='ignore')

    # 3. Build tb_filtered with the same MAP DESCRIPTION cash keyword filter
    unique_fund_codes = set(
        str(code)
        for codes_list in sefa_df_copy['Normalized_Fund']
        for code in codes_list
    )
    tb_filtered = tb_df[tb_df['FUND_CODE'].isin(unique_fund_codes)]
    map_keywords = [
        'cash and cash equivalent', 'cash and investment',
        'cash and cash equivalents', 'cash & cash equivalents',
        'cash and investments',
    ]
    tb_filtered = tb_filtered[
        tb_filtered['MAP DESCRIPTION'].astype(str).str.contains(
            '|'.join(map_keywords), case=False, na=False
        )
    ]
    unique_gl_codes = tb_filtered['GL_CODE'].unique().tolist()

    # 4. Build filtered_gl_for_keywords — keyword-filtered GL, same as process_all_data
    cash_receipt_keywords = load_cash_receipts_keywords()
    if cash_receipt_keywords and 'GL_DESCRIPTION' in gl_df.columns:
        clean_keywords = [rf'\b{_re.escape(k.strip())}\b' for k in cash_receipt_keywords if k.strip()]
        if clean_keywords:
            mask = gl_df['GL_DESCRIPTION'].astype(str).str.contains(
                '|'.join(clean_keywords), case=False, na=False, regex=True
            )
            filtered_gl_for_keywords = gl_df[mask].drop_duplicates()
        else:
            filtered_gl_for_keywords = gl_df.copy()
    else:
        filtered_gl_for_keywords = gl_df.copy()

    print(f"[Rerun] sefa_df_copy shape: {sefa_df_copy.shape}, unique_gl_codes: {len(unique_gl_codes)}, filtered_gl rows: {len(filtered_gl_for_keywords)}")

    # ── Re-run process_fund for each rejected fund ────────────────────────
    llm      = initialize_llm(model_type="gemini")
    new_rows = []

    for fund in funds_to_rerun:
        try:
            print(f"[Rerun] Calling process_fund for fund: {fund}")
            responses = process_fund(
                fund, "gemini", unique_gl_codes,
                sefa_df_copy, tb_filtered, filtered_gl_for_keywords,
                llm=llm, cash_receipt_keywords=cash_receipt_keywords,
            )
            for response in responses:
                json_objects = extract_json_from_response(response)
                for obj in json_objects:
                    if obj.get("Relevant", False):
                        row_safe = {str(k): str(v) for k, v in obj.items()}
                        row_safe["_fund"] = str(fund)
                        # Only include if not already approved in a prior round
                        if _row_key(row_safe) not in approved_keys:
                            # Tag rows the user previously rejected but AI found again
                            if _row_key(row_safe) in rejected_keys:
                                row_safe["_previously_rejected"] = "true"
                            new_rows.append(row_safe)
        except Exception as e:
            print(f"[Processor] Re-run failed for fund {fund}: {e}")
            import traceback
            traceback.print_exc()

    print(f"[Processor] Re-run complete. New rows to review: {len(new_rows)}")
    return new_rows



def extract_head_to_result(card_id, year, base_dir='uploaded_data', dry_run=False, pipeline_output=None, approved_rows=None):
    """
    Run the full SEFA pipeline and optionally save Excel output.

    Parameters
    ----------
    dry_run : bool
        If True, run the pipeline and return results WITHOUT writing any Excel files.
        The caller is responsible for saving (e.g. after user approval).
    pipeline_output : dict | None
        Pre-computed results from a previous dry_run call.  When supplied the
        expensive pipeline step is skipped and we go straight to Excel saving.
    approved_rows : list | None
        Flat list of approved row dicts (preview-row format with string values + '_fund' key).
        - If None or empty → save Excel without any cash receipt data.
        - If provided       → use exactly these rows as the cash receipt data (no LLM re-run here).
    """
    folder = os.path.join(base_dir, str(card_id), str(year))
    result_folder = os.path.join(folder, 'result')
    if not os.path.exists(result_folder):
        os.makedirs(result_folder)
    
    def load_specific_dataframes(card_id, year, base_dir='uploaded_data'):
        folder = os.path.join(base_dir, str(card_id), str(year))
        sefa_df = pd.read_pickle(os.path.join(folder, 'SEFA_1.pkl'))
        tb_df   = pd.read_pickle(os.path.join(folder, 'TB_2.pkl'))
        pytb_df = pd.read_pickle(os.path.join(folder, 'PYTB_3.pkl'))
        gl_df   = pd.read_pickle(os.path.join(folder, 'GL_4.pkl'))
        meta_path = os.path.join(folder, 'meta.json')
        if os.path.exists(meta_path):
            with open(meta_path, 'r') as f:
                meta_json = json.load(f)
            auditee_name = meta_json.get('title', None)
            compliance_year = meta_json.get('date', None)
            auditee_uei = meta_json.get('uei', None)
            year1 = int(compliance_year) - 1 if int(compliance_year) is not None else None
            year2 = int(compliance_year) - 2 if int(compliance_year) is not None else None
        else:
            auditee_name = None
            compliance_year = None
            auditee_uei = None
            year1 = None
            year2 = None
        report1 = os.path.join(folder, 'py_report_5.pdf')
        report2 = os.path.join(folder, '2_Year_Previous_Report.pdf')
        return folder, sefa_df, tb_df, pytb_df, gl_df, report1, report2, year1, year2, auditee_name, auditee_uei, compliance_year

    meta_path, sefa_df, tb_df, pytb_df, gl_df, report1, report2, year1, year2, auditee_name, auditee_uei, compliance_year = load_specific_dataframes(card_id, year, base_dir)
    sefa_df = sefa_df.loc[:, ~(sefa_df.columns.str.strip() == '')]
    sefa_df = sefa_df.loc[:, ~(sefa_df.eq('').all() | sefa_df.isna().all())]

    # Auto-normalize SEFA column names if canonical names are missing
    _SEFA_ALIASES = {
        'CFDA':         ['cfda', 'aln', 'cfda number', 'cfda#', 'cfda no', 'federal program', 'program number', 'alnno'],
        'FUND_CODE':    ['fund_code', 'fund code', 'fund', 'fund no', 'fund number', 'fundcode', 'fund id'],
        'EXPENDITURES': ['expenditures', 'expenditure', 'federal expenditures', 'total expenditures', 'amount', 'total'],
        'PROGRAM_NAME': ['program_name', 'program name', 'program', 'name', 'federal program name'],
    }
    _GL_ALIASES = {
        'GL_CODE':         ['gl_code', 'gl code', 'account', 'account number', 'acct', 'gl account', 'gl#', 'gl no'],
        'FUND_CODE':       ['fund_code', 'fund code', 'fund', 'fund no', 'fund number', 'fundcode'],
        'AMOUNT':          ['amount', 'debit', 'credit', 'balance', 'net amount', 'transaction amount'],
        'GL_DESCRIPTION':  ['gl_description', 'gl description', 'description', 'desc', 'memo', 'narrative', 'account description'],
        'DATE':            ['date', 'transaction date', 'posting date', 'entry date', 'gl date'],
    }

    def _auto_rename(df, aliases):
        cols_lower = {c.strip().lower(): c for c in df.columns}
        rename_map = {}
        for target, candidates in aliases.items():
            if target not in df.columns:
                for alias in candidates:
                    if alias.lower() in cols_lower:
                        rename_map[cols_lower[alias.lower()]] = target
                        break
        if rename_map:
            print(f"[extract_head_to_result] Auto-renaming columns: {rename_map}")
            df = df.rename(columns=rename_map)
        return df

    sefa_df = _auto_rename(sefa_df, _SEFA_ALIASES)
    gl_df   = _auto_rename(gl_df,   _GL_ALIASES)

    if 'CFDA' not in sefa_df.columns:
        raise KeyError(f"SEFA file is missing a CFDA/ALN column. Available columns: {sefa_df.columns.tolist()}")
    if 'FUND_CODE' not in sefa_df.columns:
        raise KeyError(f"SEFA file is missing a FUND_CODE column. Available columns: {sefa_df.columns.tolist()}")

    sefa_df['CFDA'] = sefa_df['CFDA'].astype(str)
    sefa_df['FUND_CODE'] = sefa_df['FUND_CODE'].astype(str)
    sefa_df = sefa_df[
        (sefa_df['CFDA'].str.strip() != '') &
        (sefa_df['CFDA'].str.lower() != 'nan') &
        (sefa_df['FUND_CODE'].str.strip() != '') &
        (sefa_df['FUND_CODE'].str.lower() != 'nan')
        ]

    sefa_processor = SEFAProcessor()
    sefa_processor.df_sefa = sefa_df
    sefa_processor.df_tb = tb_df
    sefa_processor.df_bb = pytb_df
    sefa_processor.df_gl = gl_df
    print(f"Printing Gl data..")
    # gl_df.to_csv('gl_df.csv', index=False)

    # ------------------------------------------------------------------
    # Run the pipeline (or reuse a pre-computed result)
    # ------------------------------------------------------------------
    if pipeline_output is not None:
        # Reuse results from a previous dry_run call
        results = pipeline_output.get("_raw_results", {})
        # Restore DataFrames that were serialised for the approval round-trip
        sefa_df   = pipeline_output.get("_sefa_df",   sefa_df)
        tb_df     = pipeline_output.get("_tb_df",     tb_df)
        pytb_df   = pipeline_output.get("_pytb_df",   pytb_df)
        auditee_name = pipeline_output.get("_auditee_name", auditee_name)
    else:
        results = process_all_data(meta_path, card_id, year, sefa_df, tb_df, pytb_df, gl_df, report1, report2, year1, year2, auditee_name, auditee_uei, compliance_year)

    # ------------------------------------------------------------------
    # dry_run: return results without saving anything
    # ------------------------------------------------------------------
    if dry_run:
        return {
            "_raw_results":  results,
            "_sefa_df":      sefa_df,
            "_tb_df":        tb_df,
            "_pytb_df":      pytb_df,
            "_auditee_name": auditee_name,
            # expose cash responses so the approval preview can be built
            "cash_responses": results.get("Cash Receipt"),
        }
    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    # Build cash DataFrame: use exactly the user-approved rows when provided,
    # otherwise treat as no cash data (approved_rows=None or []).
    # ------------------------------------------------------------------
    use_approved_cash = bool(approved_rows)

    if use_approved_cash:
        # Convert the preview-row dicts (all-string values) back to a typed DataFrame
        data_list = []
        for row in approved_rows:
            obj = {k: v for k, v in row.items() if k != '_fund'}
            data_list.append(obj)
        df_cash_raw = pd.DataFrame(data_list)
        # Re-type numeric columns that may have been stringified in the round-trip
        for col in ['Amount', 'CFDA', 'FUND_CODE']:
            if col in df_cash_raw.columns and col == 'Amount':
                df_cash_raw[col] = pd.to_numeric(df_cash_raw[col], errors='coerce').fillna(0.0)
        use_approved_cash = not df_cash_raw.empty

    if use_approved_cash:
        df = df_cash_raw.copy()
        df = df.drop(columns=['Relevant'], errors='ignore')
        if 'CFDA' in df.columns:
            df = df.sort_values(by='CFDA', ascending=True)
        df = df.reset_index(drop=True)

        if True:  # keep indentation consistent with original block below
            
            # --- NEW: Download Final Multi-Sheet Excel ---
            sefa_df = sefa_df.copy() if sefa_df is not None else pd.DataFrame()
            sefa_analysis = sefa_df.copy()
            # sefa_analysis = sefa_analysis.drop('Normalized_Fund', axis=1, errors='ignore')
            print(True, "at line 139")
            sefa_analysis = sefa_analysis.sort_values(by='CFDA', ascending=True)
            print(True)
            expense_var = results.get("Expense Variation", {}).get("expense_var")
            expense_var.to_csv(os.path.join(result_folder, f"Expense_Variation_{card_id}_{year}.csv"), index=False)
            if expense_var is not None and not expense_var.empty:
                selected_cols = ['CFDA', 'FUND_CODE', 'TB_Balance', 'Variances(EXPENDITURES- TB)']
                available_cols = [col for col in selected_cols if col in expense_var.columns]
                expense_var_filtered = expense_var[available_cols]
                expense_var_grouped = expense_var_filtered.groupby(['CFDA', 'FUND_CODE'], as_index=False).sum()
                sefa_analysis = sefa_df.copy()
                sefa_analysis = sefa_analysis.drop('Normalized_Fund', axis=1, errors='ignore')
                sefa_analysis = sefa_analysis.sort_values(by='CFDA', ascending=True)
                sefa_analysis = sefa_analysis.merge(expense_var_grouped, how='left', on=['CFDA', 'FUND_CODE'])

            begin_bal = results.get("Beginning Balance")
            if begin_bal is not None and not begin_bal.empty:
                if 'CFDA' in begin_bal.columns and 'FUND_CODE' in begin_bal.columns:
                    begin_bal_selected = begin_bal[['CFDA', 'FUND_CODE', 'Beginning Balance']] if 'Beginning Balance' in begin_bal.columns else begin_bal
                    # begin_bal_grouped = begin_bal_selected.groupby(['CFDA', 'FUND_CODE'], as_index=False).sum()
                    # Use .first() to take the first entry in each group instead of summing them
                    begin_bal_grouped = begin_bal_selected.groupby(['CFDA', 'FUND_CODE'], as_index=False).first()
                    sefa_analysis = sefa_analysis.merge(begin_bal_grouped, how='left', on=['CFDA', 'FUND_CODE'])

            # --- Merge Cash Receipt after Beginning Balance ---
            if not df.empty and all(col in df.columns for col in ['CFDA', 'FUND_CODE', 'Amount']):
                cash_receipt_selected = df[['CFDA', 'FUND_CODE', 'Amount']]

                # Ensure Amount is float
                cash_receipt_selected['Amount'] = pd.to_numeric(
                    cash_receipt_selected['Amount'], errors='coerce'
                ).fillna(0.0)

                # Normalization helpers
                def normalize_cfda(val):
                    try:
                        return f"{float(val):.3f}"  # e.g., 14.85 -> '14.850'
                    except:
                        return str(val).strip()

                def normalize_fund(val):
                    return str(val).strip().lstrip('0')  # remove leading zeros like 04 -> 4

                # Normalize CFDA and FUND_CODE in both datasets
                sefa_analysis['CFDA'] = sefa_analysis['CFDA'].apply(normalize_cfda)
                sefa_analysis['FUND_CODE'] = sefa_analysis['FUND_CODE'].astype(str)
                cash_receipt_selected['CFDA'] = cash_receipt_selected['CFDA'].apply(normalize_cfda)
                cash_receipt_selected['FUND_CODE'] = cash_receipt_selected['FUND_CODE'].apply(normalize_fund)

                # Group cash_receipt for faster lookup
                cr_lookup = (
                    cash_receipt_selected.groupby(['CFDA', 'FUND_CODE'])['Amount']
                    .sum()
                    .to_dict()
                )

                def get_cash_receipt_amounts(sefa_row, cash_receipt_df):
                    cfda = sefa_row['CFDA']
                    # Split FUND_CODE by ',' and strip leading zeros
                    fund_codes = [f.strip().lstrip('0') for f in str(sefa_row['FUND_CODE']).split(',')]
                    # For each fund, get all matching Amounts
                    amounts = []
                    for fund in fund_codes:
                        matched = cash_receipt_df[
                            (cash_receipt_df['CFDA'] == cfda) &
                            (cash_receipt_df['FUND_CODE'] == fund)
                        ]['Amount'].tolist()
                        amounts.extend(matched)
                    return amounts

                # Add a new column 'Cash_Receipt_Amounts' to sefa_analysis
                sefa_analysis['Cash_Receipt_Amounts'] = sefa_analysis.apply(
                    lambda row: get_cash_receipt_amounts(row, cash_receipt_selected), axis=1
                )

                # Optionally, you can also sum the amounts for each row:
                sefa_analysis['Cash_Receipt'] = sefa_analysis['Cash_Receipt_Amounts'].apply(sum)    
                sefa_analysis.drop(columns=['Cash_Receipt_Amounts'], inplace=True, errors='ignore')

            # Handle GR/(DR) as TB
            gr_dr = results.get("GR/(DR)")
            if gr_dr is not None and not gr_dr.empty:
                if 'CFDA' in gr_dr.columns and 'FUND_CODE' in gr_dr.columns:
                    gr_dr_selected = gr_dr[['CFDA', 'FUND_CODE', 'GR/(DR) as TB']] if 'GR/(DR) as TB' in gr_dr.columns else gr_dr
                    gr_dr_grouped = gr_dr_selected.groupby(['CFDA', 'FUND_CODE'], as_index=False).sum()
                    sefa_analysis = sefa_analysis.merge(gr_dr_grouped, how='left', on=['CFDA', 'FUND_CODE'])
            
            sefa_analysis.to_csv(os.path.join(result_folder, f"SEFA_ANALYSIS_{card_id}_{year}.csv"), index=False)
            print(f"Sefa Analysis CSV saved at {os.path.join(result_folder, f'SEFA_ANALYSIS_{card_id}_{year}.csv')}")


            tb_df = tb_df.copy() if tb_df is not None else pd.DataFrame()
            tb_expenses = tb_df[tb_df['Map_No'].notna()] if 'Map_No' in tb_df.columns else tb_df
            tb_expenses = tb_expenses[tb_expenses['Map_No'].astype(str).str[0] >= '5']

            pytb_df = pytb_df.copy() if pytb_df is not None else pd.DataFrame()
            if 'Map Description' in pytb_df.columns:
                filter_keywords = [
                    'grant receivable',
                    'unearned revenue',
                    'deferred revenues',
                    'deferred revenue',
                    'grants receivable',
                    'unearned revenues',
                    'unearned grant revenue',
                ]
                pattern = '|'.join([re.escape(k) for k in filter_keywords])
                pytb_df = pytb_df[pytb_df['Map Description'].str.contains(pattern, case=False, na=False, regex=True)]

            sefa_pbc_df = sefa_df.copy() if sefa_df is not None else pd.DataFrame()
            df['Amount'] = df['Amount'] = pd.to_numeric(
                    df['Amount'], errors='coerce'
                ).fillna(0.0)
            print("Generating SEFA Excel Output...")
            excel_buffer = generate_sefa_excel_output(
                sefa_analysis_df=sefa_analysis,
                tb_expenses_df=tb_expenses,
                pytb_df=pytb_df,
                cash_df=df,
                sefa_pbc_df=sefa_pbc_df,
                auditee_name=auditee_name,
                processing_time=results.get("Cash Receipt Time (seconds)")
            )
            # Save the multi-sheet Excel file
            excel_path = os.path.join(result_folder, f"SEFA_ANALYSIS.xlsx")
            with open(excel_path, 'wb') as f:
                f.write(excel_buffer.getvalue())
    
    else:
        # No approved cash rows (either user rejected all, or no cash receipt data existed)
        print("No approved cash receipt rows — saving SEFA without cash data.")
        sefa_df = sefa_df.copy() if sefa_df is not None else pd.DataFrame()
        sefa_analysis = sefa_df.copy()
        sefa_analysis = sefa_analysis.drop('Normalized_Fund', axis=1, errors='ignore')
        sefa_analysis['CFDA'] = sefa_analysis['CFDA'].astype(str)
        sefa_analysis = sefa_analysis.sort_values(by='CFDA', ascending=True)

        expense_var = results.get("Expense Variation", {}).get("expense_var")
        if expense_var is not None and not expense_var.empty:
            selected_cols = ['CFDA', 'FUND_CODE', 'TB_Balance', 'Variances(EXPENDITURES- TB)']
            available_cols = [col for col in selected_cols if col in expense_var.columns]
            expense_var_filtered = expense_var[available_cols]
            expense_var_grouped = expense_var_filtered.groupby(['CFDA', 'FUND_CODE'], as_index=False).sum()
            sefa_analysis = sefa_df.copy()
            sefa_analysis = sefa_analysis.drop('Normalized_Fund', axis=1, errors='ignore')
            sefa_analysis['CFDA'] = sefa_analysis['CFDA'].astype(str).str.strip()
            sefa_analysis = sefa_analysis.sort_values(by='CFDA', ascending=True)
            sefa_analysis = sefa_analysis.merge(expense_var_grouped, how='left', on=['CFDA', 'FUND_CODE'])

        begin_bal = results.get("Beginning Balance")
        if begin_bal is not None and not begin_bal.empty:
            if 'CFDA' in begin_bal.columns and 'FUND_CODE' in begin_bal.columns:
                begin_bal_selected = begin_bal[['CFDA', 'FUND_CODE', 'Beginning Balance']] if 'Beginning Balance' in begin_bal.columns else begin_bal
                begin_bal_grouped = begin_bal_selected.groupby(['CFDA', 'FUND_CODE'], as_index=False).first()
                sefa_analysis = sefa_analysis.merge(begin_bal_grouped, how='left', on=['CFDA', 'FUND_CODE'])

        gr_dr = results.get("GR/(DR)")
        print(f"gr_dr columns: {gr_dr.columns.tolist() if gr_dr is not None else 'N/A'}")
        if gr_dr is not None and not gr_dr.empty:
            if 'CFDA' in gr_dr.columns and 'FUND_CODE' in gr_dr.columns:
                gr_dr_selected = gr_dr[['CFDA', 'FUND_CODE', 'GR/(DR) as TB']] if 'GR/(DR) as TB' in gr_dr.columns else gr_dr
                gr_dr_grouped = gr_dr_selected.groupby(['CFDA', 'FUND_CODE'], as_index=False).sum()
                sefa_analysis = sefa_analysis.merge(gr_dr_grouped, how='left', on=['CFDA', 'FUND_CODE'])

        tb_df_copy = tb_df.copy() if tb_df is not None else pd.DataFrame()
        tb_expenses = tb_df_copy[tb_df_copy['Map_No'].notna()] if 'Map_No' in tb_df_copy.columns else tb_df_copy
        tb_expenses = tb_expenses[tb_expenses['Map_No'].astype(str).str[0] >= '5']

        pytb_df_copy = pytb_df.copy() if pytb_df is not None else pd.DataFrame()
        if 'Map Description' in pytb_df_copy.columns:
            filter_keywords = ['grant receivable', 'unearned revenue', 'deferred revenues',
                            'deferred revenue', 'grants receivable', 'unearned revenues', 'unearned grant revenue']
            pattern = '|'.join([re.escape(k) for k in filter_keywords])
            pytb_df_copy = pytb_df_copy[pytb_df_copy['Map Description'].str.contains(pattern, case=False, na=False, regex=True)]

        sefa_pbc_df = sefa_df.copy() if sefa_df is not None else pd.DataFrame()
        print("Generating SEFA Excel Output without Cash Receipt...")
        excel_buffer = generate_sefa_excel_output(
            sefa_analysis_df=sefa_analysis,
            tb_expenses_df=tb_expenses,
            pytb_df=pytb_df_copy,
            cash_df=None,
            sefa_pbc_df=sefa_pbc_df,
            auditee_name=auditee_name,
            processing_time=None
        )
        if excel_buffer is None:
            print("Error: excel_buffer is None")
        excel_path = os.path.join(result_folder, "SEFA_ANALYSIS.xlsx")
        with open(excel_path, 'wb') as f:
            f.write(excel_buffer.getvalue())
        import logging as _logging
        _logging.getLogger("sefa_data_processor").info("=== PIPELINE DONE ===")


    risk_result = results.get("Risk Assessment", {})
    risk_df = risk_result.get("data")
    risk_level = risk_result.get("risk", "Low")
    major_results = results["Major Programs"]

    combined_excel = generate_major_combined_excel(
        risk_df=risk_df,
        risk_level=risk_level,
        sefa_major=results["Major Programs"]["sefa_major_df"],
        major_results=major_results,
        auditee_name=auditee_name
    )

    # Save the multi-sheet Excel file
    excel_path = os.path.join(result_folder, f"MAJOR_PROGRAMS.xlsx")
    with open(excel_path, 'wb') as f:
        f.write(combined_excel.getvalue())
    import logging as _logging
    _logging.getLogger("sefa_data_processor").info("=== PIPELINE DONE ===")
    return 1

# if __name__ == "__main__":
#     start_server = websockets.serve(handler, "10.10.200.22", 8763)
#     print("Data processor server running on ws://10.10.200.22:8763")
#     asyncio.get_event_loop().run_until_complete(start_server)
#     asyncio.get_event_loop().run_forever() 

if __name__ == "__main__":
    async def main():
        print("Data processor server running on ws://10.10.200.22:8765")
        async with websockets.serve(handler, "0.0.0.0", 8765):
            await asyncio.Future()  # Run forever

    asyncio.run(main())

