"""Authenticated by the existing application middleware; no provider calls."""
from enum import Enum
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, HTTPException, Path as PathParam, Query
from fastapi.responses import FileResponse
import psycopg

import research_db as db

router = APIRouter()
WEB = Path(__file__).resolve().parent / 'web'


class Category(str, Enum):
    kitchen = 'nha_bep'
    bags = 'tui'
    home = 'nha_cua'
    storage = 'tui_treo'


class Sort(str, Enum):
    sold = 'sold_desc'
    price_low = 'price_asc'
    price_high = 'price_desc'


def query(fn, *args):
    try:
        return fn(*args)
    except db.ResearchUnavailable as exc:
        raise HTTPException(503, detail={'code': exc.code, 'message': 'Chưa cấu hình DATABASE_URL cho Product Research.'}) from None
    except psycopg.Error:
        # Never expose a DSN, SQL, credentials or database diagnostics in responses/logs.
        raise HTTPException(503, detail={'code': 'RESEARCH_DATABASE_UNAVAILABLE',
            'message': 'Chưa đọc được dữ liệu Research. Kiểm tra kết nối database và chạy script import.'}) from None


@router.get('/research', include_in_schema=False)
def research_page():
    return FileResponse(WEB / 'research.html', media_type='text/html')


@router.get('/assets/research.js', include_in_schema=False)
def research_js():
    return FileResponse(WEB / 'research.js', media_type='text/javascript')


@router.get('/assets/research.css', include_in_schema=False)
def research_css():
    return FileResponse(WEB / 'research.css', media_type='text/css')


@router.get('/api/research/categories')
def category_list():
    return {'items': query(db.categories)}


@router.get('/api/research/products')
def product_list(category: Category, q: Annotated[str, Query(max_length=150)] = '',
                 min_price: Annotated[float | None, Query(ge=0, le=1e12, allow_inf_nan=False)] = None,
                 max_price: Annotated[float | None, Query(ge=0, le=1e12, allow_inf_nan=False)] = None,
                 sort: Sort = Sort.sold, page: Annotated[int, Query(ge=1, le=100000)] = 1,
                 page_size: Annotated[int, Query(ge=1, le=50)] = 20,
                 keyword: Annotated[str, Query(max_length=150)] = '', shop: Annotated[str, Query(max_length=150)] = '',
                 min_sold: Annotated[int | None, Query(ge=0)] = None, max_sold: Annotated[int | None, Query(ge=0)] = None,
                 has_ads: bool | None = None, classification_status: str = ''):
    if min_price is not None and max_price is not None and min_price > max_price:
        raise HTTPException(422, detail='Giá tối thiểu phải nhỏ hơn hoặc bằng giá tối đa.')
    if min_sold is not None and max_sold is not None and min_sold > max_sold: raise HTTPException(422, detail='Khoảng lượt bán không hợp lệ.')
    if classification_status not in ('','candidate_assigned','category_only_candidate'): raise HTTPException(422, detail='Trạng thái phân loại không hợp lệ.')
    return query(db.products, category.value, q, min_price, max_price, sort.value, page, page_size, keyword, shop, min_sold, max_sold, has_ads, classification_status)


@router.get('/api/research/products/{product_id}/ads')
def ad_list(product_id: Annotated[str, PathParam(pattern=r'^\d{1,30}$')],
            page: Annotated[int, Query(ge=1, le=100000)] = 1,
            page_size: Annotated[int, Query(ge=1, le=20)] = 10):
    result = query(db.ads, product_id, page, page_size)
    if result is None:
        raise HTTPException(404, detail='Không tìm thấy listing trong dataset.')
    return result
