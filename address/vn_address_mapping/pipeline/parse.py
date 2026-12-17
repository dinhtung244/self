"""Native text/table extraction, page provenance and optional Vietnamese OCR."""
import concurrent.futures
import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from bs4 import BeautifulSoup

from .core import ROOT, LOG, PARSER_VERSION, json_text, norm
from .scan_tables import SCAN_VERSION


def vision_ocr(page):
    """Local macOS Vietnamese OCR. Retain boxes for human source verification."""
    with tempfile.TemporaryDirectory(prefix='vnm-ocr-') as tmp:
        image = Path(tmp) / 'page.png'
        page.get_pixmap(dpi=200).save(image)
        return image_ocr(image)


def image_ocr(image):
    binary = ROOT / 'work' / 'vision-ocr'
    if not binary.exists():
        if shutil.which('tesseract'):
            result=subprocess.run(['tesseract',str(image),'stdout','-l','vie+eng'],capture_output=True,text=True,check=True,timeout=120)
            return result.stdout, [], 'vietnamese_OCR_requires_visual_review'
        return '', [], 'vietnamese_ocr_unavailable'
    result = subprocess.run([str(binary), str(image)], capture_output=True, text=True, timeout=120, check=True)
    data = json.loads(result.stdout)
    if not data.get('supports_vietnamese'):
        return '', [], 'vietnamese_language_not_supported'
    lines = sorted(data['lines'], key=lambda r: (round(r['y'] / 0.012), r['x']))
    return '\n'.join(r['text'] for r in lines), lines, 'vietnamese_OCR_requires_visual_review'


def expand_html_table(table):
    grid = []; occupied = {}
    for ri, tr in enumerate(table.find_all('tr')):
        row = []; ci = 0
        for cell in tr.find_all(['td', 'th'], recursive=False):
            while (ri, ci) in occupied:
                row.append(occupied[(ri, ci)]); ci += 1
            text = cell.get_text(' ', strip=True)
            rs = min(1000, int(cell.get('rowspan', 1) or 1)); cs = min(100, int(cell.get('colspan', 1) or 1))
            for dr in range(rs):
                for dc in range(cs):
                    occupied[(ri + dr, ci + dc)] = text
            for _ in range(cs): row.append(text); ci += 1
        while (ri, ci) in occupied:
            row.append(occupied[(ri, ci)]); ci += 1
        if any(row): grid.append(row)
    return grid


def pdf_tables(path, page_numbers):
    import pdfplumber
    tables = {}
    with pdfplumber.open(path) as pdf:
        for pi in page_numbers:
            p = pdf.pages[pi]
            output = []
            try:
                found = p.find_tables()
            except Exception:
                found = []
            for ti, table in enumerate(found):
                rows = table.extract()
                if not rows or len(rows) < 2: continue
                # Recover PDF row-spanning cells from their actual geometry only.
                recovered = []
                for ri, row in enumerate(rows):
                    expanded = list(row)
                    rb = table.rows[ri].bbox
                    yc = (rb[1] + rb[3]) / 2
                    for ci, value in enumerate(row):
                        if value is not None: continue
                        cb = table.columns[ci].bbox
                        xc = (cb[0] + cb[2]) / 2
                        spans = [b for b in table.cells if b[0] <= xc <= b[2] and b[1] <= yc <= b[3]
                                 and b[3] - b[1] > (rb[3] - rb[1]) * 1.3]
                        if len(spans) == 1:
                            try:
                                expanded[ci] = p.crop(spans[0]).extract_text() or ''
                                recovered.append({'row': ri, 'column': ci, 'bbox': spans[0]})
                            except Exception:
                                pass
                    rows[ri] = [' '.join(str(x or '').split()) for x in expanded]
                output.append({'index': ti + 1, 'rows': rows, 'recovered_merged_cells': recovered})
            tables[pi] = output
    return tables


