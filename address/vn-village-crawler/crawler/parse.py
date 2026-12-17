from pathlib import Path
import re, json
from bs4 import BeautifulSoup


def table_text(rows):
    return '\n'.join(' | '.join(str(c or '').replace('\n',' ').strip() for c in row) for row in rows)


def html_units(path):
    soup=BeautifulSoup(path.read_bytes(),'html.parser')
    for x in soup.select('script,style,noscript,nav,footer,header'): x.decompose()
    # Preserve rowspans/colspans for LLM; do not flatten away column grouping.
    for table in soup.find_all('table'):
        lines=[]
        for tr in table.find_all('tr',recursive=True):
            cells=tr.find_all(['td','th'],recursive=False)
            lines.append(' | '.join((f"[rowspan={c['rowspan']}] " if c.get('rowspan') else '')+(f"[colspan={c['colspan']}] " if c.get('colspan') else '')+c.get_text(' ',strip=True) for c in cells))
        table.replace_with(soup.new_string('\n[TABLE]\n'+'\n'.join(lines)+'\n[/TABLE]\n'))
    return [('html',soup.get_text('\n',strip=True))]


def parse_file(path,kind,ocr=False):
    path=Path(path); warnings=[]; units=[]
    if kind=='html': units=html_units(path)
    elif kind=='pdf':
        import pdfplumber
        with pdfplumber.open(path) as pdf:
            for i,page in enumerate(pdf.pages,1):
                text=page.extract_text(layout=True) or ''
                if len(re.sub(r'\s','',text))<50:
                    if ocr:
                        import fitz
                        with fitz.open(path) as doc:
                            p=doc[i-1]; tp=p.get_textpage_ocr(language='vie+eng',dpi=200,full=True); text=p.get_text(textpage=tp)
                        warnings.append(f'page {i}: OCR; layout needs review')
                    else: warnings.append(f'page {i}: low text; rerun parse --ocr'); continue
                tables=page.extract_tables() or []
                if tables: text+='\n[EXTRACTED TABLES; empty cells may be merged]\n'+'\n\n'.join(table_text(t) for t in tables)
                units.append((f'page {i}',text))
    elif kind=='docx':
        from docx import Document
        from docx.table import Table
        from docx.text.paragraph import Paragraph
        from docx.oxml.ns import qn
        doc=Document(path); lines=[]
        for child in doc.element.body.iterchildren():
            if child.tag==qn('w:p'): lines.append(Paragraph(child,doc).text)
            elif child.tag==qn('w:tbl'): lines.append('[TABLE]\n'+table_text([[c.text for c in r.cells] for r in Table(child,doc).rows])+'\n[/TABLE]')
        units=[('docx','\n'.join(lines))]
    elif kind=='xlsx':
        from openpyxl import load_workbook
        wb=load_workbook(path,read_only=True,data_only=True)
        try:
            for ws in wb.worksheets:
                units.append((f'sheet {ws.title}',table_text(ws.iter_rows(values_only=True))))
        finally: wb.close()
    else: raise ValueError('unsupported format')
    return {'units':[{'locator':a,'text':b} for a,b in units if b.strip()], 'warnings':warnings}


def parse_documents(store,province=None,ocr=False,force=False):
    for r in store.selected(province):
        if not r['raw_path']: continue
        out=store.root/'text'/f"{r['digest']}.json"
        if out.exists() and not force and not ocr: continue
        try:
            data=parse_file(store.root/r['raw_path'],r['mime'],ocr); out.write_text(json.dumps(data,ensure_ascii=False),encoding='utf-8')
            print(f"[parse] {r['id']} units={len(data['units'])} warnings={data['warnings']}",flush=True)
        except Exception as exc: print(f"[parse error] {r['id']} {exc}",flush=True)


def chunks(units,limit=13000,overlap=2000):
    # Whole pages when possible; adjacent pages overlap for continued tables.
    prev=''
    for unit in units:
        body=unit['text']; pos=0; idx=0
        while pos<len(body):
            end=min(len(body),pos+limit)
            if end<len(body):
                nl=body.rfind('\n',pos+limit//2,end)
                if nl>pos: end=nl
            text=body[pos:end]; prefix=prev[-overlap:] if pos==0 else ''
            yield f"{unit['locator']} part {idx+1}", ('[PREVIOUS UNIT TAIL]\n'+prefix+'\n[CURRENT UNIT]\n' if prefix else '')+text
            if end==len(body): break
            pos=max(pos+1,end-overlap); idx+=1
        prev=body
