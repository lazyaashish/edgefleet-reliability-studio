import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from dataclasses import replace
from fastapi.testclient import TestClient
from edgefleet.analytics import assess,Manifest,Policy
from edgefleet.scan import investigate,plan_windows,MAX_WINDOWS
from edgefleet.model import Sample,LABELS,VERSIONS
from edgefleet.store import Store
from edgefleet.scenario import Scenario,seed
from edgefleet.api import create_app

def balanced_rows(devices=4,ticks=90,corrupt_ticks=()):
    # Hand-constructed exact truth rather than generator behavior.
    return [(Sample.parse(dict(device=f"sensor-{d:03}",session="boot-a",sequence=t,
                observed_tick=t,model=VERSIONS[d%2],temperature_c=25,humidity_pct=50,
                inference_ms=20,confidence=.9,truth=LABELS[t%3],
                prediction=LABELS[(t+1)%3] if d%2 and t in corrupt_ticks else LABELS[t%3])),t)
            for t in range(ticks) for d in range(devices)]

class ScanTests(unittest.TestCase):
    def test_staggered_boundary_catches_hidden_regression(self):
        rows=balanced_rows(corrupt_ticks=(29,30));manifest=Manifest(4,90)
        self.assertEqual(assess(rows,manifest,0,90,100)["decision"]["state"],"review")
        self.assertEqual(assess(rows,manifest,0,30,100)["decision"]["state"],"review")
        self.assertEqual(assess(rows,manifest,30,60,100)["decision"]["state"],"review")
        result=investigate(rows,manifest,0,90,100)
        self.assertEqual(result["global"]["decision"]["state"],"review")
        self.assertEqual(result["decision"]["state"],"block")
        block=[w for w in result["windows"] if w["decision"]["state"]=="block"]
        self.assertEqual([(w["window"]["start"],w["window"]["end_exclusive"]) for w in block],[(15,45)])
        self.assertAlmostEqual(block[0]["comparison"]["accuracy_drop"],2/30)
        self.assertEqual(result["worst_local"],{"start":15,"end_exclusive":45,"as_of":100})
        self.assertEqual(result["blocking_spans"],[{"start":15,"end_exclusive":45}])
    def test_class_regression_even_with_small_aggregate(self):
        # A rare warm class (10% of observations) is deliberately wrong
        # for candidate ticks 30..49. At wider slices aggregate drop may
        # remain <=5pp even though the warm class drops >15pp.
        rows=[]
        for t in range(90):
            truth="warm" if t%10==0 else "humid" if t%3==0 else "normal"
            for d in range(12):
                prediction="normal" if d%2 and truth=="warm" and 30<=t<50 else truth
                s=Sample.parse(dict(device=f"sensor-{d:03}",session="boot-a",sequence=t,observed_tick=t,
                    model=VERSIONS[d%2],temperature_c=25,humidity_pct=50,inference_ms=20,confidence=.9,
                    truth=truth,prediction=prediction))
                rows.append((s,t))
        r=investigate(rows,Manifest(12,90),0,90,100)
        self.assertEqual(r["decision"]["state"],"block")
        supported=[w for w in r["windows"] if "class_accuracy_drop_warm" in w["decision"]["regressions"] and w["decision"]["state"]=="block"]
        self.assertTrue(supported)
        self.assertTrue(any(w["comparison"]["accuracy_drop"]<=.05+1e-12 for w in supported))
    def test_window_planning_narrow_tail_and_bounds(self):
        self.assertEqual(plan_windows(0,12),[(0,12)])
        spans=plan_windows(7,100)
        self.assertEqual(len(spans),len(set(spans)))
        self.assertIn((70,100),spans)
        self.assertIn((40,100),spans)
        self.assertTrue(all(b-a in (30,60) for a,b in spans))
        self.assertEqual(set(range(7,100)),set(t for a,b in spans for t in range(a,b)))
        with self.assertRaises(ValueError): plan_windows(0,20000)
        with self.assertRaises(ValueError): investigate([],Manifest(128,1000),0,1000,1030)
        with self.assertRaises(ValueError): investigate([],Manifest(4,90),0,90,10)
    def test_all_review_and_gap_without_block(self):
        rows=balanced_rows()
        report=investigate(rows,Manifest(4,90),0,90,100)
        self.assertEqual(report["decision"]["state"],"review")
        self.assertEqual(report["counts"]["review"],len(report["windows"]))
        self.assertEqual(report["blocking_spans"],[])
        self.assertIsNone(report["worst_local"])
        r=investigate([],Manifest(4,90),0,90,100)
        self.assertEqual(r["decision"]["state"],"hold")
        self.assertEqual(r["counts"]["hold"],len(r["windows"]))
    def test_snapshot_cutoff_and_count_reconciliation(self):
        rows=balanced_rows()
        # Late-arriving samples invisible to all windows at cutoff=89.
        rows=[(s,100 if 45<=s.observed_tick<60 and s.device=="sensor-001" else receipt) for s,receipt in rows]
        result=investigate(rows,Manifest(4,90),0,90,89)
        self.assertEqual(sum(result["counts"].values()),len(result["windows"]))
        self.assertEqual(result["global"]["cohorts"]["candidate"]["missing"],15)
        self.assertEqual(result["decision"]["state"],"hold")
        for slice_ in result["windows"]:
            w=slice_["window"]
            expected=assess(rows,Manifest(4,90),w["start"],w["end_exclusive"],89)
            self.assertEqual(slice_["decision"],expected["decision"])
            for v in VERSIONS:
                self.assertEqual(slice_["cohorts"][v]["received"],expected["cohorts"][v]["received"])
        self.assertEqual(investigate(rows,Manifest(4,90),0,90,100)["global"]["cohorts"]["candidate"]["missing"],0)
    def test_real_api_matches_stress_scan(self):
        from edgefleet.demo import build_demo
        stress=build_demo()["stress_scan"]
        with TemporaryDirectory() as tmp,TestClient(create_app(Store(Path(tmp)/"scan.sqlite"),Scenario(devices=12,ticks=1000),True),base_url="http://127.0.0.1:8765") as client:
            r=client.get("/api/scan")
            self.assertEqual(r.status_code,200)
            self.assertEqual(r.json(),stress["result"])
            self.assertEqual(r.json()["global"]["decision"]["state"],"review")
            self.assertEqual(r.json()["decision"]["state"],"block")
            self.assertEqual(r.json()["counts"],{"block":6,"hold":6,"review":87})
            self.assertEqual(client.get("/api/scan?start=10&end=9").status_code,422)
            self.assertEqual(client.get("/api/scan?start=0&end=1001").status_code,422)

if __name__=="__main__":unittest.main()