def parse_file(path, kind, ocr=False):
    path = Path(path); units = []; warnings = []
    if kind in ('jpg','png'):
        if ocr:
            text,lines,warning=image_ocr(path)
            from PIL import Image
            from .scan_tables import ruled_tables
            try:tables=ruled_tables(Image.open(path),lines) if lines else []
            except Exception:tables=[];warnings.append('image_scan_table_extraction_failed')
            units.append({'locator':'image 1','text':text,'tables':tables,'ocr_lines':lines})
            warnings.append(warning)
        else:
            units.append({'locator':'image 1','text':'','tables':[]})
            warnings.append('needs_vietnamese_ocr')
    elif kind == 'doc':
        if not shutil.which('textutil'):raise ValueError('legacy_doc_requires_macos_textutil_or_conversion')
        result=subprocess.run(['textutil','-convert','html','-format','doc','-stdout',str(path)],capture_output=True,timeout=60,check=True)
        with tempfile.TemporaryDirectory(prefix='vnm-doc-') as tmp:
            converted=Path(tmp)/'converted.html';converted.write_bytes(result.stdout.replace(b'\x00',b''))
            parsed=parse_file(converted,'html')
        parsed['conversion']='macOS textutil DOC to HTML; original DOC retained'
        for u in parsed['units']:u['locator']='document (DOC converted to HTML)'
        return parsed
    elif kind == 'xls':
        import xlrd
        wb=xlrd.open_workbook(path)
        for sheet in wb.sheets():
            rows=[[str(v) if v!='' else '' for v in sheet.row_values(i)] for i in range(sheet.nrows)]
            units.append({'locator':'sheet '+sheet.name,'text':'\n'.join(' | '.join(r) for r in rows),'tables':[{'index':1,'rows':rows}]})
    elif kind == 'html':
        soup = BeautifulSoup(path.read_bytes(), 'html.parser')
        title = soup.title.get_text(' ', strip=True) if soup.title else ''
        for el in soup.select('script,style,noscript,nav,footer,header,aside'): el.decompose()
        tables = []
        for i, table in enumerate(list(soup.find_all('table'))):
            rows = expand_html_table(table)
            tables.append({'index': i + 1, 'rows': rows})
            table.replace_with('\n[TABLE ' + str(i + 1) + ']\n' + '\n'.join(' | '.join(r) for r in rows) + '\n[/TABLE]\n')
        text = soup.get_text('\n', strip=True)
        units.append({'locator': 'html', 'text': title + '\n' + text, 'tables': tables})
        if len(text) < 180: warnings.append('little_text_or_javascript_page')
    elif kind == 'pdf':
        import pymupdf as fitz
        table_pages = []
        previous_bounds=None
        with fitz.open(path) as doc:
            for i, page in enumerate(doc):
                text = page.get_text('text', sort=True)
                ocr_lines = []
                scan_tables = []
                if len(re.sub(r'\s', '', text)) < 50:
                    if ocr and shutil.which('tesseract'):
                        try:
                            tp = page.get_textpage_ocr(language='vie+eng', dpi=200, full=True)
                            text = page.get_text(textpage=tp)
                            warnings.append(f'page {i+1}: OCR; review text and tables')
                        except Exception as exc:
                            warnings.append(f'page {i+1}: OCR_failed:{type(exc).__name__}')
                    elif ocr:
                        try:
                            text, ocr_lines, warning = vision_ocr(page)
                            warnings.append(f'page {i+1}: {warning}')
                            if ocr_lines:
                                from .scan_tables import scan_pdf_tables
                                scan_tables=scan_pdf_tables(page,ocr_lines,previous_bounds)
                                if scan_tables:previous_bounds=scan_tables[-1]['column_bounds']
                        except Exception as exc:
                            warnings.append(f'page {i+1}: OCR_failed:{type(exc).__name__}')
                    else:
                        warnings.append(f'page {i+1}: needs_vietnamese_ocr')
                # Ruling lines are a cheap indicator of a structured table.
                if len(page.get_drawings()) >= 4 and len(text.strip()) > 50: table_pages.append(i)
                units.append({'locator': f'page {i+1}', 'text': text, 'tables': scan_tables, 'ocr_lines': ocr_lines})
        try:
            tables = pdf_tables(path, table_pages)
            for pi, tt in tables.items(): units[pi]['tables'] = tt
        except Exception as exc:
            warnings.append('table_extraction_failed:' + type(exc).__name__)
    elif kind == 'docx':
        from docx import Document
        from docx.table import Table
        from docx.text.paragraph import Paragraph
        from docx.oxml.ns import qn
        doc = Document(path); lines = []; tables = []
        for child in doc.element.body.iterchildren():
            if child.tag == qn('w:p'): lines.append(Paragraph(child, doc).text)
            elif child.tag == qn('w:tbl'):
                rows = [[c.text for c in r.cells] for r in Table(child, doc).rows]
                tables.append({'index': len(tables) + 1, 'rows': rows})
                lines.append('\n'.join(' | '.join(r) for r in rows))
        units.append({'locator': 'document', 'text': '\n'.join(lines), 'tables': tables})
    elif kind == 'xlsx':
        from openpyxl import load_workbook
        wb = load_workbook(path, read_only=True, data_only=True)
        for ws in wb:
            rows = [[str(v) if v is not None else '' for v in row] for row in ws.iter_rows(values_only=True)]
            rows = [r for r in rows if any(r)]
            units.append({'locator': 'sheet ' + ws.title, 'text': '\n'.join(' | '.join(r) for r in rows),
                          'tables': [{'index': 1, 'rows': rows}]})
        wb.close()
    elif kind == 'json':
        data = json.loads(path.read_text())
        units.append({'locator': 'json', 'text': json_text(data), 'tables': []})
    else:
        raise ValueError('unsupported_parser:' + kind)
    return {'parser_version': PARSER_VERSION, 'scan_layout_version':SCAN_VERSION,'image_layout_version':'1' if kind in ('jpg','png') else None,'units': units, 'warnings': warnings}


