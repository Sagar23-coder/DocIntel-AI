"""Fail-closed single-process web boundary; no trust in arbitrary forwarded headers."""
import os, threading, time, hashlib, ipaddress, logging, uuid, re
from collections import deque, OrderedDict
from contextlib import contextmanager
from functools import wraps
from urllib.parse import urlsplit
from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from . import cloud, generation, store, accounts

LOCAL_HOSTS={'localhost','127.0.0.1','::1','testserver'}
MAX_BODY=21*1024*1024
WORK=threading.BoundedSemaphore(2)
AUTH_WORK=threading.BoundedSemaphore(2)
RATE_LOCK=threading.Lock(); BUCKETS=OrderedDict(); RATE_SECRET=os.urandom(32)
PUBLIC_ROUTES={('/api/health','GET'),('/api/account/me','GET'),('/api/account/register','POST'),('/api/account/login','POST'),('/api/account/logout','POST'),('/api/guest/chat','POST'),('/api/guest/extract','POST'),('/api/usage','GET')}

def deployment(): return os.getenv('DOCINTEL_DEPLOYMENT','local').strip().lower()
def configured_hosts(): return {x.strip().lower() for x in os.getenv('DOCINTEL_ALLOWED_HOSTS','').split(',') if x.strip()}
def proxy_ips(): return {x.strip() for x in os.getenv('DOCINTEL_TRUSTED_PROXY_IPS','').split(',') if x.strip()}
def validate_configuration():
    mode=deployment()
    if mode not in {'local','public'}: raise RuntimeError('DOCINTEL_DEPLOYMENT must be local or public.')
    if mode=='public' and not configured_hosts(): raise RuntimeError('Public deployment requires explicit allowed hostnames.')
    if mode=='public' and os.getenv('DOCINTEL_ENCRYPTED_STORAGE_CONFIRMED','false').lower()!='true':raise RuntimeError('Public deployment requires operator confirmation of encrypted storage.')
    if mode=='public' and os.getenv('DOCINTEL_PARSER_URL')!='http://parser:8001':raise RuntimeError('Public deployment requires an isolated parser service.')
    if any(v<1 for v in cloud.limits().values()):raise RuntimeError('Invalid workspace API budget.')
    if mode=='local' and configured_hosts(): raise RuntimeError('External hostnames require public deployment mode.')
    for host in configured_hosts():
        if any(c in host for c in '/\\@?#* ') or not urlsplit('//'+host).hostname: raise RuntimeError('Invalid allowed host.')
    for ip in proxy_ips(): ipaddress.ip_address(ip)

def error_status(exc):
    cause=exc.__cause__ if isinstance(exc,generation.GenerationError) else exc
    return 429 if isinstance(cause,cloud.CloudError) and getattr(cause,'status',None)==429 else 503

def safe_error(exc,fallback):
    # Provider bodies, exception messages, request bodies and paths are never returned or logged.
    return 'AI usage limit reached. Try again later.' if error_status(exc)==429 else fallback

def audit_event(status, category='request', reference=None):
    # Fixed labels only; no IP, username, path, content, headers, or secret values.
    if status>=400:
        logging.getLogger('docintel.security').warning('event=%s status=%d reference=%s',category,status,reference or '-')

# Per-route class limits: (per-IP, per-account, interval seconds).
# A shared class bucket prevents switching between equivalent expensive endpoints.
ROUTE_LIMITS={
    'auth':(8,8,60), 'account_delete':(5,3,900), 'guest_chat':(12,12,3600),
    'guest_upload':(6,6,3600), 'upload':(20,10,3600), 'ai':(30,15,60),
    'search':(60,30,60), 'index':(8,4,60), 'evaluation':(4,2,60),
    'read':(180,120,60), 'write':(60,40,60), 'health':(120,120,60),
}
def route_class(path,method):
    if method=='POST' and path in ('/api/account/login','/api/account/register'):return 'auth'
    if method=='DELETE' and path=='/api/account':return 'account_delete'
    if path=='/api/guest/chat':return 'guest_chat'
    if path=='/api/guest/extract':return 'guest_upload'
    if path=='/api/documents' and method=='POST':return 'upload'
    if path in ('/api/research','/api/research/auto','/api/research/stream','/api/playground') and method=='POST':return 'ai'
    if path=='/api/search':return 'search'
    if path in ('/api/semantic/index','/api/knowledge-map'):return 'index'
    if path=='/api/evaluation':return 'evaluation'
    if path=='/api/health':return 'health'
    return 'read' if method in ('GET','HEAD','OPTIONS') else 'write'

