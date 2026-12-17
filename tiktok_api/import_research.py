"""Validate/import the offline dataset into PostgreSQL. Never calls a data provider."""
import argparse
from collections import defaultdict
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path

from dotenv import load_dotenv
import psycopg
from psycopg.types.json import Jsonb

from research_db import CATEGORIES, connection, search_text

ROOT = Path(__file__).resolve().parent


def jsonlines(path):
    with path.open(encoding='utf-8') as stream:
        return [json.loads(line) for line in stream if line.strip()]


def cluster_id(group, keyword):
    return hashlib.sha256((group + '\0' + keyword).encode()).hexdigest()


def identifier(value):
    if not isinstance(value, str) or not value:
        raise ValueError('Source IDs must be nonempty strings; refusing lossy conversion.')
    return value


def number(value, convert):
    return None if value in (None, '') else convert(value)


def prepare(dataset):
    products = json.loads((dataset / 'tiktok_products/all_products.json').read_text(encoding='utf-8'))
    clusters = jsonlines(dataset / 'research_prepared/product_clusters.jsonl')
    ads = jsonlines(dataset / 'research_prepared/ads.jsonl')
    matches = jsonlines(dataset / 'semantic_results/semantic_matches.jsonl')
    pages = {identifier(r['page_id']): r for r in jsonlines(dataset / 'research_prepared/pages.jsonl')}
    media = {identifier(r['asset_id']): r for r in jsonlines(dataset / 'research_prepared/media_assets.jsonl')}
    links = defaultdict(list)
    link_file = dataset / 'research_prepared/shopee_links.jsonl'
    if link_file.exists():
        for row in jsonlines(link_file):
            links[identifier(row['ad_id'])].append(row)
    pids = {identifier(r['product_id']) for r in products}
    aids = {identifier(r['ad_id']) for r in ads}
    if len(pids) != len(products) or len(aids) != len(ads):
        raise ValueError('Duplicate product/ad IDs in source dataset.')
    ckeys = {(r['group'], r['keyword']) for r in clusters}
    if len(ckeys) != len(clusters):
        raise ValueError('Duplicate category/keyword cluster.')
    for row in clusters:
        if row['group'] not in CATEGORIES or any(identifier(pid) not in pids for pid in row['product_ids']):
            raise ValueError('Invalid cluster category/member reference.')
    for row in products:
        if not row['sources'] or any(s['group'] not in CATEGORIES for s in row['sources']):
            raise ValueError('Invalid product category reference.')
    ad_by_id = {r['ad_id']: r for r in ads}
    match_rows = []
    for row in matches:
        if (row['group'], row['target_keyword']) not in ckeys or identifier(row['ad_id']) not in aids:
            raise ValueError('Match points to an absent cluster or ad.')
        evidence = dict(row)
        source = row.get('semantic_evidence_source') or ''
        if source.startswith('creative:'):
            index = int(source.split(':', 1)[1])
            cards = ad_by_id[row['ad_id']]['creatives']
            if index < 0 or index >= len(cards):
                raise ValueError('Matching creative index is absent; refusing an unrelated product card.')
            evidence['matched_creative_index'] = index
            evidence['matched_creative'] = cards[index]
        match_rows.append((cluster_id(row['group'], row['target_keyword']), row['ad_id'],
                           row.get('semantic_score'), row.get('fuzzy_partial_ratio'), Jsonb(evidence)))
    if len({(r[0], r[1]) for r in match_rows}) != len(match_rows):
        raise ValueError('Duplicate cluster/ad matches.')
    product_rows = [(r['product_id'], r['title'], search_text(r['title']), r.get('image_url'),
        number(r.get('price_vnd'), Decimal), r.get('currency'), number(r.get('sold_count'), int),
        number(r.get('rating'), float), number(r.get('review_count'), int), r.get('shop_name'),
        identifier(r['seller_id']) if r.get('seller_id') else None, r.get('product_url'), r.get('brand')) for r in products]
    category_rows = sorted({(r['product_id'], s['group']) for r in products for s in r['sources']})
    cluster_rows = [(cluster_id(r['group'], r['keyword']), r['group'], r['keyword']) for r in clusters]
    member_rows = sorted({(cluster_id(r['group'], r['keyword']), identifier(pid)) for r in clusters for pid in r['product_ids']})
    ad_rows = []
    for r in ads:
        page = pages[identifier(r['page_id'])]
        assets = [media[identifier(aid)] for aid in r['media_asset_ids']]
        ad_rows.append((r['ad_id'], r['page_id'], Jsonb(page), r.get('active'), r.get('start_date'),
            r.get('end_date'), r.get('format'), r.get('source_url'), r.get('link_url'), r.get('text'),
            r.get('title'), r.get('linkDescription'), Jsonb(assets), Jsonb(r.get('creatives') or []), Jsonb(links[r['ad_id']])))
    counts = {'products': len(product_rows), 'category_memberships': len(category_rows), 'clusters': len(cluster_rows),
              'cluster_memberships': len(member_rows), 'ads': len(ad_rows), 'pages': len(pages), 'matches': len(match_rows),
              'products_without_cluster': len(pids - {r[1] for r in member_rows}),
              'matches_without_semantic_score': sum(r[2] is None for r in match_rows),
              'matches_with_product_card_evidence': sum('matched_creative' in r[4].obj for r in match_rows)}
    return {'products': product_rows, 'categories': category_rows, 'clusters': cluster_rows,
            'members': member_rows, 'ads': ad_rows, 'matches': match_rows, 'counts': counts}


