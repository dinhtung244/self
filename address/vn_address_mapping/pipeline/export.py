"""Validate every edge, distinguish evidence from production readiness, export."""
import collections
import json
import os
from pathlib import Path
import subprocess
import shutil

from .core import ROOT, LOG, POC, Mapping, csv_write, digest, json_text, norm, now


def validate_outputs(store):
    catalogs = {r['id']: r for r in store.rows('SELECT * FROM villages')}
    documents = {r['id']: r for r in store.rows('SELECT * FROM documents')}
    parsed_cache = {}; mappings = []
    for raw in store.rows('SELECT * FROM mappings ORDER BY ward_code,old_id,new_id,doc_id'):
        m = Mapping.model_validate_json(raw['payload']).model_dump()
        errors = []
        a = catalogs.get(m['old_village_id']); b = catalogs.get(m['new_village_id'])
        if not a or a['version'] != 'old': errors.append('old_village_not_in_old_catalog')
        if not b or b['version'] != 'new': errors.append('new_village_not_in_new_catalog')
        if a and (a['ward_code'] != m['ward_code'] or a['province_code'] != m['province_code']): errors.append('old_village_scope_mismatch')
        if b and (b['ward_code'] != m['ward_code'] or b['province_code'] != m['province_code']): errors.append('new_village_scope_mismatch')
        doc = documents.get(m['document_id'])
        if not doc or not doc['sha256'] or doc['sha256'] != m['document_sha256']: errors.append('missing_or_changed_source')
        elif doc['sha256'] not in parsed_cache:
            path = store.root / 'text' / (doc['sha256'] + '.json')
            if path.exists():
                p = json.loads(path.read_text())
                haystack = '\n'.join(u['text'] for u in p['units']) + '\n' + '\n'.join(' | '.join(r) for u in p['units'] for t in u.get('tables',[]) for r in t['rows'])
                parsed_cache[doc['sha256']] = norm(haystack)
            else: parsed_cache[doc['sha256']] = ''
        if not m['evidence'] or (doc and norm(m['evidence']) not in parsed_cache.get(doc['sha256'],'')): errors.append('evidence_not_found_in_parsed_source')
        if errors:
            m['verification_status'] = 'rejected_validation'; m['requires_review'] = True
            m['notes'] = '; '.join(filter(None,[m['notes'],','.join(errors)]))
        m['old_source_sheet'] = a['sheet'] if a else ''
        m['old_source_row'] = a['row_no'] if a else ''
        m['new_source_sheet'] = b['sheet'] if b else ''
        m['new_source_row'] = b['row_no'] if b else ''
        mappings.append(m)
    by_old = collections.defaultdict(list)
    for m in mappings:
        if m['verification_status'] != 'rejected_validation': by_old[m['old_village_id']].append(m)
    for old_id, rows in by_old.items():
        targets = {r['new_village_id'] for r in rows}
        if len(targets) > 1:
            for m in rows:
                m['requires_review'] = True
                m['notes'] += '; multiple_new_targets_check_split_scope_and_document_dates'
                if m['verification_status'].startswith('verified'): m['verification_status'] = 'evidence_matched_requires_review'
    return mappings, by_old


