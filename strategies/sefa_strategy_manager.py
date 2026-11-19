from strategies.headers.single_line_header import SingleLineHeaderStrategy
from strategies.headers.multi_row_header import MultiRowHeaderStrategy
from strategies.data.sefa_simple_data_extraction import SEFASimpleDataExtraction
from utils.validators import find_column
from utils.logger import log_info, log_error
import pandas as pd

class SEFAStrategyManager:
    def __init__(self):
        self.header_strategies = [
            SingleLineHeaderStrategy(),
            MultiRowHeaderStrategy()
        ]
        self.data_strategy = SEFASimpleDataExtraction()

    def detect_headers_and_columns(self, sheet_name, sheet_data):
        """
        Run all header detection strategies sequentially to find headers and columns.
        """
        keywords = ["CFDA", "AL", "ALN", "CFDA#", "Assistance", "CFDANumber", "CFDA No", "CDFA Number", "Assistance Listing No.", "Listing No."]
        secondary_keywords = ["Total Expenditures", "Grant Expenditures", "Expenditures", "Award Number", "Entity Identification",
                            "Contract Number", "Subrecipients", "Title", "Program Name"]

        for strategy in self.header_strategies:
            #iterate through the sheet till we get valid columns 
            is_valid_column = False
            idx = 0
            end_idx = len(sheet_data)
            
            if end_idx > 100: end_idx = 100
            
            while not is_valid_column:
                #idx can be a false positive
                result = strategy.detect_headers_and_columns(sheet_name, sheet_data, idx, end_idx, keywords, secondary_keywords)
                
                # if invalid result is returned then we have reached the end of the sheet so break out of the while loop
                if result is None or len(result) != 2:
                    break
                
                idx, combined_headers = result
                
                print(f"Headers detected using: {strategy.__class__.__name__}")
                
                # A valid result is returned
                sheet_data.columns = combined_headers
                
                # Step 4: Dynamically find required columns. Use find_column to identify specific column names
                columns = {
                    "cfda_col": find_column(combined_headers, ["cfda","assistance","al","cfda#","cfdanumber"]),
                    "expenditure_col": find_column(combined_headers, ["total expenditures", "expenditure", "expenditures", "amount"]),
                    "title_col": find_column(combined_headers, ["program name","program cluster","title"]),
                    "fund_col": find_column(combined_headers, ["fund", "program code", "fund codes"]),
                }

                log_info(f"Columns found - CFDA: {columns['cfda_col']}, Expenditure: {columns['expenditure_col']}, Title: {columns['title_col']}, Fund: {columns['fund_col']}")
                
                if not (columns['cfda_col'] and columns['expenditure_col']):
                    log_error(f"Missing required columns in sheet '{sheet_name}'. Skipping sheet.")
                    idx = idx + 1
                else:
                    is_valid_column = True
                    return idx, combined_headers, columns  # Return row_index, headers, columns
            
        return None, None, None

    def process_data(self, sheet_data, columns):
        """
        Extract valid rows using identified columns.
        """
        return self.data_strategy.extract_data(sheet_data, columns)