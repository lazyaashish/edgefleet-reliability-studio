"""Independent deterministic delayed-label study tests, actual SQL and API."""
import sqlite3
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from dataclasses import fields,replace
from collections import Counter
from unittest.mock import patch
from fastapi.testclient import TestClient
from edgefleet.labels import LabelStore,Prediction,Label,seed_study,report,generate_study
from edgefleet.model import LABELS
from edgefleet.store import Store,Conflict
from edgefleet.scenario import Scenario,seed
from edgefleet.api import create_app

class LabelStudyTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory()
        self.path=Path(self.tmp.name)/"fleet.sqlite"
        self.store=LabelStore(self.path)
    def tearDown(self):self.tmp.cleanup()
    def test_two_streams_committed_and_replayed_without_effects(self):
        self.assertNotIn("truth",{f.name for f in fields(Prediction)})
        self.assertNotIn("prediction",{f.name for f in fields(Label)})
        self.assertEqual(seed_study(self.store),dict(prediction_inserted=240,prediction_duplicates=0,label_inserted=240,label_duplicates=0))
        before=report(self.store,91)
        restarted=LabelStore(self.path)
        self.assertEqual(seed_study(restarted),dict(prediction_inserted=0,prediction_duplicates=240,label_inserted=0,label_duplicates=240))
        self.assertEqual(restarted.counts(),{"predictions":240,"labels":240})
        self.assertEqual(report(restarted,91),before)
        with sqlite3.connect(self.path) as c:
            for table,absent in (("label_study_predictions","truth"),("label_study_truth","prediction")):
                cols={r[1] for r in c.execute(f"PRAGMA table_info({table})")}
                self.assertNotIn(absent,cols)
    def test_independent_asof_join_oracle_and_bounds(self):
        seed_study(self.store)
        # Independent schedule, not generator or store records, for every
        # expected identity and every cutoff around the late-label boundary.
        states=[]
        for cutoff in range(59,94):
            with self.subTest(cutoff=cutoff):
                r=report(self.store,cutoff)
                cohorts={"baseline":Counter(),"candidate":Counter()}
                expected_entries=[]
                for d in range(4):
                    v="candidate" if d%2 else "baseline"
                    for t in range(60):
                        # Expected receipt clocks are independently specified.
                        pr=t+int(t%4==0)
                        is_wrong=t%(5 if d%2 else 20)==0
                        lr=80+t//5 if d%2 and is_wrong else t+2
                        p=pr<=cutoff;y=lr<=cutoff
                        status="joined" if p and y else "prediction_only" if p else "label_only" if y else "neither"
                        cohorts[v][status]+=1
                        if p and y:cohorts[v]["wrong" if is_wrong else "correct"]+=1
                        expected_entries.append((f"sensor-{d:03}",t,status,pr if p else None,lr if y else None))
                self.assertEqual([(x["device"],x["sequence"],x["status"],x["prediction_receipt"],x["label_receipt"]) for x in r["entries"]],expected_entries)
                for e in r["entries"]:
                    if e["label_receipt"] is None:self.assertIsNone(e["truth"])
                    if e["prediction_receipt"] is None:
                        self.assertIsNone(e["prediction"]);self.assertIsNone(e["confidence"])
                for v,c in r["cohorts"].items():
                    oracle=cohorts[v]
                    for k in ("joined","prediction_only","label_only","neither","correct","wrong"):self.assertEqual(c[k],oracle[k])
                    self.assertEqual(sum(c[k] for k in ("joined","prediction_only","label_only","neither")),120)
                    self.assertEqual(sum(sum(row.values()) for row in c["confusion"].values()),c["joined"])
                    self.assertAlmostEqual(c["expected_correctness_bounds"]["lower"],c["correct"]/120)
                    self.assertAlmostEqual(c["expected_correctness_bounds"]["upper"],(c["correct"]+120-c["joined"])/120)
                # Actual eventual synthetic correctness lies inside every cutoff's interval.
                low,high=r["comparison"]["expected_correctness_drop_bounds"].values()
                self.assertLessEqual(low,.15+1e-12)
                self.assertGreaterEqual(high,.15-1e-12)
                states.append(r["decision"]["state"])
        early=report(self.store,63);late=report(self.store,91)
        self.assertEqual(early["cohorts"]["baseline"]["observed_accuracy"],.95)
        self.assertEqual(early["cohorts"]["candidate"]["observed_accuracy"],1)
        self.assertEqual(early["cohorts"]["candidate"]["joined"],96)
        self.assertEqual(early["cohorts"]["candidate"]["expected_correctness_bounds"],{"lower":.8,"upper":1})
        self.assertEqual(early["decision"]["state"],"hold")
        self.assertEqual(report(self.store,85)["decision"]["state"],"hold") # 5pp lower bound equality
        self.assertEqual(late["cohorts"]["candidate"]["observed_accuracy"],.8)
        self.assertEqual(late["cohorts"]["candidate"]["high_confidence_wrong"],24)
        self.assertEqual(late["decision"],{"state":"block","evidence_gaps":[],"advisory_only":True})
        self.assertIn("hold",states);self.assertIn("block",states)
    def test_label_first_missing_and_replay_preserve_original_receipt(self):
        a=Label("sensor-000",0,"normal",5)
        b=Prediction("sensor-000",0,"normal",.8,70)
        self.store.ingest([a]);self.store.ingest([b])
        before=report(self.store,63)
        e=before["entries"][0]
        self.assertEqual(e["status"],"label_only");self.assertIsNone(e["prediction"])
        self.assertEqual(before["cohorts"]["baseline"]["observed_accuracy"],None)
        self.store.ingest([replace(a,received_tick=8),replace(b,received_tick=71)])
        e=report(self.store,70)["entries"][0]
        self.assertEqual((e["status"],e["label_receipt"],e["prediction_receipt"]),("joined",5,70))
        self.assertEqual(report(self.store,63)["entries"][0],before["entries"][0])
    def test_mixed_batch_conflict_and_invalid_tail_atomic(self):
        existing=Label("sensor-000",0,"warm",5)
        self.store.ingest([existing])
        new=Prediction("sensor-001",1,"normal",.9,1)
        for tail,exc in [(replace(existing,truth="humid"),Conflict),(Label("foreign",0,"warm",0),ValueError),
                         (Prediction("sensor-000",0,"normal",True,0),ValueError)]:
            with self.subTest(tail=tail),self.assertRaises(exc):self.store.ingest([new,tail])
            self.assertEqual(self.store.counts(),{"predictions":0,"labels":1})
        self.assertEqual(self.store.ingest([new])["prediction_inserted"],1)
        changed=replace(new,prediction="warm")
        with self.assertRaises(Conflict):self.store.ingest([Label("sensor-001",1,"normal",2),changed])
        self.assertEqual(self.store.counts(),{"predictions":1,"labels":1})
        with self.assertRaises(ValueError):self.store.ingest([new]*1001)
    def test_coverage_and_drop_bound_exact_equality(self):
        # A new hand-built all-correct scenario: six missing candidate
        # labels, exactly 95% joined per device. Even pessimistic drop is
        # exactly 5pp, not above; the illustrative policy permits REVIEW.
        events=[]
        for d in range(4):
            for t in range(60):
                k=f"sensor-{d:03}";truth=LABELS[t%3]
                events.append(Prediction(k,t,truth,.8,t))
                events.append(Label(k,t,truth,90 if d%2 and t<3 else t))
        self.store.ingest(events)
        r=report(self.store,63)
        self.assertEqual(r["cohorts"]["candidate"]["min_device_join_coverage"],.95)
        self.assertEqual(r["comparison"]["expected_correctness_drop_bounds"],{"lower":0.0,"upper":.05})
        self.assertEqual(r["decision"]["state"],"review")
        self.assertEqual(report(self.store,90)["decision"]["state"],"review")

    def test_consistent_read_while_label_writer_commits(self):
        # Trigger a real concurrent WAL writer between the two SELECTs.
        # A read transaction must keep the first statement's snapshot.
        self.store.ingest([Prediction("sensor-001",0,"normal",.8,0)])
        writer=LabelStore(self.path)
        original=self.store.connect
        outcomes=[]
        def reader_connection():
            c=original()
            def during_select(sql):
                if "SELECT device,sequence,truth,receipt FROM label_study_truth" in sql:
                    try:outcomes.append(writer.ingest([Label("sensor-001",0,"warm",1)]))
                    except Exception as error:outcomes.append(error)
            c.set_trace_callback(during_select)
            return c
        with patch.object(self.store,"connect",side_effect=reader_connection):
            snapshot=report(self.store,63)
        self.assertEqual(len(outcomes),1)
        self.assertIsInstance(outcomes[0],dict)
        self.assertEqual(outcomes[0]["label_inserted"],1)
        self.assertEqual(snapshot["cohorts"]["candidate"]["joined"],0)
        self.assertEqual(snapshot["cohorts"]["candidate"]["prediction_only"],1)
        after=report(self.store,63)
        self.assertEqual(after["cohorts"]["candidate"]["joined"],1)
        self.assertEqual(after["cohorts"]["candidate"]["wrong"],1)

    def test_existing_telemetry_v1_preserved_and_api_exact(self):
        telemetry=Store(self.path);scenario=Scenario(devices=4,ticks=150)
        seed(telemetry,scenario)
        old=telemetry.snapshot()
        with TestClient(create_app(telemetry,scenario,load_fixture=True),base_url="http://127.0.0.1:8765") as c:
            for asof in (63,80,85,88,91):
                response=c.get("/api/label-study",params={"as_of":asof})
                self.assertEqual(response.status_code,200,response.text)
                self.assertEqual(response.json(),report(self.store,asof))
            self.assertEqual(c.get("/api/label-study?as_of=63&as_of=91").status_code,422)
            self.assertEqual(c.get("/api/label-study?as_of=58").status_code,422)
            self.assertEqual(c.get("/api/label-study?as_of=9007199254740992").status_code,422)
            stats=c.get("/api/operations").json()["routes"]["label_study"]
            self.assertEqual(stats["outcomes"]["2xx"],5)
            self.assertEqual(stats["outcomes"]["4xx"],3)
            self.assertEqual(c.get("/api/fixture-status").json()["committed_rows"],590)
        self.assertEqual(telemetry.snapshot(),old)
        self.assertEqual(self.store.counts(),{"predictions":240,"labels":240})
