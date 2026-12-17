"""Existing filtering rules, shared by CLI and web without crawler imports."""
import re
import unicodedata
from urllib.parse import unquote

def normalize(value):
    value = unicodedata.normalize('NFD', unquote(value).casefold().replace('đ', 'd'))
    value = ''.join(c for c in value if unicodedata.category(c) != 'Mn')
    return re.sub(r'[^a-z0-9]+', ' ', value).strip()

def matches(text, keyword):
    phrase = normalize(keyword)
    return bool(phrase) and f' {phrase} ' in f' {normalize(text)} '

def field_text(product):
    specs = product.get('specifications') or []
    pairs = [(str(x.get('name') or ''), str(x.get('value') or '')) for x in specs if isinstance(x, dict)]
    brand = next((v for k, v in pairs if normalize(k) in ('brand', 'thuong hieu', 'nhan hieu') and v), None)
    ingredients = [v for k, v in pairs if any(x in normalize(k) for x in ('thanh phan', 'ingredient')) and v]
    description = product.get('description') or ''
    ingredient_sections = re.findall(r'(?:thành phần|ingredients?)\s*[:：]\s*([^\n]{5,1000})', description, re.I)
    ingredients += ingredient_sections
    return pairs, brand, ingredients

def forbidden_positive(text, term):
    if not matches(text, term):
        return False
    pattern = re.compile(r'\b' + re.escape(normalize(term)) + r'\b')
    # Keep sentence boundaries so a negation does not mask a later positive claim.
    for sentence in re.split(r'[.;!?\n]+|\bnhưng\b|,(?=\s*(?:có|chứa)\b)', text, flags=re.I):
        norm = normalize(sentence)
        for hit in pattern.finditer(norm):
            prefix = norm[max(0, hit.start()-80):hit.start()].split()
            window = prefix[-6:]
            negated = any(window[i:i+2] in (['khong', 'chua'], ['khong', 'co'], ['free', 'from'])
                          for i in range(len(window)-1)) or window[-1:] in (['khong'], ['without'])
            if not negated:
                return True
    return False

def classify(product, config):
    if not product or product.get('status') not in ('success', 'partial') or not product.get('name'):
        return 'UNKNOWN', ['PDP thất bại hoặc thiếu tên/mô tả đã xác minh.']
    pairs, brand, ingredients = field_text(product)
    name = product['name']
    description = product['description']
    if config.get('product_type') == 'kem đánh răng' and normalize(name).split()[:1] in (['ke'], ['nap']):
        return 'REJECTED', ['Tên PDP xác nhận đây là phụ kiện đựng/lấy kem đánh răng.']
    if config.get('product_type') and not matches(name, config['product_type']):
        return 'REJECTED', [f'Tên PDP không xác nhận loại sản phẩm {config["product_type"]}.']
    if not description:
        return 'UNKNOWN', ['PDP thiếu mô tả đã xác minh.']
    full_text = '\n'.join([name, description] + [f'{k}: {v}' for k, v in pairs])
    reasons = []
    for banned in config['exclude_brands']:
        if brand and normalize(brand) == normalize(banned):
            reasons.append(f'Trường brand PDP bị loại trừ: {banned}.')
        elif matches(name, banned):
            reasons.append(f'Tên sản phẩm PDP chứa thương hiệu loại trừ: {banned}.')
    for banned in config['exclude_keywords']:
        if forbidden_positive(full_text, banned):
            reasons.append(f'PDP có nhắc đến từ khóa loại trừ không ở dạng phủ định: {banned}.')
    if reasons:
        return 'REJECTED', reasons
    for required in config['include_keywords']:
        if not matches(full_text, required):
            return 'REJECTED', [f'PDP không khớp từ khóa bắt buộc: {required}.']
    unknown = []
    if config.get('filter_mode', 'strict_ingredient') == 'strict_ingredient' and config['exclude_brands'] and not brand:
        unknown.append('PDP thiếu trường thương hiệu rõ ràng.')
    if config.get('filter_mode', 'strict_ingredient') == 'strict_ingredient' and config['exclude_keywords'] and not ingredients:
        unknown.append('Không có danh sách thành phần rõ ràng; không thể xác nhận vắng mặt thành phần cấm.')
    if unknown:
        return 'UNKNOWN', unknown
    if config.get('filter_mode') == 'keyword_screening':
        return 'MATCH', ['Giữ làm ứng viên: mô tả PDP không phát hiện từ khóa cấm; chưa xác nhận thành phần.']
    return 'MATCH', ['PDP có bằng chứng thành phần và không phát hiện từ khóa loại trừ.']

def brand_evidence(product, config):
    if not product:
        return []
    _, brand, _ = field_text(product)
    result = []
    for banned in config['exclude_brands']:
        if brand and normalize(brand) == normalize(banned):
            result.append({'field': 'specifications.brand', 'value': brand, 'term': banned})
        elif matches(product.get('name') or '', banned):
            result.append({'field': 'name', 'value': product['name'], 'term': banned})
    return result
