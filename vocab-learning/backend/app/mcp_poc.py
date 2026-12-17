"""Image-only MCP POC. No model/provider calls and no schema migration."""
import base64
import hashlib
import hmac
import io
import os
import time
from uuid import UUID

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from PIL import Image
from pydantic import Field, ConfigDict
from sqlalchemy import select, func

from .db import Document, Set, dump, get_db, uid
from .extraction import prepare_image, storage
from .schemas import Input
from .security import current_user

router = APIRouter(prefix='/api/v1')


def enabled():
    if os.getenv('MCP_POC_ENABLED') != 'true':
        raise HTTPException(404, 'MCP POC chưa được bật.')


def owner_id():
    try:
        return str(UUID(os.environ['MCP_POC_USER_ID']))
    except (KeyError, ValueError):
        raise HTTPException(503, 'Chưa cấu hình chủ tài khoản MCP POC.')


def web_owner(user=Depends(current_user)):
    enabled()
    if user != owner_id():
        raise HTTPException(403, 'POC chỉ dành cho tài khoản đã cấu hình.')
    return user


async def bridge_owner(request: Request):
    """Verify scoped server-to-server delegation, never accept a raw user-ID header."""
    enabled()
    key = os.getenv('MCP_BRIDGE_SECRET', '')
    if len(key) < 32:
        raise HTTPException(503, 'Chưa cấu hình kết nối MCP backend.')
    user = request.headers.get('x-vocab-user', '')
    stamp = request.headers.get('x-vocab-time', '')
    signature = request.headers.get('x-vocab-signature', '')
    try:
        if abs(time.time() - int(stamp)) > 60:
            raise ValueError()
        if str(UUID(user)) != owner_id():
            raise ValueError()
    except ValueError:
        raise HTTPException(401, 'Kết nối MCP không hợp lệ.')
    body = await request.body()
    if len(body) > 1_500_000:
        raise HTTPException(413, 'Draft quá lớn.')
    message = '\n'.join([request.method, request.url.path, user, stamp,
                         hashlib.sha256(body).hexdigest()])
    expected = hmac.new(key.encode(), message.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(signature, expected):
        raise HTTPException(401, 'Kết nối MCP không hợp lệ.')
    return user


def owned_document(db, user, doc_id, lock=False):
    query = select(Document).join(Set).where(Document.id == doc_id, Set.user_id == user)
    document = db.scalar(query.with_for_update() if lock else query)
    if document is None or document.storage_path != f'{user}/mcp-{document.id}.jpg':
        raise HTTPException(404, 'Không tìm thấy ảnh MCP.')
    return document


class MCPPocRow(Input):
    model_config = ConfigDict(extra='forbid', strict=True, str_strip_whitespace=True)
    word: str | None = Field(max_length=255)
    meaning_vi: str | None = Field(max_length=2000)
    part_of_speech: str | None = Field(max_length=50)
    ipa: str | None = Field(max_length=255)
    example: str | None = Field(max_length=2000)
    note: str | None = Field(max_length=2000)
    needs_review: bool
    review_reason: str | None = Field(max_length=2000)


class MCPPocDraft(Input):
    items: list[MCPPocRow] = Field(min_length=1, max_length=300)


@router.post('/sets/{set_id}/mcp-images', status_code=201)
def queue_image(set_id: str, file: UploadFile = File(...), db=Depends(get_db), user=Depends(web_owner)):
    parent = db.scalar(select(Set).where(Set.id == set_id, Set.user_id == user).with_for_update())
    if parent is None:
        raise HTTPException(404, 'Không tìm thấy bộ từ.')
    pending = db.scalar(select(func.count(Document.id)).join(Set).where(
        Set.user_id == user, Document.status == 'mcp_pending'))
    if pending >= 20:
        raise HTTPException(429, 'Hãy xử lý hoặc xóa bớt ảnh đang chờ (tối đa 20).')
    data = prepare_image(file.file.read(3_500_001))
    doc_id = uid()
    path = f'{user}/mcp-{doc_id}.jpg'
    try:
        storage(path, 'POST', data)
    except Exception:
        raise HTTPException(502, 'Không lưu được ảnh.')
    document = Document(id=doc_id, set_id=set_id, file_name=(file.filename or 'image')[:255],
                        storage_path=path, status='mcp_pending', extracted_data=[])
    db.add(document)
    try:
        db.commit()
    except Exception:
        db.rollback()
        try:
            storage(path, 'DELETE')
        except Exception:
            pass
        raise
    return dump(document)


@router.get('/mcp-poc/images')
def pending_images(db=Depends(get_db), user=Depends(bridge_owner)):
    query = select(Document, Set.title).join(Set).where(
        Set.user_id == user, Document.status == 'mcp_pending',
        Document.storage_path.like(f'{user}/mcp-%')).order_by(Document.created_at).limit(20)
    return [{'document_id': d.id, 'set_title': title, 'file_name': d.file_name}
            for d, title in db.execute(query)]


@router.get('/mcp-poc/images/{doc_id}')
def image_content(doc_id: str, db=Depends(get_db), user=Depends(bridge_owner)):
    document = owned_document(db, user, doc_id)
    if document.status not in ('mcp_pending', 'extracted'):
        raise HTTPException(409, 'Ảnh không còn ở bước xử lý MCP.')
    try:
        raw = storage(document.storage_path, 'GET')
        # Bound the base64 response below serverless response limits, preserving handwriting detail.
        with Image.open(io.BytesIO(raw)) as image:
            image = image.convert('RGB')
            image.thumbnail((2000, 2000))
            output = io.BytesIO()
            image.save(output, 'JPEG', quality=82)
            raw = output.getvalue()
        if len(raw) > 2_500_000:
            raise HTTPException(413, 'Ảnh quá lớn cho POC; hãy crop một trang rồi thử lại.')
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(502, 'Không đọc được ảnh nguồn.')
    return {'document_id': document.id, 'mimeType': 'image/jpeg',
            'data': base64.b64encode(raw).decode()}


@router.put('/mcp-poc/images/{doc_id}/draft')
def save_draft(doc_id: str, body: MCPPocDraft, db=Depends(get_db), user=Depends(bridge_owner)):
    document = owned_document(db, user, doc_id, lock=True)
    rows = [row.model_dump() for row in body.items]
    for row in rows:
        if not row['word'] or not row['meaning_vi']:
            row['needs_review'] = True
            row['review_reason'] = row['review_reason'] or 'Cần bổ sung từ/nghĩa trước khi lưu.'
    if document.status == 'extracted' and document.extracted_data == rows:
        return {'document_id': doc_id, 'status': 'extracted', 'count': len(rows), 'replayed': True}
    if document.status != 'mcp_pending':
        raise HTTPException(409, 'Draft đã được ghi hoặc đã xác nhận; không tự ghi đè.')
    document.extracted_data = rows
    document.status = 'extracted'
    db.commit()
    return {'document_id': doc_id, 'status': 'extracted', 'count': len(rows), 'replayed': False}
