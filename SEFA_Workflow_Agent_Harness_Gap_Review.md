# SEFA Workflow Agent Harness Gap Review

Source reference: `automate non profit CPA processes.pdf`  
Implementation reviewed: `agent_harness/`, `Agent_Harness_Implementation.md`, SEFA processors/strategies, `app.py`, `RiskQA/`

> The PDF is treated as the automation vision. The actual target design in this document is based on the SEFA workflow and the current harness step process, not on a generic CPA automation flow.

---

## 1. Executive summary

The current agent harness already automates a meaningful part of the SEFA workpaper process:

- It discovers SEFA/TB/BB/GL files.
- It reads Excel/CSV artifacts.
- It normalizes some SEFA and GL columns.
- It calculates SEFA-to-TB expense variance.
- It calculates beginning balance variance where BB files exist.
- It filters fund codes and GL rows relevant to SEFA cash receipts.
- It performs GR/(DR) comparison.
- It generates an Excel report.
- It writes audit trail and harness memory files.
- It has a separate major-program assessment skill.

However, the harness is still closer to a **SEFA analysis/reporting assistant** than a complete **audit-ready SEFA automation harness**. The biggest missing areas are:

1. Formal SEFA-specific schemas and validation gates.
2. Grant award document ingestion and OCR.
3. ALN/CFDA extraction, validation, and SAM.gov enrichment.
4. Pass-through entity and award metadata tracking.
5. Subrecipient and non-cash assistance tracking.
6. Major-program determination fully integrated into the default workflow.
7. Deterministic footnote generation.
8. Reproducibility controls such as input hashes, prompt hashes, and LLM/OCR caching.

The recommended direction is to keep the current SEFA workflow, but strengthen it into a deterministic pipeline where Python owns all calculations and LLM/OCR is used only for controlled extraction or review support.

---

## 2. PDF intent translated into SEFA workflow terms

The PDF describes a broad goal: automate non-profit CPA processes, starting with complete SEFA automation. For this codebase, that translates into the following SEFA-specific objective:

> Generate an audit-ready SEFA package that ties to the Trial Balance, reconciles GL activity, validates ALN/CFDA program data, identifies major programs, tracks subrecipient/non-cash amounts, produces required footnote support, and leaves a complete audit trail showing how every amount was derived.

### Required SEFA inputs

| Input | Purpose in SEFA workflow | Current support |
|---|---|---|
| Current-year SEFA | Starting SEFA schedule / program listing | Supported as Excel/CSV |
| Trial Balance | Tie SEFA expenditures to accounting records | Supported as Excel/CSV |
| General Ledger | Transaction-level support for draws, receipts, expenditures, and subrecipient payments | Supported as Excel/CSV |
| Beginning Balance / Prior-year TB | Beginning balance and prior-year comparison support | Supported where BB file is present |
| Prior-year audit reports | Risk assessment / prior findings / major program context | Partially supported |
| Grant award documents | ALN, award title, agency, PTE, award period, terms | Not fully supported |
| SAM.gov Assistance Listings | Official ALN validation and program metadata | Not supported |
| Subrecipient list/vendor master | Identify amounts passed through to subrecipients | Not supported as formal input |
| Non-cash/loan schedules | Required SEFA disclosures | Not supported |
| Uniform Guidance thresholds | Type A/B and major program determination | Partially supported through `RiskQA.typeAB` |

---

## 3. Current harness architecture observed

### 3.1 Default pipeline

The default harness pipeline is implemented in `agent_harness/harness.py` and driven through `PIPELINE_STEPS` from `agent_harness/tools.py`:

1. `load_documents`
2. `extract_tables`
3. `validate_totals`
4. `query_erp`
5. `compare_values`
6. `generate_report`
7. `save_audit_trail`
8. `return_result`

### 3.2 Additional skills/tools

The codebase also includes two useful non-default skills:

- `query_previous_results`
  - Reads prior harness outputs and answers questions about previous run results.

- `assess_major_programs`
  - Parses prior `MAJOR_PROGRAMS.xlsx` if present.
  - Otherwise can compute Type A/B classification from loaded SEFA data using `RiskQA.typeAB`.

### 3.3 Existing output artifacts

The current harness can produce:

