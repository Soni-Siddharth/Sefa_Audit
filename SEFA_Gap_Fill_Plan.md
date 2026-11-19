# Detailed Plan to Fill Gaps in the SEFA Agent Harness

**Document reference:** `SEFA_Workflow_Agent_Harness_Gap_Review.md`

The plan is organized by *gap category* (high‑priority, medium‑priority, etc.) and lists concrete **tasks**, their **dependencies**, **acceptance criteria**, and **estimated effort** (person‑days).  All tasks are expressed as discrete, testable units that can be tracked in the `todo` system.

---

## 1. Core Foundations (High‑Priority – Phase 1)

| # | Task | Owner | Depends on | Acceptance Criteria | Effort (person‑days) |
|---|---|---|---|---|---|
| 1.1 | **Create canonical Pydantic schemas** for SEFA, TB, GL, BB, and ALN data (`agent_harness/schemas.py`). | Backend lead | None | - All schemas validate required fields.\n- Validation errors produce clear messages.\n- Schemas are used by the next ingestion step. | 2 |
| 1.2 | **Implement validation‑gate framework** (`agent_harness/validation.py`). | Backend lead | 1.1 | - Functions `run_gate(name, callable)` return `PASS`, `WARN`, `BLOCK`.\n- Gates can be toggled via `strict_mode` flag. | 2 |
| 1.3 | **Add strict‑mode stop behaviour** in `SEFAHarness.run`. | Backend lead | 1.2 | - When a `BLOCK` gate fails, the harness aborts before report generation.\n- Log shows which gate blocked the run. | 1 |
| 1.4 | **Standardize artifact discovery** (`agent_harness/artifacts.py`). | Data‑engineer | None | - Returns an `ArtifactInventory` object with typed file lists.\n- Missing required artifacts raise a `BLOCK` gate. | 2 |
| 1.5 | **Refactor `load_documents`** to use the new `ArtifactInventory`. | Backend lead | 1.4 | - Harness logs the exact inventory.\n- No hidden assumptions about filenames. | 1 |
| 1.6 | **Write unit tests** for schemas, validation gates, and artifact discovery. | QA | 1.1‑1.5 | - 90%+ coverage, all tests passing. | 2 |
| **Subtotal Phase 1** | | | | | **10 person‑days** |

---

## 2. ALN / CFDA Extraction & Enrichment (High‑Priority – Phase 2)

| # | Task | Owner | Depends on | Acceptance Criteria | Effort |
|---|---|---|---|---|---|
| 2.1 | **Add ALN regex extractor** (`agent_harness/enrichment/aln.py`). | Backend lead | 1.1 | - Finds ALN patterns (e.g., `\d{2}\.\d{3}`) in GL description, SEFA rows, and OCR text.\n- Returns `ALNExtraction` objects with source location. | 2 |
| 2.2 | **Create `identify_and_validate_alns` step** in `harness.py`. | Backend lead | 2.1, 1.5 | - Runs after `extract_tables`.\n- Populates `state.aln_extractions`.\n- Marks rows with `ALN_UNKNOWN_PENDING_REVIEW` when no match. | 1 |
| 2.3 | **Integrate SAM.gov API wrapper** (`agent_harness/enrichment/sam_gov.py`). | Backend lead | None | - Calls public SAM.gov endpoint (or mock for tests).\n- Returns agency name and program title for a given ALN. | 3 |
| 2.4 | **Add SAM.gov validation gate** (requires successful API call for each identified ALN). | Backend lead | 2.3, 1.2 | - If any ALN cannot be validated, gate yields `WARN` (optional) or `BLOCK` in strict mode. | 1 |
| 2.5 | **Cache SAM.gov responses** (SHA‑256 of ALN request). | Backend lead | 2.3 | - Subsequent runs with same ALN hit cache and do not call the API. | 1 |
| 2.6 | **Write integration tests** for ALN extraction → SAM.gov validation, including cache hits/misses. | QA | 2.1‑2.5 | - All paths exercised, no external network calls in CI (use mock). | 2 |
| **Subtotal Phase 2** | | | | | **10 person‑days** |

---

## 3. Grant‑Award PDF OCR & Content‑Hash Cache (High‑Priority – Phase 3)

