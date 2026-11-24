"""Stateless guest chat. Browser sends bounded context; no guest content is written to disk."""
import hashlib,json,uuid,re
from pathlib import Path
from fastapi import APIRouter,HTTPException,Request
from urllib.parse import unquote
from pydantic import Field
from .validation import InputModel, Identifier, UUIDText, PageText, StrictStr, StrictInt, StrictBool, StrictFloat
from typing import Literal
from starlette.concurrency import run_in_threadpool
from . import store,automatic,security,ingestion

router=APIRouter(prefix='/api/guest')
class GuestDoc(InputModel):
    id:UUIDText
    name:StrictStr=Field(min_length=1,max_length=240)
    pages:list[tuple[StrictInt|None,PageText]]=Field(max_length=500)
class Turn(InputModel):
    query:StrictStr=Field(max_length=8000)
    answer:StrictStr=Field(max_length=4000)
    route:Literal['general','document']='general'
    document_id:Identifier|None=None
class GuestQuery(InputModel):
    query:StrictStr=Field(min_length=1,max_length=8000)
    documents:list[GuestDoc]=Field(default_factory=list,max_length=3)
    history:list[Turn]=Field(default_factory=list,max_length=8)
    recent_document_id:Identifier|None=None
    cloud_consent:StrictBool=False

@router.post('/extract')
async def extract(request:Request):
    if request.headers.get('content-type','').split(';')[0].lower() not in ('application/octet-stream',''):
        # Browser File bodies can carry a standard MIME type; content checks remain authoritative.
        if request.headers.get('content-type','').split(';')[0].lower() not in ('application/pdf','text/plain','text/markdown','application/vnd.openxmlformats-officedocument.wordprocessingml.document'):
            raise HTTPException(415,'Unsupported attachment type.')
    name=unquote(request.headers.get("x-docintel-filename", ""))
    if not 1<=len(name)<=240:raise HTTPException(422,"Invalid attachment name.")
    # Raw bytes, not UploadFile: Starlette multipart spooling would write guest files to disk.
    if int(request.headers.get('content-length','0'))>5*1024*1024:raise HTTPException(413,'Guest attachments are limited to 5 MB.')
    data=bytearray()
    async for part in request.stream():
        if len(data)+len(part)>5*1024*1024:raise HTTPException(413,'Guest attachments are limited to 5 MB.')
        data.extend(part)
    filename=re.sub(r'[\x00-\x1f\x7f]','',Path(name.replace('\\','/')).name)[:240]
    def parse():
        with security.work_slot():return ingestion.safe_extract(filename,bytes(data))
    try: pages=await run_in_threadpool(parse)
    except HTTPException:raise
    except Exception:raise HTTPException(422,'Unable to extract this document.')
    if not any(t.strip() for _,t in pages) or sum(len(t) for _,t in pages)>80000:raise HTTPException(422,'Guest attachments must contain extractable text under 80,000 characters. Sign in for larger documents.')
    return {'id':str(uuid.uuid4()),'name':filename,'pages':pages}

@router.post('/chat')
@security.limited
def chat(body:GuestQuery):
    if not body.query.strip():raise HTTPException(400,'Enter a question.')
    if len({d.id for d in body.documents})!=len(body.documents) or any(p is not None and not 1<=p<=500 for d in body.documents for p,_ in d.pages):raise HTTPException(400,'Invalid temporary sources.')
    if not body.cloud_consent:raise HTTPException(400,'Confirm cloud processing before chatting.')
    if sum(len(t) for d in body.documents for _,t in d.pages)>120000 or sum(len(t.query)+len(t.answer) for t in body.history)>24000:raise HTTPException(413,'Temporary context is too large.')
    session=str(uuid.uuid4())
    try:
        with store.guest_scope():
            with store.db() as c:
                for d in body.documents:
                    c.execute('INSERT INTO documents(id,name,hash,size) VALUES(?,?,?,?)',(d.id,d.name,hashlib.sha256(d.id.encode()).hexdigest(),sum(len(t) for _,t in d.pages)))
                    c.executemany('INSERT INTO chunks(document_id,page,text) VALUES(?,?,?)',[(d.id,page,part) for page,text in d.pages for part in ingestion.chunk(text) if part])
                for t in body.history:
                    result={'query':t.query,'answer':t.answer,'route':t.route,'document_id':t.document_id,'answer_status':'general_answer' if t.route=='general' else 'citation_ids_valid'}
                    c.execute('INSERT INTO research_turns(session,scope,question,result) VALUES(?,?,?,?)',(session,t.document_id or '',t.query,json.dumps(result)))
            return automatic.research(body.query.strip(),session,body.recent_document_id)
    except Exception as exc:raise HTTPException(security.error_status(exc),security.safe_error(exc,'Temporary chat unavailable. Try again.')) from exc
