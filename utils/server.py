from flask import Flask, request, send_from_directory, jsonify
from werkzeug.utils import secure_filename
import os
import pandas as pd
import json
import PyPDF2
from ui.ui import SEFAProcessor

app = Flask(__name__)
UPLOAD_FOLDER = os.path.join(os.path.dirname(__file__), 'uploaded_data')
INDEX_HTML = os.path.join(os.path.dirname(__file__), 'index.html')
app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER
app.config['MAX_CONTENT_LENGTH'] = 50 * 1024 * 1024  # 50 MB

CARDS_FILE = os.path.join(os.path.dirname(__file__), 'cards.json')

if not os.path.exists(UPLOAD_FOLDER):
    os.makedirs(UPLOAD_FOLDER)

def load_cards():
    if not os.path.exists(CARDS_FILE):
        return []
    with open(CARDS_FILE, 'r', encoding='utf-8') as f:
        try:
            return json.load(f)
        except Exception:
            return []

def save_cards(cards):
    with open(CARDS_FILE, 'w', encoding='utf-8') as f:
        json.dump(cards, f)

@app.route('/')
def serve_index():
    return send_from_directory(os.path.dirname(INDEX_HTML), 'index.html')

@app.route('/add_year/<card_id>', methods=['POST'])
def add_year(card_id):
    data = request.get_json()
    year = data.get('year')
    if not year:
        return jsonify({'error': 'Missing year'}), 400
    cards = load_cards()
    for card in cards:
        if card['id'] == card_id:
            if 'years' not in card:
                card['years'] = []
            if year not in card['years']:
                card['years'].append(year)
                save_cards(cards)
                # Create year and result folders
                card_folder = os.path.join(UPLOAD_FOLDER, secure_filename(card_id), str(year))
                if not os.path.exists(card_folder):
                    os.makedirs(card_folder)
                result_folder = os.path.join(card_folder, 'result')
                if not os.path.exists(result_folder):
                    os.makedirs(result_folder)
                return jsonify({'success': True})
            else:
                return jsonify({'error': 'Year already exists'}), 400
    return jsonify({'error': 'Card not found'}), 404