def export(store, build_xlsx=True):
    out = ROOT / 'output'; out.mkdir(exist_ok=True)
    mappings, by_old = validate_outputs(store)
    fields = list(Mapping.model_fields) + ['old_source_sheet','old_source_row','new_source_sheet','new_source_row']
    csv_write(out / 'mapping.csv', mappings, fields)
    (out / 'mapping.jsonl').write_text(''.join(json_text(r)+'\n' for r in mappings),encoding='utf-8')
    old = store.rows("SELECT * FROM villages WHERE version='old' ORDER BY province_code,ward_code,row_no")
    new = store.rows("SELECT * FROM villages WHERE version='new' ORDER BY province_code,ward_code,row_no")
    wards = store.rows("SELECT * FROM wards WHERE version='new' ORDER BY province_code,ward_code")
    old_groups = collections.defaultdict(list); new_groups = collections.defaultdict(list)
    for r in old: old_groups[(r['province_code'],r['ward_code'])].append(r)
    for r in new: new_groups[(r['province_code'],r['ward_code'])].append(r)
    docs = store.rows('SELECT * FROM documents ORDER BY id')
    doc_scopes = collections.defaultdict(list); ward_docs = collections.defaultdict(set)
    for s in store.rows('SELECT * FROM scopes'):
        doc_scopes[s['doc_id']].append(s)
        ward_docs[(s['province_code'],s['ward_code'])].add(s['doc_id'])
    for d in docs:
        d['province_codes'] = ' | '.join(sorted({s['province_code'] for s in doc_scopes[d['id']]}))
        d['ward_codes'] = ' | '.join(sorted({s['ward_code'] for s in doc_scopes[d['id']] if s['ward_code']}))
        d['scopes'] = json_text(doc_scopes[d['id']])
        p = store.root/'text'/(str(d['sha256'])+'.json')
        if p.exists():
            parsed=json.loads(p.read_text());d['parse_warnings']=' | '.join(parsed.get('warnings',[]));d['page_count']=len(parsed['units'])
        else:d['parse_warnings']='';d['page_count']=''
        if store.rows("SELECT name FROM sqlite_master WHERE type='table' AND name='browser_snapshots'"):
            rendered=store.rows('SELECT * FROM browser_snapshots WHERE doc_id=?',(d['id'],))
            d['browser_rendering']=json_text(rendered[0]) if rendered else ''
        if store.rows("SELECT name FROM sqlite_master WHERE type='table' AND name='cms_snapshots'"):
            cms=store.rows('SELECT * FROM cms_snapshots WHERE doc_id=?',(d['id'],))
            d['cms_reading']=json_text(cms[0]) if cms else ''
    csv_write(out/'documents.csv',docs,list(docs[0]) if docs else ['id','url','state','error'])
    coverage=[];unresolved=[];document_lookup={d['id']:d for d in docs}
    for w in wards:
        scope=(w['province_code'],w['ward_code']);vv=old_groups[scope];nn=new_groups[scope]
        evidence_old={v['id'] for v in vv if by_old.get(v['id'])}
        verified={v['id'] for v in vv if any(not r['requires_review'] and r['verification_status']=='verified_official_document' for r in by_old.get(v['id'],[]))}
        final_evidence={v['id'] for v in vv if any(r['document_status'] in ('final_resolution','final_decision','official_notice') for r in by_old.get(v['id'],[]))}
        ids=ward_docs[scope] | ward_docs[(w['province_code'],'')]
        states=collections.Counter(document_lookup[i]['state'] for i in ids)
        coverage.append({'province_code':w['province_code'],'province_name':w['province_name'],'ward_code':w['ward_code'],'ward_name':w['ward_name'],
                         'old_villages':len(vv),'new_villages':len(nn),'old_with_evidence':len(evidence_old),'old_with_official_final_or_notice_evidence':len(final_evidence),
                         'old_verified_ready':len(verified),'old_without_mapping':len(vv)-len(evidence_old),
                         'evidence_coverage_pct':round(100*len(evidence_old)/len(vv),2) if vv else '',
                         'verified_ready_coverage_pct':round(100*len(verified)/len(vv),2) if vv else '',
                         'source_documents':len(ids),'documents_parsed':states['parsed'],'documents_pending':states['queued'],
                         'documents_access_limited':sum(states[x] for x in ('robots_blocked','access_restricted','manual_access_required')),
                         'documents_with_errors':sum(states[x] for x in ('download_error','http_error','parse_error','needs_ocr','unsupported_format')),
                         'input_join_method':w['join_method'],'status':'no_old_catalog' if not vv else 'no_sources' if not ids else 'pending_collection' if states['queued'] else 'partial_or_review_required' if len(verified)<len(vv) else 'verified_complete'})
        for v in vv:
            rows=by_old.get(v['id'],[])
            ready=any(not r['requires_review'] and r['verification_status']=='verified_official_document' for r in rows)
            if ready: continue
            if not rows: reason='no_source' if not ids else 'collection_pending' if states['queued'] else 'no_supported_relationship_found'
            elif len({r['new_village_id'] for r in rows})>1:reason='multiple_targets_or_split_requires_review'
            elif all(r['document_status']=='proposal' for r in rows):reason='proposal_only_requires_final_document'
            else:reason='evidence_found_requires_legal_scope_or_date_review'
            unresolved.append({'province_code':w['province_code'],'province_name':w['province_name'],'ward_code':w['ward_code'],'ward_name':w['ward_name'],
                               'old_village_id':v['id'],'old_village_name':v['name'],'reason':reason,
                               'candidate_new_names':' | '.join(sorted({r['new_village_name'] for r in rows})),
                               'source_urls':' | '.join(sorted({r['source_url'] for r in rows})),
                               'source_sheet':v['sheet'],'source_row':v['row_no']})
    csv_write(out/'coverage.csv',coverage,list(coverage[0]) if coverage else ['ward_code'])
    csv_write(out/'unresolved.csv',unresolved,list(unresolved[0]) if unresolved else ['ward_code','old_village_name','reason'])
    issues=store.rows('SELECT * FROM issues ORDER BY province_code,ward_code,id')
    csv_write(out/'input_issues.csv',issues,list(issues[0]) if issues else ['stage','reason','detail'])
    csv_write(out/'source_urls.csv',store.rows('SELECT * FROM urls'),['id','version','province_code','ward_code','sheet','cell','url','canonical','kind'])
    for filename,version in [('old_villages.csv','old'),('new_villages.csv','new')]:
        rows=old if version=='old' else new
        csv_write(out/filename,rows,list(rows[0]) if rows else ['id','name'])
    # Aggregate counts from detail, never from supplied spreadsheet formulas/caches.
    provinces=[]
    for pc in sorted({r['province_code'] for r in coverage}):
        rr=[r for r in coverage if r['province_code']==pc]
        total={k:sum(r[k] for r in rr) for k in ['old_villages','new_villages','old_with_evidence','old_with_official_final_or_notice_evidence','old_verified_ready','old_without_mapping']}
        provinces.append({'province_code':pc,'province_name':rr[0]['province_name'],'wards':len(rr),**total,
                          'evidence_coverage_pct':round(100*total['old_with_evidence']/total['old_villages'],2) if total['old_villages'] else '',
                          'verified_ready_coverage_pct':round(100*total['old_verified_ready']/total['old_villages'],2) if total['old_villages'] else ''})
    csv_write(out/'province_summary.csv',provinces,list(provinces[0]))
    inputs=store.rows('SELECT * FROM inputs')
    input_integrity={r['version']:digest(Path(r['path']).read_bytes())==r['sha256'] for r in inputs}
    summary={'generated_at':now(),'old_villages':len(old),'new_villages':len(new),'wards':len(wards),'provinces':len(provinces),
             'mapping_records':len(mappings),'unique_mapping_edges':len({(m['old_village_id'],m['new_village_id']) for m in mappings}),
             'old_villages_with_evidence':sum(r['old_with_evidence'] for r in coverage),'old_villages_verified_ready':sum(r['old_verified_ready'] for r in coverage),
             'rejected_mapping_records':sum(r['verification_status']=='rejected_validation' for r in mappings),'unresolved_or_review_required':len(unresolved),
             'documents':dict(collections.Counter(d['state'] for d in docs)),'input_hashes_unchanged':input_integrity,
             'definitions':{'old_with_evidence':'At least one catalog-constrained relationship with source evidence; may be a proposal.',
                            'verified_ready':'Final official legal document, explicit effective date and territorial scope, unique catalog matches, no detected conflict. Not merely same-name matching.',
                            'unresolved':'Includes no relationship, proposal-only, split/ambiguous relations and mappings awaiting legal/date/scope review.'}}
    (out/'summary.json').write_text(json_text(summary),encoding='utf-8')
    payload={'summary':summary,'provinces':provinces,'wards':coverage,'documents':docs,'issues':issues,
             'poc_mappings':[m for m in mappings if m['ward_code'] in POC]}
    (store.root/'report_data.json').write_text(json_text(payload),encoding='utf-8')
    if build_xlsx:
        bundled='/Users/tung244/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node'
        node=Path(os.environ.get('NODE_BINARY') or (bundled if Path(bundled).exists() else shutil.which('node') or '/nonexistent/node'))
        builder=ROOT/'scripts/build_report.mjs'
        if node.exists() and builder.exists():
            subprocess.run([str(node),str(builder),str(store.root/'report_data.json'),str(out/'report.xlsx')],check=True,cwd=ROOT)
            finalize_workbook(out/'report.xlsx', store.root/'report_links.json')
            inspection=out/'report.xlsx.inspect.ndjson'
            if inspection.exists():inspection.replace(store.root/'logs/report-inspect.ndjson')
        else:
            raise RuntimeError('Report runtime unavailable; CSV/JSON exports completed. Configure NODE_BINARY and @oai/artifact-tool, or use export --no-xlsx.')
    LOG.info('Exported %s mappings; %s/%s old villages with evidence; %s ready; %s pending/review',len(mappings),summary['old_villages_with_evidence'],len(old),summary['old_villages_verified_ready'],len(unresolved))
    return summary


