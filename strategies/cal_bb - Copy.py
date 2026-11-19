# import pandas as pd
# import streamlit as st
# from utils.logger import log_info, log_error


# class CAL_BB:
#     def __init__(self):
#         pass

#     def get_bb(self, sefa_df, bb_df):
#         if 'Balance' not in bb_df.columns:
#             raise KeyError("The column 'Balance' is missing in the DataFrame.")
#         if 'FUND_CODE' not in bb_df.columns:
#             raise KeyError("The column 'FUND_CODE' is missing in the DataFrame.")
#         if 'FUND_CODE' not in sefa_df.columns:
#             raise KeyError("The column 'FUND_CODE' is missing in sefa_df.")

#         # Convert bb_df['FUND_CODE'] to strings to match Normalized_Fund
#         bb_df['FUND_CODE'] = bb_df['FUND_CODE'].astype(str)

#         final_amounts = []

#         for _, row in sefa_df.iterrows():
#             final_amount = 0
#             if isinstance(row['Normalized_Fund'], list):
#                 for fund in row['Normalized_Fund']:
#                     # Convert fund to string to match bb_df['FUND_CODE']
#                     fund_str = str(fund)
#                     filtered_df = bb_df[bb_df['FUND_CODE'] == fund_str]
#                     for _, tb_row in filtered_df.iterrows():
#                         map_d_value = str(tb_row['Map Description']).lower()
#                         if any(keyword in map_d_value for keyword in [
#                             'grant receivable',
#                             'unearned revenue',
#                             'deferred revenues',
#                             'deferred revenue',
#                             'grants receivable',
#                             'unearned revenues',
#                             'unearned grant revenue',
#                         ]):
#                             balance = tb_row['Balance']
#                             final_amount += balance if pd.notna(balance) else 0
#             final_amounts.append(final_amount)

#         sefa_df['BEGINNING_BALANCE'] = final_amounts
#         selected_columns = ['CFDA', 'Normalized_Fund', 'BEGINNING_BALANCE']
#         variance_df = sefa_df[selected_columns]

#         variance_df['Normalized_Fund'] = variance_df['Normalized_Fund'].apply(tuple)
#         variance_df = variance_df.drop_duplicates(subset=['CFDA', 'Normalized_Fund'], keep='first')
#         variance_df['Normalized_Fund'] = variance_df['Normalized_Fund'].apply(list)

#         return variance_df


import pandas as pd
import streamlit as st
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

        # Convert bb_df['FUND_CODE'] to strings to match Normalized_Fund
        bb_df['FUND_CODE'] = bb_df['FUND_CODE'].astype(str)

        final_amounts = []

        for _, row in sefa_df.iterrows():
            final_amount = 0
            if isinstance(row['Normalized_Fund'], list):
                for fund in row['Normalized_Fund']:
                    # Convert fund to string to match bb_df['FUND_CODE']
                    fund_str = str(fund)
                    filtered_df = bb_df[bb_df['FUND_CODE'] == fund_str]
                    for _, tb_row in filtered_df.iterrows():
                        map_d_value = str(tb_row['Map Description']).lower()
                        if any(keyword in map_d_value for keyword in [
                            'grant receivable',
                            'unearned revenue',
                            'deferred revenues',
                            'deferred revenue',
                            'grants receivable',
                            'unearned revenues',
                            'unearned grant revenue',
                        ]):
                            balance = tb_row['Balance']
                            final_amount += balance if pd.notna(balance) else 0
            final_amounts.append(final_amount)

        sefa_df['BEGINNING_BALANCE'] = final_amounts
        selected_columns = ['CFDA', 'Normalized_Fund', 'BEGINNING_BALANCE']
        # Create an explicit copy to avoid the view/copy issue
        variance_df = sefa_df[selected_columns].copy()

        variance_df['Normalized_Fund'] = variance_df['Normalized_Fund'].apply(tuple)
        variance_df = variance_df.drop_duplicates(subset=['CFDA', 'Normalized_Fund'], keep='first')
        variance_df['Normalized_Fund'] = variance_df['Normalized_Fund'].apply(list)

        return variance_df