@app.route('/upload/<card_id>/<year>', methods=['POST'])
def upload_files(card_id, year):
    sefa_processor = SEFAProcessor()
    files = request.files.getlist('files')
    pdfs = request.files.getlist('pdfs')
    slot = request.form.get('slot')
    pdf_slot = request.form.get('pdf_slot')
    sefa_columns = request.form.get('sefa_columns')
    sefa_header_row = request.form.get('sefa_header_row')
    gl_columns = request.form.get('gl_columns')
    gl_header_row = request.form.get('gl_header_row')
    # --- New: Get meta fields ---
    meta_title = request.form.get('meta_title')
    meta_date = request.form.get('meta_date')
    meta_uei = request.form.get('meta_uei') or None  # Make UEI optional
    card_folder = os.path.join(UPLOAD_FOLDER, secure_filename(card_id), str(year))
    if not os.path.exists(card_folder):
        os.makedirs(card_folder)
    # --- New: Save meta fields to meta.json ---
    meta_path = os.path.join(card_folder, 'meta.json')
    meta_data = {'title': meta_title, 'date': meta_date, 'uei': meta_uei}
    try:
        with open(meta_path, 'w', encoding='utf-8') as f:
            json.dump(meta_data, f)
    except Exception as e:
        return jsonify({'error': f'Failed to save metadata: {str(e)}'}), 500
    saved_files = []
    # Requried columns for TB and PY_TB files
    required_columns = {
        "tb": ["FUND_CODE", "GL_CODE", "Amount", "Map_No"],
        "bb": ["FUND_CODE", "GL_CODE", "Balance", "Map_No"],
    }

    # Excel logic: only process one file per request, using slot
    if slot:
        idx = int(slot)
        file = files[0] if files else None
        if file and file.filename:
            filename = secure_filename(file.filename)
            file_path = os.path.join(card_folder, filename)
            print(f"file_path: {file_path}")
            file.save(file_path)
            try:
                import json as _json
                df = pd.read_excel(file_path, header=None if idx == 1 else 0)
                # Trim starting empty rows
                while len(df) > 0 and df.iloc[0].isnull().all():
                    df = df.iloc[1:].reset_index(drop=True)
                if idx == 1:
                    if not (sefa_columns and sefa_header_row):
                        return jsonify({'error': 'SEFA upload requires both columns and header row selection.'}), 400
                    columns = _json.loads(sefa_columns)  # indices
                    header_row_idx = int(sefa_header_row)
                    if header_row_idx >= len(df):
                        return jsonify({'error': 'Header row index out of range.'}), 400
                    # Directly update the header row in the DataFrame
                    for i, new_name in zip(columns, ['FUND_CODE', 'CFDA', 'EXPENDITURES']):
                        if i < len(df.columns):
                            df.iat[header_row_idx, i] = new_name
                    header = df.iloc[header_row_idx].tolist()
                    df = df.iloc[header_row_idx+1:]
                    df.columns = [str(h) for h in header]
                    s_Dd_path = os.path.join(card_folder, f'SEFA_1.pkl')
                    df.to_pickle(s_Dd_path)
                elif idx == 2:
                    # Process TB file
                    print(f"file: {file}")
                    print("TB file name:", file.filename)
                    print("TB file content type:", file.content_type)

                    processed_tbdf = sefa_processor.process_tb_file(file_path=file_path)
                    if processed_tbdf is None or processed_tbdf.empty:
                        raise ValueError("Trial Balance file processing returned no data.")

                    missing_columns = [col for col in required_columns["tb"] if col not in processed_tbdf.columns]
                    if missing_columns:
                        raise ValueError(f"Trial Balance file missing required columns: {', '.join(missing_columns)}")

                    tb_df_path = os.path.join(card_folder, f'TB_2.pkl')
                    print(f"Saving processed TB DataFrame to: {tb_df_path}")
                    print("Processed TB DataFrame:", processed_tbdf.head())

                    # Save either full or head
                    # processed_df.head().to_pickle(df_path)  # Save only preview rows
                    processed_tbdf.to_pickle(tb_df_path)          # Save full processed DataFrame
                    saved_files.append({'slot': idx, 'original': filename, 'dataframe': os.path.basename(tb_df_path)})

                
                elif idx == 3:
                    # Process TB file
                    print(f"file: {file}")
                    print("PYTB file name:", file.filename)
                    print("PYTB file content type:", file.content_type)

                    processed_pytbdf = sefa_processor.process_bb_file(file_path=file_path)
                    if processed_pytbdf is None or processed_pytbdf.empty:
                        raise ValueError("Trial Balance file processing returned no data.")

                    missing_columns = [col for col in required_columns["bb"] if col not in processed_pytbdf.columns]
                    if missing_columns:
                        raise ValueError(f"Trial Balance file missing required columns: {', '.join(missing_columns)}")

                    pytb_df_path = os.path.join(card_folder, f'PYTB_3.pkl')
                    print(f"Saving processed PYTB DataFrame to: {pytb_df_path}")
                    print("Processed PYTB DataFrame:", processed_pytbdf.head())

                    # Save either full or head
                    # processed_df.head().to_pickle(df_path)  # Save only preview rows
                    processed_pytbdf.to_pickle(pytb_df_path)          # Save full processed DataFrame
                    # saved_files.append({'slot': idx, 'original': filename, 'dataframe': os.path.basename(pytb_df_path)})
                
                elif idx == 4:
                    # GL column selection logic
                    # if not (gl_columns and gl_header_row):
                    #     return jsonify({'error': 'GL upload requires both columns and header row selection.'}), 400
                    columns = _json.loads(gl_columns) if gl_columns else []  # indices
                    header_row_idx = int(gl_header_row)
                    # For very large files, consider chunking in the future
                    # For now, read the whole file, but only use selected columns and header row
                    df = pd.read_excel(file_path, header=None)
                    # Trim starting empty rows
                    while len(df) > 0 and df.iloc[0].isnull().all():
                        df = df.iloc[1:].reset_index(drop=True)
                    # Trim starting empty columns
                    while len(df.columns) > 0 and df.iloc[:, 0].isnull().all():
                        df = df.iloc[:, 1:]
                    if header_row_idx >= len(df):
                        return jsonify({'error': 'Header row index out of range.'}), 400
                    for i, new_name in zip(columns, ['GL_code', 'fund', 'Debit', 'amount']):
                        if i < len(df.columns):
                            df.iat[header_row_idx, i] = new_name
                    header = df.iloc[header_row_idx].tolist()
                    df = df.iloc[header_row_idx+1:]
                    df.columns = [str(h) for h in header]
                    gl_df = os.path.join(card_folder, f'GL_4.pkl')
                    df.to_pickle(gl_df)
                    saved_files.append({'slot': idx, 'original': filename, 'dataframe': os.path.basename(gl_df)})
                
                else:
                    return jsonify({'error': 'Invalid slot'}), 400
            
            except Exception as e:
                return jsonify({'error': f'Failed to process {filename}: {str(e)}'}), 500
    
    elif pdf_slot:
        idx = int(pdf_slot)
        pdf = pdfs[0] if pdfs else None
        if pdf and pdf.filename:
            if idx == 1:
                pdf_filename = 'py_report_5.pdf'
            elif idx == 2:
                pdf_filename = '2_Year_Previous_Report.pdf'
            else:
                pdf_filename = f'pdf_{idx}.pdf'
            pdf_path = os.path.join(card_folder, pdf_filename)
            pdf.save(pdf_path)
            # Save the original filename for preview
            import json as _json
            with open(os.path.join(card_folder, f'{pdf_filename}.meta.json'), 'w', encoding='utf-8') as meta_f:
                _json.dump({'original': pdf.filename}, meta_f)
            saved_files.append({'slot': idx, 'original': pdf.filename, 'pdf': os.path.basename(pdf_path)})
        else:
            # Skip empty PDF uploads
            pass
    else:
        return jsonify({'error': 'No valid slot or pdf_slot provided.'}), 400
    return jsonify({'saved': saved_files}), 200

