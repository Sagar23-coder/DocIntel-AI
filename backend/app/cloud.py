"""Single optional Groq provider; exact observed headers and persistent app-only usage.

No key, prompt, response or reasoning text is stored in the quota database.
No network request is made by the usage endpoint. No automatic cloud retries.
"""
import hashlib
import json
import os
import re
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

import httpx
from . import store

MODEL = 'openai/gpt-oss-120b'
URL = 'https://api.groq.com/openai/v1/chat/completions'
PUBLISHED = {'requests_day': 1000, 'requests_minute': 30, 'tokens_day': 200000, 'tokens_minute': 8000}

class CloudError(RuntimeError):
    def __init__(self,message,status=None):
        super().__init__(message);self.status=status

def key():
    return os.getenv('GROQ_API_KEY', '').strip()

def enabled():
    return bool(key()) and os.getenv('DOCINTEL_ALLOW_CLOUD', '').lower() == 'true' and (not store.USER.get() or store.setting('cloud_consent','false')=='true')

def usage_path():
    return Path(os.getenv('DOCINTEL_GROQ_USAGE_DB') or store.DATA / 'groq_usage.sqlite3')

@contextmanager
def ledger():
    path = usage_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(path, timeout=15)
    c.row_factory = sqlite3.Row
    try:
        with c:
            c.execute('''CREATE TABLE IF NOT EXISTS calls(
                id INTEGER PRIMARY KEY, account TEXT NOT NULL, at REAL NOT NULL,
                status INTEGER, total_tokens INTEGER, headers TEXT, observed REAL, principal TEXT NOT NULL DEFAULT 'legacy', reserved INTEGER NOT NULL DEFAULT 0)''')
            if 'principal' not in {r[1] for r in c.execute('PRAGMA table_info(calls)')}: c.execute("ALTER TABLE calls ADD COLUMN principal TEXT NOT NULL DEFAULT 'legacy'")
            if 'reserved' not in {r[1] for r in c.execute('PRAGMA table_info(calls)')}: c.execute("ALTER TABLE calls ADD COLUMN reserved INTEGER NOT NULL DEFAULT 0")
            c.execute('CREATE INDEX IF NOT EXISTS calls_account_time ON calls(account,at)')
            yield c
    finally:
        c.close()

def account():
    # Isolate snapshots when keys change; fingerprint never returned to the browser.
    return hashlib.sha256(key().encode()).hexdigest()

def integer(value):
    try:
        x = int(value)
        return x if x >= 0 else None
    except (TypeError, ValueError, OverflowError):
        return None

def duration(value):
    if not value: return None
    text = str(value).strip()
    if re.fullmatch(r'\d+(?:\.\d+)?', text): return float(text)
    matches = list(re.finditer(r'(\d+(?:\.\d+)?)(ms|d|h|m|s)', text))
    if not matches or ''.join(m.group(0) for m in matches) != text: return None
    return sum(float(m[1]) * {'ms':.001,'s':1,'m':60,'h':3600,'d':86400}[m[2]] for m in matches)

def headers_snapshot(headers):
    data = {}
    for name, suffix in [('daily_requests','requests'), ('minute_tokens','tokens')]:
        limit=integer(headers.get('x-ratelimit-limit-'+suffix))
        remaining=integer(headers.get('x-ratelimit-remaining-'+suffix))
        reset=duration(headers.get('x-ratelimit-reset-'+suffix))
        if limit is not None or remaining is not None:
            data[name]={'limit':limit,'remaining':remaining,'reset_seconds':reset}
    retry=duration(headers.get('retry-after'))
    if retry is not None: data['retry_after_seconds']=retry
    return data

def principal():
    return store.USER.get() or 'guest-pool'

def limits():
    return {'requests_day':int(os.getenv('DOCINTEL_GLOBAL_DAILY_CALLS','800')), 'tokens_day':int(os.getenv('DOCINTEL_GLOBAL_DAILY_TOKENS','180000')), 'requests_minute':int(os.getenv('DOCINTEL_GLOBAL_MINUTE_CALLS','20')), 'tokens_minute':int(os.getenv('DOCINTEL_GLOBAL_MINUTE_TOKENS','7500')), 'personal_day':int(os.getenv('DOCINTEL_USER_DAILY_CALLS','40')), 'guest_day':int(os.getenv('DOCINTEL_GUEST_DAILY_CALLS','60'))}

