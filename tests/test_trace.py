import unittest
from tempfile import TemporaryDirectory
from pathlib import Path
from fastapi.testclient import TestClient
from edgefleet.analytics import assess,Manifest,Policy
from edgefleet.trace import trace
from edgefleet.scenario import Scenario,seed
from edgefleet.store import Store
from edgefleet.demo import build_demo
from edgefleet.api import create_app

class TraceTests(unittest.TestCase):
    def test_independent_replay_oracle(self):
        # Truth for sensor-001 is independent of trace or assess logic:
        # all observation ticks 30..44 arrive exactly 25 ticks later.
        with TemporaryDirectory() as tmp:
            store=Store(Path(tmp)/"replay.sqlite")
            scenario=Scenario()
            seed(store,scenario)
            rows=store.snapshot()
            for cutoff in range(44,76):
                with self.subTest(cutoff=cutoff):
                    result=trace(rows,scenario.manifest,"sensor-001",30,45,cutoff)
                    report=assess(rows,scenario.manifest,30,45,cutoff)
                    summary=next(d for d in report["devices"] if d["device"]=="sensor-001")
                    counts={k:0 for k in ("on_time","delayed","missing","pending")}
                    for tick,entry in zip(range(30,45),result["entries"],strict=True):
                        expected="delayed" if tick+25<=cutoff else "missing" if cutoff>=tick+4 else "pending"
                        counts[expected]+=1
                        self.assertEqual((entry["observed_tick"],entry["status"]),(tick,expected))
                        if expected=="delayed":
                            self.assertEqual(entry["receipt_tick"],tick+25)
                            self.assertIn(entry["sample"]["truth"],("normal","warm","humid"))
                        else:
                            self.assertIsNone(entry["receipt_tick"])
                            self.assertIsNone(entry["sample"])
                    self.assertEqual(result["counts"],counts)
                    self.assertEqual(summary["received"],counts["delayed"])
                    self.assertEqual(summary["missing"],counts["missing"])
                    self.assertEqual(summary["pending"],counts["pending"])
                    self.assertEqual(summary["delayed"],counts["delayed"])
    def test_dropout_and_unknown(self):
        with TemporaryDirectory() as tmp:
            st=Store(Path(tmp)/"dropout.sqlite")
            sc=Scenario()
            seed(st,sc)
            r=trace(st.snapshot(),sc.manifest,"sensor-000",50,70,90)
            self.assertEqual(r["counts"],{"on_time":10,"missing":10,"pending":0,"delayed":0})
            self.assertEqual([x["observed_tick"] for x in r["entries"] if x["sample"] is None],list(range(55,65)))
            for args in [("sensor-999",0,10,20),("sensor-000",0,241,270),
                         ("sensor-000",10,10,10),("sensor-000",0,10,8)]:
                with self.assertRaises(ValueError):
                    trace(st.snapshot(),sc.manifest,*args)
    def test_duplicate_rejected_and_threshold_boundary(self):
        from edgefleet.simulator import generate
        from dataclasses import replace
        sample=generate(devices=2,ticks=5,fault=False)[0].sample
        with self.assertRaises(ValueError):
            trace([(sample,0),(sample,0)],Manifest(2,5),sample.device,0,1,0)
        # Exactly three ticks after observation is on-time, not delayed.
        r=trace([(sample,3)],Manifest(2,5),sample.device,0,1,3)
        self.assertEqual(r["counts"]["on_time"],1)
        r=trace([(sample,4)],Manifest(2,5),sample.device,0,1,3)
        self.assertEqual(r["counts"]["pending"],1)
        self.assertIsNone(r["entries"][0]["sample"])
    def test_api_matches_every_replay_frame(self):
        demo=build_demo()
        with TemporaryDirectory() as tmp,TestClient(create_app(Store(Path(tmp)/"x.sqlite"),Scenario(),True),base_url="http://127.0.0.1:8765") as c:
            for frame in demo["replay_frames"]:
                w=frame["report"]["window"]
                result=c.get("/api/investigate",params={"device":"sensor-001","start":w["start"],"end":w["end_exclusive"],"as_of":w["as_of"]})
                self.assertEqual(result.status_code,200)
                self.assertEqual(result.json()["report"],frame["report"])
                self.assertEqual(result.json()["trace"],frame["trace"])
            for url in [
              "/api/investigate?device=sensor-999&start=30&end=45&as_of=44",
              "/api/investigate?device=sensor-001&start=30&end=45&as_of=43",
              "/api/investigate?device=sensor-001&start=0&end=241&as_of=270",
              "/api/investigate?device=sensor-001&start=30&end=30&as_of=44"]:
                self.assertEqual(c.get(url).status_code,422)
            self.assertIn("javascript",c.get("/evidence.mjs").headers["content-type"])

if __name__=="__main__": unittest.main()
