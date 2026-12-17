#!/usr/bin/env python3
"""Small Vietmap v4 live probe. Uses only the Python standard library.

From the project directory:
  python3 vietmap_probe/probe.py suite --dry-run
  python3 vietmap_probe/probe.py suite
  python3 vietmap_probe/probe.py wards --province 'An Giang'
  python3 vietmap_probe/probe.py search --province 'An Giang' --ward 'Khánh Bình' --text 'ấp'

Put VIETMAP_API_KEY in the project .env.local or environment. The default suite
uses at most six requests (three Autocomplete calls and three Place calls).
Results do not establish exhaustive village coverage or independently verified
geographic accuracy. API reference:
https://maps.vietmap.vn/docs/map-api/autocomplete-version/autocomplete-v4/
https://maps.vietmap.vn/docs/map-api/place-v4/
"""
import argparse
import csv
from datetime import datetime
import json
import os
from pathlib import Path
import re
import sys
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
HERE = Path(__file__).resolve().parent
API = 'https://maps.vietmap.vn/api'
REVISION = '3d4de65f957328b07bccb6e6716b73198610a7aa'
CATALOG = f'https://raw.githubusercontent.com/vietmap-company/vietnam_administrative_address/{REVISION}/admin_new'


def norm(value):
    value = unicodedata.normalize('NFC', str(value).strip().lower())
    # Strip typed prefixes before removing accents: Tịnh Biên is a place name,
    # while 'Tỉnh' is an administrative prefix.
    value = re.sub(r'^(?:(?:thành phố|thanh pho|thủ đô|thu do|tỉnh|tinh|quận|quan|huyện|huyen|thị xã|thi xa|phường|phuong|xã|xa|thị trấn|thi tran|đặc khu|dac khu)\s+|tp[.\s]+)+', '', value)
    value = unicodedata.normalize('NFD', value).replace('đ', 'd')
    value = ''.join(c for c in value if unicodedata.category(c) != 'Mn')
    value = re.sub('[^a-z0-9]', '', value)
    if value.isdigit():
        value = str(int(value))
    return 'hue' if value == 'thuathienhue' else value


def load_key():
    key = os.environ.get('VIETMAP_API_KEY', '').strip()
    if key:
        return key
    env = ROOT / '.env.local'
    if env.exists():
        for line in env.read_text().splitlines():
            if line.strip().startswith('VIETMAP_API_KEY='):
                return line.strip().partition('=')[2].strip().strip('"\'')
    return ''


def redact(value, key):
    if isinstance(value, str):
        for secret in (key, urllib.parse.quote(key, safe=''), urllib.parse.quote_plus(key)):
            if secret:
                value = value.replace(secret, '[REDACTED]')
        return value
    if isinstance(value, list):
        return [redact(v, key) for v in value]
    if isinstance(value, dict):
        return {k: '[REDACTED]' if k.lower() in ('apikey', 'api_key', 'authorization') else redact(v, key) for k, v in value.items()}
    return value


def catalog(filename):
    path = HERE / 'cache' / filename
    if not path.exists():
        with urllib.request.urlopen(f'{CATALOG}/{filename}', timeout=20) as response:
            data = json.load(response)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False))
    data = json.loads(path.read_text())
    if not isinstance(data, dict):
        raise ValueError('Danh mục Vietmap không có cấu trúc mong đợi.')
    return data


def select_ward(province, ward):
    provinces = catalog('province.json')
    wards = catalog('ward.json')
    ps = [p for p in provinces.values() if norm(province) in (norm(p['name']), norm(p['name_with_type']), norm(p['code']))]
    if len(ps) != 1:
        raise ValueError(f'Không xác định duy nhất tỉnh/thành: {province}.')
    p = ps[0]
    ws = [w for w in wards.values() if str(w['parent_code']) == str(p['code']) and norm(ward) in (norm(w['name']), norm(w['name_with_type']), norm(w['code']))]
    if len(ws) != 1:
        raise ValueError(f'Không xác định duy nhất xã/phường: {ward}, {province}. Dùng lệnh wards để xem danh mục.')
    return p, ws[0]


class Client:
    def __init__(self, key):
        self.key = key
        self.requests = 0

    def get(self, endpoint, params):
        self.requests += 1
        url = f'{API}/{endpoint}?' + urllib.parse.urlencode({**params, 'apikey': self.key})
        request = urllib.request.Request(url, headers={'Accept': 'application/json', 'User-Agent': 'address-vietmap-probe/1.0'})
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                data = json.load(response)
                return {'http_status': response.status, 'data': redact(data, self.key)}
        except urllib.error.HTTPError as exc:
            messages = {401: 'Key không hợp lệ hoặc không được nhận diện.',
                        403: 'Key bị từ chối quyền truy cập.',
                        423: 'Hết hạn mức hoặc key chưa được bật API này.'}
            return {'http_status': exc.code, 'error': messages.get(exc.code, 'Vietmap trả về lỗi HTTP.'),
                    'body': redact(exc.read(2000).decode('utf-8', errors='replace'), self.key)}
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            # Never stringify a request exception: it can contain the key URL.
            return {'http_status': None, 'error': 'Không kết nối được, quá thời gian hoặc phản hồi không phải JSON.'}


