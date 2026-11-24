"""Explicit, editable saved memory. Conversation history is stored separately."""
import re
from . import store
SAVE = re.compile(r'^\s*(?:please\s+)?(?:remember(?:\s+that)?|yaad rakhna(?: ki)?|yaad rakho(?: ki)?)\s*[:,-]?\s+(.+)$',re.I|re.S)

def enabled():
    return store.GUEST_DB.get() is None and store.setting('memory_enabled','true')=='true'

def items():
    with store.db() as c:
        return [dict(r) for r in c.execute('SELECT id,text,created FROM saved_memory ORDER BY id DESC')]

def add(text):
    text=text.strip()
    if not 1<=len(text)<=1000: raise ValueError('Memory must contain 1–1000 characters.')
    if not enabled(): raise ValueError('Saved memory is disabled.')
    with store.db() as c:
        if c.execute('SELECT COUNT(*) FROM saved_memory').fetchone()[0]>=100: raise ValueError('Saved memory limit reached.')
        c.execute('INSERT OR IGNORE INTO saved_memory(text) VALUES(?)',(text,))
        return dict(c.execute('SELECT id,text,created FROM saved_memory WHERE text=?',(text,)).fetchone())

def remove(ident):
    with store.db() as c: c.execute('DELETE FROM saved_memory WHERE id=?',(ident,))
    store.set_setting('cross_chat_recall','false')

def clear():
    with store.db() as c: c.execute('DELETE FROM saved_memory')
    store.set_setting('cross_chat_recall','false')

def context(question):
    if not enabled(): return []
    tokens=set(re.findall(r'\w+',question.casefold()))
    all_items=items()
    ranked=sorted(all_items,key=lambda m:len(tokens & set(re.findall(r'\w+',m['text'].casefold()))),reverse=True)
    # Include a bounded selection of explicit user memories, never arbitrary document text.
    selected=[]; size=0
    for m in ranked[:12]:
        if size+len(m['text'])>1200:break
        selected.append(m['text']);size+=len(m['text'])
    return selected

# Cross-chat recall is selective: explicit personal/previous-chat questions only.
RECALL=re.compile(r'\b(?:previous (?:chat|conversation)|earlier (?:chat|conversation)|last (?:chat|time)|what did (?:i|we) (?:say|discuss|tell|decide)|do you remember|what (?:is|was|are) my (?:name|preference|favorite|favourite|project|goal|language|job|plan)|(?:mera|meri|mere) (?:naam|project|pasand)|pichl[ie] (?:chat|baat))\b',re.I)

def recall(question,session):
    if not enabled() or store.setting('cross_chat_recall','true')!='true' or not RECALL.search(question): return []
    from .retrieval import tokenize
    q=set(tokenize(question))-{'what','is','was','are','my','did','i','we','the','a','an','you','me','do','say','tell','remember','previous','chat','conversation','earlier','last','time'}
    with store.db() as c:
        rows=c.execute('SELECT question,result FROM research_turns WHERE session<>? ORDER BY id DESC LIMIT 200',(session,)).fetchall()
    import json
    ranked=[]
    for r in rows:
        d=json.loads(r['result']); text=r['question']
        if d.get('route')!='general' or d.get('answer_status')=='memory_action' or not text.strip():continue
        score=len(q & set(tokenize(text)))
        if score or (not q and not ranked): ranked.append((score,{'user_message':text[:300],'assistant_message':str(d.get('answer') or '')[:400]}))
    ranked.sort(key=lambda x:x[0],reverse=True)
    return [x[1] for x in ranked[:4]]