- Excel report workbook.
- `audit_trail.json`.
- `harness_memory.json`.
- Structured final result dictionary.

### 3.4 Current deterministic vs LLM split

Current deterministic components:

- File loading.
- DataFrame transformations.
- Column aliasing.
- Expense variance calculation.
- Beginning balance calculation.
- GR/(DR) calculation.
- Workbook creation.
- Type A/B threshold calculations through `RiskQA.typeAB`.

Current LLM-assisted components:

- Schema sanity-check commentary.
- Variance anomaly commentary.
- Fund classification.
- Cash receipt classification.
- Executive summary.
- Prior-result question answering.

This split is directionally correct, but needs stronger guardrails so that LLM output never becomes an unsupported financial balance or authoritative compliance value.

---

## 4. Detailed coverage map by current harness step

## Step 1: `load_documents`

### Current behavior

The harness scans the upload/meta folder and classifies files based on filenames:

- SEFA file if name contains `sefa` and extension is Excel/CSV.
- TB file if name starts with `tb` or contains `trial_bal`.
- BB file if name starts with `bb` or contains `begin`.
- GL file if name starts with `gl` or contains `general_ledger`.
- Up to two report PDFs if filename contains `report`.

### Covered from PDF/SEFA workflow

- Basic client artifact intake.
- Current-year SEFA file detection.
- Trial Balance detection.
- General Ledger detection.
- Beginning Balance detection.
- Prior audit report detection.

### Remaining gaps

- Grant award documents are not separately identified.
- Subrecipient schedules are not identified.
- Non-cash assistance schedules are not identified.
- Loan schedules are not identified.
- Vendor/subrecipient master lists are not identified.
- SAM.gov API configuration is not part of intake.
- There is no required-file manifest by engagement type.

### Required changes

Add a typed artifact discovery model, for example:

```python
ArtifactInventory:
  sefa_files: list[Path]
  trial_balance_files: list[Path]
  beginning_balance_files: list[Path]
  general_ledger_files: list[Path]
  prior_audit_reports: list[Path]
  grant_award_documents: list[Path]
  subrecipient_schedules: list[Path]
  non_cash_schedules: list[Path]
  loan_schedules: list[Path]
  vendor_master_files: list[Path]
  config_files: list[Path]
```

### Acceptance criteria

- A run should clearly state which required and optional SEFA artifacts were found.
- Missing required artifacts should produce a blocking validation issue.
- Missing optional artifacts should produce a review warning, not a crash.

---

## Step 2: `extract_tables`

### Current behavior

- Reads SEFA/TB/BB/GL files using pandas.
- Supports CSV and Excel.
- Stores report PDF paths.
- Applies SEFA and GL column alias normalization.
- Optionally asks LLM for a schema sanity check.

### Covered from PDF/SEFA workflow

- Data ingestion for Excel/CSV accounting artifacts.
- Initial schema normalization.
- Some flexibility for different column names.

### Remaining gaps

- No dedicated accounting software ingestion strategy.
- No Pydantic or strict canonical schema validation.
- TB and BB aliases are less formal than SEFA/GL aliases.
- No immutable normalized transaction layer.
- No extraction from grant award PDFs.
- No OCR or vector/document store integration.

### Required changes

Introduce two layers:

1. **Ingestion strategy layer**
   - Handles file/source-specific quirks.
   - Examples: Excel manual exports, QuickBooks export, NetSuite export, Financial Edge export.

2. **Canonical schema layer**
   - Validates that all downstream steps receive the same required fields.

Suggested schema examples:

```python
StandardGLTransaction:
  transaction_id: str | None
  transaction_date: date | None
  fund_code: str
  account_id: str
  account_name: str | None
  description: str
  vendor_name: str | None
  debit: Decimal | None
  credit: Decimal | None
  amount: Decimal
  source_file: str
  source_row_number: int
```

```python
SEFAProgramRow:
  aln: str | None
  program_name: str | None
  federal_agency: str | None
  pass_through_entity: str | None
  pte_identifying_number: str | None
  fund_code: str
  expenditures: Decimal
  source_file: str
  source_row_number: int
```

### Acceptance criteria

