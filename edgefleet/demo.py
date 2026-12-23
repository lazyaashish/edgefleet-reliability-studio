"""Generate the static GitHub Pages demo from exactly the backend analytics.

Backend owns the decision; the browser checks incoming consistency. Every report is reproducible from
the seeded fixture and the same assess() used by GET /api/window.
"""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from .analytics import assess
from .trace import trace
from .scan import investigate
from .scenario import Scenario,seed
from .store import Store
from .transport import local_experiment
from .labels import LabelStore, seed_study, report as label_report

PRESETS=(
    ("backlog","Delayed delivery: as it happens",30,45,44),
    ("recovered","Delayed delivery: after catch-up",30,45,75),
    ("dropout","Sensor dropout",50,70,90),
    ("healthy","Before model degradation",75,100,100),
    ("degraded","Candidate regression",100,135,145),
    ("after","After model degradation",145,180,185),
    ("fleet","Whole experiment",0,240,270),
)

def build_demo():
    scenario=Scenario()
    with TemporaryDirectory() as tmp:
        store=Store(Path(tmp)/"demo.sqlite")
        seeded=seed(store,scenario)
        replay=seed(store,scenario)
        rows=store.snapshot()
        views=[]
        for key,name,start,end,as_of in PRESETS:
            views.append({"id":key,"title":name,
                          "report":assess(rows,scenario.manifest,start,end,as_of),
                          "traces":{d:trace(rows,scenario.manifest,d,start,end,as_of)
                                    for d in scenario.manifest.members()}})
        timeline=[]
        for t in range(0,scenario.ticks,10):
            report=assess(rows,scenario.manifest,t,t+10,t+40)
            timeline.append({
                "start":t,"end_exclusive":t+10,
                "cohorts":{v:{"expected":c["expected"],"received":c["received"],
                              "missing":c["missing"],"delayed":c["delayed"],
                              "accuracy":c["metrics"]["accuracy"],"p95_ms":c["metrics"]["p95_ms"]}
                           for v,c in report["cohorts"].items()}
            })
        replay_frames=[]
        for as_of in range(44,76):
            replay_frames.append({
                "report":assess(rows,scenario.manifest,30,45,as_of),
                "trace":trace(rows,scenario.manifest,"sensor-001",30,45,as_of)})
        stress=Scenario(devices=12,ticks=1000)
        stress_store=Store(Path(tmp)/"stress.sqlite")
        seed(stress_store,stress)
        scan=investigate(stress_store.snapshot(),stress.manifest,0,stress.ticks,stress.ticks+30)
        transport_scenario=Scenario(devices=4,ticks=150)
        receiver=Path(tmp)/"transport.sqlite"
        journal=Path(tmp)/"outbox.sqlite"
        interrupted=local_experiment(Store(receiver),transport_scenario,journal,100,interrupt=True)
        resumed=local_experiment(Store(receiver),transport_scenario,journal,100)
        if not resumed["receiver_exact"] or interrupted["result"]!="interrupted":
            raise ValueError("transport fixture failed")
        label_store=LabelStore(Path(tmp)/"labels.sqlite")
        label_seed=seed_study(label_store)
        label_replay=seed_study(LabelStore(label_store.path))
        label_frames=[label_report(label_store,cutoff) for cutoff in (63,80,85,88,91)]
        return {"schema":"edgefleet-demo-v1","synthetic":True,
                "scenario":scenario.to_dict(),"seed_result":seeded,"replay_result":replay,
                "views":views,"timeline":timeline,"replay_frames":replay_frames,
                "stress_scan":{"scenario":stress.to_dict(),"result":scan},
                "label_study":{"initial":label_seed,"replay":label_replay,"frames":label_frames},
                "transport":{"scenario":transport_scenario.to_dict(),
                             "interrupted":interrupted,"resumed":resumed}}

def main():
    import argparse
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output",type=Path,default=Path("docs/data/fixture.json"))
    p.add_argument("--check",action="store_true",help="exit nonzero if the checked-in fixture differs")
    args=p.parse_args()
    rendered=json.dumps(build_demo(),sort_keys=True,allow_nan=False,ensure_ascii=True,separators=(",",":"))+"\n"
    if args.check:
        if not args.output.is_file() or args.output.read_text(encoding="utf-8")!=rendered:
            p.exit(1,"static fixture is stale; regenerate with python -m edgefleet.demo\n")
        print("static fixture matches backend")
    else:
        args.output.parent.mkdir(parents=True,exist_ok=True)
        temp=args.output.with_suffix(".json.tmp")
        temp.write_text(rendered,encoding="utf-8")
        temp.replace(args.output)
        print(f"wrote {len(rendered.encode('utf-8'))} bytes of synthetic analytics")

if __name__=="__main__": main()
