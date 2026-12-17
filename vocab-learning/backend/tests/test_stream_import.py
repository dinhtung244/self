import json
from threading import Event

import httpx
import pytest
from app.extraction import VocabularyStreamParser
from app import stream_import, pronunciation


def test_partial_json_objects_are_emitted_without_waiting_for_closing_array():
    parser=VocabularyStreamParser()
    assert parser.feed('{"vocabularies": [{"word": "first", "note": "a } brace and \\"')==[]
    rows=parser.feed(' quote", "meaning_vi":"một"}, {"word": "sec')
    assert rows[0]['word']=='first'
    assert parser.feed('ond", "meaning_vi":"hai"}]}')[0]['word']=='second'


def test_raw_batch_is_available_while_extractor_and_dictionary_are_still_running(monkeypatch):
    from app.db import Session, Document, Set, init_db
    init_db()
    extraction_gate, dictionary_gate=Event(),Event()
    def batches(_):
        yield [{'word':'hello','meaning_vi':'xin chào'} for _ in range(10)]
        extraction_gate.wait(3)
        yield [{'word':'world','meaning_vi':'thế giới'}]
    def enrich(rows):
        dictionary_gate.wait(3)
        return [{**row,'ipa':'/test/'} for row in rows]
    monkeypatch.setattr(stream_import,'extract_batches',batches)
    monkeypatch.setattr(stream_import,'enrich_for_import',enrich)
    with Session() as db:
        st=Set(user_id='test',title='Stream');db.add(st);db.flush()
        doc=Document(set_id=st.id,file_name='test.jpg',storage_path='test',status='processing',extracted_data=[])
        db.add(doc);db.commit();docid=doc.id;sid=st.id
    generator=stream_import.stream_document(docid,b'image')
    try:
        assert json.loads(next(generator))['type']=='started'
        event=json.loads(next(generator))
        assert event['type']=='rows' and len(event['rows'])==10
        assert event['rows'][0]['ipa_lookup']['status']=='pending'
        assert not extraction_gate.is_set() and not dictionary_gate.is_set()
        extraction_gate.set();dictionary_gate.set()
        events=[json.loads(line) for line in generator]
        assert events[-1]['document']['status']=='extracted'
        rows=events[-1]['document']['extracted_data']
        assert len(rows)==11 and all(r['ipa']=='/test/' for r in rows)
        assert len({r['_row_id'] for r in rows})==11
    finally:
        extraction_gate.set();dictionary_gate.set();generator.close()
        with Session() as db:db.delete(db.get(Set,sid));db.commit()


def test_interrupted_stream_keeps_partial_draft_and_can_be_confirmed(monkeypatch,tmp_path):
    import io
    from PIL import Image
    from fastapi.testclient import TestClient
    from app import main
    def batches(_):
        yield [{'word':'hello','meaning_vi':'xin chào'}]
        raise RuntimeError('AI dừng giữa chừng')
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(stream_import,'extract_batches',batches)
    monkeypatch.setattr(stream_import,'enrich_for_import',lambda rows:rows)
    image=io.BytesIO();Image.new('RGB',(20,20),'white').save(image,'PNG')
    with TestClient(main.app) as client:
        sid=client.post('/api/v1/sets',json={'title':'Partial test'}).json()['id']
        try:
            response=client.post(f'/api/v1/sets/{sid}/extractions/stream',files={'file':('test.png',image.getvalue(),'image/png')})
            assert response.status_code==200
            done=json.loads(response.text.splitlines()[-1])['document']
            assert done['status']=='partial' and done['extracted_data'][0]['word']=='hello'
            assert client.post(f'/api/v1/extractions/{done["id"]}/confirm',json={'items':[{'word':'hello','meaning_vi':'xin chào'}]}).status_code==200
        finally:client.delete('/api/v1/sets/'+sid)


def test_cmu_fallback_never_uses_unknown_words_or_phrases(monkeypatch):
    client=httpx.AsyncClient
    monkeypatch.setattr(pronunciation.httpx,'AsyncClient',lambda **kw:client(transport=httpx.MockTransport(lambda r:httpx.Response(404)),**kw))
    rows=pronunciation.fill_missing_ipa([{'word':'therapist','ipa':None},{'word':'qzxnonexistent','ipa':None}])
    assert rows[0]['ipa'] and rows[0]['ipa_lookup']['provider'].startswith('CMU')
    assert rows[1]['ipa'] is None
    assert pronunciation.cmu_ipa('made up expression') is None


def test_provider_stream_keeps_tail_batch_on_truncation(monkeypatch):
    from contextlib import contextmanager
    from app import extraction
    monkeypatch.setenv('AI_PROVIDER','openrouter')
    monkeypatch.setenv('OPENROUTER_API_KEY','private-test-key')
    content=json.dumps({'vocabularies':[{'word':str(i),'meaning_vi':'nghĩa'} for i in range(13)]})
    events=[{'choices':[{'delta':{'content':content},'finish_reason':None}]},
            {'choices':[{'delta':{},'finish_reason':'length'}]}]
    @contextmanager
    def stream(method,url,headers,json,timeout):
        assert json['stream'] is True
        body='\n'.join('data: '+__import__('json').dumps(e) for e in events)
        yield httpx.Response(200,text=body,request=httpx.Request('POST',url))
    monkeypatch.setattr(extraction.httpx,'stream',stream)
    result=extraction.extract_batches(b'image')
    assert len(next(result))==10
    assert len(next(result))==3
    with pytest.raises(RuntimeError,match='chưa đọc hết'):
        next(result)