- All downstream steps should consume canonical schemas, not raw source-specific columns.
- Invalid rows should be quarantined in a review table.
- Column mapping decisions should be written to the audit trail.

---

## Step 3: `validate_totals`

### Current behavior

- Normalizes SEFA columns.
- Filters SEFA rows with CFDA/ALN.
- Calculates expense variance between SEFA and TB.
- Calculates beginning balance variance if BB data exists.
- Flags variance/difference rows greater than tolerance.
- Optionally asks LLM for anomaly commentary.

### Covered from PDF/SEFA workflow

- SEFA-to-TB validation.
- Beginning balance validation.
- Deterministic variance detection.
- Audit issue logging.

### Remaining gaps

- Validation issues do not always halt downstream processing.
- Debit/credit balancing is not a formal gate.
- Trial Balance totals and GL totals are not reconciled through a formal workflow.
- Materiality/tolerance policy is not configurable beyond implicit logic.
- No review status classification such as `BLOCKING`, `WARNING`, `INFO`.

### Required changes

Create validation gates:

| Gate | Purpose | Severity |
|---|---|---|
| Required columns present | Confirm source can be processed | Blocking |
| Debit/credit or net amount valid | Confirm accounting integrity | Blocking |
| SEFA expenditures tie to TB federal expenditures | Confirm SEFA completeness | Blocking or review based on mode |
| GL total ties to TB account activity | Confirm GL support completeness | Blocking |
| Beginning balance ties to prior-year source | Confirm rollforward support | Warning/blocking depending on workflow |
| ALN present or review status assigned | Confirm program identification | Blocking before final report |

### Acceptance criteria

- In `strict_mode`, the harness should stop before report generation if blocking gates fail.
- Every validation issue should have source file, row/fund/ALN where available, amount, expected amount, actual amount, and recommended fix.

---

## Step 4: `query_erp`

### Current behavior

Despite the name, this step does not query a live ERP. It performs file-based filtering:

- Builds unique fund codes from SEFA.
- Filters TB by fund codes and cash/investment map descriptions.
- Extracts relevant GL codes.
- Filters GL rows by cash receipt keywords.
- Optionally asks LLM to classify fund codes as federal/non-federal/uncertain.

### Covered from PDF/SEFA workflow

- Identifies funds relevant to SEFA.
- Narrows GL data to likely cash receipt activity.
- Provides a starting point for drawdown/revenue reconciliation.

### Remaining gaps

- No real ERP connector or strategy.
- No standardized federal/state/pass-through classification.
- Fund classification relies partly on LLM rather than deterministic metadata.
- PTE and award identification are missing.

### Required changes

Rename conceptually to:

`identify_funds_and_filter_gl`

Then add a separate future layer:

`accounting_source_strategy`

This avoids implying a live ERP call where the current implementation is actually file-based.

### Acceptance criteria

- Each selected GL row should be traceable to fund code, GL code, source row, and filter reason.
- Excluded rows should be optionally auditable when debug/review mode is enabled.

---

## Step 5: `compare_values`

### Current behavior

- Calculates GR/(DR) using SEFA and TB.
- Runs LLM cash receipt classification on filtered GL batches.
- Produces cash receipt responses by fund.

### Covered from PDF/SEFA workflow

- Grant receipts vs disbursement comparison.
- GL cash receipt review.
- Partial draw/revenue/expenditure support.

### Remaining gaps

- LLM responses are not content-hash cached.
- Same input may not guarantee identical LLM classification unless model behavior is controlled and cached.
- No formal drawdown vs revenue vs expenditure reconciliation table by ALN.
- No separation of federal receipts, refunds, transfers, and non-federal revenue in a canonical ledger.

### Required changes

Add a formal reconciliation table:

```python
ALNReconciliation:
  aln: str
  fund_code: str
  sefa_expenditures: Decimal
  tb_federal_revenue: Decimal
  gl_cash_receipts: Decimal
  drawdowns: Decimal | None
  variance_expenditures_to_revenue: Decimal
  variance_receipts_to_revenue: Decimal
  status: Literal["TIED", "VARIANCE", "PENDING_REVIEW"]
```

LLM cash classification should become:

1. Deterministic keyword/rule classification.
2. LLM only for ambiguous rows.
3. Hash-cache by prompt + row batch + model config.
4. Manual review for low confidence.