@app.route('/files/<card_id>/<year>', methods=['GET'])
def list_files(card_id, year):
    card_folder = os.path.join(UPLOAD_FOLDER, secure_filename(card_id), str(year))
    if not os.path.exists(card_folder):
        return jsonify({'files': []})
    files = [f for f in os.listdir(card_folder) if f.endswith('.pkl')]
    return jsonify({'files': files})

@app.route('/uploaded_data/<card_id>/<filename>')
def get_uploaded_file(card_id, filename):
    card_folder = os.path.join(UPLOAD_FOLDER, secure_filename(card_id))
    return send_from_directory(card_folder, filename)

@app.route('/preview/<card_id>/<year>', methods=['GET'])
def preview_dataframes(card_id, year):
    card_folder = os.path.join(UPLOAD_FOLDER, secure_filename(card_id), str(year))
    previews = []
    slot_names = [(1, 'SEFA_1.pkl'), (2, 'TB_2.pkl'), (3, 'PYTB_3.pkl'), (4, 'GL_4.pkl')]
    for idx, fname in slot_names:
        df_path = os.path.join(card_folder, fname)
        if os.path.exists(df_path):
            try:
                df = pd.read_pickle(df_path)
                html = df.head(5).to_html(index=False)
                previews.append({'name': fname, 'html': html})
            except Exception as e:
                previews.append({'name': fname, 'html': f'<div style="color:red">Error loading {fname}: {str(e)}</div>'})
        else:
            previews.append({'name': '', 'html': ''})
    return jsonify({'previews': previews})

@app.route('/pdf_preview/<card_id>/<year>', methods=['GET'])
def pdf_preview(card_id, year):
    card_folder = os.path.join(UPLOAD_FOLDER, secure_filename(card_id), str(year))
    previews = []
    # Show upload success if PDF exists
    pdf_files = [
        ('py_report_5.pdf', 1),
        ('2_Year_Previous_Report.pdf', 2)
    ]
    import json as _json
    for pdf_name, idx in pdf_files:
        pdf_path = os.path.join(card_folder, pdf_name)
        meta_path = os.path.join(card_folder, f'{pdf_name}.meta.json')
        if os.path.exists(pdf_path):
            # Show upload success message with original filename if available
            original_name = ''
            if os.path.exists(meta_path):
                try:
                    with open(meta_path, 'r', encoding='utf-8') as meta_f:
                        meta = _json.load(meta_f)
                        original_name = meta.get('original', '')
                except Exception:
                    pass
            msg = f'Successfully uploaded: {original_name}' if original_name else 'Upload successful'
            previews.append({'name': pdf_name, 'text': msg})
        else:
            previews.append({'name': '', 'text': ''})
    return jsonify({'previews': previews})

