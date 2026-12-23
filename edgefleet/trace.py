"""Bounded per-device causal evidence, with future arrivals censored."""
from collections import Counter
from .analytics import Manifest, Policy, observation_status
from .model import Sample, MAX_TICK, integer

MAX_TRACE_TICKS=240

def trace(rows,manifest:Manifest,device:str,start:int,end:int,as_of:int,policy=Policy()):
    integer(start,"start",0,manifest.ticks-1)
    integer(end,"end",start+1,min(manifest.ticks,start+MAX_TRACE_TICKS))
    integer(as_of,"as_of",end-1,MAX_TICK)
    members=manifest.members()
    if type(device) is not str or device not in members:
        raise ValueError("unknown device")
    model=members[device]
    visible={}
    for sample,received in rows:
        if not isinstance(sample,Sample):
            raise ValueError("expected parsed Sample")
        integer(received,"received_tick",sample.observed_tick,MAX_TICK)
        if (sample.device!=device or not start<=sample.observed_tick<end
            or received>as_of or sample.session!="boot-a"
            or sample.sequence!=sample.observed_tick or sample.model!=model):
            continue
        if sample.observed_tick in visible:
            raise ValueError("duplicate trace key")
        visible[sample.observed_tick]=sample,received
    entries=[]
    for tick in range(start,end):
        arrived=visible.get(tick)
        status=observation_status(tick,arrived[1] if arrived else None,as_of,policy.late_after)
        entry={"observed_tick":tick,"status":status,"receipt_tick":None,"sample":None}
        if arrived:
            sample,received=arrived
            # Identity and time are supplied separately; only visible readings
            # are exported. No future receipt or truth inference from absence.
            entry["receipt_tick"]=received
            entry["sample"]={k:getattr(sample,k) for k in (
                 "temperature_c","humidity_pct","inference_ms","confidence","prediction","truth")}
        entries.append(entry)
    counts=Counter(e["status"] for e in entries)
    return {"schema":"edgefleet-device-trace-v1","synthetic":True,
            "device":device,"model":model,"session":"boot-a",
            "window":{"start":start,"end_exclusive":end,"as_of":as_of},
            "late_after":policy.late_after,
            "counts":{key:counts[key] for key in ("on_time","delayed","missing","pending")},
            "entries":entries}
