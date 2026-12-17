import os,tempfile,io,random
from pathlib import Path
os.environ['DEMO_MODE']='true'
_tmp=tempfile.TemporaryDirectory()
os.environ['DATABASE_URL']='sqlite:///'+str(Path(_tmp.name)/'test.sqlite3')
from fastapi.testclient import TestClient
from PIL import Image
from app.main import app
from app.security import current_user
from app.learning import generate,evaluate
from app import main
from app.db import DEMO
import pytest

WORDS=[{'word':'reluctant','meaning_vi':'miễn cưỡng','part_of_speech':'adj','example':'She was reluctant to leave.'},{'word':'resilient','meaning_vi':'kiên cường','part_of_speech':'adj','example':'She remained resilient.'},{'word':'curious','meaning_vi':'tò mò','part_of_speech':'adj','example':'He was curious.'},{'word':'abandon','meaning_vi':'từ bỏ','part_of_speech':'verb','example':'Do not abandon your plan.'}]
KINDS=['multiple_choice_en_vi','multiple_choice_vi_en','written','true_false','matching','fill_blank']
@pytest.fixture
def client():
    with TestClient(app) as c: yield c

def create(c):
    r=c.post('/api/v1/sets',json={'title':'Test'}); assert r.status_code==201,r.text
    id=r.json()['id']; r=c.post(f'/api/v1/sets/{id}/vocabularies',json={'items':WORDS});assert r.json()['added']==4,r.text
    return id

def test_full_workflow(client):
    id=create(client);p='/api/v1'
    assert client.get(f'{p}/sets/{id}').status_code==200
    assert client.post(f'{p}/sets/{id}/vocabularies',json={'items':WORDS}).json()['added']==0
    w=client.get(f'{p}/sets/{id}/flashcards').json()[0]
    assert client.put(f'{p}/sets/{id}/flashcard-progress',json={'direction':'en_vi','items':[{'vocabulary_id':w['id'],'status':'known'}]}).status_code==200
    assert client.get(f'{p}/sets/{id}/flashcards').json()[0]['status']=='known'
    assert client.get(f'{p}/sets/{id}/flashcards?direction=vi_en').json()[0]['status']=='unknown'
    q=client.post(f'{p}/sets/{id}/quiz-sessions',json={'question_count':20,'question_types':KINDS}).json()
    assert {x['type'] for x in q['questions']}==set(KINDS)
    assert all('answer' not in x for x in q['questions'])
    assert client.get(f'{p}/quiz-sessions/{q["id"]}/result').status_code==409
    r=client.post(f'{p}/quiz-sessions/{q["id"]}/submit',json={'answers':{}});assert r.status_code==200,r.text
    assert r.json()['score']==0
    answers={x['id']:x['answer'] for x in r.json()['questions']}
    assert client.post(f'{p}/quiz-sessions/{q["id"]}/submit',json={'answers':answers}).json()['score']==0
    retry=client.post(f'{p}/quiz-sessions/{q["id"]}/retry-incorrect').json();assert retry['total_questions']==q['total_questions']
    # Reconstruct correct answers from snapshots based on order; then check 100%.
    correct={new['id']:old['answer'][0] if isinstance(old['answer'],list) else old['answer'] for new,old in zip(retry['questions'],r.json()['questions'])}
    result=client.post(f'{p}/quiz-sessions/{retry["id"]}/submit',json={'answers':correct});assert result.json()['score']==100,result.text
    assert client.delete(f'{p}/sets/{id}').status_code==200
    assert client.get(f'{p}/quiz-sessions/{q["id"]}/result').json()['score']==0

def test_authz(client):
    id=create(client); p='/api/v1'; w=client.get(f'{p}/sets/{id}').json()['words'][0]
    q=client.post(f'{p}/sets/{id}/quiz-sessions',json={'question_count':1,'question_types':['written']}).json()
    app.dependency_overrides[current_user]=lambda:'11111111-1111-4111-8111-111111111111'
    try:
        assert client.get(f'{p}/sets/{id}').status_code==404
        assert client.delete(f'{p}/vocabularies/{w["id"]}').status_code==404
        assert client.get(f'{p}/quiz-sessions/{q["id"]}').status_code==404
    finally:app.dependency_overrides.clear()

def test_image_import_retry_and_confirm(client,monkeypatch,tmp_path):
    monkeypatch.chdir(tmp_path); id=create(client);p='/api/v1'
    monkeypatch.setattr(main,'enrich_for_import',lambda rows: rows)
    b=io.BytesIO();Image.new('RGB',(20,20),'white').save(b,'PNG')
    def fail(_):raise RuntimeError('temporary failure')
    monkeypatch.setattr(main,'extract',fail)
    d=client.post(f'{p}/sets/{id}/extractions',files={'file':('page.png',b.getvalue(),'image/png')}).json();assert d['status']=='failed',d
    monkeypatch.setattr(main,'extract',lambda _: [{'word':'new','meaning_vi':'mới','needs_review':False}])
    d=client.post(f'{p}/extractions/{d["id"]}/retry').json();assert d['status']=='extracted',d
    req={'items':[{'word':'new','meaning_vi':'mới'}]};r=client.post(f'{p}/extractions/{d["id"]}/confirm',json=req);assert r.json()['added']==1,r.text
    assert client.post(f'{p}/extractions/{d["id"]}/confirm',json=req).status_code==409
    assert client.delete(f'{p}/extractions/{d["id"]}').status_code==200
    assert any(w['word']=='new' and w['source_document_id'] is None for w in client.get(f'{p}/sets/{id}').json()['words'])
    assert client.post(f'{p}/sets/{id}/extractions',files={'file':('bad.jpg',b'not an image','image/jpeg')}).status_code==422

def test_generator_edges():
    words=[{'id':str(i),**w} for i,w in enumerate(WORDS)]
    assert generate(words[:1],{'question_count':5,'question_types':['multiple_choice_en_vi'],'shuffle_questions':True})==[]
    qs=generate(words,{'question_count':30,'question_types':KINDS,'shuffle_questions':True},random.Random(2))
    for q in qs:
        a=q['answer'][0] if isinstance(q['answer'],list) else q['answer'];assert evaluate(q,a)==1
        assert evaluate(q,None)==0
        if q['type']=='matching':
            k,v=next(iter(a.items()));assert evaluate(q,{k:v})==1/len(a)
    assert not generate([{'id':'1','word':'new','meaning_vi':'mới','example':'news'}],{'question_count':1,'question_types':['fill_blank'],'shuffle_questions':True})
