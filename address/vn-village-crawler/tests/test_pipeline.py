import json
import httpx
from crawler.storage import Store, name_key, read_csv
from crawler.fetch import Fetcher, collect, allowed, attachments
from crawler.parse import parse_documents, chunks
from crawler.extract import Mapping, Result, extract_documents, validate
from crawler.report import export
from crawler.discover import load_wards

HTML='''<html><body><h1>Nghị quyết 01/NQ-HĐND</h1><p>Xã Thử Nghiệm</p><p>Sáp nhập toàn bộ Thôn A vào Thôn B để thành lập Thôn C.</p><p>Chuyển một phần Thôn D vào Thôn E.</p><p>Chuyển phần còn lại Thôn D vào Thôn F.</p><a href="/attachment.pdf">Phụ lục</a></body></html>'''

def item(old,new,evidence,relation='whole',**kw):
    return Mapping(ward='Xã Thử Nghiệm',old_ward=None,old_village=old,new_village=new,relation=relation,scope_detail=None,document_status='final_resolution',document_number='01/NQ-HĐND',effective_date=None,evidence=evidence,**kw)

def test_validation():
    x=item('Thôn 1','Thôn 2','Thôn 10 → Thôn 2')
    assert 'old_village_not_in_evidence' in validate(x,x.evidence)
    y=item('Thôn A','Thôn C','Thôn A → Thôn C')
    assert 'evidence_not_verbatim' in validate(y,'Thôn A và Thôn B')
    assert validate(y,y.evidence)==[]

def test_pipeline(tmp_path,monkeypatch):
    store=Store(tmp_path); url='https://test.gov.vn/a.html'; store.enqueue('Tỉnh Thử','Xã Thử Nghiệm',url)
    def handler(r):
        if r.url.path=='/robots.txt': return httpx.Response(200,text='User-agent: *\nAllow: /')
        return httpx.Response(200,content=HTML.encode(),headers={'content-type':'text/html; charset=utf-8'})
    fetcher=Fetcher(client=httpx.Client(transport=httpx.MockTransport(handler))); monkeypatch.setattr(fetcher,'pace',lambda *a: None)
    collect(store,fetcher,limit=1,depth=1); assert len(store.selected())==2; assert store.selected()[0]['state']=='downloaded'
    parse_documents(store)
    def fake(*args):
        return Result(mappings=[item('Thôn A','Thôn C','Sáp nhập toàn bộ Thôn A vào Thôn B để thành lập Thôn C.'),item('Thôn D','Thôn E','Chuyển một phần Thôn D vào Thôn E.','partial'),item('Thôn D','Thôn F','Chuyển phần còn lại Thôn D vào Thôn F.','remainder'),item('Thôn X','Thôn Y','fake')])
    assert extract_documents(store,caller=fake)==1
    assert extract_documents(store,caller=fake)==0
    export(store,[{'ward_code':'12345','province':'Tỉnh Thử','ward':'Xã Thử Nghiệm'}]); data=read_csv(tmp_path/'exports'/'mapping_candidates.csv')
    assert len(data)==4; assert sum(x['multiple_candidates']=='True' for x in data)==2; assert sum(x['review_status']=='rejected' for x in data)==1
    assert all(x['requires_detail_or_review']=='True' for x in data)

def test_allowlist():
    assert allowed('https://a.gov.vn/file.pdf') and not allowed('https://gov.vn.evil.com/x') and not allowed('https://user@a.gov.vn/x')
    assert attachments(HTML.encode(),'https://test.gov.vn/a.html')==['https://test.gov.vn/attachment.pdf']

def test_catalog(tmp_path):
    p=tmp_path/'wards.csv'; p.write_text('ma_xa,ten,loai,ten_tinh\n00004,Hoàn Kiếm,Phường,Hà Nội\n',encoding='utf-8'); assert load_wards(p)[0]['ward_code']=='00004'

def test_chunks():
    units=[{'locator':'page 1','text':'A'*100},{'locator':'page 2','text':'B'*100}]; c=list(chunks(units,limit=60,overlap=10)); assert len(c)==4 and '[PREVIOUS UNIT TAIL]' in c[2][1]

def test_document_formats(tmp_path):
    from crawler.parse import parse_file
    import fitz
    from docx import Document
    from openpyxl import Workbook
    p=tmp_path/'sample.pdf'; d=fitz.open(); page=d.new_page(); page.insert_text((50,50),'Village A and Village B merge into Village C. This is a synthetic test.'); d.save(p); d.close()
    assert 'Village C' in parse_file(p,'pdf')['units'][0]['text']
    p=tmp_path/'sample.docx'; d=Document(); d.add_paragraph('Phuong an'); t=d.add_table(rows=1,cols=2); t.cell(0,0).text='Thôn A'; t.cell(0,1).text='Thôn B'; d.save(p)
    assert 'Thôn A | Thôn B' in parse_file(p,'docx')['units'][0]['text']
    p=tmp_path/'sample.xlsx'; w=Workbook(); w.active.append(['Thôn A','Thôn B']); w.save(p); w.close()
    assert 'Thôn A | Thôn B' in parse_file(p,'xlsx')['units'][0]['text']


def test_ingest_cli(tmp_path):
    from crawler.__main__ import main
    p=tmp_path/'a.html'; p.write_text(HTML,encoding='utf-8'); work=tmp_path/'work'
    main(['--work',str(work),'ingest','--province','Ninh Bình','--ward','Xã Thử Nghiệm','--url','https://test.gov.vn/a.html','--file',str(p)])
    main(['--work',str(work),'parse']); main(['--work',str(work),'export'])
    assert read_csv(work/'exports'/'documents.csv')[0]['parse_status']=='parsed'
