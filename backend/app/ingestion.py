import io, re, hashlib, uuid, zipfile, subprocess, sys, os, json, unicodedata
from pathlib import Path
import pymupdf as fitz
from docx import Document
from .store import db

MAX_SIZE = 20 * 1024 * 1024
MAX_TEXT = 2_000_000
MAX_PAGES = 500
MAX_CHUNKS = 3500
MAX_DOCUMENTS = 200

def validate_content(name,raw):
    """Verify bytes and allow only document formats; no original file is ever served."""
    if not raw or len(raw)>MAX_SIZE:raise ValueError('Invalid file size.')
    ext=Path(name).suffix.lower()
    if ext=='.pdf':
        if not raw.startswith(b'%PDF-') or b'%%EOF' not in raw[-4096:]:raise ValueError('Invalid PDF content.')
    elif ext=='.docx':
        if not raw.startswith(b'PK\x03\x04'):raise ValueError('Invalid DOCX content.')
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            entries=z.infolist(); names=[x.filename for x in entries]
            if len(entries)>1000 or sum(x.file_size for x in entries)>40*1024*1024 or len(names)!=len(set(names)):raise ValueError('Invalid archive structure.')
            if not {'[Content_Types].xml','word/document.xml','_rels/.rels'}.issubset(names):raise ValueError('Not a Word document.')
            for x in entries:
                n=x.filename.lower()
                if n.startswith('/') or '\\' in n or '..' in n.split('/') or ':' in n or x.flag_bits&1 or (x.external_attr>>16)&0o170000==0o120000:raise ValueError('Unsafe archive entry.')
                if 'vbaproject' in n or n.startswith(('word/embeddings/','word/activex/')):raise ValueError('Active or embedded content not accepted.')
                if x.file_size>1_000_000 and x.file_size>250*max(1,x.compress_size):raise ValueError('Excessive archive expansion.')
            if b'macroEnabled' in z.read('[Content_Types].xml'):raise ValueError('Macros are not accepted.')
    elif ext in {'.txt','.md'}:
        text=raw.decode('utf-8-sig',errors='strict')
        if any(unicodedata.category(c)=='Cc' and c not in '\n\r\t\f' for c in text):raise ValueError('Binary or control content not accepted.')
    else:raise ValueError('Unsupported format.')


def extract(name, raw):
    validate_content(name,raw)
    ext = Path(name).suffix.lower()
    if ext == '.pdf':
        if not raw[:1024].find(b"%PDF-")>=0: raise ValueError("Invalid PDF signature")
        with fitz.open(stream=raw, filetype='pdf') as pdf:
            if pdf.needs_pass: raise ValueError('Password-protected PDF is not supported.')
            if len(pdf)>MAX_PAGES: raise ValueError('Too many PDF pages.')
            pages=[]; total=0
            for i,p in enumerate(pdf):
                text=p.get_text(); total+=len(text)
                if total>MAX_TEXT: raise ValueError('Extracted text exceeds limit.')
                pages.append((i+1,text))
            return pages
    if ext == '.docx':
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            entries=archive.infolist()
            if len(entries)>1000 or sum(x.file_size for x in entries)>40*1024*1024:
                raise ValueError('Expanded DOCX exceeds limit.')
            if any(x.flag_bits & 1 for x in entries): raise ValueError('Encrypted DOCX is unsupported.')
        doc = Document(io.BytesIO(raw))
        return [(None, '\n'.join(p.text for p in doc.paragraphs) + '\n' + '\n'.join(' | '.join(cell.text for cell in row.cells) for table in doc.tables for row in table.rows))]
    if ext in {'.txt','.md'}:
        return [(None, raw.decode('utf-8-sig'))]
    raise ValueError('Supported formats: PDF, DOCX, TXT, MD.')

def chunk(text, size=180, overlap=30):
    words = re.sub(r'\s+', ' ', text).strip().split()
    result=[]
    for i in range(0, len(words), size-overlap):
        result.append(' '.join(words[i:i+size]))
        if i+size >= len(words): break
    return result

