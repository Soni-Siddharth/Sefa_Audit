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
from strategies.gr_dr_tb import CAL_TB
from processors.sefa_drawdown_processor import SefaDrawdownProcessor

class SEFAProcessor:
    def __init__(self):
        self.processor_factory = FileProcessorFactory()
        self.df_sefa = None
        self.df_tb = None
        self.df_gl = None
        self.df_bb = None

    def upload_file(self, uploaded_file):
        temp_file_path = ""
        # file_name = getattr(uploaded_file, "name", None) or getattr(uploaded_file, "filename", None)
        file_name = uploaded_file.filename
        if uploaded_file and file_name:
            temp_file_path = os.path.join("data", "input", file_name)
            os.makedirs(os.path.dirname(temp_file_path), exist_ok=True)
            with open(temp_file_path, "wb") as f:
                f.write(uploaded_file.read() if hasattr(uploaded_file, "read") else uploaded_file.getbuffer())
        return temp_file_path


    def process_uploaded_file(self, uploaded_file, input_file_path, datatype):
        output_file_path = ""
        # Use .filename if .name is empty or missing
        file_name = getattr(uploaded_file, "filename", None)
        if not file_name:
            # Fallback: use a default name if uploaded_file is a DataFrame or missing filename
            file_name = "uploaded_file.xlsx"
        print(f"Processing file: {file_name}")
        ext = os.path.splitext(file_name)[1] if file_name else ""
        print(f"File extension detected: {repr(ext)}")
        processor = self.processor_factory.get_processor(ext, datatype)
        processor.process(input_file_path)
        output_file_path = os.path.join(OUTPUT_FOLDER, file_name.replace(".xlsx", ".json"))
        return output_file_path


    def process_tb_file(self, tb_file=None, file_path=None):
        headers_json = {}
        if file_path is None:
            file_path = self.upload_file(tb_file)
        print(f"Processing TB file: {file_path}")
        ext = os.path.splitext(file_path)[1]
        print(f"Detected TB file extension: {ext}")
        processor = self.processor_factory.get_processor(ext, "TB")
        processor.process(file_path)
        output_file_path = os.path.join(OUTPUT_FOLDER, os.path.basename(file_path).replace(".xlsx", ".json"))
        print(f"Tb file saved path: {output_file_path}")
        if os.path.exists(output_file_path):
            self.df_tb = pd.read_json(output_file_path)
            # log_info(self.df_tb.head(10))
            headers_json['TB_Headers'] = self.df_tb.columns.tolist()
            tb_df = self.df_tb.reset_index(drop=True)
            return tb_df
        return None


    def process_bb_file(self, bb_file=None, file_path=None):
        headers_json = {}
        if file_path is None:
            file_path = self.upload_file(bb_file)
        print(f"Processing PYTB file: {file_path}")
        ext = os.path.splitext(file_path)[1]
        print(f"Detected PYTB file extension: {ext}")
        processor = self.processor_factory.get_processor(ext, "BB")
        processor.process(file_path)
        output_file_path = os.path.join(OUTPUT_FOLDER, os.path.basename(file_path).replace(".xlsx", ".json"))
        if os.path.exists(output_file_path):
            self.df_tb = pd.read_json(output_file_path)
            # log_info(self.df_tb.head(10))
            headers_json['BB_Headers'] = self.df_tb.columns.tolist()
            tb_df = self.df_tb.reset_index(drop=True)
            return tb_df
        return None

    def process_gl_file(self, gl_file):
        headers_json = {}
        input_file_path = self.upload_file(gl_file)
        output_file_path = self.process_uploaded_file(gl_file, input_file_path, "GL")
        if os.path.exists(output_file_path):
            self.df_gl = pd.read_json(output_file_path)
            headers_json['GL_Headers'] = self.df_gl.columns.tolist()
            return self.df_gl


    def calculate_expense_variance(self, sefa=None, tb=None):
        sefa_df = sefa
        tb_df = tb
        print(f"Calculating expense variance with sefa_df: {type(sefa_df)}, tb_df: {type(tb_df)}")
        print(f"SEFA DataFrame shape: {sefa_df.shape if sefa_df is not None else 'None'}, TB DataFrame shape: {tb_df.shape if tb_df is not None else 'None'}")
        if sefa_df is None or tb_df is None:
            raise ValueError("Please provide valid SEFA and TB DataFrames.")
        
        grp_map = Group_and_map()
        expense_var = grp_map.cal_variance(sefa_df, tb_df)
        output_path = os.path.join("data", "tb_expense", "tb_expense.json")
        expense_var.to_json(output_path, orient="records", indent=4)
        sefa_major = expense_var[['CFDA', 'EXPENDITURES']]
        output_path = os.path.join("data", "sefa_major", "sefa_major.json")
        sefa_major.to_json(output_path, orient="records", indent=4)
        return expense_var, sefa_major
    

    def calculate_beginning_balance(self, sefa=None, bb=None, sefa_path=None, bb_path=None):
        sefa_df = sefa
        bb_df = bb
        
        if sefa_df is None or bb_df is None:
            raise ValueError("Please provide valid SEFA and BB DataFrames.")
        
        sefa_drawdown_process = SefaDrawdownProcessor()
        sefa_bb = CAL_BB()
        sefa_bb_df = sefa_bb.get_bb(sefa_df, bb_df)
        print(f"beginning balance DataFrame shape: {sefa_bb_df.shape}")
        output_path = os.path.join("data", "beginning_balance", "beginning_balance.json")
        sefa_bb_df.to_json(output_path, orient="records", indent=4)
        print(f"Beginning Balance df: \n{sefa_bb_df.head(5)}")
        return sefa_bb_df
    def calculate_gr_dr_tb(self, sefa=None, tb=None, sefa_path=None, tb_path=None):
        sefa_df = sefa
        tb_df = tb
        
        if sefa_df is None or tb_df is None:
            raise ValueError("Please provide valid SEFA and TB DataFrames.")
        
        sefa_drawdown_process = SefaDrawdownProcessor()
        sefa_tb = CAL_TB()
        sefa_tb_df = sefa_tb.get_tb(sefa_df, tb_df)
        print(f"GR/(DR) as TB DataFrame shape: {sefa_tb_df.shape}")
        print(f"Beginning Balance df: \n{sefa_tb_df.head(5)}")
        # sefa_tb_df.to_csv("gr_dr_as_tb.csv", index=False)
        return sefa_tb_df


