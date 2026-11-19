# Automate Non-Profit CPA / SEFA Processes - Agent Harness Gap Review

Source reviewed: `automate non profit CPA processes.pdf`
Code/docs reviewed: `agent_harness/`, `Agent_Harness_Implementation.md`, related processors/strategies.

## 1. PDF target blueprint

The PDF asks for a deterministic, Python-first agent harness to automate SEFA for non-profit CPA audits with these major capabilities:

1. Data ingestion and schema standardization for TB, GL, prior-year SEFA/report, grant award documents, SAM.gov data, and Uniform Guidance thresholds.
2. Strategy-pattern support for multiple accounting systems plus Excel artifacts.
3. Deterministic validation and reconciliation: debits/credits, SEFA vs TB, GL grouped by ALN, grant draws/revenues/expenditures variances.
4. Federal program identification and enrichment: ALN regex extraction, OCR/LLM fallback from grant PDFs, SAM.gov validation.
5. Subrecipient and non-cash assistance isolation.
6. Major program determination: Type A/B threshold, risk assessment, major-program flagging.
7. Audit-ready report generation: SEFA matrix, reconciliation tabs, footnotes, Excel/PDF draft.
8. Reproducibility guardrails: no LLM guessing, temperature/seed control, strict JSON, content-hash caching, deterministic fallback values.

## 2. What is already covered in the current harness

### Covered / mostly covered

- **Fixed agent pipeline exists**: `agent_harness/harness.py` runs a structured pipeline: `load_documents`, `extract_tables`, `validate_totals`, `query_erp`, `compare_values`, `generate_report`, `save_audit_trail`, `return_result`.
- **Input discovery exists**: detects SEFA, TB, BB, GL, and up to two report PDFs from a client folder.
- **Excel/CSV artifact support exists**: SEFA/TB/BB/GL are read from `.csv`, `.xlsx`, `.xls`.
- **Column alias normalization exists**: SEFA and GL columns are normalized to canonical names like `CFDA`, `FUND_CODE`, `EXPENDITURES`, `GL_DESCRIPTION`, `AMOUNT`.
- **Some strategy pattern exists**: current repo has file processors and header strategies, e.g. `SEFAStrategyManager`, `TBStrategyManager`, `GLStrategyManager`, `BBStrategyManager`, plus single/multi-row header strategies.
- **SEFA vs TB validation exists**: `validate_totals` calls existing calculation engines to produce expense variance, beginning balance, and validation issues.
- **GL/TB filtering exists**: `query_erp` filters by SEFA fund codes, TB cash/investment map descriptions, and GL cash receipt keywords.
- **Cash receipt classification exists**: `compare_values` calculates GR/(DR) and uses an LLM prompt to classify GL cash receipt rows.
- **Audit trail/memory exists**: writes `audit_trail.json` and `harness_memory.json` with step status, report path, validation issues, and LLM analysis.
- **Excel report generation exists**: `generate_report` writes an Excel workbook using `app.generate_sefa_excel_output`, with fallback workbook creation.
- **Major program skill partly exists**: `assess_major_programs` can parse `MAJOR_PROGRAMS.xlsx` or compute live Type A/B data using `RiskQA.typeAB`.
- **Planner/tool registry exists**: `planner.py` and `tools.py` support selecting full pipeline, validation, cash receipts, reports, prior run queries, and major program questions.
- **LLM is optional**: harness continues without LLM if initialization fails, which supports deterministic non-LLM operation for core calculations.

## 3. What is remaining / not yet covered

### High-priority gaps

- **No true accounting-software strategy abstraction**: the PDF asks for `AccountingStrategy` implementations for NetSuite, QuickBooks, Financial Edge, Excel, etc. Current strategies mainly handle file/header formats, not ERP-specific extraction/connectors.
- **No strict unified schema model**: no Pydantic/immutable schema for standardized transactions with required fields such as `account_id`, `account_name`, `transaction_date`, `amount`, `description`, `source_file`, `debit`, `credit`, `fund_code`, `aln`.
- **No debit/credit checksum halt**: the PDF says validation should halt immediately if debits/credits or TB totals fail. Current harness records issues but generally continues.
- **No deterministic ALN enrichment pipeline**: column aliasing supports CFDA/ALN names, but there is no dedicated regex scanner over GL descriptions/grant docs, no `ALN_UNKNOWN_PENDING_REVIEW`, and no enrichment table.
- **No SAM.gov API validation**: official ALN title/agency validation is not implemented.
- **No grant award PDF OCR/vector/Obsidian workflow**: report PDFs are tracked, but grant award documents are not discovered, OCRed, embedded, cached, or used for missing ALN extraction.
- **No subrecipient isolation module**: current cash-receipt logic does not calculate amounts passed through to subrecipients by ALN.
- **No non-cash assistance module**: no rules for vaccines, commodities, loans, insurance, donated property, or other non-cash assistance.
- **Report footnotes are not fully covered**: no deterministic Jinja2 footnote templates for de minimis indirect cost rate, basis of accounting, loans/non-cash assistance, subrecipient amounts, or pass-through details.
- **No PDF compliance draft output**: current report generation is Excel-focused.
- **No LLM/OCR content-hash cache**: cash receipt LLM results are stored in run state but not keyed by SHA-256 of input snippets/PDFs for guaranteed repeatability.
- **No explicit LLM seed/temperature control in harness**: reproducibility settings are not enforced centrally.

