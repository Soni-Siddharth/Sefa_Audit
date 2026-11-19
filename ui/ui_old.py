# import pandas as pd
# import os
# import re
# from utils.logger import log_info, log_error
# from factories.model_factory import ModelFactory
# from factories.file_processor_factory import FileProcessorFactory
# from config.settings import OUTPUT_FOLDER
# from strategies.Group_Map import Group_and_map
# from strategies.cal_bb import CAL_BB
# from processors.sefa_drawdown_processor import SefaDrawdownProcessor

# class SEFAProcessor:
#     def __init__(self):
#         self.processor_factory = FileProcessorFactory()

#         self.df_sefa = None
#         self.df_tb = None
#         self.df_gl = None
#         self.df_bb = None

#     def check_required_files(self, calculation_type):
#         """
#         Check if required files are uploaded for different calculations
#         """
#         if calculation_type == "expense":
#             if self.df_sefa is None:
#                 raise ValueError("Please upload the SEFA file first.")
#             if self.df_tb is None:
#                 raise ValueError("Please upload the Trial Balance file first.")
#             return True
#         elif calculation_type == "beginning_balance":
#             if self.df_sefa is None:
#                 raise ValueError("Please upload the SEFA file first.")
#             if self.df_bb is None:
#                 raise ValueError("Please upload the Prior Year Trial Balance file first.")
#             return True
#         return False

#     def upload_file(self, uploaded_file):
#         temp_file_path = ""

#         if uploaded_file:
#             temp_file_path = os.path.join("data", "input", uploaded_file.name)
#             with open(temp_file_path, "wb") as f:
#                 f.write(uploaded_file.getbuffer())

#         return temp_file_path

#     def process_uploaded_file(self, uploaded_file, input_file_path, datatype):
#         output_file_path = ""

#         processor = self.processor_factory.get_processor(os.path.splitext(uploaded_file.name)[1],datatype)
#         processor.process(input_file_path)

#         output_file_path = os.path.join(OUTPUT_FOLDER, uploaded_file.name.replace(".xlsx", ".json"))

#         return output_file_path

#     # Split and normalize fund codes in SEFA
#     def normalize_fund_codes(self, fund_code):
#         if pd.isna(fund_code):
#             return []
#         return [
#             str(int(float(code))) if code.strip().replace('.', '', 1).isdigit() else code.strip()
#             for code in re.split(r'[,/&]', str(fund_code))
#         ]

#     def process_sefa_file(self, sefa_file):
#         headers_json = {}
#         sefa_drawdown_process = SefaDrawdownProcessor()

#         input_file_path = self.upload_file(sefa_file)
#         output_file_path = self.process_uploaded_file(sefa_file, input_file_path, "SEFA")
#         if os.path.exists(output_file_path):
#             self.df_sefa = pd.read_json(output_file_path, dtype={"FUND_CODE": str})
#             self.df_sefa = self.df_sefa[self.df_sefa['CFDA'].notna() & (self.df_sefa['CFDA'] != '')]
#             self.df_sefa['Normalized_Fund'] = self.df_sefa['FUND_CODE'].apply(lambda x: self.normalize_fund_codes(x))
#             unique_fund_codes = sefa_drawdown_process.filter_sefa(self.df_sefa)
#             headers_json['SEFA_Headers'] = self.df_sefa.columns.tolist()
#             sefa_df = self.df_sefa.reset_index(drop=True)
#             return sefa_df

#     def process_tb_file(self, tb_file):
#         headers_json = {}
#         input_file_path = self.upload_file(tb_file)
#         output_file_path = self.process_uploaded_file(tb_file, input_file_path, "TB")
#         if os.path.exists(output_file_path):
#             self.df_tb = pd.read_json(output_file_path)
#             headers_json['TB_Headers'] = self.df_tb.columns.tolist()
#             tb_df = self.df_tb.reset_index(drop=True)
#             return tb_df

#     def process_bb_file(self, bb_file):
#         headers_json = {}
#         sefa_drawdown_process = SefaDrawdownProcessor()

#         input_file_path = self.upload_file(bb_file)
#         output_file_path = self.process_uploaded_file(bb_file, input_file_path, "BB")
#         if os.path.exists(output_file_path):
#             self.df_bb = pd.read_json(output_file_path)
#             bb_filtered = sefa_drawdown_process.filter_bb(self.df_bb)
#             headers_json['BB_Headers'] = bb_filtered.columns.tolist()
#             bb_df = self.df_bb.reset_index(drop=True)
#             return bb_df

#     def process_gl_file(self, gl_file):
#         headers_json = {}
#         input_file_path = self.upload_file(gl_file)
#         output_file_path = self.process_uploaded_file(gl_file, input_file_path, "GL")
#         if os.path.exists(output_file_path):
#             self.df_gl = pd.read_json(output_file_path)
#             headers_json['GL_Headers'] = self.df_gl.columns.tolist()
#             return self.df_gl

