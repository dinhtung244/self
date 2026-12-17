"""Authenticated Vietnamese demo over the existing API flow."""
import asyncio
import base64
import csv
import hmac
import hashlib
import io
import json
import os
from pathlib import Path
from queue import Empty, Queue
import tempfile
import threading
import uuid

from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator

ROOT=Path(__file__).resolve().parent
if not os.getenv('VERCEL'):
    load_dotenv(ROOT/'.env',override=False);load_dotenv(ROOT/'.env.demo',override=False)
from api_flow import run, save
from provider_support import keys, redact
from web_providers import WebProviders
from web_safety import DemoError,lease
from research_routes import router as research_router

app=FastAPI(title='Product Discovery & Filtering',docs_url=None,redoc_url=None,openapi_url=None)
app.include_router(research_router)

MESSAGES={
 'RUN_BUSY':'Một lượt khác đang chạy. Vui lòng chờ kết quả trước khi thử lại.',
 'APP_BUDGET_EXHAUSTED':'Đã đạt ngân sách demo phía server. Chủ demo cần kiểm tra quota trước khi mở thêm.',
 'SHARED_LOCK_NOT_CONFIGURED':'Chưa cấu hình khóa chạy dùng chung trên hosting. Demo đang chặn gọi API.',
 'SHARED_LOCK_UNAVAILABLE':'Không kết nối được khóa dùng chung. Chưa bắt đầu lượt gọi dữ liệu.',
 'LOCK_LOST':'Mất quyền giữ lượt xử lý. Đã dừng gọi dữ liệu mới.',
 'RUN_TIME_LIMIT':'Đã đạt thời gian xử lý an toàn. Không tự động chạy lại để tránh trừ quota hai lần.',
 'API_KEYS_NOT_CONFIGURED':'Server chưa được cấu hình đủ hai API key.',
 'SANDBASE_FREE_QUOTA_EXHAUSTED':'Không còn hoặc chưa xác minh được quota Search miễn phí.',
 'SEARCHAPI_FREE_QUOTA_EXHAUSTED':'Không còn hoặc chưa xác minh được credit Detail miễn phí.',
 'FREE_CREDITS_NOT_CONFIRMED':'Không xác minh đủ credit miễn phí cho lượt này.',
 'FREE_QUOTA_NOT_CONFIRMED':'Không xác minh được quota miễn phí.',
 'QUOTA_CONTROL_UNAVAILABLE':'Không đọc được quota SandBase. Đã dừng để tránh phát sinh phí.',
 'QUOTA_CONTROL_ERROR':'SandBase từ chối kiểm tra quota. Đã dừng.',
 'SEARCH_API_ERROR':'Search gặp lỗi hoặc hết thời gian chờ. Không tự động gọi lại.',
 'SEARCH_NOT_COMPLETED':'Search chưa trả kết quả hoàn chỉnh. Không tự động gọi lại.',
 'DETAIL_QUOTA_UNAVAILABLE':'Không đọc được quota Detail. Đã dừng.',
 'PROVIDER_ERROR':'Nhà cung cấp trả lỗi. Dừng lượt; không tự động gọi lại.',
}

@app.middleware('http')
async def authenticate(request,call_next):
    username=os.getenv('DEMO_USERNAME','');password=os.getenv('DEMO_PASSWORD','')
    if not username or len(password)<12:
        return JSONResponse({'error':'AUTH_NOT_CONFIGURED','message':'Chủ demo cần đặt tài khoản và mật khẩu dài ít nhất 12 ký tự trên server.'},status_code=503)
    valid=False
    try:
        scheme,token=request.headers.get('authorization','').split(' ',1)
        u,p=base64.b64decode(token,validate=True).decode().split(':',1)
        valid=scheme.lower()=='basic' and hmac.compare_digest(u.encode(),username.encode()) and hmac.compare_digest(p.encode(),password.encode())
    except (ValueError,UnicodeError):pass
    if not valid:
        return JSONResponse({'error':'UNAUTHORIZED','message':'Cần đăng nhập để sử dụng demo.'},status_code=401,headers={'WWW-Authenticate':'Basic realm="Lightning demo", charset="UTF-8"','Cache-Control':'no-store'})
    if request.method=='POST':
        origin=request.headers.get('origin')
        if origin and origin!=str(request.base_url).rstrip('/'):
            return JSONResponse({'error':'INVALID_ORIGIN'},status_code=403)
    result=await call_next(request)
    result.headers.update({'Cache-Control':'no-store','X-Content-Type-Options':'nosniff','Referrer-Policy':'no-referrer','X-Frame-Options':'DENY','Content-Security-Policy':"default-src 'self'; script-src 'self'; style-src 'self'; img-src 'none'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"})
    if request.url.path.rstrip('/') == '/research':
        result.headers['Content-Security-Policy'] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "img-src 'self' https://*.ibyteimg.com https://*.byteimg.com https://*.tiktokcdn.com https://*.fbcdn.net https://*.fbsbx.com; "
            "media-src https://*.fbcdn.net https://*.fbsbx.com; connect-src 'self'; "
            "frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'"
        )
    return result

