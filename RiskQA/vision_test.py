# # import os
# # from mistralai import Mistral

# # # Retrieve the API key from environment variables
# # api_key = os.environ["MISTRAL_API_KEY"]

# # # Specify model
# # model = "pixtral-12b-2409"

# # # Initialize the Mistral client
# # client = Mistral(api_key=api_key)

# # # Define the messages for the chat
# # messages = [
# #     {
# #         "role": "user",
# #         "content": [
# #             {
# #                 "type": "text",
# #                 "text": "What's in this image?"
# #             },
# #             {
# #                 "type": "image_url",
# #                 "image_url": "https://tripfixers.com/wp-content/uploads/2019/11/eiffel-tower-with-snow.jpeg"
# #             }
# #         ]
# #     }
# # ]

# # # Get the chat response
# # chat_response = client.chat.complete(
# #     model=model,
# #     messages=messages
# # )

# # # Print the content of the response
# # print(chat_response.choices[0].message.content)


# import base64
# import requests
# import os
# from mistralai import Mistral

# def encode_image(image_path):
#     """Encode the image to base64."""
#     try:
#         with open(image_path, "rb") as image_file:
#             return base64.b64encode(image_file.read()).decode('utf-8')
#     except FileNotFoundError:
#         print(f"Error: The file {image_path} was not found.")
#         return None
#     except Exception as e:  # Added general exception handling
#         print(f"Error: {e}")
#         return None

# # Path to your image
# image_path = "C:/Users/eryas/Downloads/Excel.png"

# # Getting the base64 string
# base64_image = encode_image(image_path)

# # Retrieve the API key from environment variables
# api_key = os.environ["MISTRAL_API_KEY"]

# # Specify model
# model = "pixtral-large-latest"

# # Initialize the Mistral client
# client = Mistral(api_key=api_key)

# # Define the messages for the chat
# messages = [
#     {
#         "role": "user",
#         "content": [
#             {
#                 "type": "text",
#                 "text": "Extract excel data from this image in tabular format."
#             },
#             {
#                 "type": "image_url",
#                 "image_url": f"data:image/png;base64,{base64_image}" 
#             }
#         ]
#     }
# ]

# # Get the chat response
# chat_response = client.chat.complete(
#     model=model,
#     messages=messages
# )

# # Print the content of the response
# print(chat_response.choices[0].message.content)

# import tabula
# pages = [2075, 2076]  # Replace with actual page numbers from Step 1
# tables = tabula.read_pdf(r"D:\Moksha Infotech\Office\CODE\sefa_audit_28_4_25\compliance_files\compliance_2024.pdf", pages=pages, multiple_tables=True)
# for i, table in enumerate(tables):
#     print(f"Table {i} columns: {table.columns.tolist()}")
#     print(table.head())

import pandas as pd
import re

def parse_markdown_table(md_content):
    # Split content into lines and remove empty lines
    lines = [line.strip() for line in md_content.splitlines() if line.strip()]
    
    # Find table boundaries
    table_start = -1
    for i, line in enumerate(lines):
        if re.match(r'^\|.*\|$', line):  # Line starts and ends with |
            table_start = i
            break
    
    if table_start == -1:
        raise ValueError("No valid markdown table found in the file")
    
    # Extract headers (first row of the table)
    headers = [h.strip() for h in lines[table_start][1:-1].split('|')]
    headers = [h for h in headers if h]  # Remove empty headers
    
    # Skip separator line (e.g., | --- | --- |)
    separator_pattern = r'^\|[\s\-:]*\|'
    data_start = table_start + 1
    while data_start < len(lines) and re.match(separator_pattern, lines[data_start]):
        data_start += 1
    
    # Extract data rows
    data = []
    for line in lines[data_start:]:
        if not re.match(r'^\|.*\|$', line):
            break  # Stop at the end of the table
        row = [cell.strip() for cell in line[1:-1].split('|')]
        row = [cell for cell in row if cell or len(row) == len(headers)]  # Handle empty cells
        if len(row) == len(headers):  # Ensure row matches header length
            data.append(row)
    
    # Create DataFrame
    df = pd.DataFrame(data, columns=headers)
    return df

def markdown_to_excel(input_md_file, output_excel_file):
    try:
        # Read markdown file
        with open(input_md_file, 'r', encoding='utf-8') as f:
            md_content = f.read()
        
        # Parse markdown table to DataFrame
        df = parse_markdown_table(md_content)
        
        # Save DataFrame to Excel
        df.to_excel(output_excel_file, index=False, engine='openpyxl')
        print(f"Successfully converted {input_md_file} to {output_excel_file}")
        
    except FileNotFoundError:
        print(f"Error: The file {input_md_file} was not found.")
    except ValueError as e:
        print(f"Error: {e}")
    except Exception as e:
        print(f"An unexpected error occurred: {e}")

# Example usage
if __name__ == "__main__":
    input_file = "D:\Moksha Infotech\Office\CODE\capital_assests\input files\Capital-Assets-1-May\SV 2022\AD-2122 CA Listing.md"
    output_file = "D:\Moksha Infotech\Office\CODE\capital_assests\input files\Capital-Assets-1-May\SV 2022\output.xlsx"
    markdown_to_excel(input_file, output_file)