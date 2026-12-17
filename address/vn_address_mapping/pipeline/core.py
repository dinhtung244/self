from __future__ import annotations

import csv
import hashlib
import json
import logging
import re
import sqlite3
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic import BaseModel, ConfigDict

ROOT = Path(__file__).resolve().parents[1]
LOG = logging.getLogger('mapping')
PARSER_VERSION = '2026.12.05.2'
EXTRACT_VERSION = '2026.12.05.10'
PREFIX = r'(?:tổ dân phố|khu phố|khu vực|tổ phố|thôn|xóm|ấp|bản|buôn|bon|khóm|làng|tdp|tổ)'
POC = ['14089', '14746', '13918', '14212']


def now():
    return datetime.now(timezone.utc).isoformat()


def norm(value):
    return ' '.join(unicodedata.normalize('NFC', str(value or '')).replace('\xa0', ' ').split()).casefold()


def key(value):
    text = norm(value)
    # Equivalent Vietnamese orthography; do not remove tones (Tiên != Tiến).
    for a, b in [('hoà', 'hòa'), ('hoá', 'hóa'), ('hoả', 'hỏa'), ('hoạ', 'họa'),
                 ('thuỷ', 'thủy'), ('thuỵ', 'thụy'), ('huỷ', 'hủy'), ('quý', 'quí')]:
        text = text.replace(a, b)
    text = re.sub(r'^' + PREFIX + r'\s+', '', text)
    text = re.sub(r'^số\s+', '', text)
    if re.fullmatch(r'\d+', text):
        text = str(int(text))
    return text


def area_key(value):
    return key(re.sub(r'^(?:thành phố|tỉnh|phường|xã|đặc khu|tp\.)\s+', '', norm(value)))


def digest(data):
    return hashlib.sha256(data).hexdigest()


def canonical_url(url):
    p = urlsplit(url.strip())
    query = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True)
             if not k.casefold().startswith('utm_') and k not in ('fbclid',)]
    return urlunsplit((p.scheme.casefold(), p.netloc.casefold(), p.path or '/', urlencode(query), ''))


def json_text(obj):
    return json.dumps(obj, ensure_ascii=False, default=str, sort_keys=True)


def csv_write(path, rows, fields):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('w', encoding='utf-8-sig', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction='ignore')
        writer.writeheader()
        for row in rows:
            writer.writerow({k: ("'" + v if isinstance(v, str) and v.lstrip().startswith(('=', '+', '-', '@')) else v)
                             for k, v in row.items()})


class Mapping(BaseModel):
    model_config = ConfigDict(extra='forbid')
    province_code: str
    province_name: str
    ward_code: str
    ward_name: str
    old_village_id: str
    new_village_id: str
    old_village_name: str
    new_village_name: str
    mapping_type: Literal['unchanged', 'renamed', 'merge', 'split', 'partial', 'unknown']
    scope_detail: str = ''
    document_number: str = ''
    document_status: str
    effective_date: str = ''
    source_url: str
    source_page: str
    evidence: str
    verification_status: str
    requires_review: bool = True
    notes: str = ''
    document_id: int
    document_sha256: str
    extraction_method: str


