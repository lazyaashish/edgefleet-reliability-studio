"""Manifest-based, as-of analytics for a synthetic fleet.

This module never commands a device or deploys a model. Logical ticks, labels,
thresholds and model versions are part of a fictional experiment.
"""
from dataclasses import dataclass
from collections import Counter
from math import fsum
from fractions import Fraction
from .model import Sample, VERSIONS, LABELS, integer, MAX_TICK

@dataclass(frozen=True, slots=True)
class Manifest:
    """One sample per tick, boot-a session, fixed model cohort per device."""
    devices: int = 12
    ticks: int = 240

    def __post_init__(self):
        integer(self.devices, "devices", 2, 128)
        integer(self.ticks, "ticks", 1, 20000)

    def members(self):
        return {f"sensor-{i:03}": VERSIONS[i%2] for i in range(self.devices)}

    def matches(self, sample, *, members=None):
        members=self.members() if members is None else members
        return (members.get(sample.device)==sample.model
                and sample.session=="boot-a"
                and sample.sequence==sample.observed_tick
                and 0<=sample.observed_tick<self.ticks)

@dataclass(frozen=True, slots=True)
class Policy:
    late_after: int=3
    min_samples: int=60
    min_per_class: int=10
    min_coverage: float=.95
    max_class_shift: float=.15
    max_accuracy_drop: float=.05
    max_class_accuracy_drop: float=.15
    max_p95_ratio: float=1.2

    def __post_init__(self):
        from .model import number
        integer(self.late_after,"late_after",0,20000)
        integer(self.min_samples,"min_samples",1,1000000)
        integer(self.min_per_class,"min_per_class",1,1000000)
        for name in ("min_coverage","max_class_shift","max_accuracy_drop","max_class_accuracy_drop"):
            number(getattr(self,name),name,0,1)
        number(self.max_p95_ratio,"max_p95_ratio",1,100)

