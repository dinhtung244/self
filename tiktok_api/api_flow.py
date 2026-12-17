"""SandBase Search -> SearchAPI Detail -> evidence-aware filtering, JSON/CSV export."""
import argparse
import csv
import hashlib
from collections import Counter
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from decimal import Decimal, InvalidOperation
import httpx
from product_filter import classify, matches, normalize

ROOT=Path(__file__).resolve().parent
from provider_support import keys, redact
SAVED=ROOT/'validation/api-providers'

def read(p): return json.loads(p.read_text())
def save(p,d):
    p.parent.mkdir(parents=True,exist_ok=True)
    p.write_text(json.dumps(d,ensure_ascii=False,indent=2)+'\n')
def content(d):
    if isinstance(d,dict):
        if isinstance(d.get('products'),list):return d
        for v in d.values():
            b=content(v)
            if b is not None:return b
    if isinstance(d,list):
        for v in d:
            b=content(v)
            if b is not None:return b
    return None

def search_record(x,source,keyword):
    price=x.get('product_price_info') or {}
    return {'product_id':str(x['product_id']),'name':x.get('title'),
        'brand':(x.get('brand_info') or {}).get('brand_name'),
        'price':price.get('sale_price_decimal'),'currency':price.get('currency_name'),
        'url':x.get('product_url') or x.get('link'), 'shop':x.get('seller_info'),
        'source':source,'keyword':keyword}

def detail_record(x,source):
    brand=x.get('brand')
    for s in x.get('specifications') or []:
        if normalize(s.get('name','')) in ('brand','thuong hieu','nhan hieu'):brand=s.get('value') or brand
    return {'product_id':str(x.get('product_id') or ''),'name':x.get('title'),'brand':brand,
        'price':x.get('extracted_price'),'currency':x.get('currency'),'url':x.get('link'),
        'shop':x.get('seller'),'description':x.get('description'),
        'specifications':x.get('specifications'),'ingredients':x.get('ingredients'),'category':x.get('category'), 'source':source}

def brand_key(value):
    text=normalize(str(value))
    # Strip a trailing pronunciation note only when it spells the brand itself.
    hit=re.fullmatch(r'\s*(.*?)\s*\[([^\]]+)\]\s*',str(value))
    if hit and normalize(hit[1]).replace(' ','')==normalize(hit[2]).replace(' ',''):
        text=normalize(hit[1])
    return text

INGREDIENT_ALIASES={'sls':['SLS','Sodium Lauryl Sulfate'],
                    'sodium lauryl sulfate':['SLS','Sodium Lauryl Sulfate'],
                    'sles':['SLES','Sodium Laureth Sulfate'],
                    'sodium laureth sulfate':['SLES','Sodium Laureth Sulfate']}

def ingredient_terms(term):
    return INGREDIENT_ALIASES.get(normalize(term),[term])

def description_labels(text,source):
    lines=(text or '').splitlines();evidence=[];i=0
    label_re=re.compile(r'^\s*(?:\d+[.)]\s*)?(Thương hiệu|Brand|Thành phần đầy đủ|Full ingredients|Thành phần chính|Thành phần|Ingredients)\s*(?:[:：]\s*(.*))?$',re.I)
    def heading(line):
        clean=line.strip()
        return bool(label_re.match(line) or re.match(r'^\d+[.)]\s*[^,]{1,70}$',clean) or re.match(r'^(?:công dụng|cách dùng|sử dụng|hướng dẫn|lưu ý|bảo quản|khối lượng|hạn sử dụng|thông tin sản phẩm|ưu điểm|nguyên nhân|ưu tiên thành phần)\b',clean,re.I) or (clean.isupper() and len(clean)<90))
    while i<len(lines):
        hit=label_re.match(lines[i])
        if not hit:i+=1;continue
        start=i;label,value=hit.groups();key=normalize(label);kind='brand' if key in ('thuong hieu','brand') else 'ingredients'
        chunks=[value.strip()] if value and value.strip() else []
        i+=1
        if kind=='ingredients' or not chunks:
            while i<len(lines) and not heading(lines[i]):
                if lines[i].strip():chunks.append(lines[i].strip())
                i+=1
                if kind=='brand' and chunks:break
        if not chunks:continue
        scope='complete_claim' if key in ('thanh phan day du','full ingredients') else 'partial' if key=='thanh phan chinh' else 'unspecified'
        evidence.append({'kind':kind,'value':'\n'.join(chunks),'scope':scope,'verbatim':'\n'.join(lines[start:i]),'source':source,'field':f'description.lines[{start+1}:{i}]','independently_verified':False})
    if not any(e['kind']=='ingredients' for e in evidence):
        for i,line in enumerate(lines,1):
            if re.search(r'(?:thành phần|chiết xuất|chứa)\b',line,re.I):
                evidence.append({'kind':'ingredients','value':line,'scope':'mentioned','verbatim':line,'source':source,'field':f'description.line[{i}]','independently_verified':False})
    return evidence