class Store:
    def __init__(self, root=None):
        self.root = Path(root or ROOT / 'work')
        self.root.mkdir(parents=True, exist_ok=True)
        for sub in ('raw', 'text', 'logs', 'previews', 'by_province'):
            (self.root / sub).mkdir(exist_ok=True)
        self.db = sqlite3.connect(self.root / 'state.sqlite3', timeout=60)
        self.db.row_factory = sqlite3.Row
        self.db.executescript('''
        PRAGMA journal_mode=WAL;
        PRAGMA foreign_keys=ON;
        CREATE TABLE IF NOT EXISTS inputs(version TEXT PRIMARY KEY,path TEXT,sha256 TEXT,imported TEXT);
        CREATE TABLE IF NOT EXISTS raw_rows(version TEXT,sheet TEXT,row_no INTEGER,payload TEXT,PRIMARY KEY(version,sheet,row_no));
        CREATE TABLE IF NOT EXISTS wards(id TEXT PRIMARY KEY,version TEXT,province_code TEXT,province_name TEXT,ward_code TEXT,ward_name TEXT,sheet TEXT,row_no INTEGER,code_valid INTEGER,join_method TEXT);
        CREATE INDEX IF NOT EXISTS ward_version_code ON wards(version,ward_code);
        CREATE TABLE IF NOT EXISTS villages(id TEXT PRIMARY KEY,version TEXT,province_code TEXT,ward_code TEXT,ward_name TEXT,name TEXT,name_key TEXT,sheet TEXT,row_no INTEGER,ordinal TEXT);
        CREATE INDEX IF NOT EXISTS village_scope ON villages(version,province_code,ward_code);
        CREATE TABLE IF NOT EXISTS urls(id INTEGER PRIMARY KEY,version TEXT,province_code TEXT,ward_code TEXT,sheet TEXT,cell TEXT,url TEXT,canonical TEXT,kind TEXT,UNIQUE(version,sheet,cell,url));
        CREATE TABLE IF NOT EXISTS documents(id INTEGER PRIMARY KEY,url TEXT UNIQUE,state TEXT DEFAULT 'queued',priority INTEGER DEFAULT 10,depth INTEGER DEFAULT 0,parent_id INTEGER,final_url TEXT,http_status INTEGER,mime TEXT,sha256 TEXT,path TEXT,error TEXT,attempts INTEGER DEFAULT 0,robots_note TEXT,parsed_version TEXT,updated TEXT);
        CREATE TABLE IF NOT EXISTS scopes(doc_id INTEGER,province_code TEXT,ward_code TEXT,origin TEXT,UNIQUE(doc_id,province_code,ward_code,origin));
        CREATE TABLE IF NOT EXISTS robots(host TEXT PRIMARY KEY,status INTEGER,body TEXT,checked TEXT,note TEXT);
        CREATE TABLE IF NOT EXISTS extraction(doc_id INTEGER,ward_code TEXT,parser_version TEXT,state TEXT,detail TEXT,updated TEXT,PRIMARY KEY(doc_id,ward_code,parser_version));
        CREATE TABLE IF NOT EXISTS mappings(id TEXT PRIMARY KEY,doc_id INTEGER,ward_code TEXT,old_id TEXT,new_id TEXT,payload TEXT);
        CREATE INDEX IF NOT EXISTS mapping_old ON mappings(old_id);
        CREATE TABLE IF NOT EXISTS issues(id INTEGER PRIMARY KEY,stage TEXT,province_code TEXT,ward_code TEXT,record_id TEXT,reason TEXT,detail TEXT,UNIQUE(stage,record_id,reason,detail));
        ''')
        self.db.commit()

    def rows(self, sql, params=()):
        return [dict(r) for r in self.db.execute(sql, params)]

    def execute(self, sql, params=()):
        cur = self.db.execute(sql, params)
        self.db.commit()
        return cur

    def issue(self, stage, reason, detail='', province='', ward='', record=''):
        self.execute('INSERT OR IGNORE INTO issues(stage,province_code,ward_code,record_id,reason,detail) VALUES(?,?,?,?,?,?)',
                     (stage, province, ward, record, reason, detail))

    def enqueue(self, url, province='', ward='', origin='excel', priority=10, parent=None, depth=0):
        url = canonical_url(url)
        if urlsplit(url).scheme not in ('http', 'https'):
            return None
        self.execute('INSERT OR IGNORE INTO documents(url,priority,parent_id,depth,updated) VALUES(?,?,?,?,?)',
                     (url, priority, parent, depth, now()))
        doc_id = self.rows('SELECT id FROM documents WHERE url=?', (url,))[0]['id']
        self.execute('INSERT OR IGNORE INTO scopes VALUES(?,?,?,?)', (doc_id, province, ward, origin))
        return doc_id

    def update_doc(self, doc_id, **values):
        values['updated'] = now()
        self.execute('UPDATE documents SET ' + ','.join(k + '=?' for k in values) + ' WHERE id=?', (*values.values(), doc_id))

    def selected_docs(self, province=None, wards=None, states=None):
        sql = 'SELECT DISTINCT d.* FROM documents d JOIN scopes s ON s.doc_id=d.id WHERE 1=1'
        params = []
        if province:
            sql += ' AND s.province_code=?'; params.append(province)
        if wards:
            sql += ' AND s.ward_code IN (' + ','.join('?' for _ in wards) + ')'; params.extend(wards)
        if states:
            sql += ' AND d.state IN (' + ','.join('?' for _ in states) + ')'; params.extend(states)
        return self.rows(sql + ' ORDER BY d.priority,d.depth,d.id', params)

    def ward_catalog(self, code, version='new'):
        return self.rows('SELECT * FROM wards WHERE ward_code=? AND version=? ORDER BY code_valid DESC,row_no', (code, version))

    def village_catalog(self, code, version):
        return self.rows('SELECT * FROM villages WHERE ward_code=? AND version=? ORDER BY sheet,row_no', (code, version))
