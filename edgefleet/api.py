"""Local-only HTTP service. No external services or device connections."""
from fastapi import FastAPI, Request, Query
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect
import sqlite3
from dataclasses import asdict
from pathlib import Path
from fastapi.staticfiles import StaticFiles
from .analytics import assess
from .trace import trace, MAX_TRACE_TICKS
from .scan import investigate as scan, plan_windows, MAX_EXPECTED_WORK
from .scenario import Scenario, initialize, seed
from .store import Store, Conflict
from .wire import decode, BadWire, TooLarge, MAX_BYTES
from .operations import Operations, Limits, AdmissionMiddleware
from .local_origin import LocalOriginMiddleware
from .labels import LabelStore,seed_study,report as label_report

def create_app(store:Store,scenario:Scenario,load_fixture=False,limits=Limits(),local_port=8765):
    initialize(store,scenario)
    label_store=LabelStore(store.path)
    if load_fixture:
        seed(store,scenario)
        seed_study(label_store)
    manifest=scenario.manifest
    app=FastAPI(title="EdgeFleet Reliability Studio",version="0.1.0",
                description="Local simulation of civilian environmental sensors; no live devices.")
    operations=Operations(limits)
    app.add_middleware(AdmissionMiddleware,operations=operations)
    # Outermost user middleware: reject foreign browser origins before admission.
    app.add_middleware(LocalOriginMiddleware,port=local_port)
    @app.get("/api/operations")
    async def get_operations():
        return operations.snapshot()
    def error(status,code):
        return JSONResponse(status_code=status,content={"error":code,"synthetic":True})
    @app.get("/api/scenario")
    def get_scenario():
        return scenario.to_dict()
    @app.get("/api/fixture-status")
    def fixture_status():
        try:
            return store.fixture_status()
        except sqlite3.OperationalError:
            return error(503,"local_store_unavailable")
    @app.get("/api/label-study")
    def label_study(as_of:int=Query(63,ge=59)):
        try:
            return label_report(label_store,as_of)
        except ValueError:
            return error(422,"invalid_label_study_cutoff")
        except sqlite3.OperationalError:
            return error(503,"local_store_unavailable")
    @app.get("/api/window")
    def window(start:int=Query(0,ge=0),end:int|None=Query(None,ge=1),as_of:int|None=Query(None,ge=0)):
        # Defaults show a settled full experiment.
        end=manifest.ticks if end is None else end
        as_of=manifest.ticks+30 if as_of is None else as_of
        try:
            if end>manifest.ticks or start>=end:
                return error(422,"invalid_window")
            return assess(store.window_snapshot(start,end,as_of),manifest,start,end,as_of)
        except ValueError:
            return error(422,"invalid_window")
        except sqlite3.OperationalError:
            return error(503,"local_store_unavailable")
    @app.get("/api/investigate")
    def investigate(device:str=Query(...,min_length=1,max_length=32),
                    start:int=Query(...,ge=0),end:int=Query(...,ge=1),
                    as_of:int=Query(...,ge=0)):
        # One database statement fixes the evidence snapshot for both report and trace.
        # This endpoint bounds the per-device trace and fleet report by window width.
        try:
            if (device not in manifest.members() or end>manifest.ticks or
                    start>=end or end-start>MAX_TRACE_TICKS):
                return error(422,"invalid_investigation")
            rows=store.window_snapshot(start,end,as_of)
            return {"schema":"edgefleet-investigation-v1","synthetic":True,
                    "report":assess(rows,manifest,start,end,as_of),
                    "trace":trace(rows,manifest,device,start,end,as_of)}
        except ValueError:
            return error(422,"invalid_investigation")
        except sqlite3.OperationalError:
            return error(503,"local_store_unavailable")
    @app.get("/api/scan")
    def scan_window(start:int=Query(0,ge=0),end:int|None=Query(None,ge=1),
                    as_of:int|None=Query(None,ge=0)):
        end=manifest.ticks if end is None else end
        as_of=manifest.ticks+30 if as_of is None else as_of
        # Reject excessive work before reading a database snapshot.
        try:
            if end>manifest.ticks or start>=end or as_of<end-1:
                return error(422,"invalid_scan_bounds")
            spans=plan_windows(start,end)
            if manifest.devices*((end-start)+sum(b-a for a,b in spans))>MAX_EXPECTED_WORK:
                return error(422,"scan_budget_exceeded")
            return scan(store.window_snapshot(start,end,as_of),manifest,start,end,as_of)
        except ValueError:
            return error(422,"invalid_or_excessive_scan")
        except sqlite3.OperationalError:
            return error(503,"local_store_unavailable")
    @app.post("/api/ingest")
    async def ingest(request:Request):
        media=request.headers.get("content-type","").split(";",1)[0].strip().lower()
        if media!="application/json": return error(415,"json_required")
        data=bytearray()
        try:
            async for part in request.stream():
                if len(data)+len(part)>MAX_BYTES:
                    return error(413,"batch_too_large")
                data.extend(part)
        except ClientDisconnect:
            return error(400,"incomplete_batch")
        try:
            rows=await run_in_threadpool(decode,bytes(data),manifest)
        except TooLarge:
            return error(413,"batch_too_large")
        except BadWire:
            return error(422,"invalid_synthetic_batch")
        try:
            result=await run_in_threadpool(store.ingest,rows)
        except Conflict:
            return error(409,"sample_identity_conflict")
        except ValueError:
            return error(422,"invalid_synthetic_batch")
        except sqlite3.OperationalError:
            return error(503,"local_store_unavailable")
        return {"schema":"edgefleet-ingest-result-v1","synthetic":True,**asdict(result)}
    assets=Path(__file__).resolve().parent.parent / "docs"
    if (assets / "index.html").is_file():
        app.mount("/",StaticFiles(directory=assets,html=True),name="dashboard")
    return app
