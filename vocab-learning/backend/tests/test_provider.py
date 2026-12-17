import os
os.environ.setdefault('DEMO_MODE','true')
os.environ.setdefault('DATABASE_URL','sqlite:///:memory:')
from app import extraction
import httpx
import pytest

def test_gemini_request_and_parse(monkeypatch):
    monkeypatch.setenv('AI_PROVIDER','gemini')
    monkeypatch.setenv('GEMINI_API_KEY','test-only')
    monkeypatch.setenv('GEMINI_MODEL','test-model')
    def fake(url,headers,json,timeout):
        assert url.endswith('test-model:generateContent')
        assert headers['x-goog-api-key']=='test-only'
        assert json['contents'][0]['parts'][1]['inlineData']['mimeType']=='image/jpeg'
        assert json['generationConfig']['responseMimeType']=='application/json'
        return httpx.Response(200,json={'candidates':[{'content':{'parts':[{'text':'{"vocabularies":[{"word":"test","meaning_vi":"kiểm tra","needs_review":false}]}'}]}}]})
    monkeypatch.setattr(extraction.httpx,'post',fake)
    assert extraction.extract(b'image')[0]['word']=='test'

def test_openrouter_request_and_parse(monkeypatch):
    monkeypatch.setenv('AI_PROVIDER','openrouter')
    monkeypatch.setenv('OPENROUTER_API_KEY','test-only')
    monkeypatch.setenv('OPENROUTER_MODEL','test-vision-model')
    def fake(url,headers,json,timeout):
        assert url=='https://openrouter.ai/api/v1/chat/completions'
        assert headers['Authorization']=='Bearer test-only'
        assert json['model']=='test-vision-model'
        assert json['messages'][0]['content'][1]['image_url']['url']=='data:image/jpeg;base64,aW1hZ2U='
        assert json['response_format']['json_schema']['strict'] is True
        assert json['provider']['require_parameters'] is True
        return httpx.Response(200,json={'choices':[{'finish_reason':'stop','message':{'content':'{"vocabularies":[{"word":"test","meaning_vi":"kiểm tra","needs_review":false}]}'}}]})
    monkeypatch.setattr(extraction.httpx,'post',fake)
    assert extraction.extract(b'image')[0]['meaning_vi']=='kiểm tra'

@pytest.mark.parametrize('status',[401,402,429,500])
def test_openrouter_error_does_not_expose_key(monkeypatch,status):
    monkeypatch.setenv('AI_PROVIDER','openrouter')
    monkeypatch.setenv('OPENROUTER_API_KEY','private-test-key')
    monkeypatch.setattr(extraction.httpx,'post',lambda *a,**kw: httpx.Response(status,json={'error':{'message':'private-test-key'}}))
    with pytest.raises(RuntimeError) as error:
        extraction.extract(b'image')
    assert str(status) in str(error.value)
    assert 'private-test-key' not in str(error.value)

@pytest.mark.parametrize('body',[
    {'choices':[]},
    {'choices':[{'finish_reason':'stop','message':{'content':'not json'}}]},
    {'choices':[{'finish_reason':'length','message':{'content':'{"vocabularies":[]}'}}]},
])
def test_openrouter_rejects_invalid_or_incomplete_output(monkeypatch,body):
    monkeypatch.setenv('AI_PROVIDER','openrouter')
    monkeypatch.setenv('OPENROUTER_API_KEY','test-only')
    monkeypatch.setattr(extraction.httpx,'post',lambda *a,**kw: httpx.Response(200,json=body))
    with pytest.raises(RuntimeError,match='đúng định dạng'):
        extraction.extract(b'image')
