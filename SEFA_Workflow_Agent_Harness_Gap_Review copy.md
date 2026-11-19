# SEFA Workflow Agent Harness Gap Review

Source reference: `automate non profit CPA processes.pdf`  
Implementation reviewed: `agent_harness/`, `Agent_Harness_Implementation.md`, SEFA processors/strategies, `app.py`, `RiskQA/`

> Note: The PDF is used as the reference intent for automation, but the components below are organized around the actual SEFA workflow and current harness step process.

---

## 1. Current SEFA workflow in the agent harness

The current harness is centered on this SEFA audit flow:

1. `load_documents`
2. `extract_tables`
3. `validate_totals`
4. `query_erp`
5. `compare_values`
6. `generate_report`
7. `save_audit_trail`
8. `return_result`

There are also two additional skills/tools outside the default pipeline:

- `query_previous_results`
- `assess_major_programs`

---

## 2. Coverage by SEFA workflow step

| SEFA workflow step | Covered in current harness | Remaining gaps | What has to change |
|---|---|---|---|
| 1. Client/artifact intake | Partially covered. Harness discovers SEFA, TB, BB, GL, and prior audit report PDFs from upload folder. | Grant award documents, subrecipient/vendor lists, non-cash schedules, loan schedules, pass-through detail, SAM.gov/API config are not separately discovered. | Expand artifact discovery into typed categories: `sefa`, `tb`, `bb`, `gl`, `prior_reports`, `grant_awards`, `subrecipient_listing`, `non_cash_schedule`, `loan_schedule`, `vendor_master`, `sam_config`. |
| 2. File parsing and table extraction | Covered for CSV/Excel SEFA, TB, BB, GL. | PDF grant awards are not OCRed; prior audit report extraction is limited to risk/major-program paths; no universal document extraction layer. | Add document extraction layer with OCR/text extraction and content hashing. Keep financial tables deterministic. |
| 3. Header/schema normalization | Partially covered. Column aliases normalize SEFA and GL fields; existing processors/strategies support header handling. | No strict canonical schema for all SEFA workflow entities. TB/BB schema validation is less formal than SEFA/GL aliases. | Add Pydantic or dataclass schemas for SEFA rows, TB rows, GL transactions, grant award metadata, ALN enrichment, reconciliation issues, and report outputs. |
| 4. SEFA vs Trial Balance validation | Covered. `validate_totals` calculates expense variance and beginning balance where input exists. | No hard stop on failed tie-outs; no formal materiality/zero-variance policy; no debit-credit checksum validation. | Add deterministic validation gates. If required tie-outs fail, stop downstream report generation unless run mode is `review`. |
| 5. Fund and GL filtering | Covered. `query_erp` identifies SEFA fund codes, filters TB by cash/investment map descriptions, and filters GL by cash receipt keywords. | This is file-based, not a real ERP query layer. Federal/state/pass-through funding streams are not fully standardized. | Rename/reshape as `filter_relevant_funds_and_gl`; later add ERP strategies/connectors separately. |
| 6. Cash receipt / GR-DR comparison | Covered. `compare_values` calculates GR/(DR) and uses LLM cash receipt classification. | LLM outputs are not cached by hash; classification is not fully deterministic; no formal three-way reconciliation of drawdowns vs revenue vs expenditures by ALN. | Add deterministic cash receipt rules first, LLM only for ambiguous rows, hash-cache every LLM response, and create a reconciliation ledger by ALN/fund. |
| 7. ALN / CFDA identification | Partially covered. Existing fields normalize `CFDA`/`ALN`; calculations use CFDA. | No dedicated ALN regex scanner across GL descriptions or grant awards; no unknown ALN workflow; no SAM.gov validation. | Add `identify_alns` step: regex first, grant-document OCR fallback, strict JSON extraction, SAM.gov validation, and `ALN_UNKNOWN_PENDING_REVIEW` for unresolved items. |
| 8. Program enrichment | Not covered as a dedicated step. | Official federal agency/program title, pass-through entity, PTE ID, award number, award period are not reliably enriched. | Add `enrich_programs` step using SAM.gov and grant award metadata. Store enrichment in an audit table. |
| 9. Subrecipient tracking | Not covered as a complete SEFA workflow component. | No calculation of amounts passed through to subrecipients per ALN; no vendor vs subrecipient distinction. | Add `identify_subrecipients` step using account/vendor keywords, subrecipient list, and optional LLM verification for ambiguous counterparties. |
| 10. Non-cash assistance tracking | Not covered. | Vaccines, commodities, loans, insurance, donated property, and other non-cash assistance are not identified or disclosed. | Add `identify_non_cash_assistance` step with deterministic input schedules and keyword rules. |
| 11. Major program determination | Partially covered. `assess_major_programs` can compute Type A/B thresholds using `RiskQA.typeAB` or parse existing `MAJOR_PROGRAMS.xlsx`. | It is not part of the default full pipeline; risk logic is not fully integrated with final report output. | Move or optionally include `assess_major_programs` before report generation. Add major-program tab/output to final workbook. |
| 12. Risk assessment | Partially covered. Prior-year risk can be read from major-program workbooks or legacy report/PDF logic. | Low-risk auditee criteria and prior findings logic are not fully deterministic in the harness. | Create explicit risk rules and evidence references. Keep PDF/LLM extraction only as evidence extraction, not final calculation. |
| 13. SEFA report generation | Covered for Excel workbook output. | Footnotes are not fully generated from deterministic templates; PDF compliance draft is not generated. | Add Jinja2/static footnote templates and optional PDF export. Include de minimis rate, basis of accounting, non-cash, loans, subrecipients, and pass-through disclosures. |
| 14. Audit trail and reproducibility | Partially covered. Audit trail and memory JSON exist. LLM is optional. | No prompt versioning, input file hashes, OCR/LLM cache by SHA-256, fixed seed/temperature enforcement, or deterministic output comparison. | Add run manifest with file hashes, prompt hashes, model/version settings, cache hits, validation gates, and deterministic rerun tests. |

