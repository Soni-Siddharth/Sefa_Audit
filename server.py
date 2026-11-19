import datetime
from flask import Flask, request, send_from_directory, jsonify, send_file, abort
from werkzeug.utils import secure_filename
import os
import pandas as pd
import json
import PyPDF2
import io
import numpy as np
import pandas as pd
from ui.ui import SEFAProcessor
from openpyxl import load_workbook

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
                # result_folder = os.path.join(card_folder, 'result')
                # if not os.path.exists(result_folder):
                #     os.makedirs(result_folder)
                return jsonify({'success': True})
            else:
                return jsonify({'error': 'Year already exists'}), 400
    return jsonify({'error': 'Card not found'}), 404

def _find_header_row(raw_df, keywords, max_rows=25):
    """Return the 0-based row index most likely to be the table header."""
    best_row, best_score = 0, 0
    for i in range(min(max_rows, len(raw_df))):
        row_vals = raw_df.iloc[i].astype(str).str.lower().tolist()
        row_text = ' '.join(row_vals)
        score = sum(1 for kw in keywords if kw in row_text)
        # Prefer rows that look like headers (many short non-numeric cells)
        non_num = sum(1 for v in row_vals if v.strip() and not v.strip().replace('.','').replace('-','').isnumeric())
        score += non_num * 0.1
        if score > best_score:
            best_score = score
            best_row = i
    return best_row

def _detect_columns_fast(columns, slot):
    """
    Programmatic column mapping without LLM.
    Returns dict of {target_field: best_source_column or None}.
    """
    SEFA_ALIASES = {
        'CFDA':          ['cfda','aln','catalog of federal domestic','assistance number','cfda_number','cfda #','aln #'],
        'FUND_CODE':     ['fund code','fund_code','fund no','fundcode','fund'],
        'EXPENDITURES':  ['expenditure','expend','expense','amount','total award','federal expenditure'],
        'PROGRAM_NAME':  ['program name','program title','program_name','federal program','title','award name'],
        'FEDERAL_PROGRAM':['federal program','pass-through','passthrough','grant name'],
    }
    GL_ALIASES = {
        'GL_CODE':       ['gl code','gl_code','account code','acct code','acct #','account no','gl no','account number'],
        'FUND_CODE':     ['fund code','fund_code','fund no','fund','fundcode'],
        'AMOUNT':        ['amount','net amount','net','balance','total','sum'],
        'GL_DESCRIPTION':['description','desc','gl description','account description','memo','remarks','narrative'],
        'DATE':          ['date','posting date','trans date','period','entry date','journal date'],
        'CREDIT':        ['credit','cr','credits'],
        'DEBIT':         ['debit','dr','debits'],
    }
    aliases = SEFA_ALIASES if slot == 1 else GL_ALIASES
    result = {}
    lower_cols = {c: str(c).lower().strip() for c in columns}
    for target, kws in aliases.items():
        matched = None
        for kw in kws:
            for orig, lc in lower_cols.items():
                if kw in lc or lc in kw:
                    matched = orig
                    break
            if matched:
                break
        result[target] = str(matched) if matched else None
    return result

def _detect_columns_llm(df, slot, file_path=None):
    """LLM-assisted column mapping. Falls back to programmatic on failure."""
    columns = df.columns.tolist()
    sample  = df.head(3).fillna('').astype(str).values.tolist()
    if slot == 1:
        target_cols  = ['CFDA','FUND_CODE','EXPENDITURES','PROGRAM_NAME','FEDERAL_PROGRAM']
        description  = 'SEFA (Schedule of Expenditures of Federal Awards)'
    else:
        target_cols  = ['GL_CODE','FUND_CODE','AMOUNT','GL_DESCRIPTION','DATE','CREDIT','DEBIT']
        description  = 'General Ledger (GL)'
    try:
        from factories.model_factory import ModelFactory
        llm = ModelFactory.get_model('ollama')
        prompt = (
            f"You are an audit data expert analysing a {description} file.\n"
            f"Column names: {columns}\nSample rows (first 3): {sample}\n\n"
            f"Map each required column to the best matching source column "
            f"(null if no match): {target_cols}\n"
            "Also find header_row (0-based index, 0 if first row is header).\n"
            "Return ONLY valid JSON:\n"
            '{"mapping":{"CFDA":"col_or_null",...},"header_row":0,"confidence":"high|medium|low","notes":""}'
        )
        raw = llm.predict_json(prompt) if hasattr(llm, 'predict_json') else llm.predict(prompt)
        clean = raw.strip()
        if '```json' in clean: clean = clean.split('```json',1)[-1].rsplit('```',1)[0].strip()
        elif '```'    in clean: clean = clean.split('```',1)[-1].rsplit('```',1)[0].strip()
        parsed = json.loads(clean)
        # fill any missing keys from fast detection
        fast = _detect_columns_fast(columns, slot)
        for k, v in fast.items():
            if k not in parsed.get('mapping', {}):
                parsed.setdefault('mapping', {})[k] = v
        return parsed
    except Exception:
        fast = _detect_columns_fast(columns, slot)
        return {'mapping': fast, 'header_row': 0, 'confidence': 'medium', 'notes': 'Programmatic detection (LLM unavailable)'}


@app.route('/upload/<card_id>/<year>', methods=['POST'])
def upload_files(card_id, year):
    sefa_processor = SEFAProcessor()
    files = request.files.getlist('files')
    print(f"files: {files}")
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
            file.save(file_path)
            try:
                if idx == 1:
                    # ── SEFA ──────────────────────────────────────────────────
                    # Step 1: scan first 25 rows to find actual header row
                    raw_df = pd.read_excel(file_path, header=None, nrows=25)
                    header_row = _find_header_row(
                        raw_df,
                        ['cfda','aln','program','federal','expenditure','award','assistance']
                    )
                    # Step 2: re-read with the detected header row
                    df = pd.read_excel(file_path, header=header_row)
                    df = df.dropna(axis=1, how='all')
                    # Step 3: detect column mapping
                    col_info = _detect_columns_llm(df, slot=1, file_path=file_path)
                    mapping = col_info.get('mapping', {})
                    # Step 4: apply renaming — source_col → canonical target name
                    rename_map = {v: k for k, v in mapping.items() if v and str(v) in df.columns}
                    if rename_map:
                        df = df.rename(columns=rename_map)
                    # Step 5: save PKL with renamed columns
                    df_path = os.path.join(card_folder, 'SEFA_1.pkl')
                    df.to_pickle(df_path)
                    # Step 6: persist mapping for UI / re-processing
                    with open(os.path.join(card_folder, 'sefa_column_mapping.json'), 'w') as _mf:
                        json.dump({'header_row': header_row, 'mapping': mapping,
                                   'rename_applied': rename_map}, _mf, indent=2)
                    saved_files.append({
                        'slot': idx, 'original': filename,
                        'dataframe': 'SEFA_1.pkl',
                        'header_row': header_row,
                        'mapping': mapping,
                        'confidence': col_info.get('confidence', 'medium'),
                        'notes': col_info.get('notes', ''),
                        'renamed_columns': rename_map,
                    })

                elif idx == 2:
                    # ── Trial Balance ──────────────────────────────────────────
                    processed_tbdf = sefa_processor.process_tb_file(file_path=file_path)
                    if processed_tbdf is None or processed_tbdf.empty:
                        raise ValueError("Trial Balance file processing returned no data.")
                    missing = [c for c in required_columns["tb"] if c not in processed_tbdf.columns]
                    if missing:
                        raise ValueError(f"TB missing required columns: {', '.join(missing)}")
                    tb_df_path = os.path.join(card_folder, 'TB_2.pkl')
                    processed_tbdf.to_pickle(tb_df_path)
                    saved_files.append({'slot': idx, 'original': filename, 'dataframe': 'TB_2.pkl'})

                elif idx == 3:
                    # ── Prior-Year Trial Balance ───────────────────────────────
                    processed_pytbdf = sefa_processor.process_bb_file(file_path=file_path)
                    if processed_pytbdf is None or processed_pytbdf.empty:
                        raise ValueError("PYTB file processing returned no data.")
                    missing = [c for c in required_columns["bb"] if c not in processed_pytbdf.columns]
                    if missing:
                        raise ValueError(f"PYTB missing required columns: {', '.join(missing)}")
                    pytb_df_path = os.path.join(card_folder, 'PYTB_3.pkl')
                    processed_pytbdf.to_pickle(pytb_df_path)
                    saved_files.append({'slot': idx, 'original': filename, 'dataframe': 'PYTB_3.pkl'})

                elif idx == 4:
                    # ── General Ledger ─────────────────────────────────────────
                    # Step 1: scan first 25 rows to find actual header row
                    raw_df = pd.read_excel(file_path, header=None, nrows=25)
                    header_row = _find_header_row(
                        raw_df,
                        ['fund','gl','account','amount','debit','credit','ledger','description','date','code']
                    )
                    # Step 2: re-read with detected header row, force strings for GL
                    df = pd.read_excel(file_path, header=header_row, dtype=str)
                    df = df.dropna(axis=1, how='all').reset_index(drop=True)
                    # Keep a raw copy for manual re-formatting
                    import shutil as _shutil
                    _shutil.copy(file_path, os.path.join(card_folder, 'GL_temp.xlsx'))
                    # Step 3: detect column mapping
                    col_info = _detect_columns_llm(df, slot=4, file_path=file_path)
                    mapping = col_info.get('mapping', {})
                    # Step 4: apply renaming — source_col → canonical target name
                    rename_map = {v: k for k, v in mapping.items() if v and str(v) in df.columns}
                    if rename_map:
                        df = df.rename(columns=rename_map)
                    # Step 5: save PKL with renamed columns
                    gl_df_path = os.path.join(card_folder, 'GL_4.pkl')
                    df.to_pickle(gl_df_path)
                    # Step 6: persist mapping for UI / re-processing
                    with open(os.path.join(card_folder, 'gl_column_mapping.json'), 'w') as _mf:
                        json.dump({'header_row': header_row, 'mapping': mapping,
                                   'rename_applied': rename_map}, _mf, indent=2)
                    saved_files.append({
                        'slot': idx, 'original': filename,
                        'dataframe': 'GL_4.pkl',
                        'header_row': header_row,
                        'mapping': mapping,
                        'confidence': col_info.get('confidence', 'medium'),
                        'notes': col_info.get('notes', ''),
                        'renamed_columns': rename_map,
                    })

                else:
                    return jsonify({'error': f'Invalid slot {idx}'}), 400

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

@app.route('/uploaded_data/<card_id>/<year>/<filename>')
def get_uploaded_file_year(card_id, year, filename):
    folder = os.path.join(UPLOAD_FOLDER, secure_filename(card_id), str(year))
    return send_from_directory(folder, filename)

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
                df = df.fillna("")  # ✅ Replace NaN with blank
                df.columns = ["" if str(col).startswith("Unnamed:") else col for col in df.columns]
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
            # msg = f'Successfully uploaded File: {original_name}' if original_name else 'Upload successful'
            msg = f'<span style="color:green">Successfully uploaded File:</span> <strong>{original_name}</strong>' if original_name else 'Upload successful'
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
    meta_uei = request.form.get('meta_uei') #or None  # Make UEI optional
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

