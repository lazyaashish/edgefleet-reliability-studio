"""Seeded independent oracles: do not use simulator, assess or trace to predict results."""
import json
import random
import subprocess
import unittest
from collections import Counter
from dataclasses import replace
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory
from fastapi.testclient import TestClient
from edgefleet.analytics import Policy, Manifest, assess
from edgefleet.api import create_app
from edgefleet.model import Sample
from edgefleet.scenario import Scenario
from edgefleet.scan import investigate
from edgefleet.store import Store
from edgefleet.trace import trace
from edgefleet.wire import encode

CLASSES=("normal","warm","humid")
COHORTS=("baseline","candidate")

def make_sample(d,t,truth,prediction,latency):
    return Sample.parse(dict(device=f"sensor-{d:03}",session="boot-a",sequence=t,
        observed_tick=t,model=COHORTS[d%2],temperature_c=22,humidity_pct=48,
        inference_ms=latency,confidence=.85,truth=truth,prediction=prediction))

def oracle(first,devices,left,right,cutoff,policy):
    """Enumerate every expected key, with independent exact count arithmetic."""
    by_device={}
    for d in range(devices):
        device=f"sensor-{d:03}"
        counts=Counter()
        visible=[]
        rows={}
        for t in range(left,right):
            pair=first.get((device,"boot-a",t))
            if pair is None or pair[1]>cutoff:
                status="pending" if t+policy.late_after>=cutoff else "missing"
                rows[t]=(status,None)
            else:
                status="on_time" if pair[1]<=t+policy.late_after else "delayed"
                visible.append(pair[0])
                rows[t]=(status,pair)
            counts[status]+=1
        by_device[device]=(counts,visible,rows)
    by_version={v:[by_device[f"sensor-{d:03}"] for d in range(devices) if d%2==i]
                for i,v in enumerate(COHORTS)}
    def summarize(entries):
        visible=[s for _,samples,_ in entries for s in samples]
        n=len(visible)
        counts=Counter(s.truth for s in visible)
        hits=Counter(s.truth for s in visible if s.prediction==s.truth)
        times=sorted(s.inference_ms for s in visible)
        # Independent nearest-rank definition by cumulative empirical CDF.
        percentile=next((v for i,v in enumerate(times,1) if 100*i>=95*n),None)
        status=Counter()
        for c,_,_ in entries:status.update(c)
        return dict(received=n,expected=len(entries)*(right-left),pending=status["pending"],
            missing=status["missing"],delayed=status["delayed"],correct=sum(hits.values()),
            accuracy=Fraction(sum(hits.values()),n) if n else None,p95=percentile,
            support={c:counts[c] for c in CLASSES},class_accuracy={c:Fraction(hits[c],counts[c]) if counts[c] else None for c in CLASSES},
            min_coverage=min(Fraction(len(samples),right-left) for _,samples,_ in entries))
    groups={v:summarize(by_version[v]) for v in COHORTS}
    a,b=(groups[v] for v in COHORTS)
    gaps=set()
    regressions=set()
    for v,g in groups.items():
        if g["received"]<policy.min_samples:gaps.add(v+"_sample_count")
        if min(g["support"].values())<policy.min_per_class:gaps.add(v+"_class_support")
        if g["min_coverage"]<Fraction(str(policy.min_coverage)):gaps.add(v+"_device_coverage")
        if g["pending"]:gaps.add(v+"_pending")
    shift=None
    if a["received"] and b["received"]:
        # Total variation = max measure imbalance over all subsets of three labels.
        subset_diffs=[]
        for mask in range(8):
            subset=[k for i,k in enumerate(CLASSES) if mask & (1<<i)]
            subset_diffs.append(abs(Fraction(sum(a["support"][k] for k in subset),a["received"])-
                                    Fraction(sum(b["support"][k] for k in subset),b["received"])))
        shift=max(subset_diffs)
        if a["accuracy"]-b["accuracy"]>Fraction(str(policy.max_accuracy_drop)):
            regressions.add("accuracy_drop")
        if Fraction(str(b["p95"]))>Fraction(str(a["p95"]))*Fraction(str(policy.max_p95_ratio)):
            regressions.add("latency_regression")
    if shift is None or shift>Fraction(str(policy.max_class_shift)):gaps.add("class_mix_incomparable")
    for c in CLASSES:
        if min(a["support"][c],b["support"][c])>=policy.min_per_class:
            if a["class_accuracy"][c]-b["class_accuracy"][c]>Fraction(str(policy.max_class_accuracy_drop)):
                regressions.add("class_accuracy_drop_"+c)
    return by_device,groups,gaps,regressions,"hold" if gaps else "block" if regressions else "review"

