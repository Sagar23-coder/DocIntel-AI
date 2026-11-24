"""Fail-closed pre-launch checks. Run in the project's clean venv, not on live data.
No report contains secret values. Independent tools require network / installation.
"""
from pathlib import Path
import os, shutil, subprocess, sys, tempfile, json
ROOT=Path(__file__).resolve().parents[1]

def run(args,cwd=ROOT,env=None):
    print('CHECK:',args[0].split(os.sep)[-1],flush=True)
    try:
        return subprocess.run(args,cwd=cwd,env=env,check=False,timeout=600).returncode==0
    except (OSError,subprocess.TimeoutExpired):
        print('BLOCKED: required tool unavailable or timed out.',flush=True);return False

def main():
    # Do not forward application credentials to external package/scanner processes.
    env={k:v for k,v in os.environ.items() if not k.startswith('DOCINTEL_') and not any(x in k.upper() for x in ('GROQ','API_KEY','TOKEN','PASSWORD','SECRET'))}
    py=sys.executable
    results={}
    results['tracked and staged source scan']=run([py,'scripts/check_repository.py','--tracked'],env=env) and run([py,'scripts/check_repository.py','--staged'],env=env)
    gitleaks=shutil.which('gitleaks')
    if not gitleaks:
        print('BLOCKED: install Gitleaks from https://github.com/gitleaks/gitleaks/releases and add it to PATH.')
        results['independent source and Git history scan']=False
    else:
        try:
            # Scan a copy of Git-tracked and non-ignored source; never send or inspect local .env values in a report.
            with tempfile.TemporaryDirectory(prefix='docintel-source-') as td:
                names=subprocess.check_output(['git','ls-files','--cached','--others','--exclude-standard','-z'],cwd=ROOT,env=env).split(b'\0')
                from check_repository import blocked
                for raw in names:
                    if not raw:continue
                    name=os.fsdecode(raw);src=ROOT/name
                    if blocked(name) or src.is_symlink():raise ValueError('Private or unsafe tracked file')
                    if src.is_file():
                        target=Path(td)/name;target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(src,target)
                tree=run([gitleaks,'dir','--redact=100','--no-banner',td],env=env)
            history=run([gitleaks,'git','--redact=100','--no-banner','--log-opts=--all',str(ROOT)],env=env)
            results['independent source and Git history scan']=tree and history
        except (OSError,ValueError,subprocess.CalledProcessError):results['independent source and Git history scan']=False
    npm=shutil.which('npm.cmd' if os.name=='nt' else 'npm')
    lock=ROOT/'frontend/package-lock.json'
    if not lock.is_file() or not npm:
        print('BLOCKED: generate a real npm lockfile using the launcher before release.')
        results['npm audit']=False
    else:
        results['npm audit']=run([npm,'audit','--audit-level=high'],ROOT/'frontend',env)
    results['Python dependency audit']=run([py,'-m','pip_audit','-r','backend/requirements.txt'],env=env)
    results['Python dependency consistency']=run([py,'-m','pip','check'],env=env)
    results['backend regression tests']=run([py,'-m','pytest','-q'],ROOT/'backend',env)
    print('\nRelease gates:')
    for name,ok in results.items():print(('PASS' if ok else 'BLOCKED')+' — '+name)
    if not all(results.values()):
        print('Do not publish/deploy until the blocked gates are resolved. Never use npm audit fix --force automatically.')
        return 1
    print('Automated gates passed. Complete the live deployment checklist and manual security review as well.')
    return 0
if __name__=='__main__':raise SystemExit(main())