#     def calculate_expense_variance(self,sefa,tb,sefa_path, tb_path):
#         if self.check_required_files("expense"):
#             grp_map = Group_and_map()
#             expense_var = grp_map.cal_variance(self.df_sefa, self.df_tb)
#             output_path = os.path.join("data", "tb_expense", os.path.basename(tb_path).replace(".xlsx", ".json"))
#             expense_var.to_json(output_path, orient="records", indent=4)
#             sefa_major = expense_var[['CFDA', 'EXPENDITURES']]
#             output_path = os.path.join("data", "sefa_major", os.path.basename(sefa_path).replace(".xlsx", ".json"))
#             sefa_major.to_json(output_path, orient="records", indent=4)
#             return expense_var, sefa_major

#     def calculate_beginning_balance(self, sefa, bb, sefa_path, bb_path):
#         if self.check_required_files("beginning_balance"):
#             sefa_drawdown_process = SefaDrawdownProcessor()
#             sefa_bb = CAL_BB()
#             sefa_bb_df = sefa_bb.get_bb(self.df_sefa, self.df_bb)
#             output_path = os.path.join("data", "beginning_balance", os.path.basename(sefa_path).replace(".xlsx", ".json"))
#             sefa_bb_df.to_json(output_path, orient="records", indent=4)
#             return sefa_bb_df

import pandas as pd
import os
import re
import numpy as np
from utils.logger import log_info, log_error
from factories.model_factory import ModelFactory
from factories.file_processor_factory import FileProcessorFactory
from config.settings import OUTPUT_FOLDER
from strategies.Group_Map import Group_and_map
from strategies.cal_bb import CAL_BB
from processors.sefa_drawdown_processor import SefaDrawdownProcessor

