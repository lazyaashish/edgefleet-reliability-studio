"""Bounded strict JSON envelope for local synthetic inputs."""
import json
from .model import Sample, integer, MAX_TICK

MAX_BYTES=512*1024
MAX_ROWS=1000

class BadWire(ValueError): pass
class TooLarge(BadWire): pass

def _pairs(pairs):
    result={}
    for k,v in pairs:
        if k in result: raise BadWire("duplicate JSON key")
        result[k]=v
    return result

def _constant(value):
    raise BadWire("nonfinite JSON number")

def decode(payload:bytes,manifest):
    if len(payload)>MAX_BYTES: raise TooLarge("body too large")
    try:
        obj=json.loads(payload.decode("utf-8",errors="strict"),object_pairs_hook=_pairs,parse_constant=_constant)
    except (UnicodeError,ValueError,RecursionError,OverflowError) as exc:
        raise BadWire("invalid JSON") from exc
    if not isinstance(obj,dict) or set(obj)!={"schema","synthetic","rows"}:
        raise BadWire("invalid envelope")
    if obj["schema"]!="edgefleet-batch-v1" or obj["synthetic"] is not True:
        raise BadWire("only synthetic v1 supported")
    if not isinstance(obj["rows"],list): raise BadWire("rows must be a list")
    if len(obj["rows"])>MAX_ROWS: raise TooLarge("batch too large")
    rows=[]
    members=manifest.members()
    for row in obj["rows"]:
        if not isinstance(row,dict) or set(row)!={"sample","received_tick"}:
            raise BadWire("invalid row")
        try:
            sample=Sample.parse(row["sample"])
            tick=integer(row["received_tick"],"received_tick",sample.observed_tick,MAX_TICK)
        except (ValueError,TypeError,OverflowError) as exc:
            raise BadWire("invalid sample") from exc
        if not manifest.matches(sample,members=members): raise BadWire("sample inconsistent with manifest")
        rows.append((sample,tick))
    return rows

def encode(rows):
    return json.dumps({"schema":"edgefleet-batch-v1","synthetic":True,
                       "rows":[{"sample":s.to_dict(),"received_tick":r} for s,r in rows]},
                      separators=(",",":"),allow_nan=False).encode("utf-8")