---

## 3. What is already covered well

### Current harness strengths

- Structured SEFA pipeline exists in `agent_harness/harness.py`.
- Upload-folder scanning exists for SEFA, TB, BB, GL, and report PDFs.
- CSV/Excel processing is already supported.
- SEFA and GL column alias normalization exists.
- Existing processors/strategies support header detection and file-specific processing.
- Expense variance, beginning balance, and GR/(DR) calculations are already tied into the harness.
- GL cash receipt filtering/classification exists.
- Excel report generation exists.
- Audit trail and harness memory are already written.
- Planner/tool registry exists for full pipeline, partial reruns, prior-run query, and major-program questions.
- Major-program Type A/B calculation exists as a separate skill.
- LLM failure does not stop the deterministic core pipeline.

---

## 4. Main remaining items

### Required for a complete SEFA workflow

1. Grant award document ingestion and OCR.
2. ALN detection from SEFA, GL, and grant documents.
3. SAM.gov validation/enrichment of ALN, agency, and program title.
4. Pass-through entity and PTE identifying number tracking.
5. Subrecipient payment identification by ALN.
6. Non-cash assistance identification and disclosure support.
7. Deterministic footnote generation.
8. Major-program determination integrated into the default SEFA report flow.
9. Strict schema validation for all workflow artifacts.
10. Reproducibility cache and file/prompt/model hash logging.

---

## 5. Recommended SEFA-first revised pipeline

Instead of designing around generic CPA automation first, the harness should be organized around the SEFA workpaper flow:

1. `discover_sefa_artifacts`
   - Find SEFA, TB, BB, GL, prior reports, grant awards, subrecipient schedules, non-cash schedules.

2. `ingest_and_standardize_accounting_files`
   - Use Excel strategy first.
   - Later add QuickBooks, NetSuite, Financial Edge strategies.
   - Output canonical SEFA/TB/BB/GL schemas.

3. `validate_required_columns_and_checksums`
   - Validate required columns.
   - Validate debit/credit or net amount integrity.
   - Validate SEFA/TB tie-out prerequisites.