def snapshot():
    now=time.time(); caps=limits(); cap=caps['personal_day'] if store.USER.get() else caps['guest_day']
    result={'provider':'Groq','model':MODEL,'configured':bool(key()),'enabled':enabled(),'published_limits':PUBLISHED,'reported':{},'last_status':None,'app_usage':{},'weekly_provider_limit':None,'workspace_limit':cap,'workspace_remaining':cap,'scope':'personal' if store.USER.get() else 'shared_guest_pool'}
    if not key(): return result
    with ledger() as c:
        for label,window in [('last_24h',86400),('last_7d',604800)]:
            row=c.execute('SELECT count(*) AS requests,coalesce(sum(total_tokens),0) AS tokens,count(total_tokens) AS known_token_requests FROM calls WHERE account=? AND principal=? AND at>=?',(account(),principal(),now-window)).fetchone()
            result['app_usage'][label]=dict(row)
        result['workspace_remaining']=max(0,cap-result['app_usage']['last_24h']['requests'])
        latest=c.execute('SELECT status,observed,headers FROM calls WHERE account=? AND principal=? AND status IS NOT NULL ORDER BY observed DESC,id DESC LIMIT 1',(account(),principal())).fetchone()
        if latest:
            result['last_status']=latest['status'];result['observed_at']=latest['observed']
            # Organization-wide headers can reveal other users' activity; expose only in local mode.
            raw=json.loads(latest['headers'] or '{}')
            if os.getenv('DOCINTEL_DEPLOYMENT','local')=='local' and store.USER.get():
                for name in ('daily_requests','minute_tokens'):
                    if name not in raw:continue
                    item=raw[name]; seconds=item['reset_seconds']; reset_at=latest['observed']+seconds if seconds is not None else None
                    result['reported'][name]={**item,'reset_at':reset_at,'stale':now>=reset_at if reset_at is not None else True}
            retry=raw.get('retry_after_seconds')
            if retry is not None:result['retry_at']=latest['observed']+retry
    return result

def record_start(reserve=0):
    caps=limits();now=time.time();who=principal()
    with ledger() as c:
        c.execute('BEGIN IMMEDIATE')
        c.execute('DELETE FROM calls WHERE at<?',(now-8*86400,))
        for window,rmax,tmax in [(86400,caps['requests_day'],caps['tokens_day']),(60,caps['requests_minute'],caps['tokens_minute'])]:
            count,tokens=c.execute('SELECT count(*),coalesce(sum(coalesce(total_tokens,reserved)),0) FROM calls WHERE account=? AND at>=?',(account(),now-window)).fetchone()
            if count>=rmax or tokens+reserve>tmax:raise CloudError('Workspace API safety budget reached. Try later or use a local model.',429)
        n=c.execute('SELECT count(*) FROM calls WHERE account=? AND principal=? AND at>=?',(account(),who,now-86400)).fetchone()[0]
        if n>=(caps['personal_day'] if store.USER.get() else caps['guest_day']):raise CloudError('Your workspace daily API quota has been reached.',429)
        return c.execute('INSERT INTO calls(account,at,principal,reserved) VALUES(?,?,?,?)',(account(),now,who,reserve)).lastrowid

def record_headers(ident, response):
    with ledger() as c:
        c.execute('UPDATE calls SET status=?,headers=?,observed=? WHERE id=?',(response.status_code,json.dumps(headers_snapshot(response.headers)),time.time(),ident))

def usage_metadata(raw):
    if not isinstance(raw,dict): return {}
    fields={'prompt_tokens':'input_tokens','completion_tokens':'output_tokens','total_tokens':'total_tokens'}
    out={fields[k]:integer(raw.get(k)) for k in fields if integer(raw.get(k)) is not None}
    if 'total_tokens' not in out and 'input_tokens' in out and 'output_tokens' in out:
        out['total_tokens']=out['input_tokens']+out['output_tokens']
    return out

