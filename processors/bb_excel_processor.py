import pandas as pd
import os
from strategies.bb_strategy_manager import BBStrategyManager
from utils.logger import log_info, log_error
from processors.base_processor import BaseProcessor



class BBExcelProcessor(BaseProcessor):
    def process(self, file_path):
        try:
            print(f"Starting processing of file: {file_path}")
            combined_data = []
            manager = BBStrategyManager()

            # Read all sheets in the Excel file
            df = pd.read_excel(file_path, sheet_name=None, header=None)

            for sheet_name, sheet_data in df.items():
                print(f"Processing sheet: {sheet_name}")

                # Step 1: Detect headers and find required columns
                result = manager.detect_headers_and_columns(sheet_name, sheet_data)
                if result is None:
                    print(f"Failed to detect headers or required columns in sheet '{sheet_name}'. Skipping.")
                    continue

                anchor_row_index, headers, columns, fund_row_headers = result

                print(f"Detected Headers: {list(headers)}")
                print(f"Fund Row Headers: {fund_row_headers}")
                print(f"Columns Found: {columns}")

                # Step 2: Set headers and clean data
                sheet_data.columns = headers
                sheet_data = sheet_data.iloc[anchor_row_index + 1:].reset_index(drop=True)
                sheet_data = sheet_data.dropna(how="all")
                # log_info('true')

                prefixes = [col.split()[0] for col in ["Fund Code", "GL Code"]]

                # Normalize column names to ensure case-insensitive matching
                sheet_data.columns = sheet_data.columns.str.strip().str.upper()

                # Filter TB data for rows containing "cash and cash equivalent" in "Map Description"
                rename_mapping = {}
                for col in sheet_data.columns:
                    col_lower = col.lower()
                    if "cfda" in col_lower:
                        rename_mapping[col] = "CFDA"
                        # Rename for specific fund-related columns
                    elif col_lower in ["fund", "fund code", "fund number"]:
                        rename_mapping[col] = "FUND_CODE"
                    elif col_lower in ['gl', 'gl code', 'gl_code', 'acct no.']:
                        rename_mapping[col] = "GL_CODE"
                    elif col_lower in ["balance", "2022 balance", "amount", "2021 balance"]:
                        rename_mapping[col] = "Balance"
                    elif col_lower in ["map no", 'map number', 'map no.']:
                        rename_mapping[col] = "Map_No"
                    elif col_lower in ['map description']:
                        rename_mapping[col] = "Map Description"
                # Apply renaming
                sheet_data.rename(columns=rename_mapping, inplace=True)
                print(f"Columns renamed for BB: {sheet_data.columns}")

                print(f"Number of valid rows after cleanup: {len(sheet_data)}")

                # Step 3: Extract valid rows
                extracted_data = manager.process_data(sheet_data, columns)
                combined_data.extend(extracted_data)
                break
            # st.write(extracted_data)
            # Step 4: Save results
            if combined_data:
                # st.write("true")
                result_df = self.post_process_data(combined_data)
                output_path = os.path.join("data", "output", os.path.basename(file_path).replace(".xlsx", ".json"))
                result_df.to_json(output_path, orient="records", indent=4)
                print(f"Processed file saved to: {output_path}")
                return result_df, fund_row_headers
            else:
                print("No valid data found to process.")
                return None, None

        except Exception as e:
            print(f"Error processing file {file_path}: {str(e)}")
            return None, None

    def post_process_data(self, combined_data):
        result_df = pd.DataFrame(combined_data).drop_duplicates().reset_index(drop=True)
        # st.write("Normalized Prior Year Trial Balance from BB_Excel_Processor:")
        # st.dataframe(result_df)
        return result_df

