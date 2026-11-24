"""Start the compiled app on loopback; open browser once the server is ready."""
import os, socket, subprocess, sys, time, webbrowser
from pathlib import Path
from urllib.request import urlopen
from urllib.error import HTTPError, URLError

ROOT=Path(__file__).resolve().parents[1]
URL='http://127.0.0.1:8000'

def main():
    with socket.socket() as sock:
        try: sock.bind(('127.0.0.1',8000))
        except OSError:
            print('Port 8000 is in use. Stop the previous DocIntel server first.');return 1
    if not (ROOT/'frontend/dist/index.html').is_file():
        print('Frontend build is missing. Run the Windows launcher.');return 1
    env={**os.environ,'DOCINTEL_DEPLOYMENT':'local','DOCINTEL_ALLOWED_HOSTS':''}
    cmd=[sys.executable,'-m','uvicorn','app.main:app','--host','127.0.0.1','--port','8000','--workers','1','--no-access-log','--no-server-header','--no-proxy-headers','--limit-concurrency','64']
    proc=subprocess.Popen(cmd,cwd=ROOT/'backend',env=env)
    try:
        deadline=time.monotonic()+30
        while time.monotonic()<deadline and proc.poll() is None:
            try:
                with urlopen(URL+'/api/health',timeout=1) as r:
                    if r.status==200: break
            except HTTPError as e:
                if e.code==401: break
            except (URLError,TimeoutError,OSError): pass
            time.sleep(.3)
        else:
            print('Workspace did not become ready. Review startup errors.');return 1
        print('Open '+URL+' (Ctrl+C to stop).')
        webbrowser.open(URL)
        return proc.wait()
    except KeyboardInterrupt: return 0
    finally:
        if proc.poll() is None:
            proc.terminate()
            try: proc.wait(timeout=8)
            except subprocess.TimeoutExpired: proc.kill();proc.wait()
if __name__=='__main__': raise SystemExit(main())
