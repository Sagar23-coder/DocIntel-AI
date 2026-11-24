"""Account registry, hashed credentials, opaque expiring sessions; no guest account."""
import hashlib, hmac, os, re, secrets, sqlite3, time, uuid, shutil, threading
from contextlib import contextmanager
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import Field
from .validation import InputModel, Identifier, UUIDText, PageText, StrictStr, StrictInt, StrictBool, StrictFloat
from . import store

COOKIE='docintel_session'
TTL=7*86400
router=APIRouter(prefix='/api/account')
LOCK=threading.RLock()
ACTIVE={}
DELETING=set()

@contextmanager
def db():
    store.DATA.mkdir(parents=True,exist_ok=True,mode=0o700)
    c=sqlite3.connect(store.DATA/'accounts.sqlite3',timeout=15)
    c.row_factory=sqlite3.Row
    c.execute('PRAGMA foreign_keys=ON'); c.execute('PRAGMA secure_delete=ON')
    try:
        with c:
            c.executescript('''CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY, username TEXT UNIQUE NOT NULL, salt BLOB NOT NULL, password BLOB NOT NULL);
            CREATE TABLE IF NOT EXISTS sessions(digest TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE, expires REAL NOT NULL);
            CREATE INDEX IF NOT EXISTS sessions_user ON sessions(user_id);''')
            yield c
    finally: c.close()

def digest(token): return hashlib.sha256(token.encode()).hexdigest()
def password_hash(password,salt): return hashlib.scrypt(password.encode(),salt=salt,n=32768,r=8,p=1,dklen=32,maxmem=64*1024*1024)

def identify(request):
    token=request.cookies.get(COOKIE,'')
    if not re.fullmatch(r'[A-Za-z0-9_-]{43}',token): return None
    with db() as c:
        r=c.execute('SELECT u.id,u.username FROM sessions s JOIN users u ON s.user_id=u.id WHERE s.digest=? AND s.expires>?',(digest(token),time.time())).fetchone()
        return dict(r)|{"workspace":digest("workspace:"+token)} if r else None

def enter(user):
    with LOCK:
        if user in DELETING: return False
        with db() as c:
            if not c.execute("SELECT 1 FROM users WHERE id=?",(user,)).fetchone():return False
        ACTIVE[user]=ACTIVE.get(user,0)+1;return True

def leave(user):
    with LOCK:
        n=ACTIVE.get(user,1)-1
        if n<=0: ACTIVE.pop(user,None)
        else: ACTIVE[user]=n

class Credentials(InputModel):
    username:StrictStr=Field(min_length=3,max_length=32,pattern=r'^[A-Za-z0-9_.-]+$')
    password:StrictStr=Field(min_length=12,max_length=128)
    cloud_consent:StrictBool=False


def issue(c, user, response, request):
    token=secrets.token_urlsafe(32)
    c.execute('DELETE FROM sessions WHERE expires<=?',(time.time(),))
    old=request.cookies.get(COOKIE,'')
    if re.fullmatch(r'[A-Za-z0-9_-]{43}',old): c.execute('DELETE FROM sessions WHERE digest=?',(digest(old),))
    c.execute('INSERT INTO sessions VALUES(?,?,?)',(digest(token),user['id'],time.time()+TTL))
    response.set_cookie(COOKIE,token,max_age=TTL,httponly=True,samesite='strict',secure=os.getenv('DOCINTEL_DEPLOYMENT','local')!='local',path='/')
    return {'user':{'username':user['username'],'workspace':digest('workspace:'+token)}}

@router.get('/me')
def me(request:Request):
    user=identify(request)
    return {'user':{'username':user['username'],'workspace':user['workspace']} if user else None}

@router.post('/register',status_code=201)
def register(body:Credentials,request:Request,response:Response):
    name=body.username.lower();salt=secrets.token_bytes(16);hashed=password_hash(body.password,salt);ident=str(uuid.uuid4())
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        if c.execute('SELECT COUNT(*) FROM users').fetchone()[0]>=int(os.getenv('DOCINTEL_MAX_ACCOUNTS','100')): raise HTTPException(503,'Registration capacity reached.')
        try: c.execute('INSERT INTO users VALUES(?,?,?,?)',(ident,name,salt,hashed))
        except sqlite3.IntegrityError: raise HTTPException(409,'Account unavailable. Choose another username.')
        token=store.USER.set(ident)
        try:
            store.init()
            store.set_setting("cloud_consent",str(body.cloud_consent).lower())
        finally: store.USER.reset(token)
        return issue(c,{'id':ident,'username':name},response,request)

@router.post('/login')
def login(body:Credentials,request:Request,response:Response):
    from . import security
    if not security.rate('login-user:'+digest(body.username.lower()),10,900):raise HTTPException(429,'Too many authentication attempts. Try later.')
    with db() as c:
        r=c.execute('SELECT * FROM users WHERE username=?',(body.username.lower(),)).fetchone()
        actual=password_hash(body.password,r['salt'] if r else b'\x00'*16)
        if not r or not hmac.compare_digest(actual,r['password']): raise HTTPException(401,'Invalid username or password.')
        return issue(c,r,response,request)

class EmptyInput(InputModel):
    pass

@router.post('/logout')
def logout(request:Request,response:Response,body:EmptyInput|None=None):
    token=request.cookies.get(COOKIE,'')
    if re.fullmatch(r'[A-Za-z0-9_-]{43}',token):
        with db() as c: c.execute('DELETE FROM sessions WHERE digest=?',(digest(token),))
    response.delete_cookie(COOKIE,path='/',httponly=True,samesite='strict',secure=os.getenv('DOCINTEL_DEPLOYMENT','local')!='local')
    return {'ok':True}

class DeleteAccount(InputModel):
    password:StrictStr=Field(min_length=12,max_length=128)

@router.delete('')
def delete(body:DeleteAccount,response:Response):
    user=store.USER.get()
    if not user: raise HTTPException(401,'Sign in first.')
    with LOCK:
        if ACTIVE.get(user)!=1: raise HTTPException(409,'Finish other workspace requests before deleting your account.')
        DELETING.add(user)
    try:
        with db() as c:
            r=c.execute('SELECT salt,password FROM users WHERE id=?',(user,)).fetchone()
            if not r or not hmac.compare_digest(password_hash(body.password,r['salt']),r['password']): raise HTTPException(401,'Invalid password.')
            path=store.data_path()
            if path.exists(): shutil.rmtree(path)
            c.execute('DELETE FROM users WHERE id=?',(user,))
        from . import cloud
        if cloud.usage_path().exists():
            with cloud.ledger() as ledger:ledger.execute("UPDATE calls SET principal='deleted-account' WHERE principal=?",(user,))
        response.delete_cookie(COOKIE,path='/',httponly=True,samesite='strict',secure=os.getenv('DOCINTEL_DEPLOYMENT','local')!='local')
        return {'deleted':True}
    finally:
        with LOCK: DELETING.discard(user)


@contextmanager
def exclusive():
    user=store.USER.get()
    if not user:raise HTTPException(401,'Sign in first.')
    with LOCK:
        if ACTIVE.get(user)!=1 or user in DELETING:raise HTTPException(409,'Finish other workspace requests before deleting saved data.')
        DELETING.add(user)
    try:yield
    finally:
        with LOCK:DELETING.discard(user)