### Acceptance criteria

- Every cash receipt amount in the final report must map to GL source rows.
- Every LLM-classified item must include prompt hash, input hash, model name, confidence, and review status.

---

## Step 6: `generate_report`

### Current behavior

- Builds a cash receipt DataFrame from LLM results.
- Calls `generate_sefa_excel_output` from `app.py`.
- Saves an Excel workbook.
- Optionally asks LLM for an executive summary.

### Covered from PDF/SEFA workflow

- Excel report generation.
- Workpaper-style output.
- Summary generation.

### Remaining gaps

- No deterministic footnote generation.
- No PDF draft output.
- Major program results are not guaranteed to be included.
- Subrecipient/non-cash tabs are missing.
- Unresolved ALN/review exception tabs are missing.

### Required changes

Final workbook should include at least:

1. Final SEFA matrix.
2. SEFA-to-TB reconciliation.
3. GL transaction support.
4. Cash receipts / GR-DR support.
5. ALN validation and SAM.gov enrichment.
6. Subrecipient amounts by ALN.
7. Non-cash assistance by ALN.
8. Major program determination.
9. Footnote support.
10. Review exceptions / unresolved items.
11. Audit trail summary.

### Acceptance criteria

- Workbook should be reproducible from source data.
- No final report should include unresolved blocking exceptions without clear labeling.
- Footnote values should come from deterministic tables, not free-form LLM text.

---

## Step 7: `save_audit_trail`

### Current behavior

- Writes step statuses.
- Writes validation status/issues.
- Writes LLM analysis snippets.
- Writes report path.

### Covered from PDF/SEFA workflow

- Basic audit trail.
- Run status history.
- Evidence of AI-assisted commentary.

### Remaining gaps

- No source file hashes.
- No normalized data hash.
- No prompt version/hash.
- No OCR cache references.
- No LLM cache hits/misses.
- No exact validation gate summary.

### Required changes

Add a reproducibility manifest:

```json
{
  "run_id": "...",
  "strict_mode": true,
  "source_files": [
    {"path": "...", "sha256": "...", "type": "gl"}
  ],
  "normalized_tables": {
    "gl_hash": "...",
    "sefa_hash": "..."
  },
  "prompt_versions": {
    "cash_receipt_prompt": "sha256:..."
  },
  "llm_config": {
    "provider": "ollama",
    "model": "...",
    "temperature": 0.0,
    "seed": 123
  },
  "validation_gates": [
    {"name": "sefa_tb_tieout", "status": "passed"}
  ]
}
```

### Acceptance criteria

- A reviewer can rerun the same inputs and understand whether outputs changed.
- Any non-deterministic component is either cached or clearly marked as review-only.

---

## Step 8: `return_result`

### Current behavior

Returns final structured result with:

- Validation status.
- Validation issues.
- Risk level.
- Samples of output DataFrames.
- Cash receipt funds.
- LLM analysis.
- Report path.
- Audit trail path.
- Step statuses.

### Covered from PDF/SEFA workflow

- Structured API response.
- Useful summary for UI/API integration.

### Remaining gaps

- Does not yet return unresolved ALNs, subrecipient totals, non-cash totals, SAM.gov validation status, validation gate status, or reproducibility manifest path.

### Required changes

Add result fields:

```python
{
  "blocking_issues": [...],
  "warnings": [...],
  "unresolved_alns": [...],
  "sam_validation_summary": {...},
  "subrecipient_totals_by_aln": [...],
  "non_cash_totals_by_aln": [...],
  "major_programs": [...],
  "type_a_threshold": ..., 
  "reproducibility_manifest_path": "..."
}
```

---

## 5. Additional skill: `assess_major_programs`

### Current behavior

This skill can:

- Parse an existing `MAJOR_PROGRAMS.xlsx`.
- Compute Type A/B classifications from SEFA data.
- Estimate amount to be tested based on risk level.
- Answer questions about major programs using LLM based on available data.

### Covered

- Type A/B classification.
- Type A threshold calculation.
- Type B major candidate floor.
- Amount-to-test calculation.
- Prior-year major-program question support.

### Remaining gaps