def finalize_workbook(path, links_path):
    """Add native clickable source links and portable Excel calculation settings."""
    import zipfile
    from xml.etree import ElementTree as ET
    from collections import defaultdict
    # Patch OOXML directly: an openpyxl save discards calculated formula caches.
    ns='http://schemas.openxmlformats.org/spreadsheetml/2006/main'
    rel='http://schemas.openxmlformats.org/officeDocument/2006/relationships'
    pkg='http://schemas.openxmlformats.org/package/2006/relationships'
    ET.register_namespace('', ns); ET.register_namespace('r', rel)
    with zipfile.ZipFile(path) as archive:
        files={n:archive.read(n) for n in archive.namelist()}
    book=ET.fromstring(files['xl/workbook.xml'])
    calc=book.find('{'+ns+'}calcPr')
    if calc is None: calc=ET.SubElement(book,'{'+ns+'}calcPr')
    calc.attrib.update(calcMode='autoNoTable',fullCalcOnLoad='1',iterate='1',iterateCount='100',iterateDelta='0.001')
    files['xl/workbook.xml']=ET.tostring(book,encoding='utf-8',xml_declaration=True)
    groups=defaultdict(list)
    for link in json.loads(links_path.read_text()): groups[link['sheet']].append(link)
    targets={r.attrib['Id']:r.attrib['Target'] for r in ET.fromstring(files['xl/_rels/workbook.xml.rels'])}
    from posixpath import normpath,dirname,basename
    for sheet in book.find('{'+ns+'}sheets'):
        name=sheet.attrib['name']
        if name not in groups: continue
        target=targets[sheet.attrib['{'+rel+'}id']]
        filename=target.lstrip('/') if target.startswith('/') else normpath('xl/'+target)
        root=ET.fromstring(files[filename]); links=ET.Element('{'+ns+'}hyperlinks')
        existing=root.find('{'+ns+'}hyperlinks')
        if existing is not None: root.remove(existing)
        # hyperlinks follow autoFilter/mergeCells/conditionalFormatting/dataValidations.
        successors={'printOptions','pageMargins','pageSetup','headerFooter','rowBreaks','colBreaks','customProperties','cellWatches','ignoredErrors','smartTags','drawing','legacyDrawing','legacyDrawingHF','picture','oleObjects','controls','webPublishItems','tableParts','extLst'}
        index=next((i for i,c in enumerate(root) if c.tag.split('}')[-1] in successors),len(root))
        root.insert(index,links)
        relfile=dirname(filename)+'/_rels/'+basename(filename)+'.rels'
        relations=ET.fromstring(files[relfile]) if relfile in files else ET.Element('{'+pkg+'}Relationships')
        ids={r.attrib['Id'] for r in relations}
        for i,link in enumerate(groups[name]):
            rid='rIdVillageSource'+str(i+1)
            while rid in ids: rid+='x'
            ids.add(rid)
            ET.SubElement(links,'{'+ns+'}hyperlink',{'ref':link['cell'],'{'+rel+'}id':rid})
            ET.SubElement(relations,'{'+pkg+'}Relationship',{'Id':rid,'Type':rel+'/hyperlink','Target':link['url'],'TargetMode':'External'})
        files[filename]=ET.tostring(root,encoding='utf-8',xml_declaration=True)
        files[relfile]=ET.tostring(relations,encoding='utf-8',xml_declaration=True)
    temp=path.with_suffix('.tmp.xlsx')
    with zipfile.ZipFile(temp,'w',zipfile.ZIP_DEFLATED) as archive:
        for n,data in files.items(): archive.writestr(n,data)
    temp.replace(path)
    formatter=Path('/Users/tung244/.codex/plugins/cache/openai-primary-runtime/spreadsheets/26.1130.11929/skills/spreadsheets/container_tools/set_default_font.py')
    if formatter.exists():
        import sys
        subprocess.run([sys.executable,str(formatter),str(path),'--font','Helvetica Neue','--middle'],check=True)
