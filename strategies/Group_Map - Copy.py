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
        sefa_df['Normalized_Fund'] = sefa_df['Normalized_Fund'].apply(lambda x: tuple(x))

        # Step 1: Calculate total EXPENDITURES per CFDA
        cfda_expenditures = sefa_df.groupby('CFDA', dropna=False)['EXPENDITURES'].sum().reset_index()
        cfda_expenditures = cfda_expenditures.rename(columns={'EXPENDITURES': 'Total_EXPENDITURES'})

        # Step 2: Group by CFDA and Normalized_Fund, including EXPENDITURES
        grouped_sefa = sefa_df.groupby(['CFDA', 'Normalized_Fund'], dropna=False).agg({
            'EXPENDITURES': 'sum',  # Keep fund-level EXPENDITURES
            # Include other columns by taking first occurrence
            **{col: 'first' for col in sefa_df.columns if col not in ['CFDA', 'Normalized_Fund', 'EXPENDITURES']}
        }).reset_index()

        # Step 3: Merge total EXPENDITURES back to grouped data
        grouped_sefa = grouped_sefa.merge(cfda_expenditures, on='CFDA', how='left')

        # Step 4: Compute TB totals for funds where Map_No starts with '5' or above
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

        # Step 10: Reorder columns
        base_cols = ['CFDA', 'Normalized_Fund', 'Total_EXPENDITURES', 'EXPENDITURES', 'TB_Balance', 'Variances(EXPENDITURES- TB)']
        return final_df[base_cols]

        # Return original dataframe if conditions not met
        return sefa_df