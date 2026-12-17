"""Conservative, catalog-constrained extraction. No LLM or paid search calls."""
import collections
from datetime import date,datetime
from zoneinfo import ZoneInfo
from functools import lru_cache
import json
import re
from urllib.parse import urlsplit

from .core import LOG, EXTRACT_VERSION as PARSER_VERSION, PREFIX, Mapping, area_key, digest, json_text, key, norm, now


def canonical_text(s):
    s = norm(s)
    for a, b in [('hoà', 'hòa'), ('hoá', 'hóa'), ('hoả', 'hỏa'), ('hoạ', 'họa'), ('thuỷ', 'thủy'), ('thuỵ', 'thụy'), ('huỷ', 'hủy'), ('quý','quí')]:
        s = s.replace(a, b)
    return s


@lru_cache(maxsize=64)
def heading_patterns(wards):
    return [(code,re.compile(r'(?<!\w)'+re.escape(canonical_text(name))+r'(?!\w)')) for code,name in wards]


@lru_cache(maxsize=12000)
def scoped_codes(wards, text):
    t=canonical_text(text)
    return frozenset(code for code,pattern in heading_patterns(wards) if pattern.search(t))


def metadata(parsed):
    text = '\n'.join(u['text'] for u in parsed['units'])
    head = text[:3500]
    first = canonical_text(head)
    number = re.search(r'\bSố\s*[:：]?\s*(\d+\s*(?:/\s*\d{4})?\s*/\s*[\wĐđ-]+(?:\s*-\s*[\wĐđ]+)*)', head, re.I)
    docnum = re.sub(r'\s+', '', number.group(1)) if number else ''
    for u in parsed['units'][:1]:
        for table in u.get('tables',[])[:1]:
            for row in table['rows']:
                if len(row)==2 and canonical_text(row[0]) in ('số ký hiệu','số ký hiệu văn bản','số hiệu','ký hiệu'):
                    found=re.search(r'\d+(?:/\d{4})?/[\wĐđ-]+',re.sub(r'\s+','',row[1]))
                    if found:docnum=found[0]
    # Classify the actual leading title, not a resolution quoted in its recitals.
    titles = [(m.start(), m.group(0).casefold()) for m in re.finditer(r'(?m)^\s*(?:NGHỊ QUYẾT|QUYẾT ĐỊNH|THÔNG BÁO|TỜ TRÌNH|ĐỀ ÁN|PHƯƠNG ÁN)\s*$', head)]
    title = min(titles)[1].strip() if titles else first[:250]
    status = 'unknown'
    if 'dự thảo' in first[:1200] or re.search(r'tờ trình|đề án|phương án|dự kiến', title):
        status = 'proposal'
    elif re.search(r'hội nghị|triển khai|công bố', title): status = 'official_announcement'
    elif title == 'nghị quyết' or ('nghị quyết' in title and 'trích yếu' not in title): status = 'final_resolution'
    elif title == 'quyết định': status = 'final_decision'
    elif title == 'thông báo' or 'thông báo' in title[:80]: status = 'official_notice'
    effective = ''
    patterns = [r'(?:ngày (?:có )?hiệu lực)\s*\|?\s*(\d{1,2})[/-](\d{1,2})[/-](20\d{2})',
                r'(?:có hiệu lực|chính thức hoạt động|bắt đầu hoạt động)[^.\n]{0,100}?(?:ngày\s*)?(\d{1,2})[/-](\d{1,2})[/-](20\d{2})',
                r'(?:có hiệu lực)[^.]{0,100}?ngày\s*(\d{1,2})\s*tháng\s*(\d{1,2})\s*năm\s*(20\d{2})']
    candidates=[]
    for pattern in patterns:
      for m in re.finditer(pattern, canonical_text(text)):
        if m:
            try: candidates.append((m.start(),date(int(m[3]), int(m[2]), int(m[1])).isoformat()))
            except ValueError: pass
    if candidates:
        is_html=parsed['units'][0]['locator'] in ('html','rendered_html')
        effective=(min(candidates) if is_html else max(candidates))[1]
    return {'document_number': docnum, 'document_status': status, 'effective_date': effective}