class SearchInput(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    search_keywords:list[str]=Field(min_length=1,max_length=2)
    include_keywords:list[str]=Field(default_factory=list,max_length=20)
    exclude_keywords:list[str]=Field(default_factory=list,max_length=20)
    exclude_brands:list[str]=Field(default_factory=list,max_length=20)
    max_pages_per_keyword:int=Field(default=2,ge=1,le=2)
    max_detail_requests:int=Field(default=5,ge=0,le=5)
    filter_mode:str='keyword_screening'
    @model_validator(mode='after')
    def validate_terms(self):
        if self.filter_mode not in ('keyword_screening','strict_ingredient'):raise ValueError('Chế độ lọc không hợp lệ.')
        for field in ('search_keywords','include_keywords','exclude_keywords','exclude_brands'):
            values=getattr(self,field)
            if any(not v.strip() or len(v)>100 for v in values):raise ValueError('Mỗi từ khóa phải có 1–100 ký tự.')
            setattr(self,field,list(dict.fromkeys(v.strip() for v in values)))
        if len(self.search_keywords)*self.max_pages_per_keyword>2:raise ValueError('Demo tối đa 2 trang Search tổng cộng: chọn 1 keyword × 2 trang hoặc 2 keyword × 1 trang.')
        return self

@app.get('/')
def index():return FileResponse(ROOT/'web/index.html',media_type='text/html')
@app.get('/assets/app.js')
def script():return FileResponse(ROOT/'web/app.js',media_type='text/javascript')
@app.get('/assets/style.css')
def style():return FileResponse(ROOT/'web/style.css',media_type='text/css')
@app.get('/favicon.ico')
def favicon():return Response(status_code=204)


def public_rows(rows):
    result=[]
    for row in rows:
        # Show provider evidence, not server filesystem paths or raw account responses.
        evidence={field:[{k:v for k,v in e.items() if k not in ('source',)} for e in items] for field,items in row.get('evidence',{}).items()}
        result.append({k:row.get(k) for k in ('product_id','product','classification','reasons','reason_code','stage','detail_origin','data_source','same_description_listing_ids')}|{'evidence':evidence})
    def sanitize(value):
        if isinstance(value,list):return [sanitize(v) for v in value]
        if isinstance(value,dict):return {k:('SandBase Search' if 'sandbase' in str(v).lower() or '/search/' in str(v) else 'SearchAPI Detail') if k=='source' else sanitize(v) for k,v in value.items()}
        return value
    return sanitize(result)

def csv_data(rows):
    out=io.StringIO();w=csv.writer(out)
    w.writerow(['Product ID','Tên sản phẩm','Thương hiệu','Giá','URL','Mô tả','Thành phần','Phạm vi thành phần','Trạng thái','Lý do','Nguồn'])
    def cell(v):
        value=json.dumps(v,ensure_ascii=False) if isinstance(v,(dict,list)) else str(v or '')
        return "'"+value if value.lstrip().startswith(('=','+','-','@')) else value
    for row in rows:
        m=row['product'];values=[row['product_id'],m.get('name'),m.get('brand'),m.get('price'),m.get('url'),m.get('description'),m.get('ingredients'),m.get('ingredient_scope'),row['classification'],'; '.join(row['reasons']),row['data_source']]
        w.writerow([cell(v) for v in values])
    return '\ufeff'+out.getvalue()

@app.post('/api/run')
def execute(payload:SearchInput):
    cfg=payload.model_dump();cfg['max_search_requests']=min(2,len(cfg['search_keywords'])*cfg['max_pages_per_keyword'])
    try:
        guard=lease(cfg['max_search_requests'],cfg['max_detail_requests']);guard.__enter__()
    except DemoError as exc:
        return JSONResponse({'error':exc.code,'message':MESSAGES.get(exc.code,'Không thể bắt đầu lượt demo.')},status_code=409 if exc.code=='RUN_BUSY' else 503)
    queue=Queue()
    def event(data):queue.put(data)
    def worker():
        provider=None
        try:
            event({'type':'progress','phase':'quota'})
            provider=WebProviders(guard)
            # Per-instance scratch cache only. Shared ledger never relies on /tmp.
            with tempfile.TemporaryDirectory(prefix='tiktok-result-') as tmp:
                account=hashlib.sha256(''.join(keys().values()).encode()).hexdigest()[:24]
                cache=Path(tempfile.gettempdir())/'tiktok-web-cache'/account
                cache.mkdir(mode=0o700,parents=True,exist_ok=True)
                metrics=run(cfg,Path(tmp),provider=provider,cache_dir=cache,legacy_cache=False,progress=lambda p:event({'type':'progress',**p}))
                rows=[]
                for kind in ('matched','rejected','unknown'):rows+=json.loads((Path(tmp)/f'{kind}_products.json').read_text())
                data=public_rows(rows)
                event(redact({'type':'result','metrics':metrics,'products':data,'csv':csv_data(data),'run_id':uuid.uuid4().hex},keys().values()))
        except Exception as exc:
            code=exc.code if isinstance(exc,DemoError) else str(exc) if isinstance(exc,RuntimeError) and str(exc) in MESSAGES else 'PROVIDER_ERROR'
            # Never return exception text: provider URLs/errors can contain credentials.
            event({'type':'error','error':code,'message':MESSAGES.get(code,MESSAGES['PROVIDER_ERROR'])})
        finally:
            if provider:provider.close()
            guard.__exit__(None,None,None);event(None)
    threading.Thread(target=worker,daemon=True).start()
    async def stream():
        while True:
            try:item=queue.get_nowait()
            except Empty:
                await asyncio.sleep(.25);yield ': keep-alive\n\n';continue
            if item is None:break
            yield 'data: '+json.dumps(item,ensure_ascii=False)+'\n\n'
    return StreamingResponse(stream(),media_type='text/event-stream',headers={'X-Accel-Buffering':'no'})
