import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from edgefleet.analytics import Manifest,Policy,assess,p95,runs
from edgefleet.simulator import generate
from edgefleet.store import Store
from edgefleet.model import Sample

class AnalyticsTests(unittest.TestCase):
    def rows(self,dev=4,ticks=150,fault=True):
        with TemporaryDirectory() as temp:
            store=Store(Path(temp)/"test.db")
            for i in range(0,len(ds:=generate(devices=dev,ticks=ticks,fault=fault)),1000):
                store.ingest([(x.sample,x.received_tick) for x in ds[i:i+1000]])
            return store.snapshot()
    def test_rank(self):
        self.assertIsNone(p95([]))
        self.assertEqual(p95(range(1,21)),19)
        self.assertEqual(p95([3]),3)
    def test_delay_as_of_and_missing(self):
        rows=self.rows()
        live=assess(rows,Manifest(4,150),30,45,44)
        sensor=next(x for x in live["devices"] if x["device"]=="sensor-001")
        self.assertEqual((sensor["received"],sensor["missing"],sensor["pending"]),(0,11,4))
        settled=assess(rows,Manifest(4,150),30,45,75)
        sensor=next(x for x in settled["devices"] if x["device"]=="sensor-001")
        self.assertEqual((sensor["received"],sensor["missing"],sensor["pending"],sensor["delayed"]),(15,0,0,15))
        dropout=assess(rows,Manifest(4,150),50,70,90)
        sensor=next(x for x in dropout["devices"] if x["device"]=="sensor-000")
        self.assertEqual((sensor["received"],sensor["missing"],sensor["pending"]),(10,10,0))
        self.assertEqual(dropout["decision"]["state"],"hold")
    def test_candidate_regression(self):
        rows=self.rows(12,240)
        healthy=assess(rows,Manifest(12,240),75,100,100)
        fault=assess(rows,Manifest(12,240),100,135,145)
        self.assertEqual(healthy["decision"]["state"],"review")
        self.assertEqual(fault["decision"]["state"],"block")
        self.assertIn("accuracy_drop",fault["decision"]["regressions"])
        self.assertIn("latency_regression",fault["decision"]["regressions"])
        self.assertGreater(fault["comparison"]["p95_ratio"],2)
        self.assertEqual(fault["cohorts"]["candidate"]["received"],210)
    def test_short_window_and_unknown_manifest(self):
        rows=self.rows(4,150)
        report=assess(rows,Manifest(4,150),0,2,10)
        self.assertEqual(report["decision"]["state"],"hold")
        self.assertIn("baseline_sample_count",report["decision"]["evidence_gaps"])
        s,r=rows[0]
        extra=replace(s,device="foreign")
        report=assess(rows+[(extra,r)],Manifest(4,150),0,15,20)
        self.assertEqual(report["unexpected"],1)
        self.assertIn("unexpected_manifest_rows",report["decision"]["evidence_gaps"])
        with self.assertRaises(ValueError):
            assess(rows+[(s,r)],Manifest(4,150),0,15,20)
    def test_hand_calculated_metrics(self):
        def sample(i,t,pred,truth,ms):
            return Sample.parse(dict(device=f"sensor-{i:03}",session="boot-a",sequence=t,observed_tick=t,
              model=("baseline","candidate")[i],temperature_c=24,humidity_pct=55,inference_ms=ms,
              confidence=.8,prediction=pred,truth=truth))
        from edgefleet.model import LABELS
        tiny=[(sample(0,t,l,l,t+1),t) for t,l in enumerate(LABELS)]
        tiny += [(sample(1,t,l,l if t!=1 else "normal",t+1),t) for t,l in enumerate(LABELS)]
        # Candidate second truth is normal; unequal class distribution despite perfect first/last.
        p=Policy(min_samples=3,min_per_class=1,min_coverage=1)
        r=assess(tiny,Manifest(2,3),0,3,10,p)
        self.assertEqual(r["cohorts"]["baseline"]["metrics"]["accuracy"],1)
        self.assertAlmostEqual(r["cohorts"]["candidate"]["metrics"]["accuracy"],2/3)
        self.assertEqual(r["cohorts"]["candidate"]["metrics"]["p95_ms"],3)
        self.assertAlmostEqual(r["comparison"]["truth_mix_total_variation"],1/3)
        self.assertEqual(r["decision"]["state"],"hold")
        self.assertIn("class_mix_incomparable",r["decision"]["evidence_gaps"])
    def test_disjoint_incident_spans(self):
        self.assertEqual(list(runs([7,2,1,3,6,10])),[(1,3),(6,7),(10,10)])
        self.assertEqual(list(runs([])),[])
    def test_minority_class_regression_not_hidden_by_aggregate(self):
        # 100 rows per cohort, only 10 warm: four errors are 4 pp overall,
        # but a 40 pp warm-class regression. Same exact class distribution.
        rows=[]
        for i,model in enumerate(("baseline","candidate")):
            for t in range(100):
                truth="normal" if t<80 else "warm" if t<90 else "humid"
                prediction="normal" if i==1 and 80<=t<84 else truth
                s=Sample.parse(dict(device=f"sensor-{i:03}",session="boot-a",sequence=t,observed_tick=t,
                    model=model,temperature_c=22,humidity_pct=50,inference_ms=10,
                    confidence=.9,prediction=prediction,truth=truth))
                rows.append((s,t))
        report=assess(rows,Manifest(2,100),0,100,110)
        self.assertAlmostEqual(report["comparison"]["accuracy_drop"],.04)
        self.assertAlmostEqual(report["comparison"]["class_accuracy_drops"]["warm"],.4)
        self.assertEqual(report["decision"]["regressions"],["class_accuracy_drop_warm"])
        self.assertEqual(report["decision"]["state"],"block")
    def test_window_validation(self):
        with self.assertRaises(ValueError): assess([],Manifest(2,10),0,10,4)
        with self.assertRaises(ValueError): assess([],Manifest(2,10),True,10,20)
if __name__=="__main__": unittest.main()
