"""Reproducible local SQLite simulation benchmark; not hardware inference timing.

Run one independent fresh temporary database per invocation. Every timed
operation is checked against an independently specified synthetic fault oracle.
The working-set peak is process-wide, not incremental memory per operation.
"""
import argparse
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from statistics import median
import json
import platform
import sqlite3
import resource
from .analytics import assess
from .scenario import Scenario,seed
from .store import Store
from .scan import investigate

def oracle(sc:Scenario,start,end,cutoff):
    # Deliberately independent of generator, trace and assess. The fixed
    # experiment schedule is part of the public benchmark specification.
    result={}
    for parity,version in enumerate(("baseline","candidate")):
        expected=received=missing=pending=delayed=0
        for device in range(parity,sc.devices,2):
            for tick in range(start,end):
                expected+=1
                absent=sc.faults and device==0 and 55<=tick<65
                delay=25 if sc.faults and device==1 and 30<=tick<45 else 0
                if not absent and tick+delay<=cutoff:
                    received+=1
                    delayed+=int(delay>3)
                elif cutoff-tick>3:
                    missing+=1
                else:
                    pending+=1
        result[version]={"expected":expected,"received":received,"missing":missing,
                         "pending":pending,"delayed":delayed}
    return result

def verify(report,expected):
    for version,fields in expected.items():
        for key,n in fields.items():
            actual=report["cohorts"][version][key]
            if actual!=n:
                raise AssertionError(f"{version} / {key}: expected {n}, got {actual}")

def timed(fn):
    start=perf_counter()
    result=fn()
    return result,round((perf_counter()-start)*1000,3)

def run(sc,repeats=5):
    if not 180<=sc.ticks<=1000: raise ValueError("benchmark requires 180..1000 ticks")
    if not 1<=repeats<=20: raise ValueError("benchmark repeats must be 1..20")
    with TemporaryDirectory(prefix="edgefleet-bench-") as tmp:
        path=Path(tmp)/"fleet.sqlite"
        store=Store(path)
        first,seed_ms=timed(lambda:seed(store,sc))
        expected_unique=sc.devices*sc.ticks-(10 if sc.faults else 0)
        expected_dup=(sc.ticks+19)//20 if sc.faults and sc.devices>2 else 0
        if first!={"deliveries":expected_unique+expected_dup,"inserted":expected_unique,"duplicates":expected_dup}:
            raise AssertionError("seed count mismatch")
        # Reopen the file, don't reuse a connection. The benchmark does
        # not simulate abrupt power loss or distributed retries.
        store,reopen_ms=timed(lambda:Store(path))
        again,replay_ms=timed(lambda:seed(store,sc))
        if again!={"deliveries":expected_unique+expected_dup,"inserted":0,"duplicates":expected_unique+expected_dup}:
            raise AssertionError("replay count mismatch")
        with sqlite3.connect(path) as conn:
            count=conn.execute("SELECT COUNT(*) FROM samples").fetchone()[0]
            if count!=expected_unique: raise AssertionError("committed row count mismatch")
            integrity=conn.execute("PRAGMA quick_check").fetchone()[0]
            if integrity!="ok": raise AssertionError("database check failed")
        cases=[]
        for key,start,end,as_of,n in (
            ("unsettled_backlog",30,45,44,repeats),
            ("settled_backlog",30,45,75,repeats),
            ("dropout",50,70,90,repeats),
            ("degraded",100,135,145,repeats),
            ("full_experiment",0,sc.ticks,sc.ticks+30,min(repeats,3)),
        ):
            expected=oracle(sc,start,end,as_of)
            elapsed=[]
            for _ in range(n):
                report,ms=timed(lambda:assess(store.window_snapshot(start,end,as_of),sc.manifest,start,end,as_of))
                verify(report,expected)
                elapsed.append(ms)
            cases.append({"id":key,"window":[start,end,as_of],"runs":n,
                          "query_and_analytics_ms":elapsed,"median_ms":median(elapsed),
                          "expected_transport_counts":expected,"decision":report["decision"]})
        scan,scan_ms=timed(lambda:investigate(store.window_snapshot(0,sc.ticks,sc.ticks+30),
                                             sc.manifest,0,sc.ticks,sc.ticks+30))
        # The scan independently reconciles every overlapping slice; counts
        # are checked slice-by-slice rather than summed as unique rows.
        for w in scan["windows"]:
            b=w["window"]
            verify(w,oracle(sc,b["start"],b["end_exclusive"],b["as_of"]))
        fixture=store.fixture_status()
        if fixture["state"]!="verified_exact": raise AssertionError("fixture verification failed")
        db_bytes=sum(Path(str(path)+suffix).stat().st_size for suffix in ("","-wal","-shm") if Path(str(path)+suffix).exists())
        # Linux reports ru_maxrss in KiB, macOS bytes.
        peak=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        peak_bytes=int(peak if platform.system()=="Darwin" else peak*1024)
        return {"schema":"edgefleet-benchmark-v1","synthetic":True,"scenario":sc.to_dict(),
                "environment":{"python":platform.python_version(),"sqlite":sqlite3.sqlite_version,
                               "system":platform.system(),"machine":platform.machine()},
                "seed":first,"replay_after_reopen":again,"committed_samples":count,
                "sqlite_quick_check":integrity,"fixture_status":fixture,"timings_ms":{"seed_generation_and_ingest":seed_ms,
                  "reopen":reopen_ms,"replay_generation_and_deduplication":replay_ms},
                "database_and_sidecars_bytes":db_bytes,"process_peak_rss_bytes":peak_bytes,
                "windows":cases,"multiresolution_scan":{"query_and_scan_ms":scan_ms,"windows":len(scan["windows"]),
                    "counts":scan["counts"],"global_state":scan["global"]["decision"]["state"],
                    "investigation_state":scan["decision"]["state"],"worst_local":scan["worst_local"],
                    "blocking_spans":scan["blocking_spans"]},"limitations":"Fresh local temporary file, single process, warm repeated queries, no network or real inference. Peak RSS is process-wide; timing varies with host load."}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--devices",type=int,default=12)
    p.add_argument("--ticks",type=int,default=240)
    p.add_argument("--seed",type=int,default=72)
    p.add_argument("--repeats",type=int,default=5)
    p.add_argument("--clean",action="store_true")
    args=p.parse_args()
    print(json.dumps(run(Scenario(args.seed,args.devices,args.ticks,not args.clean),args.repeats),indent=2,allow_nan=False))

if __name__=="__main__":main()
