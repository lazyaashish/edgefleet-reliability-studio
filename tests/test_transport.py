import unittest
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
from dataclasses import replace
from fastapi.testclient import TestClient
from edgefleet.api import create_app
from edgefleet.scenario import Scenario,initialize
from edgefleet.store import Store
from edgefleet.transport import (Journal,plan,deliver,local_experiment,RetryableLoss,
                                 MAX_ATTEMPTS)
from edgefleet.wire import encode


class Reply:
    def __init__(self,status,body=None):
        self.status_code=status
        self.body=body
    def json(self): return self.body


class TransportTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory()
        self.receiver=Path(self.tmp.name)/"receiver.sqlite"
        self.journal=Path(self.tmp.name)/"outbox.sqlite"
        self.scenario=Scenario(devices=4,ticks=150)
        self.rows,self.batches=plan(self.scenario,100)
    def tearDown(self):
        self.tmp.cleanup()

    def test_actual_api_commit_loss_restart_and_independent_receiver_oracle(self):
        store=Store(self.receiver)
        first=local_experiment(store,self.scenario,self.journal,100,interrupt=True)
        self.assertEqual(first["result"],"interrupted")
        self.assertIsNone(first["receiver_verification"])
        self.assertEqual(first["acknowledged_batches"],2)
        self.assertEqual(first["attempt_count"],5)
        self.assertEqual(first["uncertain_attempts"],3)
        self.assertEqual(first["attempts"][-1]["state"],"sending")
        self.assertGreater(first["receiver_committed_rows"],first["acknowledged_inserted"])
        second=local_experiment(Store(self.receiver),self.scenario,self.journal,100)
        self.assertEqual(second["result"],"all_acknowledged")
        self.assertTrue(second["receiver_exact"])
        self.assertEqual(second["attempt_count"],9)
        self.assertEqual(second["acknowledged_batches"],6)
        self.assertEqual(second["uncertain_attempts"],3)
        self.assertEqual(second["acknowledged_inserted"]+second["acknowledged_duplicates"],598)
        self.assertLess(second["acknowledged_inserted"],590)
        self.assertEqual(second["receiver_committed_rows"],590)
        self.assertEqual(second["attempts"][4]["state"],"unknown_after_restart")
        # Independent ID and earliest fixture receipt oracle; no inference
        # from acknowledgements or production exactly-once assumption.
        expected={}
        for s,r in self.rows:
            expected.setdefault(s.key,(s,r))
        actual={s.key:(s,r) for s,r in Store(self.receiver).snapshot()}
        self.assertEqual(actual,expected)
        third=local_experiment(Store(self.receiver),self.scenario,self.journal,100)
        self.assertEqual(third,second)  # no additional attempts or effects

    def test_acknowledged_journal_does_not_certify_corrupt_receiver_index(self):
        store=Store(self.receiver)
        original=local_experiment(store,self.scenario,self.journal,100)
        self.assertTrue(original["receiver_exact"])
        sample,_=self.rows[0]
        with sqlite3.connect(self.receiver) as conn:
            conn.execute("UPDATE samples SET observed_tick=? WHERE device=? AND session=? AND sequence=?",
                         (sample.observed_tick+1,*sample.key))
        second=local_experiment(Store(self.receiver),self.scenario,self.journal,100)
        self.assertEqual(second["result"],"all_acknowledged")
        self.assertEqual(second["attempt_count"],original["attempt_count"])
        self.assertEqual(second["receiver_committed_rows"],590)
        self.assertFalse(second["receiver_exact"])
        self.assertEqual(second["receiver_verification"]["exact_rows"],589)
        self.assertEqual(second["receiver_verification"]["payload_mismatches"],1)

    def test_retry_budget_survives_restarts(self):
        j=Journal(self.journal,self.batches)
        def loss(batch,n): raise RetryableLoss()
        self.assertEqual(deliver(j,loss),"exhausted")
        self.assertEqual(j.report()["attempt_count"],MAX_ATTEMPTS)
        restarted=Journal(self.journal,self.batches)
        self.assertEqual(deliver(restarted,loss),"exhausted")
        self.assertEqual(restarted.report(),j.report())

    def test_retryable_response_then_actual_api(self):
        j=Journal(self.journal,self.batches)
        store=Store(self.receiver)
        with TestClient(create_app(store,self.scenario),base_url="http://127.0.0.1:8765") as client:
            def send(batch,n):
                if batch.index==0 and n==1: return Reply(503)
                return client.post("/api/ingest",content=batch.payload,
                                   headers={"Content-Type":"application/json"})
            self.assertEqual(deliver(j,send),"all_acknowledged")
        self.assertEqual(j.report()["attempts"][0]["state"],"retryable_response")
        self.assertEqual(len(store.snapshot()),590)

    def test_permanent_conflict_no_retry_or_partial_effect(self):
        store=Store(self.receiver)
        initialize(store,self.scenario)
        original=self.rows[0]
        store.ingest([(replace(original[0],confidence=.1),original[1])])
        j=Journal(self.journal,self.batches)
        with TestClient(create_app(store,self.scenario),base_url="http://127.0.0.1:8765") as client:
            def send(batch,n):
                return client.post("/api/ingest",content=batch.payload,
                                   headers={"Content-Type":"application/json"})
            self.assertEqual(deliver(j,send),"rejected")
            self.assertEqual(deliver(j,send),"rejected")
        self.assertEqual(j.report()["attempt_count"],1)
        self.assertEqual(j.report()["attempts"][0]["status"],409)
        self.assertEqual(len(store.snapshot()),1)

    def test_invalid_success_reply_is_uncertain_and_terminal(self):
        for i,body in enumerate([
            {"schema":"edgefleet-ingest-result-v1","synthetic":True,"inserted":True,"duplicates":99},
            {"schema":"edgefleet-ingest-result-v1","synthetic":True,"inserted":20,"duplicates":79},
            {"schema":"wrong","synthetic":True,"inserted":100,"duplicates":0},
            None,
        ]):
            j=Journal(Path(self.tmp.name)/f"invalid{i}.sqlite",self.batches)
            self.assertEqual(deliver(j,lambda b,n:Reply(200,body)),"invalid_response")
            self.assertEqual(j.report()["acknowledged_batches"],0)
            self.assertEqual(j.report()["uncertain_attempts"],1)
            self.assertEqual(deliver(j,lambda b,n:self.fail("should not retry")),"invalid_response")

    def test_plan_mismatch_and_wrong_receiver_cannot_claim_exact(self):
        result=local_experiment(Store(self.receiver),self.scenario,self.journal,100)
        self.assertTrue(result["receiver_exact"])
        with self.assertRaises(ValueError): Journal(self.journal,plan(self.scenario,99)[1])
        different=Store(Path(self.tmp.name)/"different.sqlite")
        check=local_experiment(different,self.scenario,self.journal,100)
        self.assertEqual(check["result"],"all_acknowledged")
        self.assertFalse(check["receiver_exact"])
        self.assertEqual(check["receiver_verification"]["missing_rows"],590)

    def test_second_runner_cannot_reclassify_active_attempt(self):
        j=Journal(self.journal,self.batches)
        with j.runner():
            self.assertEqual(j.begin(0),("sending",1))
            with self.assertRaises(ValueError):
                deliver(Journal(self.journal,self.batches),lambda b,n:self.fail("locked"))
            self.assertEqual(j.report()["attempts"][0]["state"],"sending")
        self.assertEqual(j.begin(0),("sending",2))
        self.assertEqual(j.report()["attempts"][0]["state"],"unknown_after_restart")

    def test_plan_batch_count_bound(self):
        with self.assertRaises(ValueError):
            plan(Scenario(devices=12,ticks=240),1)

    def test_fixture_cannot_overwrite_journal(self):
        with self.assertRaises(ValueError):
            local_experiment(Store(self.receiver),self.scenario,self.receiver,100)


if __name__=="__main__": unittest.main()
