import asyncio
import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from tempfile import TemporaryDirectory
from pathlib import Path
from unittest.mock import patch
from dataclasses import replace
from fastapi.testclient import TestClient
from edgefleet.api import create_app
from edgefleet.operations import Limits, Operations, AdmissionMiddleware, valid_query
from edgefleet.scenario import Scenario
from edgefleet.simulator import generate
from edgefleet.store import Store
from edgefleet.wire import encode


class OperationsTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory()
        self.store=Store(Path(self.tmp.name)/"fleet.sqlite")
        self.scenario=Scenario(devices=4,ticks=150)
        self.app=create_app(self.store,self.scenario,limits=Limits(analysis=1,ingest=1,status=1))
        self.rows=[(x.sample,x.received_tick) for x in generate(devices=4,ticks=150)]
    def tearDown(self):
        self.tmp.cleanup()

    def snapshot(self,client):
        return client.get("/api/operations").json()
    def reconcile(self,stats):
        for r in stats["routes"].values():
            self.assertEqual(r["started"],r["completed"]+r["in_flight"])
            self.assertEqual(r["completed"],sum(r["outcomes"].values()))
            self.assertEqual(r["completed"],sum(r["duration_buckets"].values()))
        for name,g in stats["groups"].items():
            self.assertLessEqual(g["active"],g["limit"])
            self.assertLessEqual(g["peak"],g["limit"])

    def test_analysis_saturation_preserves_ingest_and_status_capacity(self):
        entered=Event()
        release=Event()
        original=self.store.window_snapshot
        def delayed(*args):
            entered.set()
            if not release.wait(5): raise RuntimeError("test barrier expired")
            return original(*args)
        with patch.object(self.store,"window_snapshot",side_effect=delayed),TestClient(self.app,base_url="http://127.0.0.1:8765") as client,ThreadPoolExecutor(max_workers=1) as pool:
            first=pool.submit(client.get,"/api/scan")
            try:
                self.assertTrue(entered.wait(3))
                busy=client.get("/api/window")
                self.assertEqual(busy.status_code,503)
                self.assertEqual(busy.json(),{"error":"local_service_busy","synthetic":True})
                self.assertEqual(busy.headers["retry-after"],"1")
                self.assertEqual(client.get("/api/fixture-status").status_code,200)
                self.assertEqual(client.post("/api/ingest",content=encode(self.rows[:20]),
                                      headers={"Content-Type":"application/json"}).status_code,200)
                s=self.snapshot(client)
                self.assertEqual(s["groups"]["analysis"]["active"],1)
                self.assertEqual(s["routes"]["scan"]["in_flight"],1)
                self.assertEqual(s["routes"]["window"]["busy"],1)
                self.assertEqual(s["routes"]["window"]["started"],0)
                self.reconcile(s)
            finally:
                release.set()
            self.assertEqual(first.result(timeout=8).status_code,200)
            self.assertEqual(client.get("/api/window").status_code,200)
            s=self.snapshot(client)
            self.assertEqual(s["groups"]["analysis"]["active"],0)
            self.assertEqual(s["groups"]["analysis"]["peak"],1)
            self.assertEqual(s["routes"]["window"]["outcomes"]["2xx"],1)
            self.reconcile(s)

    def test_ingest_saturation_does_not_read_second_body_or_mutate_store(self):
        entered=Event()
        release=Event()
        original=self.store.ingest
        def delayed(rows):
            entered.set()
            if not release.wait(5): raise RuntimeError("test barrier expired")
            return original(rows)
        with patch.object(self.store,"ingest",side_effect=delayed),TestClient(self.app,base_url="http://127.0.0.1:8765") as client,ThreadPoolExecutor(max_workers=1) as pool:
            headers={"Content-Type":"application/json"}
            first=pool.submit(client.post,"/api/ingest",content=encode(self.rows[:20]),headers=headers)
            try:
                self.assertTrue(entered.wait(3))
                second=client.post("/api/ingest",content=encode(self.rows[20:40]),headers=headers)
                self.assertEqual(second.status_code,503)
                self.assertEqual(client.get("/api/window").status_code,200)
                self.assertEqual(self.store.fixture_status()["committed_rows"],0)
                self.assertEqual(self.snapshot(client)["routes"]["ingest"]["busy"],1)
            finally:
                release.set()
            self.assertEqual(first.result(timeout=8).status_code,200)
            self.assertEqual(client.post("/api/ingest",content=encode(self.rows[20:40]),headers=headers).status_code,200)
            self.assertEqual(len(self.store.snapshot()),len({s.key for s,_ in self.rows[:40]}))
            self.reconcile(self.snapshot(client))

    def test_aborted_and_validation_requests_release_capacity(self):
        with TestClient(self.app,raise_server_exceptions=False,base_url="http://127.0.0.1:8765") as c:
            with patch.object(self.store,"window_snapshot",side_effect=RuntimeError("private synthetic diagnostic")):
                response=c.get("/api/window")
                self.assertEqual(response.status_code,500)
                self.assertNotIn("private synthetic diagnostic",response.text)
            self.assertEqual(c.get("/api/window?start=90&end=1").status_code,422)
            self.assertEqual(c.get("/api/window").status_code,200)
            self.assertEqual(c.post("/api/ingest",content=b"private synthetic invalid body",headers={"Content-Type":"application/json"}).status_code,422)
            for i in range(10):
                c.get("/api/not-a-route-"+str(i))
            s=self.snapshot(c)
            self.assertEqual(s["routes"]["window"]["outcomes"],
                             {"2xx":1,"3xx":0,"4xx":1,"5xx":0,"aborted":1})
            self.assertEqual(s["routes"]["ingest"]["outcomes"]["4xx"],1)
            self.assertNotIn("private",json.dumps(s))
            self.assertNotIn("not-a-route",json.dumps(s))
            self.assertEqual(s,self.snapshot(c)) # observer endpoint exempt
            self.reconcile(s)
        with TestClient(create_app(self.store,self.scenario),base_url="http://127.0.0.1:8765") as c:
            self.assertEqual(sum(x["started"] for x in self.snapshot(c)["routes"].values()),0)

    def test_conflict_and_retry_response_outcomes(self):
        with TestClient(self.app,base_url="http://127.0.0.1:8765") as c:
            headers={"Content-Type":"application/json"}
            row=self.rows[0]
            self.assertEqual(c.post("/api/ingest",content=encode([row]),headers=headers).status_code,200)
            bad=(replace(row[0],confidence=.1),row[1])
            self.assertEqual(c.post("/api/ingest",content=encode([bad]),headers=headers).status_code,409)
            import sqlite3
            with patch.object(self.store,"ingest",side_effect=sqlite3.OperationalError("fixture locked")):
                self.assertEqual(c.post("/api/ingest",content=encode([row]),headers=headers).status_code,503)
            p=self.snapshot(c)["routes"]["ingest"]
            self.assertEqual(p["outcomes"],{"2xx":1,"3xx":0,"4xx":1,"5xx":1,"aborted":0})
            self.assertEqual(p["busy"],0)

    def test_asgi_reject_before_read_and_abort_after_send(self):
        ops=Operations(Limits(1,1,1))
        scope={"type":"http","method":"POST","path":"/api/ingest"}
        async def recv():
            self.fail("busy rejection must not read body")
        messages=[]
        async def send(m): messages.append(m)
        async def app(s,r,send):
            self.fail("busy rejection must not call app")
        self.assertTrue(ops.acquire("ingest","ingest"))
        asyncio.run(AdmissionMiddleware(app,ops)(scope,recv,send))
        self.assertEqual(messages[0]["status"],503)
        ops.finish("ingest","ingest",None,0)
        async def broken(s,r,send):
            await send({"type":"http.response.start","status":200,"headers":[]})
            raise RuntimeError("simulated")
        with self.assertRaises(RuntimeError):
            asyncio.run(AdmissionMiddleware(broken,ops)(scope,recv,send))
        s=ops.snapshot()
        self.assertEqual(s["routes"]["ingest"]["outcomes"]["aborted"],2)
        self.assertEqual(s["routes"]["ingest"]["busy"],1)
        self.reconcile(s)

    def test_query_ambiguity_rejected_before_database_read(self):
        with TestClient(self.app,base_url="http://127.0.0.1:8765") as c,patch.object(self.store,"window_snapshot") as read:
            for query in ("start=0&start=1","start=0&%73tart=1","start=0&typo=1","start=%FF",
                          "start=%GG","start","start=0&end=1&as_of=1&extra=2","start="+"1"*1024):
                r=c.get("/api/window?"+query)
                self.assertEqual(r.status_code,422,query[:40])
                self.assertEqual(r.json()["error"],"invalid_or_ambiguous_query")
            read.assert_not_called()
            self.assertEqual(self.snapshot(c)["routes"]["window"]["outcomes"]["4xx"],8)
        self.assertTrue(valid_query("investigate",b"device=sensor-001&start=0&end=1&as_of=1"))
        self.assertFalse(valid_query("ingest",b"ignored=true"))
        self.assertFalse(valid_query("window",b"start=\xff"))

    def test_cancelled_downstream_releases_admission(self):
        ops=Operations(Limits(1,1,1))
        scope={"type":"http","method":"GET","path":"/api/window"}
        async def cancelled(s,r,send):
            raise asyncio.CancelledError()
        async def recv(): return {}
        async def send(m): pass
        with self.assertRaises(asyncio.CancelledError):
            asyncio.run(AdmissionMiddleware(cancelled,ops)(scope,recv,send))
        s=ops.snapshot()
        self.assertEqual(s["routes"]["window"]["outcomes"]["aborted"],1)
        self.assertEqual(s["groups"]["analysis"]["active"],0)
        self.assertTrue(ops.acquire("scan","analysis"))

    def test_default_two_slot_contention_demo(self):
        from edgefleet.operations_demo import run
        result=run()
        self.assertEqual(result["analysis_requests_rejected_busy"],10)
        self.assertEqual(result["while_busy"]["groups"]["analysis"]["active"],2)
        self.assertEqual(result["after_release"]["groups"]["analysis"]["active"],0)
        self.assertEqual(result["committed_unique_rows"],590)

    def test_histogram_boundaries(self):
        ops=Operations()
        for ms in (0,1,1.01,10,10.01,500,10000,10000.1):
            self.assertTrue(ops.acquire("scan","analysis"))
            ops.finish("scan","analysis",200,round(ms*1_000_000))
        result=ops.snapshot()
        self.assertEqual(result["routes"]["scan"]["duration_buckets"],{
            "le_1":2,"gt_1_le_10":2,"gt_10_le_50":1,
            "gt_50_le_100":0,"gt_100_le_500":1,"gt_500_le_1000":0,
            "gt_1000_le_5000":0,"gt_5000_le_10000":1,"gt_10000":1})
        self.reconcile(result)


if __name__=="__main__": unittest.main()
