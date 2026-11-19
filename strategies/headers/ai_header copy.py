# import pandas as pd
# import os
# from mistralai import Mistral
# from utils.logger import log_info, log_error
# import json
# import re
# from strategies.headers.base_header_strategy import BaseHeaderStrategy

# # Set API key for Mistral
# mistral_api_key = "9bpAjoDmxIZNUPe1c93n7XLr9A2opkWK"  # Replace with your actual Mistral API key
# mistral_model = "open-mistral-7b"  # The model you specified

# class AiHeaderStrategy(BaseHeaderStrategy):
#     def __init__(self):
#         # Initialize the Mistral client
#         self.client = Mistral(api_key=mistral_api_key)

#     def get_mistral_response(self, prompt):
#         # Prepare the message in the format expected by Mistral
#         messages = [{"role": "user", "content": prompt}]

#         # Call the Mistral model via the Mistral SDK
#         try:
#             chat_response = self.client.chat.complete(
#                 model=mistral_model,
#                 messages=messages,
#                 max_tokens=20992  # Adjust as needed (if supported by Mistral SDK)
#             )
#             return chat_response.choices[0].message.content
#         except Exception as e:
#             log_error(f"Error calling Mistral model: {e}")
#             return None

#     def detect_headers_and_columns(self, sheet_name, sheet_data, start_idx, end_idx, keywords, secondary_keywords=[], max_offset=5):
#         anchor_row_index = self.detect_anchor_row(sheet_name, sheet_data, start_idx, end_idx, keywords)
#         if anchor_row_index is None or anchor_row_index == 0:
#             return None

#         # Adjusted slicing to include the row above the anchor row
#         start_slice = max(0, anchor_row_index - 2)
#         processed_data = sheet_data.iloc[start_slice:].copy()
#         processed_data.reset_index(drop=True, inplace=True)

#         # Calculate new anchor position
#         new_anchor_pos = anchor_row_index - start_slice

#         # Get both rows: current and previous row (above main row)
#         header_row_above = processed_data.iloc[new_anchor_pos - 1].fillna("") if new_anchor_pos > 0 else pd.Series([""] * len(sheet_data.columns))
#         header_row = processed_data.iloc[new_anchor_pos].fillna("")

#         # Combine headers by merging both rows
#         combined_headers = header_row_above.astype(str) + " " + header_row.astype(str)
#         combined_headers = combined_headers.str.strip().replace("", None)

#         # Retain only non-empty columns
#         non_empty_cols = combined_headers[combined_headers.notna()].index
#         processed_data = processed_data[non_empty_cols]

#         # Set headers and clean data
#         processed_data.columns = combined_headers.dropna()
#         rows_to_drop = [new_anchor_pos]
#         if new_anchor_pos > 0:
#             rows_to_drop.append(new_anchor_pos - 1)
#         processed_data = processed_data.drop(rows_to_drop).reset_index(drop=True)

#         # Prepare header info for AI analysis
#         next_row = processed_data.iloc[0] if len(processed_data) > 0 else pd.Series()
#         header_info = {
#             'main_row': header_row.tolist(),
#             'above_row': header_row_above.tolist(),
#             'combined_headers': combined_headers.tolist(),
#             'next_row': next_row.tolist()
#         }

#         # Generate AI prompt
#         # Load prompts from prompts.txt
#         try:
#             with open("prompts.txt", "r") as file:
#                 prompts = dict(line.strip().split("=", 1) for line in file if "=" in line)
#         except FileNotFoundError:
#             log_error("prompts.txt file not found. Using fallback prompt.")
#             prompts = {"ai_header_prompt": "Default prompt instructions not found. Please check prompts.txt."}

#         # Get the ai_header_prompt instructions (with fallback if not found)
#         ai_header_instructions = prompts.get("ai_header_prompt", "Default ai_header prompt instructions not found. Please check prompts.txt.")