### Medium-priority gaps

- **Pass-through entity/PTE fields are missing**: no standardized tracking of PTE name or PTE identifying number.
- **Federal/state/pass-through stream isolation is incomplete**: `query_erp` asks an LLM to classify fund codes, but there is no deterministic funding-stream schema or validation.
- **Draws vs revenue vs expenditures reconciliation is incomplete**: current cash receipt and GR/(DR) logic exists, but a formal three-way variance log by ALN is not implemented.
- **Major program determination is not integrated into the default pipeline**: `assess_major_programs` exists as a skill, but it is excluded from `PIPELINE_STEPS`, so a full run may not automatically include Type A/B/major-program output.
- **Risk logic relies partly on legacy files/PDF assessment**: live Type A/B exists, but prior risk/low-risk auditee logic should be formalized and tested as deterministic rules.
- **The implementation document is stale**: `Agent_Harness_Implementation.md` describes an older 8-step harness and misses the current `tools.py` registry and `assess_major_programs` / `query_previous_results` skills.

## 4. What has to be changed

### Architecture changes

1. **Add formal accounting ingestion strategies**
   - Create `AccountingIngestionBase` with a typed `load()` / `standardize()` contract.
   - Add `ExcelManualStrategy` first.
   - Later add `QuickBooksStrategy`, `NetSuiteStrategy`, `FinancialEdgeStrategy`.
   - Return the same canonical schema for every source.

2. **Add canonical Pydantic schemas**
   - `StandardTransaction`
   - `TrialBalanceAccount`
   - `SEFAProgram`
   - `GrantAwardMetadata`
   - `ALNEnrichment`
   - `SubrecipientPayment`
   - `ReconciliationIssue`

3. **Split deterministic core from LLM extraction**
   - Deterministic Python should own all balances, thresholds, grouping, tie-outs, and report numbers.
   - LLM should only extract/classify ambiguous text and must return strict JSON.

4. **Add halt-on-failed-check behavior**
   - If debit/credit checksum, SEFA/TB tie-out, or schema validation fails, stop financial outputs unless explicitly run in review mode.

5. **Add ALN identification and SAM.gov enrichment step**
   - Regex scan GL and SEFA descriptions.
   - OCR grant award PDFs only when ALN is missing.
   - Validate discovered ALNs against SAM.gov.
   - Store unknowns as `ALN_UNKNOWN_PENDING_REVIEW`, never guessed.

6. **Add grant document OCR and cache layer**
   - Discover grant award PDFs separately from prior audit reports.
   - Extract OCR text.
   - Cache OCR and LLM extraction by SHA-256 hash of file/snippet.

7. **Add subrecipient/non-cash modules**
   - Deterministic keyword/vendor list filters.
   - Optional LLM verification for ambiguous vendor vs subrecipient classification.
   - Output total subrecipient amounts by ALN.

8. **Integrate major-program step into full run**
   - Decide whether `assess_major_programs` should be part of `PIPELINE_STEPS` or always run before `generate_report`.
   - Add workbook tabs for Type A/B thresholds, risk, major-program candidate logic, and amount-to-test.

9. **Add footnote generation**
   - Use Jinja2/static templates.
   - Insert only deterministic values.
   - Include de minimis rate, basis of accounting, non-cash assistance, loans, pass-through/subrecipient disclosures.

10. **Make reproducibility explicit**
    - Add central LLM settings: temperature `0.0`, fixed seed where provider supports it, model/version pinning.
    - Cache all LLM/OCR outputs.
    - Log input hashes and prompt versions in audit trail.

### Code cleanup/fixes

- Verify `SEFAProcessor` imports: docs mention an issue importing from `strategies.sefa_strategy_manager`; current code should consistently import the real class from `ui.ui` or expose it cleanly.
- Update `Agent_Harness_Implementation.md` to match current `harness.py`, `tools.py`, planner, query skills, and major-program skill.
- Add tests for repeatability: same inputs should produce byte-identical or value-identical outputs, excluding timestamps/paths.
- Add tests for failed checksum halting and `ALN_UNKNOWN_PENDING_REVIEW` behavior.

## 5. Suggested revised pipeline

1. `discover_artifacts`
2. `ingest_accounting_data` using ERP/Excel strategy
3. `standardize_schema` using Pydantic validation
4. `validate_checksums_and_tieouts`
5. `identify_and_enrich_alns`
6. `reconcile_expenditures_revenues_draws`
7. `identify_subrecipients_and_non_cash`
8. `assess_major_programs`
9. `generate_sefa_report_and_footnotes`
10. `save_audit_trail_and_cache`
11. `return_result`

## 6. Current status summary

The current harness already covers the core SEFA file workflow, variance calculations, GL cash receipt filtering/classification, report generation, audit trail, planner, and partial Type A/B major-program assessment. The main missing work is to convert it from a SEFA analysis workflow into the full deterministic, ERP-extensible, audit-ready automation harness described in the PDF: canonical schemas, accounting software strategies, ALN/SAM.gov enrichment, grant document OCR, subrecipient/non-cash tracking, deterministic footnotes, and reproducibility caching/guardrails.
