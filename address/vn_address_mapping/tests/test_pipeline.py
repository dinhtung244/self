import asyncio
import json
from pathlib import Path

import httpx
import pytest
from bs4 import BeautifulSoup
from openpyxl import Workbook

from pipeline.core import Store, canonical_url, digest, key, now
from pipeline.download import Downloader, attached_urls, public_url
from pipeline.extract import extract_for_ward, extract_documents, match_names, metadata
from pipeline.inputs import code_string, import_inputs, native_links, urls_from
from pipeline.parse import expand_html_table, parse_file
from pipeline.scan_tables import ruled_tables


def catalog(store, old_names=('Thôn 1', 'Thôn 2'), new_names=('Thôn Tân Tiến',)):
    for version, names in [('old', old_names), ('new', new_names)]:
        store.execute('INSERT INTO wards VALUES(?,?,?,?,?,?,?,?,?,?)',
                      (version,version,'37','Tỉnh Ninh Bình','14089','Xã Xuân Trường','37-Test',1,1,'validated_code'))
        for i, name in enumerate(names):
            store.execute('INSERT INTO villages VALUES(?,?,?,?,?,?,?,?,?,?)',
                          (f'{version}:{i}',version,'37','14089','Xã Xuân Trường',name,key(name),'37-Test',i+2,str(i+1)))
    return store.ward_catalog('14089')[0]


def document():
    return dict(id=1,url='https://xuantruong.ninhbinh.gov.vn/source.pdf',final_url='',sha256='abc')


def parsed(rows=None, text=''):
    return {'units':[{'locator':'page 1','text':text,'tables':[{'index':1,'rows':rows}] if rows else []}]}


def test_unicode_orthography_and_numeric_boundaries():
    assert key('  THÔN   Hoà\u00a0Bình ') == key('Thôn Hòa Bình')
    assert key('Thôn Tiên') != key('Thôn Tiến')
    c=[{'id':str(i),'name':f'Thôn {i}'} for i in (1,10,11)]
    assert [x['id'] for x in match_names('Thôn 10 và Thôn 11',c)] == ['10','11']
    assert match_names('Văn bản số 1',c)==[]
    assert code_string(4,5)=='00004'
    assert code_string('004',5)=='00004'
    assert urls_from('Nguồn (https://example.org/wiki/A_(xã)).')==['https://example.org/wiki/A_(xã)']


def test_all_sheets_hyperlink_formula_text_and_resume(tmp_path):
    paths=[]
    for year in (2025,2026):
        wb=Workbook();ws=wb.active;ws.title='00';ws.append(['Mã','Tên']);ws.append([37,'Tỉnh Ninh Bình'])
        ws=wb.create_sheet('37-NinhBinh');ws.append([14089,'Xã Xuân Trường'])
        ws.append([None,None,1,'Thôn A','https://example.org/a.pdf'])
        ws['F2']='Tài liệu';ws['F2'].hyperlink='https://example.org/b.pdf'
        ws['G2']='=HYPERLINK("https://example.org/c.pdf","Nguồn")'
        wb.create_sheet('Ghi chú')['A1']='Văn bản bổ sung https://example.org/note.pdf'
        path=tmp_path/f'{year}.xlsx';wb.save(path);paths.append(path)
    assert native_links(paths[0])['37-NinhBinh']==[('F2','https://example.org/b.pdf')]
    store=Store(tmp_path/'work');original=[digest(p.read_bytes()) for p in paths]
    import_inputs(store,*paths);first=store.rows('SELECT COUNT(*) n FROM raw_rows')[0]['n']
    assert store.rows('SELECT COUNT(*) n FROM urls')[0]['n']==8
    assert {r['kind'] for r in store.rows('SELECT kind FROM urls')}=={'text','formula','hyperlink'}
    assert store.rows("SELECT COUNT(*) n FROM raw_rows WHERE sheet='Ghi chú'")[0]['n']==2
    import_inputs(store,*paths)
    assert store.rows('SELECT COUNT(*) n FROM raw_rows')[0]['n']==first
    assert [digest(p.read_bytes()) for p in paths]==original
    paths[0].write_bytes(b'changed')
    with pytest.raises(ValueError,match='Input changed'):import_inputs(store,*paths)


def test_no_inference_from_same_name(tmp_path):
    s=Store(tmp_path);w=catalog(s,('Thôn A',),('Thôn A',))
    assert extract_for_ward(s,document(),w,parsed(text='Danh mục gồm Thôn A.'))==[]
    m=extract_for_ward(s,document(),w,parsed(text='Giữ nguyên Thôn A.'))
    assert len(m)==1 and m[0].mapping_type=='unchanged'
    assert m[0].requires_review  # No final legal document/date.


