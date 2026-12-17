import httpx
import pytest
from app import examples, pronunciation
from app.schemas import WordInput


def dictionary(monkeypatch, meanings, status=200):
    client = httpx.AsyncClient
    def handler(request):
        return httpx.Response(status, json=[{'word': 'book', 'phonetic': '/bʊk/',
            'sourceUrls': ['https://en.wiktionary.org/wiki/book'],
            'license': {'name': 'CC BY-SA 3.0'}, 'meanings': meanings}])
    monkeypatch.setattr(pronunciation.httpx, 'AsyncClient',
        lambda **kw: client(transport=httpx.MockTransport(handler), **kw))


def row(**kw):
    return {'word':'book','meaning_vi':'đặt chỗ','part_of_speech':'(v.)','ipa':None,'example':None,**kw}


def meanings():
    return [{'partOfSpeech':'noun','definitions':[{'definition':'A written work.','example':'I read a book.'}]},
            {'partOfSpeech':'verb','definitions':[{'definition':'To reserve.','example':'Book a room.'}]}]


@pytest.mark.parametrize('raw,expected',[('n.','noun'),('(v)','verb'),('a','adjective'),('adj.','adjective'),('adv','adverb'),('n/v','n/v')])
def test_pos_normalization(raw,expected):
    assert examples.normalize_pos(raw)==expected


def test_single_sense_skips_llm_and_preserves_image_example(monkeypatch):
    dictionary(monkeypatch,meanings())
    monkeypatch.setattr(examples,'choose_senses',lambda _:pytest.fail('Single sense must not use LLM'))
    result=examples.enrich_vocabulary([row(),row(example='My handwritten sentence.')])
    assert result[0]['part_of_speech']=='verb'
    assert result[0]['example']=='Book a room.'
    assert result[0]['example_source']['method']=='automatic'
    assert result[0]['ipa']=='/bʊk/'
    assert result[1]['example']=='My handwritten sentence.'
    assert 'example_source' not in result[1]


def test_multiple_senses_keep_missing_examples_and_use_selected_id(monkeypatch):
    data=meanings();data[1]['definitions'].append({'definition':'To register a penalty.'})
    dictionary(monkeypatch,data)
    def choose(jobs):
        assert len(jobs[0]['candidates'])==2
        return {0:'0',1:'1',2:'invented'}
    monkeypatch.setattr(examples,'choose_senses',choose)
    result=examples.enrich_vocabulary([row(),row(),row()])
    assert result[0]['example']=='Book a room.'
    assert result[0]['example_source']['method']=='llm_selected'
    assert result[1]['example'] is None
    assert result[1]['example_lookup']['status']=='no_example'
    assert result[2]['example'] is None


@pytest.mark.parametrize('pos,status',[('n/v','missing_pos'),(None,'missing_pos'),('adverb','not_found')])
def test_unknown_or_unmatched_pos_is_not_guessed(monkeypatch,pos,status):
    dictionary(monkeypatch,meanings())
    monkeypatch.setattr(examples,'choose_senses',lambda _:pytest.fail('No matching POS'))
    result=examples.enrich_vocabulary([row(part_of_speech=pos)])[0]
    assert result['example'] is None
    assert result['example_lookup']['status']==status


@pytest.mark.parametrize('status',[404,429,500])
def test_dictionary_errors_leave_extraction_usable(monkeypatch,status):
    dictionary(monkeypatch,[],status)
    result=examples.enrich_vocabulary([row()])[0]
    assert result['example'] is None
    assert result['word']=='book'


def test_source_removed_if_example_or_meaning_changed(monkeypatch):
    dictionary(monkeypatch,meanings())
    enriched=examples.enrich_vocabulary([row()])[0]
    payload={k:v for k,v in enriched.items() if k in WordInput.model_fields}
    assert WordInput(**payload).example_source.method=='automatic'
    assert WordInput(**{**payload,'example':'My edited sentence.'}).example_source is None
    assert WordInput(**{**payload,'meaning_vi':'quyển sách'}).example_source is None


def test_llm_returns_ids_only_and_failures_do_not_escape(monkeypatch):
    monkeypatch.setenv('OPENROUTER_API_KEY','secret-test-only')
    jobs=[{'row_id':0,'word':'book','meaning_vi':'đặt chỗ','part_of_speech':'verb',
           'candidates':[{'sense_id':'0','definition':'To reserve.'}]}]
    def fake(url,headers,json,timeout):
        assert headers['Authorization']=='Bearer secret-test-only'
        assert json['response_format']['json_schema']['schema']['properties'].keys()=={'selections'}
        return httpx.Response(200,request=httpx.Request('POST',url),json={'choices':[{'finish_reason':'stop','message':{'content':'{"selections":[{"row_id":0,"sense_id":"0"}],"example":"invented"}'}}]})
    monkeypatch.setattr(examples.httpx,'post',fake)
    assert examples.choose_senses(jobs)=={0:'0'}
    monkeypatch.setattr(examples.httpx,'post',lambda *a,**kw:httpx.Response(402,request=httpx.Request('POST','https://openrouter.ai/api/v1/chat/completions')))
    assert examples.choose_senses(jobs)=={}


