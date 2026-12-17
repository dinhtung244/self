import argparse, csv, json, os, sys, time
from pathlib import Path
from dotenv import load_dotenv
import httpx
from .storage import Store, read_csv, write_csv, province_key, ward_key, now, sha
from .fetch import Fetcher, collect, allowed, file_type, MAX_BYTES
from .discover import discover, load_wards
from .parse import parse_documents
from .extract import extract_documents
from .report import export

ROOT=Path(__file__).resolve().parents[1]
CATALOG_URL='https://raw.githubusercontent.com/HuyChuong/vietnam-administrative-units/main/data/xa.csv'
PROVINCES=['An Giang','Bắc Ninh','Cà Mau','Cao Bằng','Đà Nẵng','Đắk Lắk','Điện Biên','Đồng Nai','Đồng Tháp','Gia Lai','Hà Nội','Hà Tĩnh','Hải Phòng','Hưng Yên','Huế','Khánh Hòa','Lai Châu','Lâm Đồng','Lạng Sơn','Lào Cai','Nghệ An','Ninh Bình','Phú Thọ','Quảng Ngãi','Quảng Ninh','Quảng Trị','Sơn La','Tây Ninh','Thái Nguyên','Thanh Hóa','Hồ Chí Minh','Tuyên Quang','Vĩnh Long','Cần Thơ']


def matches(a,b): return province_key(a)==province_key(b)


def filter_wards(wards,province,ward=None):
    return [w for w in wards if (not province or matches(w['province'],province)) and (not ward or ward_key(w['ward'])==ward_key(ward))]


def seed(store,province=None,path=None):
    rows=read_csv(path or ROOT/'config/seeds.csv')
    for r in rows:
        if province and not matches(r['province'],province): continue
        if not allowed(r['url']): raise ValueError('Seed URL is not in allowed domains: '+r['url'])
        store.enqueue(r['province'],r.get('ward',''),r['url'],r.get('kind','unknown'))


def baseline(store,wards,limit):
    count=0
    key=os.getenv('VUIZ_API_KEY'); header=os.getenv('VUIZ_API_KEY_HEADER'); headers={}
    if key and not header: raise ValueError('Set VUIZ_API_KEY_HEADER to provider-approved header name')
    if key: headers[header]=key
    with httpx.Client(timeout=25,headers=headers) as client:
        for w in wards:
            code=w['ward_code']; prev=store.rows('SELECT state FROM baseline WHERE ward_code=?',(code,))
            if prev and prev[0]['state']=='ok': continue
            if count>=limit: break
            count+=1; print('[baseline]',w,flush=True)
            try:
                r=client.get('https://diachi.vuiz.net/api/villages',params={'ward_code':code}); r.raise_for_status(); items=r.json()
                if not isinstance(items,list) or any(not isinstance(x,dict) or not isinstance(x.get('name'),str) or not x['name'].strip() for x in items): raise ValueError('Unexpected VuiZ schema')
                if not items: raise ValueError('Empty response; not evidence of zero villages')
                store.execute('INSERT OR REPLACE INTO baseline VALUES(?,?,?,?,?,?,?)',(code,w['province'],w['ward'],json.dumps(items,ensure_ascii=False),'ok',None,now()))
            except Exception as exc:
                store.execute('INSERT OR REPLACE INTO baseline VALUES(?,?,?,?,?,?,?)',(code,w['province'],w['ward'],'[]','error',str(exc),now())); print('  ERROR',exc,flush=True)
                if isinstance(exc,httpx.HTTPStatusError) and exc.response.status_code in (401,403,429): break
            time.sleep(2)


