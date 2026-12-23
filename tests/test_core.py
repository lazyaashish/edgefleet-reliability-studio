import tempfile
import unittest
from pathlib import Path
from dataclasses import replace
from edgefleet.model import Sample
from edgefleet.simulator import generate
from edgefleet.store import Store, Conflict

class CoreTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.path=Path(self.temp.name)/"fleet.sqlite"
        self.store=Store(self.path)
        self.data=generate(devices=4,ticks=150)
    def tearDown(self): self.temp.cleanup()

    def test_deterministic_faults(self):
        self.assertEqual(self.data,generate(devices=4,ticks=150))
        keys={d.sample.key for d in self.data}
        self.assertEqual(len(keys),590)
        self.assertEqual(len(self.data),598)
        self.assertEqual(sum(d.received_tick>d.sample.observed_tick for d in self.data),23)
        self.assertFalse(any(d.sample.device=="sensor-000" and 55<=d.sample.sequence<65 for d in self.data))

    def test_full_replay_persists(self):
        rows=[(d.sample,d.received_tick) for d in self.data]
        first=self.store.ingest(rows)
        self.assertEqual((first.inserted,first.duplicates),(590,8))
        before=self.store.snapshot()
        reopened=Store(self.path)
        again=reopened.ingest(reversed(rows))
        self.assertEqual((again.inserted,again.duplicates),(0,598))
        self.assertEqual(before,reopened.snapshot())

    def test_conflict_rolls_back_batch(self):
        a,b=self.data[:2]
        self.store.ingest([(a.sample,a.received_tick)])
        bad=replace(a.sample,confidence=.123)
        with self.assertRaises(Conflict):
            self.store.ingest([(b.sample,b.received_tick),(bad,a.received_tick)])
        self.assertEqual(len(self.store.snapshot()),1)

    def test_exact_types_and_bounds(self):
        sample=self.data[0].sample.to_dict()
        for k,v in [("sequence",True),("confidence",float("nan")),("model","future"),
                    ("device","../../x"),("humidity_pct",101),("observed_tick",2**53)]:
            with self.subTest(k=k),self.assertRaises(ValueError):
                Sample.parse(dict(sample,**{k:v}))
        with self.assertRaises(ValueError):
            Sample.parse(dict(sample,extra=1))

    def test_arrival_before_observation_rejected(self):
        s=next(d.sample for d in self.data if d.sample.sequence==1)
        with self.assertRaises(ValueError):
            self.store.ingest([(s,0)])
        self.assertEqual(self.store.snapshot(),[])
if __name__ == "__main__":
    unittest.main()
