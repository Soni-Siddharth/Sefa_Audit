import pandas as pd

class Group_and_map():
    def __init__(self):
        pass

    def cal_variance(self, sefa_df, tb_df):
        # Check if required columns exist
        if 'FUND_CODE' not in sefa_df.columns or 'EXPENDITURES' not in sefa_df.columns:
            raise ValueError("Required columns 'FUND_CODE' and 'EXPENDITURES' must be present in sefa_df")

        # Convert Normalized_Fund lists to tuples (since it's always a list)
        sefa_df = sefa_df.copy()
        # Ensure numeric values for expenditure
        sefa_df['EXPENDITURES'] = pd.to_numeric(sefa_df['EXPENDITURES'], errors='coerce').fillna(0)

        print(f"Initial DataFrame columns: {sefa_df.columns.tolist()}")
        sefa_df['Normalized_Fund'] = sefa_df['Normalized_Fund'].apply(lambda x: tuple(x))
        # print(True)
        # Clean column names
        sefa_df.columns = [
            f"col_{i}" if (pd.isna(c) or str(c).strip().lower() == "nan") else str(c).strip()
            for i, c in enumerate(sefa_df.columns)
        ]
        # Step 1: Calculate total EXPENDITURES per CFDA
        cfda_expenditures = sefa_df.groupby('CFDA', dropna=False)['EXPENDITURES'].sum().reset_index()
        cfda_expenditures = cfda_expenditures.rename(columns={'EXPENDITURES': 'Total_EXPENDITURES'})
        print(True)
        print("22")
        # Step 2: Group by CFDA and Normalized_Fund, including EXPENDITURES
        grouped_sefa = sefa_df.groupby(['CFDA', 'Normalized_Fund'], dropna=False).agg({
            'EXPENDITURES': 'sum',  # Keep fund-level EXPENDITURES
            # Include other columns by taking first occurrence
            **{col: 'first' for col in sefa_df.columns if col not in ['CFDA', 'Normalized_Fund', 'EXPENDITURES']}
        }).reset_index()
        print("28")
        # Step 3: Merge total EXPENDITURES back to grouped data
        grouped_sefa = grouped_sefa.merge(cfda_expenditures, on='CFDA', how='left')

        # Step 4: Compute TB totals for funds where Map_No starts with '5' or above
        # Normalize tb_df['FUND_CODE'] to string, converting float-like to int if possible
        def fund_to_str(val):
            try:
                fval = float(val)
                ival = int(fval)
                if fval == ival:
                    return str(ival)
                else:
                    return str(fval)
            except Exception:
                return str(val).strip()
        tb_df['FUND_CODE'] = tb_df['FUND_CODE'].apply(fund_to_str)
        tb_df['Amount'] = pd.to_numeric(tb_df['Amount'], errors='coerce').fillna(0)
        tb_balance_map = {}
        for _, row in tb_df.iterrows():
            fund = str(row['FUND_CODE'])  # Convert to string for consistency
            map_value = str(row['Map_No'])
            if map_value[0] >= '5':  # Filter Map_No >= '5'
                tb_balance_map[fund] = round(tb_balance_map.get(fund, 0) + row['Amount'], 2)

        # Step 5: Explode Normalized_Fund tuples into individual funds
        exploded_sefa = grouped_sefa.explode('Normalized_Fund')
        exploded_sefa['Normalized_Fund'] = exploded_sefa['Normalized_Fund'].astype(str)

        # Step 6: Map TB totals to exploded data
        exploded_sefa['TB_Balance'] = exploded_sefa['Normalized_Fund'].map(tb_balance_map).fillna(0)

        # Step 7: Group back to original tuples and sum TB_Balance
        final_df = exploded_sefa.groupby(['CFDA', 'Normalized_Fund'], as_index=False).agg({
            'Total_EXPENDITURES': 'first',  # Use CFDA-level total
            'EXPENDITURES': 'first',        # Keep fund-level EXPENDITURES
            'TB_Balance': 'sum',            # Sum TB totals for all funds in tuple
            # Keep other columns
            **{col: 'first' for col in exploded_sefa.columns
               if col not in ['CFDA', 'Normalized_Fund', 'Total_EXPENDITURES', 'EXPENDITURES', 'TB_Balance']}
        })

        # Step 8: Calculate Variance (Total_EXPENDITURES - TB_Balance)
        final_df['Variances(EXPENDITURES- TB)'] = final_df['EXPENDITURES'] - final_df['TB_Balance']
        # Set variance to 0 if absolute value < 1 (per document)
        final_df['Variances(EXPENDITURES- TB)'] = final_df['Variances(EXPENDITURES- TB)'].where(final_df['Variances(EXPENDITURES- TB)'].abs() >= 1, 0)

        # Step 9: Round numbers
        final_df['Total_EXPENDITURES'] = final_df['Total_EXPENDITURES'].round(2)
        final_df['EXPENDITURES'] = final_df['EXPENDITURES'].round(2)
        final_df['TB_Balance'] = final_df['TB_Balance'].round(2)
        final_df['Variances(EXPENDITURES- TB)'] = final_df['Variances(EXPENDITURES- TB)'].round(2)
        print(final_df.head(5))
        # Step 10: Reorder columns
        base_cols = ['CFDA', 'FUND_CODE', 'EXPENDITURES', 'TB_Balance', 'Variances(EXPENDITURES- TB)']
        print(f"Final DataFrame columns: {final_df.columns.tolist()}")
        return final_df[base_cols]