- Not part of default full pipeline.
- Risk criteria are not fully converted into deterministic harness-level rules.
- Prior findings, low-risk auditee status, and major-program carryforward rules are not fully formalized.
- Results are not guaranteed to be included in generated report.

### Required changes

- Add `assess_major_programs` to the standard full SEFA run, preferably after ALN/expenditure reconciliation and before report generation.
- Output a major-program workpaper tab.
- Store threshold calculations in audit trail.
- Add deterministic risk/low-risk auditee criteria as explicit rule functions.

---

## 6. SEFA components covered vs remaining

| Component | Status | Notes |
|---|---|---|
| SEFA intake | Covered | Excel/CSV supported |
| TB intake | Covered | Excel/CSV supported |
| GL intake | Covered | Excel/CSV supported |
| BB intake | Covered | Optional |
| Prior audit reports | Partially covered | Used in some risk paths |
| Grant award PDFs | Missing | Need OCR and metadata extraction |
| ERP strategy pattern | Partially covered | File/header strategies exist, not true ERP strategies |
| Canonical schemas | Missing | Needed for reliable pipeline |
| SEFA-to-TB reconciliation | Covered | Needs stronger validation gates |
| Beginning balance reconciliation | Covered | Needs standardized issue output |
| GL cash receipt filtering | Covered | Needs deterministic auditability and cache |
| GR/(DR) calculation | Covered | Needs formal ALN reconciliation table |
| ALN regex extraction | Missing | Needed from GL/grant docs |
| SAM.gov validation | Missing | Needed for official agency/title |
| Pass-through entity tracking | Missing | Needed for SEFA matrix and footnotes |
| Subrecipient tracking | Missing | Needed by ALN |
| Non-cash tracking | Missing | Needed for disclosures |
| Major program Type A/B | Partially covered | Skill exists, not default full flow |
| Risk assessment | Partially covered | Needs deterministic rules |
| Excel report | Covered | Needs more tabs |
| PDF draft | Missing | Optional but requested by PDF |
| Footnote drafting | Missing/partial | Needs deterministic templates |
| Audit trail | Covered | Needs hashes/manifest |
| LLM reproducibility | Partial | Needs temperature/seed/cache/prompt hashes |

---

## 7. Recommended SEFA-first revised pipeline

The revised pipeline should be built around SEFA workpapers:

1. `discover_sefa_artifacts`
   - Locate all required and optional SEFA artifacts.

2. `ingest_and_standardize_accounting_files`
   - Use Excel strategy first.
   - Add ERP strategies later.
   - Convert everything to canonical schemas.

3. `validate_required_columns_and_checksums`
   - Required columns.
   - Debit/credit integrity.
   - Source file completeness.

4. `reconcile_sefa_to_tb`
   - Existing expense variance logic.
   - Blocking issue if SEFA does not tie to TB in strict mode.

5. `calculate_beginning_balance_variance`
   - Existing BB/prior-year logic.

6. `identify_funds_and_filter_gl`
   - Existing fund, TB, and GL filtering logic.

7. `identify_and_validate_alns`
   - Regex extraction.
   - Grant award OCR fallback.
   - SAM.gov validation.
   - Unknown ALN review queue.

8. `reconcile_receipts_drawdowns_expenditures`
   - Existing GR/(DR) and cash receipt logic.
   - Add formal ALN/fund reconciliation table.

9. `identify_subrecipients_and_non_cash`
   - New module.
   - Track amounts by ALN.

10. `assess_major_programs`
   - Integrate current skill into default report flow.

11. `generate_sefa_workbook_and_footnotes`
   - Existing Excel generation plus new tabs and deterministic footnotes.

12. `save_audit_trail_and_reproducibility_manifest`
   - Existing audit trail plus hashes, prompt versions, validation gates.

13. `return_result`
   - API/UI summary with output paths and unresolved review items.

---

## 8. Suggested new files/modules