4. `reconcile_sefa_to_tb`
   - Existing expense variance logic belongs here.
   - Output exception list and tie-out status.

5. `calculate_beginning_balance_variance`
   - Existing BB logic belongs here.
   - Output prior-year/beginning-balance exceptions.

6. `identify_funds_and_filter_gl`
   - Existing fund/TB/GL filtering belongs here.
   - Keep deterministic keyword matching first.

7. `identify_and_validate_alns`
   - Regex scan current data.
   - OCR grant awards only for missing ALNs.
   - Validate with SAM.gov.
   - Unknowns become `ALN_UNKNOWN_PENDING_REVIEW`.

8. `reconcile_receipts_drawdowns_expenditures`
   - Existing GR/(DR) and cash receipt logic belongs here.
   - Add formal draw/revenue/expenditure variance log.

9. `identify_subrecipients_and_non_cash`
   - New deterministic module.
   - Optional LLM only for ambiguous vendor/subrecipient classification.

10. `assess_major_programs`
   - Move existing skill into standard flow or make it an explicit option in full run.
   - Calculate Type A/B, threshold, amount to test, and major-program candidates.

11. `generate_sefa_workbook_and_footnotes`
   - Existing Excel generation belongs here.
   - Add SEFA matrix, reconciliation tabs, major-program tab, subrecipient tab, non-cash tab, and footnote tab.

12. `save_audit_trail_and_reproducibility_manifest`
   - Existing audit trail belongs here.
   - Add input hashes, prompt hashes, model config, cache records, and validation gate results.

13. `return_result`
   - Return final status, output paths, validation issues, major programs, unresolved ALNs, and review exceptions.

---

## 6. Changes needed in the current codebase

### A. Add new modules

- `agent_harness/schemas.py`
- `agent_harness/ingestion/base.py`
- `agent_harness/ingestion/excel_strategy.py`
- `agent_harness/enrichment/aln.py`
- `agent_harness/enrichment/sam_gov.py`
- `agent_harness/documents/ocr.py`
- `agent_harness/cache.py`
- `agent_harness/subrecipients.py`
- `agent_harness/non_cash.py`
- `agent_harness/footnotes.py`
- `agent_harness/reproducibility.py`

### B. Modify existing harness steps

- Replace generic `query_erp` naming with SEFA-specific `identify_funds_and_filter_gl`, or keep old name as an alias.
- Add `identify_and_validate_alns` after table extraction / before final reconciliation.
- Add `identify_subrecipients_and_non_cash` before report generation.
- Integrate `assess_major_programs` into the full run.
- Add report tabs for major programs, subrecipients, non-cash assistance, unresolved ALNs, and reconciliation exceptions.

### C. Strengthen deterministic controls

- Add `strict_mode=True` default.
- Stop report generation on failed required validation gates.
- Cache every LLM/OCR output using SHA-256.
- Pin LLM temperature to `0.0`; set seed where supported.
- Store prompt version/hash in audit trail.
- Never let LLM create financial totals or balances.

---

## 7. Priority implementation order

1. Add canonical schemas and validation gates.
2. Fix/standardize SEFAProcessor imports and update implementation docs.
3. Integrate major-program assessment into full SEFA report flow.
4. Add ALN regex extraction and unresolved ALN review status.
5. Add SAM.gov enrichment.
6. Add grant award OCR and hash cache.
7. Add subrecipient and non-cash modules.
8. Add deterministic footnote templates.
9. Add reproducibility manifest and rerun tests.
10. Add ERP-specific strategies after Excel flow is stable.

---

## 8. Final summary

The current agent harness already supports the central SEFA workpaper flow: file intake, table extraction, variance calculations, GL/cash receipt filtering, GR/(DR), report generation, and audit trail. The PDF's larger automation vision is only partially implemented. The next work should not be a generic CPA automation rebuild; it should extend the current SEFA workflow with missing SEFA-specific components: ALN validation, grant award OCR, SAM.gov enrichment, subrecipient/non-cash tracking, major-program integration, footnote drafting, and reproducibility controls.