def match_names(text, catalog, bare=False):
    """Find exact/orthographic names with boundaries and longest-span precedence."""
    text = canonical_text(text)
    found = []
    for item in catalog:
        core = key(item['name'])
        if not core: continue
        if core.isdigit():
            body = r'0*' + str(int(core))
        else:
            body = re.escape(core).replace(r'\ ', r'\s+')
        prefix = r'(?:(?:' + PREFIX + r')\s+(?:số\s+)?)'
        pattern = r'(?<!văn )(?<!\w)' + (prefix + '?' if bare else prefix) + body + r'(?!\w)'
        for m in re.finditer(pattern, text, re.I):
            found.append((m.start(), m.end(), item))
    # Prefer the most specific match: 'Phố Bùi Chu' must not also become 'Bùi Chu'.
    accepted = []
    for span in sorted(found, key=lambda v: (-(v[1]-v[0]), v[0])):
        if not any(span[0] >= a and span[1] <= b and key(span[2]['name']) != key(c['name']) for a, b, c in accepted):
            accepted.append(span)
    unique = {}
    for a, b, item in sorted(accepted, key=lambda x:(x[0],x[1],x[2]['id'])): unique[item['id']] = item
    return list(unique.values())


def columns(rows):
    for ri in range(min(6, len(rows))):
        row = [canonical_text(x) for x in rows[ri]]
        old = [i for i, c in enumerate(row) if any(x in c for x in ('trước','cũ','hiện trạng','trên cơ sở sắp xếp','trên cơ sở sáp nhập','các thôn sáp nhập','các thôn được nhập')) and any(x in c for x in ('thôn','xóm','ấp','khu phố','tổ dân phố','dân cư'))]
        new = [i for i, c in enumerate(row) if ('sau' in c or 'mới' in c) and any(x in c for x in ('thôn','xóm','ấp','khu phố','tổ dân phố','tên gọi','dân cư'))]
        if len(old) == len(new) == 1 and old[0] != new[0]: return (old[0], new[0], ri + 1)
        # Two-row headers: an upper 'Trước / Sau' band with a lower 'Tên thôn' line.
        if ri + 1 < len(rows):
            rr = [canonical_text(x) for x in rows[ri+1]]
            if len(rr) == len(row):
                joined = [a + ' ' + b for a, b in zip(row, rr)]
                old = [i for i,c in enumerate(joined) if ('trước' in c or 'cũ' in c or 'hiện trạng' in c) and any(x in c for x in ('thôn','xóm','ấp','khu phố','tổ dân phố'))]
                new = [i for i,c in enumerate(joined) if ('sau' in c or 'mới' in c) and any(x in c for x in ('thôn','xóm','ấp','khu phố','tổ dân phố'))]
                old_named=[i for i in old if 'tên' in rr[i]]
                new_named=[i for i in new if 'tên' in rr[i]]
                if len(old_named)==1:old=old_named
                if len(new_named)==1:new=new_named
                if len(old) == len(new) == 1 and old[0] != new[0]: return (old[0], new[0], ri + 2)
    return None


def village_mentions(text):
    return re.findall(PREFIX + r'\s+(?:số\s+)?[^,;\n|]+', text, re.I)


def numbered_list(text):
    """Expand an explicit numeric list, retaining the original evidence separately."""
    pattern = r'(' + PREFIX + r')\s+(?:số\s+)?(\d+(?:(?:\s*,\s*|\s+và\s+)(?:số\s+)?\d+)+)(?!\d)'
    return re.sub(pattern, lambda m:', '.join(m[1]+' '+v for v in re.findall(r'\d+',m[2])),text,flags=re.I)


