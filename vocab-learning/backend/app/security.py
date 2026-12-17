import os,base64,json
from uuid import UUID
import httpx
from fastapi import HTTPException, Header
from .db import DEMO
DEMO_USER='00000000-0000-4000-8000-000000000001'
def current_user(authorization: str|None=Header(default=None)):
    if DEMO: return DEMO_USER
    if not authorization or not authorization.startswith('Bearer '):
        raise HTTPException(401,'Vui lòng đăng nhập.')
    url=os.getenv('SUPABASE_URL','').rstrip('/')
    key=os.getenv('SUPABASE_PUBLISHABLE_KEY','')
    if not url or not key: raise HTTPException(503,'Auth chưa được cấu hình.')
    try:
        r=httpx.get(url+'/auth/v1/user',headers={'apikey':key,'Authorization':authorization},timeout=10)
    except httpx.HTTPError: raise HTTPException(503,'Không kết nối được Auth.')
    if r.status_code in (401,403): raise HTTPException(401,'Phiên đăng nhập không hợp lệ.')
    if r.status_code!=200: raise HTTPException(503,'Auth tạm thời không khả dụng.')
    # Supabase OAuth Server tokens can identify the same user as a normal web
    # session. They must not inherit CRUD/delete/quiz permissions through these
    # legacy routes. The narrow MCP bridge has its own verified delegation.
    # Decode only AFTER Supabase verified the token; this check can only deny.
    try:
        encoded=authorization[7:].split('.')[1]
        claims=json.loads(base64.urlsafe_b64decode(encoded+'='*(-len(encoded)%4)))
    except (ValueError,IndexError,TypeError):
        raise HTTPException(401,'Phiên đăng nhập không hợp lệ.')
    if not isinstance(claims,dict):raise HTTPException(401,'Phiên đăng nhập không hợp lệ.')
    if claims.get('client_id'):
        raise HTTPException(403,'OAuth client chỉ được dùng các chức năng MCP đã cấp quyền.')
    try: return str(UUID(r.json()['id']))
    except (ValueError,KeyError,TypeError): raise HTTPException(401,'Tài khoản không hợp lệ.')