def test_merge_table_page_continuation(tmp_path):
    s=Store(tmp_path);w=catalog(s)
    p=parsed([['STT','Thôn trước sắp xếp','Tên thôn sau sắp xếp'],['1','Thôn 1','Thôn Tân Tiến']])
    p['units'].append({'locator':'page 2','text':'','tables':[{'index':1,'rows':[['2','Thôn 2','Thôn Tân Tiến']]}]})
    mm=extract_for_ward(s,document(),w,p)
    assert len(mm)==2 and 'page 2' in mm[1].source_page
    assert all(m.mapping_type=='merge' for m in mm)
    p=parsed([['STT','Thôn trước sắp xếp','Tên thôn sau sắp xếp'],['1','Thôn 1 và Thôn 2','Thôn Tân Tiến']])
    mm=extract_for_ward(s,document(),w,p)
    assert len(mm)==2 and all(m.mapping_type=='merge' for m in mm)
    assert all(m.requires_review for m in mm)


def test_legal_prose_partial_and_split(tmp_path):
    s=Store(tmp_path);w=catalog(s,('Thôn A',),('Thôn B','Thôn C'))
    mm=extract_for_ward(s,document(),w,parsed(text='Chia toàn bộ Thôn A thành Thôn B và Thôn C.'))
    assert len(mm)==2 and all(m.mapping_type=='split' for m in mm)
    mm=extract_for_ward(s,document(),w,parsed(text='Sáp nhập một phần Thôn A thành Thôn B.'))
    assert len(mm)==1 and mm[0].mapping_type=='partial'


def test_reverse_order_legal_prose_and_compact_number_list(tmp_path):
    s=Store(tmp_path);w=catalog(s)
    mm=extract_for_ward(s,document(),w,parsed(text='Thành lập Thôn Tân Tiến trên cơ sở sáp nhập toàn bộ Thôn 1, 2.'))
    assert len(mm)==2 and all(m.mapping_type=='merge' for m in mm)
    assert all(m.scope_detail=='whole' for m in mm)
    assert all('Thôn 1, 2' in m.evidence for m in mm)


def test_mixed_whole_and_household_subset(tmp_path):
    s=Store(tmp_path);w=catalog(s,('Thôn A','Thôn B'),('Thôn C',))
    mm=extract_for_ward(s,document(),w,parsed(text='NGHỊ QUYẾT\nSố: 12/NQ-HĐND\nSắp xếp toàn bộ Thôn A và 35 hộ gia đình của nhóm 2 Thôn B thành Thôn C. Có hiệu lực ngày 01/07/2026.'))
    scopes={m.old_village_name:m.scope_detail for m in mm}
    assert scopes=={'Thôn A':'whole','Thôn B':'partial'}
    assert next(m for m in mm if m.old_village_name=='Thôn B').mapping_type=='partial'
    assert next(m for m in mm if m.old_village_name=='Thôn B').requires_review
    assert not next(m for m in mm if m.old_village_name=='Thôn A').requires_review


def test_many_to_many_not_cartesian_product(tmp_path):
    s=Store(tmp_path);w=catalog(s,('Thôn A','Thôn B'),('Thôn C','Thôn D'))
    p=parsed([['Thôn cũ','Thôn mới'],['Thôn A, Thôn B','Thôn C, Thôn D']])
    assert extract_for_ward(s,document(),w,p)==[]
    assert s.rows("SELECT * FROM issues WHERE reason='ambiguous_many_to_many_table'")


def test_duplicate_catalog_names_require_review(tmp_path):
    s=Store(tmp_path);w=catalog(s,('Thôn A','Thôn A'),('Thôn B',))
    p=parsed(text='NGHỊ QUYẾT\nSố: 12/NQ-HĐND\nSáp nhập toàn bộ Thôn A thành Thôn B. Có hiệu lực ngày 01/07/2026.')
    mm=extract_for_ward(s,document(),w,p)
    assert len(mm)==2 and all(m.requires_review for m in mm)
    assert all('duplicate_name_in_ward_catalog' in m.notes for m in mm)


def test_proposal_does_not_become_final_from_cited_resolution():
    p=parsed(text='PHƯƠNG ÁN\nSố: 5/PA-UBND\nCăn cứ Nghị quyết số 12/NQ-HĐND, dự kiến sắp xếp các thôn.')
    assert metadata(p)['document_status']=='proposal'
    assert metadata(parsed(text='Phương án sắp xếp thôn tại Giao Ninh\nNội dung'))['document_status']=='proposal'
    assert metadata(parsed(text='Hội nghị công bố nghị quyết sắp xếp thôn'))['document_status']=='official_announcement'


def test_effective_date_uses_operating_clause_after_cited_date():
    p=parsed(text='NGHỊ QUYẾT\nSố: 12/NQ-HĐND\nCăn cứ luật có hiệu lực ngày 01/07/2025.\nĐiều 3. Có hiệu lực kể từ ngày 01 tháng 7 năm 2026.')
    assert metadata(p)['effective_date']=='2026-07-01'