def relationship_scope(text, item, fallback='unknown'):
    """Apply the nearest explicit qualifier, including a household subset."""
    t=canonical_text(text); core=re.escape(key(item['name'])).replace(r'\ ',r'\s+')
    matches=list(re.finditer(r'(?<!\w)(?:(?:'+PREFIX+r')\s+(?:số\s+)?)?'+core+r'(?!\w)',t))
    if not matches: return fallback
    before=t[:matches[-1].start()]
    qualifiers=[]
    for label,pattern in [('whole',r'toàn bộ'),('partial',r'một phần|một bộ phận|\d+(?:[.,]\d+)?\s*(?:hộ(?: gia đình)?|nhân khẩu|người)\s+(?:của|thuộc|tại)'),('remainder',r'phần còn lại')]:
        qualifiers.extend((m.start(),label) for m in re.finditer(pattern,before))
    return max(qualifiers)[1] if qualifiers else fallback


def make_mapping(doc, ward, old, new, old_group, new_group, evidence, locator, method, meta, scope='unknown'):
    before_counts = collections.Counter(key(x['name']) for x in old_group)
    after_counts = collections.Counter(key(x['name']) for x in new_group)
    notes = []
    if before_counts[key(old['name'])] > 1: notes.append('duplicate_old_name_requires_origin_disambiguation')
    if after_counts[key(new['name'])] > 1: notes.append('duplicate_new_name_requires_disambiguation')
    if scope in ('partial', 'remainder'): mtype = 'partial'
    elif method.startswith('unchanged'): mtype = 'unchanged'
    elif len({key(x['name']) for x in old_group}) > 1: mtype = 'merge'
    elif len({key(x['name']) for x in new_group}) > 1: mtype = 'split'
    elif key(old['name']) == key(new['name']): mtype = 'unchanged' if scope == 'whole' else 'unknown'
    else: mtype = 'renamed'
    if key(old['name']) == key(new['name']) and mtype != 'unchanged': notes.append('same_name_does_not_imply_unchanged_boundary')
    if scope == 'unknown': notes.append('territorial_scope_not_explicit')
    if scope in ('partial','remainder'): notes.append('partial_territory_requires_address_detail')
    if not doc.get('_village_reorganization_heading'):notes.append('document_heading_needs_village_reorganization_review')
    if meta['effective_date'] and meta['effective_date']<'2026-01-01':notes.append('historical_source_before_target_cycle_2026')
    if meta['effective_date'] and meta['effective_date']>datetime.now(ZoneInfo('Asia/Ho_Chi_Minh')).date().isoformat():notes.append('effective_date_in_future')
    host = urlsplit(doc['final_url'] or doc['url']).hostname or ''
    official = host.endswith('.gov.vn') or bool(doc.get('_official_source'))
    final = meta['document_status'] in ('final_resolution', 'final_decision')
    verified = official and final and bool(meta['document_number']) and bool(meta['effective_date']) and not notes
    if meta['document_status'] == 'proposal': verification = 'proposal_evidence_only'
    elif verified: verification = 'verified_official_document'
    else: verification = 'evidence_matched_requires_review'
    if not meta['effective_date']: notes.append('effective_date_not_explicit_in_document')
    if not official: notes.append('secondary_source_verify_original')
    elif doc.get('_official_parent_url'): notes.append('official_portal_attachment: ' + doc['_official_parent_url'])
    return Mapping(province_code=ward['province_code'], province_name=ward['province_name'], ward_code=ward['ward_code'], ward_name=ward['ward_name'],
                   old_village_id=old['id'], new_village_id=new['id'], old_village_name=old['name'], new_village_name=new['name'],
                   mapping_type=mtype, scope_detail=scope, source_url=doc['final_url'] or doc['url'], source_page=locator,
                   evidence=evidence.strip(), verification_status=verification, requires_review=not verified,
                   notes='; '.join(notes), document_id=doc['id'], document_sha256=doc['sha256'], extraction_method=method, **meta)


