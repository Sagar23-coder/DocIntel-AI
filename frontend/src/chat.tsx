import React from 'react';
import {BookOpen, Copy, FileText, PanelRight, Activity, Sparkles} from 'lucide-react';
import {Timeline,type Trace} from './intelligence';
export type ChatHit={id:number;document_id:string;name:string;page:number|null;text:string;score:number;rerank_score?:number};
export type ChatResult={query:string;route?:'general'|'document';mode:string;hits:ChatHit[];answer?:string|null;citations?:number[];answer_status?:string;trace?:Trace[];total_ms?:number;coverage?:{selected:number;total:number}};
// Render a deliberately small safe Markdown subset. No HTML, remote images, or scripts are evaluated.
function Inline({text,hit,openDoc}:{text:string;hit?:ChatResult;openDoc?:(id:string,chunk?:number)=>void}){
 return <>{text.split(/(\[\d+\]|\*\*[^*]+\*\*|`[^`]+`|\*[^*]+\*)/g).map((p,i)=>{const m=p.match(/^\[(\d+)\]$/);const id=m?Number(m[1]):0;const h=hit?.citations?.includes(id)?hit.hits[id-1]:undefined;
 if(h&&openDoc)return <button className="citation" title={h.name} key={i} onClick={()=>openDoc(h.document_id,h.id)}>{p}</button>;
 if(p.startsWith('**')&&p.endsWith('**'))return <strong key={i}>{p.slice(2,-2)}</strong>;
 if(p.startsWith('`')&&p.endsWith('`'))return <code key={i}>{p.slice(1,-1)}</code>;
 if(p.startsWith('*')&&p.endsWith('*'))return <em key={i}>{p.slice(1,-1)}</em>;
 return <React.Fragment key={i}>{p}</React.Fragment>})}</>
}
export function Markdown({text,hit,openDoc}:{text:string;hit?:ChatResult;openDoc?:(id:string,chunk?:number)=>void}){
 const copy=(s:string)=>navigator.clipboard.writeText(s).catch(()=>{});
 return <div className="chat-markdown">{text.split(/(```[\s\S]*?(?:```|$))/g).filter(Boolean).map((part,i)=>{
 if(part.startsWith('```')){const raw=part.slice(3).replace(/```$/,'');const nl=raw.indexOf('\n');const lang=nl>=0?raw.slice(0,nl):'';const code=nl>=0?raw.slice(nl+1):raw;return <div className="code-card" key={i}><div><span>{lang||'code'}</span><button className="text-btn" onClick={()=>copy(code)}><Copy size={13}/> Copy code</button></div><pre><code>{code}</code></pre></div>}
 return <React.Fragment key={i}>{part.split('\n').map((line,j)=>{if(!line.trim())return <div className="paragraph-gap" key={j}/>;const heading=line.match(/^#{1,6}\s+(.+)/);const bullet=line.match(/^\s*[-*]\s+(.+)/);const numbered=line.match(/^\s*(\d+)\.\s+(.+)/);const content=heading?.[1]??bullet?.[1]??numbered?.[2]??line;return heading?<h3 key={j}><Inline text={content} hit={hit} openDoc={openDoc}/></h3>:<div key={j} className={bullet||numbered?'md-list-line':'md-line'}>{bullet?'• ':numbered?numbered[1]+'. ':''}<Inline text={content} hit={hit} openDoc={openDoc}/></div>})}</React.Fragment>})}</div>
}
export function ChatTurn({turn,openDoc,copy}:{turn:ChatResult;openDoc:(id:string,chunk?:number)=>void;copy:(s:string)=>void}){
 const grounded=turn.route==='document'||(!turn.route&&turn.hits.length>0);
 return <article className="chat-turn"><div className="user-message"><div>{turn.query}</div></div><div className="assistant-message"><div className="assistant-mark"><Sparkles size={16}/></div><div className="assistant-content"><div className="assistant-heading"><b>docintel.</b><span>{turn.answer_status==='memory_action'?'Saved memory':grounded?'Document intelligence':'General AI'}</span></div><Markdown text={turn.answer??'Retrieved '+turn.hits.length+' passages.'} hit={turn} openDoc={openDoc}/>{grounded&&turn.hits.length>0&&<details className="chat-evidence"><summary><BookOpen size={15}/> {turn.citations?.length?`${turn.citations.length} cited source passage(s)`:`${turn.hits.length} retrieved excerpts`} <span>View evidence</span></summary>{turn.hits.map((h,i)=><div className="chat-source" key={h.document_id+'-'+h.id}><button onClick={()=>openDoc(h.document_id,h.id)}><FileText size={15}/><span>[{i+1}] {h.name}{h.page?` · p. ${h.page}`:''}</span><PanelRight size={14}/></button><p>{h.text.slice(0,350)}{h.text.length>350?'…':''}</p></div>)}</details>}<div className="chat-actions"><button className="icon-btn" title="Copy answer" aria-label="Copy answer" onClick={()=>copy(turn.answer??'')}><Copy size={15}/></button>{turn.total_ms!=null&&<span>{(turn.total_ms/1000).toFixed(2)} s</span>}{grounded&&<span>{turn.answer_status==='citation_ids_valid'?'Citation IDs checked · verify evidence': 'Evidence may be insufficient'}</span>}</div>{!!turn.trace?.length&&<details className="chat-trace"><summary><Activity size={13}/> Processing details</summary><Timeline trace={turn.trace}/></details>}</div></div></article>
}
