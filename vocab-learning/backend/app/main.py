import os,random
from datetime import timedelta, timezone
from fastapi import FastAPI,Depends,HTTPException,UploadFile,File
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import select,func,delete,text
from .db import Set,Word,Document,Progress,Quiz,Answer,ImportUsage,get_db,dump,now,uid,DEMO,SQLITE,init_db
from .security import current_user
from .schemas import SetInput,WordInput,WordsInput,ProgressInput,QuizConfig,Submit
from .learning import generate,evaluate,public_question,norm
from .extraction import prepare_image,storage,extract
from .examples import enrich_for_import
from .stream_import import stream_document
from .mcp_poc import router as mcp_poc_router
from fastapi.responses import StreamingResponse
from contextlib import asynccontextmanager

@asynccontextmanager
async def lifespan(app):
    if DEMO: init_db()
    yield
app=FastAPI(title='Vocab Studio API',lifespan=lifespan)
app.include_router(mcp_poc_router)
app.add_middleware(CORSMiddleware,allow_origins=[x.strip() for x in os.getenv('FRONTEND_ORIGINS','http://localhost:43127,http://127.0.0.1:43127').split(',') if x.strip()],allow_methods=['GET','POST','PUT','PATCH','DELETE','OPTIONS'],allow_headers=['Authorization','Content-Type'])
P='/api/v1'

def owned_set(db,u,id,lock=False):
    q=select(Set).where(Set.id==id,Set.user_id==u)
    obj=db.scalar(q.with_for_update() if lock else q)
    if obj is None: raise HTTPException(404,'Không tìm thấy bộ từ.')
    return obj

def owned_word(db,u,id):
    w=db.scalar(select(Word).join(Set,Word.set_id==Set.id).where(Word.id==id,Set.user_id==u))
    if w is None: raise HTTPException(404,'Không tìm thấy từ.')
    return w

def owned_doc(db,u,id,lock=False):
    q=select(Document).join(Set,Document.set_id==Set.id).where(Document.id==id,Set.user_id==u)
    d=db.scalar(q.with_for_update() if lock else q)
    if d is None: raise HTTPException(404,'Không tìm thấy ảnh.')
    return d

def owned_quiz(db,u,id,lock=False):
    q=select(Quiz).where(Quiz.id==id,Quiz.user_id==u)
    s=db.scalar(q.with_for_update() if lock else q)
    if s is None: raise HTTPException(404,'Không tìm thấy quiz.')
    return s

def words(db,id): return [dump(w) for w in db.scalars(select(Word).where(Word.set_id==id).order_by(Word.position,Word.id))]
def insert_words(db,set_id,items,doc_id=None):
    existing=words(db,set_id); keys={(norm(w['word']),norm(w['meaning_vi']),norm(w['part_of_speech'] or '')) for w in existing}; pos=max([w['position'] for w in existing],default=0); added=0; skipped=[]
    for item in items:
        key=(norm(item.word),norm(item.meaning_vi),norm(item.part_of_speech or ''))
        if key in keys: skipped.append(item.word); continue
        pos+=1; keys.add(key); db.add(Word(set_id=set_id,source_document_id=doc_id,position=pos,**item.model_dump())); added+=1
    return {'added':added,'duplicates':skipped}

@app.get('/health')
def health(): return {'status':'ok','demo':DEMO}
@app.get(P+'/sets')
def list_sets(db=Depends(get_db),u=Depends(current_user)):
    return [{**dump(s),'word_count':db.scalar(select(func.count(Word.id)).where(Word.set_id==s.id))} for s in db.scalars(select(Set).where(Set.user_id==u).order_by(Set.created_at.desc()))]
@app.post(P+'/sets',status_code=201)
def create_set(body:SetInput,db=Depends(get_db),u=Depends(current_user)):
    s=Set(user_id=u,**body.model_dump()); db.add(s); db.commit(); return dump(s)
@app.get(P+'/sets/{id}')
def get_set(id:str,db=Depends(get_db),u=Depends(current_user)):
    s=owned_set(db,u,id); return {**dump(s),'words':words(db,id)}
