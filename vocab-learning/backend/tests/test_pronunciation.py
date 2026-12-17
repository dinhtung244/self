import io

import httpx
import pytest
from PIL import Image

from app import pronunciation


def mock_dictionary(monkeypatch, handler):
    client = httpx.AsyncClient
    monkeypatch.setattr(pronunciation.httpx, 'AsyncClient',
                        lambda **kwargs: client(transport=httpx.MockTransport(handler), **kwargs))


def test_fill_preserves_image_ipa_and_deduplicates(monkeypatch):
    calls = []
    def handler(request):
        calls.append(request.url.path)
        return httpx.Response(200, json=[{
            'phonetics': [{'audio': 'audio-only'}, {'text': '/həˈləʊ/'},
                          {'text': '/həˈloʊ/'}, {'text': '/həˈləʊ/'}],
            'sourceUrls': ['https://en.wiktionary.org/wiki/hello'],
            'license': {'name': 'CC BY-SA 3.0'}
        }])
    mock_dictionary(monkeypatch, handler)
    original = [{'word': 'hello', 'ipa': None}, {'word': ' HELLO ', 'ipa': ''},
                {'word': 'world', 'ipa': '/from-image/'}, {'word': None, 'ipa': None}]
    rows = pronunciation.fill_missing_ipa(original)
    assert len(calls) == 1
    assert original[0]['ipa'] is None
    assert rows[0]['ipa'] == rows[1]['ipa'] == '/həˈləʊ/'
    assert rows[0]['ipa_lookup']['variants'] == ['/həˈləʊ/', '/həˈloʊ/']
    assert rows[0]['ipa_lookup']['source_urls'] == ['https://en.wiktionary.org/wiki/hello']
    assert rows[2]['ipa'] == '/from-image/'
    assert rows[2]['ipa_lookup']['status'] == 'from_image'
    assert rows[3]['ipa_lookup']['status'] == 'missing_word'


@pytest.mark.parametrize('kind,expected',[
    ('404', 'not_found'), ('429', 'unavailable'), ('timeout', 'unavailable'),
    ('bad_json', 'unavailable'), ('audio_only', 'not_found')
])
def test_missing_ipa_and_dictionary_failure_leave_draft_usable(monkeypatch, kind, expected):
    def handler(request):
        if kind == 'timeout':
            raise httpx.ReadTimeout('timeout', request=request)
        if kind == 'bad_json':
            return httpx.Response(200, text='invalid JSON')
        if kind == 'audio_only':
            return httpx.Response(200, json=[{'phonetics': [{'audio': 'audio-only'}]}])
        return httpx.Response(int(kind))
    mock_dictionary(monkeypatch, handler)
    row = pronunciation.fill_missing_ipa([{'word': 'qzxnonexistent', 'meaning_vi': 'nghĩa', 'ipa': None}])[0]
    assert row['ipa'] is None
    assert row['meaning_vi'] == 'nghĩa'
    assert row['ipa_lookup']['status'] == expected


def test_import_draft_ipa_is_saved_through_confirmation(monkeypatch, tmp_path):
    monkeypatch.setenv('DEMO_MODE', 'true')
    monkeypatch.setenv('DATABASE_URL', 'sqlite:///' + str(tmp_path / 'ipa.sqlite3'))
    from fastapi.testclient import TestClient
    from app import main
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(main, 'extract', lambda _: [
        {'word': 'hello', 'meaning_vi': 'xin chào', 'ipa': None},
        {'word': 'world', 'meaning_vi': 'thế giới', 'ipa': '/image/'}
    ])
    mock_dictionary(monkeypatch, lambda _: httpx.Response(200, json=[{'phonetic': '/həˈləʊ/'}]))
    image = io.BytesIO()
    Image.new('RGB', (20, 20), 'white').save(image, 'PNG')
    with TestClient(main.app) as client:
        set_id = client.post('/api/v1/sets', json={'title': 'IPA test'}).json()['id']
        try:
            response = client.post(f'/api/v1/sets/{set_id}/extractions',
                                   files={'file': ('test.png', image.getvalue(), 'image/png')})
            assert response.status_code == 200, response.text
            draft = response.json()
            assert draft['status'] == 'extracted'
            assert draft['extracted_data'][0]['ipa'] == '/həˈləʊ/'
            assert draft['extracted_data'][1]['ipa'] == '/image/'
            # The editor submits only editable word fields, leaving lookup metadata in the draft.
            items = [{k: v for k, v in row.items() if k not in ('ipa_lookup', 'example_lookup')}
                     for row in draft['extracted_data']]
            response = client.post(f'/api/v1/extractions/{draft["id"]}/confirm', json={'items': items})
            assert response.status_code == 200, response.text
            words = client.get(f'/api/v1/sets/{set_id}').json()['words']
            assert [word['ipa'] for word in words] == ['/həˈləʊ/', '/image/']
        finally:
            assert client.delete(f'/api/v1/sets/{set_id}').status_code == 200
