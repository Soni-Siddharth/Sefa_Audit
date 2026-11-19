# -*- coding: utf-8 -*-
import pdfplumber
import pandas as pd
import re
import pymupdf
import tabula
import chromadb
import os
from chromadb.utils import embedding_functions
from chromadb.config import DEFAULT_TENANT, DEFAULT_DATABASE, Settings


BATCH_SIZE = 150

def embed_large_file(file_path, collection):
    """Batch-process PDF with PyMuPDF for text and pdfplumber for tables"""
    documents, metadatas, ids = [], [], []
    chunk_id = 1

    # First pass: Extract text with PyMuPDF (fast)
    with pymupdf.open(file_path) as doc:
        for page_num, page in enumerate(doc, 1):
            text = page.get_text("text").strip()
            if text:
                paragraphs = [p for p in text.split('\n\n') if p.strip()]
                for para in paragraphs:
                    cleaned = re.sub(r'\s+', ' ', para).strip()
                    documents.append(cleaned)
                    metadatas.append({"page": page_num})
                    ids.append(f"chunk_{chunk_id}")
                    chunk_id += 1

                    # Batch add
                    if len(documents) >= BATCH_SIZE:
                        collection.add(
                            documents=documents,
                            metadatas=metadatas,
                            ids=ids
                        )
                        documents, metadatas, ids = [], [], []

    # Add remaining items
    if documents:
        collection.add(
            documents=documents,
            metadatas=metadatas,
            ids=ids
        )

def find_table(query, pattern, collection):
    """Find the exact match using similarity search and return page numbers"""
    exact_match_pages = []

    # Perform similarity search to get a broad set of results
    candidates = collection.query(
        query_texts=[query],
        n_results=500  # Retrieve a broader set of results
    )

    for i, doc in enumerate(candidates["documents"][0]):
        metadata = candidates["metadatas"][0][i]  # Get metadata for page number
        if metadata is None:
            continue
        else:
            page_number = metadata.get("page", "Unknown")

            if re.search(pattern, doc):
                exact_match_pages.append(page_number)
                print(f"{query} found on page: {page_number}")  # Print the page number

    return exact_match_pages

def extract_table_from_pdf(pdf_path, pages):
    """Extract tables from the specified PDF using Tabula and clean the extracted data."""
    try:
        # Extract tables from specified pages
        tables = tabula.read_pdf(pdf_path, pages=pages, multiple_tables=True)
        if not tables:
            print(f"No tables found on pages {pages} in {pdf_path}")
            return None

        # Extract the first table
        df_page_1 = tables[0]

        # If there is a second table, handle it
        if len(tables) > 1:
            df_page_2 = tables[1]
            column_names1 = df_page_1.columns
            column_names2 = df_page_2[0]
            column_names_row = pd.DataFrame([column_names2], columns=column_names2)
            df_page_2 = pd.concat([column_names_row, df_page_2], ignore_index=True)
            df_page_2.columns = column_names1
            df_merged = pd.concat([df_page_1, df_page_2], ignore_index=True)
        else:
            df_merged = df_page_1

        # Fixing wrapped text: Merge rows where the first column is empty
        merged_rows = []
        temp_row = None

        for row in df_merged.itertuples(index=False, name=None):
            if pd.isna(row[0]):  # If the first column is NaN, it's a continuation
                if temp_row is not None:
                    temp_row = list(temp_row)
                    temp_row = [
                        (temp_row[i] + " " + str(row[i]).strip()) if pd.notna(row[i]) else temp_row[i]
                        for i in range(len(row))
                    ]
            else:
                if temp_row is not None:
                    merged_rows.append(temp_row)
                temp_row = list(row)

        if temp_row:
            merged_rows.append(temp_row)

        # Create cleaned DataFrame
        df_cleaned = pd.DataFrame(merged_rows, columns=df_merged.columns)

        # Rename 'Assistance Listing (CFDA)' to 'ALN' if present
        if 'Assistance Listing (CFDA)' in df_cleaned.columns:
            df_cleaned.rename(columns={'Assistance Listing (CFDA)': 'ALN'}, inplace=True)
            print("Renamed 'Assistance Listing (CFDA)' to 'ALN' in extracted table")

        # Save to CSV
        import os
        csv_path = os.path.splitext(pdf_path)[0] + '.csv'
        df_cleaned.to_csv(csv_path, index=False)
        print(f"Saved extracted table to {csv_path}")

        return df_cleaned

    except Exception as e:
        print(f"Error extracting table from {pdf_path}: {str(e)}")
        return None