@app.patch(P+'/sets/{id}')
def patch_set(id:str,body:SetInput,db=Depends(get_db),u=Depends(current_user)):
    s=owned_set(db,u,id,True); s.title=body.title;s.description=body.description;db.commit();return dump(s)
@app.delete(P+'/sets/{id}')
def remove_set(id:str,db=Depends(get_db),u=Depends(current_user)):
    s=owned_set(db,u,id,True)
    for d in db.scalars(select(Document).where(Document.set_id==id)):
        t=d.updated_at if d.updated_at.tzinfo else d.updated_at.replace(tzinfo=timezone.utc)
        if d.status in ('processing','enriching') and now()-t<timedelta(minutes=5):raise HTTPException(409,'Có ảnh đang được xử lý.')
        try: storage(d.storage_path,'DELETE')
        except Exception: raise HTTPException(502,'Không xóa được ảnh nguồn, hãy thử lại.')
    db.delete(s);db.commit();return {'ok':True}
@app.post(P+'/sets/{id}/vocabularies')
def add_words(id:str,body:WordsInput,db=Depends(get_db),u=Depends(current_user)):
    owned_set(db,u,id,True); result=insert_words(db,id,body.items);db.commit();return result
@app.patch(P+'/vocabularies/{id}')
def edit_word(id:str,body:WordInput,db=Depends(get_db),u=Depends(current_user)):
    w=owned_word(db,u,id); owned_set(db,u,w.set_id,True)
    for other in words(db,w.set_id):
        if other['id']!=id and (norm(other['word']),norm(other['meaning_vi']),norm(other['part_of_speech'] or ''))==(norm(body.word),norm(body.meaning_vi),norm(body.part_of_speech or '')): raise HTTPException(409,'Từ đã tồn tại.')
    for k,v in body.model_dump().items(): setattr(w,k,v)
    db.commit();return dump(w)
@app.delete(P+'/vocabularies/{id}')
def remove_word(id:str,db=Depends(get_db),u=Depends(current_user)):
    w=owned_word(db,u,id);db.delete(w);db.commit();return {'ok':True}

def check_quota(db,u):
    if not SQLITE:
        db.execute(text('SELECT pg_advisory_xact_lock(hashtextextended(:user_id, 0))'), {'user_id':u})
    count=db.scalar(select(func.count(ImportUsage.id)).where(ImportUsage.user_id==u,ImportUsage.created_at>=now()-timedelta(days=1)))
    if count>=20: raise HTTPException(429,'Tối đa 20 lượt AI/ngày/tài khoản.')
    db.add(ImportUsage(user_id=u))

def do_extract(db,d,data):
    try: result=extract(data);status='extracted';error=None
    except RuntimeError as e: result=None;status='failed';error=str(e)
    except Exception: result=None;status='failed';error='Không kết nối được AI; hãy thử lại.'
    if status=='extracted':
        try: result=enrich_for_import(result)
        except Exception:
            result=[{**row,'example_lookup':{'status':'unavailable','candidates':[]}} for row in result]
    d.status=status;d.extracted_data=result;d.error_message=error;db.commit();return dump(d)
@app.post(P+'/sets/{id}/extractions')
def upload(id:str,file:UploadFile=File(...),db=Depends(get_db),u=Depends(current_user)):
    owned_set(db,u,id,True); data=prepare_image(file.file.read(3_500_001)); check_quota(db,u); docid=uid();path=f'{u}/{docid}.jpg'
    try: storage(path,'POST',data)
    except Exception: raise HTTPException(502,'Không lưu được ảnh.')
    d=Document(id=docid,set_id=id,file_name=(file.filename or 'image')[:255],storage_path=path,status='processing'); db.add(d);db.commit();return do_extract(db,d,data)
