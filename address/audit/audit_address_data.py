"""Read-only audit of supplied address sources; no customer data is used.

Usage:
  PYTHONPATH=/private/tmp/vn-address-audit/deps python3 audit/audit_address_data.py

Requires pyshp and shapely for the spatial diagnostic. Hugging Face input files
are downloaded separately and pinned by hf-metadata.json in the cache directory.
Spatial and cross-source disagreement counts are diagnostics, not accuracy scores.
"""
import collections
import csv
import io
import json
from pathlib import Path
import re
import unicodedata
import zipfile
import osmium

ROOT = Path(__file__).resolve().parents[1]
CACHE = Path('/private/tmp/vn-address-audit')
OUT = ROOT / 'audit' / 'results'
OUT.mkdir(parents=True, exist_ok=True)


def read_csv(path):
    with open(path, encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def norm(s):
    s = unicodedata.normalize('NFD', s.strip().lower()).replace('đ', 'd')
    s = ''.join(c for c in s if unicodedata.category(c) != 'Mn')
    # Input contains duplicated prefixes such as 'Phường Phường 12'.
    s = re.sub(r'^(?:(?:thanh pho|thu do|tp[. ]*|tinh|quan|huyen|thi xa|phuong|xa|thi tran|dac khu)\s*)+', '', s)
    s = re.sub('[^a-z0-9]', '', s)
    if s.isdigit():
        s = str(int(s))
    return 'hue' if s == 'thuathienhue' else s


def write_csv(name, rows):
    if not rows:
        return
    with (OUT / name).open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


local = read_csv(ROOT / 'xa-cu-moi.csv')
groups = collections.defaultdict(list)
idx = collections.defaultdict(list)
for r in local:
    if r['ma_xa_cu']:
        groups[r['ma_xa_cu']].append(r)
        idx[tuple(norm(r[x]) for x in ('tinh_cu', 'quan_huyen_cu', 'ten_xa_cu'))].append(r)

fanout = collections.Counter(len({r['ma_xa_moi'] for r in rr}) for rr in groups.values())
split_codes = {code for code, rr in groups.items() if len({r['ma_xa_moi'] for r in rr}) > 1}
split_rows = [r for r in local if r['ma_xa_cu'] in split_codes]
write_csv('old_wards_with_multiple_destinations.csv', split_rows)
write_csv('rows_without_old_code.csv', [r for r in local if not r['ma_xa_cu']])
province_stats = []
for province in sorted({r['tinh_cu'] for r in local if r['tinh_cu']}):
    codes = {r['ma_xa_cu'] for r in local if r['tinh_cu'] == province and r['ma_xa_cu']}
    province_stats.append({'old_province': province, 'old_codes': len(codes),
                           'split_old_codes': len(codes & split_codes)})
write_csv('split_counts_by_old_province.csv', province_stats)

result = {
    'audit_date': '2026-12-05',
    'method': {
        'crosscheck': 'Exact tuple match after stripping repeated admin prefixes, punctuation, accents, numeric leading zeros; Thua Thien Hue aliases Hue. No fuzzy matching. Missing code is excluded from cardinality.',
        'limitations': 'Local mapping and OSM have not been comprehensively verified against authoritative boundaries. Cross-source conflicts do not alone establish which source is wrong. No real shop orders supplied, so no production accuracy/coverage estimate.',
    },
    'local_mapping': {
        'rows': len(local), 'old_codes_nonempty': len(groups),
        'new_codes': len({r['ma_xa_moi'] for r in local}),
        'old_provinces_nonempty': len({r['tinh_cu'] for r in local if r['tinh_cu']}),
        'new_province_codes': len({r['ma_tinh'] for r in local}),
        'fanout_by_distinct_old_code': dict(fanout),
        'split_old_codes': len(split_codes),
        'single_destination_pct_of_old_codes': round(100 * fanout[1] / len(groups), 4),
        'missing': {k: sum(not r[k].strip() for r in local) for k in local[0]},
        'scope_counts': dict(collections.Counter(r['pham_vi'] for r in local)),
        'single_destination_non_whole_scope': [rr[0] for rr in groups.values() if len(rr) == 1 and rr[0]['pham_vi'] != 'toàn bộ'],
    },
}

hf = read_csv(CACHE / 'vietnam_full_address.converted_enriched.csv')
raw = read_csv(CACHE / 'vietnam_full_address.csv')
counts = collections.Counter()
examples = collections.defaultdict(list)
diagnostics = []
for r in hf:
    k = tuple(norm(r[x]) for x in ('city', 'district', 'ward'))
    candidates = idx.get(k, [])
    if not candidates:
        label = 'old_key_not_found'
    elif not r['full_address_new']:
        label = 'no_output'
    else:
        pieces = r['full_address_new'].rsplit(',', 2)
        valid = {(norm(c['ten_tinh']), norm(c['ten_xa_moi'])) for c in candidates}
        if len(pieces) != 3:
            label = 'unparseable_new_output'
        elif (norm(pieces[-1]), norm(pieces[-2])) not in valid:
            label = 'outside_local_candidate_set'
        elif len({c['ma_xa_moi'] for c in candidates}) > 1:
            label = 'in_candidates_but_old_ward_split'
        else:
            label = 'agrees_with_single_candidate'
    counts[label] += 1
    row = {'index': r['index'], 'old': r['full_address'], 'new': r['full_address_new'],
           'diagnostic': label,
           'local_candidates': json.dumps([(c['ma_xa_moi'], c['ten_xa_moi'], c['ten_tinh']) for c in candidates], ensure_ascii=False)}
    if len(examples[label]) < 8:
        examples[label].append(row)
    diagnostics.append(row)
write_csv('hf_mapping_crosscheck.csv', diagnostics)
hfkeys = {tuple(norm(r[x]) for x in ('city', 'district', 'ward')) for r in hf}
result['huggingface'] = {
    'revision': json.loads((CACHE / 'hf-metadata.json').read_text()).get('sha'),
    'rows': len(hf), 'raw_rows': len(raw),
    'old_address_columns_same_in_both_files': all(all(a[k] == b[k] for k in ('full_address', 'street', 'ward', 'district', 'city')) for a, b in zip(raw, hf)) and len(raw) == len(hf),
    'unique_old_admin_tuples_raw': len({(r['city'], r['district'], r['ward']) for r in hf}),
    'unique_ward_name_strings': len({r['ward'] for r in hf}),
    'normalized_old_admin_keys': len(hfkeys),
    'normalized_keys_found_in_local': sum(k in idx for k in hfkeys),
    'missing': {k: sum(not r[k].strip() for r in hf) for k in hf[0]},
    'crosscheck_counts': dict(counts), 'crosscheck_examples': dict(examples),
}
old_columns = ('full_address', 'street', 'ward', 'district', 'city')
old_differences = collections.Counter()
old_difference_examples = []
for i, (a, b) in enumerate(zip(raw, hf)):
    differences = {k: (a[k], b[k]) for k in old_columns if a[k] != b[k]}
    old_differences.update(differences.keys())
    if differences and len(old_difference_examples) < 5:
        old_difference_examples.append({'row': i + 1, 'differences': differences})
result['huggingface']['old_column_difference_counts_by_row_position'] = dict(old_differences)
result['huggingface']['old_column_difference_examples'] = old_difference_examples

geo = list(csv.reader(open(ROOT / 'VN/VN.txt'), delimiter='\t'))
result['geonames'] = {
    'rows': len(geo), 'feature_codes': dict(collections.Counter(r[7] for r in geo)),
    'min_modification_date': min(r[18] for r in geo),
    'max_modification_date': max(r[18] for r in geo),
    'schema_notes': 'Point gazetteer; no old/new crosswalk or administrative polygons. Admin codes follow GeoNames conventions, not necessarily Vietnamese official codes.',
}

with osmium.io.Reader(str(ROOT / 'vietnam-250101.osm.pbf')) as pbf_reader:
    pbf_header = pbf_reader.header()
    historical_metadata = {k: pbf_header.get(k) for k in (
        'generator', 'osmosis_replication_timestamp',
        'osmosis_replication_sequence_number', 'osmosis_replication_base_url')}


class RelationAudit(osmium.SimpleHandler):
    def __init__(self):
        super().__init__()
        self.total_relations = 0
        self.admin_levels = collections.Counter()

    def relation(self, relation):
        self.total_relations += 1
        if relation.tags.get('boundary') == 'administrative':
            self.admin_levels[relation.tags.get('admin_level', '')] += 1


historical_audit = RelationAudit()
historical_audit.apply_file(str(ROOT / 'vietnam-250101.osm.pbf'), locations=False)
result['historical_pbf'] = {
    'header': historical_metadata,
    'total_relations': historical_audit.total_relations,
    'administrative_relation_levels': dict(historical_audit.admin_levels),
    'warning': 'Counts include cross-border relations in the extract; they are not counts of Vietnamese administrative units. Relation tags inspected; complete polygon assembly and house-address geocoding not evaluated.',
}

import shapefile
from shapely.geometry import shape, Point
from shapely.strtree import STRtree

with zipfile.ZipFile(ROOT / 'vietnam-261130-free.shp.zip') as z:
    prefix = 'gis_osm_adminareas_a_free_1'
    reader = shapefile.Reader(shp=io.BytesIO(z.read(prefix + '.shp')),
                              shx=io.BytesIO(z.read(prefix + '.shx')),
                              dbf=io.BytesIO(z.read(prefix + '.dbf')))
    boundaries = []
    unreadable_shapes = []
    all_admin_records = []
    for i, record in enumerate(reader.iterRecords()):
        rec = record.as_dict()
        all_admin_records.append(rec)
        try:
            geometry = shape(reader.shape(i).__geo_interface__)
        except (shapefile.ShapefileException, ValueError) as exc:
            unreadable_shapes.append({'record_index': i, **rec, 'error': str(exc)})
            continue
        boundaries.append((rec, geometry))
    result['shapefile'] = {
        'readme': z.read('README').decode(),
        'admin_features': len(all_admin_records),
        'admin_classes': dict(collections.Counter(r['fclass'] for r in all_admin_records)),
        'unique_osm_ids_by_class': {c: len({r['osm_id'] for r in all_admin_records if r['fclass'] == c}) for c in {r['fclass'] for r in all_admin_records}},
        'unreadable_shapes': unreadable_shapes,
        'admin_fields': [f[0] for f in reader.fields[1:]],
        'invalid_admin_geometries': sum(not g.is_valid for r, g in boundaries),
        'level4_names': [r['name'] for r, g in boundaries if r['fclass'] == 'admin_level4'],
        'local_province_names_absent_from_level4': sorted({r['ten_tinh'] for r in local if norm(r['ten_tinh']) not in {norm(rec['name']) for rec, geom in boundaries if rec['fclass'] == 'admin_level4'}}),
    }

provinces = [(r, g) for r, g in boundaries if r['fclass'] == 'admin_level4' and g.is_valid]
wards = [(r, g) for r, g in boundaries if r['fclass'] == 'admin_level6' and g.is_valid]
prov_tree = STRtree([g for r, g in provinces])
ward_tree = STRtree([g for r, g in wards])
spatial_counts = collections.Counter()
spatial_examples = collections.defaultdict(list)
spatial_rows = []
for r in hf:
    try:
        lat, lon = float(r['latitude']), float(r['longitude'])
    except ValueError:
        spatial_counts['missing_or_invalid_coordinate'] += 1
        continue
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        spatial_counts['coordinate_out_of_range'] += 1
        continue
    p = Point(lon, lat)
    ps = [provinces[int(i)][0]['name'] for i in prov_tree.query(p, predicate='covered_by')]
    ws = [wards[int(i)][0]['name'] for i in ward_tree.query(p, predicate='covered_by')]
    parts = r['full_address_new'].rsplit(',', 2)
    if not r['full_address_new']:
        label = 'no_new_output'
    elif not ps:
        label = 'coordinate_not_in_valid_level4_polygon'
    elif norm(parts[-1]) not in {norm(x) for x in ps}:
        label = 'coordinate_province_differs_from_new_output'
    elif not ws:
        label = 'province_agrees_no_valid_level6_polygon'
    elif len(parts) < 3 or norm(parts[-2]) not in {norm(x) for x in ws}:
        label = 'province_agrees_ward_name_differs'
    else:
        label = 'coordinate_admin_names_agree_with_new_output'
    spatial_counts[label] += 1
    row = {'index': r['index'], 'old': r['full_address'], 'new': r['full_address_new'],
           'latitude': lat, 'longitude': lon, 'diagnostic': label,
           'osm_provinces': ' | '.join(ps), 'osm_wards': ' | '.join(ws)}
    if len(spatial_examples[label]) < 8:
        spatial_examples[label].append(row)
    spatial_rows.append(row)
write_csv('hf_coordinate_crosscheck.csv', spatial_rows)
result['coordinate_diagnostic'] = {
    'counts': dict(spatial_counts), 'examples': dict(spatial_examples),
    'warning': 'Point-in-polygon against supplied OSM shapes, NOT authoritative address validation. Polygon vintage differs from HF conversion. Name comparison ignores admin type and does not prove exact location.',
}
(OUT / 'audit_summary.json').write_text(json.dumps(result, ensure_ascii=False, indent=2))
print(json.dumps({k: v for k, v in result.items() if k in ('local_mapping', 'huggingface', 'coordinate_diagnostic', 'shapefile')}, ensure_ascii=False, indent=2))
