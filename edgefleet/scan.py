"""Bounded multiresolution investigation to expose short-lived regressions.

One receipt cutoff and one database snapshot for the global and local views.
Overlapping slices are correlated, so their counts are never added as unique
samples or treated as independent significance tests. A BLOCK is an advisory
threshold result, not an automated deployment action.
"""
from bisect import bisect_left
from collections import Counter
from itertools import islice
from .analytics import Manifest, Policy, assess
from .model import Sample, integer, MAX_TICK

WINDOW_WIDTHS=(30,60)
MAX_WINDOWS=128
MAX_ROWS=100_000
MAX_EXPECTED_WORK=600_000

def plan_windows(start:int,end:int):
    """Two fixed scales, half-window staggering, and final back-aligned slice.

    Using full-width final slices avoids an arbitrarily tiny trailing window.
    Short ranges get exactly one slice, never a duplicated global report.
    """
    if type(start) is not int or type(end) is not int or start<0 or start>=end:
        raise ValueError("invalid scan bounds")
    spans=set()
    for width in WINDOW_WIDTHS:
        if end-start<=width:
            spans.add((start,end))
        else:
            # Preflight the count as well as the final deduplicated count.
            if (end-start-width)//(width//2)+1>MAX_WINDOWS:
                raise ValueError("scan exceeds window budget; narrow the range")
            for left in range(start,end-width+1,width//2):
                spans.add((left,left+width))
            spans.add((end-width,end))
    if len(spans)>MAX_WINDOWS:
        raise ValueError("scan exceeds window budget; narrow the range")
    return sorted(spans)

def summarize(report):
    a,b=report["cohorts"]["baseline"],report["cohorts"]["candidate"]
    return {"window":report["window"],"decision":report["decision"],
            "cohorts":{v:{"expected":c["expected"],"received":c["received"],
                "pending":c["pending"],"missing":c["missing"],"delayed":c["delayed"],
                "minimum_device_coverage":c["minimum_device_coverage"],
                "accuracy":c["metrics"]["accuracy"],"p95_ms":c["metrics"]["p95_ms"],
                "class_counts":c["metrics"]["class_counts"],"class_accuracy":c["metrics"]["class_accuracy"]}
                for v,c in (("baseline",a),("candidate",b))},
            "comparison":report["comparison"],"unexpected":report["unexpected"]}

def union_spans(blocked):
    """Union of windows with supported regression, not exact failing ticks."""
    merged=[]
    for left,right in blocked:
        if not merged or left>merged[-1][1]:
            merged.append([left,right])
        else:
            merged[-1][1]=max(merged[-1][1],right)
    return [{"start":a,"end_exclusive":b} for a,b in merged]

def investigate(rows,manifest:Manifest,start:int,end:int,as_of:int,policy=Policy()):
    integer(start,"start",0,manifest.ticks-1)
    integer(end,"end",start+1,manifest.ticks)
    integer(as_of,"as_of",end-1,MAX_TICK)
    spans=plan_windows(start,end)
    expected_work=manifest.devices*((end-start)+sum(right-left for left,right in spans))
    if expected_work>MAX_EXPECTED_WORK:
        raise ValueError("scan exceeds evaluation budget; narrow the range")
    snapshot=list(islice(rows,MAX_ROWS+1))
    if len(snapshot)>MAX_ROWS:
        raise ValueError("scan exceeds snapshot row budget")
    aggregate=summarize(assess(snapshot,manifest,start,end,as_of,policy))
    # assess validates identity uniqueness and receipt bounds for the full
    # supplied snapshot. Index once, then pass only observed slices to assess.
    visible=sorted(((s,r) for s,r in snapshot if start<=s.observed_tick<end and r<=as_of),
                   key=lambda pair:pair[0].observed_tick)
    ticks=[s.observed_tick for s,_ in visible]
    windows=[]
    for left,right in spans:
        if (left,right)==(start,end):
            result=aggregate
        else:
            a,b=bisect_left(ticks,left),bisect_left(ticks,right)
            result=summarize(assess(visible[a:b],manifest,left,right,as_of,policy))
        windows.append(result)
    counts=Counter(w["decision"]["state"] for w in windows)
    flagged=[w for w in windows if w["decision"]["state"]=="block"]
    gaps=[w for w in windows if w["decision"]["state"]=="hold"]
    global_state=aggregate["decision"]["state"]
    state="block" if flagged or global_state=="block" else "hold" if gaps or global_state=="hold" else "review"
    reasons=[]
    if global_state=="block": reasons.append("global_regression")
    if flagged: reasons.append("supported_local_regression")
    if global_state=="hold": reasons.append("global_evidence_gap")
    if gaps: reasons.append("local_evidence_gap")
    # Rank supported blocks with largest observed accuracy drop then latency
    # ratio, then by time. This is a navigation aid, not a severity score.
    worst=max(flagged,key=lambda w:(w["comparison"]["accuracy_drop"] if w["comparison"]["accuracy_drop"] is not None else -2,
                  w["comparison"]["p95_ratio"] if w["comparison"]["p95_ratio"] is not None else -1,
                  -w["window"]["start"],-w["window"]["end_exclusive"]),default=None)
    return {"schema":"edgefleet-scan-v1","synthetic":True,"window":aggregate["window"],
            "method":{"widths":list(WINDOW_WIDTHS),"stride":"half_width",
                      "boundary":"back_align_final","overlap":"correlated; never sum observations",
                      "max_windows":MAX_WINDOWS,"max_expected_work":MAX_EXPECTED_WORK,
                      "expected_evaluations":expected_work},
            "policy":{k:getattr(policy,k) for k in policy.__dataclass_fields__},
            "global":aggregate,"windows":windows,"counts":{k:counts[k] for k in ("block","hold","review")},
            "blocking_spans":union_spans([(w["window"]["start"],w["window"]["end_exclusive"]) for w in flagged]),
            "worst_local":worst["window"] if worst else None,
            "decision":{"state":state,"reasons":reasons,"advisory_only":True}}