def extract_for_ward(store, doc, ward, parsed, single_scope=True):
    code = ward['ward_code']; old = store.village_catalog(code, 'old'); new = store.village_catalog(code, 'new')
    if not old or not new: return []
    if len(store.ward_catalog(code, 'old')) != 1 or len(store.ward_catalog(code, 'new')) != 1:
        store.issue('extract', 'ambiguous_ward_code', '', ward['province_code'], code, str(doc['id'])); return []
    meta = metadata(parsed); output = []; carried_columns = None; carried_width = None; current_scope = ''
    lead=canonical_text('\n'.join(u['text'] for u in parsed['units'])[:1800])
    purpose=re.split(r'\bcăn cứ\b|\bxét\b',lead,maxsplit=1)[0]
    doc['_village_reorganization_heading']=bool(re.search(r'(?:sắp xếp(?:,\s*(?:tổ chức lại)?)?|sáp nhập|đổi tên|tổ chức lại|thành lập)\s+(?:(?:các|một số|toàn bộ)\s+)?(?:thôn|xóm|tổ dân phố|khu phố|ấp|bản|buôn|khóm)\b',purpose))
    all_wards = store.rows("SELECT ward_code,ward_name FROM wards WHERE version='new' AND province_code=?", (ward['province_code'],))
    ward_names=tuple((w['ward_code'],w['ward_name']) for w in all_wards)
    def heading_codes(text):
        return scoped_codes(ward_names,text)
    lead_codes = heading_codes('\n'.join(u['text'] for u in parsed['units'])[:700])
    if single_scope and lead_codes and code not in lead_codes:
        store.issue('extract','document_names_another_ward',json_text(sorted(lead_codes)),ward['province_code'],code,str(doc['id']))
        return []
    for unit in parsed['units']:
        text = unit['text']
        hcodes = heading_codes(text) if not single_scope else {code}
        unit_eligible = single_scope or hcodes == {code} or (not hcodes and current_scope == code)
        if len(hcodes) == 1: current_scope = next(iter(hcodes))
        for table in unit.get('tables', []):
            rows = table['rows']; detected = columns(rows)
            if detected:
                oi, ni, start = detected; carried_columns = (oi, ni); carried_width = len(rows[start-1])
            elif carried_columns and rows and len(rows[0]) == carried_width:
                oi, ni = carried_columns; start = 0
            else: continue
            table_scope = code if unit_eligible else ''
            for ri, row in enumerate(rows[start:], start):
                if max(oi, ni) >= len(row): continue
                # Province annexes sometimes place the commune in an explicit full row.
                rowcodes = heading_codes(' '.join(row)) if not single_scope else {code}
                if len(rowcodes) == 1: table_scope = next(iter(rowcodes))
                if not table_scope or table_scope != code: continue
                left, right = str(row[oi] or ''), str(row[ni] or '')
                if not left.strip() or not right.strip(): continue
                olds = match_names(left, old, bare=True); news = match_names(right, new, bare=True)
                if not olds or not news:
                    if village_mentions(left) and village_mentions(right):
                        store.issue('extract', 'table_names_not_in_catalog', json_text({'locator':unit['locator'],'old_cell':left,'new_cell':right}), ward['province_code'], code, str(doc['id']))
                    continue
                if len({key(x['name']) for x in olds}) > 1 and len({key(x['name']) for x in news}) > 1:
                    store.issue('extract', 'ambiguous_many_to_many_table', ' | '.join(row), ward['province_code'], code, str(doc['id'])); continue
                evidence = ' | '.join(row)
                # Before/after table is evidence of the relationship, not of complete territorial transfer.
                scope = 'partial' if re.search(r'một phần|điều chỉnh một phần', canonical_text(left)) else 'remainder' if 'phần còn lại' in canonical_text(left) else 'whole' if 'toàn bộ' in canonical_text(left) else 'unknown'
                mentions = village_mentions(left)
                if len(mentions) > len({key(x['name']) for x in olds}):
                    store.issue('extract','document_old_name_differs_from_catalog',left,ward['province_code'],code,str(doc['id']))
                for a in olds:
                    for b in news:
                        output.append(make_mapping(doc,ward,a,b,olds,news,evidence,
                                                   f"{unit['locator']}, table {table['index']}, row {ri+1}", 'structured_table',meta,relationship_scope(left,a,scope)))
        # Prose is processed only within a uniquely identified commune scope.
        if not unit_eligible: continue
        # Sentence boundaries and numbered paragraphs keep separate legal rules apart.
        paragraphs = re.split(r'\n\s*\(?\d+[.)]\s+', text)
        blocks = [block for paragraph in paragraphs for block in re.split(r'(?<=[.;])\s+', ' '.join(paragraph.split()))]
        for block in blocks:
            if len(block) > 5000 or len(block) < 15: continue
            trigger = re.search(r'\b(?:sáp nhập|hợp nhất|sắp xếp|đổi tên|chia|nhập|thành lập|giữ nguyên|không thực hiện sắp xếp)\b', block, re.I)
            if not trigger: continue
            reverse = re.search(r'(?:trên cơ sở|từ việc)\s+(?:sáp nhập|hợp nhất|nhập|sắp xếp)', block, re.I)
            if reverse and re.search(r'thành lập(?: mới)?\s+(?:' + PREFIX + r')\b',block[:reverse.start()],re.I):
                left=block[reverse.start():]; right=block[:reverse.start()]
                olds=match_names(numbered_list(left),old); news=match_names(right,new)
                if olds and news and not (len({key(x['name']) for x in olds})>1 and len({key(x['name']) for x in news})>1):
                    lk=canonical_text(left)
                    scope='partial' if 'một phần' in lk else 'remainder' if 'phần còn lại' in lk else 'whole' if 'toàn bộ' in lk else 'unknown'
                    for a in olds:
                        for b in news:
                            output.append(make_mapping(doc,ward,a,b,olds,news,block,unit['locator'],'explicit_prose_reverse',meta,relationship_scope(left,a,scope)))
                continue
            destination = list(re.finditer(r'(?:thành(?: lập)?|tên gọi(?: là)?|tên mới(?: là)?|đặt tên(?: là)?)\s+(?=(?:' + PREFIX + r')\b)', block, re.I))
            if not destination:
                if re.search(r'giữ nguyên|không thực hiện sắp xếp|không sáp nhập', block, re.I):
                    olds = match_names(block, old); news = match_names(block, new)
                    for a in olds:
                        for b in news:
                            if key(a['name']) == key(b['name']):
                                output.append(make_mapping(doc,ward,a,b,[a],[b],block,unit['locator'],'unchanged_explicit_statement',meta,'whole'))
                continue
            # The final destination marker is nearest the new settlement name.
            m = destination[-1]; left = block[:m.start()]; right = block[m.end():]
            olds = match_names(numbered_list(left), old); news = match_names(right, new)
            if not olds or not news: continue
            if len({key(x['name']) for x in olds}) > 1 and len({key(x['name']) for x in news}) > 1: continue
            left_key = canonical_text(left)
            scope = 'partial' if 'một phần' in left_key else 'remainder' if 'phần còn lại' in left_key else 'whole' if 'toàn bộ' in left_key else 'unknown'
            for a in olds:
                for b in news:
                    output.append(make_mapping(doc,ward,a,b,olds,news,block,unit['locator'],'explicit_prose',meta,relationship_scope(left,a,scope)))
    if any(u.get('ocr_lines') for u in parsed['units']) or any('OCR' in w for w in parsed.get('warnings',[])):
        for m in output:
            m.requires_review = True
            m.verification_status = 'evidence_matched_requires_review' if m.document_status != 'proposal' else 'proposal_evidence_only'
            m.notes += '; vietnamese_OCR_requires_visual_review'
    # A name shared by several source catalog rows cannot identify the origin.
    old_counts = collections.Counter(key(v['name']) for v in old)
    new_counts = collections.Counter(key(v['name']) for v in new)
    for m in output:
        if old_counts[key(m.old_village_name)] > 1 or new_counts[key(m.new_village_name)] > 1:
            m.requires_review = True
            m.verification_status = 'proposal_evidence_only' if m.document_status == 'proposal' else 'evidence_matched_requires_review'
            m.notes += '; duplicate_name_in_ward_catalog_origin_unresolved'
    # A statement repeated as both PDF text and extracted table is still one edge per source.
    unique = {}
    for m in output:
        k = (m.old_village_id,m.new_village_id)
        if k not in unique or (unique[k].extraction_method != 'structured_table' and m.extraction_method == 'structured_table'):
            unique[k] = m
    incoming=collections.defaultdict(set);outgoing=collections.defaultdict(set)
    for m in unique.values():
        incoming[m.new_village_id].add(m.old_village_id)
        outgoing[m.old_village_id].add(m.new_village_id)
    for m in unique.values():
        if m.scope_detail in ('partial','remainder'):continue
        if len(outgoing[m.old_village_id])>1:
            m.mapping_type='split';m.requires_review=True
            m.verification_status='proposal_evidence_only' if m.document_status=='proposal' else 'evidence_matched_requires_review'
        elif len(incoming[m.new_village_id])>1:m.mapping_type='merge'
    return list(unique.values())


