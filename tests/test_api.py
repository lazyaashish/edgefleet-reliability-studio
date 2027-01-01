import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from dataclasses import replace
from fastapi.testclient import TestClient
from edgefleet.api import create_app
from edgefleet.store import Store,Conflict
from edgefleet.scenario import Scenario,seed
from edgefleet.simulator import generate
from edgefleet.wire import encode,MAX_BYTES

class APITests(unittest.TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory()
        self.path=Path(self.temp.name)/"fleet.db"
        self.store=Store(self.path)
        self.scenario=Scenario(devices=4,ticks=150)
        self.client=TestClient(create_app(self.store,self.scenario),base_url="http://127.0.0.1:8765")
        self.rows=[(x.sample,x.received_tick) for x in generate(devices=4,ticks=150)]
    def tearDown(self):
        self.client.close()
        self.temp.cleanup()
    def post(self,payload):
        return self.client.post("/api/ingest",content=payload,headers={"Content-Type":"application/json"})
    def test_batch_replay_and_restart(self):
        result=self.post(encode(self.rows))
        self.assertEqual(result.status_code,200,result.text)
        self.assertEqual(result.json()["inserted"],590)
        self.assertEqual(result.json()["duplicates"],8)
        with TestClient(create_app(Store(self.path),self.scenario),base_url="http://127.0.0.1:8765") as restarted:
            result=restarted.post("/api/ingest",content=encode(reversed(self.rows)),headers={"Content-Type":"application/json"})
            self.assertEqual((result.json()["inserted"],result.json()["duplicates"]),(0,598))
            window=restarted.get("/api/window?start=100&end=135&as_of=145")
            self.assertEqual(window.status_code,200)
            # Four devices have an imbalanced observed truth mix in this
            # window. HOLD is deliberate despite an observed regression.
            self.assertEqual(window.json()["decision"]["state"],"hold")
            self.assertIn("class_mix_incomparable",window.json()["decision"]["evidence_gaps"])
            self.assertIn("latency_regression",window.json()["decision"]["regressions"])
    def test_wire_validation_and_atomicity(self):
        first=self.rows[0]
        good=encode([first])
        variants=[
            b'{"schema":"edgefleet-batch-v1","synthetic":true,"synthetic":false,"rows":[]}',
            b'{"schema":"edgefleet-batch-v1","synthetic":true,"rows":[{"sample":{"x":1,"x":2},"received_tick":0}]}',
            b'{"schema":"edgefleet-batch-v1","synthetic":true,"rows":[NaN]}',
            b'{"schema":"edgefleet-batch-v1","synthetic":true,"rows":[Infinity]}',
            good.replace(b'"synthetic":true',b'"synthetic":1'),
            b'\xff',
            good[:-1],
            b'['*5000+b']'*5000,
            encode([first,(replace(first[0],device="foreign"),first[1])]),
            good.replace(b'"confidence":',b'"unexpected":0,"confidence":'),
        ]
        for payload in variants:
            with self.subTest(payload=payload[:50]):
                self.assertEqual(self.post(payload).status_code,422)
                self.assertEqual(self.store.snapshot(),[])
        self.assertEqual(self.post(b' '*(MAX_BYTES+1)).status_code,413)
        self.assertEqual(self.post(encode([first]*1001)).status_code,413)
        self.assertEqual(self.client.post("/api/ingest",content=good,headers={"Content-Type":"text/plain"}).status_code,415)
        self.assertEqual(self.store.snapshot(),[])
    def test_conflict_api_rolls_back(self):
        a,b=self.rows[:2]
        self.assertEqual(self.post(encode([a])).status_code,200)
        bad=(replace(a[0],confidence=.1),a[1])
        self.assertEqual(self.post(encode([b,bad])).status_code,409)
        self.assertEqual(len(self.store.snapshot()),1)
    def test_experiment_identity_and_api_bounds(self):
        self.assertEqual(self.client.get("/api/scenario").json(),self.scenario.to_dict())
        self.assertEqual(self.client.get("/api/window?start=20&end=10").status_code,422)
        self.assertEqual(self.client.get("/api/window?start=0&end=10&as_of=2").status_code,422)
        with self.assertRaises(Conflict):
            create_app(Store(self.path),Scenario(seed=7,devices=4,ticks=150))
    def test_seeded_service_no_duplicate_effects(self):
        first=seed(self.store,self.scenario)
        again=seed(Store(self.path),self.scenario)
        self.assertEqual(first,{"deliveries":598,"inserted":590,"duplicates":8})
        self.assertEqual(again,{"deliveries":598,"inserted":0,"duplicates":598})
        self.assertEqual(self.client.get("/api/window?start=75&end=100&as_of=100").status_code,200)
    def test_zero_samples_is_hold(self):
        r=self.client.get("/api/window?start=0&end=100&as_of=120").json()
        self.assertIsNone(r["cohorts"]["candidate"]["metrics"]["accuracy"])
        self.assertEqual(r["decision"]["state"],"hold")

if __name__=="__main__": unittest.main()