def upsert(conn, table, columns, keys, rows):
    # Names are constants below, never taken from dataset or request parameters.
    updates = ','.join(f'{c}=EXCLUDED.{c}' for c in columns if c not in keys)
    action = f'DO UPDATE SET {updates}' if updates else 'DO NOTHING'
    stmt = f'INSERT INTO research.{table} ({",".join(columns)}) VALUES ({",".join(["%s"] * len(columns))}) ON CONFLICT ({",".join(keys)}) {action}'
    with conn.cursor() as cursor:
        cursor.executemany(stmt, rows)


def import_data(data):
    with connection() as conn:
        if conn.execute("SELECT to_regclass('research.import_checkpoints') IS NOT NULL AS present").fetchone()['present']:
            raise ValueError('Use import_v11.py for the versioned database; legacy importer cannot downgrade it.')
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('lightning-research-import'))")
        conn.execute((ROOT / 'sql/research.sql').read_text())
        upsert(conn, 'categories', ['category_id', 'name'], ['category_id'], list(CATEGORIES.items()))
        upsert(conn, 'tiktok_products', ['product_id','title','search_title','image_url','price_vnd','currency',
            'sold_count','rating','review_count','shop_name','seller_id','product_url','brand'], ['product_id'], data['products'])
        # Replace memberships/evidence for imported objects so repeated imports also handle changed assignments.
        pids = [r[0] for r in data['products']]
        conn.execute('DELETE FROM research.tiktok_product_categories WHERE product_id=ANY(%s)', [pids])
        upsert(conn, 'tiktok_product_categories', ['product_id','category_id'], ['product_id','category_id'], data['categories'])
        upsert(conn, 'product_clusters', ['cluster_id','category_id','keyword'], ['cluster_id'], data['clusters'])
        cids = [r[0] for r in data['clusters']]
        conn.execute('DELETE FROM research.product_cluster_members WHERE cluster_id=ANY(%s)', [cids])
        upsert(conn, 'product_cluster_members', ['cluster_id','product_id'], ['cluster_id','product_id'], data['members'])
        upsert(conn, 'facebook_ads', ['ad_id','page_id','page_info','active','start_date','end_date','format','source_url',
            'link_url','text','title','link_description','media','creatives','landing_links'], ['ad_id'], data['ads'])
        conn.execute('DELETE FROM research.product_ad_matches WHERE cluster_id=ANY(%s)', [cids])
        upsert(conn, 'product_ad_matches', ['cluster_id','ad_id','semantic_score','fuzzy_score','evidence'],
               ['cluster_id','ad_id'], data['matches'])
    return data['counts']


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dataset', type=Path, default=ROOT / 'scan_tiktok')
    parser.add_argument('--validate-only', action='store_true', help='Validate local files without connecting to a database.')
    args = parser.parse_args()
    if not os.getenv('VERCEL'):
        load_dotenv(ROOT / '.env'); load_dotenv(ROOT / '.env.demo')
    try:
        data = prepare(args.dataset)
        if not args.validate_only:
            if not os.getenv('DATABASE_URL', '').strip():
                parser.exit(1, 'Chưa có DATABASE_URL. Cấu hình biến môi trường trước khi import.\n')
            import_data(data)
        print(json.dumps({'validated_only': args.validate_only, **data['counts']}, ensure_ascii=False, indent=2))
    except (psycopg.Error, KeyError, ValueError, OSError):
        parser.exit(1, 'Import thất bại; chưa commit thay đổi database. Kiểm tra file nguồn, quan hệ và kết nối. Không in credentials.\n')


if __name__ == '__main__':
    main()
