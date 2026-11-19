import pandas as pd
import numpy as np
import os
from strategies.sefa_strategy_manager import SEFAStrategyManager
from utils.logger import log_info, log_error
from processors.base_processor import BaseProcessor

class SEFAExcelProcessor(BaseProcessor):
    def process_sefa_file(self, file_path, column_mapping=None):
        """
        Process SEFA file with user-selected column mappings.
        
        Args:
            file_path: Path to the SEFA file (xlsx or csv)
            column_mapping: Dict mapping standard column names to file column names
                          e.g., {"CFDA": "Unnamed: 2", "Fund_Code": "Unnamed: 0", "Expenditures": "Unnamed: 10", "Name": "Unnamed: 5"}
        
        Returns:
            pd.DataFrame with processed SEFA data, or None if processing fails
        """
        try:
            # Read file
            df = pd.read_excel(file_path) if file_path.endswith('.xlsx') else pd.read_csv(file_path)
            if df.empty:
                log_error("SEFA file is empty.")
                return None

            # Convert all columns to string
            df = df.astype(str)

            # Remove rows where any column contains "Unnamed"
            df = df[~df.apply(lambda x: x.str.contains('Unnamed', case=False, na=False)).any(axis=1)]
            if df.empty:
                log_error("No valid data after removing 'Unnamed' rows.")
                return None

            # Validate column_mapping
            if not column_mapping:
                log_error("No column mappings provided.")
                return None

            required_mappings = ["CFDA", "Fund_Code", "Expenditures"]
            missing_mappings = [col for col in required_mappings if col not in column_mapping or not column_mapping[col]]
            if missing_mappings:
                log_error(f"Missing required column mappings: {', '.join(missing_mappings)}")
                return None

            # Find the first row containing "CFDA" in any column
            cfda_mask = df.apply(lambda x: x.str.contains('CFDA', case=False, na=False)).any(axis=1)
            cfda_rows = df[cfda_mask]
            
            if cfda_rows.empty:
                log_error("No row containing 'CFDA' found in any column.")
                return None

            # Get the first row index where CFDA is found
            cfda_row_index = cfda_rows.index[0]
            log_info(f"Removed {cfda_row_index} rows above the CFDA row.")

            # Remove all rows above the CFDA row
            df = df.iloc[cfda_row_index:]

            # Select columns based on mapping
            selected_columns = [
                column_mapping["CFDA"],
                column_mapping["Fund_Code"],
                column_mapping["Expenditures"]
            ]
            if "Name" in column_mapping and column_mapping["Name"]:
                selected_columns.insert(2, column_mapping["Name"])

            # Verify all selected columns exist
            missing_cols = [col for col in selected_columns if col not in df.columns]
            if missing_cols:
                log_error(f"Selected columns not found in file: {', '.join(missing_cols)}")
                return None

            df = df[selected_columns]

            # Rename columns to standard names
            rename_dict = {
                column_mapping["CFDA"]: "CFDA",
                column_mapping["Fund_Code"]: "FUND_CODE",
                column_mapping["Expenditures"]: "EXPENDITURES"
            }
            if "Name" in column_mapping and column_mapping["Name"]:
                rename_dict[column_mapping["Name"]] = "NAME"

            df = df.rename(columns=rename_dict)

            # Remove the first row (which contains the old column names)
            df = df.iloc[1:]

            # Remove rows where CFDA values are empty, whitespace, or 'nan'
            df = df[
                (df['CFDA'].str.strip() != '') &
                (df['CFDA'].str.lower() != 'nan')
            ]

            if df.empty:
                log_error("No valid data after filtering CFDA rows.")
                return None

            # Convert EXPENDITURES to numeric
            df["EXPENDITURES"] = pd.to_numeric(df["EXPENDITURES"], errors='coerce')
            df = df.dropna(subset=["EXPENDITURES"])

            # Ensure CFDA format (e.g., "12.345")
            df = df[df['CFDA'].str.contains(r'^\d{2}\.', na=False, regex=True)]

            # Reset index to start from 1
            df.index = range(1, len(df) + 1)

            # Save to JSON
            output_path = os.path.join("data", "output", os.path.basename(file_path).replace(".xlsx", ".json"))
            os.makedirs(os.path.dirname(output_path), exist_ok=True)
            df.to_json(output_path, orient="records", indent=4)
            log_info(f"Processed SEFA file saved to: {output_path}")

            return df

        except Exception as e:
            log_error(f"Error in process_sefa_file: {str(e)}")
            return None

    def process(self, file_path):
        """
        Original method for processing SEFA files using SEFAStrategyManager.
        """
        try:
            log_info(f"Starting processing of file: {file_path}")
            combined_data = []
            manager = SEFAStrategyManager()

            # Read all sheets in the Excel file
            df = pd.read_excel(file_path, sheet_name=None, header=None)

            for sheet_name, sheet_data in df.items():
                log_info(f"Processing sheet: {sheet_name}")

                # Step 1: Find the first row containing "CFDA" in any column
                sheet_data = sheet_data.astype(str)
                cfda_mask = sheet_data.apply(lambda x: x.str.contains('CFDA', case=False, na=False)).any(axis=1)
                cfda_rows = sheet_data[cfda_mask]

                if cfda_rows.empty:
                    log_info(f"No row containing 'CFDA' found in sheet '{sheet_name}'. Skipping.")
                    continue

                cfda_row_index = cfda_rows.index[0]
                log_info(f"CFDA row found at index: {cfda_row_index}")

                # Step 2: Set headers and clean data
                headers = sheet_data.iloc[cfda_row_index].values
                sheet_data = sheet_data.iloc[cfda_row_index + 1:].reset_index(drop=True)
                sheet_data.columns = headers
                sheet_data = sheet_data.dropna(how="all")

                # Step 3: Select columns dynamically
                all_columns = sheet_data.columns.tolist()
                cfda_column = next((col for col in all_columns if 'cfda' in str(col).lower()), None)
                fund_column = next((col for col in all_columns if 'fund' in str(col).lower()), None)
                expense_column = next((col for col in all_columns if any(kw in str(col).lower() for kw in ['expenditure', 'expense', 'amount'])), None)
                name_column = next((col for col in all_columns if any(kw in str(col).lower() for kw in ['name', 'program', 'title'])), None)

                if not all([cfda_column, fund_column, expense_column]):
                    log_info(f"Required columns (CFDA, Fund, Expense) not found in sheet '{sheet_name}'. Skipping.")
                    continue

                selected_columns = [cfda_column, fund_column, expense_column]
                include_name = name_column is not None
                if include_name:
                    selected_columns.insert(2, name_column)

                sheet_data = sheet_data[selected_columns]

                # Step 4: Rename columns
                column_mapping = {
                    cfda_column: 'CFDA',
                    fund_column: 'FUND_CODE',
                    expense_column: 'EXPENDITURES'
                }
                if include_name:
                    column_mapping[name_column] = 'NAME'

                sheet_data = sheet_data.rename(columns=column_mapping)

                # Step 5: Filter rows
                sheet_data = sheet_data[
                    (sheet_data['CFDA'].str.strip() != '') &
                    (sheet_data['CFDA'].str.lower() != 'nan') &
                    (sheet_data['CFDA'].str.contains(r'^\d{2}\.', na=False, regex=True))
                ]

                log_info(f"Number of valid rows after cleanup: {len(sheet_data)}")

                # Step 6: Process data with strategy manager
                columns = sheet_data.columns.tolist()
                extracted_data = manager.process_data(sheet_data, columns)
                combined_data.extend(extracted_data)
                break

            # Step 7: Save results
            if combined_data:
                result_df = self.post_process_data(combined_data)
                result_df = result_df.loc[:, ~result_df.columns.str.match(r'^(Unnamed.*|None.*)$')]
                output_path = os.path.join("data", "output", os.path.basename(file_path).replace(".xlsx", ".json"))
                result_df.to_json(output_path, orient="records", indent=4)
                log_info(f"Processed file saved to: {output_path}")
                return result_df, headers
            else:
                log_error("No valid data found to process.")
                return None, None

        except Exception as e:
            log_error(f"Error processing file {file_path}: {str(e)}")
            return None, None

    def post_process_data(self, combined_data):
        """
        Convert combined data to DataFrame and reset index.
        """
        result_df = pd.DataFrame(combined_data).reset_index(drop=True)
        return result_df