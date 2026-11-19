import pandas as pd
import re
from typing import List

# -------------------------
# 1. LOAD DATA
# -------------------------
df = pd.read_excel(r"D:\Files\Fund_wise_sefa\1. Client 01\gl.xlsx")
keywords_df = pd.read_csv("cash_recipts_key_words.csv")

# -------------------------
# 2. PREPARE KEYWORDS
# -------------------------
keywords: List[str] = (
    keywords_df.iloc[:, 0]
    .dropna()
    .astype(str)
    .str.strip()
    .tolist()
)

pattern = r"|".join(map(re.escape, keywords))

# -------------------------
# 3. FILTER CASH RECEIPTS
# -------------------------
filtered_df = df[
    df["DocDesc"]
    .astype(str)
    .str.contains(pattern, case=False, na=False, regex=True)
].copy()

# -------------------------
# 4. CLEAN NUMERIC COLUMNS
# -------------------------
def clean_amount(col: pd.Series) -> pd.Series:
    return (
        col.astype(str)
        .str.replace(",", "", regex=False)
        .str.replace("-", "0", regex=False)
        .astype(float)
    )

filtered_df["Debit"] = clean_amount(filtered_df["Debit"])
filtered_df["Credit"] = clean_amount(filtered_df["Credit"])
filtered_df["Net"] = clean_amount(filtered_df["Net"])

# -------------------------
# 5. EXTRACT CFDA (IMPORTANT)
# -------------------------
# If CFDA exists in description like "14.871"
filtered_df["CFDA"] = (
    filtered_df["DocDesc"]
    .str.extract(r'(\d{2}\.\d{3})')  # standard CFDA pattern
)

# fallback if missing → you can map later if needed
filtered_df["CFDA"] = filtered_df["CFDA"].fillna("UNKNOWN")

# -------------------------
# 6. GROUPING
# -------------------------
grouped = (
    filtered_df
    .groupby(["Fund Code", "CFDA"], dropna=False)
    .agg(
        total_debit=("Debit", "sum"),
        total_credit=("Credit", "sum"),
        total_net=("Net", "sum"),
        txn_count=("Net", "count")
    )
    .reset_index()
)

# -------------------------
# 7. OPTIONAL: SORT
# -------------------------
grouped = grouped.sort_values(
    by=["Fund Code", "CFDA"]
)

# -------------------------
# 8. SAVE OUTPUTS
# -------------------------
filtered_df.to_csv("filtered_cash_receipts.csv", index=False)
grouped.to_csv("cash_receipts_summary.csv", index=False)

print("Done")


# import json
# import pandas as pd

# # -------------------------
# # 1. LOAD JSON FILE
# # -------------------------
# with open(r"D:\CODE\Sefa-Audit_new\uploaded_data\plumas_test_20260401\2023\cash_receipt_cache.json", "r", encoding="utf-8") as f:
#     data = json.load(f)

# # -------------------------
# # 2. EXTRACT + PARSE INNER JSON STRINGS
# # -------------------------
# rows = []

# for fund_key, fund_data in data.items():
#     responses = fund_data.get("responses", [])
    
#     for response_str in responses:
#         try:
#             # each response is a STRING → parse again
#             parsed_list = json.loads(response_str)
            
#             if isinstance(parsed_list, list):
#                 rows.extend(parsed_list)
                
#         except json.JSONDecodeError:
#             continue  # skip bad entries safely

# # -------------------------
# # 3. CREATE DATAFRAME
# # -------------------------
# df = pd.DataFrame(rows)

# # -------------------------
# # 4. CLEAN TYPES
# # -------------------------
# df["Amount"] = pd.to_numeric(df["Amount"], errors="coerce")
# df["confidence"] = pd.to_numeric(df["confidence"], errors="coerce")

# # optional: boolean normalization
# df["Relevant"] = df["Relevant"].astype(bool)

# # -------------------------
# # 5. FINAL OUTPUT
# # -------------------------
# print(df.shape)
# print(df.head())

# # save if needed
# df.to_csv("parsed_llm_output1.csv", index=False)