def secured(response,public=False):
    response.headers.update({'X-Content-Type-Options':'nosniff','X-Frame-Options':'DENY','Referrer-Policy':'no-referrer','Permissions-Policy':'camera=(), microphone=(), geolocation=()', 'Content-Security-Policy':"default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'",'Cache-Control':'no-store'})
    if public: response.headers['Strict-Transport-Security']='max-age=31536000'
    return response

def deny(message,status,headers=None): return secured(JSONResponse({'detail':message},status_code=status,headers=headers),deployment()=='public')

def rate(key,maximum,seconds):
    now=time.monotonic()
    with RATE_LOCK:
        bucket=BUCKETS.get(key)
        if bucket is None:
            if len(BUCKETS)>=10000:
                # Do not evict active entries and thereby reset a limit under load.
                for k,v in list(BUCKETS.items()):
                    if not v or now-v[-1]>86400: BUCKETS.pop(k,None)
                if len(BUCKETS)>=10000:return False
            bucket=BUCKETS[key]=deque()
        while bucket and now-bucket[0]>=seconds: bucket.popleft()
        if len(bucket)>=maximum:return False
        bucket.append(now);return True

def client_key(request):
    peer=request.client.host if request.client else 'unknown'
    if peer in proxy_ips():
        # Only a trusted ingress that OVERWRITES this header may supply it.
        val=request.headers.get('x-real-ip','')
        try: peer=str(ipaddress.ip_address(val))
        except ValueError: pass
    return hashlib.sha256(RATE_SECRET+peer.encode()).hexdigest()