#         # Define the context in the code
#         prompt_template = (
#             f"Analyze these Excel column headers:\n"
#             f"            Above row: {header_info['above_row']}\n"
#             f"            Main row: {header_info['main_row']}\n"
#             f"            Combined headers: {header_info['combined_headers']}\n"
#             f"            Next row: {header_info['next_row']}\n\n"
#             "{instructions}"
#         )

#         # Format the prompt with the instructions and dynamic values
#         prompt = prompt_template.format(
#             instructions=ai_header_instructions,
#             header_info=header_info  # Pass the entire dict since placeholders use dict access
#         )
#         # prompt = f"""Analyze these Excel column headers:
#         #         Above row: {header_info['above_row']}
#         #         Main row: {header_info['main_row']}
#         #         Combined headers: {header_info['combined_headers']}
#         #         Next row: {header_info['next_row']}

#         #         Create JSON with:
#         #         1. combined_headers (list)
#         #         2. mapping (cfda_col, expenditure_col, title_col, fund_col)
#         #         3. if there is a column named as Grant Expenditures then consider that as the Expenditure column and ignore the rest expenditure columns.
#         #         4. for expenditure column select only one column that is for current year and relevant column and rename it to 'Expenditures'
#         #         5. if the expenditure column has sub columns then select current year column(cy) or the column with latest updates and do not create a list for the values.
#         #         6. include empty columns as ''.
#         #         """
#         log_info(prompt)
#         print("==========================================================================================")

#         # Process AI response
#         # In detect_headers_and_columns, after getting the response:
#         response = self.get_mistral_response(prompt)
#         log_info(response)
#         if not response:
#             return None

#         try:
#             # Replace Python None with JSON null in the string
#             json_str = re.search(r'\{.*\}', response, re.DOTALL).group()
#             json_str = json_str.replace('None', 'null')  # Fix None to null
#             analysis = json.loads(json_str)
#             combined_headers = analysis['combined_headers']

#             # Process headers to replace empty strings and deduplicate
#             processed_headers = []
#             seen_headers = {}
#             for idx, header in enumerate(combined_headers):
#                 # Replace empty or whitespace-only headers
#                 if not str(header).strip():
#                     header = f"Unnamed_{idx}"
#                 else:
#                     header = str(header).strip()

#                 # Deduplicate headers
#                 if header in seen_headers:
#                     seen_headers[header] += 1
#                     new_header = f"{header}_{seen_headers[header]}"
#                 else:
#                     seen_headers[header] = 0
#                     new_header = header
#                 processed_headers.append(new_header)
#             return (anchor_row_index, processed_headers, analysis.get('mapping', {}))


#         except Exception as e:

#             log_error(f"Failed to parse AI response: {e}")

#             # Return a default 3-tuple instead of None

#             return (anchor_row_index, combined_headers.tolist(), {})


import pandas as pd
import os
from mistralai import Mistral
from utils.logger import log_info, log_error
import json
import re
from strategies.headers.base_header_strategy import BaseHeaderStrategy

# Set API key for Mistral
mistral_api_key = "9bpAjoDmxIZNUPe1c93n7XLr9A2opkWK"  # Replace with your actual Mistral API key
mistral_model = "mistral-large-2411"  # The model you specified