def detail_order(records,keywords):
    groups=[[x for x in records if x['keyword']==k] for k in keywords]
    return [g[i] for i in range(max([len(g) for g in groups] or [0])) for g in groups if i<len(g)]

def reason_code(status,m,conflicts,has_detail):
    if status!='UNKNOWN':return None
    if any(c['affects_filter'] for c in conflicts):return 'DATA_CONFLICT'
    if not has_detail:return 'PENDING_DETAIL'
    if not m.get('description'):return 'MISSING_DESCRIPTION'
    return 'INSUFFICIENT_INGREDIENT_DATA'

def same(field,a,b):
    if field=='brand':return brand_key(a)==brand_key(b)
    if field=='price':
        try:return Decimal(str(a))==Decimal(str(b))
        except InvalidOperation:pass
    if field=='url':
        ida=re.search(r'/(\d+)(?:[/?#]|$)',str(a));idb=re.search(r'/(\d+)(?:[/?#]|$)',str(b))
        return bool(ida and idb and ida[1]==idb[1])
    if field=='shop':
        ia=a.get('seller_id') or a.get('id');ib=b.get('seller_id') or b.get('id')
        return str(ia)==str(ib) if ia and ib else True
    return a==b

def merge(search,detail):
    if detail and search['product_id']!=detail['product_id']:raise ValueError('PRODUCT_ID_MISMATCH')
    merged={'product_id':search['product_id']};evidence={};conflicts=[]
    for record in [search]+([detail] if detail else []):
        for k,v in record.items():
            if k in ('source','keyword','product_id') or v in (None,'',[],{}):continue
            evidence.setdefault(k,[]).append({'source':record['source'],'field':k,'value':v})
            if k in merged and not same(k,merged[k],v):
                type_changed=k=='name' and {t for t in ('kem đánh răng','dầu gội') if matches(str(merged[k]),t)} != {t for t in ('kem đánh răng','dầu gội') if matches(str(v),t)}
                conflicts.append({'field':k,'evidence':evidence[k].copy(),'affects_filter':type_changed or k in ('brand','ingredients','category','shop','url')})
            elif k not in merged:merged[k]=v
    if not merged.get('ingredients'):
        entries=[x.get('value') for x in merged.get('specifications') or [] if normalize(x.get('name','')) in ('thanh phan','ingredients','ingredient list','full ingredients','bang thanh phan')]
        if entries:
            merged['ingredients']=entries
            evidence['ingredients']=[{'source':detail['source'] if detail else search['source'],'field':'specifications.ingredients','value':entries}]
    labels=description_labels((detail or {}).get('description'),(detail or {}).get('source'))
    merged['description_labels']=labels
    for label in labels:
        k=label['kind'];evidence.setdefault(k,[]).append(label)
        if k=='brand':
            if merged.get(k) and not same(k,merged[k],label['value']):
                conflicts.append({'field':k,'evidence':evidence[k].copy(),'affects_filter':True})
            elif not merged.get(k):merged[k]=label['value']
    mentioned=[x['value'] for x in labels if x['kind']=='ingredients']
    if mentioned and not merged.get('ingredients'):merged['ingredients']=mentioned
    merged['ingredient_scope']='complete_claim' if any(x['scope']=='complete_claim' for x in labels if x['kind']=='ingredients') else 'partial' if any(x['scope']=='partial' for x in labels if x['kind']=='ingredients') else 'mentioned' if any(x['scope']=='mentioned' for x in labels if x['kind']=='ingredients') else 'unspecified' if merged.get('ingredients') else 'missing'
    # Detail provides current display values for volatile fields; both sources retained.
    if detail:
        for k in ('price','url','shop'):
            if detail.get(k) not in (None,'',{},[]):merged[k]=detail[k]
    merged.update(platform='tiktok',region='VN')
    for field in ('name','url','brand','description','ingredients','category','price','currency','availability','shop','specifications'):
        merged.setdefault(field,None)
    return merged,evidence,conflicts