class SEFAProcessor:
    def __init__(self):
        self.processor_factory = FileProcessorFactory()
        self.df_sefa = None
        self.df_tb = None
        self.df_gl = None
        self.df_bb = None

    def check_required_files(self, calculation_type):
        """
        Check if required files are uploaded for different calculations
        """
        if calculation_type == "expense":
            if self.df_sefa is None:
                raise ValueError("Please upload the SEFA file first.")
            if self.df_tb is None:
                raise ValueError("Please upload the Trial Balance file first.")
            return True
        elif calculation_type == "beginning_balance":
            if self.df_sefa is None:
                raise ValueError("Please upload the SEFA file first.")
            if self.df_bb is None:
                raise ValueError("Please upload the Prior Year Trial Balance file first.")
            return True
        return False

    def upload_file(self, uploaded_file):
        """
        Save uploaded file to disk and return the file path.
        """
        temp_file_path = ""
        if uploaded_file:
            temp_file_path = os.path.join("data", "input", uploaded_file.name)
            os.makedirs(os.path.dirname(temp_file_path), exist_ok=True)
            with open(temp_file_path, "wb") as f:
                f.write(uploaded_file.getbuffer())
        return temp_file_path

    def process_uploaded_file(self, uploaded_file, input_file_path, datatype):
        """
        Process file using FileProcessorFactory and return output JSON path.
        """
        output_file_path = ""
        processor = self.processor_factory.get_processor(os.path.splitext(uploaded_file.name)[1], datatype)
        processor.process(input_file_path)
        output_file_path = os.path.join(OUTPUT_FOLDER, uploaded_file.name.replace(".xlsx", ".json"))
        return output_file_path

    def normalize_fund_codes(self, fund_code):
        """
        Split and normalize fund codes in SEFA.
        """
        if pd.isna(fund_code):
            return []
        return [
            str(int(float(code))) if code.strip().replace('.', '', 1).isdigit() else code.strip()
            for code in re.split(r'[,/&]', str(fund_code))
        ]

    def process_sefa_file(self, sefa_file, column_mapping=None):
        """
        Process SEFA file with user-selected column mappings.
        
        Args:
            sefa_file: Uploaded file object (xlsx or csv)
            column_mapping: Dict mapping standard column names to file column names
                          e.g., {"CFDA": "Unnamed: 2", "Fund_Code": "Unnamed: 0", "Expenditures": "Unnamed: 10", "Name": "Unnamed: 5"}
        
        Returns:
            pd.DataFrame with processed SEFA data, or None if processing fails
        """
        headers_json = {}
        sefa_drawdown_process = SefaDrawdownProcessor()

        try:
            # Read file directly
            df = pd.read_excel(sefa_file) if sefa_file.name.endswith('.xlsx') else pd.read_csv(sefa_file)
            if df.empty:
                log_error("SEFA file is empty.")
                return None

            # Convert all columns to string to avoid serialization issues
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
                selected_columns.insert(2, column_mapping["Name"])  # Insert Name after Fund_Code

            # Verify all selected columns exist
            missing_cols = [col for col in selected_columns if col not in df.columns]
            if missing_cols:
                log_error(f"Selected columns not found in file: {', '.join(missing_cols)}")
                return None

            df = df[selected_columns]

            # Rename columns to standard names (use FUND_CODE to match existing code)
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

            # Apply existing normalization and filtering
            df['Normalized_Fund'] = df['FUND_CODE'].apply(lambda x: self.normalize_fund_codes(x))
            unique_fund_codes = sefa_drawdown_process.filter_sefa(df)

            # Store headers
            headers_json['SEFA_Headers'] = df.columns.tolist()

            # Save to JSON
            output_path = os.path.join(OUTPUT_FOLDER, sefa_file.name.replace(".xlsx", ".json"))
            os.makedirs(os.path.dirname(output_path), exist_ok=True)
            df.to_json(output_path, orient="records", indent=4)
            log_info(f"Processed SEFA file saved to: {output_path}")

            # Store in instance
            self.df_sefa = df
            log_info(f"SEFA file processed successfully. Rows: {len(df)}")
            return self.df_sefa.reset_index(drop=True)

        except Exception as e:
            log_error(f"Error in process_sefa_file: {str(e)}")
            return None

    def process_tb_file(self, tb_file):
        headers_json = {}
        input_file_path = self.upload_file(tb_file)
        output_file_path = self.process_uploaded_file(tb_file, input_file_path, "TB")
        if os.path.exists(output_file_path):
            self.df_tb = pd.read_json(output_file_path)
            # log_info(self.df_tb.head(10))
            headers_json['TB_Headers'] = self.df_tb.columns.tolist()
            tb_df = self.df_tb.reset_index(drop=True)
            return tb_df

    def process_bb_file(self, bb_file):
        headers_json = {}
        sefa_drawdown_process = SefaDrawdownProcessor()
        input_file_path = self.upload_file(bb_file)
        output_file_path = self.process_uploaded_file(bb_file, input_file_path, "BB")
        if os.path.exists(output_file_path):
            self.df_bb = pd.read_json(output_file_path)
            bb_filtered = sefa_drawdown_process.filter_bb(self.df_bb)
            headers_json['BB_Headers'] = bb_filtered.columns.tolist()
            bb_df = self.df_bb.reset_index(drop=True)
            return bb_df

    def process_gl_file(self, gl_file):
        headers_json = {}
        input_file_path = self.upload_file(gl_file)
        output_file_path = self.process_uploaded_file(gl_file, input_file_path, "GL")
        if os.path.exists(output_file_path):
            self.df_gl = pd.read_json(output_file_path)
            headers_json['GL_Headers'] = self.df_gl.columns.tolist()
            return self.df_gl

    def calculate_expense_variance(self, sefa=None, tb=None, sefa_path=None, tb_path=None):
        # Use passed DataFrames if provided, otherwise fall back to instance variables
        sefa_df = sefa if sefa is not None else self.df_sefa
        tb_df = tb if tb is not None else self.df_tb
        
        if self.check_required_files("expense"):
            grp_map = Group_and_map()
            expense_var = grp_map.cal_variance(sefa_df, tb_df)
            # Use default file names if paths are not provided
            sefa_path = sefa_path or "sefa_default.xlsx"
            tb_path = tb_path or "tb_default.xlsx"
            output_path = os.path.join("data", "tb_expense", os.path.basename(tb_path).replace(".xlsx", ".json"))
            expense_var.to_json(output_path, orient="records", indent=4)
            sefa_major = expense_var[['CFDA', 'EXPENDITURES']]
            output_path = os.path.join("data", "sefa_major", os.path.basename(sefa_path).replace(".xlsx", ".json"))
            sefa_major.to_json(output_path, orient="records", indent=4)
            return expense_var, sefa_major
        return None, None

    def calculate_beginning_balance(self, sefa=None, bb=None, sefa_path=None, bb_path=None):
        # Use passed DataFrames if provided, otherwise fall back to instance variables
        sefa_df = sefa if sefa is not None else self.df_sefa
        bb_df = bb if bb is not None else self.df_bb
        
        if self.check_required_files("beginning_balance"):
            sefa_drawdown_process = SefaDrawdownProcessor()
            sefa_bb = CAL_BB()
            sefa_bb_df = sefa_bb.get_bb(sefa_df, bb_df)
            # Use default file name if path is not provided
            sefa_path = sefa_path or "sefa_default.xlsx"
            output_path = os.path.join("data", "beginning_balance", os.path.basename(sefa_path).replace(".xlsx", ".json"))
            sefa_bb_df.to_json(output_path, orient="records", indent=4)
            return sefa_bb_df
        return None