def extract_documents(store, province=None, wards=None, force=False):
    docs = store.selected_docs(province, wards, ['parsed'])
    count = 0
    for d in docs:
        path = store.root / 'text' / (d['sha256'] + '.json')
        if not path.exists(): continue
        parsed = json.loads(path.read_text())
        stale=store.rows("SELECT id FROM mappings WHERE doc_id=? AND json_extract(payload,'$.document_sha256')!=? LIMIT 1",(d['id'],d['sha256']))
        if stale:store.execute('DELETE FROM extraction WHERE doc_id=?',(d['id'],))
        # Public files hosted by an external CMS/CDN retain the referring official
        # portal as provenance; domain suffix alone would misclassify them.
        ancestor=d; visited=set()
        while ancestor.get('parent_id') and ancestor['parent_id'] not in visited:
            visited.add(ancestor['parent_id'])
            parents=store.rows('SELECT * FROM documents WHERE id=?',(ancestor['parent_id'],))
            if not parents: break
            ancestor=parents[0]
            host=urlsplit(ancestor['final_url'] or ancestor['url']).hostname or ''
            if host.endswith('.gov.vn') and ancestor['state'] in ('downloaded','parsed','needs_ocr'):
                d['_official_source']=True;d['_official_parent_url']=ancestor['final_url'] or ancestor['url'];break
        scopes = store.rows('SELECT DISTINCT province_code,ward_code FROM scopes WHERE doc_id=?', (d['id'],))
        explicit = {x['ward_code'] for x in scopes if x['ward_code']}
        if not explicit:
            explicit = {r['ward_code'] for s in scopes for r in store.rows("SELECT ward_code FROM wards WHERE version='new' AND province_code=?",(s['province_code'],))}
        if wards: explicit &= set(wards)
        for code in sorted(explicit):
            prev = store.rows('SELECT state FROM extraction WHERE doc_id=? AND ward_code=? AND parser_version=?',(d['id'],code,PARSER_VERSION))
            if prev and prev[0]['state']=='done' and not force: continue
            ww = store.ward_catalog(code)
            if len(ww) != 1: continue
            try:
                mappings = extract_for_ward(store,d,ww[0],parsed,single_scope=len(explicit)==1 and any(s['ward_code']==code for s in scopes))
                with store.db:
                    store.db.execute('DELETE FROM mappings WHERE doc_id=? AND ward_code=?',(d['id'],code))
                    for m in mappings:
                        identity = digest(f'{d["id"]}:{m.old_village_id}:{m.new_village_id}'.encode())[:32]
                        store.db.execute('INSERT OR REPLACE INTO mappings VALUES(?,?,?,?,?,?)',(identity,d['id'],code,m.old_village_id,m.new_village_id,m.model_dump_json()))
                    store.db.execute('INSERT OR REPLACE INTO extraction VALUES(?,?,?,?,?,?)',(d['id'],code,PARSER_VERSION,'done',json_text({'mappings':len(mappings)}),now()))
                count += len(mappings)
                if mappings: LOG.info('Extracted doc=%s ward=%s: %s mapping edges (%s)',d['id'],code,len(mappings),metadata(parsed)['document_status'])
            except Exception as exc:
                store.execute('INSERT OR REPLACE INTO extraction VALUES(?,?,?,?,?,?)',(d['id'],code,PARSER_VERSION,'error',str(exc)[:1000],now()))
                LOG.exception('Extraction failed doc=%s ward=%s',d['id'],code)
    return count