class Boundary:
    def __init__(self,app): self.app=app
    async def __call__(self,scope,receive,send):
        if scope['type']!='http': return await self.app(scope,receive,send)
        request=Request(scope,receive); mode=deployment();host=request.headers.get('host','').lower();path=request.url.path;method=request.method
        async def reject(message,status,retry=None):
            audit_event(status,'boundary')
            await deny(message,status,{'Retry-After':str(retry)} if retry else None)(scope,receive,send)
        try: hostname=urlsplit('//'+host).hostname
        except ValueError: return await reject('Invalid host.',400)
        if mode=='local':
            if hostname not in LOCAL_HOSTS or (request.client and request.client.host not in LOCAL_HOSTS): return await reject('Local workspace only.',400)
        elif mode=='public':
            if host not in configured_hosts(): return await reject('Host not allowed.',400)
            trusted=request.client and request.client.host in proxy_ips()
            if scope.get('scheme')!='https' and not (trusted and request.headers.get('x-forwarded-proto')=='https'): return await reject('HTTPS required.',403)
        else: return await reject('Workspace unavailable.',503)
        if method not in ('GET','HEAD','OPTIONS'):
            origin=request.headers.get('origin'); expected=('https' if mode=='public' else scope.get('scheme','http'))+'://'+host
            if request.headers.get('sec-fetch-site')=='cross-site' or (origin and origin!=expected) or (mode=='public' and origin!=expected): return await reject('Cross-origin write blocked.',403)
            if request.headers.get('transfer-encoding'): return await reject('Unsupported transfer encoding.',400)
            length=request.headers.get('content-length')
            if length is None and method in ('POST','PUT','PATCH'):return await reject('Content length required.',411)
            if length is not None:
                try:n=int(length)
                except ValueError:return await reject('Invalid content length.',400)
                maximum=MAX_BODY if path=='/api/documents' else 5*1024*1024 if path=='/api/guest/extract' else 1024*1024
                if n<0 or n>maximum:return await reject('Request too large.',413)
        # Reject unconsumed request bodies on routes without a body schema.
        json_routes={('POST','/api/account/register'),('POST','/api/account/login'),('POST','/api/account/logout'),('DELETE','/api/account'),('POST','/api/guest/chat'),('POST','/api/search'),('POST','/api/research'),('POST','/api/research/auto'),('POST','/api/research/stream'),('POST','/api/playground'),('POST','/api/evaluation'),('POST','/api/memory'),('PUT','/api/memory/settings'),('PUT','/api/model'),('PUT','/api/cloud-consent')}
        if path.startswith('/api/'):
            size=request.headers.get('content-length','0')
            if not size.isascii() or not size.isdigit() or len(size)>10:return await reject('Invalid content length.',400)
            has_body=int(size)>0
            if has_body and (method,path) in json_routes and request.headers.get('content-type','').split(';')[0].strip().lower()!='application/json':return await reject('Expected JSON request.',415)
            if has_body and (method,path) not in json_routes and (method,path) not in {('POST','/api/documents'),('POST','/api/guest/extract')}:return await reject('Unexpected request body.',400)
        # Canonical route path; reject unexpected URL queries (none of the API routes accept them).
        if path.startswith('/api/') and scope.get('query_string'):return await reject('Unexpected URL parameters.',400)
        ip=client_key(request)
        if not rate('global-ip:'+ip,240,60):return await reject('Too many requests. Try later.',429,60)
        if path.startswith('/api/'):
            category=route_class(path,method); ip_limit,user_limit,period=ROUTE_LIMITS[category]
            if not rate('route-ip:'+category+':'+ip,ip_limit,period):return await reject('Too many requests. Try later.',429,period)
        auth_path=path in ('/api/account/login','/api/account/register') and method=='POST'
        if auth_path:
            if not AUTH_WORK.acquire(blocking=False): return await reject('Too many authentication attempts. Try later.',429,60)
        user=None; token=None; active=False
        try:
            if path.startswith('/api/'):
                # Database access runs outside the event loop.
                from starlette.concurrency import run_in_threadpool
                user=await run_in_threadpool(accounts.identify,request)
                if (path,method) not in PUBLIC_ROUTES and not user:return await reject('Sign in to access a saved workspace.',401)
                if path.startswith('/api/guest/') and user:return await reject('Guest endpoints require a signed-out workspace.',409)
                if user:
                    if path not in ('/api/account/me','/api/account/register','/api/account/login') and request.headers.get('x-docintel-workspace')!=user['workspace']:
                        return await reject('Workspace session changed. Reload or sign in again.',409)
                    if not await run_in_threadpool(accounts.enter,user['id']):return await reject('Workspace unavailable.',409)
                    active=True; token=store.USER.set(user['id'])
                if user and not rate('route-user:'+category+':'+user['id'],user_limit,period):return await reject('Too many requests. Try later.',429,period)
            sent=False; received=0
            body_limit=MAX_BODY if path=='/api/documents' else 5*1024*1024 if path=='/api/guest/extract' else 1024*1024
            async def bounded_receive():
                nonlocal received
                message=await receive()
                if message['type']=='http.request':
                    received+=len(message.get('body',b''))
                    if received>body_limit:raise HTTPException(413,'Request too large.')
                return message
            async def protected_send(message):
                nonlocal sent
                if message['type']=='http.response.start':
                    from starlette.datastructures import MutableHeaders
                    sent=True; headers=MutableHeaders(scope=message)
                    status=message['status']
                    if status>=400: audit_event(status,'response')
                    if status==429 and 'retry-after' not in headers:headers['Retry-After']='60'
                    if 'server' in headers:del headers['server']
                    dummy=secured(JSONResponse({}),mode=='public')
                    for k,v in dummy.headers.items():
                        if k not in ('content-length','content-type'): headers[k]=v
                await send(message)
            try: await self.app(scope,bounded_receive,protected_send)
            except Exception:
                if not sent:
                    ref=uuid.uuid4().hex[:12]; audit_event(500,'internal',ref)
                    await reject('Unexpected workspace error. Reference: '+ref,500)
                else: return
        except Exception:
            ref=uuid.uuid4().hex[:12];audit_event(500,'internal',ref)
            await reject('Unexpected workspace error. Reference: '+ref,500)
        finally:
            if token is not None:store.USER.reset(token)
            if active:accounts.leave(user['id'])
            if auth_path:AUTH_WORK.release()

@contextmanager
def work_slot():
    if not WORK.acquire(blocking=False):raise HTTPException(429,'Workspace is busy. Try again shortly.',headers={'Retry-After':'5'})
    try:yield
    finally:WORK.release()

def limited(fn):
    @wraps(fn)
    def run(*args,**kwargs):
        with work_slot():return fn(*args,**kwargs)
    return run