@app.route('/meta/<card_id>/<year>', methods=['GET'])
def get_meta(card_id, year):
    card_folder = os.path.join(UPLOAD_FOLDER, secure_filename(card_id), str(year))
    meta_path = os.path.join(card_folder, 'meta.json')
    if not os.path.exists(meta_path):
        return jsonify({}), 404
    try:
        with open(meta_path, 'r', encoding='utf-8') as f:
            data = json.load(f)
        return jsonify(data)
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/meta/<card_id>/<year>', methods=['POST'])
def save_meta(card_id, year):
    meta_title = request.form.get('meta_title')
    meta_date = request.form.get('meta_date')
    meta_uei = request.form.get('meta_uei') or None  # Make UEI optional
    card_folder = os.path.join(UPLOAD_FOLDER, secure_filename(card_id), str(year))
    if not os.path.exists(card_folder):
        os.makedirs(card_folder)
    meta_path = os.path.join(card_folder, 'meta.json')
    meta_data = {'title': meta_title, 'date': meta_date, 'uei': meta_uei}
    try:
        with open(meta_path, 'w', encoding='utf-8') as f:
            json.dump(meta_data, f)
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'error': f'Failed to save metadata: {str(e)}'}), 500

@app.route('/cards', methods=['GET'])
def get_cards():
    return jsonify({'cards': load_cards()})

@app.route('/cards', methods=['POST'])
def add_card():
    data = request.get_json()
    if not data or 'id' not in data or 'name' not in data or 'date' not in data:
        return jsonify({'error': 'Missing card data'}), 400
    cards = load_cards()
    cards.append({'id': data['id'], 'name': data['name'], 'date': data['date']})
    save_cards(cards)
    return jsonify({'success': True})

@app.route('/sefa_columns/<card_id>', methods=['GET'])
def sefa_columns(card_id):
    card_folder = os.path.join(UPLOAD_FOLDER, secure_filename(card_id))
    df_path = os.path.join(card_folder, 'dataframe_1.pkl')
    if not os.path.exists(df_path):
        return jsonify({'columns': []})
    try:
        df = pd.read_pickle(df_path)
        return jsonify({'columns': list(df.columns)})
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/sefa_select_columns/<card_id>', methods=['POST'])
def sefa_select_columns(card_id):
    data = request.get_json()
    columns = data.get('columns', [])
    card_folder = os.path.join(UPLOAD_FOLDER, secure_filename(card_id))
    df_path = os.path.join(card_folder, 'dataframe_1.pkl')
    if not os.path.exists(df_path):
        return jsonify({'error': 'SEFA file not found'}), 404
    try:
        df = pd.read_pickle(df_path)
        # Use indices to select columns
        try:
            selected_col_names = [df.columns[i] for i in columns]
            df_selected = df[selected_col_names]
        except Exception as e:
            return jsonify({'error': f'Invalid column indices: {columns}'}), 400
        df_selected.to_pickle(df_path)
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/full_df/<card_id>/<year>/<int:slot>', methods=['GET'])
def full_df_html(card_id, year, slot):
    card_folder = os.path.join(UPLOAD_FOLDER, secure_filename(card_id), str(year))
    slot_map = {1: 'SEFA_1.pkl', 2: 'TB_2.pkl', 3: 'PYTB_3.pkl', 4: 'GL_4.pkl'}
    fname = slot_map.get(slot)
    if not fname:
        return jsonify({'error': 'Invalid slot'}), 400
    df_path = os.path.join(card_folder, fname)
    if not os.path.exists(df_path):
        return jsonify({'error': 'File not found'}), 404
    try:
        df = pd.read_pickle(df_path)
        html = df.to_html(index=False)
        return jsonify({'html': html})
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/result_files/<card_id>/<year>', methods=['GET'])
def list_result_files(card_id, year):
    card_folder = os.path.join(UPLOAD_FOLDER, secure_filename(card_id), str(year), 'result')
    if not os.path.exists(card_folder):
        return jsonify({'files': []})
    files = [f for f in os.listdir(card_folder) if f.endswith('.pkl')]
    return jsonify({'files': files})

@app.route('/result_preview/<card_id>/<year>', methods=['GET'])
def preview_result_dataframes(card_id, year):
    card_folder = os.path.join(UPLOAD_FOLDER, secure_filename(card_id), str(year), 'result')
    previews = []
    if not os.path.exists(card_folder):
        return jsonify({'previews': []})
    for fname in os.listdir(card_folder):
        if fname.endswith('.pkl'):
            df_path = os.path.join(card_folder, fname)
            try:
                df = pd.read_pickle(df_path)
                html = df.head(5).to_html(index=False)
                previews.append({'name': fname, 'html': html})
            except Exception as e:
                previews.append({'name': fname, 'html': f'<div style="color:red">Error loading {fname}: {str(e)}</div>'})
    return jsonify({'previews': previews})

if __name__ == '__main__':
    app.run(debug=True) 