| # | Task | Owner | Depends on | Acceptance Criteria | Effort |
|---|---|---|---|---|---|
| 3.1 | **Add grant‑award PDF discovery** to `ArtifactInventory`. | Data‑engineer | 1.4 | - Files with `grant` or `award` in name are listed under `grant_award_documents`. | 1 |
| 3.2 | **Implement OCR helper** (`agent_harness/documents/ocr.py`) using Tesseract (or Azure/AWS). | Backend lead | None | - Returns plain‑text string.\n- Accepts a file path, returns a dict with `text`, `page_count`. | 2 |
| 3.3 | **Add SHA‑256 cache layer** (`agent_harness/cache.py`). | Backend lead | None | - `cache.get(hash) -> result` / `cache.set(hash, result)`.\n- Persists across runs in a `cache/` folder. | 1 |
| 3.4 | **Create `extract_alns_from_grant_pdfs` step** in `harness.py`. | Backend lead | 3.1‑3.3, 2.1 | - Runs after `identify_and_validate_alns`.\n- For each grant PDF lacking ALN, OCR text, compute hash, cache, then run regex extraction. | 2 |
| 3.5 | **Add fallback LLM extraction** (structured JSON) for OCR‑failed pages. | Backend lead | 3.4, LLM available | - Prompt asks LLM to output JSON with any `ALN` it sees.\n- Result cached by page hash. | 2 |
| 3.6 | **Write unit/integration tests** for OCR cache, hash consistency, and LLM fallback. | QA | 3.2‑3.5 | - Cache hits reuse OCR output; LLM not called when cache exists. | 2 |
| **Subtotal Phase 3** | | | | | **10 person‑days** |

---

## 4. Subrecipient & Non‑Cash Assistance Modules (Medium‑Priority – Phase 4)

| # | Task | Owner | Depends on | Acceptance Criteria | Effort |
|---|---|---|---|---|---|
| 4.1 | **Define subrecipient schema** (`SubrecipientPayment`). | Backend lead | 1.1 | - Includes `aln`, `fund_code`, `amount`, `vendor_name`, `source_row`. | 1 |
| 4.2 | **Implement deterministic keyword filter** for subrecipients (`agent_harness/subrecipients.py`). | Backend lead | 1.1 | - Uses a configurable keyword list (`subrecipient_keywords.csv`).\n- Returns rows flagged as subrecipient. | 2 |
| 4.3 | **Add optional LLM verification** for ambiguous rows (confidence < 0.8). | Backend lead | 4.2, LLM available | - Sends description, vendor, amount to LLM with structured JSON schema.\n- Result cached by row hash. | 2 |
| 4.4 | **Add non‑cash assistance schema** (`NonCashAssistance`). | Backend lead | 1.1 | - Fields: `aln`, `description`, `type` (vaccine, commodity, loan, etc.), `value`, `source_row`. | 1 |
| 4.5 | **Implement deterministic non‑cash keyword rules** (`agent_harness/non_cash.py`). | Backend lead | 1.1 | - Uses `non_cash_keywords.csv`.\n- Returns flagged rows. | 2 |
| 4.6 | **Create `identify_subrecipients_and_non_cash` step** in `harness.py`. | Backend lead | 4.2‑4.5 | - Populates `state.subrecipient_payments` and `state.non_cash_assistances`. | 1 |
| 4.7 | **Write integration tests** covering keyword matches, LLM fallback, and caching. | QA | 4.2‑4.6 | - All paths exercised, deterministic output when cache present. | 2 |
| **Subtotal Phase 4** | | | | | **11 person‑days** |

---

## 5. Major‑Program Integration & Footnotes (Medium‑Priority – Phase 5)

| # | Task | Owner | Depends on | Acceptance Criteria | Effort |
|---|---|---|---|---|---|
| 5.1 | **Move `assess_major_programs` into default pipeline** (run after `compare_values`). | Backend lead | 2.1‑2.5, 1.5 | - `PIPELINE_STEPS` now includes `assess_major_programs` before `generate_report`. | 1 |
| 5.2 | **Add major‑program workbook tab** (`app.generate_sefa_excel_output`). | Front‑end lead | 5.1 | - Tab titled “Major Programs” with Type A/B, thresholds, amount‑to‑test, risk levels. | 2 |
| 5.3 | **Create deterministic footnote templates** (`agent_harness/footnotes.py`). | Backend lead | 1.1 | - Jinja2 templates for each required footnote (de‑minimis, basis of accounting, non‑cash, loans, subrecipients, pass‑through).\n- Templates accept parameters from state; produce plain text strings. | 2 |
| 5.4 | **Insert footnotes into Excel output** (new “Footnotes” sheet). | Front‑end lead | 5.3 | - All footnote content derived from deterministic data, not raw LLM text. | 1 |
| 5.5 | **Add optional PDF draft generation** (`app.generate_pdf_draft`). | Front‑end lead | 5.3‑5.4 | - Uses `weasyprint` or `pdfkit` to convert the Excel+footnote workbook to a PDF. | 2 |
| 5.6 | **Write tests** verifying footnote content matches source data (hash‑based). | QA | 5.3‑5.5 | - No hard‑coded strings; all footnotes come from templates. | 2 |
| **Subtotal Phase 5** | | | | | **10 person‑days** |

---

## 6. Reproducibility Manifest & Caching (Medium‑Priority – Phase 6)

