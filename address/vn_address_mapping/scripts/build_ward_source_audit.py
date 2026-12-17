"""Build ward-level evidence gap files with clickable source URLs."""
import csv
import json
import sqlite3
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'output'
DB = ROOT / 'work' / 'state.sqlite3'

with (OUT / 'coverage.csv').open(encoding='utf-8-sig', newline='') as f:
    coverage = list(csv.DictReader(f))
incomplete = [r for r in coverage if int(r['old_without_mapping']) > 0 or int(r['old_verified_ready']) < int(r['old_villages'])]
incomplete_keys = {(r['province_code'], r['ward_code']): r for r in incomplete}

con = sqlite3.connect(DB)
con.row_factory = sqlite3.Row
scopes = con.execute('''
    SELECT s.doc_id,s.province_code,s.ward_code,s.origin,d.url,d.final_url,d.state,
           d.http_status,d.mime,d.error,d.path,d.updated,
           (SELECT COUNT(*) FROM mappings m WHERE m.doc_id=d.id) AS mapping_rows
    FROM scopes s JOIN documents d ON d.id=s.doc_id
    ORDER BY s.province_code,s.ward_code,d.id
''').fetchall()
con.close()
by_ward = defaultdict(list)
for s in scopes:
    p, w = s['province_code'], s['ward_code']
    if not w:
        for key in incomplete_keys:
            if key[0] == p:
                by_ward[key].append((s, 'province_wide'))
    elif (p, w) in incomplete_keys:
        by_ward[(p,w)].append((s, 'ward_specific'))

summary_rows=[]
link_rows=[]
for key, c in incomplete_keys.items():
    linked = by_ward.get(key, [])
    unique = {}
    for s, scope_type in linked:
        # Preserve the more specific scope when the same URL has both.
        k=s['doc_id']
        if k not in unique or scope_type=='ward_specific': unique[k]=(s,scope_type)
    linked=list(unique.values())
    states=defaultdict(int)
    for s,_ in linked: states[s['state']]+=1
    summary_rows.append({
        'province_code':c['province_code'],'province_name':c['province_name'],
        'ward_code':c['ward_code'],'ward_name':c['ward_name'],
        'old_villages':c['old_villages'],'old_with_evidence':c['old_with_evidence'],
        'old_verified_ready':c['old_verified_ready'],
        'old_without_mapping':c['old_without_mapping'],
        'evidence_found_needs_review':int(c['old_with_evidence'])-int(c['old_verified_ready']),
        'source_documents_linked':len(linked),
        'parsed_sources':states['parsed'],'manual_access_required':states['manual_access_required'],
        'robots_blocked':states['robots_blocked'],'access_restricted':states['access_restricted'],
        'http_error':states['http_error'],'needs_ocr':states['needs_ocr'],
        'source_urls':'\n'.join(s['url'] for s,_ in sorted(linked,key=lambda x:(x[0]['state']!='parsed',x[0]['url']))),
    })
    for s,scope_type in sorted(linked,key=lambda x:(x[0]['state']!='parsed',x[0]['url'])):
        link_rows.append({
            'province_code':c['province_code'],'province_name':c['province_name'],
            'ward_code':c['ward_code'],'ward_name':c['ward_name'],
            'old_villages':c['old_villages'],'old_with_evidence':c['old_with_evidence'],
            'old_verified_ready':c['old_verified_ready'],'old_without_mapping':c['old_without_mapping'],
            'scope_type':scope_type,'document_id':s['doc_id'],'document_state':s['state'],
            'http_status':s['http_status'] or '', 'mime':s['mime'] or '',
            'mapping_rows_from_source':s['mapping_rows'],'error':s['error'] or '',
            'source_url':s['url'],'final_url':s['final_url'] or '',
            'origin':s['origin'],'raw_path':s['path'] or '', 'updated':s['updated'] or '',
        })

def write(name, rows):
    path=OUT/name
    fields=list(rows[0]) if rows else []
    with path.open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=fields,extrasaction='ignore')
        writer.writeheader();writer.writerows(rows)
    return path

write('wards_missing_evidence.csv',summary_rows)
write('ward_source_links.csv',link_rows)
print(json.dumps({
    'incomplete_wards':len(summary_rows),
    'wards_with_zero_evidence':sum(int(r['old_with_evidence'])==0 for r in summary_rows),
    'wards_partially_supported':sum(int(r['old_with_evidence'])>0 for r in summary_rows),
    'wards_with_no_sources':sum(int(r['source_documents_linked'])==0 for r in summary_rows),
    'source_rows':len(link_rows),
    'wards_missing_evidence_csv':str(OUT/'wards_missing_evidence.csv'),
    'ward_source_links_csv':str(OUT/'ward_source_links.csv'),
},ensure_ascii=False))