class AiHeaderStrategy(BaseHeaderStrategy):
    def __init__(self):
        # Initialize the Mistral client
        self.client = Mistral(api_key=mistral_api_key)

    def get_mistral_response(self, prompt):
        # Prepare the message in the format expected by Mistral
        messages = [{"role": "user", "content": prompt}]

        # Call the Mistral model via the Mistral SDK
        try:
            chat_response = self.client.chat.complete(
                model=mistral_model,
                messages=messages,
                max_tokens=20992  # Adjust as needed (if supported by Mistral SDK)
            )
            return chat_response.choices[0].message.content
        except Exception as e:
            log_error(f"Error calling Mistral model: {e}")
            return None

    def detect_headers_and_columns(self, sheet_name, sheet_data, start_idx, end_idx, keywords, secondary_keywords=[], max_offset=5):
        anchor_row_index = self.detect_anchor_row(sheet_name, sheet_data, start_idx, end_idx, keywords)
        if anchor_row_index is None or anchor_row_index == 0:
            return None

        # Adjusted slicing to include the row above the anchor row
        start_slice = max(0, anchor_row_index - 2)
        processed_data = sheet_data.iloc[start_slice:].copy()
        processed_data.reset_index(drop=True, inplace=True)

        # Calculate new anchor position
        new_anchor_pos = anchor_row_index - start_slice

        # Get both rows: current and previous row (above main row)
        header_row_above = processed_data.iloc[new_anchor_pos - 1].fillna("") if new_anchor_pos > 0 else pd.Series([""] * len(sheet_data.columns))
        header_row = processed_data.iloc[new_anchor_pos].fillna("")

        # Combine headers by merging both rows
        combined_headers = header_row_above.astype(str) + " " + header_row.astype(str)
        combined_headers = combined_headers.str.strip().replace("", None)

        # Retain only non-empty columns
        non_empty_cols = combined_headers[combined_headers.notna()].index
        processed_data = processed_data[non_empty_cols]

        # Set headers and clean data
        processed_data.columns = combined_headers.dropna()
        rows_to_drop = [new_anchor_pos]
        if new_anchor_pos > 0:
            rows_to_drop.append(new_anchor_pos - 1)
        processed_data = processed_data.drop(rows_to_drop).reset_index(drop=True)

        # Prepare header info for AI analysis
        next_row = processed_data.iloc[0] if len(processed_data) > 0 else pd.Series()
        header_info = {
            'main_row': header_row.tolist(),
            'above_row': header_row_above.tolist(),
            'combined_headers': combined_headers.tolist(),
            'next_row': next_row.tolist()
        }

        # Load ai_header_prompt from prompts.md (similar to process_fund)
        try:
            with open("prompts.md", "r") as file:
                content = file.read()
                # Extract ai_header_prompt section
                prompt_match = re.search(r'## ai_header_prompt\n(.*?)(?=##|\Z)', content, re.DOTALL)
                if prompt_match:
                    prompt_template = prompt_match.group(1).strip()
                else:
                    raise ValueError("ai_header_prompt section not found in prompts.md")
        except FileNotFoundError:
            log_error("prompts.md file not found. Using fallback prompt.")
            prompt_template = "Default prompt instructions not found. Please check prompts.md."
        except Exception as e:
            log_error(f"Error parsing prompts.md: {e}")
            prompt_template = "Default prompt instructions not found. Please check prompts.md."

        # Format the prompt with dynamic values (similar to process_fund)
        prompt = (
            f"Analyze these Excel column headers:\n"
            f"            Above row: {header_info['above_row']}\n"
            f"            Main row: {header_info['main_row']}\n"
            f"            Combined headers: {header_info['combined_headers']}\n"
            f"            Next row: {header_info['next_row']}\n\n"
            f"{prompt_template}"
        )

        log_info(prompt)
        print("==========================================================================================")

        # Process AI response
        response = self.get_mistral_response(prompt)
        log_info(response)
        if not response:
            return None

        try:
            # Replace Python None with JSON null in the string
            json_str = re.search(r'\{.*\}', response, re.DOTALL).group()
            json_str = json_str.replace('None', 'null')  # Fix None to null
            analysis = json.loads(json_str)
            combined_headers = analysis['combined_headers']

            # Process headers to replace empty strings and deduplicate
            processed_headers = []
            seen_headers = {}
            for idx, header in enumerate(combined_headers):
                # Replace empty or whitespace-only headers
                if not str(header).strip():
                    header = f"Unnamed_{idx}"
                else:
                    header = str(header).strip()

                # Deduplicate headers
                if header in seen_headers:
                    seen_headers[header] += 1
                    new_header = f"{header}_{seen_headers[header]}"
                else:
                    seen_headers[header] = 0
                    new_header = header
                processed_headers.append(new_header)
            return (anchor_row_index, processed_headers, analysis.get('mapping', {}))

        except Exception as e:
            log_error(f"Failed to parse AI response: {e}")
            # Return a default 3-tuple instead of None
            return (anchor_row_index, combined_headers.tolist(), {})