def ingest(name, raw):
    name=Path(name.replace('\\','/')).name
    name=re.sub(r'[\x00-\x1f\x7f]','',name)[:240]
    if len(raw)>MAX_SIZE: raise ValueError('File exceeds limit.')
    digest=hashlib.sha256(raw).hexdigest()
    with db() as c:
        if c.execute('SELECT id FROM documents WHERE hash=?',(digest,)).fetchone():
            raise FileExistsError('This document has already been indexed.')
    pages=safe_extract(name,raw)
    if sum(len(t) for _,t in pages)>MAX_TEXT: raise ValueError('Extracted text exceeds limit.')
    chunks=[(page, part) for page,text in pages for part in chunk(text)]
    if not chunks: raise ValueError('No extractable text found. Scanned PDFs need OCR (not available yet).')
    if len(chunks)>MAX_CHUNKS: raise ValueError('Too many chunks.')
    ident=str(uuid.uuid4())
    with db() as c:
        doc_limit=30 if os.getenv('DOCINTEL_DEPLOYMENT')=='public' else MAX_DOCUMENTS
        chunk_limit=1200 if os.getenv('DOCINTEL_DEPLOYMENT')=='public' else 10000
        if c.execute('SELECT COUNT(*) FROM documents').fetchone()[0]>=doc_limit: raise ValueError('Workspace document limit reached.')
        if c.execute('SELECT COUNT(*) FROM chunks').fetchone()[0]+len(chunks)>chunk_limit: raise ValueError('Workspace chunk limit reached.')
        if c.execute('SELECT coalesce(sum(length(CAST(text AS BLOB))),0) FROM chunks').fetchone()[0]+sum(len(t.encode()) for _,t in chunks)>8*1024*1024:raise ValueError('Workspace text storage limit reached.')
        c.execute('INSERT INTO documents(id,name,hash,size) VALUES(?,?,?,?)',(ident,name,digest,len(raw)))
        c.executemany('INSERT INTO chunks(document_id,page,text) VALUES(?,?,?)',[(ident,p,t) for p,t in chunks])
    return {'id':ident,'name':name,'chunks':len(chunks)}


def safe_extract(name,raw):
    if len(raw)>MAX_SIZE:raise ValueError('File exceeds limit.')
    ext=Path(name).suffix.lower()
    if ext not in {'.pdf','.docx','.txt','.md'}:raise ValueError('Unsupported format')
    if ext in {'.txt','.md'}:return extract(name,raw)
    if ext=='.pdf' and not raw.startswith(b'%PDF-'):raise ValueError('Invalid PDF content.')
    if ext=='.docx' and not raw.startswith(b'PK\x03\x04'):raise ValueError('Invalid DOCX content.')
    if os.getenv('DOCINTEL_DEPLOYMENT','local')=='public':
        # Fixed internal destination, not user-controlled; public parsing cannot fall back to the app container.
        if os.getenv('DOCINTEL_PARSER_URL')!='http://parser:8001':raise ValueError('Isolated document parser is unavailable.')
        import httpx
        with httpx.Client(timeout=20,follow_redirects=False,trust_env=False) as client:
            r=client.post('http://parser:8001/extract/'+ext[1:],content=raw,headers={'Content-Type':'application/octet-stream'})
            r.raise_for_status(); result=r.json()
        if not isinstance(result,list) or sum(len(t) for _,t in result)>MAX_TEXT:raise ValueError('Invalid parser response')
        return result
    # Do not pass the parent's API key, database path, or other environment secrets.
    env={k:os.environ[k] for k in ('SYSTEMROOT','WINDIR','PATH','TEMP','TMP','LANG') if k in os.environ}
    env['DOCINTEL_PARSER_CHILD']='1';env['PYTHONIOENCODING']='utf-8';env['PYTHONDONTWRITEBYTECODE']='1'
    proc=subprocess.run([sys.executable,'-m','app.parser_worker','upload'+ext],input=raw,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,env=env,cwd=Path(__file__).resolve().parents[1],timeout=15)
    if proc.returncode:raise ValueError('Document parser rejected the file.')
    result=json.loads(proc.stdout)
    if sum(len(t) for _,t in result)>MAX_TEXT:raise ValueError('Extracted text exceeds limit.')
    return result