@app.route('/update_card/<card_id>', methods=['POST'])
def update_card(card_id):
    data = request.get_json(force=True) or {}
    all_cards = load_cards()
    for card in all_cards:
        if card['id'] == card_id:
            if data.get('name', '').strip():
                card['name'] = data['name'].strip()
            if 'tenant' in data:
                card['tenant'] = data['tenant'].strip()
            save_cards(all_cards)
            return jsonify({'success': True, 'card': card})
    return jsonify({'error': 'Card not found'}), 404

@app.route('/update_meta_json/<card_id>/<year>', methods=['POST'])
def update_meta_json(card_id, year):
    """JSON alternative to the form-based /meta endpoint."""
    data = request.get_json(force=True) or {}
    card_folder = os.path.join(UPLOAD_FOLDER, secure_filename(card_id), str(year))
    if not os.path.exists(card_folder):
        os.makedirs(card_folder)
    meta_path = os.path.join(card_folder, 'meta.json')
    try:
        existing = {}
        if os.path.exists(meta_path):
            with open(meta_path, 'r', encoding='utf-8') as f:
                existing = json.load(f)
        if 'title' in data:
            existing['title'] = data['title'].strip()
        if 'uei' in data:
            existing['uei'] = data['uei'].strip()
        if 'date' in data:
            existing['date'] = data['date'].strip()
        with open(meta_path, 'w', encoding='utf-8') as f:
            json.dump(existing, f)
        # Also sync title into the card name if requested
        if data.get('sync_card_name') and data.get('title'):
            all_cards = load_cards()
            for card in all_cards:
                if card['id'] == card_id:
                    card['name'] = data['title'].strip()
                    save_cards(all_cards)
                    break
        return jsonify({'success': True, 'meta': existing})
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/cards', methods=['POST'])
def add_card():
    data = request.get_json()
    if not data or 'id' not in data or 'name' not in data or 'date' not in data:
        return jsonify({'error': 'Missing card data'}), 400
    cards = load_cards()
    new_card = {
        'id': data['id'], 
        'name': data['name'], 
        'date': data['date']
    }
    # Add tenant field if provided
    if 'tenant' in data and data['tenant']:
        new_card['tenant'] = data['tenant']
    cards.append(new_card)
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
    # Include both .pkl and .xlsx files
    files = [f for f in os.listdir(card_folder) if f.endswith('.pkl') or f.endswith('.xlsx')]
    return jsonify({'files': files})



@app.route('/result_preview/<card_id>/<year>', methods=['GET'])
def preview_result_dataframes(card_id, year):
    card_folder = os.path.join(UPLOAD_FOLDER, secure_filename(card_id), str(year), 'result')
    previews = []
    if not os.path.exists(card_folder):
        return jsonify({'previews': []})
    for fname in os.listdir(card_folder):
        if fname.endswith('.xlsx'):
            df_path = os.path.join(card_folder, fname)
            try:
                df = pd.read_excel(df_path)
                df = df.fillna("")  # ✅ Replace NaN with blank
                df.columns = ["" if str(col).startswith("Unnamed:") else col for col in df.columns]
                html = df.head(5).to_html(index=False)
                previews.append({'name': fname, 'html': html})
            except Exception as e:
                previews.append({'name': fname, 'html': f'<div style="color:red">Error loading {fname}: {str(e)}</div>'})
    return jsonify({'previews': previews})
 
@app.route('/download_result_excel/<card_id>/<year>/<name>')
def download_result_excel(card_id, year, name):
    # The .pkl file is stored in the result folder
    result_folder = os.path.join(UPLOAD_FOLDER, secure_filename(card_id), str(year), 'result')
    pkl_path = os.path.join(result_folder, name)
    if not os.path.exists(pkl_path):
        return abort(404)
    # Load DataFrame and send as Excel
    df = pd.read_pickle(pkl_path)
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine='xlsxwriter') as writer:
        df.to_excel(writer, index=False)
    output.seek(0)
    return send_file(
        output,
        as_attachment=True,
        download_name=name.replace('.pkl', '') + '.xlsx',
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )

@app.route('/result_excel/<card_id>/<year>/<name>')
def get_result_excel(card_id, year, name):
    # name should be like 'SEFA_ANALYSIS.xlsx' or 'MAJOR_PROGRAMS.xlsx'
    result_folder = os.path.join(UPLOAD_FOLDER, secure_filename(card_id), str(year), 'result')
    xlsx_path = os.path.join(result_folder, name)
    print(f"xlsx_path: {xlsx_path}")
    if not os.path.exists(xlsx_path):
        return abort(404)
    return send_file(
        xlsx_path,
        as_attachment=True,
        download_name=name,
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )

@app.route('/delete_card/<card_id>', methods=['DELETE'])
def delete_card(card_id):
    cards = load_cards()
    cards = [card for card in cards if card['id'] != card_id]
    save_cards(cards)
   
    # Delete card's uploaded data
    card_folder = os.path.join(UPLOAD_FOLDER, secure_filename(card_id))
    if os.path.exists(card_folder):
        import shutil
        shutil.rmtree(card_folder)
       
    return jsonify({'success': True})
@app.route('/delete_year/<card_id>/<year>', methods=['DELETE'])
def delete_year(card_id, year):
    cards = load_cards()
    updated = False
    for card in cards:
        if card['id'] == card_id and 'years' in card:
            if year in card['years']:
                card['years'].remove(year)
                updated = True
                break
    if updated:
        save_cards(cards)
        # Delete year folder
        year_folder = os.path.join(UPLOAD_FOLDER, secure_filename(card_id), str(year))
        import shutil
        if os.path.exists(year_folder):
            shutil.rmtree(year_folder)
        return jsonify({'success': True})
    return jsonify({'error': 'Card or year not found'}), 404