def p95(values):
    """Nearest rank, not interpolation. Null for an empty sample."""
    vals=sorted(values)
    return vals[(95*len(vals)+99)//100-1] if vals else None

def metrics(rows):
    counts=Counter(s.truth for s,_ in rows)
    hits=Counter(s.truth for s,_ in rows if s.prediction==s.truth)
    n=len(rows)
    return {"count":n,"correct":sum(hits.values()),
        "accuracy":sum(hits.values())/n if n else None,
        "p95_ms":p95(s.inference_ms for s,_ in rows),
        "mean_confidence":fsum(s.confidence for s,_ in rows)/n if n else None,
        "class_counts":{label:counts[label] for label in LABELS},
        "class_accuracy":{label:(hits[label]/counts[label] if counts[label] else None) for label in LABELS}}

def distribution_shift(a,b):
    if not a["count"] or not b["count"]:
        return None
    return .5*sum(abs(a["class_counts"][k]/a["count"]-b["class_counts"][k]/b["count"]) for k in LABELS)

def runs(ticks):
    """Separate contiguous anomalies, rather than imply every tick in a range failed."""
    first=last=None
    for tick in sorted(ticks):
        if last is not None and tick!=last+1:
            yield first,last
            first=None
        if first is None:
            first=tick
        last=tick
    if first is not None:
        yield first,last

def observation_status(tick, received, as_of, late_after):
    """Status using only receipt-visible evidence, not eventual simulator truth."""
    if received is None or received>as_of:
        return "missing" if as_of-tick>late_after else "pending"
    return "delayed" if received-tick>late_after else "on_time"

def assess(rows,manifest:Manifest,start:int,end:int,as_of:int,policy=Policy()):
    """Read a *settled or unsettled* historical window [start,end) at as_of.

    A row with receipt after as_of is invisible. An absent tick still within
    the lateness allowance is pending, not lost. Unknown/wrong-session or
    wrong-model rows are excluded and counted, preventing false coverage.
    IDs are expected to be unique (as provided by Store.snapshot).
    """
    integer(start,"start",0,manifest.ticks-1)
    integer(end,"end",start+1,manifest.ticks)
    integer(as_of,"as_of",end-1,MAX_TICK)
    members=manifest.members()
    by_device={device:[] for device in members}
    unexpected=0
    seen=set()
    for sample,received in rows:
        if not isinstance(sample,Sample):
            raise ValueError("expected parsed Sample")
        integer(received,"received_tick",sample.observed_tick,MAX_TICK)
        if not start<=sample.observed_tick<end or received>as_of:
            continue
        if sample.key in seen:
            raise ValueError("duplicate snapshot key")
        seen.add(sample.key)
        if (members.get(sample.device)!=sample.model or sample.session!="boot-a"
                or sample.sequence!=sample.observed_tick):
            unexpected+=1
            continue
        by_device[sample.device].append((sample,received))

    window=end-start
    records=[]
    grouped={v:[] for v in VERSIONS}
    incidents=[]
    for device,model in members.items():
        rows=by_device[device]
        grouped[model].extend(rows)
        observed={s.observed_tick for s,_ in rows}
        receipts={s.observed_tick:r for s,r in rows}
        status_ticks={k:[] for k in ("missing","pending","delayed","on_time")}
        for t in range(start,end):
            status_ticks[observation_status(t,receipts.get(t),as_of,policy.late_after)].append(t)
        missing_ticks=status_ticks["missing"]
        pending_ticks=status_ticks["pending"]
        delayed_ticks=status_ticks["delayed"]
        info={"device":device,"model":model,"expected":window,"received":len(rows),
              "missing":len(missing_ticks),"pending":len(pending_ticks),"delayed":len(delayed_ticks),
              "coverage":len(rows)/window, "observed_through":max(observed,default=None),
              "metrics":metrics(rows)}
        records.append(info)
        for kind,ticks,detail in (
            ("missing",missing_ticks,"Expected samples absent beyond lateness allowance"),
            ("delayed",delayed_ticks,"Samples arrived beyond lateness allowance")):
            for first,last in runs(ticks):
                incidents.append({"kind":kind,"device":device,"model":model,
                    "count":last-first+1,"first_tick":first,"last_tick":last,"detail":detail})
    cohorts={}
    for v in VERSIONS:
        dev=[r for r in records if r["model"]==v]
        sums={key:sum(r[key] for r in dev) for key in ("expected","received","missing","pending","delayed")}
        cohorts[v]={**sums,"coverage":sums["received"]/sums["expected"],
                    "device_count":len(dev),"minimum_device_coverage":min(r["coverage"] for r in dev),
                    "metrics":metrics(grouped[v])}
    a,b=(cohorts[v]["metrics"] for v in VERSIONS)
    shift=distribution_shift(a,b)
    drop=(a["accuracy"]-b["accuracy"] if a["accuracy"] is not None and b["accuracy"] is not None else None)
    # Compare decimal-valued policy thresholds and exact count ratios rather
    # than round binary floats at the strict decision boundary. Displayed
    # floating-point estimates never determine the gate.
    exact=lambda v: Fraction(str(v))
    acc=lambda m: Fraction(m["correct"],m["count"])
    exact_shift=(sum(abs(Fraction(a["class_counts"][k],a["count"])-Fraction(b["class_counts"][k],b["count"])) for k in LABELS)/2
                 if a["count"] and b["count"] else None)
    # Compare without division so a zero baseline is handled correctly.
    ratio=(b["p95_ms"]/a["p95_ms"] if a["p95_ms"] and b["p95_ms"] is not None else None)
    slow=(a["p95_ms"] is not None and b["p95_ms"] is not None
          and exact(b["p95_ms"])>exact(a["p95_ms"])*exact(policy.max_p95_ratio))

    evidence_gaps=[]
    if unexpected:
        evidence_gaps.append("unexpected_manifest_rows")
    for v in VERSIONS:
        c=cohorts[v]
        m=c["metrics"]
        if c["received"]<policy.min_samples:
            evidence_gaps.append(f"{v}_sample_count")
        if any(m["class_counts"][label]<policy.min_per_class for label in LABELS):
            evidence_gaps.append(f"{v}_class_support")
        if min(Fraction(r["received"],r["expected"]) for r in records if r["model"]==v)<exact(policy.min_coverage):
            evidence_gaps.append(f"{v}_device_coverage")
        if c["pending"]:
            evidence_gaps.append(f"{v}_pending")
    if exact_shift is None or exact_shift>exact(policy.max_class_shift):
        evidence_gaps.append("class_mix_incomparable")
    class_drops={label:(a["class_accuracy"][label]-b["class_accuracy"][label]
                        if a["class_accuracy"][label] is not None and b["class_accuracy"][label] is not None else None)
                 for label in LABELS}
    regressions=[]
    if drop is not None and acc(a)-acc(b)>exact(policy.max_accuracy_drop):
        regressions.append("accuracy_drop")
    if slow:
        regressions.append("latency_regression")
    hits={v:Counter(s.truth for s,_ in grouped[v] if s.prediction==s.truth) for v in VERSIONS}
    for label,delta in class_drops.items():
        if (delta is not None and min(a["class_counts"][label],b["class_counts"][label])>=policy.min_per_class
                and Fraction(hits["baseline"][label],a["class_counts"][label])-Fraction(hits["candidate"][label],b["class_counts"][label])>exact(policy.max_class_accuracy_drop)):
            regressions.append(f"class_accuracy_drop_{label}")
    # Evidence gaps prevent an apparently safe decision or a confident
    # causal regression claim. Regression signals are still shown.
    decision="hold" if evidence_gaps else "block" if regressions else "review"
    for code in regressions:
        incidents.append({"kind":code,"device":None,"model":"candidate","count":None,
            "first_tick":start,"last_tick":end-1,
            "detail":"Observed cohort difference; not proof of causality"})
    return {"schema":"edgefleet-window-v1","synthetic":True,
        "window":{"start":start,"end_exclusive":end,"as_of":as_of},
        "policy":{name:getattr(policy,name) for name in policy.__dataclass_fields__},
        "devices":records,"cohorts":cohorts,"unexpected":unexpected,
        "incidents":incidents,"comparison":{"accuracy_drop":drop,"p95_ratio":ratio,
            "truth_mix_total_variation":shift,"class_accuracy_drops":class_drops,
            "method":"unpaired synthetic cohorts"},
        "decision":{"state":decision,"evidence_gaps":evidence_gaps,"regressions":regressions,
            "advisory_only":True}}
