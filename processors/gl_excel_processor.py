
import streamlit as st
import pandas as pd
import numpy as np
import os
from utils.logger import log_info, log_error
from processors.base_processor import BaseProcessor
import logging

# Logging configuration
log_dir = "./"
log_file = os.path.join(log_dir, "audit_logss.log")
if not os.path.exists(log_dir):
    os.makedirs(log_dir)
logger = logging.getLogger("SEFAAudit")
logger.setLevel(logging.INFO)
fh = logging.FileHandler(log_file, mode='a')
fh.setFormatter(logging.Formatter('%(asctime)s - %(levelname)s - %(message)s'))
logger.addHandler(fh)

class GLExcelProcessor(BaseProcessor):
    def __init__(self):
        super().__init__()

    def process(self, file_path):
        """Process an Excel file and return the processed DataFrame, saving as JSON."""
        try:
            log_info(f"Starting processing of file: {file_path}")
            # Read the Excel file
            df = pd.read_excel(file_path)
            # Convert all columns to string type to avoid type issues
            df = df.astype(str).replace('nan', '')
            # Use default header row index (e.g., 9) as in Streamlit app
            header_row_index = 9
            # Get column names from the specified header row
            new_columns = df.iloc[header_row_index].str.strip().replace('', np.nan)
            # Handle duplicate column names
            seen = {}
            unique_columns = []
            for i, col in enumerate(new_columns):
                if pd.isna(col):
                    col = f"Column_{i}"
                if col in seen:
                    seen[col] += 1
                    unique_columns.append(f"{col}_{seen[col]}")
                else:
                    seen[col] = 0
                    unique_columns.append(col)
            # Assign unique column names
            df.columns = unique_columns
            # Remove rows above header row
            filtered_df = df.iloc[header_row_index + 1:].reset_index(drop=True)
            # Drop empty or whitespace-only columns
            filtered_df = filtered_df.loc[:, ~(filtered_df.columns.str.strip() == '')]
            filtered_df = filtered_df.loc[:, ~(filtered_df.eq('').all() | filtered_df.isna().all())]
            # Rename key columns (assuming default names for simplicity)
            column_mapping = {}
            for col in filtered_df.columns:
                col_lower = col.lower()
                if 'gl code' in col_lower or 'gl_code' in col_lower or 'gl' in col_lower:
                    column_mapping[col] = 'GL_CODE'
                elif 'type' in col_lower:
                    column_mapping[col] = 'TYPE'
                elif 'amount' in col_lower:
                    column_mapping[col] = 'AMOUNTS'
                elif 'date' in col_lower:
                    column_mapping[col] = 'DATE'
            filtered_df = filtered_df.rename(columns=column_mapping)
            # Remove rows with empty or invalid GL_CODE
            if 'GL_CODE' in filtered_df.columns:
                filtered_df = filtered_df[
                    (filtered_df['GL_CODE'].str.strip() != '') &
                    (filtered_df['GL_CODE'].str.lower() != 'nan')
                ]
            # Reset index to start from 1
            filtered_df.index = range(1, len(filtered_df) + 1)
            # Save processed data to JSON
            output_path = os.path.join("data", "output", os.path.basename(file_path).replace(".xlsx", ".json"))
            os.makedirs(os.path.dirname(output_path), exist_ok=True)
            filtered_df.to_json(output_path, orient="records", indent=4)
            log_info(f"Processed file saved to: {output_path}")
            return filtered_df, None
        except Exception as e:
            log_error(f"Error processing file {file_path}: {str(e)}")
            return None, None

    def run_streamlit_app(self):
        """Run the Streamlit app for Excel data processing."""
        

        # File upload
        uploaded_file = st.file_uploader("Choose an Excel file", type=['xlsx', 'xls'])

        if uploaded_file is not None:
            try:
                # Read the Excel file
                df = pd.read_excel(uploaded_file)

                # Convert all columns to string type to avoid Arrow serialization issues
                df = df.astype(str).replace('nan', '')

                # Display raw data
                st.subheader("Raw Data")
                st.dataframe(df)

                # Allow user to specify the header row index
                header_row_index = st.number_input(
                    "Enter the header row index (0-based, e.g., 9 for row 10)",
                    min_value=0,
                    max_value=len(df)-1,
                    value=9,
                    step=1
                )

                # Get all column names from raw data (using the specified header row)
                new_columns = df.iloc[header_row_index].str.strip().replace('', np.nan)

                # Handle duplicate column names by appending an index to duplicates
                seen = {}
                unique_columns = []
                for i, col in enumerate(new_columns):
                    if pd.isna(col):
                        col = f"Column_{i}"
                    if col in seen:
                        seen[col] += 1
                        unique_columns.append(f"{col}_{seen[col]}")
                    else:
                        seen[col] = 0
                        unique_columns.append(col)

                # Assign unique column names to the DataFrame
                df.columns = unique_columns
                all_columns = df.columns.tolist()

                # Create column selection interface
                st.subheader("Column Selection")
                col1, col2, col3, col4 = st.columns(4)

                with col1:
                    gl_code_column = st.selectbox("Select GL Code Column", options=all_columns, key="gl_code")
                with col2:
                    type_column = st.selectbox("Select Type Column", options=all_columns, key="type")
                with col3:
                    amount_column = st.selectbox("Select Amount Column", options=all_columns, key="amount")
                with col4:
                    date_column = st.selectbox("Select Date Column", options=all_columns, key="date")

                # Process data only when button is clicked
                if st.button("Process Data"):
                    # Remove all rows above the header row
                    filtered_df = df.iloc[header_row_index + 1:].reset_index(drop=True)
                    st.success(f"Removed {header_row_index} rows above the header row")

                    # Drop columns with empty or whitespace-only names
                    filtered_df = filtered_df.loc[:, ~(filtered_df.columns.str.strip() == '')]

                    # Drop columns that are entirely empty or whitespace
                    filtered_df = filtered_df.loc[:, ~(filtered_df.eq('').all() | filtered_df.isna().all())]

                    # Verify that selected columns exist in the filtered DataFrame
                    missing_cols = []
                    if gl_code_column not in filtered_df.columns:
                        missing_cols.append(f"GL Code column (selected as {gl_code_column})")
                    if type_column not in filtered_df.columns:
                        missing_cols.append(f"Type column (selected as {type_column})")
                    if amount_column not in filtered_df.columns:
                        missing_cols.append(f"Amount column (selected as {amount_column})")
                    if date_column not in filtered_df.columns:
                        missing_cols.append(f"Date column (selected as {date_column})")

                    if missing_cols:
                        st.error(f"The following selected columns were not found in the processed data: {', '.join(missing_cols)}. Please check your column selections.")
                    else:
                        # Rename the selected columns
                        column_mapping = {
                            gl_code_column: 'GL_CODE',
                            type_column: 'TYPE',
                            amount_column: 'AMOUNTS',
                            date_column: 'DATE'
                        }

                        filtered_df = filtered_df.rename(columns=column_mapping)

                        # Remove rows where GL_CODE values are empty, whitespace, or 'nan'
                        filtered_df = filtered_df[
                            (filtered_df['GL_CODE'].str.strip() != '') &
                            (filtered_df['GL_CODE'].str.lower() != 'nan')
                        ]

                        # Reset index to start from 1
                        filtered_df.index = range(1, len(filtered_df) + 1)

                        # Display the final data
                        st.subheader("Final Data (All Non-Empty Columns Included)")
                        st.dataframe(filtered_df)

                        # Add download button for final data
                        csv = filtered_df.to_csv(index=False)
                        st.download_button(
                            label="Download Final Data as CSV",
                            data=csv,
                            file_name='final_data.csv',
                            mime='text/csv',
                        )

            except Exception as e:
                st.error(f"An error occurred: {str(e)}")
        else:
            st.info("Please upload an Excel file to begin.")