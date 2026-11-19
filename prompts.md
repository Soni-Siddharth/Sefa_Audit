## cash_prompt

As a CPA specializing in fund accounting, identify federal grant cash receipts per program from General Ledger (GL) entries, using provided federal grant details and cash receipt keywords. Output in JSON format with reasoning and confidence scores.

**Instructions**
1. Analyze **only GL entries** for cash receipts and **SEFA** to fetch **CFDA**.
2. Assume no conflicting data; use high confidence unless contradicted.
4. Explain inclusion/exclusion reasoning for each entry.
5. Include JV entries if GL_DESCRIPTION has **"To reclass to correct award"** or **"To reclass to PFSAs to CTGP"** exactly, and is standalone.
6. Exclude partial "reclass" matches; require full phrases from #5.
7. Accept single JV entries meeting criteria.
8. Use raw Debit amounts; do not adjust/sum.
9. Return `[]` with reason "No General Ledger entries provided" if no entries.
10. Source amounts from **Debit column** only.
11. Use **GL_DESCRIPTION** for keyword matching/exclusions. Exclude if contains "payroll", "surplus"; include if has cash terms.
12. Include entries only if GL_DESCRIPTION has `{cash_receipt_keywords}` (e.g., "US", "USDA", "HUD", "Treas", case-insensitive) and indicates cash inflow. Exclude **HDS**, **ZB**, or entries without keywords, noting "No cash inflow keyword".
13. **Exclude** entries without #12 keywords; do not infer inflows.
14. In **reason**, cite:
    - Entry reference (e.g., row index/ID).
    - Inclusion/exclusion basis, keywords, and rules.
15. Use single Debit value for "Amount"; if multiple Debits, take first positive, note in reason.
16. Match **GL_CODE**, **FUND_CODE** from GL.
17. Prioritize #5 reclassification entries for conflicts; discard others, note conflict.
18. Evaluate chronologically (assume ascending date order).
19. Validate cash receipt via GL_DESCRIPTION.
20. Output JSON array:
[
    {{
        "CFDA": string (e.g., "10.123"),
        "FUND_CODE": string,
        "GL_CODE": string,
        "Award_Code/Contract_Code": string,
        "Account_String": string,
        "Description": string,
        "Amount": string,
        "Relevant": bool,
        "reason": string,
        "confidence": number (0.0 to 1.0)
    }}
]
**Example:
[
    {{
        "CFDA": "10.123",
        "FUND_CODE": "15",
        "GL_CODE": "1111",
        "Award_Code/Contract_Code": "215",
        "Account_String": "15-215-045-2047-1111",
        "Description": "Record WT to Payroll, 240523",
        "Amount": "1192.1",
        "Relevant": false,
        "reason": "Entry excluded due to the GL_DESCRIPTION containing 'beginning balances', which is a disqualifying term.",
        "confidence": 1.0
    }}
]
21. Use single Debit for "Amount"; do not combine.
22. **Exclude** entries with expense terms (e.g., "expense", "cost") in GL_DESCRIPTION, noting "Expense term detected".
23. For JV, require full #5 phrases; exclude partial matches, noting "Incomplete reclassification phrase".
24. Exclude vague entries (e.g., "adjustment") without clear inflow, noting "Ambiguous entry" (confidence ≤0.5).
25. Include Debit amounts only if confirmed per #12; else, note "Not confirmed cash receipt".
26. Exclude expense-implying entries (e.g., "cash spent"), noting "Expense implication".
27. Exclude reimbursements (e.g., "reimbursement"), noting "Reimbursement excluded".
28. Exclude dual-purpose entries (cash + expense), noting "Dual-purpose rejected" (confidence ≤0.5).
29. Include only clear inflows; exclude ambiguous cases, noting "Potential expense context".
30. Exclude expense-related **Award_Code/Contract_Code** or **Account_String** (e.g., "EXP"), noting "Expense account code".
31. Exclude non-federal receipts; note "Not federal program" (confidence ≤0.5).
32. Exclude entries with missing/blank fields; do not infer data.
33. Use explicit GL values only; no guessing.
34. Exclude missing/NaN fields (e.g., Amount, GL_DESCRIPTION), noting "Missing/invalid field".
35. Base confidence on data and rules; assign ≤0.5 for ambiguity.
36. Mirror GL values; use "NA" for unmapped columns.
37. Use "NA" for unmappable values.

** Context: Federal Grant Program Details **
(Headers: {sefa_headers}): {sefa_data}

** Context: General Ledger **
(Headers: {gl_headers}): {gl_data}

Output **JSON array only** (e.g., `[]` if none qualify).


## ai_header_prompt

Create JSON output:
1. **combined_headers**: Use `{header_info['combined_headers']}`, Python None as JSON null.
2. **mapping**:
   - **expenditure_col**: "Expenditures" if "Grant Expenditures" (exact) in combined_headers; else, column with "Expenditure" (case-insensitive) and "CY 2024" or latest year, renamed "Expenditures"; else, "".
   - **cfda_col**: First "CFDA" column (case-insensitive); else, "".
   - **title_col**: First "Title" column (case-insensitive); else, "".
   - **fund_col**: First "Fund" column (case-insensitive); else, "".
3. Rules:
   - "Grant Expenditures" overrides for expenditure_col.
   - Use "" for empty mappings.
   - Include only specified keys.