| # | Task | Owner | Depends on | Acceptance Criteria | Effort |
|---|---|---|---|---|---|
| 6.1 | **Design run manifest schema** (`agent_harness/reproducibility.py`). | Backend lead | None | - JSON with run_id, timestamps, source file hashes, normalized table hashes, prompt hashes, LLM config, validation‑gate results. | 2 |
| 6.2 | **Update `save_audit_trail`** to also write `reproducibility_manifest.json`. | Backend lead | 6.1 | - Manifest file saved alongside `audit_trail.json`. | 1 |
| 6.3 | **Add LLM temperature/seed enforcement** in `_init_llm`. | Backend lead | None | - Model is always called with `temperature=0.0`.\n- If provider supports a seed, set a deterministic seed (e.g., 123). | 1 |
| 6.4 | **Cache every LLM/OCR output** using SHA‑256 of input + prompt. | Backend lead | 3.3, 5.3 | - Cache hits skip the call and return stored JSON. | 2 |
| 6.5 | **Add unit tests** verifying manifest contains correct hashes and that cache works across process restarts. | QA | 6.1‑6.4 | - Re‑run the harness with same inputs → identical manifest (except timestamps). | 2 |
| **Subtotal Phase 6** | | | | | **8 person‑days** |

---

## 7. ERP Strategy Extensibility (Low‑Priority – Phase 7)

| # | Task | Owner | Depends on | Acceptance Criteria | Effort |
|---|---|---|---|---|---|
| 7.1 | **Define `AccountingIngestionBase` abstract class** (`agent_harness/ingestion/base.py`). | Backend lead | 1.1 | - Methods: `load() -> DataFrames`, `standardize() -> CanonicalSchemas`. | 1 |
| 7.2 | **Implement `ExcelManualStrategy`** (already partially exists, refactor to inherit from base). | Backend lead | 7.1 | - Passes all tests from Phase 1. | 1 |
| 7.3 | **Prototype `QuickBooksStrategy`** using QuickBooks Online CSV export format. | Backend lead | 7.1 | - Returns same canonical schemas as Excel strategy. | 3 |
| 7.4 | **Prototype `NetSuiteStrategy`** (use NetSuite SuiteAnalytics CSV). | Backend lead | 7.1 | - Same canonical output. | 3 |
| 7.5 | **Add configuration file** (`config/accounting_strategies.json`) mapping client‑type to strategy class. | DevOps | None | - Harness can select strategy based on a command‑line flag or config entry. | 1 |
| 7.6 | **Write integration tests** confirming each strategy produces identical canonical data for a shared test fixture. | QA | 7.2‑7.5 | - Data equality assertions across strategies. | 3 |
| **Subtotal Phase 7** | | | | | **14 person‑days** |

---

## 8. Overall Timeline & Milestones

| Milestone | Phase(s) Included | Estimated Duration |
|---|---|---|
| **M1 – Foundations Ready** | Phase 1 | 2 weeks |
| **M2 – ALN & SAM.gov Ready** | Phase 2 | 2 weeks |
| **M3 – Grant‑Award OCR Ready** | Phase 3 | 2 weeks |
| **M4 – Subrecipient & Non‑Cash Modules** | Phase 4 | 2 weeks |
| **M5 – Major‑Program + Footnotes Integrated** | Phase 5 | 2 weeks |
| **M6 – Reproducibility Manifest Completed** | Phase 6 | 1 week |
| **M7 – ERP Strategy Extensibility** | Phase 7 | 3 weeks |
| **Final Release** | All phases | **≈ 12 weeks** |

---

## 9. Risks & Mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| LLM calls drift (non‑deterministic output) | High – could break reproducibility | Enforce temperature 0.0, seed, and cache every call. |
| SAM.gov rate limits | Medium | Cache responses; fallback to manual review after 3 failures. |
| OCR quality varies across scanned PDFs | Medium | Use a high‑quality OCR engine (Tesseract 5+ with language packs) and cache results. |
| Strategy‑specific bugs (e.g., QuickBooks CSV format changes) | Low‑Medium | Unit tests with fixture versions for each export format. |
| Scope creep – adding more disclosure types later | Medium | Keep each new disclosure as a separate module with its own schema and validation gate. |

---

## 10. Communication & Review Process

1. **Weekly stand‑up** – progress on the current phase, blockers, and next actions.
2. **Bi‑weekly design review** – architects validate schema changes, validation‑gate definitions, and cache design.
3. **Pull‑request policy** – each task must land as its own PR, pass CI (unit + integration tests) before merging.
4. **Documentation update** – after each phase, the `README.md` and `Agent_Harness_Implementation.md` are refreshed to reflect the new capabilities.
5. **Stakeholder demo** – at the end of each milestone, run the harness on a sandbox client and walk through the generated SEFA workbook, audit trail, and reproducibility manifest.

---

## 11. Summary

The plan breaks every identified gap into **small, independent, testable tasks** with clear dependencies and acceptance criteria.  By following the phase order, we first cement deterministic foundations, then add extraction/enrichment (ALN, SAM.gov, OCR), then expand reporting (subrecipients, non‑cash, major programs, footnotes), and finally address reproducibility and future ERP extensibility.  The estimated total effort is **≈ 85 person‑days** (~ 12 weeks for a 2‑person team) with a structured risk‑mitigation and review process.
