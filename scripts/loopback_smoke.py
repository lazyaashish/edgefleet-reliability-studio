"""Optional actual loopback-only CLI/HTTP smoke; does not launch a browser."""
from contextlib import contextmanager
import http.client
import json
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from edgefleet.simulator import generate
from edgefleet.wire import encode

def request(port,path,method="GET",body=None,headers=None):
    conn=http.client.HTTPConnection("127.0.0.1",port,timeout=10)
    try:
        conn.request(method,path,body=body,headers=headers or {})
        r=conn.getresponse()
        return r.status,r.read()
    finally:
        conn.close()

def get_json(port,path,status=200,method="GET",body=None,headers=None):
    actual,raw=request(port,path,method,body,headers)
    if actual!=status:raise AssertionError(f"{method} {path}: expected {status}, got {actual}")
    return json.loads(raw)

@contextmanager
def running(db,log_path):
    # Find a loopback port. The CLI starts a fresh process using that port.
    # If another service takes it in the meantime, check startup and fail;
    # never treat an unrelated process as success.
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0))
        port=sock.getsockname()[1]
    with log_path.open("w+",encoding="utf-8") as log:
        process=subprocess.Popen([sys.executable,"-m","edgefleet","--db",str(db),"serve","--port",str(port)],cwd=ROOT,stdout=log,stderr=log)
        try:
            for _ in range(100):
                if process.poll() is not None:raise RuntimeError("local service exited before startup")
                try:
                    status,body=request(port,"/api/scenario")
                    if status==200 and process.poll() is None and json.loads(body).get("schema")=="edgefleet-scenario-v1":
                        break
                except (OSError,http.client.HTTPException):time.sleep(.1)
            else:raise RuntimeError("local service unavailable")
            yield port
        finally:
            process.terminate()
            try:process.wait(timeout=8)
            except subprocess.TimeoutExpired:process.kill();process.wait()
            if sys.exc_info()[0]:
                # This is an ephemeral synthetic local process; do not persist logs.
                print("Loopback smoke did not complete.",file=sys.stderr)

def main():
    f=json.loads((ROOT/"docs/data/fixture.json").read_bytes())
    with TemporaryDirectory() as tmp:
        db=Path(tmp)/"fleet.sqlite"
        with running(db,Path(tmp)/"service.log") as port:
            assert get_json(port,"/api/scenario")==f["scenario"]
            for path in ("/","/app.js","/evidence.mjs","/style.css","/data/fixture.json"):
                status,data=request(port,path)
                expected=ROOT/"docs"/("index.html" if path=="/" else path[1:])
                assert status==200 and data==expected.read_bytes(),path
            for frame in (f["replay_frames"][0],f["replay_frames"][25]):
                w=frame["report"]["window"]
                got=get_json(port,f"/api/investigate?device=sensor-001&start={w['start']}&end={w['end_exclusive']}&as_of={w['as_of']}")
                assert got["report"]==frame["report"] and got["trace"]==frame["trace"]
            for frame in f["label_study"]["frames"]:
                assert get_json(port,"/api/label-study?as_of="+str(frame["study"]["as_of"]))==frame
            scan=get_json(port,"/api/scan?start=0&end=240&as_of=270")
            assert scan["decision"]["state"]=="block"
            item=generate()[0]
            # A foreign hostname, Origin or fetch context must never reach the
            # application handler, even if a caller can reach this loopback port.
            payload=encode([(item.sample,item.received_tick)])
            for path,method,headers in (
                ("/api/scenario","GET",{"Host":f"unrelated.invalid:{port}"}),
                ("/","GET",{"Host":f"unrelated.invalid:{port}"}),
                ("/api/ingest","POST",{"Content-Type":"application/json","Origin":"http://unrelated.invalid"}),
                ("/api/scenario","GET",{"Sec-Fetch-Site":"cross-site"}),
            ):
                blocked=get_json(port,path,status=403,method=method,
                     body=payload if method=="POST" else None,headers=headers)
                assert blocked=={"error":"local_origin_required","synthetic":True}
            ack=get_json(port,"/api/ingest",method="POST",body=payload,headers={"Content-Type":"application/json","Origin":f"http://127.0.0.1:{port}","Sec-Fetch-Site":"same-origin"})
            assert ack["inserted"]==0 and ack["duplicates"]==1
            get_json(port,"/api/window?start=0&start=1",status=422)
            before=get_json(port,"/api/fixture-status")
            assert before["state"]=="verified_exact" and before["committed_rows"]==2870
            ops=get_json(port,"/api/operations")
            assert ops["routes"]["ingest"]["started"]==1
            assert ops["routes"]["investigate"]["outcomes"]["2xx"]==2
            assert ops["routes"]["label_study"]["outcomes"]["2xx"]==5
            assert all(g["active"]==0 for g in ops["groups"].values())
        with running(db,Path(tmp)/"restart.log") as port:
            after=get_json(port,"/api/fixture-status")
            assert after["state"]=="verified_exact" and after["committed_rows"]==2870
            assert get_json(port,"/api/label-study?as_of=91")==f["label_study"]["frames"][-1]
            assert get_json(port,"/api/scan?start=0&end=240&as_of=270")==scan
            restarted=get_json(port,"/api/operations")
            assert restarted["routes"]["investigate"]["started"]==0
            assert all(g["active"]==0 for g in restarted["groups"].values())
    print("Loopback smoke passed: 5 assets, 2 traces, 5 label frames, scan, duplicate POST, strict query, 4 rejected foreign-origin requests, and exact receiver after process restart.")

if __name__=="__main__":
    main()