def boundary(result, level):
    for item in result.get('boundaries') or []:
        if str(item.get('type')) == str(level):
            return item
    return None


def boundary_name(result, level):
    b = boundary(result, level)
    return (b.get('full_name') or b.get('name') or '') if b else ''


def mapping_index():
    index = {}
    with (ROOT / 'xa-cu-moi.csv').open(encoding='utf-8-sig', newline='') as f:
        for row in csv.DictReader(f):
            if row['ma_xa_cu']:
                key = tuple(norm(row[k]) for k in ('tinh_cu', 'quan_huyen_cu', 'ten_xa_cu'))
                index.setdefault(key, []).append(row)
                alias = row.get('ten_danh_muc_cu', '').strip()
                if alias and norm(alias) != key[2]:
                    index.setdefault((key[0], key[1], norm(alias)), []).append(row)
    return index


def check_pair(result, index):
    old = result.get('data_old')
    if not isinstance(old, dict):
        return {'status': 'missing_old_format', 'note': 'Không có định dạng cũ để đối chiếu.'}
    old_tuple = tuple(boundary_name(old, level) for level in (0, 1, 2))
    candidates = index.get(tuple(norm(x) for x in old_tuple), [])
    if not candidates:
        return {'status': 'unknown_old_key', 'old_admin': old_tuple,
                'note': 'Không tìm thấy bộ tên cũ trong CSV; chưa kết luận sai.'}
    target = (norm(boundary_name(result, 0)), norm(boundary_name(result, 2)))
    allowed = {(norm(c['ten_tinh']), norm(c['ten_xa_moi'])) for c in candidates}
    matched = target in allowed
    return {'status': ('consistent_unique' if len(allowed) == 1 else 'consistent_split_candidate') if matched else 'conflict',
            'old_admin': old_tuple,
            'used_catalog_name_alias': any(norm(c['ten_xa_cu']) != norm(old_tuple[2]) for c in candidates),
            'local_candidates': [{'code': c['ma_xa_moi'], 'ward': c['ten_xa_moi'],
                                  'province': c['ten_tinh'], 'scope': c['pham_vi']} for c in candidates],
            'note': 'Khớp phương án hành chính chưa chứng minh đúng vị trí của thôn/ấp.'}


def filter_check(result, province_id, ward_id):
    wb, pb = boundary(result, 2), boundary(result, 0)
    return {'ward': 'missing' if not wb else ('match' if str(wb.get('id')) == str(ward_id) else 'mismatch'),
            'province': 'missing' if not pb else ('match' if str(pb.get('id')) == str(province_id) else 'mismatch')}


def coordinates(place):
    if not isinstance(place, dict):
        return None
    try:
        lat, lng = float(place['lat']), float(place['lng'])
    except (TypeError, ValueError, KeyError):
        return None
    return {'lat': lat, 'lng': lng} if -90 <= lat <= 90 and -180 <= lng <= 180 else None


def probe(client, case, details, index, dry_run):
    province, ward = select_ward(case['province'], case['ward'])
    params = {'text': case['text'], 'layers': 'VILLAGE', 'cityId': province['code'],
              'wardId': ward['code'], 'admin_new': 'true', 'display_type': 5}
    report = {'case': case, 'selected_province': province, 'selected_ward': ward,
              'request': {'endpoint': 'autocomplete/v4', 'params': params},
              'complete_village_list': False, 'results': []}
    if dry_run:
        report['status'] = 'dry_run_not_called'
        return report
    response = client.get('autocomplete/v4', params)
    report['response'] = response
    if response['http_status'] != 200 or 'data' not in response:
        report['status'] = 'request_failed'
        return report
    if not isinstance(response['data'], list):
        report['status'] = 'unexpected_response_schema'
        return report
    report['status'] = 'ok' if response['data'] else 'no_results'
    report['result_count'] = len(response['data'])
    report['at_documented_limit'] = len(response['data']) >= 10
    for i, item in enumerate(response['data']):
        if not isinstance(item, dict):
            report['results'].append({'schema_error': 'Suggestion không phải object.'})
            continue
        row = {'name': item.get('name'), 'new_address': item.get('display'),
               'old_address': (item.get('data_old') or {}).get('display'),
               'filter_check': filter_check(item, province['code'], ward['code']),
               'mapping_check': check_pair(item, index)}
        if i < details and item.get('ref_id'):
            place = client.get('place/v4', {'refid': item['ref_id']})
            row['place_response'] = place
            p = place.get('data')
            row['coordinates'] = coordinates(p)
            if isinstance(p, dict):
                row['place_ward_check'] = 'missing' if p.get('ward_id') is None else ('match' if str(p.get('ward_id')) == str(ward['code']) else 'mismatch')
        report['results'].append(row)
    return report