class IndependentProperties(unittest.TestCase):
    def check_group(self,actual,expected,full):
        for key in ("received","expected","pending","missing","delayed"):
            self.assertEqual(actual[key],expected[key],key)
        self.assertAlmostEqual(actual["minimum_device_coverage"],float(expected["min_coverage"]))
        metrics=actual["metrics"] if full else actual
        self.assertEqual(metrics["p95_ms"],expected["p95"])
        self.assertEqual(metrics["class_counts"],expected["support"])
        if expected["accuracy"] is None:self.assertIsNone(metrics["accuracy"])
        else:self.assertAlmostEqual(metrics["accuracy"],float(expected["accuracy"]))
        for label in CLASSES:
            value=expected["class_accuracy"][label]
            if value is None:self.assertIsNone(metrics["class_accuracy"][label])
            else:self.assertAlmostEqual(metrics["class_accuracy"][label],float(value))
        if full:self.assertEqual(metrics["correct"],expected["correct"])
    def check_window(self,actual,expected,full=True):
        devices,groups,gaps,regressions,state=expected
        self.assertEqual(actual["decision"]["state"],state)
        self.assertEqual(set(actual["decision"]["evidence_gaps"]),gaps)
        self.assertEqual(set(actual["decision"]["regressions"]),regressions)
        for v in COHORTS:self.check_group(actual["cohorts"][v],groups[v],full)
        if full:
            for record in actual["devices"]:
                counts,visible,entries=devices[record["device"]]
                for k in ("missing","pending","delayed"):self.assertEqual(record[k],counts[k])
                self.assertEqual(record["received"],len(visible))
                self.assertEqual(record["observed_through"],max((s.observed_tick for s in visible),default=None))
                for kind in ("missing","delayed"):
                    intervals=[r for r in actual["incidents"] if r["kind"]==kind and r["device"]==record["device"]]
                    ticks=[t for r in intervals for t in range(r["first_tick"],r["last_tick"]+1)]
                    self.assertEqual(ticks,[t for t,(status,_) in entries.items() if status==kind])
    def test_seeded_reordered_replay_analytics_and_trace(self):
        windows=scans=traces=0
        cross_language={"reports":[],"scans":[]}
        for case in range(12):
            with self.subTest(case=case),TemporaryDirectory() as tmp:
                rng=random.Random(20261223+case)
                devices=2+case%7
                ticks=61+rng.randrange(80)
                scenario=Scenario(seed=case,devices=devices,ticks=ticks,faults=False)
                store=Store(Path(tmp)/"receiver.db")
                policy=Policy(late_after=case%6,min_samples=10,min_per_class=2,min_coverage=.7,
                              max_class_shift=.25,max_accuracy_drop=.08,max_class_accuracy_drop=.2)
                rows=[]
                for d in range(devices):
                    for t in range(ticks):
                        if rng.random()<case%4*.06:continue
                        label=CLASSES[(d+t)%3]
                        prediction=CLASSES[(CLASSES.index(label)+1)%3] if rng.random()<(.02 if d%2==0 else case%3*.16) else label
                        latency=rng.choice([0,.19,.228,20,24,24.01,50])
                        sample=make_sample(d,t,label,prediction,latency)
                        receipt=t+rng.choice([0,0,1,3,4,8,25])
                        rows.append((sample,receipt))
                        if rng.random()<.2: rows.append((sample,receipt+5))
                rng.shuffle(rows)
                first={}
                for s,r in rows:first.setdefault(s.key,(s,r))
                with TestClient(create_app(store,scenario),base_url="http://127.0.0.1:8765") as client:
                    for i in range(0,len(rows),117):
                        resp=client.post("/api/ingest",content=encode(rows[i:i+117]),headers={"content-type":"application/json"})
                        self.assertEqual(resp.status_code,200,resp.text)
                    # New process context, reversed replay; first accepted receipt wins.
                    for i in range(0,len(rows),111):
                        chunk=list(reversed(rows))[i:i+111]
                        result=Store(store.path).ingest(chunk)
                        self.assertEqual((result.inserted,result.duplicates),(0,len(chunk)))
                    self.assertEqual({s.key:(s,r) for s,r in store.snapshot()},first)
                    snapshot=store.snapshot()
                    for j in range(7):
                        left=rng.randrange(ticks)
                        right=rng.randrange(left+1,ticks+1)
                        cutoff=right-1+rng.choice([0,1,3,4,10,28])
                        expected=oracle(first,devices,left,right,cutoff,policy)
                        actual=assess(snapshot,scenario.manifest,left,right,cutoff,policy)
                        self.check_window(actual,expected);windows+=1
                        # Input traversal order must not change the report or decision.
                        self.assertEqual(actual,assess(reversed(snapshot),scenario.manifest,left,right,cutoff,policy))
                        d=rng.randrange(devices);device=f"sensor-{d:03}"
                        tr=trace(snapshot,scenario.manifest,device,left,right,cutoff,policy)
                        counts,_,expected_rows=expected[0][device]
                        for entry in tr["entries"]:
                            status,pair=expected_rows[entry["observed_tick"]]
                            self.assertEqual(entry["status"],status)
                            self.assertEqual(entry["receipt_tick"],None if pair is None else pair[1])
                            if pair is None:self.assertIsNone(entry["sample"])
                            else:self.assertEqual(entry["sample"]["truth"],pair[0].truth)
                        self.assertEqual(tr["counts"],{s:counts[s] for s in ("on_time","delayed","missing","pending")});traces+=1
                        # HTTP uses default policy; compare independently rather than against a pure-function duplicate.
                        api=client.get("/api/investigate",params=dict(device=device,start=left,end=right,as_of=cutoff))
                        self.assertEqual(api.status_code,200,api.text)
                        self.check_window(api.json()["report"],oracle(first,devices,left,right,cutoff,Policy()))
                        cross_language["reports"].extend([{"report":actual,"trace":tr},{"report":api.json()["report"],"trace":api.json()["trace"]}])
                    cutoff=ticks-1+rng.choice([0,4,30])
                    scan=investigate(snapshot,scenario.manifest,0,ticks,cutoff,policy)
                    cross_language["scans"].append(scan)
                    self.check_window(scan["global"],oracle(first,devices,0,ticks,cutoff,policy),False)
                    states=[]
                    blocked_ticks=set()
                    for result in scan["windows"]:
                        window=result["window"]
                        a,b=window["start"],window["end_exclusive"]
                        expected=oracle(first,devices,a,b,cutoff,policy)
                        self.check_window(result,expected,False);scans+=1
                        states.append(expected[-1])
                        if expected[-1]=="block":blocked_ticks.update(range(a,b))
                    self.assertEqual(scan["counts"],{s:states.count(s) for s in ("review","hold","block")})
                    global_state=scan["global"]["decision"]["state"]
                    all_states=states+[global_state]
                    self.assertEqual(scan["decision"]["state"],"block" if "block" in all_states else "hold" if "hold" in all_states else "review")
                    self.assertEqual(set(t for span in scan["blocking_spans"] for t in range(span["start"],span["end_exclusive"])),blocked_ticks)
        self.assertEqual(windows,84);self.assertEqual(traces,84);self.assertGreater(scans,48)
        # Serialize oracle-checked real Python and ASGI results into the actual
        # dashboard contract checker. Exercise varied sizes, policies and
        # empty/zero-latency windows; do not only check the favorable fixture.
        program="""
import {readFileSync} from 'node:fs';
import {checkedReport,checkedTrace,checkedScan} from './docs/evidence.mjs';
const data=JSON.parse(readFileSync(0,'utf8'));
for(const {report,trace} of data.reports){checkedReport(report);checkedTrace(report,trace);}
for(const scan of data.scans)checkedScan(scan);
process.stdout.write(data.reports.length+':'+data.scans.length);
"""
        root=Path(__file__).resolve().parents[1]
        result=subprocess.run(["node","--input-type=module","-e",program],cwd=root,
            input=json.dumps(cross_language,allow_nan=False),text=True,capture_output=True,timeout=30)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(result.stdout,"168:12")

    def test_exact_threshold_boundaries(self):
        rows=[]
        for t in range(60):
            truth=CLASSES[t%3]
            rows.extend([(make_sample(0,t,truth,truth,.19),t),(make_sample(1,t,truth,truth,.228),t)])
        policy=Policy(min_per_class=1)
        r=assess(rows,Manifest(2,60),0,60,90,policy)
        self.assertEqual(r["decision"]["state"],"review")  # exact 1.20, not greater
        changed=[(replace(s,inference_ms=.22801) if s.model=="candidate" else s,t) for s,t in rows]
        self.assertEqual(assess(changed,Manifest(2,60),0,60,90,policy)["decision"]["state"],"block")

    def test_exact_class_mix_and_accuracy_boundaries(self):
        rows=[]
        for t in range(100):
            baseline="normal" if t<40 else "warm" if t<70 else "humid"
            candidate="normal" if t<55 else "warm" if t<70 else "humid"
            # 5/100 errors (each class remains within its own drop limit).
            predicted=CLASSES[(CLASSES.index(candidate)+1)%3] if t in (0,1,55,56,70) else candidate
            rows.extend([(make_sample(0,t,baseline,baseline,20),t),
                         (make_sample(1,t,candidate,predicted,20),t)])
        r=assess(rows,Manifest(2,100),0,100,130,Policy())
        self.assertAlmostEqual(r["comparison"]["truth_mix_total_variation"],.15)
        self.assertAlmostEqual(r["comparison"]["accuracy_drop"],.05)
        self.assertEqual(r["decision"]["state"],"review")
        # One additional wrong prediction is now genuinely above threshold.
        worse=[(replace(s,prediction="warm") if s.model=="candidate" and t==2 else s,t) for s,t in rows]
        self.assertEqual(assess(worse,Manifest(2,100),0,100,130)["decision"]["state"],"block")
        # Shift one actual truth count; evidence gap now takes precedence.
        mixed=[(replace(s,truth="normal",prediction="normal") if s.model=="candidate" and t==69 else s,t) for s,t in rows]
        r=assess(mixed,Manifest(2,100),0,100,130)
        self.assertEqual(r["decision"]["state"],"hold")
        self.assertIn("class_mix_incomparable",r["decision"]["evidence_gaps"])

    def test_mutations_never_commit_valid_prefix(self):
        with TemporaryDirectory() as tmp:
            store=Store(Path(tmp)/"mutations.db")
            scenario=Scenario(devices=4,ticks=12,faults=False)
            original=make_sample(0,0,"normal","normal",20)
            fresh=make_sample(2,1,"warm","warm",22)
            with TestClient(create_app(store,scenario),base_url="http://127.0.0.1:8765") as client:
                headers={"content-type":"application/json"}
                self.assertEqual(client.post("/api/ingest",content=encode([(original,0)]),headers=headers).status_code,200)
                baseline=store.snapshot()
                statuses=(
                    ("sequence",True),("sequence",1.0),("sequence",-1),
                    ("observed_tick",2**53),("device","sensor-999"),("device","sensor-002\x00"),
                    ("session","boot-b"),("model","candidate"),("temperature_c",86),
                    ("humidity_pct",-1),("inference_ms",10001),("confidence",1.01),
                    ("confidence",True),("prediction",[]),("truth","other"),
                    ("temperature_c","22"),("temperature_c",None),("temperature_c",{"value":22}),
                    ("confidence",float("inf")),("confidence",float("nan")))
                for key,value in statuses:
                    with self.subTest(key=key,value=value):
                        obj=json.loads(encode([(fresh,1),(fresh,1)]))
                        obj["rows"][1]["sample"][key]=value
                        response=client.post("/api/ingest",content=json.dumps(obj).encode(),headers=headers)
                        self.assertEqual(response.status_code,422,response.text)
                        self.assertEqual(store.snapshot(),baseline)
                # Conflicting existing identity is a separate, atomic 409 path.
                conflict=replace(original,confidence=.05)
                response=client.post("/api/ingest",content=encode([(fresh,1),(conflict,0)]),headers=headers)
                self.assertEqual(response.status_code,409);self.assertEqual(store.snapshot(),baseline)
                self.assertEqual(client.post("/api/ingest",content=encode([(fresh,1)]),headers=headers).status_code,200)
                self.assertEqual(len(store.snapshot()),2)