def preliminary(s,cfg):
    for b in cfg['exclude_brands']:
        if (s.get('brand') and normalize(s['brand'])==normalize(b)) or matches(s.get('name') or '',b):return [f'Search: tên/brand khớp thương hiệu cấm {b}.']
    if re.search(r'^(kệ|nắp|giá đỡ|hộp đựng)\b',(s.get('name') or '').strip(),re.I):return ['Search: tên thể hiện phụ kiện thay vì loại sản phẩm cần tìm.']
    return []

def decide(m,cfg,conflicts,has_detail):
    if not has_detail:return 'UNKNOWN',['Chưa có Detail hợp lệ hoặc đã đạt giới hạn request.']
    specs=list(m.get('specifications') or [])
    if m.get('ingredients'):specs.append({'name':'Thành phần','value':str(m['ingredients'])})
    if m.get('brand'):specs.append({'name':'Brand','value':m['brand']})
    product={'status':'success','name':m.get('name'),'description':m.get('description'),'specifications':specs}
    filter_cfg={**cfg,'exclude_keywords':list(dict.fromkeys(alias for term in cfg['exclude_keywords'] for alias in ingredient_terms(term)))}
    status,reasons=classify(product,filter_cfg)
    relevant=[x for x in conflicts if x['affects_filter'] and not (x['field']=='brand' and not cfg['exclude_brands']) and not (x['field']=='ingredients' and not cfg['exclude_keywords'])]
    if relevant:return 'UNKNOWN',['Mâu thuẫn dữ liệu liên quan điều kiện lọc hoặc seller/URL cần xác minh.']
    if cfg['filter_mode']=='strict_ingredient' and status=='MATCH':
        # A preference such as “Ưu tiên thành phần: Có nguồn gốc tự nhiên” is not a composition list.
        declared=m.get('ingredients') or [s.get('value') for s in specs if normalize(s.get('name','')) in ('thanh phan','ingredients','ingredient list','full ingredients','bang thanh phan')]
        text='\n'.join(str(x) for x in [declared,m.get('description') or ''])
        explicit=all(any(re.search(r'(?:không\s+(?:chứa|có)|without)\s+'+re.escape(alias)+r'\b',text,re.I) for alias in ingredient_terms(term)) for term in cfg['exclude_keywords'])
        if cfg['exclude_keywords'] and (not declared or not explicit or m.get('ingredient_scope')!='complete_claim'):return 'UNKNOWN',['Chưa đủ bằng chứng về toàn bộ thành phần cấm; ưu tiên thành phần/tuyên bố tự nhiên không phải danh sách thành phần đầy đủ.']
    return status,reasons