def save_report(data):
    folder = HERE / 'results'
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(ZoneInfo('Asia/Ho_Chi_Minh')).strftime('%Y%m%d-%H%M%S-%f')
    path = folder / f'{stamp}.json'
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2))
    return path


def main():
    parser = argparse.ArgumentParser(description='Gọi thử Vietmap VILLAGE theo xã, lưu JSON và đối chiếu bảng cũ–mới.')
    subs = parser.add_subparsers(dest='command', required=True)
    listing = subs.add_parser('wards', help='Xem tên và ID xã/phường Vietmap trong một tỉnh/thành.')
    listing.add_argument('--province', required=True)
    listing.add_argument('--contains', default='')
    search = subs.add_parser('search', help='Một truy vấn VILLAGE theo xã mới.')
    search.add_argument('--province', required=True)
    search.add_argument('--ward', required=True)
    search.add_argument('--text', required=True)
    suite = subs.add_parser('suite', help='Thử 3 xã mẫu ở An Giang, Hà Nội và TP.HCM.')
    for sub in (search, suite):
        sub.add_argument('--details', type=int, choices=range(4), default=1,
                         help='Gọi Place cho tối đa từng này kết quả mỗi truy vấn (mặc định 1).')
        sub.add_argument('--dry-run', action='store_true', help='Xem request dự kiến, không gọi Maps API.')
    args = parser.parse_args()
    if args.command == 'wards':
        ps = catalog('province.json')
        ids = {str(p['code']) for p in ps.values() if norm(args.province) in (norm(p['name']), norm(p['name_with_type']), norm(p['code']))}
        if len(ids) != 1:
            raise ValueError('Không xác định duy nhất tỉnh/thành.')
        ws = [w for w in catalog('ward.json').values() if str(w['parent_code']) in ids and norm(args.contains) in norm(w['name'])]
        for w in sorted(ws, key=lambda x: x['name']):
            print(f"{w['code']:>8}  {w['path_with_type']}")
        return 0
    cases = [{'province': args.province, 'ward': args.ward, 'text': args.text}] if args.command == 'search' else [
        {'province': 'An Giang', 'ward': 'Khánh Bình', 'text': 'ấp'},
        {'province': 'Hà Nội', 'ward': 'Thuận An', 'text': 'thôn'},
        {'province': 'Hồ Chí Minh', 'ward': 'Hưng Long', 'text': 'ấp'},
    ]
    if any(len(c['text'].strip()) < 2 for c in cases):
        raise ValueError('Từ khóa phải có ít nhất 2 ký tự.')
    key = load_key()
    if not args.dry_run and (not key or key in ('YOUR_API_KEY', 'YOUR_KEY')):
        print('Chưa có VIETMAP_API_KEY. Điền key vào .env.local rồi chạy lại; dùng --dry-run để xem request.', file=sys.stderr)
        return 2
    client = Client(key)
    index = mapping_index()
    output = {'created_at': datetime.now(ZoneInfo('Asia/Ho_Chi_Minh')).isoformat(),
              'live_api_called': not args.dry_run, 'catalog_revision': REVISION,
              'limitations': ['Chỉ là tìm kiếm gợi ý, không bảo đảm danh sách đầy đủ.',
                             'Khớp CSV không phải xác minh độc lập vị trí thôn/ấp.',
                             'Danh mục ID được ghim phiên bản; tên mới nhất có thể khác.'], 'cases': []}
    for case in cases:
        result = probe(client, case, args.details, index, args.dry_run)
        output['cases'].append(result)
        print(f"\n{case['ward']}, {case['province']} | từ khóa: {case['text']} | {result['status']}")
        print('Vietmap wardId:', result['selected_ward']['code'])
        for row in result['results']:
            print('  Mới:', row.get('new_address'))
            print('  Cũ:', row.get('old_address'))
            print('  Kiểm tra:', row.get('filter_check'), row.get('mapping_check', {}).get('status'))
            if 'coordinates' in row:
                print('  Tọa độ:', row['coordinates'])
        if result.get('response', {}).get('http_status') in (401, 403, 423):
            print(result['response'].get('error', 'Lỗi quyền truy cập.'))
            break
    output['request_count'] = client.requests
    output['planned_max_requests'] = len(cases) * (1 + args.details)
    path = save_report(redact(output, key))
    print(f'\nMaps API requests: {client.requests}. JSON: {path}')
    return 0 if all(c['status'] in ('ok', 'no_results', 'dry_run_not_called') for c in output['cases']) else 1


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (ValueError, OSError, urllib.error.URLError):
        print('Không đọc được dữ liệu hoặc tham số không hợp lệ. Kiểm tra danh mục cache, tên tỉnh/xã và kết nối mạng.', file=sys.stderr)
        sys.exit(2)