@app.post(P+'/sets/{id}/extractions/stream')
def upload_stream(id:str,file:UploadFile=File(...),db=Depends(get_db),u=Depends(current_user)):
    owned_set(db,u,id,True); data=prepare_image(file.file.read(3_500_001)); check_quota(db,u)
    docid=uid();path=f'{u}/{docid}.jpg'
    try: storage(path,'POST',data)
    except Exception: raise HTTPException(502,'Không lưu được ảnh.')
    d=Document(id=docid,set_id=id,file_name=(file.filename or 'image')[:255],storage_path=path,status='processing',extracted_data=[])
    db.add(d);db.commit()
    return StreamingResponse(stream_document(docid,data),media_type='application/x-ndjson',headers={'Cache-Control':'no-cache','X-Accel-Buffering':'no'})

@app.get(P+'/sets/{id}/extractions')
def docs(id:str,db=Depends(get_db),u=Depends(current_user)):
    owned_set(db,u,id);return [dump(d) for d in db.scalars(select(Document).where(Document.set_id==id).order_by(Document.created_at.desc()))]
@app.get(P+'/extractions/{id}')
def get_doc(id:str,db=Depends(get_db),u=Depends(current_user)):return dump(owned_doc(db,u,id))
@app.post(P+'/extractions/{id}/retry')
def retry_doc(id:str,db=Depends(get_db),u=Depends(current_user)):
    d=owned_doc(db,u,id,True); t=d.updated_at if d.updated_at.tzinfo else d.updated_at.replace(tzinfo=timezone.utc)
    if d.status not in ('failed','partial') and not(d.status in ('processing','enriching') and now()-t>timedelta(minutes=5)):raise HTTPException(409,'Không thể retry ảnh này lúc này.')
    check_quota(db,u)
    try:data=storage(d.storage_path,'GET')
    except Exception:raise HTTPException(502,'Không đọc được ảnh nguồn.')
    d.status='processing';d.updated_at=now();db.commit();return do_extract(db,d,data)
@app.post(P+'/extractions/{id}/confirm')
def confirm(id:str,body:WordsInput,db=Depends(get_db),u=Depends(current_user)):
    d=owned_doc(db,u,id,True)
    if d.status not in ('extracted','partial'):raise HTTPException(409,'Draft đã được xử lý hoặc chưa sẵn sàng.')
    result=insert_words(db,d.set_id,body.items,d.id);d.status='confirmed';db.commit();return result
@app.delete(P+'/extractions/{id}')
def remove_doc(id:str,db=Depends(get_db),u=Depends(current_user)):
    d=owned_doc(db,u,id,True)
    if d.status in ('processing','enriching'):
        t=d.updated_at if d.updated_at.tzinfo else d.updated_at.replace(tzinfo=timezone.utc)
        if now()-t<timedelta(minutes=5):raise HTTPException(409,'Ảnh đang xử lý.')
    try:storage(d.storage_path,'DELETE')
    except Exception:raise HTTPException(502,'Không xóa được ảnh.')
    db.delete(d);db.commit();return {'ok':True}
@app.get(P+'/sets/{id}/flashcards')
def flashcards(id:str,direction:str='en_vi',db=Depends(get_db),u=Depends(current_user)):
    if direction not in ('en_vi','vi_en'):raise HTTPException(422,'Hướng học không hợp lệ.')
    owned_set(db,u,id); p={x.vocabulary_id:x.status for x in db.scalars(select(Progress).join(Word,Progress.vocabulary_id==Word.id).where(Word.set_id==id,Progress.user_id==u,Progress.direction==direction))}
    return [{**w,'status':p.get(w['id'],'unknown')} for w in words(db,id)]
@app.put(P+'/sets/{id}/flashcard-progress')
def progress(id:str,body:ProgressInput,db=Depends(get_db),u=Depends(current_user)):
    owned_set(db,u,id,True); valid={w['id'] for w in words(db,id)}
    if any(x.vocabulary_id not in valid for x in body.items):raise HTTPException(404,'Từ không thuộc bộ này.')
    for x in body.items:
        p=db.scalar(select(Progress).where(Progress.user_id==u,Progress.vocabulary_id==x.vocabulary_id,Progress.direction==body.direction))
        if p:p.status=x.status;p.last_reviewed_at=now()
        else:db.add(Progress(user_id=u,vocabulary_id=x.vocabulary_id,direction=body.direction,status=x.status));db.flush()
    db.commit();return {'ok':True}
