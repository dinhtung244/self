import json, os, time
import httpx
from .fetch import allowed, clean_url
from .storage import now, norm, province_key, ward_key, read_csv


def queries(province,ward=''):
    area=f'"{province}"'+(f' "{ward}"' if ward else '')
    if ward:
        return [f'{area} "sắp xếp" "thôn" "nghị quyết" 2026',f'{area} "sắp xếp" ("ấp" OR "tổ dân phố" OR "bản" OR "buôn" OR "xóm" OR "khóm") 2026',f'{area} "đề án" "tổ chức lại" 2026']
    return [f'{area} "phương án tổng thể" "thôn" "phụ lục" 2026',f'{area} "sắp xếp" "thôn" "phụ lục" 2026',f'{area} "tổ bảo vệ an ninh" "thôn" 2026']


def brave(client,store,q):
    cached=store.rows('SELECT result FROM searches WHERE query=?',(q,))
    if cached: return json.loads(cached[0]['result'])
    r=client.get('https://api.search.brave.com/res/v1/web/search',params={'q':q,'count':10,'search_lang':'vi'},headers={'X-Subscription-Token':os.environ['BRAVE_SEARCH_API_KEY'],'Accept':'application/json'})
    r.raise_for_status(); results=r.json().get('web',{}).get('results',[])
    store.execute('INSERT INTO searches VALUES(?,?,?)',(q,json.dumps(results,ensure_ascii=False),now())); time.sleep(1)
    return results


def discover(store,targets,limit=15,mode='province'):
    count=0
    with httpx.Client(timeout=30) as client:
        for province,ward in targets:
            for idx,q in enumerate(queries(province,ward)):
                cached=store.rows('SELECT 1 FROM searches WHERE query=?',(q,))
                if not cached:
                    if count>=limit: return count
                    count+=1
                print('[search]',q,flush=True)
                try:
                    results=brave(client,store,q)
                    for item in results:
                        url=clean_url(item.get('url',''))
                        if allowed(url): store.enqueue(province,ward,url,'current_catalog' if mode=='province' and idx==2 else 'unknown')
                except Exception as exc: print('[search error]',str(exc),flush=True)
    return count


def load_wards(path):
    rows=read_csv(path); out=[]
    for r in rows:
        code=r.get('ma_xa',r.get('ward_code','')).strip(); province=r.get('ten_tinh',r.get('province','')).strip(); ward=r.get('ten',r.get('ward','')).strip(); kind=r.get('loai','').strip()
        if kind and ward and not norm(ward).startswith(norm(kind)+' '): ward=kind+' '+ward
        if not code or not province or not ward: raise ValueError('Expected columns ma_xa,ten,loai,ten_tinh or ward_code,ward,province')
        if len(code)!=5 or not code.isdigit(): raise ValueError('Ward codes must be 5 digit strings: '+code)
        out.append({'ward_code':code,'province':province,'ward':ward})
    if len({r['ward_code'] for r in out})!=len(out): raise ValueError('Duplicate ward codes')
    return out
