"""Read-only PostgreSQL queries for the pre-collected research dataset."""
from contextlib import contextmanager
import os
import unicodedata

import psycopg
from psycopg.rows import dict_row

CATEGORIES = {'nha_bep': 'Nhà bếp', 'tui': 'Túi', 'nha_cua': 'Nhà cửa', 'tui_treo': 'Túi treo lưu trữ'}


def search_text(value):
    text = unicodedata.normalize('NFD', value.casefold().replace('đ', 'd'))
    return ' '.join(''.join(c for c in text if not unicodedata.combining(c)).split())


class ResearchUnavailable(Exception):
    def __init__(self, code):
        self.code = code


@contextmanager
def connection():
    url = os.getenv('DATABASE_URL', '').strip()
    if not url:
        raise ResearchUnavailable('RESEARCH_DATABASE_NOT_CONFIGURED')
    # No global pool or local persistence: Neon pooled URL handles serverless instances.
    with psycopg.connect(url, connect_timeout=8, prepare_threshold=None, row_factory=dict_row) as conn:
        yield conn


@contextmanager
def reader():
    with connection() as conn:
        conn.execute('SET TRANSACTION READ ONLY')
        conn.execute("SET LOCAL statement_timeout = '12s'")
        yield conn


def pagination(rows, total, page, page_size):
    return {'items': rows, 'total': total, 'page': page, 'page_size': page_size,
            'total_pages': (total + page_size - 1) // page_size}


def categories():
    with reader() as conn:
        return conn.execute("""SELECT c.category_id,c.name,count(l.product_id)::int AS product_count
            FROM research.categories c LEFT JOIN research.effective_classifications l
            ON l.category_id=c.category_id AND l.classification_status IN ('candidate_assigned','category_only_candidate')
            WHERE c.category_id IN ('nha_bep','nha_cua','tui_treo')
            GROUP BY c.category_id,c.name ORDER BY c.category_id""").fetchall()


def products(category, q='', min_price=None, max_price=None, sort='sold_desc', page=1, page_size=20, keyword='', shop='', min_sold=None, max_sold=None, has_ads=None, classification_status=''):
    order = {'sold_desc': 'p.sold_count DESC NULLS LAST', 'price_asc': 'p.price_vnd ASC NULLS LAST',
             'price_desc': 'p.price_vnd DESC NULLS LAST'}[sort]
    conditions = ['pc.category_id = %s', "pc.classification_status IN ('candidate_assigned','category_only_candidate')"]
    params = [category]
    if q.strip():
        pattern = search_text(q).replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
        conditions.append('p.search_title LIKE %s')
        params.append('%' + pattern + '%')
    if min_price is not None:
        conditions.append('p.price_vnd >= %s'); params.append(min_price)
    if max_price is not None:
        conditions.append('p.price_vnd <= %s'); params.append(max_price)
    if shop:
        conditions.append('p.shop_name ILIKE %s'); params.append('%'+shop+'%')
    for bound,op in [(min_sold,'>='),(max_sold,'<=')]:
        if bound is not None: conditions.append('p.sold_count '+op+' %s'); params.append(bound)
    if keyword:
        conditions.append('p.product_id IN (SELECT em.product_id FROM research.effective_members em JOIN research.product_clusters cl USING(cluster_id) WHERE cl.keyword ILIKE %s)');params.append('%'+keyword+'%')
    if classification_status:
        conditions.append('EXISTS(SELECT 1 FROM research.effective_classifications l WHERE l.product_id=p.product_id AND l.classification_status=%s)');params.append(classification_status)
    if has_ads is not None:
        conditions.append('p.product_id '+('IN' if has_ads else 'NOT IN')+' (SELECT em.product_id FROM research.effective_members em JOIN (SELECT DISTINCT cluster_id FROM research.effective_matches) m USING(cluster_id))')
    where = ' AND '.join(conditions)
    with reader() as conn:
        total = conn.execute(f'''SELECT count(*) AS n FROM research.tiktok_products p
            JOIN research.effective_classifications pc USING (product_id) WHERE {where}''', params).fetchone()['n']
        rows = conn.execute(f'''SELECT p.product_id,p.title,p.image_url,p.price_vnd::float8,p.currency,
            p.sold_count,p.rating,p.review_count,p.shop_name,p.product_url,p.brand,p.source_groups,pc.category_id AS classified_group,
            (SELECT jsonb_build_object('status',l.classification_status,'verified',l.verified,'family',l.family,'evidence',l.evidence,'classified_group',l.category_id,'review_reason',l.review_reason) FROM research.effective_classifications l WHERE l.product_id=p.product_id) AS classification,
            (SELECT count(*)::int FROM research.effective_members cm
                WHERE cm.product_id=p.product_id) AS cluster_count,
            (SELECT count(DISTINCT m.ad_id)::int FROM research.effective_members cm
                JOIN research.effective_matches m USING (cluster_id)
                WHERE cm.product_id=p.product_id) AS candidate_ad_count
            FROM research.tiktok_products p JOIN research.effective_classifications pc USING (product_id)
            WHERE {where} ORDER BY {order},p.product_id LIMIT %s OFFSET %s''',
            params + [page_size, (page - 1) * page_size]).fetchall()
    return pagination(rows, total, page, page_size)


def ads(product_id, page=1, page_size=10):
    with reader() as conn:
        product = conn.execute('SELECT product_id,title FROM research.tiktok_products WHERE product_id=%s',
                               [product_id]).fetchone()
        if not product:
            return None
        clusters = conn.execute('''SELECT c.cluster_id,c.keyword,c.category_id FROM research.product_clusters c
            JOIN research.effective_members cm USING (cluster_id) WHERE cm.product_id=%s
            ORDER BY c.cluster_id''', [product_id]).fetchall()
        total = conn.execute('''SELECT count(DISTINCT m.ad_id) AS n FROM research.effective_matches m
            JOIN research.effective_members cm USING (cluster_id) WHERE cm.product_id=%s''',
            [product_id]).fetchone()['n']
        # A future product can have multiple clusters. Choose the strongest evidence for each ad first.
        rows = conn.execute('''WITH candidates AS (
            SELECT DISTINCT ON (m.ad_id) m.ad_id,m.semantic_score,m.fuzzy_score,m.evidence,m.retrieval_method,m.retrieval_score
            FROM research.effective_matches m JOIN research.effective_members cm USING (cluster_id)
            WHERE cm.product_id=%s
            ORDER BY m.ad_id,m.retrieval_method,m.retrieval_score DESC NULLS LAST,m.cluster_id
        ) SELECT a.ad_id,a.page_id,a.page_info,a.active,a.start_date,a.end_date,a.format,
            a.source_url,a.link_url,a.text,a.title,a.link_description,a.media,a.creatives,a.landing_links,
            c.semantic_score,c.fuzzy_score,c.evidence,c.retrieval_method,c.retrieval_score
            FROM candidates c JOIN research.facebook_ads a USING (ad_id)
            ORDER BY c.retrieval_method,c.retrieval_score DESC NULLS LAST,c.fuzzy_score DESC NULLS LAST,c.ad_id
            LIMIT %s OFFSET %s''', [product_id, page_size, (page - 1) * page_size]).fetchall()
    return pagination(rows, total, page, page_size) | {'product': product, 'clusters': clusters,
        'matching_verified': False, 'matching_level': 'product_type'}