def run(cfg,output,offline=False, *, provider=None, cache_dir=None, progress=None, legacy_cache=True):
    credentials=keys();cache=Path(cache_dir) if cache_dir else ROOT/'output/api-cache';cache.mkdir(parents=True,exist_ok=True)
    metrics={'new_search_requests':0,'new_detail_requests':0,'cached_search_pages':0,'cached_details':0,'errors':[]}
    emit=progress or (lambda event: None)
    env=os.environ.copy();env['SANDBASE_API_KEY']=credentials['SANDBASE_API_KEY'];env['npm_config_cache']='/private/tmp/tiktok-sandbase-npm'
    def cli(args):
        if provider is not None:return provider.control(args)
        p=subprocess.run(['npx','-y','@sandbaseai/cli@latest',*args,'-j'],env=env,capture_output=True,text=True,timeout=150)
        if p.returncode:raise RuntimeError('SANDBASE_CLI_ERROR')
        return redact(json.loads(p.stdout),credentials.values())
    if not offline:
        quota=cli(['balance']);save(output/'sandbase-before.json',quota)
        metrics['sandbase_quota_before']=quota.get('free_api_quota')
    searches=[]
    for keyword in cfg['search_keywords']:
        known={'kem đánh răng':1,'dầu gội':3} if legacy_cache else {}
        n=known.get(keyword)
        cache_key=hashlib.sha256(keyword.encode()).hexdigest()[:16]
        next_page={}
        for page in range(cfg['max_pages_per_keyword']):
            path=(SAVED/'sandbase/search'/f'live-{n:02d}.json') if page==0 and n else (SAVED/'sandbase/search/live-page2.json' if legacy_cache and keyword=='kem đánh răng' and page==1 else cache/f'search-{cache_key}-{page}.json')
            emit({'phase':'search','keyword':keyword,'page':page+1})
            if path.exists():data=read(path);metrics['cached_search_pages']+=1
            elif offline:break
            else:
                if metrics['new_search_requests']>=cfg.get('max_search_requests',20):break
                q=cli(['balance']);meta=cli(['inspect','tiktok/shop-web/search-products-list'])
                if not meta.get('pricing',{}).get('free_quota') or q.get('free_api_quota',{}).get('remaining',0)<1:raise RuntimeError('FREE_QUOTA_NOT_CONFIRMED')
                params={'search_word':keyword,'region':'VN','offset':next_page.get('offset',0),'page_token':next_page.get('page_token','')}
                data=cli(['run','tiktok/shop-web/search-products-list','-i',json.dumps(params,ensure_ascii=False),'-w','--timeout','120']);save(path,data);metrics['new_search_requests']+=1
            body=content(data)
            if body is None:metrics['errors'].append('INVALID_SEARCH_RESPONSE');break
            searches.extend(search_record(x,str(path),keyword) for x in body['products'] if x.get('product_id'))
            if not body.get('has_more'):break
            next_page=body.get('load_more_params') or {}
            if not next_page.get('page_token') or 'offset' not in next_page:break
    unique={}
    for s in searches:unique.setdefault(s['product_id'],s)
    rows=[];stopped=False
    with (provider.client_context() if provider is not None else httpx.Client(timeout=90,headers={'Authorization':'Bearer '+credentials['SEARCHAPI_API_KEY']})) as client:
        if not offline:
            account=client.get('https://www.searchapi.io/api/v1/me').json();save(output/'account-before.json',redact(account,credentials.values()))
            metrics['credits_before']=account.get('account',{}).get('remaining_credits')
            if account.get('account',{}).get('monthly_allowance')!=0 or (metrics['credits_before'] or 0)<cfg['max_detail_requests']:raise RuntimeError('FREE_CREDITS_NOT_CONFIRMED')
        for s in detail_order(list(unique.values()),cfg['search_keywords']):
            pid=s['product_id']
            reasons=preliminary(s,cfg);detail=None;origin=None
            if not reasons:
                paths=[cache/f'{pid}.json']+([SAVED/'searchapi/details'/f'{pid}.json'] if legacy_cache else []);path=next((p for p in paths if p.exists() and (read(p).get('response',{}).get('product') or {}).get('product_id')==pid),None)
                if path:payload=read(path);metrics['cached_details']+=1;origin='saved_detail'
                elif not offline and not stopped and metrics['new_detail_requests']<cfg['max_detail_requests']:
                    emit({'phase':'detail','product_id':pid,'number':metrics['new_detail_requests']+1,'limit':cfg['max_detail_requests']})
                    if provider is not None:provider.before_detail()
                    params={'engine':'tiktok_shop_product','product_id':pid,'country':'VN'};metrics['new_detail_requests']+=1;path=cache/f'{pid}.json'
                    try:
                        res=client.get('https://www.searchapi.io/api/v1/search',params=params);payload={'request_params':params,'http_status':res.status_code,'response':redact(res.json(),credentials.values())};save(path,payload);origin='new_detail'
                        if res.status_code in (401,403,429):stopped=True
                    except (httpx.HTTPError,ValueError) as exc:
                        metrics['errors'].append({'product_id':pid,'error':type(exc).__name__});stopped=True;payload={}
                    time.sleep(1)
                else:payload={}
                x=payload.get('response',{}).get('product') or {}
                if x.get('product_id'):
                    detail=detail_record(x,str(path))
            try:m,evidence,conflicts=merge(s,detail)
            except ValueError:
                m,evidence,conflicts=merge(s,None);conflicts.append({'field':'product_id','affects_filter':True,'detail_product_id':detail['product_id']});metrics['errors'].append({'product_id':pid,'error':'PRODUCT_ID_MISMATCH'});detail=None
            if reasons:status,stage='REJECTED','search_prefilter'
            else:status,reasons=decide(m,cfg,conflicts,detail is not None);stage='detail_filter'
            rows.append({'product_id':pid,'product':m,'classification':status,'reasons':reasons,'reason_code':reason_code(status,m,conflicts,detail is not None),'stage':stage,'detail_origin':origin,'evidence':evidence,'conflicts':conflicts,'data_source':{'search':'sandbase','detail':'searchapi' if detail else None}})
        if not offline:
            after=client.get('https://www.searchapi.io/api/v1/me').json();save(output/'account-after.json',redact(after,credentials.values()));metrics['credits_after']=after.get('account',{}).get('remaining_credits')
    if not offline:
        quota=cli(['balance']);save(output/'sandbase-after.json',quota)
        metrics['sandbase_quota_after']=quota.get('free_api_quota')
    descriptions={}
    for row in rows:
        if row['product'].get('description'):
            digest=hashlib.sha256(row['product']['description'].encode()).hexdigest()
            descriptions.setdefault(digest,[]).append(row['product_id'])
    for row in rows:
        text=row['product'].get('description')
        row['same_description_listing_ids']=[x for x in descriptions.get(hashlib.sha256(text.encode()).hexdigest(),[]) if x!=row['product_id']] if text else []
    metrics['valid_detail_products']=sum(x.get('data_source',{}).get('detail')=='searchapi' for x in rows)
    metrics['unknown_reason_counts']=dict(Counter(x['reason_code'] for x in rows if x['classification']=='UNKNOWN'))
    save(output/'discovered_products.json',list(unique.values()))
    for label,file in [('MATCH','matched'),('REJECTED','rejected'),('UNKNOWN','unknown')]:save(output/(file+'_products.json'),[x for x in rows if x['classification']==label])
    fields=['Product ID','Tên sản phẩm','Thương hiệu','Giá','URL','Mô tả','Thành phần được công bố','Trạng thái lọc','Lý do lọc','Nguồn dữ liệu','reason_code','Phạm vi thành phần']
    with (output/'matched_products.csv').open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.writer(f);writer.writerow(fields)
        for row in rows:
            if row['classification']!='MATCH':continue
            m=row['product'];writer.writerow([row['product_id'],m.get('name'),m.get('brand'),m.get('price'),m.get('url'),m.get('description'),m.get('ingredients'),row['classification'],'; '.join(row['reasons']),json.dumps(row['data_source']),row['reason_code'],m.get('ingredient_scope')])
    metrics.update(found_records=len(searches),unique_products=len(unique),prefilter_rejected=sum(x['stage']=='search_prefilter' for x in rows),counts={s:sum(x['classification']==s for x in rows) for s in ('MATCH','REJECTED','UNKNOWN')},filter_mode=cfg['filter_mode'])
    save(output/'diagnostics.json',metrics)
    if provider is None:print(json.dumps(metrics,ensure_ascii=False))
    return metrics

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('config');p.add_argument('--output',default='output/api-demo');p.add_argument('--offline',action='store_true');a=p.parse_args();cfg=read(Path(a.config))
    assert cfg['filter_mode'] in ('keyword_screening','strict_ingredient')
    assert 0<=cfg['max_detail_requests']<=15 and 1<=cfg['max_pages_per_keyword']<=3
    out=Path(a.output);out.mkdir(parents=True,exist_ok=True);run(cfg,out,a.offline)
