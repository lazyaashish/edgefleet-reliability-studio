import unittest
from edgefleet.benchmark import oracle,verify,run
from edgefleet.scenario import Scenario
class BenchmarkTests(unittest.TestCase):
    def test_small_independent_oracle(self):
        s=Scenario(devices=4,ticks=180)
        r=oracle(s,30,45,44)
        self.assertEqual(r["baseline"],{"expected":30,"received":30,"missing":0,"pending":0,"delayed":0})
        self.assertEqual(r["candidate"],{"expected":30,"received":15,"missing":11,"pending":4,"delayed":0})
        with self.assertRaises(AssertionError):
            verify({"cohorts":{"baseline":{**r["baseline"],"received":29},"candidate":r["candidate"]}},r)
    def test_clean_and_fault_runs(self):
        for fault in (False,True):
            with self.subTest(fault=fault):
                r=run(Scenario(devices=4,ticks=180,faults=fault),repeats=1)
                self.assertEqual(r["committed_samples"],710 if fault else 720)
                self.assertEqual(r["seed"]["duplicates"],9 if fault else 0)
                self.assertEqual(r["replay_after_reopen"]["inserted"],0)
                self.assertEqual(r["sqlite_quick_check"],"ok")
                self.assertEqual(len(r["windows"]),5)
if __name__=="__main__": unittest.main()
