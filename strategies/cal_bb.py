import pandas as pd
from utils.logger import log_info, log_error


class CAL_BB:
    def __init__(self):
        pass

    def get_bb(self, sefa_df, bb_df):
        if 'Balance' not in bb_df.columns:
            raise KeyError("The column 'Balance' is missing in the DataFrame.")
        if 'FUND_CODE' not in bb_df.columns:
            raise KeyError("The column 'FUND_CODE' is missing in the DataFrame.")
        if 'FUND_CODE' not in sefa_df.columns:
            raise KeyError("The column 'FUND_CODE' is missing in sefa_df.")

        # Normalize FUND_CODE in bb_df: convert to float, then int (if possible), then string and strip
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
        bb_df['FUND_CODE'] = bb_df['FUND_CODE'].apply(fund_to_str)
        bb_df['Balance'] = pd.to_numeric(bb_df['Balance'].astype(str).str.replace(',', '').str.strip(), errors='coerce')

        # Normalize all fund codes in sefa_df['Normalized_Fund'] to stripped string
        sefa_df['Normalized_Fund'] = sefa_df['Normalized_Fund'].apply(lambda lst: [str(f).strip() for f in lst] if isinstance(lst, list) else lst)

        final_amounts = []
        print(f"[DEBUG] BB_DF columns: {bb_df.columns.tolist()}")
        for _, row in sefa_df.iterrows():
            final_amount = 0
            if isinstance(row['Normalized_Fund'], list):
                for fund in row['Normalized_Fund']:
                    fund_str = str(fund).strip()
                    filtered_df = bb_df[bb_df['FUND_CODE'] == fund_str]

                    for _, bb_row in filtered_df.iterrows():
                        map_d_value = str(bb_row['Map Description']).lower()
                        if any(keyword in map_d_value for keyword in [
                            'grant receivable',
                            'unearned revenue',
                            'deferred revenues',
                            'deferred revenue',
                            'grants receivable',
                            'unearned revenues',
                            'unearned grant revenue',
                        ]):
                            balance = bb_row['Balance']
                            # final_amount += balance if pd.notna(balance) else 0
                            final_amount += bb_row['Balance'] if pd.notna(bb_row['Balance']) else 0
            final_amounts.append(final_amount)

        sefa_df['BEGINNING_BALANCE'] = final_amounts
        selected_columns = ['CFDA', 'FUND_CODE', 'BEGINNING_BALANCE']
        print(f"[DEBUG] Selected columns for BB: {selected_columns}")
        print(f"Selected df: {sefa_df[selected_columns].head()}")
        sefa_df.to_csv("data/beginning_balance.csv", index=False)
        # Create an explicit copy to avoid the view/copy issue
        variance_df = sefa_df[selected_columns].copy()
        variance_df['CFDA'] = variance_df['CFDA'].astype(str)
        variance_df['FUND_CODE'] = variance_df['FUND_CODE'].astype(str)
        variance_df = variance_df.sort_values(by='CFDA', ascending=True, ignore_index=True)
        print(f"[DEBUG] Variance DataFrame shape: {variance_df.shape}")

        return variance_df