def record_usage(ident, usage):
    with ledger() as c:
        c.execute('UPDATE calls SET total_tokens=? WHERE id=?',(usage.get('total_tokens'),ident))

def check(response):
    if response.status_code==429:
        delay=duration(response.headers.get('retry-after'))
        raise CloudError('Groq rate limit reached. '+(f'Retry after {int(delay)+1} seconds. ' if delay is not None else '')+'Check API usage in the sidebar or select your local model in Settings.',429)
    if response.status_code in (401,403): raise CloudError('Groq rejected the API key or model permission. Check your .env and Groq console.')
    if not response.is_success: raise CloudError(f'Groq returned HTTP {response.status_code}. Check provider status and account limits.')

# Best-effort outbound credential redaction; never send the configured key as prompt data.
SECRET_PATTERNS=(re.compile(r'gsk_' + r'[A-Za-z0-9_-]{20,}'),re.compile(r'sk-' + r'(?:proj-)?[A-Za-z0-9_-]{24,}'),re.compile(r'gh[pousr]_' + r'[A-Za-z0-9]{20,}'))
def scrub(value):
    if isinstance(value,str):
        if key():value=value.replace(key(),'[REDACTED_CREDENTIAL]')
        for pattern in SECRET_PATTERNS:value=pattern.sub('[REDACTED_CREDENTIAL]',value)
        return value
    if isinstance(value,list):return [scrub(x) for x in value]
    if isinstance(value,dict):return {k:scrub(v) for k,v in value.items()}
    return value

def invoke(system,payload,temperature=0,max_tokens=700,callback=None):
    if not enabled(): raise CloudError('Cloud processing is not configured or consent is disabled. Check workspace settings.')
    # Leave room for hidden reasoning tokens, particularly for short classification calls.
    body={'model':MODEL,'messages':[{'role':'system','content':scrub(system)},{'role':'user','content':json.dumps(scrub(payload),ensure_ascii=False)}],
          'temperature':temperature,'max_completion_tokens':max(256,min(4096,max_tokens+256)),
          'reasoning_effort':'low','include_reasoning':False,'stream':bool(callback)}
    if callback: body['stream_options']={'include_usage':True}
    # UTF-8 byte count plus overhead is intentionally conservative, not exact tokenization.
    reserve=len(json.dumps(body['messages'],ensure_ascii=False).encode())+body['max_completion_tokens']+128
    if reserve>limits()['tokens_minute']: raise CloudError('This question and context exceed the workspace request budget. Shorten the question or start a new chat.')
    ident=record_start(reserve); usage={}
    try:
        with httpx.Client(timeout=httpx.Timeout(120,connect=10),follow_redirects=False,trust_env=False) as client:
            with client.stream('POST',URL,json=body,headers={'Authorization':'Bearer '+key()}) as response:
                record_headers(ident,response); check(response)
                if not callback:
                    response.read(); data=response.json(); usage=usage_metadata(data.get('usage'))
                    text=data['choices'][0]['message'].get('content') or ''
                else:
                    pieces=[]; done=False
                    for line in response.iter_lines():
                        if not line.startswith('data:'): continue
                        part=line[5:].strip()
                        if part=='[DONE]': done=True; break
                        data=json.loads(part)
                        if 'error' in data: raise CloudError('Groq stream returned an error.')
                        raw=data.get('usage') or (data.get('x_groq') or {}).get('usage')
                        if raw: usage=usage_metadata(raw)
                        for choice in data.get('choices',[]):
                            content=(choice.get('delta') or {}).get('content')
                            if isinstance(content,str) and content: pieces.append(content); callback(content)
                    if not done: raise CloudError('Groq stream ended early. Please retry manually.')
                    text=''.join(pieces)
                if not isinstance(text,str) or not text.strip(): raise CloudError('Groq returned an empty answer. Try a shorter question.')
                return text.strip(),usage
    except CloudError: raise
    except (httpx.HTTPError,ValueError,KeyError,IndexError,TypeError) as exc:
        # Never echo raw exception bodies/URLs or headers to users.
        raise CloudError('Groq connection or response failed. Check internet access and try again.') from exc
    finally:
        record_usage(ident,usage)