def main(argv=None):
    load_dotenv(ROOT/'.env'); p=argparse.ArgumentParser(description='Vietnam village mapping research crawler (2026)'); p.add_argument('--work',default='work',help='state directory'); subs=p.add_subparsers(dest='cmd',required=True)
    c=subs.add_parser('catalog',help='download reference ward catalog'); c.add_argument('--file',help='local CSV instead of GitHub'); c.add_argument('--url',default=CATALOG_URL)
    s=subs.add_parser('seed',help='enqueue known document URLs'); s.add_argument('--province'); s.add_argument('--file')
    d=subs.add_parser('discover',help='search for province or commune documents'); d.add_argument('--province'); d.add_argument('--ward'); d.add_argument('--level',choices=['province','ward'],default='province'); d.add_argument('--limit',type=int,default=15,help='max new search calls'); d.add_argument('--wards',help='ward CSV; default work/wards.csv'); d.add_argument('--unmatched-only',action='store_true',help='ward search only where baseline coverage is unknown or incomplete')
    i=subs.add_parser('ingest',help='import a public document downloaded manually'); i.add_argument('--province',required=True); i.add_argument('--ward',default=''); i.add_argument('--url',required=True,help='original public source URL'); i.add_argument('--file',required=True); i.add_argument('--kind',choices=['proposal','current_catalog','unknown'],default='unknown')
    f=subs.add_parser('collect'); f.add_argument('--province'); f.add_argument('--limit',type=int,default=50); f.add_argument('--depth',type=int,default=1); f.add_argument('--retry',action='store_true'); f.add_argument('--delay',type=float,default=1.5)
    x=subs.add_parser('parse'); x.add_argument('--province'); x.add_argument('--ocr',action='store_true'); x.add_argument('--force',action='store_true')
    e=subs.add_parser('extract'); e.add_argument('--province'); e.add_argument('--limit',type=int,default=20,help='max model chunks per run'); e.add_argument('--retry',action='store_true'); e.add_argument('--model')
    b=subs.add_parser('baseline'); b.add_argument('--province'); b.add_argument('--ward'); b.add_argument('--wards'); b.add_argument('--limit',type=int,default=1); b.add_argument('--allow-bulk',action='store_true',help='only set after provider authorizes bulk access')
    o=subs.add_parser('export'); o.add_argument('--wards'); subs.add_parser('status')
    args=p.parse_args(argv); store=Store(args.work)
    if getattr(args,'limit',1)<1: p.error('--limit must be positive')
    # Use a consistent display name for seeded province rows when supplied on the CLI.
    province=getattr(args,'province',None)
    if province:
        province=next((v for v in PROVINCES if matches(v,province)),province)
    if args.cmd=='catalog':
        if args.file: path=Path(args.file)
        else:
            r=httpx.get(args.url,timeout=45,follow_redirects=False); r.raise_for_status(); path=store.root/'catalog_source.csv'; path.write_bytes(r.content)
        rows=load_wards(path); write_csv(store.root/'wards.csv',rows,['ward_code','province','ward']); print(f'Loaded {len(rows)} wards / {len({province_key(w["province"]) for w in rows})} provinces; source {args.file or args.url}')
        if len(rows)!=3321: print('WARNING: count differs from 2025 reference 3321; verify source/version')
    elif args.cmd=='seed': seed(store,province,args.file)
    elif args.cmd=='discover':
        if not os.getenv('BRAVE_SEARCH_API_KEY'): p.error('BRAVE_SEARCH_API_KEY required in .env')
        if args.level=='province': targets=[(province,'')] if province else [(v,'') for v in PROVINCES]
        else:
            wards=filter_wards(load_wards(args.wards or store.root/'wards.csv'),province,args.ward)
            if args.unmatched_only:
                export(store,wards); rows=read_csv(store.root/'exports'/'coverage.csv'); codes={r['ward_code'] for r in rows if r['candidate_name_coverage_pct']!='100.0' or int(r['final_resolution_old_names'])<int(r['baseline_names_matched'] or 1) or int(r['multiple_target_old_names'])>0}; wards=[w for w in wards if w['ward_code'] in codes]
            targets=[(next((v for v in PROVINCES if matches(v,w['province'])),w['province']),w['ward']) for w in wards]
        if not targets: print('No matching targets'); return
        discover(store,targets,args.limit,args.level)
    elif args.cmd=='ingest':
        if not allowed(args.url): p.error('Original URL must be on allowed HTTPS domains')
        path=Path(args.file)
        if path.stat().st_size>MAX_BYTES: p.error('File exceeds size limit')
        data=path.read_bytes(); ext=file_type(data,'text/html' if path.suffix.lower() in ('.html','.htm') else '',args.url); digest=sha(data); raw=store.root/'raw'/f'{digest}.{ext}'; raw.write_bytes(data)
        store.enqueue(province,args.ward,args.url,args.kind); row=store.rows('SELECT * FROM documents WHERE province=? AND ward=? AND url=?',(province,args.ward,args.url))[0]
        if row['digest'] and row['digest']!=digest: p.error('Document content changed: use a new work directory to preserve provenance')
        store.update_doc(row['id'],state='downloaded',final_url=args.url,mime=ext,digest=digest,raw_path=str(raw.relative_to(store.root)),error=None); print('Imported',raw)
    elif args.cmd=='collect': collect(store,Fetcher(args.delay),province,args.limit,args.depth,args.retry)
    elif args.cmd=='parse': parse_documents(store,province,args.ocr,args.force)
    elif args.cmd=='extract':
        if not os.getenv('OPENAI_API_KEY'): p.error('OPENAI_API_KEY required in .env')
        extract_documents(store,province,args.limit,args.retry,args.model)
    elif args.cmd=='baseline':
        if args.limit>1 and not args.allow_bulk: p.error('VuiZ bulk requires provider approval; use --allow-bulk only after obtaining it')
        wards=filter_wards(load_wards(args.wards or store.root/'wards.csv'),province,args.ward)
        baseline(store,wards,args.limit)
    elif args.cmd=='export':
        path=Path(args.wards) if args.wards else store.root/'wards.csv'; export(store,load_wards(path) if path.exists() else None)
    elif args.cmd=='status':
        print('Documents:',store.rows('SELECT state,COUNT(*) AS n FROM documents GROUP BY state')); print('Extraction:',store.rows('SELECT state,COUNT(*) AS n FROM extraction GROUP BY state')); print('Candidates:',store.rows('SELECT COUNT(*) AS n FROM candidates')); print('Baseline:',store.rows('SELECT state,COUNT(*) AS n FROM baseline GROUP BY state'))

if __name__=='__main__': main()