def create_collection(year):
    """Create or load a ChromaDB collection for a specific year."""
    temp_dir = os.path.join(r'./RiskQA/chroma__db', str(year))
    os.makedirs(temp_dir, exist_ok=True)
    client = chromadb.PersistentClient(path=temp_dir, settings=Settings(anonymized_telemetry=False))

    embedding_function = embedding_functions.SentenceTransformerEmbeddingFunction(
        model_name="sentence-transformers/all-MiniLM-L12-v2"
    )

    collection_name = f"pdf_collection_{year}"
    try:
        collection_pdf = client.get_collection(
            name=collection_name,
            embedding_function=embedding_function
        )
        print(f"? Loaded existing ChromaDB collection for year {year}!")
    except Exception:
        collection_pdf = client.create_collection(
            name=collection_name,
            embedding_function=embedding_function
        )
        print(f"? Created new ChromaDB collection for year {year}!")

    return collection_pdf

# create_collection(2024)  # Example usage to create collection for 2024

def compliance_table(uploaded_file, collection_pdf, year):
    # ------------------- Helper: Extract table safely -------------------
    def extract_toc_table_from_pdf(pdf_path, pages):
        tables = []
        with pdfplumber.open(pdf_path) as pdf:
            for p in pages:
                if p < 0 or p >= len(pdf.pages):
                    continue
                try:
                    # Extract table
                    table_data = pdf.pages[p-1].extract_table()
                    if table_data:
                        df = pd.DataFrame(table_data)
                        # print(f"Raw table data for page {p}: {table_data[:5]}")  # Debug first 5 rows
                        # Identify column indices based on header
                        if len(table_data) > 0 and table_data[0][1] == 'Title' and table_data[0][4] == 'Page':
                            title_col = 1
                            page_col = 4
                        else:
                            # Fallback to first non-empty column for Title, search for Page
                            title_col = next((i for i, val in enumerate(table_data[0]) if val and val.strip() == 'Title'), 0)
                            page_col = next((i for i, val in enumerate(table_data[0]) if val and val.strip() == 'Page'), -1)
                            if page_col == -1:
                                page_col = len(table_data[0]) - 1  # Default to last column if Page not found
                        # Process each row
                        processed_data = []
                        for row in table_data[1:]:  # Skip header
                            # Extract title, handling multi-line text
                            title_parts = [row[i].strip() for i in range(len(row)) if i != page_col and pd.notna(row[i])]
                            title = ' '.join(part for part in title_parts if part)
                            # Extract page
                            page = row[page_col].strip() if page_col < len(row) and pd.notna(row[page_col]) else ''
                            # Check for PART pattern
                            if re.match(r"PART\s+\d+\s*[-]?\s*.*", title, re.IGNORECASE):
                                processed_data.append([title, ''])
                            # Include other rows if title or page is non-empty
                            elif title or page:
                                processed_data.append([title, page])
                        if processed_data:
                            df_processed = pd.DataFrame(processed_data, columns=['Title', 'Page'])
                            tables.append(df_processed)
                        else:
                            print(f"?? No valid data processed from table on page {p}")
                    else:
                        # Fallback: Extract text and parse TOC structure
                        page_text = pdf.pages[p-1].extract_text()
                        # print(f"Processing page {p} text: {page_text[:200]}...")  # Debug first 200 chars
                        if page_text and "TABLE OF CONTENTS" in page_text.upper():
                            lines = [line.strip() for line in page_text.split('\n') if line.strip()]
                            parsed_data = []
                            current_section = None
                            for line in lines:
                                # Match hierarchical entries (e.g., PART 1, department headings)
                                part_match = re.match(r"PART\s+\d+\s*[-]?\s*.*", line, re.IGNORECASE)
                                dept_match = re.match(r"(\d+)\s+Department\s+of\s+([^\(]+)\s*\(?([^)]*)\)?", line)
                                if part_match:
                                    current_section = line
                                    parsed_data.append([current_section, ''])  # Always append PART
                                elif dept_match:
                                    dept_num, dept_name, dept_abbr = dept_match.groups()
                                    current_section = f"{dept_num} {dept_name} ({dept_abbr})" if dept_abbr else f"{dept_num} {dept_name}"
                                    parsed_data.append([current_section, ''])  # Always append department
                                # Match program entries (e.g., 10.561-State Administrative Matching...)
                                elif re.match(r"\d+\.\d{3}-", line):
                                    parts = line.split(maxsplit=1)
                                    if len(parts) == 2:
                                        aln_title, page = parts[0], parts[1].strip()
                                        parsed_data.append([f"{aln_title}", page])
                                    else:
                                        parsed_data.append([line, ''])
                                # Match title-only or page-only lines under current section
                                elif current_section and not re.match(r"Title|Page", line, re.IGNORECASE):
                                    parsed_data.append([line, ''])
                                # Handle standalone title or page headers
                                elif line in ["Title", "Page"]:
                                    continue
                            if parsed_data:
                                df = pd.DataFrame(parsed_data, columns=['Title', 'Page'])
                                tables.append(df)
                except Exception as e:
                    print(f"?? Error processing page {p}: {e}")
        if tables:
            return pd.concat(tables, ignore_index=True).fillna('')
        return None

    # ------------------- Paths -------------------
    file_path = uploaded_file
    compliance_dir = "./compliance_files"
    csv_path = os.path.join(compliance_dir, f"compliance_table_{year}.csv")

    # ------------------- Step 1: Try loading compliance CSV -------------------
    compliance_df = None
    if os.path.exists(csv_path):
        try:
            table = pd.read_csv(csv_path)
            normalized_columns = [col.lower() for col in table.columns]
            required_columns = {'aln', 'assistance listing (cfda)', 'assistance listing number'}
            if any(col in normalized_columns for col in required_columns) and not table.empty:
                if ('assistance listing (cfda)' in normalized_columns or 
                    'assistance listing number' in normalized_columns) and 'aln' not in normalized_columns:
                    for col in table.columns:
                        if col.lower() in {'assistance listing (cfda)', 'assistance listing number'}:
                            table.rename(columns={col: 'ALN'}, inplace=True)
                    table.to_csv(csv_path, index=False)
                compliance_df = table
                print(f"? Loaded pre-stored compliance table from {csv_path}")
        except Exception as e:
            print(f"?? Error loading CSV: {e}")

    # ------------------- Step 2: Extract compliance table from PDF if needed -------------------
    if compliance_df is None:
        if not os.path.exists(file_path):
            print(f"? PDF file not found at {file_path}")
            return None, None
        if collection_pdf.count() == 0:
            embed_large_file(file_path, collection_pdf)
            print("PDF loaded into collection")
        else:
            print("PDF already loaded into collection")
        query1 = "APPENDIX IV INTERNAL REFERENCE TABLES"
        pattern1 = re.compile(r"APPENDIX\s+IV.*INTERNAL\s+REFERENCE\s+TABLES")
        query2 = "APPENDIX IV HIGHER RISK DESIGNATION"
        pattern2 = re.compile(r"APPENDIX\s+IV.*HIGHER\s+RISK\s+DESIGNATION")
        matched_pages1 = find_table(query1, pattern1, collection_pdf)
        matched_pages2 = find_table(query2, pattern2, collection_pdf)
        matched_pages = matched_pages1 or matched_pages2
        if matched_pages:
            pages = sorted({p for i in matched_pages for p in (i, i+1)})
            table = extract_table_from_pdf(file_path, pages)
            if table is not None:
                if 'Assistance Listing (CFDA)' in table.columns and 'ALN' not in table.columns:
                    table.rename(columns={'Assistance Listing (CFDA)': 'ALN'}, inplace=True)
                os.makedirs(compliance_dir, exist_ok=True)
                table.to_csv(csv_path, index=False)
                compliance_df = table
                print(f"? Saved compliance table to {csv_path}")

    # ------------------- Step 3: TOC Extraction -------------------
    toc_df = None
    try:
        query_toc = "TABLE OF CONTENTS"
        pattern_toc = re.compile(r"TABLE\s+OF\s+CONTENTS", re.IGNORECASE)
        toc_pages = find_table(query_toc, pattern_toc, collection_pdf)
        if toc_pages:
            toc_pages = sorted(toc_pages)
            # print(f"Found TOC at pages: {toc_pages}")
            toc_groups = []
            current_group = [toc_pages[0]]
            for p in toc_pages[1:]:
                if p == current_group[-1] + 1:
                    current_group.append(p)
                else:
                    if len(current_group) >= 1:
                        toc_groups.append(current_group)
                    current_group = [p]
            if len(current_group) >= 1:
                toc_groups.append(current_group)
            # print(f"TOC groups: \n\n{toc_groups}")
            if toc_groups:
                target_group = max(toc_groups, key=len)  # Use largest group
                # print(f"Merging TOC tables from pages: {target_group}")
                merged_toc = extract_toc_table_from_pdf(file_path, target_group)
                if merged_toc is not None and not merged_toc.empty:
                    # Standardize columns
                    merged_toc = merged_toc[['Title', 'Page']].fillna('')
                    # Remove only fully empty title rows, preserve PART lines
                    merged_toc = merged_toc[merged_toc['Title'].str.strip() != '']
                    # Filter rows between PART 4 and PART 5
                    start_part = merged_toc.index[merged_toc['Title'].str.contains(r'^PART\s+4\s*[-]?.*', case=False, na=False)].max()
                    end_part = merged_toc.index[merged_toc['Title'].str.contains(r'^PART\s+5\s*[-]?.*', case=False, na=False)].min()
                    if pd.notna(start_part) and pd.notna(end_part) and start_part < end_part:
                        filtered_toc = merged_toc.loc[start_part + 1:end_part - 1]
                        # Exclude rows where Title contains 'Introduction'
                        filtered_toc = filtered_toc[~filtered_toc['Title'].str.contains('Introduction', case=False, na=False)]
                    else:
                        filtered_toc = merged_toc.iloc[0:0]  # Empty DataFrame if PART 4 or 5 not found or out of order
                    # Remove Page column
                    filtered_toc = filtered_toc[['Title']]
                    # filtered_toc.to_csv("toc.csv", index=False)
                    # print(f"Merged TOC table: \n\n{filtered_toc.head(20)}")
                    toc_df = filtered_toc  # Return filtered TOC
                    # print("? TOC extracted")
                    # print(f"Compliance TOC: \n\n{toc_df.head(20)}")
                else:
                    print("?? Merged TOC table empty")
            else:
                print("?? No valid TOC groups found")
        else:
            print("?? No TABLE OF CONTENTS found")
    except Exception as e:
        print(f"?? Error extracting TOC: {e}")

    return compliance_df, toc_df

# compliance_table("./compliance_files/Compliance_2024.pdf", create_collection(2024), 2024)