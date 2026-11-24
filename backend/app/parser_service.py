"""Private, isolated document parser service for the public Docker deployment.
Never mount workspace storage or pass API credentials to this container.
"""
from fastapi import FastAPI, Request, HTTPException
from starlette.concurrency import run_in_threadpool
from .ingestion import safe_extract, MAX_SIZE
import threading

app=FastAPI(docs_url=None,redoc_url=None,openapi_url=None)
SLOT=threading.BoundedSemaphore(1)

@app.post('/extract/{extension}')
async def extract(extension:str,request:Request):
    if extension not in ('pdf','docx'):raise HTTPException(415,'Unsupported format')
    if not SLOT.acquire(blocking=False):raise HTTPException(429,'Parser busy')
    try:
        length=request.headers.get('content-length','')
        if not length.isdigit() or int(length)>MAX_SIZE:raise HTTPException(413,'File too large')
        raw=bytearray()
        async for part in request.stream():
            if len(raw)+len(part)>MAX_SIZE:raise HTTPException(413,'File too large')
            raw.extend(part)
        try:return await run_in_threadpool(safe_extract,'upload.'+extension,bytes(raw))
        except Exception:raise HTTPException(422,'Document parser rejected file')
    finally:SLOT.release()