def test_changed_source_invalidates_old_extraction_checkpoint(tmp_path):
    s=Store(tmp_path);catalog(s,('Thôn A',),('Thôn B','Thôn C'))
    did=s.enqueue('https://xuantruong.ninhbinh.gov.vn/source.pdf','37','14089')
    for target,sha in [('B','source1'),('C','source2')]:
        p=parsed(text=f'Đổi tên Thôn A thành Thôn {target}.')
        (s.root/'text'/(sha+'.json')).write_text(json.dumps(p))
        s.update_doc(did,state='parsed',sha256=sha,mime='pdf',path='raw/'+sha+'.pdf')
        extract_documents(s)
        rows=s.rows('SELECT payload FROM mappings')
        assert len(rows)==1
        assert json.loads(rows[0]['payload'])['new_village_name']=='Thôn '+target


def test_html_rowspan_geometry_only():
    table=BeautifulSoup('<table><tr><td rowspan="2">A</td><td>B</td></tr><tr><td>C</td></tr></table>','html.parser').table
    assert expand_html_table(table)==[['A','B'],['A','C']]


def test_scan_merged_cell_requires_absent_raster_border():
    from PIL import Image,ImageDraw
    image=Image.new('RGB',(1000,400),'white');draw=ImageDraw.Draw(image)
    for x in (50,130,500,950):draw.line((x,50,x,350),fill='black',width=2)
    for y in (50,100,260,350):draw.line((50,y,950,y),fill='black',width=2)
    draw.line((50,180,500,180),fill='black',width=2)
    def line(text,x,y):return dict(text=text,x=x/1000,y=y/400,width=.08,height=.025)
    lines=[line('STT',70,65),line('Thôn cũ',200,65),line('Thôn mới',650,65),
           line('Thôn A',200,130),line('Thôn B',200,210),line('Thôn Tân',650,170),
           line('Thôn C',200,290),line('Thôn D',650,290)]
    table=ruled_tables(image,lines)[0]
    assert table['rows'][1][2]=='Thôn Tân' and table['rows'][2][2]=='Thôn Tân'
    assert table['rows'][3][2]=='Thôn D'
    assert table['recovered_merged_cells']


def test_url_dedup_and_private_url_rejection(tmp_path):
    s=Store(tmp_path)
    a=s.enqueue('https://example.org/a?utm_source=x&id=2#top','37','14089')
    b=s.enqueue('https://example.org/a?id=2','37','13918')
    assert a==b and len(s.rows('SELECT * FROM scopes'))==2
    for url in ('http://127.0.0.1/a','http://192.168.1.1/a','file:///tmp/a','https://x.local/a','https://u:p@example.org/a'):
        assert not public_url(url)
    assert public_url('https://example.gov.vn/a.pdf')
    links=attached_urls(b'<nav><a href="/menu.pdf">x</a></nav><iframe src="/legal.pdf"></iframe><a href="/loaivb/1">x</a>', 'https://example.gov.vn/post')
    assert links==['https://example.gov.vn/legal.pdf']  # Raw fallback must not restore nav links.
    assert attached_urls(b'<body>Viewer</body>','https://example.gov.vn/viewer?file=https%3A%2F%2Fexample.gov.vn%2Flegal.pdf')==['https://example.gov.vn/legal.pdf']


def test_robots_404_allows_but_explicit_disallow_stops(tmp_path):
    async def run():
        s=Store(tmp_path);d=Downloader(s,delay=1)
        async def unavailable(url,**kwargs):return url,404,'text/plain',b'', ''
        d.get=unavailable
        assert (await d.robots('https://example.org/a'))[0]
        s.execute('INSERT OR REPLACE INTO robots VALUES(?,?,?,?,?)',('blocked.org',200,'User-agent: *\nDisallow: /private/',now(),''))
        assert not (await d.robots('https://blocked.org/private/a.pdf'))[0]
        assert (await d.robots('https://blocked.org/public/a.pdf'))[0]
        await d.close()
    asyncio.run(run())


def test_transient_read_error_is_retried(tmp_path,monkeypatch):
    async def no_wait(*args):pass
    monkeypatch.setattr('pipeline.download.asyncio.sleep',no_wait)
    async def run():
        d=Downloader(Store(tmp_path));calls=[]
        async def allowed(url):return True,'test_robots',1
        d.robots=allowed
        async def handler(request):
            calls.append(request.url)
            if len(calls)<3:raise httpx.ReadError('transient',request=request)
            return httpx.Response(200,content=b'%PDF-1.7',headers={'content-type':'application/pdf'})
        await d.client.aclose();d.client=httpx.AsyncClient(transport=httpx.MockTransport(handler))
        result=await d.get('https://example.gov.vn/document.pdf')
        assert result[1]==200 and len(calls)==3
        await d.close()
    asyncio.run(run())