def test_save_and_edit_example_provenance(monkeypatch,tmp_path):
    from fastapi.testclient import TestClient
    from app import main
    monkeypatch.chdir(tmp_path)
    dictionary(monkeypatch,meanings())
    enriched=examples.enrich_vocabulary([row()])[0]
    payload={k:v for k,v in enriched.items() if k in WordInput.model_fields}
    with TestClient(main.app) as c:
        sid=c.post('/api/v1/sets',json={'title':'Source test'}).json()['id']
        try:
            r=c.post(f'/api/v1/sets/{sid}/vocabularies',json={'items':[payload]})
            assert r.status_code==200,r.text
            saved=c.get(f'/api/v1/sets/{sid}').json()['words'][0]
            assert saved['example_source']['definition']=='To reserve.'
            edited=c.patch('/api/v1/vocabularies/'+saved['id'],json={**payload,'example':'Edited by user.'})
            assert edited.status_code==200,edited.text
            assert edited.json()['example_source'] is None
        finally:c.delete('/api/v1/sets/'+sid)


def test_existing_database_migration_preserves_data_and_is_repeatable(monkeypatch):
    from sqlalchemy import create_engine, text, inspect
    from app import db
    engine=create_engine('sqlite:///:memory:')
    monkeypatch.setattr(db,'engine',engine)
    monkeypatch.setattr(db,'SQLITE',True)
    try:
        with engine.begin() as c:
            c.execute(text('CREATE TABLE vocabularies (id TEXT PRIMARY KEY, example TEXT)'))
            c.execute(text("INSERT INTO vocabularies VALUES ('existing','Keep my example.')"))
        db.migrate_example_source()
        db.migrate_example_source()
        assert 'example_source' in {col['name'] for col in inspect(engine).get_columns('vocabularies')}
        with engine.connect() as c:
            assert c.execute(text('SELECT example, example_source FROM vocabularies')).one()==('Keep my example.',None)
    finally:engine.dispose()


def test_import_confirmation_keeps_source_after_image_deleted(monkeypatch,tmp_path):
    monkeypatch.setenv('AUTO_DICTIONARY_EXAMPLES','true')
    import io
    from PIL import Image
    from fastapi.testclient import TestClient
    from app import main
    monkeypatch.chdir(tmp_path)
    dictionary(monkeypatch,meanings())
    monkeypatch.setattr(main,'extract',lambda _: [row()])
    image=io.BytesIO();Image.new('RGB',(20,20),'white').save(image,'PNG')
    with TestClient(main.app) as c:
        sid=c.post('/api/v1/sets',json={'title':'Confirm source'}).json()['id']
        try:
            r=c.post(f'/api/v1/sets/{sid}/extractions',files={'file':('test.png',image.getvalue(),'image/png')})
            assert r.status_code==200,r.text
            draft=r.json();item={k:v for k,v in draft['extracted_data'][0].items() if k in WordInput.model_fields}
            assert item['example']=='Book a room.'
            r=c.post(f'/api/v1/extractions/{draft["id"]}/confirm',json={'items':[item]})
            assert r.status_code==200,r.text
            assert c.delete(f'/api/v1/extractions/{draft["id"]}').status_code==200
            saved=c.get(f'/api/v1/sets/{sid}').json()['words'][0]
            assert saved['source_document_id'] is None
            assert saved['example_source']['definition']=='To reserve.'
            assert saved['example_source']['source_urls']==['https://en.wiktionary.org/wiki/book']
        finally:c.delete('/api/v1/sets/'+sid)


def test_import_disables_dictionary_examples_by_default(monkeypatch):
    monkeypatch.delenv('AUTO_DICTIONARY_EXAMPLES', raising=False)
    data=meanings()
    data[1]['definitions'].append({'definition':'Another meaning.', 'example':'Another example.'})
    dictionary(monkeypatch,data)
    monkeypatch.setattr(examples,'choose_senses',lambda _:pytest.fail('Default import must not call AI to choose examples'))
    result=examples.enrich_for_import([row(),row(example='Sentence from my notebook.')])
    assert result[0]['ipa']=='/bʊk/'
    assert result[0]['example'] is None
    assert 'example_lookup' not in result[0]
    assert 'example_source' not in result[0]
    assert result[1]['example']=='Sentence from my notebook.'
