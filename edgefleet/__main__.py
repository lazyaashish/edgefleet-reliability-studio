"""Local entry points; do not expose the demo API to the internet."""
import argparse,json
from .scenario import Scenario,seed,initialize
from .store import Store
from .analytics import assess
from .scan import investigate,plan_windows,MAX_EXPECTED_WORK

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db",default="fleet.sqlite")
    p.add_argument("--seed",type=int,default=72)
    p.add_argument("--devices",type=int,default=12)
    p.add_argument("--ticks",type=int,default=240)
    p.add_argument("--clean",action="store_true",help="disable injected faults")
    sub=p.add_subparsers(dest="command",required=True)
    sub.add_parser("seed",help="seed or idempotently replay the deterministic fixture")
    sub.add_parser("status",help="inspect local deterministic fixture verification")
    report=sub.add_parser("report")
    report.add_argument("--start",type=int,default=0)
    report.add_argument("--end",type=int)
    report.add_argument("--as-of",type=int)
    scan=sub.add_parser("scan",help="bounded staggered window investigation")
    scan.add_argument("--start",type=int,default=0)
    scan.add_argument("--end",type=int)
    scan.add_argument("--as-of",type=int)
    transport=sub.add_parser("transport",help="in-process synthetic outbox/receiver fault experiment")
    transport.add_argument("--journal",required=True)
    transport.add_argument("--batch-size",type=int,default=128)
    transport.add_argument("--interrupt",action="store_true")
    serve=sub.add_parser("serve")
    serve.add_argument("--port",type=int,default=8765)
    args=p.parse_args()
    scenario=Scenario(seed=args.seed,devices=args.devices,ticks=args.ticks,faults=not args.clean)
    store=Store(args.db)
    if args.command=="seed":
        print(json.dumps(seed(store,scenario),indent=2))
    elif args.command=="status":
        initialize(store,scenario)
        print(json.dumps(store.fixture_status(),indent=2,allow_nan=False))
    elif args.command=="report":
        initialize(store,scenario)
        print(json.dumps(assess(store.snapshot(),scenario.manifest,args.start,
              scenario.ticks if args.end is None else args.end,
              scenario.ticks+30 if args.as_of is None else args.as_of),indent=2,allow_nan=False))
    elif args.command=="scan":
        initialize(store,scenario)
        end=scenario.ticks if args.end is None else args.end
        cutoff=scenario.ticks+30 if args.as_of is None else args.as_of
        if end>scenario.ticks or args.start>=end or cutoff<end-1:
            p.error("invalid scan bounds")
        spans=plan_windows(args.start,end)
        if scenario.devices*((end-args.start)+sum(b-a for a,b in spans))>MAX_EXPECTED_WORK:
            p.error("scan budget exceeded; narrow the range")
        print(json.dumps(investigate(store.window_snapshot(args.start,end,cutoff),
                scenario.manifest,args.start,end,cutoff),indent=2,allow_nan=False))
    elif args.command=="transport":
        from .transport import local_experiment
        result=local_experiment(store,scenario,args.journal,args.batch_size,args.interrupt)
        print(json.dumps(result,indent=2,allow_nan=False))
        if not result["receiver_exact"]:
            raise SystemExit(2 if result["result"]=="interrupted" else 1)
    else:
        from .api import create_app
        import uvicorn
        uvicorn.run(create_app(store,scenario,load_fixture=True,local_port=args.port),host="127.0.0.1",port=args.port)
if __name__=="__main__": main()