def quiz_response(s):return {'id':s.id,'set_id':s.set_id,'set_title':s.set_title_snapshot,'status':s.status,'total_questions':len(s.questions_snapshot),'questions':[public_question(q) for q in s.questions_snapshot]}
def result(db,s):
    ans={a.question_id:dump(a) for a in db.scalars(select(Answer).where(Answer.session_id==s.id))}
    return {**quiz_response(s),'score':s.score,'correct_count':s.correct_count,'questions':[{**q,'result':ans.get(q['id'])} for q in s.questions_snapshot]}
@app.post(P+'/sets/{id}/quiz-sessions',status_code=201)
def make_quiz(id:str,body:QuizConfig,db=Depends(get_db),u=Depends(current_user)):
    st=owned_set(db,u,id); cfg=body.model_dump(); qs=generate(words(db,id),cfg)
    if not qs:raise HTTPException(422,'Không đủ dữ liệu để sinh dạng câu hỏi đã chọn.')
    s=Quiz(user_id=u,set_id=id,set_title_snapshot=st.title,config=cfg,questions_snapshot=qs);db.add(s);db.commit();return quiz_response(s)
@app.get(P+'/quiz-sessions')
def history(db=Depends(get_db),u=Depends(current_user)):
    return [{'id':s.id,'set_title':s.set_title_snapshot,'status':s.status,'score':s.score,'total_questions':len(s.questions_snapshot),'started_at':s.started_at} for s in db.scalars(select(Quiz).where(Quiz.user_id==u).order_by(Quiz.started_at.desc()).limit(100))]
@app.get(P+'/quiz-sessions/{id}')
def get_quiz(id:str,db=Depends(get_db),u=Depends(current_user)):return quiz_response(owned_quiz(db,u,id))
@app.post(P+'/quiz-sessions/{id}/submit')
def submit(id:str,body:Submit,db=Depends(get_db),u=Depends(current_user)):
    s=owned_quiz(db,u,id,True)
    if s.status=='completed':return result(db,s)
    if s.status!='in_progress':raise HTTPException(409,'Bài kiểm tra đã hủy.')
    if set(body.answers)-{q['id'] for q in s.questions_snapshot}:raise HTTPException(422,'Question ID không hợp lệ.')
    points=[]
    for q in s.questions_snapshot:
        a=body.answers.get(q['id']);p=evaluate(q,a);points.append(p);db.add(Answer(session_id=s.id,question_id=q['id'],user_answer=a,is_correct=p==1,earned_points=p))
    s.score=round(sum(points)/len(points)*100,2);s.correct_count=sum(p==1 for p in points);s.status='completed';s.submitted_at=now();db.commit();return result(db,s)
@app.get(P+'/quiz-sessions/{id}/result')
def get_result(id:str,db=Depends(get_db),u=Depends(current_user)):
    s=owned_quiz(db,u,id)
    if s.status!='completed':raise HTTPException(409,'Bài chưa hoàn thành.')
    return result(db,s)
@app.post(P+'/quiz-sessions/{id}/cancel')
def cancel(id:str,db=Depends(get_db),u=Depends(current_user)):
    s=owned_quiz(db,u,id,True)
    if s.status!='in_progress':raise HTTPException(409,'Bài đã kết thúc.')
    s.status='cancelled';db.commit();return {'ok':True}
@app.post(P+'/quiz-sessions/{id}/retry-incorrect')
def retry_quiz(id:str,db=Depends(get_db),u=Depends(current_user)):
    old=owned_quiz(db,u,id)
    if old.status!='completed':raise HTTPException(409,'Bài chưa hoàn thành.')
    bad=set(db.scalars(select(Answer.question_id).where(Answer.session_id==id,Answer.is_correct==False)))
    qs=[{**q,'id':uid()} for q in old.questions_snapshot if q['id'] in bad]
    if not qs:raise HTTPException(422,'Không có câu sai.')
    s=Quiz(user_id=u,set_id=old.set_id,set_title_snapshot=old.set_title_snapshot,config=old.config,questions_snapshot=qs);db.add(s);db.commit();return quiz_response(s)