| File/module | Purpose |
|---|---|
| `agent_harness/schemas.py` | Canonical Pydantic/dataclass schemas |
| `agent_harness/validation.py` | Validation gates and issue severity |
| `agent_harness/artifacts.py` | Artifact discovery and classification |
| `agent_harness/ingestion/base.py` | Base accounting ingestion strategy |
| `agent_harness/ingestion/excel_strategy.py` | Excel/manual export strategy |
| `agent_harness/ingestion/quickbooks_strategy.py` | Future QuickBooks strategy |
| `agent_harness/ingestion/netsuite_strategy.py` | Future NetSuite strategy |
| `agent_harness/documents/ocr.py` | OCR/text extraction for grant awards |
| `agent_harness/enrichment/aln.py` | ALN regex extraction and normalization |
| `agent_harness/enrichment/sam_gov.py` | SAM.gov Assistance Listing validation |
| `agent_harness/reconciliation.py` | SEFA/TB/GL/receipt reconciliation tables |
| `agent_harness/subrecipients.py` | Subrecipient classification and totals |
| `agent_harness/non_cash.py` | Non-cash assistance detection and totals |
| `agent_harness/footnotes.py` | Deterministic footnote templates |
| `agent_harness/cache.py` | SHA-256 cache for OCR/LLM outputs |
| `agent_harness/reproducibility.py` | Run manifest and deterministic rerun support |

---

## 9. Implementation priority

### Phase 1: Stabilize current SEFA core

1. Fix and standardize `SEFAProcessor` imports.
2. Update implementation documentation to match current `harness.py`, `tools.py`, and skills.
3. Add canonical schemas for SEFA, TB, GL, and BB.
4. Add validation issue severity: `BLOCKING`, `WARNING`, `INFO`.
5. Add strict-mode stopping behavior before report generation.

### Phase 2: Complete required SEFA compliance components

1. Add ALN regex extraction.
2. Add unresolved ALN review queue.
3. Add SAM.gov validation.
4. Add pass-through entity/PTE fields.
5. Integrate `assess_major_programs` into the default run.
6. Add major-program workbook tab.

### Phase 3: Add document intelligence safely

1. Add grant award PDF discovery.
2. Add OCR/text extraction.
3. Add SHA-256 OCR cache.
4. Add LLM structured extraction only for missing fields.
5. Store every extraction with source citation/page/text snippet.

### Phase 4: Add advanced SEFA disclosures

1. Add subrecipient tracking.
2. Add non-cash assistance tracking.
3. Add loan/loan guarantee support if needed.
4. Add deterministic footnote templates.
5. Add optional PDF draft generation.

### Phase 5: Add ERP extensibility

1. Keep Excel/manual strategy as baseline.
2. Add QuickBooks strategy.
3. Add NetSuite strategy.
4. Add Financial Edge strategy.
5. Add tests proving each strategy outputs the same canonical schema.

---

## 10. Key design rules going forward

1. **Python owns the numbers**
   - LLM must never calculate final balances, thresholds, or report amounts.

2. **LLM only extracts or explains**
   - It may classify ambiguous descriptions or extract ALNs from text, but every output must be validated.

3. **No guessing**
   - If ALN, PTE, or amount cannot be validated, mark it pending review.

4. **Every amount must trace to source rows**
   - Final SEFA lines should trace back to TB/GL/source files.

5. **Every non-deterministic result must be cached**
   - OCR and LLM outputs should be keyed by SHA-256 hash.

6. **Audit trail must be reviewer-friendly**
   - Include source files, validation gates, exceptions, prompt/model metadata, and output paths.

7. **Excel first, ERP later**
   - Complete the deterministic Excel-based SEFA workflow before adding live accounting software connectors.

---

## 11. Final conclusion

The current harness has a solid SEFA foundation: intake, table extraction, variance calculations, cash receipt filtering, GR/(DR), report generation, audit trail, planner, and partial major-program assessment. To satisfy the PDF vision in a SEFA-specific way, the next version should not replace this flow. It should extend and harden it.

The most important changes are:

- Add canonical schemas.
- Add validation gates and strict-mode stopping.
- Add ALN/SAM.gov enrichment.
- Add grant award OCR with caching.
- Add subrecipient and non-cash assistance workflows.
- Integrate major-program assessment into the default report flow.
- Add deterministic footnotes.
- Add reproducibility manifest and LLM/OCR cache.

Once those pieces are added, the harness will move from partial SEFA analysis automation to a complete audit-ready SEFA workflow automation system.
