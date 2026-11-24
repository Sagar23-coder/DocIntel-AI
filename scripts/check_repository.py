"""Check source/staged files for common secrets and private artifacts; never print values.
This is a heuristic safety net, not a substitute for a real security/secret audit.
"""
import argparse, re, subprocess, sys
from pathlib import Path, PurePosixPath
ROOT=Path(__file__).resolve().parents[1]
BLOCK_DIRS={'data','uploads','logs','node_modules','dist','__pycache__','.pytest_cache','.git','checkpoints','.idea','.vscode','venv'}
BLOCK_ENDINGS=('.db','.sqlite','.sqlite3','.pem','.key','.pfx','.p12','.zip','.log','.safetensors','.bin','.pt','.pth','.gguf')
PATTERNS={
    'Groq API token':re.compile(rb'gsk_' + rb'[A-Za-z0-9_-]{20,}'),
    'OpenAI-style API token':re.compile(rb'sk-' + rb'(?:proj-)?[A-Za-z0-9_-]{24,}'),
    'GitHub token':re.compile(rb'(?:gh[pousr]_' + rb'[A-Za-z0-9]{20,}|github_pat_' + rb'[A-Za-z0-9_]{20,})'),
    'Google API token':re.compile(rb'AIza' + rb'[A-Za-z0-9_-]{35}'),
    'Anthropic API token':re.compile(rb'sk-ant-' + rb'[A-Za-z0-9_-]{24,}'),
    'AWS access key':re.compile(rb'(?:AKIA|ASIA)' + rb'[A-Z0-9]{16}'),
    'Credential-bearing database URL':re.compile(rb'(?:postgres(?:ql)?|mysql|mongodb(?:\+srv)?|redis)://[^\s/:@]+:[^\s/@]+@',re.I),
    'Private key':re.compile(rb'-----BEGIN (?:[A-Z ]+ )?PRIVATE KEY-----'),
    'Personal Windows home path':re.compile(rb'[A-Za-z]:\\Users\\[^\\\s\"\']+\\',re.I),
    'Personal Linux home path':re.compile(rb'/home/[^/\s\"\']+/[^\s\"\']+',re.I),
}
# Avoid the scanner matching its own regular expressions.
SELF='scripts/check_repository.py'

def git(*args): return subprocess.check_output(['git',*args],cwd=ROOT)

def blocked(name):
    p=PurePosixPath(name);parts=p.parts
    if any(x.lower() in BLOCK_DIRS or x.lower().startswith('.venv') for x in parts[:-1]): return True
    n=p.name.lower()
    if (n=='.env' or n.startswith('.env.')) and n!='.env.example': return True
    if n in {'credentials.json','secrets.json','thumbs.db','.ds_store'}: return True
    return n.endswith(BLOCK_ENDINGS) or re.search(r'\.(?:sqlite3?|db)-',n) is not None

def main():
    parser=argparse.ArgumentParser();g=parser.add_mutually_exclusive_group();g.add_argument('--staged',action='store_true');g.add_argument('--tracked',action='store_true');g.add_argument('--tree',action='store_true');args=parser.parse_args()
    if args.tree:
        names=[p.relative_to(ROOT).as_posix() for p in ROOT.rglob('*') if p.is_file() and '.git' not in p.relative_to(ROOT).parts]
    else:
        try: names=[x.decode('utf-8','surrogateescape') for x in git('diff','--cached','--name-only','--diff-filter=ACMR','-z').split(b'\0') if x] if args.staged else [x.decode('utf-8','surrogateescape') for x in git('ls-files','-z').split(b'\0') if x]
        except (subprocess.CalledProcessError,FileNotFoundError): print('Initialize Git first, or use --tree on a fresh source tree.');return 2
    findings=[];count=0
    for name in names:
        if blocked(name): findings.append((name,'Private/generated file'));continue
        if name==SELF: continue
        p=ROOT/name
        if p.is_symlink(): findings.append((name,'Symlink requires manual review'));continue
        try: raw=git('show',':'+name) if args.staged else p.read_bytes()
        except (OSError,subprocess.CalledProcessError): findings.append((name,'Unable to inspect'));continue
        if len(raw)>5_000_000: findings.append((name,'Large file requires manual review'));continue
        count+=1
        for kind,rx in PATTERNS.items():
            if rx.search(raw): findings.append((name,kind))
        if name.endswith('.env.example') and re.search(rb'(?m)^[ \t]*(?:GROQ_API_KEY|DOCINTEL_ACCESS_PASSWORD|DOCINTEL_DATA_DIR|DOCINTEL_DOMAIN)[ \t]*=[ \t]*\S+',raw): findings.append((name,'Secret template must have empty values'))
    if findings:
        for path,reason in findings: print(f'BLOCK: {path}: {reason}')
        print('Review and remove these files/values from the Git index. Secret values are not printed.');return 1
    print(f'PASS: {count} files inspected; no matching secret/private artifact patterns. Manual review still required.');return 0
if __name__=='__main__': raise SystemExit(main())
