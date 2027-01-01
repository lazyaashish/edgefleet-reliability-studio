import unittest
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
from dataclasses import replace
from unittest.mock import patch
from fastapi.testclient import TestClient
from edgefleet.scenario import Scenario,seed,initialize
from edgefleet.simulator import generate
from edgefleet.store import Store,Conflict
from edgefleet.api import create_app

class SeedStateTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory()
        self.path=Path(self.tmp.name)/"fleet.sqlite"
        self.scenario=Scenario()
        self.store=Store(self.path)
        initialize(self.store,self.scenario)
        self.deliveries=generate()
    def tearDown(self):
        self.tmp.cleanup()
    def test_clean_seed_and_replay_exact(self):
        self.assertEqual(self.store.fixture_status()["state"],"unseeded")
        first=seed(self.store,self.scenario)
        self.assertEqual(first["inserted"],2870)
        status=Store(self.path).fixture_status()
        self.assertEqual(status["state"],"verified_exact")
        self.assertEqual(status["verification"],{"expected_rows":2870,"exact_rows":2870,
            "missing_rows":0,"extra_rows":0,"payload_mismatches":0,"receipt_mismatches":0})
        self.assertEqual(status["committed_rows"],2870)
        self.assertEqual(seed(Store(self.path),self.scenario)["inserted"],0)
        self.assertEqual(self.store.fixture_status(),status)
        with TestClient(create_app(self.store,self.scenario),base_url="http://127.0.0.1:8765") as client:
            self.assertEqual(client.get("/api/fixture-status").json(),status)
    def test_incomplete_seed_resume(self):
        original=self.store.ingest
        calls=0
        def fail_second(rows):
            nonlocal calls
            calls+=1
            if calls==2: raise RuntimeError("synthetic interrupted batch")
            return original(rows)
        with patch.object(self.store,"ingest",side_effect=fail_second):
            with self.assertRaises(RuntimeError): seed(self.store,self.scenario)
        reopened=Store(self.path)
        partial=reopened.fixture_status()
        self.assertEqual(partial["state"],"incomplete")
        self.assertIsNone(partial["verification"])
        self.assertGreater(partial["committed_rows"],0)
        self.assertLess(partial["committed_rows"],2870)
        result=seed(reopened,self.scenario)
        self.assertEqual(result["inserted"]+partial["committed_rows"],2870)
        self.assertEqual(reopened.fixture_status()["state"],"verified_exact")
    def test_abrupt_interruption_marker(self):
        self.store.begin_seed()
        self.store.ingest((d.sample,d.received_tick) for d in self.deliveries[:100])
        st=Store(self.path)
        self.assertEqual(st.fixture_status()["state"],"seeding")
        self.assertIsNone(st.fixture_status()["verification"])
        self.assertGreater(st.fixture_status()["committed_rows"],0)
        seed(st,self.scenario)
        self.assertEqual(st.fixture_status()["state"],"verified_exact")
    def test_receipt_differences_and_extra_row(self):
        a=self.deliveries[0]
        self.store.ingest([(a.sample,a.received_tick+20)])
        seed(self.store,self.scenario)
        r=self.store.fixture_status()
        self.assertEqual(r["state"],"verified_with_differences")
        self.assertEqual(r["verification"]["receipt_mismatches"],1)
        self.assertEqual(r["verification"]["exact_rows"],2869)
        # Fill one intentionally absent simulator observation. This is valid
        # custom synthetic data but it invalidates the previous exact marker.
        x=next(d.sample for d in self.deliveries if d.sample.device=="sensor-000" and d.sample.observed_tick==54)
        extra=replace(x,sequence=55,observed_tick=55)
        self.store.ingest([(extra,55)])
        mod=self.store.fixture_status()
        self.assertEqual(mod["state"],"modified")
        self.assertIsNone(mod["verification"])
        seed(self.store,self.scenario)
        r=self.store.fixture_status()
        self.assertEqual(r["state"],"verified_with_differences")
        self.assertEqual(r["verification"]["extra_rows"],1)
        self.assertEqual(r["committed_rows"],2871)
    def test_conflict_is_not_a_verified_fixture(self):
        x=self.deliveries[-1]
        self.store.ingest([(replace(x.sample,confidence=.123),x.received_tick)])
        with self.assertRaises(Conflict):
            seed(self.store,self.scenario)
        r=self.store.fixture_status()
        self.assertEqual(r["state"],"incomplete")
        self.assertIsNone(r["verification"])
    def test_verify_fixture_uses_bound_config_not_partial_client_list(self):
        unbound=Store(Path(self.tmp.name)/"unbound.sqlite")
        with self.assertRaises(ValueError):
            unbound.verify_fixture()
        self.assertEqual(unbound.fixture_status()["state"],"unseeded")
        self.store.ingest([(self.deliveries[0].sample,self.deliveries[0].received_tick)])
        result=self.store.verify_fixture()
        self.assertEqual(result["expected_rows"],2870)
        self.assertEqual(result["exact_rows"],1)
        self.assertEqual(result["missing_rows"],2869)
        self.assertEqual(self.store.fixture_status()["state"],"verified_with_differences")
        self.assertEqual(seed(self.store,self.scenario)["inserted"],2869)
        self.assertEqual(self.store.fixture_status()["state"],"verified_exact")

    def test_exact_verification_rejects_indexed_observation_drift(self):
        seed(self.store,self.scenario)
        d=self.deliveries[0]
        sample=d.sample
        before=self.store.window_snapshot(sample.observed_tick,sample.observed_tick+1,1000)
        self.assertIn((sample,d.received_tick),before)
        # Simulate a faulty external data migration on this disposable
        # database. Only the duplicated SQL index field changes.
        with sqlite3.connect(self.path) as conn:
            conn.execute("UPDATE samples SET observed_tick=? WHERE device=? AND session=? AND sequence=?",
                         (sample.observed_tick+1,*sample.key))
        reopened=Store(self.path)
        self.assertNotIn((sample,d.received_tick),
                         reopened.window_snapshot(sample.observed_tick,sample.observed_tick+1,1000))
        verification=reopened.verify_fixture()
        self.assertEqual(verification["expected_rows"],2870)
        self.assertEqual(verification["exact_rows"],2869)
        self.assertEqual(verification["payload_mismatches"],1)
        for field in ("missing_rows","extra_rows","receipt_mismatches"):
            self.assertEqual(verification[field],0)
        self.assertEqual(reopened.fixture_status()["state"],"verified_with_differences")
        with TestClient(create_app(reopened,self.scenario),base_url="http://127.0.0.1:8765") as client:
            self.assertEqual(client.get("/api/fixture-status").json()["verification"],verification)
        # A repeated deterministic import cannot falsely re-certify or silently fix the bad field.
        self.assertEqual(seed(reopened,self.scenario)["inserted"],0)
        self.assertEqual(reopened.fixture_status()["verification"],verification)
        with sqlite3.connect(self.path) as conn:
            self.assertEqual(conn.execute("SELECT observed_tick FROM samples WHERE device=? AND session=? AND sequence=?",
                                          sample.key).fetchone()[0],sample.observed_tick+1)

    def test_duplicates_do_not_invalidate_exact_marker(self):
        seed(self.store,self.scenario)
        d=self.deliveries[0]
        initial=self.store.fixture_status()
        self.store.ingest([(d.sample,d.received_tick+100)])
        self.assertEqual(self.store.fixture_status(),initial)

if __name__=="__main__":unittest.main()
