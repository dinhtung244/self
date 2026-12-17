"""Read every worksheet and every nonempty input cell, preserving provenance."""
import collections
import json
import re
import zipfile
from pathlib import Path, PurePosixPath
from urllib.parse import urljoin
from xml.etree import ElementTree as ET

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

from .core import ROOT, LOG, Store, norm, key, area_key, digest, canonical_url, json_text, now

URL_RE = re.compile(r'https?://[^\s<>"\u201c\u201d]+', re.I)


def urls_from(value):
    if not isinstance(value, str):
        return []
    output=[]
    for raw in URL_RE.findall(value):
        url=raw.rstrip('.,;\'')
        for closing,opening in [(')', '('),(']', '['),('}', '{')]:
            while url.endswith(closing) and url.count(closing)>url.count(opening):url=url[:-1]
        output.append(url)
    return output


def code_string(value, width):
    if value is None or value == '':
        return ''
    if isinstance(value, (int, float)):
        if float(value).is_integer() and value >= 0:
            return str(int(value)).zfill(width)
        return str(value)
    value = str(value).strip()
    return value.zfill(width) if value.isdigit() and len(value) <= width else value


def native_links(path):
    """Read OOXML hyperlink relationships, including ranges, without losing IDs."""
    ns = {'s': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main',
          'r': 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'}
    pns = {'p': 'http://schemas.openxmlformats.org/package/2006/relationships'}
    output = {}
    with zipfile.ZipFile(path) as z:
        rels = ET.fromstring(z.read('xl/_rels/workbook.xml.rels'))
        targets = {r.attrib['Id']: r.attrib['Target'] for r in rels}
        workbook = ET.fromstring(z.read('xl/workbook.xml'))
        for s in workbook.find('s:sheets', ns):
            rid = s.attrib['{' + ns['r'] + '}id']
            target = targets[rid]
            target = target.lstrip('/') if target.startswith('/') else str(PurePosixPath('xl') / target)
            relpath = str(PurePosixPath(target).parent / '_rels' / (PurePosixPath(target).name + '.rels'))
            mapping = {}
            if relpath in z.namelist():
                rr = ET.fromstring(z.read(relpath))
                mapping = {r.attrib['Id']: r.attrib['Target'] for r in rr if r.attrib.get('TargetMode') == 'External'}
            sheet = ET.fromstring(z.read(target))
            for h in sheet.findall('s:hyperlinks/s:hyperlink', ns):
                rid = h.attrib.get('{' + ns['r'] + '}id')
                link = mapping.get(rid, '')
                if link.startswith(('http://', 'https://')):
                    output.setdefault(s.attrib['name'], []).append((h.attrib['ref'], link))
    return output


def serialize_cell(cell):
    value = cell.value
    if cell.data_type == 'f' and not isinstance(value, str):
        value = {'formula': getattr(value, 'text', ''), 'ref': getattr(value, 'ref', '')}
    return {'type': cell.data_type, 'value': value}


def import_inputs(store: Store, old_path=None, new_path=None):
    old_path = Path(old_path or ROOT / 'data/DonViHanhChinh2025.xlsx')
    new_path = Path(new_path or ROOT / 'data/DonViHanhChinh2026.xlsx')
    reference = {}
    ref = ROOT.parent / 'xa-cu-moi.csv'
    if ref.exists():
        import csv
        with ref.open(encoding='utf-8-sig') as f:
            for r in csv.DictReader(f):
                reference[r['ma_xa_moi']] = (r['ma_tinh'], r['ten_tinh'], r['ten_xa_moi'])
    analysis_path = store.root / 'input_analysis.json'
    analysis = json.loads(analysis_path.read_text()) if analysis_path.exists() else {}
    for version, path in [('old', old_path), ('new', new_path)]:
        filehash = digest(path.read_bytes())
        previous = store.rows('SELECT * FROM inputs WHERE version=?', (version,))
        if previous:
            if previous[0]['sha256'] != filehash:
                raise ValueError('Input changed; use a new work directory to preserve provenance: ' + str(path))
            LOG.info('Input unchanged; reusing imported %s', version)
            continue
        # Recover an interrupted import without duplicating partially written rows.
        for table in ('raw_rows', 'wards', 'villages', 'urls'):
            store.execute(f'DELETE FROM {table} WHERE version=?', (version,))
        wb = load_workbook(path, read_only=True, data_only=False)
        links = native_links(path)
        # Source names are read from the summary, not guessed from romanized sheet names.
        provinces = {}
        for row in wb['00'].iter_rows(values_only=True):
            if len(row) > 1 and row[1] and not str(row[1]).startswith('='):
                c = code_string(row[0], 2)
                if re.fullmatch(r'\d{2}', c):
                    provinces[c] = str(row[1]).strip()
        sheet_stats = []
        pending_links = []
        for ws in wb:
            match = re.match(r'^(\d{2})[-_]', ws.title)
            province = match.group(1) if match else ''
            pname = provinces.get(province, ws.title)
            current_code = ''; current_name = ''; seen_wards = set(); nonempty = 0; header_count=0
            row_scopes = {}
            for row_no, cells in enumerate(ws.iter_rows(), 1):
                vals = [c.value for c in cells]
                if not any(v is not None for v in vals):
                    continue
                nonempty += 1
                payload = {get_column_letter(i + 1): serialize_cell(c) for i, c in enumerate(cells) if c.value is not None}
                store.db.execute('INSERT INTO raw_rows VALUES(?,?,?,?)', (version, ws.title, row_no, json_text(payload)))
                a = vals[0] if vals else None
                b = vals[1] if len(vals) > 1 else None
                d = vals[3] if len(vals) > 3 else None
                if province and b and re.match(r'^(?:xã|phường|đặc khu)\s+', norm(b)):
                    header_count+=1
                    current_code = code_string(a, 5)
                    current_name = ' '.join(str(b).split())
                    valid = bool(re.fullmatch(r'\d{5}', current_code))
                    wid = f'{version}:{ws.title}:{row_no}'
                    if not valid:
                        store.issue('inputs', 'invalid_ward_code', str(a), province, current_code, wid)
                    if current_code in seen_wards:
                        store.issue('inputs', 'duplicate_ward_header', current_name, province, current_code, wid)
                    seen_wards.add(current_code)
                    method = 'validated_code'
                    if reference and (current_code not in reference or reference[current_code][0] != province):
                        store.issue('inputs', 'ward_code_not_in_reference_province', current_name, province, current_code, wid)
                        valid = False; method = 'unverified_code'
                    elif reference and area_key(reference[current_code][2]) != area_key(current_name):
                        store.issue('inputs', 'ward_name_differs_from_reference', reference[current_code][2] + ' / ' + current_name, province, current_code, wid)
                    store.db.execute('INSERT INTO wards VALUES(?,?,?,?,?,?,?,?,?,?)',
                                     (wid, version, province, pname, current_code, current_name, ws.title, row_no, int(valid), method))
                row_scopes[row_no] = (province, current_code)
                if province and d is not None and isinstance(d, str) and not d.startswith('='):
                    if current_code:
                        vid = f'{version}:{ws.title}:{row_no}:D'
                        name = ' '.join(d.split())
                        ordinal = str(vals[2]) if len(vals) > 2 and isinstance(vals[2], (int, float, str)) and not str(vals[2]).startswith('=') else ''
                        store.db.execute('INSERT INTO villages VALUES(?,?,?,?,?,?,?,?,?,?)',
                                         (vid, version, province, current_code, current_name, name, key(name), ws.title, row_no, ordinal))
                    else:
                        store.issue('inputs', 'village_without_ward', d, province, '', f'{version}:{ws.title}:{row_no}')
                for ci, value in enumerate(vals, 1):
                    text = value if isinstance(value, str) else getattr(value, 'text', '')
                    for url in urls_from(text):
                        cell = f'{get_column_letter(ci)}{row_no}'
                        up = province
                        if ws.title == '00':
                            up = code_string(a, 2)
                            if not re.fullmatch(r'\d{2}', up): up = ''
                        pending_links.append((version, up, current_code if province else '', ws.title, cell, url, canonical_url(url), 'formula' if cells[ci-1].data_type == 'f' else 'text'))
            for ref_range, url in links.get(ws.title, []):
                rr = int(re.search(r'\d+', ref_range).group())
                up, wc = row_scopes.get(rr, (province, ''))
                pending_links.append((version, up, wc, ws.title, ref_range, url, canonical_url(url), 'hyperlink'))
            if not province:
                store.issue('inputs', 'non_province_sheet_preserved_not_catalogued', f'{nonempty} nonempty rows', '', '', f'{version}:{ws.title}')
            sheet_stats.append({'sheet': ws.title, 'province_code': province, 'rows': nonempty, 'ward_headers': header_count,'unique_original_codes':len(seen_wards)})
            store.db.commit()
        for link in pending_links:
            store.db.execute('INSERT OR IGNORE INTO urls(version,province_code,ward_code,sheet,cell,url,canonical,kind) VALUES(?,?,?,?,?,?,?,?)', link)
        store.db.execute('INSERT INTO inputs VALUES(?,?,?,?)', (version, str(path.resolve()), filehash, now()))
        store.db.commit(); wb.close()
        analysis[version] = {'file': str(path), 'sha256': filehash, 'sheets': sheet_stats}
    # Join only checked identifiers, or a unique province+ward-name pair if code differs.
    old = store.rows("SELECT * FROM wards WHERE version='old'")
    new = store.rows("SELECT * FROM wards WHERE version='new'")
    old_names = collections.defaultdict(list)
    for w in old: old_names[(w['province_code'], area_key(w['ward_name']))].append(w)
    for w in new:
        candidates = [x for x in old if x['ward_code'] == w['ward_code'] and x['province_code'] == w['province_code']]
        if len(candidates) != 1:
            candidates = old_names[(w['province_code'], area_key(w['ward_name']))]
            if len(candidates) != 1:
                store.issue('inputs', 'ward_join_unresolved', str(len(candidates)) + ' name candidates', w['province_code'], w['ward_code'], w['id'])
        elif area_key(candidates[0]['ward_name']) != area_key(w['ward_name']):
            store.issue('inputs', 'old_new_ward_name_difference', candidates[0]['ward_name'] + ' / ' + w['ward_name'], w['province_code'], w['ward_code'], w['id'])
    for r in store.rows('SELECT version,province_code,ward_code,name_key,COUNT(*) AS n FROM villages GROUP BY version,province_code,ward_code,name_key HAVING COUNT(*)>1'):
        store.issue('inputs', 'duplicate_village_name', json_text(r), r['province_code'], r['ward_code'], r['version'] + ':' + r['ward_code'] + ':' + r['name_key'])
    for u in store.rows("SELECT * FROM urls ORDER BY CASE WHEN version='new' THEN 0 ELSE 1 END,id"):
        if u['province_code']:
            priority = 0 if u['version'] == 'new' else 50
            host = __import__('urllib.parse', fromlist=['urlsplit']).urlsplit(u['canonical']).hostname or ''
            if not host.endswith('.gov.vn'): priority += 10
            store.enqueue(u['canonical'], u['province_code'], u['ward_code'], f"excel:{u['version']}:{u['sheet']}!{u['cell']}", priority)
    (store.root / 'input_analysis.json').write_text(json_text(analysis), encoding='utf-8')
    totals = {v: {'wards': len(store.rows('SELECT id FROM wards WHERE version=?', (v,))),
                  'villages': store.rows('SELECT COUNT(*) AS n FROM villages WHERE version=?', (v,))[0]['n']} for v in ('old', 'new')}
    LOG.info('Imported %s; %s source URLs, %s unique documents', totals,
             store.rows('SELECT COUNT(*) AS n FROM urls')[0]['n'], store.rows('SELECT COUNT(*) AS n FROM documents')[0]['n'])
    return totals


def repair_codes(store):
    """Resolve wrong/repeated Excel codes only using a unique province+name key.

    Original values remain in raw_rows and the immutable input workbooks.
    The independently supplied commune crosswalk is recorded in every repair.
    """
    import csv
    reference_path = ROOT.parent / 'xa-cu-moi.csv'
    if not reference_path.exists(): return 0
    by_name = collections.defaultdict(set); by_code = {}
    with reference_path.open(encoding='utf-8-sig') as f:
        for r in csv.DictReader(f):
            by_name[(r['ma_tinh'], area_key(r['ten_xa_moi']))].add(r['ma_xa_moi'])
            by_code[r['ma_xa_moi']] = r
    changed = 0
    for version in ('old', 'new'):
        wards = store.rows('SELECT * FROM wards WHERE version=? ORDER BY sheet,row_no', (version,))
        for i, w in enumerate(wards):
            options = by_name[(w['province_code'], area_key(w['ward_name']))]
            candidate = next(iter(options)) if len(options) == 1 else None
            if not candidate or candidate == w['ward_code']: continue
            end = wards[i+1]['row_no'] if i+1 < len(wards) and wards[i+1]['sheet'] == w['sheet'] else 10**9
            original = w['ward_code']
            store.execute('UPDATE wards SET ward_code=?,code_valid=1,join_method=? WHERE id=?', (candidate, 'unique_province_name_reference', w['id']))
            store.execute('UPDATE villages SET ward_code=? WHERE version=? AND sheet=? AND row_no>? AND row_no<?', (candidate, version, w['sheet'], w['row_no'], end))
            for u in store.rows('SELECT id,cell FROM urls WHERE version=? AND sheet=?', (version, w['sheet'])):
                rr = re.search(r'\d+', u['cell'])
                if rr and w['row_no'] <= int(rr.group()) < end:
                    store.execute('UPDATE urls SET ward_code=? WHERE id=?', (candidate, u['id']))
            store.issue('inputs', 'ward_code_repaired_by_unique_province_name',
                        json_text({'original_code': original, 'normalized_code': candidate, 'ward_name': w['ward_name'],
                                   'reference': str(reference_path.resolve()), 'reference_sha256': digest(reference_path.read_bytes())}),
                        w['province_code'], candidate, w['id'])
            changed += 1
    if changed:
        store.execute("DELETE FROM scopes WHERE origin LIKE 'excel:%'")
        for u in store.rows('SELECT * FROM urls'):
            if u['province_code']:
                store.enqueue(u['canonical'], u['province_code'], u['ward_code'],
                              f"excel:{u['version']}:{u['sheet']}!{u['cell']}", 0 if u['version'] == 'new' else 50)
    LOG.info('Repaired %s ward code headers against unique province/name reference; raw cells preserved', changed)
    return changed
