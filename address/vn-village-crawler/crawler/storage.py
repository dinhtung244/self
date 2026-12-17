import csv, hashlib, json, sqlite3, unicodedata, re
from pathlib import Path
from datetime import datetime, timezone


def now():
    return datetime.now(timezone.utc).isoformat()


def norm(s):
    return ' '.join(unicodedata.normalize('NFC', str(s or '')).casefold().split())


def name_key(s):
    return re.sub(r'^(?:tổ dân phố|khu phố|tổ phố|thôn|xóm|ấp|bản|buôn|bon|khóm|làng|tdp)\s+', '', norm(s)).strip()


def ward_key(s):
    return re.sub(r'^(?:đặc khu|phường|xã|p\.|x\.)\s*', '', norm(s)).strip()


def province_key(s):
    v = re.sub(r'^(?:tỉnh|thành phố|tp\.?)\s+', '', norm(s)).strip()
    return {'hồ chí minh': 'hồ chí minh', 'huế': 'huế'}.get(v,v)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def read_csv(path):
    with open(path, encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def write_csv(path, rows, fields):
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('w', encoding='utf-8-sig', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction='ignore'); writer.writeheader()
        for row in rows:
            # Prevent spreadsheet formula injection in exports. Preserve data in JSONL/SQLite.
            writer.writerow({k: "'"+v if isinstance(v,str) and v.lstrip().startswith(('=','+','-','@')) else v for k,v in row.items()})


class Store:
    def __init__(self, root):
        self.root = Path(root); self.root.mkdir(parents=True, exist_ok=True)
        for p in ('raw','text','exports'): (self.root/p).mkdir(exist_ok=True)
        self.db = sqlite3.connect(self.root/'state.sqlite3'); self.db.row_factory=sqlite3.Row
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.executescript('''
        CREATE TABLE IF NOT EXISTS documents(id INTEGER PRIMARY KEY, province TEXT NOT NULL, ward TEXT NOT NULL DEFAULT '', url TEXT NOT NULL, kind TEXT, parent_url TEXT, depth INTEGER DEFAULT 0, state TEXT DEFAULT 'queued', final_url TEXT, mime TEXT, digest TEXT, raw_path TEXT, error TEXT, updated TEXT, UNIQUE(province,ward,url));
        CREATE TABLE IF NOT EXISTS searches(query TEXT PRIMARY KEY, result TEXT, updated TEXT);
        CREATE TABLE IF NOT EXISTS extraction(doc_id INTEGER, chunk_id TEXT, model TEXT, state TEXT, error TEXT, updated TEXT, PRIMARY KEY(doc_id,chunk_id,model));
        CREATE TABLE IF NOT EXISTS candidates(doc_id INTEGER, chunk_id TEXT, model TEXT, payload TEXT, UNIQUE(doc_id,chunk_id,model,payload));
        CREATE TABLE IF NOT EXISTS baseline(ward_code TEXT PRIMARY KEY, province TEXT, ward TEXT, payload TEXT, state TEXT, error TEXT, updated TEXT);
        '''); self.db.commit()
    def execute(self, q, args=()):
        cur=self.db.execute(q,args); self.db.commit(); return cur
    def rows(self, q, args=()): return [dict(r) for r in self.db.execute(q,args)]
    def enqueue(self, province, ward, url, kind='unknown', parent_url='', depth=0):
        self.execute('INSERT OR IGNORE INTO documents(province,ward,url,kind,parent_url,depth,updated) VALUES(?,?,?,?,?,?,?)',(province,ward or '',url,kind,parent_url,depth,now()))
    def update_doc(self, doc_id, **fields):
        fields['updated']=now(); self.execute('UPDATE documents SET '+','.join(k+'=?' for k in fields)+' WHERE id=?',(*fields.values(),doc_id))
    def selected(self, province=None):
        return self.rows('SELECT * FROM documents'+(' WHERE province=?' if province else '')+' ORDER BY depth,id',(province,) if province else ())