def _parse_job(path, kind, ocr, cached=None):
    if cached:
        if kind in ('jpg','png'):
            from PIL import Image
            from .scan_tables import ruled_tables
            for u in cached['units']:
                u['tables']=ruled_tables(Image.open(path),u.get('ocr_lines',[]))
            cached['image_layout_version']='1'
            return cached
        import pymupdf
        from .scan_tables import scan_pdf_tables
        bounds=None
        with pymupdf.open(path) as pdf:
            for i,u in enumerate(cached['units']):
                if not u.get('ocr_lines'):continue
                try:u['tables']=scan_pdf_tables(pdf[i],u['ocr_lines'],bounds)
                except Exception as exc:
                    u['tables']=[];cached.setdefault('warnings',[]).append(f'page {i+1}: scan_table_extraction_failed:{type(exc).__name__}')
                if u['tables']:bounds=u['tables'][-1]['column_bounds']
        cached['scan_layout_version']=SCAN_VERSION
        return cached
    return parse_file(path, kind, ocr)


def parse_documents(store, province=None, wards=None, workers=3, ocr=False, force=False):
    docs = store.selected_docs(province, wards, ['downloaded', 'parsed', 'needs_ocr', 'parse_error'])
    unique = {}
    for d in docs:
        target = store.root / 'text' / (d['sha256'] + '.json')
        if not force and target.exists():
            try:
                cached = json.loads(target.read_text())
                retry_ocr = ocr and any('needs_vietnamese_ocr' in x or 'OCR_failed' in x for x in cached.get('warnings', []))
                upgrade_scan = d['mime']=='pdf' and cached.get('scan_layout_version')!=SCAN_VERSION and any(u.get('ocr_lines') for u in cached['units'])
                if d['mime'] in ('jpg','png') and cached.get('image_layout_version')!='1' and any(u.get('ocr_lines') for u in cached['units']):upgrade_scan=True
                if cached.get('parser_version') == PARSER_VERSION and not retry_ocr and not upgrade_scan:
                    state = 'parsed' if any(len(u['text'].strip()) > 50 for u in cached['units']) else 'needs_ocr'
                    store.update_doc(d['id'], state=state, parsed_version=PARSER_VERSION)
                    if d['state']!='parsed':store.execute('DELETE FROM extraction WHERE doc_id=?',(d['id'],))
                    continue
                if upgrade_scan and not retry_ocr:d['_cached']=cached
            except ValueError: pass
        unique.setdefault(d['sha256'], d)
    if not unique: return 0
    with concurrent.futures.ProcessPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(_parse_job, str(store.root / d['path']), d['mime'], ocr,d.get('_cached')): d for d in unique.values()}
        for future in concurrent.futures.as_completed(futures):
            d = futures[future]
            try:
                parsed = future.result()
                target=store.root / 'text' / (d['sha256'] + '.json')
                if target.exists():
                    previous=json.loads(target.read_text())
                    # Rebuilding the HTTP parser must retain independently saved
                    # public CMS/DOM evidence, without re-requesting the website.
                    for field,locator in [('rendered_snapshot','rendered_html'),('cms_snapshot','cms_article')]:
                        info=previous.get(field)
                        if not info:continue
                        parsed[field]=info
                        if any(u['locator']==locator for u in parsed['units']):continue
                        source=store.root/info['path'] if field=='rendered_snapshot' else store.root/'raw'/(info['html_sha256']+'.cms.html')
                        if source.exists():
                            supplement=parse_file(source,'html')
                            for u in supplement['units']:u['locator']=locator
                            parsed['units'].extend(supplement['units'])
                temporary=target.with_suffix('.tmp.json')
                temporary.write_text(json_text(parsed), encoding='utf-8')
                temporary.replace(target)
                state = 'parsed' if any(len(u['text'].strip()) > 50 for u in parsed['units']) else 'needs_ocr'
                for same in store.rows('SELECT id FROM documents WHERE sha256=?', (d['sha256'],)):
                    store.update_doc(same['id'], state=state, parsed_version=PARSER_VERSION,error=None)
                    store.execute('DELETE FROM extraction WHERE doc_id=?',(same['id'],))
                LOG.info('Parsed %s: %s pages/units, %s warnings', d['id'], len(parsed['units']), len(parsed['warnings']))
            except Exception as exc:
                store.update_doc(d['id'], state='parse_error', error=type(exc).__name__ + ': ' + str(exc)[:500])
                LOG.warning('Parse %s: %s', d['id'], exc)
    return len(unique)