@app.route('/apply_mapping/<card_id>/<year>/<int:slot>', methods=['POST'])
def apply_mapping(card_id, year, slot):
    """
    Re-apply a column mapping to an already-saved PKL file.
    Body: {"mapping": {"CFDA": "source_col_name", ...}}
    Re-reads the original temp file (GL_temp.xlsx / SEFA_1.pkl pre-rename),
    renames columns, and overwrites the PKL.
    """
    data = request.get_json(force=True) or {}
    mapping = data.get('mapping', {})
    header_row = data.get('header_row')
    if not mapping:
        return jsonify({'error': 'No mapping provided'}), 400

    card_folder = os.path.join(UPLOAD_FOLDER, secure_filename(card_id), str(year))
    pkl_name = 'SEFA_1.pkl' if slot == 1 else 'GL_4.pkl'
    mapping_file = 'sefa_column_mapping.json' if slot == 1 else 'gl_column_mapping.json'
    pkl_path = os.path.join(card_folder, pkl_name)

    if not os.path.exists(pkl_path):
        return jsonify({'error': f'{pkl_name} not found'}), 404

    try:
        df = pd.read_pickle(pkl_path)

        # If columns are placeholder "Unnamed" names and the AI detector found
        # the real header buried in the data, promote that row to be the header.
        # (header_row is an index into [columns] + df.head(...) — so the data
        # row it refers to is at df.iloc[header_row - 1].)
        unnamed_count = sum(1 for c in df.columns if str(c).lower().startswith('unnamed'))
        if unnamed_count >= max(1, len(df.columns) // 2) and header_row is not None:
            try:
                hr = int(header_row) - 1
            except (TypeError, ValueError):
                hr = -1
            if 0 <= hr < len(df):
                new_header = df.iloc[hr]
                df = df.iloc[hr + 1:].reset_index(drop=True)
                df.columns = [str(c).strip() for c in new_header]

        # Reverse any previously applied rename first (undo → re-apply)
        map_path = os.path.join(card_folder, mapping_file)
        if os.path.exists(map_path):
            with open(map_path, 'r') as f:
                prev = json.load(f)
            prev_applied = prev.get('rename_applied', {})
            # Undo: swap keys and values
            undo_map = {v: k for k, v in prev_applied.items() if v in df.columns}
            if undo_map:
                df = df.rename(columns=undo_map)

        # Apply new mapping
        rename_map = {v: k for k, v in mapping.items() if v and str(v) in df.columns}
        if rename_map:
            df = df.rename(columns=rename_map)
        df.to_pickle(pkl_path)

        # Persist updated mapping
        with open(map_path, 'w') as f:
            json.dump({'mapping': mapping, 'rename_applied': rename_map}, f, indent=2)

        return jsonify({'success': True, 'renamed': rename_map, 'columns': df.columns.tolist()})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/format_gl/<card_id>/<year>', methods=['POST'])
def format_gl(card_id, year):
    """
    Fast GL formatting: convert temp Excel to Parquet, 
    then set header row and rename selected columns from Parquet data.
    """
    import pandas as pd
    import os
    from werkzeug.utils import secure_filename

    data = request.get_json()
    required = ['header_row_idx', 'gl_code_idx', 'amount_idx', 'doc_description_idx', 'fund_code_idx']
    if any(data.get(k) is None for k in required):
        return jsonify({'error': 'Missing required parameters'}), 400

    try:
        header_row_idx = int(data['header_row_idx'])
        print(f"header_row_idx: {header_row_idx}")
        gl_code_idx = int(data['gl_code_idx'])
        print(f"gl_code_idx: {gl_code_idx}")
        amount_idx = int(data['amount_idx'])
        print(f"amount_idx: {amount_idx}")
        doc_description_idx = int(data['doc_description_idx'])
        print(f"doc_description_idx: {doc_description_idx}")
        fund_code_idx = int(data.get('fund_code_idx'))
        print(f"fund_code_idx: {fund_code_idx}")
    except (ValueError, TypeError):
        return jsonify({'error': 'All index parameters must be integers'}), 400

    card_folder = os.path.join(UPLOAD_FOLDER, secure_filename(card_id), str(year))
    temp_excel_path = os.path.join(card_folder, 'GL_temp.xlsx')
    temp_parquet_path = os.path.join(card_folder, 'GL_temp.parquet')
    print(f"Reading from Excel path = {temp_excel_path}")

    if not os.path.exists(temp_excel_path):
        return jsonify({'error': 'Temporary GL file (GL_temp.xlsx) not found'}), 404

    try:
        # 1. Read Excel, forcing all data to be strings and skipping rows before header
        df_excel = pd.read_excel(
            temp_excel_path, 
            header=header_row_idx, 
            engine='openpyxl', 
            dtype=str,  # Force all data to strings
        )
        df_excel.to_csv('debug_gl_excel_raw.csv', index=False)

        df_csv = pd.read_csv('debug_gl_excel_raw.csv', dtype=str)

        # Debug: Save the first 20 rows to CSV for inspection
        # df_excel.head(20).to_csv('debug_gl_excel.csv', index=False)

        # 2. Apply formatting logic
        header = df_csv.columns.tolist()
        print(f"header: {header}")

        # Check if indices are valid before assigning
        if not all(idx < len(header) for idx in [gl_code_idx, amount_idx, doc_description_idx, fund_code_idx]):
            return jsonify({'error': 'One or more column indices are out of bounds for the detected header'}), 400

        header[gl_code_idx] = "GL_CODE"
        header[amount_idx] = "AMOUNT"
        header[doc_description_idx] = "GL_DESCRIPTION"
        header[fund_code_idx] = "FUND_CODE"

        df_csv.columns = header
        df_csv = df_csv.dropna(axis=1, how='all').reset_index(drop=True)
        header = df_csv.columns.tolist()
        print(f"updated header: {header}")
        
        # 3. Convert and save data to a temporary Parquet file
        df_csv.to_parquet(temp_parquet_path, index=False, engine='pyarrow')
        print(f"Converted to temp Parquet: {temp_parquet_path}")

        # 4. Save to pickle
        gl_path_pkl = os.path.join(card_folder, 'GL_4.pkl')
        df_csv.to_pickle(gl_path_pkl)
        df_csv.to_csv(rf'{card_folder}/debug_gl_final.csv', index=False)
        print(f"Saved to pickle: {gl_path_pkl}")

        # 5. Clean up BOTH temp files
        os.remove(temp_excel_path)
        os.remove(temp_parquet_path)
        
        return jsonify({'success': True, 'saved_as': 'GL_formatted.parquet'})

    except Exception as e:
        # Clean up temp parquet file if it was created before the error
        if os.path.exists(temp_parquet_path) and os.path.isfile(temp_parquet_path):
            os.remove(temp_parquet_path)
            
        print(f"Error in format_gl: {str(e)}")
        return jsonify({'error': f'Failed to format GL file: {str(e)}'}), 500

@app.route('/upload_gl_initial/<card_id>/<year>', methods=['POST'])
def upload_gl_initial(card_id, year):
    """Upload GL file and return first 100 rows EXACTLY as seen in Excel"""
    from openpyxl import load_workbook
    import pandas as pd
    import numpy as np
    import os
    from werkzeug.utils import secure_filename

    file = request.files.get('file')
    if not file or not file.filename:
        return jsonify({'error': 'No file provided'}), 400

    card_folder = os.path.join(UPLOAD_FOLDER, secure_filename(card_id), str(year))
    os.makedirs(card_folder, exist_ok=True)
    temp_path = os.path.join(card_folder, 'GL_temp.xlsx')
    file.save(temp_path)
    print(f"Saved temporary GL file at: {temp_path}")

    try:
        wb = load_workbook(temp_path, read_only=True, data_only=True)
        ws = wb.active

        max_row = min(ws.max_row, 100)
        max_col = ws.max_column

        all_data = []
        for row in ws.iter_rows(min_row=1, max_row=max_row, max_col=max_col):
            all_data.append([cell.value for cell in row])

        df_preview = pd.DataFrame(all_data).replace({np.nan: None})

        return jsonify({
            'success': True,
            'rows': df_preview.values.tolist(),
            'total_rows': None
        })

    except Exception as e:
        return jsonify({'error': f'Failed to read file: {str(e)}'}), 500




@app.route('/cash_receipt_pending/<card_id>/<year>', methods=['GET'])
def get_cash_receipt_pending(card_id, year):
    """Return pending cash receipt entries awaiting user approval."""
    result_folder = os.path.join(UPLOAD_FOLDER, secure_filename(card_id), str(year), 'result')
    pending_path = os.path.join(result_folder, 'cash_receipt_pending.json')
    if not os.path.exists(pending_path):
        return jsonify({'exists': False, 'entries': [], 'finalized': False})
    try:
        with open(pending_path, 'r') as f:
            data = json.load(f)
        return jsonify({'exists': True, 'entries': data.get('entries', []), 'finalized': data.get('finalized', False)})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/cash_receipt_approve/<card_id>/<year>', methods=['POST'])
def submit_cash_receipt_approval(card_id, year):
    """
    Accept per-entry auditor decisions for cash receipt rows.

    Body JSON:
      {
        "entries": [
          {"id": 0, "status": "approved"|"edited"|"rejected", "edited_amount": 1234.56},
          …
        ]
      }

    Approved/edited entries are saved immediately.
    Rejected entries trigger a per-fund LLM re-run; any newly relevant rows from that
    re-run are appended to the approved set.
    """
    result_folder = os.path.join(UPLOAD_FOLDER, secure_filename(card_id), str(year), 'result')
    pending_path = os.path.join(result_folder, 'cash_receipt_pending.json')
    if not os.path.exists(pending_path):
        return jsonify({'error': 'No pending cash receipt data found.'}), 404
    try:
        with open(pending_path, 'r') as f:
            pending_data = json.load(f)
    except Exception as e:
        return jsonify({'error': f'Failed to read pending file: {str(e)}'}), 500

    body = request.get_json(force=True) or {}
    decisions = {int(d['id']): d for d in body.get('entries', [])}

    # Apply decisions to pending entries
    for entry in pending_data['entries']:
        decision = decisions.get(entry['id'])
        if decision:
            entry['status'] = decision.get('status', entry['status'])
            if decision.get('edited_amount') is not None:
                entry['edited_amount'] = decision['edited_amount']

    all_resolved = all(e['status'] != 'pending' for e in pending_data['entries'])
    pending_data['finalized'] = all_resolved

    with open(pending_path, 'w') as f:
        json.dump(pending_data, f, indent=2)

    if not all_resolved:
        remaining = sum(1 for e in pending_data['entries'] if e['status'] == 'pending')
        return jsonify({'success': True, 'finalized': False, 'remaining_pending': remaining})

    # ------------------------------------------------------------------ #
    # Separate approved/edited vs rejected entries                        #
    # ------------------------------------------------------------------ #
    approved_entries = [e for e in pending_data['entries'] if e['status'] in ('approved', 'edited')]
    rejected_entries = [e for e in pending_data['entries'] if e['status'] == 'rejected']

    # ------------------------------------------------------------------ #
    # Re-run LLM for every fund that has at least one rejected entry,    #
    # deduplicating re-run output against already-approved entries.      #
    # ------------------------------------------------------------------ #
    rerun_entries = []
    if rejected_entries:
        try:
            from app import (
                process_fund, extract_json_from_response, initialize_llm,
                load_cash_receipts_keywords,
            )
            import re as _re

            card_folder = os.path.join(UPLOAD_FOLDER, secure_filename(card_id), str(year))
            gl_df   = pd.read_pickle(os.path.join(card_folder, 'GL_4.pkl'))
            tb_df   = pd.read_pickle(os.path.join(card_folder, 'TB_2.pkl'))
            sefa_df = pd.read_pickle(os.path.join(card_folder, 'SEFA_1.pkl'))

            cash_receipt_keywords = load_cash_receipts_keywords()

            # Rebuild the keyword-filtered GL (same logic as the main pipeline)
            if cash_receipt_keywords and 'GL_DESCRIPTION' in gl_df.columns:
                clean_kw = [rf'\b{_re.escape(k.strip())}\b' for k in cash_receipt_keywords if k.strip()]
                if clean_kw:
                    mask = gl_df['GL_DESCRIPTION'].astype(str).str.contains(
                        '|'.join(clean_kw), case=False, na=False, regex=True
                    )
                    filtered_gl = gl_df[mask].drop_duplicates()
                else:
                    filtered_gl = gl_df.copy()
            else:
                filtered_gl = gl_df.copy()

            unique_gl_codes = (
                tb_df['GL_CODE'].unique().tolist() if 'GL_CODE' in tb_df.columns else []
            )
            llm = initialize_llm(model_type="gemini")

            # Build dedup key set from already-approved entries so re-run rows
            # from mixed funds (some approved, some rejected) are not duplicated.
            def _row_key(e):
                return (
                    str(e.get('CFDA', '')).strip(),
                    str(e.get('FUND_CODE', '')).strip(),
                    str(e.get('Amount', '')).strip(),
                    str(e.get('GL_DESCRIPTION', '')).strip(),
                )
            approved_keys = {_row_key(e) for e in approved_entries}

            # Only re-run each fund once
            funds_to_rerun = list({str(e.get('FUND_CODE', '')) for e in rejected_entries if e.get('FUND_CODE')})
            print(f"[REST Approval] Re-running LLM for funds: {funds_to_rerun}")

            for fund in funds_to_rerun:
                try:
                    responses = process_fund(
                        fund, "gemini", unique_gl_codes,
                        sefa_df, tb_df, filtered_gl,
                        llm=llm, cash_receipt_keywords=cash_receipt_keywords,
                    )
                    for response in responses:
                        for obj in extract_json_from_response(response):
                            if obj.get("Relevant", False):
                                entry = {
                                    'CFDA': str(obj.get('CFDA', '')),
                                    'FUND_CODE': str(fund),
                                    'Amount': float(obj.get('Amount', 0) or 0),
                                    'GL_DESCRIPTION': str(obj.get('GL_DESCRIPTION', '')),
                                    'Date': str(obj.get('Date', '')),
                                }
                                # Skip rows already captured in approved_entries
                                if _row_key(entry) not in approved_keys:
                                    rerun_entries.append(entry)
                except Exception as fund_err:
                    print(f"[REST Approval] Re-run failed for fund {fund}: {fund_err}")

            print(f"[REST Approval] Re-run produced {len(rerun_entries)} new (deduplicated) rows.")
        except Exception as rerun_err:
            print(f"[REST Approval] LLM re-run error: {rerun_err}")

    # ------------------------------------------------------------------ #
    # Build final approved CSV: original approved/edited + re-run rows   #
    # ------------------------------------------------------------------ #
    rows = []
    for e in approved_entries:
        amount = e['edited_amount'] if (e['status'] == 'edited' and e.get('edited_amount') is not None) else e['Amount']
        rows.append({
            'CFDA': e['CFDA'],
            'FUND_CODE': e['FUND_CODE'],
            'Amount': float(amount),
            'GL_DESCRIPTION': e.get('GL_DESCRIPTION', ''),
            'Date': e.get('Date', ''),
        })
    rows.extend(rerun_entries)

    if rows:
        approved_df = pd.DataFrame(rows)
        approved_csv = os.path.join(result_folder, 'cash_receipt_approved.csv')
        approved_df.to_csv(approved_csv, index=False)
        print(f"[Approval] Saved {len(approved_df)} total approved rows → {approved_csv}")

    # ADD AFTER:
    import logging as _logging
    _logging.getLogger("sefa_server").info("=== PIPELINE DONE ===")

    return jsonify({
        'success': True,
        'finalized': True,
        'approved_count': len(approved_entries),
        'rejected_count': len(rejected_entries),
        'rerun_kept_count': len(rerun_entries),
    })


@app.route('/cash_memory/<card_id>/<year>', methods=['GET'])
def get_cash_memory(card_id, year):
    """Return the full LLM memory (user-confirmed examples) for this client/year."""
    card_folder = os.path.join(UPLOAD_FOLDER, secure_filename(card_id), str(year))
    memory_path = os.path.join(card_folder, 'llm_memory.json')
    if not os.path.exists(memory_path):
        return jsonify({"examples": [], "count": 0})
    try:
        with open(memory_path, 'r') as f:
            data = json.load(f)
        examples = data.get('examples', [])
        return jsonify({"examples": examples, "count": len(examples)})
    except Exception as e:
        return jsonify({'error': f'Failed to read memory: {str(e)}'}), 500


@app.route('/cash_memory/<card_id>/<year>', methods=['POST'])
def update_cash_memory(card_id, year):
    """
    Add new user-confirmed entries to the LLM memory.

    Expected JSON body:
    {
      "entries": [
        { "GL_DESCRIPTION": "...", "FUND_CODE": "...", "GL_CODE": "...",
          "AMOUNT": "...", "Date": "..." },
        ...
      ]
    }
    Returns: { "added": N, "total": M }
    """
    card_folder = os.path.join(UPLOAD_FOLDER, secure_filename(card_id), str(year))
    if not os.path.exists(card_folder):
        return jsonify({'error': 'Card/year folder not found.'}), 404

    memory_path = os.path.join(card_folder, 'llm_memory.json')
    memory = {"examples": []}
    if os.path.exists(memory_path):
        try:
            with open(memory_path, 'r') as f:
                memory = json.load(f)
        except Exception:
            memory = {"examples": []}

    body        = request.get_json(force=True) or {}
    new_entries = body.get('entries', [])

    existing_keys = {
        (ex.get('FUND_CODE', ''), ex.get('GL_DESCRIPTION', '').strip().lower())
        for ex in memory['examples']
    }

    added = 0
    for entry in new_entries:
        fund = str(entry.get('FUND_CODE', '')).strip()
        desc = str(entry.get('GL_DESCRIPTION', '')).strip()
        key  = (fund, desc.lower())
        if key not in existing_keys:
            memory['examples'].append({
                'FUND_CODE':      fund,
                'GL_CODE':        str(entry.get('GL_CODE', '')).strip(),
                'GL_DESCRIPTION': desc,
                'AMOUNT':         str(entry.get('AMOUNT', '')),
                'Date':           str(entry.get('Date', '')),
                'added_at':       datetime.datetime.utcnow().isoformat(),
                'source':         entry.get('source', 'user_manual_add'),
            })
            existing_keys.add(key)
            added += 1

    try:
        with open(memory_path, 'w') as f:
            json.dump(memory, f, indent=2)
    except Exception as e:
        return jsonify({'error': f'Failed to write memory: {str(e)}'}), 500

    return jsonify({'added': added, 'total': len(memory['examples'])})


@app.route('/cash_memory/<card_id>/<year>/delete', methods=['POST'])
def delete_cash_memory_entry(card_id, year):
    """Remove a single memory entry by index. Body: { "index": N }"""
    card_folder = os.path.join(UPLOAD_FOLDER, secure_filename(card_id), str(year))
    memory_path = os.path.join(card_folder, 'llm_memory.json')
    if not os.path.exists(memory_path):
        return jsonify({'error': 'Memory file not found.'}), 404
    body = request.get_json(force=True) or {}
    idx  = body.get('index')
    if idx is None:
        return jsonify({'error': 'Missing index'}), 400
    try:
        with open(memory_path, 'r') as f:
            memory = json.load(f)
        examples = memory.get('examples', [])
        if not (0 <= int(idx) < len(examples)):
            return jsonify({'error': 'Index out of range'}), 400
        removed = examples.pop(int(idx))
        memory['examples'] = examples
        with open(memory_path, 'w') as f:
            json.dump(memory, f, indent=2)
        return jsonify({'removed': removed, 'total': len(examples)})
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/status/<card_id>/<year>', methods=['GET'])
def get_status(card_id, year):
    card_folder = os.path.join(
        UPLOAD_FOLDER, secure_filename(card_id), str(year)
    )
    status_path = os.path.join(card_folder, 'status.json')
 
    if not os.path.exists(status_path):
        return jsonify({'exists': False})
 
    try:
        with open(status_path, 'r', encoding='utf-8') as f:
            status_data = json.load(f)
        return jsonify({'exists': True, 'status': status_data})
    except Exception as e:
        return jsonify({'exists': True, 'error': str(e)}), 500


# ══════════════════════════════════════════════════════════════════════════════
# Agent Harness endpoints
# ══════════════════════════════════════════════════════════════════════════════

# Friendly labels for status.json, matching the "Step-N: <Name>" style used by
# the legacy /process pipeline so the existing status modal renders correctly.
HARNESS_STEP_LABELS = {
    'load_documents':   'Step-1: Load Documents',
    'extract_tables':   'Step-2: Extract Tables',
    'validate_totals':  'Step-3: Validate Totals',
    'query_erp':        'Step-4: Query ERP',
    'compare_values':   'Step-5: Compare Values',
    'generate_report':  'Step-6: Generate Report',
    'query_previous_results': 'Step-Q: Query Previous Results',
    'assess_major_programs': 'Step-R: Risk & Major Programs',
    'save_audit_trail': 'Step-7: Save Audit Trail',
    'return_result':    'Step-8: Return Result',
}


def _write_harness_status(card_folder, state):
    """Persist the harness's per-step progress to status.json so the UI's
    /status polling (status modal) reflects the AI Agent pipeline too."""
    status_path = os.path.join(card_folder, 'status.json')
    status = {
        HARNESS_STEP_LABELS.get(name, name): rec.status.title()
        for name, rec in state.steps.items()
    }
    try:
        with open(status_path, 'w', encoding='utf-8') as f:
            json.dump(status, f, indent=4)
    except Exception:
        pass


@app.route('/run_agent/<card_id>/<year>', methods=['POST'])
def run_agent(card_id, year):
    """
    Trigger the full 8-step SEFAHarness pipeline for the given client + year.

    Loads dataframes from the existing .pkl files in uploaded_data/<card_id>/<year>/,
    runs all steps (using Ollama LLM), and saves the result + audit trail back to
    the result/ sub-folder.

    Returns immediately with {"started": true} while the pipeline runs in a
    background thread.  Poll GET /status/<card_id>/<year> for progress.
    """
    import threading
    from werkzeug.utils import secure_filename as _sf

    card_folder = os.path.join(UPLOAD_FOLDER, _sf(card_id), str(year))
    if not os.path.exists(card_folder):
        return jsonify({'error': 'Card / year folder not found'}), 404

    # Read optional body params
    body = request.get_json(force=True) or {}
    compliance_year = body.get('compliance_year', year)

    # Load meta.json for auditee name + UEI
    meta_path_file = os.path.join(card_folder, 'meta.json')
    auditee_name, auditee_uei = '', ''
    if os.path.exists(meta_path_file):
        try:
            with open(meta_path_file, 'r', encoding='utf-8') as f:
                meta = json.load(f)
            auditee_name = meta.get('title', '')
            auditee_uei  = meta.get('uei', '') or ''
        except Exception:
            pass

    def _run():
        try:
            # ── Load pickled DataFrames ────────────────────────────────────────
            def _pkl(name):
                p = os.path.join(card_folder, name)
                return pd.read_pickle(p) if os.path.exists(p) else None

            sefa_df = _pkl('SEFA_1.pkl')
            tb_df   = _pkl('TB_2.pkl')
            bb_df   = _pkl('PYTB_3.pkl')
            gl_df   = _pkl('GL_4.pkl')

            report1 = os.path.join(card_folder, 'py_report_5.pdf')
            report2 = os.path.join(card_folder, '2_Year_Previous_Report.pdf')

            # ── Initialise harness ────────────────────────────────────────────
            root = os.path.dirname(os.path.abspath(__file__))
            from agent_harness.harness import SEFAHarness
            from agent_harness.state import AuditAgentState, PIPELINE_STEPS  # noqa: F401

            harness = SEFAHarness(root=root)
            harness._init_llm()

            state = AuditAgentState(
                card_id        = card_id,
                year           = str(year),
                auditee_name   = auditee_name,
                auditee_uei    = auditee_uei,
                compliance_year= str(compliance_year),
                meta_path      = card_folder,
                output_dir     = os.path.join(card_folder, 'result'),
            )
            from agent_harness.harness import PIPELINE_STEPS
            state.init_steps(PIPELINE_STEPS)

            # Inject pre-loaded DataFrames so load_documents / extract_tables
            # don't need to re-discover the files.
            state.sefa_df       = sefa_df
            state.tb_df         = tb_df
            state.bb_df         = bb_df
            state.gl_df         = gl_df
            state.report1_path  = report1 if os.path.exists(report1) else ''
            state.report2_path  = report2 if os.path.exists(report2) else ''
            state.raw_files     = {}  # skip file discovery

            # Mark load_documents + extract_tables as completed (data already loaded)
            state.record('load_documents').complete('Pre-loaded from server pkl files')
            state.record('extract_tables').complete(
                f'SEFA={len(sefa_df) if sefa_df is not None else 0}, '
                f'TB={len(tb_df) if tb_df is not None else 0}, '
                f'GL={len(gl_df) if gl_df is not None else 0}'
            )
            _write_harness_status(card_folder, state)

            step_fns = {
                'validate_totals':  harness.step_validate_totals,
                'query_erp':        harness.step_query_erp,
                'compare_values':   harness.step_compare_values,
                'generate_report':  harness.step_generate_report,
                'save_audit_trail': harness.step_save_audit_trail,
                'return_result':    harness.step_return_result,
            }

            for step_name, fn in step_fns.items():
                try:
                    result = fn(state)
                    if step_name == 'return_result' and result:
                        state.final_result = result
                except Exception as exc:
                    import logging as _log
                    _log.getLogger('sefa_harness').error(
                        '[run_agent] Step %s failed: %s', step_name, exc
                    )
                    _write_harness_status(card_folder, state)
                    try:
                        harness.step_save_audit_trail(state)
                    except Exception:
                        pass
                    break
                _write_harness_status(card_folder, state)

            harness._save_memory(state)

            # Copy result Excel to result/ folder with standard names
            result_dir = os.path.join(card_folder, 'result')
            os.makedirs(result_dir, exist_ok=True)
            if state.excel_buffer:
                dest = os.path.join(result_dir, 'SEFA_ANALYSIS.xlsx')
                with open(dest, 'wb') as f:
                    f.write(state.excel_buffer.getvalue())

        except Exception as top_err:
            import logging as _log
            _log.getLogger('sefa_harness').error('[run_agent] Top-level error: %s', top_err)

    threading.Thread(target=_run, daemon=True).start()
    return jsonify({'started': True, 'card_id': card_id, 'year': year})


@app.route('/agent_run_query/<card_id>/<year>', methods=['POST'])
def agent_run_query(card_id, year):
    """
    Use the LLM planner to decide which harness tools/skills (a subset of the
    8-step pipeline, plus the read-only 'query_previous_results' skill) best
    serve a free-text user query, then execute that plan in a background
    thread.

    Body: {"query": "<free text>"}

    Returns immediately with {"started": true}. Poll GET /status/<card_id>/<year>
    for step progress (same status.json as /run_agent), and
    GET /agent_query_result/<card_id>/<year> for the plan + answer once finished.
    """
    import threading
    from werkzeug.utils import secure_filename as _sf

    card_folder = os.path.join(UPLOAD_FOLDER, _sf(card_id), str(year))
    if not os.path.exists(card_folder):
        return jsonify({'error': 'Card / year folder not found'}), 404

    body = request.get_json(force=True) or {}
    query = (body.get('query') or '').strip()
    if not query:
        return jsonify({'error': 'No query provided'}), 400

    meta_path_file = os.path.join(card_folder, 'meta.json')
    auditee_name, auditee_uei = '', ''
    if os.path.exists(meta_path_file):
        try:
            with open(meta_path_file, 'r', encoding='utf-8') as f:
                meta = json.load(f)
            auditee_name = meta.get('title', '')
            auditee_uei  = meta.get('uei', '') or ''
        except Exception:
            pass

    def _run():
        try:
            def _pkl(name):
                p = os.path.join(card_folder, name)
                return pd.read_pickle(p) if os.path.exists(p) else None

            sefa_df = _pkl('SEFA_1.pkl')
            tb_df   = _pkl('TB_2.pkl')
            bb_df   = _pkl('PYTB_3.pkl')
            gl_df   = _pkl('GL_4.pkl')

            report1 = os.path.join(card_folder, 'py_report_5.pdf')
            report2 = os.path.join(card_folder, '2_Year_Previous_Report.pdf')

            root = os.path.dirname(os.path.abspath(__file__))
            from agent_harness.harness import SEFAHarness
            from agent_harness.state import AuditAgentState
            from agent_harness.tools import STEP_ORDER

            harness = SEFAHarness(root=root)
            harness._init_llm()

            state = AuditAgentState(
                card_id        = card_id,
                year           = str(year),
                auditee_name   = auditee_name,
                auditee_uei    = auditee_uei,
                compliance_year= str(year),
                meta_path      = card_folder,
                output_dir     = os.path.join(card_folder, 'result'),
            )
            state.init_steps(STEP_ORDER)

            # Inject pre-loaded DataFrames so load_documents / extract_tables
            # don't need to re-discover the files (mirrors /run_agent).
            state.sefa_df       = sefa_df
            state.tb_df         = tb_df
            state.bb_df         = bb_df
            state.gl_df         = gl_df
            state.report1_path  = report1 if os.path.exists(report1) else ''
            state.report2_path  = report2 if os.path.exists(report2) else ''
            state.raw_files     = {}

            state.record('load_documents').complete('Pre-loaded from server pkl files')
            state.record('extract_tables').complete(
                f'SEFA={len(sefa_df) if sefa_df is not None else 0}, '
                f'TB={len(tb_df) if tb_df is not None else 0}, '
                f'GL={len(gl_df) if gl_df is not None else 0}'
            )
            _write_harness_status(card_folder, state)

            result = harness.plan_and_run(
                state, query,
                progress_cb=lambda s: _write_harness_status(card_folder, s),
            )

            # Copy result Excel to result/ folder if generate_report ran
            if state.excel_buffer:
                result_dir = os.path.join(card_folder, 'result')
                os.makedirs(result_dir, exist_ok=True)
                dest = os.path.join(result_dir, 'SEFA_ANALYSIS.xlsx')
                with open(dest, 'wb') as f:
                    f.write(state.excel_buffer.getvalue())

            # Persist plan + answer for the frontend to poll
            query_result_path = os.path.join(card_folder, 'agent_query_result.json')
            with open(query_result_path, 'w', encoding='utf-8') as f:
                json.dump({
                    'query': query,
                    'plan': result.get('plan'),
                    'executed_tools': result.get('executed_tools'),
                    'query_answer': result.get('llm_analysis', {}).get('query_answer'),
                    'risk_level': result.get('risk_level'),
                    'validation_passed': result.get('validation_passed'),
                    'validation_issues': result.get('validation_issues'),
                    'report_path': result.get('report_path'),
                }, f, indent=2, default=str)

        except Exception as top_err:
            import logging as _log
            _log.getLogger('sefa_harness').error('[agent_run_query] Top-level error: %s', top_err)

    threading.Thread(target=_run, daemon=True).start()
    return jsonify({'started': True, 'card_id': card_id, 'year': year, 'query': query})


@app.route('/agent_query_result/<card_id>/<year>', methods=['GET'])
def agent_query_result(card_id, year):
    """Fetch the plan + answer saved by /agent_run_query once it finishes."""
    from werkzeug.utils import secure_filename as _sf
    card_folder = os.path.join(UPLOAD_FOLDER, _sf(card_id), str(year))
    path = os.path.join(card_folder, 'agent_query_result.json')
    if not os.path.exists(path):
        return jsonify({'exists': False})
    with open(path, 'r', encoding='utf-8') as f:
        data = json.load(f)
    return jsonify({'exists': True, **data})


@app.route('/agent_detect_headers/<card_id>/<year>/<int:slot>', methods=['POST'])
def agent_detect_headers(card_id, year, slot):
    """
    Use the Ollama LLM to auto-detect the correct column mapping for SEFA (slot=1)
    or GL (slot=4) files, given the raw column names + a sample row.

    Slot 1 → SEFA  (detects: CFDA/ALN, FUND_CODE, EXPENDITURES, PROGRAM_NAME)
    Slot 4 → GL    (detects: GL_CODE, FUND_CODE, AMOUNT, GL_DESCRIPTION, DATE)

    Returns JSON: {"mapping": {"target_col": "source_col", ...}, "header_row": int}
    """
    from werkzeug.utils import secure_filename as _sf
    card_folder = os.path.join(UPLOAD_FOLDER, _sf(card_id), str(year))

    slot_map = {1: 'SEFA_1.pkl', 4: 'GL_temp.xlsx'}
    if slot not in slot_map:
        return jsonify({'error': 'Slot must be 1 (SEFA) or 4 (GL)'}), 400

    file_name = slot_map[slot]
    file_path = os.path.join(card_folder, file_name)
    if not os.path.exists(file_path):
        return jsonify({'error': f'{file_name} not found in {card_folder}'}), 404

    try:
        if file_name.endswith('.pkl'):
            df = pd.read_pickle(file_path)
        else:
            df = pd.read_excel(file_path, nrows=15)

        columns = df.columns.tolist()
        sample  = df.head(5).fillna('').astype(str).values.tolist()

        if slot == 1:
            target_cols = ['CFDA', 'FUND_CODE', 'EXPENDITURES', 'PROGRAM_NAME', 'FEDERAL_PROGRAM']
            description = 'SEFA (Schedule of Expenditures of Federal Awards)'
        else:
            target_cols = ['GL_CODE', 'FUND_CODE', 'AMOUNT', 'GL_DESCRIPTION', 'DATE', 'CREDIT', 'DEBIT']
            description = 'General Ledger (GL)'

        from factories.model_factory import ModelFactory
        llm = ModelFactory.get_model('ollama')

        # If pandas couldn't find a real header row, the columns are placeholders
        # like "Unnamed: 0" and the actual header text is buried inside the data.
        # In that case give the LLM the raw grid so it can locate the header row
        # itself and map target columns against the values found there.
        unnamed_count = sum(1 for c in columns if str(c).lower().startswith('unnamed'))
        use_raw_grid = unnamed_count >= max(1, len(columns) // 2)

        if use_raw_grid:
            raw_rows = [columns] + df.head(15).fillna('').astype(str).values.tolist()
            prompt = (
                f"You are an audit data expert analysing a {description} file.\n"
                f"Pandas could not find a usable header row, so the columns shown below are "
                f"placeholder names. Here are the first {len(raw_rows)} raw rows of the file "
                f"(each inner list is one row, in column order, 0-indexed from the top):\n{raw_rows}\n\n"
                f"Step 1: Identify which row index (0-based, into the list above) contains the "
                f"actual column headers — e.g. text like 'Fund Code', 'GL Code', 'Amount', 'Date', etc.\n"
                f"Step 2: Using the values in that header row as the source column names, map each "
                f"of these required target columns to the best matching source column name "
                f"(use null if no match): {target_cols}\n\n"
                "Return ONLY valid JSON in this exact format:\n"
                '{"mapping": {"GL_CODE": "source_col_name_or_null", ...}, "header_row": 0, '
                '"confidence": "high|medium|low", "notes": "any issues"}\n'
                "header_row must be the row index from the raw grid above that contains the headers."
            )
        else:
            prompt = (
                f"You are an audit data expert analysing a {description} file.\n"
                f"Column names found: {columns}\n"
                f"Sample rows (first {len(sample)}): {sample}\n\n"
                f"Map each of these required target columns to the best matching source column "
                f"(use null if no match): {target_cols}\n\n"
                "Also identify the header_row index (0-based) if the file has extra rows before "
                "the header (return 0 if the first row is the header).\n\n"
                "Return ONLY valid JSON in this exact format:\n"
                '{"mapping": {"CFDA": "source_col_name_or_null", ...}, "header_row": 0, '
                '"confidence": "high|medium|low", "notes": "any issues"}'
            )

        response = llm.predict_json(prompt) if hasattr(llm, 'predict_json') else llm.predict(prompt)

        # Clean markdown fences if present
        clean = response.strip()
        if '```json' in clean:
            clean = clean.split('```json', 1)[-1].rsplit('```', 1)[0].strip()
        elif '```' in clean:
            clean = clean.split('```', 1)[-1].rsplit('```', 1)[0].strip()

        mapping_result = json.loads(clean)
        return jsonify({'success': True, 'slot': slot, **mapping_result})

    except json.JSONDecodeError as e:
        return jsonify({'error': f'LLM returned invalid JSON: {e}', 'raw': clean}), 500
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/agent_chat', methods=['POST'])
def agent_chat():
    """
    AI assistant endpoint for natural-language interactions from the UI.

    Supported intents (auto-detected by LLM):
      - create_client   → returns suggested card fields {id, name, date}
      - add_year        → returns {year}
      - audit_question  → answers questions about the current audit
      - general         → free-form response

    Request body:
      {"message": "...", "card_id": "...", "year": "...", "history": [...]}

    Response:
      {"reply": "...", "intent": "...", "action": null | {type, payload}}
    """
    body = request.get_json(force=True) or {}
    user_msg   = body.get('message', '').strip()
    card_id    = body.get('card_id', '')
    year       = body.get('year', '')
    history    = body.get('history', [])   # list of {role, content} prior turns

    if not user_msg:
        return jsonify({'error': 'Empty message'}), 400

    # Load context about current card if available
    audit_context = ''
    if card_id and year:
        card_folder = os.path.join(UPLOAD_FOLDER, card_id, str(year))
        status_path = os.path.join(card_folder, 'status.json')
        trail_path  = os.path.join(card_folder, 'audit_trail.json')
        for path, label in [(status_path, 'Pipeline status'), (trail_path, 'Audit trail')]:
            if os.path.exists(path):
                try:
                    with open(path, 'r') as f:
                        audit_context += f'\n\n{label}:\n{json.dumps(json.load(f), indent=2)[:800]}'
                except Exception:
                    pass

    cards = load_cards()
    cards_summary = [{'id': c['id'], 'name': c['name']} for c in cards]

    context_note = f"\nCurrent context (card_id={card_id}, year={year}):{audit_context}" if audit_context else "\nNo client/year selected yet (user is on the home page)."
    system_prompt = (
        "You are an AI assistant inside a SEFA federal audit automation tool. "
        "Help auditors create/update clients, manage audit years, upload files, run analysis, build reports, and answer questions.\n\n"
        "Existing clients (id + name): " + json.dumps(cards_summary) + "\n"
        + context_note +
        "\n\nRules:\n"
        "- Reply ONLY with a single JSON object — no markdown, no extra text.\n"
        "- Schema: {\"reply\": \"<human text>\", \"intent\": \"<intent>\", \"action\": <null|action>}\n"
        "- intent: use_client | create_client | add_year | use_year | update_client | update_meta | bulk_upload | run_agent | run_query | show_report | build_report | detect_headers | audit_question | general\n"
        "- action is null unless a concrete UI operation is needed.\n\n"
        "Action schemas (exact keys required):\n"
        "  use_client     -> {\"type\":\"use_client\",     \"payload\":{\"name\":\"<client name from list>\"}}\n"
        "  create_client  -> {\"type\":\"create_client\",  \"payload\":{\"name\":\"<exact name user gave>\", \"tenant\":\"<same>\"}}\n"
        "  add_year       -> {\"type\":\"add_year\",       \"payload\":{\"year\":\"<4-digit>\", \"card_id\":\"<id from list or null>\", \"card_name\":\"<name if no id>\"}}\n"
        "  use_year       -> {\"type\":\"use_year\",       \"payload\":{\"year\":\"<4-digit>\"}}\n"
        "  update_client  -> {\"type\":\"update_client\",  \"payload\":{\"card_id\":\"<id or null>\", \"name\":\"<new name or null>\", \"tenant\":\"<new tenant or null>\"}}\n"
        "  update_meta    -> {\"type\":\"update_meta\",    \"payload\":{\"title\":\"<client name or null>\", \"uei\":\"<uei or null>\", \"date\":\"<year or null>\"}}\n"
        "  bulk_upload    -> {\"type\":\"bulk_upload\",    \"payload\":{}}\n"
        "  run_agent      -> {\"type\":\"run_agent\",      \"payload\":{}}\n"
        "  run_query      -> {\"type\":\"run_query\",      \"payload\":{\"query\":\"<user's request, verbatim>\"}}\n"
        "  show_report    -> {\"type\":\"show_report\",    \"payload\":{}}\n"
        "  build_report   -> {\"type\":\"build_report\",   \"payload\":{}}\n"
        "  detect_headers -> {\"type\":\"detect_headers\", \"payload\":{\"slot\":<1=SEFA, 4=GL, 0=both>}}\n\n"
        "Navigation guidance:\n"
        "- If user says 'open/go to/use client X' and no client is selected, emit use_client action.\n"
        "- If user says 'open/go to/use year 2024' or 'select year 2024' for the current client, emit use_year action.\n"
        "- If user says 'run analysis', 'run audit', 'process files', or 'run everything' and a client+year IS selected, emit run_agent (full pipeline).\n"
        "- If user asks to run only PART of the analysis (e.g. 'just re-check cash receipts', 'revalidate the totals', 'rebuild the report') and a client+year IS selected, emit run_query with payload.query set to the user's request verbatim.\n"
        "- If user asks a QUESTION about a previous run/report (e.g. 'what was the risk level last year?', 'how many programs were tested?', 'what issues were found?') and a client+year IS selected, emit run_query with payload.query set to the user's question verbatim.\n"
        "- If user says 'show report' or 'open reports', emit show_report.\n"
        "- If user says 'build report' or 'generate report', emit build_report.\n"
        "- If no client is selected and user asks to run/upload/report/query, reply explaining they need to select a client first (use_client), but still emit use_client if they named one.\n"
        "Important: always include the exact value the user stated in the payload. "
        "For update_meta, only include keys the user is changing (leave others null). "
        "For update_client, resolve card_id from the existing clients list when user names a known client.\n\n"
        "Critical: \"reply\" must ALWAYS be a non-empty, human-readable sentence, even when "
        "an action is also emitted. For run_query/run_agent, since the real answer/result "
        "arrives after the action runs, set \"reply\" to a short acknowledgement like "
        "\"Let me check that for you...\" or \"Running that now...\" -- never leave it blank."
    )

    try:
        from factories.model_factory import ModelFactory
        llm = ModelFactory.get_model('ollama')

        messages = [{"role": "system", "content": system_prompt}]
        for h in history[-6:]:   # keep last 6 turns for context
            if h.get('role') in ('user', 'assistant'):
                messages.append({"role": h['role'], "content": h['content']})
        messages.append({"role": "user", "content": user_msg})

        if hasattr(llm, 'chat'):
            raw = llm.chat(messages)
        else:
            raw = llm.predict(messages[-1]['content'])

        clean = raw.strip()
        if '```json' in clean:
            clean = clean.split('```json', 1)[-1].rsplit('```', 1)[0].strip()
        elif '```' in clean:
            clean = clean.split('```', 1)[-1].rsplit('```', 1)[0].strip()

        try:
            parsed = json.loads(clean)
            if not isinstance(parsed, dict):
                raise json.JSONDecodeError('not an object', clean, 0)
        except json.JSONDecodeError:
            parsed = {'reply': raw, 'intent': 'general', 'action': None}

        # Safety net: if the user clearly asked an analysis/data question (variance,
        # CFDA/fund, balances, receipts, risk, major programs, etc.) and a client+year
        # is selected, but the LLM didn't emit any action, run it as a scoped query
        # instead of silently doing nothing.
        if not parsed.get('action') and card_id and year:
            query_kw = [
                "variance", "expense", "expenditure", "cfda", "aln", "fund",
                "beginning balance", "balance", "receipt", "gr/(dr)", "gr/dr",
                "gr (dr)", "disbursement", "risk", "major program", "type a",
                "type b", "validate", "total", "previous year", "last year",
                "prior year",
            ]
            if any(k in user_msg.lower() for k in query_kw):
                parsed['action'] = {'type': 'run_query', 'payload': {'query': user_msg}}
                parsed['intent'] = 'run_query'

        if not parsed.get('reply'):
            intent = parsed.get('intent')
            if intent in ('run_query', 'run_agent', 'build_report'):
                parsed['reply'] = "On it -- let me check that for you."
            elif intent:
                parsed['reply'] = "Got it."
            else:
                parsed['reply'] = "Sorry, I couldn't come up with a response. Could you rephrase?"

        return jsonify(parsed)

    except Exception as e:
        return jsonify({'reply': f'Error: {e}', 'intent': 'general', 'action': None}), 500


# ─────────────────────────────────────────────────────────────────────────────
# Report Builder  (POST /build_report/<card_id>/<year>)
# Query Report    (POST /query_report/<card_id>/<year>)
# Get Report      (GET  /get_report/<card_id>/<year>)
# ─────────────────────────────────────────────────────────────────────────────

def _clean(obj):
    """Recursively replace NaN/Inf with None so json.dump produces valid JSON."""
    import math
    if isinstance(obj, float):
        return None if (math.isnan(obj) or math.isinf(obj)) else obj
    if isinstance(obj, dict):
        return {k: _clean(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_clean(v) for v in obj]
    return obj


def _ollama_call(prompt: str, max_tokens: int = 4096) -> str:
    from openai import OpenAI as _OAI
    _use_cloud = os.getenv("OLLAMA_USE_CLOUD", "false").lower() == "true"
    _url       = os.getenv("OLLAMA_URL", "http://localhost:11434").rstrip("/") + "/v1"
    _api_key   = os.getenv("OLLAMA_API_KEY", "ollama")
    _model     = os.getenv("OLLAMA_CLOUD_MODEL", "gpt-oss:120b-cloud") if _use_cloud else os.getenv("OLLAMA_MODEL", "qwen2.5:7b-instruct")
    client = _OAI(base_url=_url, api_key=_api_key)
    resp = client.chat.completions.create(
        model=_model,
        messages=[{"role": "user", "content": prompt}],
        temperature=0,
        max_tokens=max_tokens,
    )
    return resp.choices[0].message.content


def _parse_result_files(result_dir: str) -> dict:
    """
    Parse SEFA_ANALYSIS.xlsx and MAJOR_PROGRAMS.xlsx into structured dicts
    and compute chart-ready data. Returns parsed metrics + chart_data.
    """
    sefa_path  = os.path.join(result_dir, 'SEFA_ANALYSIS.xlsx')
    major_path = os.path.join(result_dir, 'MAJOR_PROGRAMS.xlsx')

    metrics = {
        'programs': [],          # [{cfda, title, expenditures, tb_balance, variance, gr_dr, type_ab}]
        'total_expenditures': 0,
        'total_tb_balance': 0,
        'total_variance': 0,
        'risk_level': 'Unknown',
        'type_a_programs': [],   # [{cfda, name, expenditures}]
        'type_b_high_risk': [],  # [{cfda, name, expenditures}]
        'programs_to_test': [],  # [{cfda, expenditures, type, risk}]
        'total_exp_tested': 0,
        'amount_to_test': 0,
        'cash_receipts': [],     # [{fund, amount}] from TB EXPENSES sheet
        'beginning_balances': [], # [{fund, balance}] from PYTB sheet
        'gr_dr_data': [],         # [{cfda, gr_dr, gr_dr_variance}]
        'risk_questions': [],    # [{question, prior, two_ago}]
    }

    # ── Parse SEFA_ANALYSIS.xlsx ──────────────────────────────────────────────
    if os.path.exists(sefa_path):
        xl = pd.ExcelFile(sefa_path)

        # Sheet: SEFA ANALYSIS — header at row 1 (0-indexed)
        if 'SEFA ANALYSIS' in xl.sheet_names:
            try:
                raw = xl.parse('SEFA ANALYSIS', header=None)
                # Find the row that has CFDA / FUND_CODE as column names
                col_row = None
                for i, row in raw.iterrows():
                    vals = [str(v).strip() for v in row.values]
                    if 'CFDA' in vals and 'FUND_CODE' in vals:
                        col_row = i
                        break
                if col_row is not None:
                    df = xl.parse('SEFA ANALYSIS', header=col_row)
                    df = df.dropna(how='all').reset_index(drop=True)
                    # Skip blank / header-repeat rows
                    df = df[df['CFDA'].notna() & (df['CFDA'].astype(str).str.strip() != '') &
                            (df['CFDA'].astype(str).str.strip() != 'CFDA')]
                    for _, row in df.iterrows():
                        try:
                            exp = float(str(row.get('EXPENDITURES', 0)).replace(',', '') or 0)
                            tb  = float(str(row.get('TB_Balance', 0)).replace(',', '') or 0)
                            var = float(str(row.get('Variances(EXPENDITURES- TB)', 0)).replace(',', '') or 0)
                            gr  = float(str(row.get('GR/(DR)', 0)).replace(',', '') or 0)
                            gr_var = float(str(row.get('GR/(DR) Variance', 0)).replace(',', '') or 0)
                            metrics['programs'].append({
                                'cfda': str(row.get('CFDA', '')).strip(),
                                'title': str(row.get('SEFA Title', '')).strip(),
                                'fund_code': str(row.get('FUND_CODE', '')).strip(),
                                'expenditures': round(exp, 2),
                                'tb_balance': round(tb, 2),
                                'variance': round(var, 2),
                                'gr_dr': round(gr, 2),
                                'gr_dr_variance': round(gr_var, 2),
                            })
                            metrics['total_expenditures'] += exp
                            metrics['total_variance'] += var
                        except (ValueError, TypeError):
                            pass
                    metrics['total_expenditures'] = round(metrics['total_expenditures'], 2)
                    metrics['total_variance']      = round(metrics['total_variance'], 2)
            except Exception:
                pass

        # Sheet: TB EXPENSES — extract cash receipt amounts by fund
        if 'TB EXPENSES' in xl.sheet_names:
            try:
                raw = xl.parse('TB EXPENSES', header=None)
                col_row = None
                for i, row in raw.iterrows():
                    vals = [str(v).strip() for v in row.values]
                    if 'FUND_CODE' in vals and 'Amount' in vals:
                        col_row = i; break
                if col_row is not None:
                    df = xl.parse('TB EXPENSES', header=col_row)
                    df = df.dropna(subset=['FUND_CODE', 'Amount'], how='any')
                    df['Amount'] = pd.to_numeric(df['Amount'], errors='coerce').fillna(0)
                    for fund, grp in df.groupby('FUND_CODE'):
                        metrics['cash_receipts'].append({
                            'fund': str(fund),
                            'amount': round(float(grp['Amount'].sum()), 2),
                        })
            except Exception:
                pass

        # Sheet: PYTB — beginning balances
        if 'PYTB' in xl.sheet_names:
            try:
                raw = xl.parse('PYTB', header=None)
                col_row = None
                for i, row in raw.iterrows():
                    vals = [str(v).strip() for v in row.values]
                    if 'FUND_CODE' in vals and 'Balance' in vals:
                        col_row = i; break
                if col_row is not None:
                    df = xl.parse('PYTB', header=col_row)
                    df = df.dropna(subset=['FUND_CODE', 'Balance'], how='any')
                    df['Balance'] = pd.to_numeric(df['Balance'], errors='coerce').fillna(0)
                    for fund, grp in df.groupby('FUND_CODE'):
                        metrics['beginning_balances'].append({
                            'fund': str(fund),
                            'balance': round(float(grp['Balance'].sum()), 2),
                        })
            except Exception:
                pass

    # ── Parse MAJOR_PROGRAMS.xlsx ─────────────────────────────────────────────
    if os.path.exists(major_path):
        try:
            xl2 = pd.ExcelFile(major_path)
            raw = xl2.parse('Risk & Major Programs', header=None)
            raw_str = raw.astype(str).fillna('')

            def _cell(r, c):
                try: return str(raw.iloc[r, c]).strip()
                except: return ''

            def _float(s):
                import math as _m
                try:
                    v = float(str(s).replace(',', '').strip())
                    return 0.0 if (_m.isnan(v) or _m.isinf(v)) else v
                except: return 0.0

            # Risk level: find row with "Risk Level"
            for i in range(len(raw_str)):
                row_vals = raw_str.iloc[i].tolist()
                joined = ' '.join(row_vals)
                if 'Risk Level' in joined:
                    for j, v in enumerate(row_vals):
                        if 'Risk Level' in v:
                            metrics['risk_level'] = str(raw.iloc[i, j+1]).strip() if j+1 < raw.shape[1] else 'Unknown'
                            break
                    break

            # Scan for section headers and extract tables
            current_section = None
            col_headers = []
            for i in range(len(raw_str)):
                row_vals = raw_str.iloc[i].tolist()
                joined = ' | '.join(row_vals).strip(' | ')

                if 'Low Risk Type A' in joined:
                    current_section = 'type_a'; col_headers = []; continue
                if 'High Risk Type B' in joined:
                    current_section = 'type_b'; col_headers = []; continue
                if 'Final Risk Assessment' in joined:
                    current_section = 'final_risk'; col_headers = []; continue
                if 'Programs to be Tested' in joined:
                    current_section = 'to_test'; col_headers = []; continue
                if 'Total federal expenditures being tested' in joined:
                    for j, v in enumerate(row_vals):
                        if 'Total federal expenditures being tested' in v:
                            metrics['total_exp_tested'] = _float(raw.iloc[i, j+1]) if j+1 < raw.shape[1] else 0
                    continue
                if 'Total Federal Expenditures' in joined and 'being tested' not in joined:
                    for j, v in enumerate(row_vals):
                        if 'Total Federal Expenditures' in v:
                            metrics['total_expenditures'] = metrics['total_expenditures'] or _float(raw.iloc[i, j+1]) if j+1 < raw.shape[1] else metrics['total_expenditures']
                    continue
                if 'Amount to be Tested' in joined:
                    for j, v in enumerate(row_vals):
                        if 'Amount to be Tested' in v:
                            metrics['amount_to_test'] = _float(raw.iloc[i, j+1]) if j+1 < raw.shape[1] else 0
                    continue

                # Data rows
                non_empty = [v for v in row_vals if v.strip() not in ('', 'nan')]
                if not non_empty or len(non_empty) < 2:
                    continue

                if current_section == 'type_a':
                    if not col_headers:
                        col_headers = [v for v in row_vals if v.strip() not in ('', 'nan')]
                    else:
                        vals = [str(raw.iloc[i, j]) for j in range(raw.shape[1]) if str(raw.iloc[i, j]).strip() not in ('', 'nan')]
                        if vals:
                            metrics['type_a_programs'].append({'cfda': vals[0], 'expenditures': _float(vals[1]) if len(vals) > 1 else 0})

                elif current_section == 'type_b':
                    if not col_headers:
                        col_headers = non_empty
                    else:
                        vals = [str(raw.iloc[i, j]) for j in range(raw.shape[1]) if str(raw.iloc[i, j]).strip() not in ('', 'nan')]
                        if vals:
                            metrics['type_b_high_risk'].append({'cfda': vals[0], 'expenditures': _float(vals[1]) if len(vals) > 1 else 0, 'risk': vals[2] if len(vals) > 2 else 'High Risk Type B'})

                elif current_section == 'to_test':
                    if not col_headers:
                        col_headers = non_empty
                    else:
                        vals = [str(raw.iloc[i, j]) for j in range(raw.shape[1]) if str(raw.iloc[i, j]).strip() not in ('', 'nan')]
                        if vals and vals[0] not in ('nan', ''):
                            metrics['programs_to_test'].append({
                                'cfda': vals[0],
                                'expenditures': _float(vals[1]) if len(vals) > 1 else 0,
                                'type': vals[2] if len(vals) > 2 else '',
                                'risk': vals[3] if len(vals) > 3 else '',
                            })

        except Exception:
            pass

    # ── Build chart data ──────────────────────────────────────────────────────
    # Deduplicate programs by CFDA (sum expenditures)
    by_cfda: dict = {}
    for p in metrics['programs']:
        cfda = p['cfda']
        if cfda not in by_cfda:
            by_cfda[cfda] = {'cfda': cfda, 'title': p['title'], 'expenditures': 0, 'tb_balance': p['tb_balance'], 'variance': 0, 'gr_dr': p['gr_dr']}
        by_cfda[cfda]['expenditures'] += p['expenditures']
        by_cfda[cfda]['variance']     += p['variance']
    deduped = sorted(by_cfda.values(), key=lambda x: x['expenditures'], reverse=True)

    top10 = deduped[:10]

    chart_data = {
        'expenditure_by_program': {
            'labels': [f"{p['cfda']} – {p['title'][:30]}" if p['title'] else p['cfda'] for p in top10],
            'values': [p['expenditures'] for p in top10],
        },
        'sefa_vs_tb': {
            'labels': [p['cfda'] for p in top10],
            'sefa':   [p['expenditures'] for p in top10],
            'tb':     [p['tb_balance'] for p in top10],
        },
        'variance_by_program': {
            'labels': [p['cfda'] for p in top10],
            'values': [p['variance'] for p in top10],
        },
        'type_ab_split': {
            'type_a_count': len(metrics['type_a_programs']),
            'type_b_count': len(metrics['type_b_high_risk']),
            'type_a_exp':   sum(p['expenditures'] for p in metrics['type_a_programs']),
            'type_b_exp':   sum(p['expenditures'] for p in metrics['type_b_high_risk']),
        },
        'cash_receipts': {
            'labels': [c['fund'] for c in metrics['cash_receipts'][:15]],
            'values': [c['amount'] for c in metrics['cash_receipts'][:15]],
        },
        'beginning_balances': {
            'labels': [b['fund'] for b in metrics['beginning_balances'][:15]],
            'values': [b['balance'] for b in metrics['beginning_balances'][:15]],
        },
        'summary': {
            'total_expenditures': metrics['total_expenditures'],
            'total_variance':     metrics['total_variance'],
            'risk_level':         metrics['risk_level'],
            'total_exp_tested':   metrics['total_exp_tested'],
            'amount_to_test':     metrics['amount_to_test'],
            'program_count':      len(deduped),
        },
    }

    return metrics, chart_data


@app.route('/build_report/<card_id>/<year>', methods=['POST'])
def build_report(card_id, year):
    """
    Parse result Excel files into structured metrics, generate LLM narrative,
    and save report + chart data as result/audit_report.json.
    """
    result_dir = os.path.join(UPLOAD_FOLDER, secure_filename(card_id), str(year), 'result')
    if not os.path.exists(result_dir):
        return jsonify({'error': 'No results found. Run the pipeline first.'}), 404
    if not os.path.exists(os.path.join(result_dir, 'SEFA_ANALYSIS.xlsx')):
        return jsonify({'error': 'SEFA_ANALYSIS.xlsx not found. Run the pipeline first.'}), 404

    # Load meta
    meta_path_file = os.path.join(UPLOAD_FOLDER, secure_filename(card_id), str(year), 'meta.json')
    auditee_name, auditee_uei, audit_year = card_id, '', year
    if os.path.exists(meta_path_file):
        try:
            with open(meta_path_file, encoding='utf-8') as f:
                m = json.load(f)
            auditee_name = m.get('title', card_id)
            auditee_uei  = m.get('uei', '')
            audit_year   = m.get('date', year)
        except Exception:
            pass

    metrics, chart_data = _parse_result_files(result_dir)

    # Build a compact, structured data summary for the LLM
    top_programs = sorted(
        {p['cfda']: p for p in metrics['programs']}.values(),
        key=lambda x: x['expenditures'], reverse=True
    )[:15]

    data_summary = {
        'auditee': auditee_name,
        'uei': auditee_uei,
        'audit_year': audit_year,
        'total_federal_expenditures': metrics['total_expenditures'],
        'total_variance_sefa_vs_tb': metrics['total_variance'],
        'risk_level': metrics['risk_level'],
        'programs': [
            {
                'cfda': p['cfda'],
                'title': p['title'],
                'expenditures': p['expenditures'],
                'tb_balance': p['tb_balance'],
                'variance': p['variance'],
                'gr_dr': p['gr_dr'],
            }
            for p in top_programs
        ],
        'type_a_programs': metrics['type_a_programs'],
        'type_b_high_risk': metrics['type_b_high_risk'],
        'programs_to_test': metrics['programs_to_test'],
        'total_exp_tested': metrics['total_exp_tested'],
        'amount_to_test': metrics['amount_to_test'],
        'cash_receipts_by_fund': metrics['cash_receipts'],
        'beginning_balances_by_fund': metrics['beginning_balances'],
    }

    import math as _math

    def _sfmt(v):
        try:
            if v is None or (isinstance(v, float) and (_math.isnan(v) or _math.isinf(v))):
                return 'N/A'
            return f"${v:,.2f}"
        except Exception:
            return 'N/A'

    def _sfmt_num(v):
        try:
            if v is None or (isinstance(v, float) and (_math.isnan(v) or _math.isinf(v))):
                return 0
            return round(v, 2)
        except Exception:
            return 0

    prompt = f"""You are a licensed CPA writing a formal SEFA (Schedule of Expenditures of Federal Awards) audit report.
The following structured data was extracted by running automated SEFA audit processing logic:

{json.dumps(data_summary, indent=2)}

Key processing logic applied:
- Expense Variation: SEFA expenditures compared against Trial Balance (TB) balances per fund/CFDA
- Beginning Balance: Prior year trial balance (PYTB) reconciled against current opening balances
- GR/(DR): Grant receipts vs disbursements calculated per fund — positive means more received than spent
- Cash Receipts: GL entries filtered by cash/receipt keywords and classified by the AI per fund
- Risk Assessment: Based on single audit submission timeliness and prior audit findings
- Major Programs: Type A if expenditures ≥ threshold; Type B high-risk if flagged by prior audit; programs to test determined by risk

IMPORTANT WRITING RULES — read before generating:
1. findings arrays must contain 2-4 SHORT narrative sentences (not per-CFDA lists). Summarise patterns, not individual line items.
2. significant_variances and gr_dr_summary tables hold the raw line-item data — do NOT repeat that data in findings.
3. Every dollar amount in your text must be formatted like "$1,234,567.89". Never write raw numbers.
4. Keep each section concise — an auditor skimming the report should absorb it in under 30 seconds.

Using this actual data, generate a professional audit report in this exact JSON structure:
{{
  "executive_summary": "3-4 sentences. State total federal expenditures ({_sfmt(metrics['total_expenditures'])}), whether variances are material, the overall risk level ({metrics['risk_level'] or 'Low'}), and how many programs are selected for testing. No raw numbers — format all amounts as currency.",
  "auditee": "{auditee_name}",
  "audit_year": "{audit_year}",
  "sections": {{
    "expense_variation": {{
      "heading": "Expense Variation – SEFA vs Trial Balance",
      "findings": [
        "2-4 sentences total. E.g.: 'The SEFA reported total federal expenditures of $X compared to a Trial Balance aggregate of $Y, producing a net variance of $Z.' Then note whether most programs reconciled cleanly, flag any programs with material differences, and state the likely cause (timing, rounding, classification). Do NOT list every CFDA — put line-item detail in significant_variances."
      ],
      "significant_variances": [{{"cfda": "14.871", "variance": 1184.25, "note": "Minor timing difference; immaterial."}}],
      "conclusion": "1 sentence summarising whether the overall SEFA-to-TB comparison supports the reported expenditure figures."
    }},
    "beginning_balance": {{
      "heading": "Beginning Balance Reconciliation",
      "findings": [
        "2-3 sentences. State whether the prior-year ending balances (PYTB) agree with the current-year opening balances, the aggregate amount involved, and whether any unexplained differences were noted."
      ],
      "conclusion": "1 sentence on whether beginning balances are properly carried forward."
    }},
    "cash_receipts": {{
      "heading": "Cash Receipts Analysis – GR/(DR)",
      "findings": [
        "2-3 sentences. Summarise total cash receipts vs disbursements across all funds. Note whether receipts generally exceeded expenditures (positive GR) or vice versa, and flag any fund with an unusual GR/(DR) position. Do not list every fund — that is in gr_dr_summary."
      ],
      "gr_dr_summary": [{{"fund": "FUND_CODE", "amount": 0.00}}],
      "conclusion": "1 sentence on whether cash receipts appear reasonable relative to federal expenditures."
    }},
    "risk_assessment": {{
      "heading": "Risk Assessment",
      "risk_level": "{metrics['risk_level'] or 'Low'}",
      "basis": "2-3 sentences explaining what drove the {metrics['risk_level'] or 'Low'} risk determination — e.g. audit submission timeliness, prior findings, going-concern issues.",
      "questions_reviewed": [{{"question": "Did the auditee submit its single-audit report on time?", "prior_period": "Yes", "two_periods_ago": "Yes"}}]
    }},
    "major_programs": {{
      "heading": "Major Program Determination (OMB Uniform Guidance)",
      "total_federal_expenditures": {_sfmt_num(metrics['total_expenditures'])},
      "type_a_threshold": "State the computed Type A threshold (750,000 or 3% rule)",
      "type_a_programs": {json.dumps([p['cfda'] for p in metrics['type_a_programs']])},
      "type_b_high_risk": {json.dumps([p['cfda'] for p in metrics['type_b_high_risk']])},
      "programs_to_test": {json.dumps([p['cfda'] for p in metrics['programs_to_test']])},
      "total_expenditures_tested": {_sfmt_num(metrics['total_exp_tested'])},
      "minimum_required_to_test": {_sfmt_num(metrics['amount_to_test'])}
    }}
  }},
  "recommendations": [
    "3-5 specific, actionable recommendations. Each is one sentence starting with an action verb (e.g. 'Reconcile…', 'Implement…', 'Ensure…'). Base them on actual findings, not generic audit boilerplate."
  ],
  "generated_at": "{pd.Timestamp.now().isoformat()}"
}}

Return ONLY valid JSON. No markdown fences. Do not add extra keys."""

    try:
        raw = _ollama_call(prompt, max_tokens=6000)
        clean = raw.strip()
        if clean.startswith("```"):
            clean = clean.split("```", 2)[-1] if clean.count("```") >= 2 else clean
            clean = clean.lstrip("json").strip().rsplit("```", 1)[0].strip()
        report = json.loads(clean)
    except json.JSONDecodeError:
        report = {
            "executive_summary": raw[:3000] if 'raw' in locals() else "Report generation failed — LLM returned unparseable content.",
            "auditee": auditee_name, "audit_year": audit_year,
            "sections": {}, "recommendations": [],
            "generated_at": pd.Timestamp.now().isoformat(),
        }
    except Exception as e:
        return jsonify({'error': f'LLM call failed: {e}'}), 500

    # Attach chart data and sanitize NaN/Inf before JSON serialization
    report['_chart_data'] = chart_data
    report = _clean(report)

    report_path = os.path.join(result_dir, 'audit_report.json')
    with open(report_path, 'w', encoding='utf-8') as f:
        json.dump(report, f, indent=2, ensure_ascii=False)

    return jsonify({'success': True, 'report': report})


@app.route('/get_report/<card_id>/<year>', methods=['GET'])
def get_report(card_id, year):
    report_path = os.path.join(UPLOAD_FOLDER, secure_filename(card_id), str(year), 'result', 'audit_report.json')
    if not os.path.exists(report_path):
        # Return chart data even if narrative hasn't been built yet
        result_dir = os.path.join(UPLOAD_FOLDER, secure_filename(card_id), str(year), 'result')
        if os.path.exists(os.path.join(result_dir, 'SEFA_ANALYSIS.xlsx')):
            try:
                _, chart_data = _parse_result_files(result_dir)
                return jsonify({'exists': False, 'chart_data': _clean(chart_data)})
            except Exception:
                pass
        return jsonify({'exists': False})
    with open(report_path, encoding='utf-8') as f:
        report = json.load(f)
    return jsonify({'exists': True, 'report': report})


@app.route('/query_report/<card_id>/<year>', methods=['POST'])
def query_report(card_id, year):
    body = request.get_json(force=True) or {}
    question = body.get('question', '').strip()
    if not question:
        return jsonify({'error': 'No question provided.'}), 400

    result_dir = os.path.join(UPLOAD_FOLDER, secure_filename(card_id), str(year), 'result')
    if not os.path.exists(result_dir):
        return jsonify({'error': 'No results found. Run the pipeline first.'}), 404

    context_parts = []
    report_path = os.path.join(result_dir, 'audit_report.json')

    if os.path.exists(report_path):
        with open(report_path, encoding='utf-8') as f:
            saved = json.load(f)
        # Use narrative + chart data (strip internal _chart_data for brevity)
        saved_clean = {k: v for k, v in saved.items() if k != '_chart_data'}
        context_parts.append(f"AUDIT REPORT:\n{json.dumps(saved_clean, indent=2)[:5000]}")
        # Also include raw metrics for numeric queries
        if '_chart_data' in saved:
            context_parts.append(f"CHART DATA METRICS:\n{json.dumps(saved['_chart_data'].get('summary', {}))}")

    if not context_parts:
        # Fall back to parsing the Excel files directly
        if not os.path.exists(os.path.join(result_dir, 'SEFA_ANALYSIS.xlsx')):
            return jsonify({'error': 'No report data available. Build the report first.'}), 404
        try:
            metrics, chart_data = _parse_result_files(result_dir)
            context_parts.append(f"SEFA METRICS:\n{json.dumps({'programs': metrics['programs'][:20], 'total_expenditures': metrics['total_expenditures'], 'risk_level': metrics['risk_level'], 'type_a': metrics['type_a_programs'], 'type_b_high_risk': metrics['type_b_high_risk'], 'programs_to_test': metrics['programs_to_test']}, indent=2)[:5000]}")
        except Exception as e:
            return jsonify({'error': f'Could not parse result files: {e}'}), 500

    prompt = f"""You are a CPA answering questions about a SEFA audit.
Use ONLY the data provided. Be specific — cite actual CFDA codes, dollar amounts, and fund codes from the data.

{chr(10).join(context_parts)}

QUESTION: {question}

Answer in 2-5 clear, professional sentences. If the exact answer is not in the data, say so."""

    try:
        answer = _ollama_call(prompt, max_tokens=1024)
        return jsonify({'answer': answer.strip()})
    except Exception as e:
        return jsonify({'error': f'LLM call failed: {e}'}), 500


if __name__ == '__main__':
    app.run(debug=True, host='0.0.0.0', port=8764)

# import argparse
# if __name__ == '__main__':
#     parser = argparse.ArgumentParser()
#     parser.add_argument('--host', default='10.10.200.22', help='Host IP')
#     parser.add_argument('--port', type=int, default=8764, help='Port number')
#     args = parser.parse_args()

#     app.run(host=args.host, port=args.port)


