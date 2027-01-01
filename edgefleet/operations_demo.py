"""Reproducible, in-process contention demonstration for the real local API.

Two analysis requests are deliberately paused at storage read boundaries, so
the admission test is not dependent on machine speed. This is a synthetic
fault experiment, not stress traffic against a server or a capacity test.
"""
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier, Event
from fastapi.testclient import TestClient
from .api import create_app
from .scenario import Scenario, seed
from .store import Store
from .simulator import generate
from .wire import encode


class PausableStore(Store):
    """Only the first two analysis calls in this experiment are held."""
    def __init__(self,path):
        super().__init__(path)
        self.pause=Barrier(3)
        self.release=Event()
    def window_snapshot(self,*args):
        if not self.release.is_set():
            self.pause.wait(10)
            if not self.release.wait(10):
                raise RuntimeError("controlled demo barrier expired")
        return super().window_snapshot(*args)


def run():
    with TemporaryDirectory() as tmp:
        scenario=Scenario(devices=4,ticks=150)
        store=PausableStore(Path(tmp)/"fleet.sqlite")
        seed(store,scenario)
        first=generate(devices=4,ticks=150)[0]
        with TestClient(create_app(store,scenario),base_url="http://127.0.0.1:8765") as c,ThreadPoolExecutor(max_workers=2) as pool:
            a=pool.submit(c.get,"/api/scan")
            b=pool.submit(c.get,"/api/investigate?device=sensor-001&start=30&end=45&as_of=44")
            try:
                store.pause.wait(10)
                blocked=[c.get("/api/window").status_code for _ in range(10)]
                status=c.get("/api/fixture-status").status_code
                duplicate=c.post("/api/ingest",content=encode([(first.sample,first.received_tick)]),
                                 headers={"Content-Type":"application/json"})
                busy=c.get("/api/operations").json()
            finally:
                store.release.set()
            settled=[a.result(timeout=10).status_code,b.result(timeout=10).status_code]
            after=c.get("/api/window").status_code
            malformed=c.get("/api/window?start=0&start=1").status_code
            final=c.get("/api/operations").json()
            final_rows=store.fixture_status()["committed_rows"]

    expected=(blocked==[503]*10 and status==200 and duplicate.status_code==200
              and duplicate.json()["inserted"]==0 and duplicate.json()["duplicates"]==1
              and busy["groups"]["analysis"]["active"]==2
              and settled==[200,200] and after==200 and malformed==422 and final_rows==590
              and final["routes"]["window"]["busy"]==10
              and final["routes"]["window"]["outcomes"]["2xx"]==1
              and final["routes"]["window"]["outcomes"]["4xx"]==1
              and final["groups"]["analysis"]["active"]==0
              and final["groups"]["analysis"]["peak"]==2)
    if not expected:
        raise RuntimeError("controlled contention report differed from expected")
    return {"schema":"edgefleet-operations-demo-v1","synthetic":True,
            "analysis_requests_rejected_busy":len(blocked),
            "status_during_contention":status,"duplicate_ingest_during_contention":duplicate.json(),
            "analysis_results_after_release":settled,"subsequent_analysis_status":after,
            "ambiguous_query_status":malformed,"committed_unique_rows":final_rows,
            "while_busy":busy,"after_release":final,
            "limitations":"Controlled ASGI contention, no network, no throughput or inference claims."}


if __name__=="__main__":
    print(json.dumps(run(),indent=2,allow_nan=False))
