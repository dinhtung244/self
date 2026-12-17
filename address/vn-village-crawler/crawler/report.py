import json
from collections import defaultdict
from .storage import write_csv, province_key, ward_key, name_key, norm


def export(store,wards=None):
    docs=store.selected(); byid={r['id']:r for r in docs}; byward=defaultdict(list)
    for r in docs:
        p=store.root/'text'/f"{r['digest']}.json"
        parsed=json.loads(p.read_text(encoding='utf-8')) if r['digest'] and p.exists() else {}
        r['parse_status']='parsed' if parsed.get('units') else ('no_text' if parsed else 'not_parsed'); r['parse_warnings']='; '.join(parsed.get('warnings',[]))
    for r in store.rows('SELECT * FROM candidates'):
        d=byid[r['doc_id']]; x=json.loads(r['payload']); x.update(province=d['province'],source_url=d['final_url'] or d['url'],document_sha256=d['digest'],model=r['model'],doc_id=r['doc_id'],chunk_id=r['chunk_id']); byward[(province_key(x['province']),ward_key(x['ward']))].append(x)
    candidates=[x for group in byward.values() for x in group]; targets=defaultdict(set)
    for x in candidates:
        if x['review_status']!='rejected': targets[(province_key(x['province']),ward_key(x['ward']),name_key(x['old_village']))].add(name_key(x['new_village']))
    for x in candidates:
        x['multiple_candidates']=len(targets[(province_key(x['province']),ward_key(x['ward']),name_key(x['old_village']))])>1
        x['requires_detail_or_review']=x['multiple_candidates'] or x['relation'] in ('partial','remainder','unknown') or x['document_status']!='final_resolution' or x['review_status']!='approved'
    out=store.root/'exports'
    (out/'mapping_candidates.jsonl').write_text(''.join(json.dumps(x,ensure_ascii=False)+'\n' for x in candidates),encoding='utf-8')
    fields=['province','ward','old_ward','old_village','new_village','relation','scope_detail','document_status','document_number','effective_date','review_status','validation_errors','multiple_candidates','requires_detail_or_review','source_url','locator','evidence','document_sha256','doc_id','chunk_id','model','document_kind_hint']
    write_csv(out/'mapping_candidates.csv',candidates,fields)
    write_csv(out/'documents.csv',docs,list(docs[0]) if docs else ['province','ward','url','kind','state','error','parse_status','parse_warnings'])
    logs=store.rows('SELECT * FROM extraction'); write_csv(out/'extraction_log.csv',logs,['doc_id','chunk_id','model','state','error','updated'])
    baseline={r['ward_code']:r for r in store.rows('SELECT * FROM baseline')}; coverage=[]
    for w in wards or []:
        k=(province_key(w['province']),ward_key(w['ward'])); rows=byward[k]; valid=[x for x in rows if x['review_status']!='rejected']; old={name_key(x['old_village']) for x in valid}; final={name_key(x['old_village']) for x in valid if x['document_status']=='final_resolution'}; b=baseline.get(w['ward_code']); items=json.loads(b['payload']) if b and b['state']=='ok' else None
        expected={name_key(x['name']) for x in items} if items is not None else set(); unmatched=expected-old; dupes=len(items)-len(expected) if items is not None else None
        coverage.append({**w,'baseline_status':b['state'] if b else 'not_requested','baseline_rows':len(items) if items is not None else '', 'baseline_duplicate_names':dupes if dupes is not None else '', 'candidate_old_names':len(old),'final_resolution_old_names':len(final),'baseline_names_matched':len(expected&old) if expected else '', 'candidate_name_coverage_pct':round(100*len(expected&old)/len(expected),2) if expected else '', 'unmatched_baseline_names':' | '.join(sorted(unmatched)), 'multiple_target_old_names':sum(len(targets[(k[0],k[1],n)])>1 for n in old),'verified_coverage':'not_measured'})
    fields=['ward_code','province','ward','baseline_status','baseline_rows','baseline_duplicate_names','candidate_old_names','final_resolution_old_names','baseline_names_matched','candidate_name_coverage_pct','unmatched_baseline_names','multiple_target_old_names','verified_coverage']
    write_csv(out/'coverage.csv',coverage,fields)
    print(f'Export: {len(docs)} documents, {len(candidates)} candidates, {len(coverage)} wards → {out}',flush=True)
