from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest

from edgefleet.simulator import generate
from edgefleet.store import Store, Conflict


class StoreReliabilityTests(unittest.TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory()
        self.path=Path(self.temp.name)/"concurrency.sqlite"
        self.store=Store(self.path)
        self.rows=[(d.sample,d.received_tick) for d in generate(devices=4,ticks=150)]
    def tearDown(self): self.temp.cleanup()

    def test_two_concurrent_replays(self):
        ready=Barrier(2)
        def writer(rows):
            ready.wait(timeout=5)
            return self.store.ingest(rows)
        with ThreadPoolExecutor(max_workers=2) as pool:
            a=pool.submit(writer,self.rows)
            b=pool.submit(writer,list(reversed(self.rows)))
            results=[a.result(timeout=10),b.result(timeout=10)]
        self.assertEqual(sum(x.inserted for x in results),590)
        self.assertEqual(sum(x.duplicates for x in results),606)
        self.assertEqual(len(Store(self.path).snapshot()),590)
    def test_conflicting_concurrent_writes(self):
        ready=Barrier(2)
        first=self.rows[0]
        second=self.rows[1]
        conflicting=(replace(first[0],temperature_c=4),first[1])
        def writer(rows):
            ready.wait(timeout=5)
            try: return self.store.ingest(rows)
            except Conflict: return None
        with ThreadPoolExecutor(max_workers=2) as pool:
            a=pool.submit(writer,[first])
            b=pool.submit(writer,[second,conflicting])
            result=[a.result(timeout=10),b.result(timeout=10)]
        self.assertEqual(sum(x is None for x in result),1)
        # Whichever writer won, the other batch has no partial effects.
        snapshot=self.store.snapshot()
        expected=1 if result[0] is not None else 2
        self.assertEqual(len(snapshot),expected)
    def test_indexed_snapshot_equivalence(self):
        self.store.ingest(self.rows)
        all_rows=self.store.snapshot()
        for start,end,cutoff in [(0,150,180),(30,45,44),(30,45,75),(50,70,90),(100,135,145),(0,1,0)]:
            expected=[(s,r) for s,r in all_rows if start<=s.observed_tick<end and r<=cutoff]
            self.assertEqual(self.store.window_snapshot(start,end,cutoff),expected)
        with self.assertRaises(ValueError):
            self.store.window_snapshot(10,12,8)

    def test_bounded_iterable(self):
        count=0
        def endless():
            nonlocal count
            while True:
                count+=1
                yield self.rows[0]
        with self.assertRaises(ValueError):
            self.store.ingest(endless())
        self.assertEqual(count,1001)
        self.assertEqual(self.store.snapshot(),[])
    def test_bound_manifest_is_enforced_by_direct_store_transaction(self):
        from edgefleet.scenario import Scenario,initialize
        initialize(self.store,Scenario(devices=4,ticks=150))
        row=self.rows[0]
        foreign=(replace(row[0],device="sensor-999"),row[1])
        with self.assertRaises(ValueError):
            self.store.ingest([row,foreign])
        self.assertEqual(self.store.snapshot(),[])
        self.assertEqual(self.store.ingest([row]).inserted,1)
        self.assertEqual(self.store.ingest([row]).duplicates,1)

    def test_invalid_experiment_binding_rejected_without_mutation(self):
        from edgefleet.scenario import Scenario,initialize
        valid=Scenario(devices=4,ticks=150).to_dict()
        for change in ({"synthetic":1},{"devices":True},{"ticks":0},{"schema":"other"},{"extra":1}):
            with self.assertRaises(ValueError):
                self.store.bind_experiment(dict(valid,**change))
        initialize(self.store,Scenario(devices=4,ticks=150))
        self.assertEqual(self.store.ingest([self.rows[0]]).inserted,1)

    def test_invalid_trailing_row_is_atomic(self):
        row=self.rows[0]
        bad=(dict(row[0].to_dict(),temperature_c=float("inf")),row[1])
        with self.assertRaises(ValueError): self.store.ingest([row,bad])
        self.assertEqual(self.store.snapshot(),[])

if __name__=="__main__": unittest.main()
