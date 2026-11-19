import pandas as pd
from utils.logger import log_info, log_error


class CAL_TB:
    def __init__(self):
        pass

    def get_tb(self, sefa_df, tb_df):
        if 'Amount' not in tb_df.columns:
            raise KeyError("The column 'Amount' is missing in the DataFrame.")
        if 'FUND_CODE' not in tb_df.columns:
            raise KeyError("The column 'FUND_CODE' is missing in the DataFrame.")
        if 'FUND_CODE' not in sefa_df.columns:
            raise KeyError("The column 'FUND_CODE' is missing in sefa_df.")

        # Normalize FUND_CODE in tb_df: convert to float, then int (if possible), then string and strip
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
        tb_df['Amount'] = pd.to_numeric(tb_df['Amount'].astype(str).str.replace(',', '').str.strip(), errors='coerce')

        # Normalize all fund codes in sefa_df['Normalized_Fund'] to stripped string
        sefa_df['Normalized_Fund'] = sefa_df['Normalized_Fund'].apply(lambda lst: [str(f).strip() for f in lst] if isinstance(lst, list) else lst)

        final_amounts = []
        print(f"[DEBUG] TB_DF columns: {tb_df.columns.tolist()}")
        for _, row in sefa_df.iterrows():
            final_amount = 0
            if isinstance(row['Normalized_Fund'], list):
                for fund in row['Normalized_Fund']:
                    fund_str = str(fund).strip()
                    filtered_df = tb_df[tb_df['FUND_CODE'] == fund_str]

                    for _, tb_row in filtered_df.iterrows():
                        map_d_value = str(tb_row['MAP DESCRIPTION']).lower()
                        if any(keyword in map_d_value for keyword in [
                            'grant receivable',
                            'unearned revenue',
                            'deferred revenues',
                            'deferred revenue',
                            'grants receivable',
                            'unearned revenues',
                        ]):
                            amount = tb_row['Amount']
                            # final_amount += amount if pd.notna(amount) else 0
                            final_amount += tb_row['Amount'] if pd.notna(tb_row['Amount']) else 0
            final_amounts.append(final_amount)

        sefa_df['GR/(DR) as TB'] = final_amounts
        selected_columns = ['CFDA', 'FUND_CODE', 'GR/(DR) as TB']
        print(f"[DEBUG] Selected columns for TB: {selected_columns}")
        print(f"Selected df: {sefa_df[selected_columns].head()}")
        sefa_df.to_csv("data/tb_data.csv", index=False)

        # Create an explicit copy to avoid the view/copy issue
        result_df = sefa_df[selected_columns].copy()
        result_df['CFDA'] = result_df['CFDA'].astype(str)
        result_df['FUND_CODE'] = result_df['FUND_CODE'].astype(str)
        result_df = result_df.sort_values(by='CFDA', ascending=True, ignore_index=True)
        print(f"[DEBUG] Result DataFrame shape: {result_df.shape}")

        return result_df