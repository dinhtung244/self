import hashlib
import hmac
import io
import json
import os
import tempfile
import time
from pathlib import Path

os.environ['DEMO_MODE'] = 'true'
_tmp = tempfile.TemporaryDirectory()
os.environ['DATABASE_URL'] = 'sqlite:///' + str(Path(_tmp.name) / 'mcp-test.sqlite3')

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from app.main import app
from app.security import current_user, DEMO_USER
from app import main
from app.db import Session, Document

SECRET = 'test-secret-' * 4
ROW = {'word': 'therapy', 'meaning_vi': 'trị liệu', 'part_of_speech': 'noun',
       'ipa': None, 'example': None, 'note': None, 'needs_review': False, 'review_reason': None}


@pytest.fixture
def setup(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('MCP_POC_ENABLED', 'true')
    monkeypatch.setenv('MCP_POC_USER_ID', DEMO_USER)
    monkeypatch.setenv('MCP_BRIDGE_SECRET', SECRET)
    # Prove the new pipeline never enters extraction or dictionary enrichment.
    def forbidden(*args, **kwargs):
        raise AssertionError('AI/dictionary provider called by MCP POC')
    monkeypatch.setattr(main, 'extract', forbidden)
    monkeypatch.setattr(main, 'enrich_for_import', forbidden)
    with TestClient(app) as client:
        sid = client.post('/api/v1/sets', json={'title': 'MCP POC'}).json()['id']
        image = io.BytesIO()
        Image.new('RGB', (50, 50), 'white').save(image, 'PNG')
        yield client, sid, image.getvalue()
        app.dependency_overrides.clear()
        client.delete('/api/v1/sets/' + sid)


def signed(method, path, body=b'', user=DEMO_USER, stamp=None):
    stamp = str(stamp or int(time.time()))
    message = '\n'.join([method, path, user, stamp, hashlib.sha256(body).hexdigest()])
    return {'x-vocab-user': user, 'x-vocab-time': stamp,
            'x-vocab-signature': hmac.new(SECRET.encode(), message.encode(), hashlib.sha256).hexdigest()}


def queue(client, sid, image):
    result = client.post(f'/api/v1/sets/{sid}/mcp-images', files={'file': ('notes.png', image, 'image/png')})
    assert result.status_code == 201, result.text
    return result.json()['id']


def test_image_to_draft_to_existing_review_confirmation(setup):
    client, sid, image = setup
    doc = queue(client, sid, image)
    assert client.get('/api/v1/sets/' + sid).json()['words'] == []
    listing = '/api/v1/mcp-poc/images'
    assert client.get(listing, headers=signed('GET', listing)).json()[0]['document_id'] == doc
    path = listing + '/' + doc
    response = client.get(path, headers=signed('GET', path))
    assert response.status_code == 200 and response.json()['mimeType'] == 'image/jpeg'
    draft_path = path + '/draft'
    body = json.dumps({'items': [ROW]}).encode()
    response = client.put(draft_path, content=body, headers={**signed('PUT', draft_path, body), 'Content-Type': 'application/json'})
    assert response.status_code == 200 and not response.json()['replayed']
    assert client.get('/api/v1/sets/' + sid).json()['words'] == []
    assert client.get('/api/v1/extractions/' + doc).json()['status'] == 'extracted'
    replay = client.put(draft_path, content=body, headers={**signed('PUT', draft_path, body), 'Content-Type': 'application/json'})
    assert replay.json()['replayed'] is True
    different = json.dumps({'items': [{**ROW, 'meaning_vi': 'khác'}]}).encode()
    assert client.put(draft_path, content=different, headers={**signed('PUT', draft_path, different), 'Content-Type': 'application/json'}).status_code == 409
    saved = {k: v for k, v in ROW.items() if k not in ('needs_review', 'review_reason')}
    assert client.post('/api/v1/extractions/' + doc + '/confirm', json={'items': [saved]}).status_code == 200
    assert len(client.get('/api/v1/sets/' + sid).json()['words']) == 1
    assert client.put(draft_path, content=body, headers={**signed('PUT', draft_path, body), 'Content-Type': 'application/json'}).status_code == 409


def test_bridge_rejects_unsigned_tampered_stale_and_foreign_requests(setup):
    client, sid, image = setup
    doc = queue(client, sid, image)
    path = '/api/v1/mcp-poc/images/' + doc
    assert client.get(path).status_code == 401
    assert client.get(path, headers={'x-vocab-user': DEMO_USER}).status_code == 401
    assert client.get(path, headers=signed('GET', path, stamp=int(time.time()) - 120)).status_code == 401
    assert client.get(path, headers=signed('GET', path, user='11111111-1111-4111-8111-111111111111')).status_code == 401
    wrong = signed('GET', path)
    wrong['x-vocab-signature'] = '0' * 64
    assert client.get(path, headers=wrong).status_code == 401
    body = json.dumps({'items': [ROW]}).encode()
    target = path + '/draft'
    assert client.put(target, content=body, headers={**signed('PUT', target, b'other'), 'Content-Type': 'application/json'}).status_code == 401


def test_user_isolation_feature_gate_and_non_mcp_documents(setup, monkeypatch):
    client, sid, image = setup
    doc = queue(client, sid, image)
    app.dependency_overrides[current_user] = lambda: '11111111-1111-4111-8111-111111111111'
    assert client.post(f'/api/v1/sets/{sid}/mcp-images', files={'file': ('notes.png', image)}).status_code == 403
    app.dependency_overrides.clear()
    with Session() as db:
        db.get(Document, doc).storage_path = 'not-a-mcp-image'
        db.commit()
    path = '/api/v1/mcp-poc/images/' + doc
    assert client.get(path, headers=signed('GET', path)).status_code == 404
    monkeypatch.setenv('MCP_POC_ENABLED', 'false')
    assert client.get(path, headers=signed('GET', path)).status_code == 404


def test_draft_strict_validation_and_missing_meaning_remains_reviewable(setup):
    client, sid, image = setup
    doc = queue(client, sid, image)
    path = '/api/v1/mcp-poc/images/' + doc + '/draft'
    for payload in [{'items': []}, {'items': [{**ROW, 'unexpected': True}]}, {'items': [{**ROW, 'word': 123}]}]:
        body = json.dumps(payload).encode()
        assert client.put(path, content=body, headers={**signed('PUT', path, body), 'Content-Type': 'application/json'}).status_code == 422
    body = json.dumps({'items': [{**ROW, 'meaning_vi': None}]}).encode()
    assert client.put(path, content=body, headers={**signed('PUT', path, body), 'Content-Type': 'application/json'}).status_code == 200
    assert client.get('/api/v1/extractions/' + doc).json()['extracted_data'][0]['needs_review'] is True


def test_oauth_client_cannot_escape_to_general_website_crud(monkeypatch):
    import base64
    import httpx
    from fastapi import HTTPException
    from app import security
    monkeypatch.setattr(security, 'DEMO', False)
    monkeypatch.setenv('SUPABASE_URL', 'https://auth.example.com')
    monkeypatch.setenv('SUPABASE_PUBLISHABLE_KEY', 'test-public')
    monkeypatch.setattr(security.httpx, 'get', lambda *a, **kw: httpx.Response(200, json={'id': DEMO_USER}))
    def bearer(claims):
        payload = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip('=')
        return 'Bearer header.' + payload + '.already-verified-by-auth'
    assert security.current_user(bearer({'sub': DEMO_USER})) == DEMO_USER
    with pytest.raises(HTTPException) as denied:
        security.current_user(bearer({'sub': DEMO_USER, 'client_id': 'mcp-client'}))
    assert denied.value.status_code == 403
