"""Strict versioned wire schema. All readings are fictional."""
from dataclasses import dataclass, asdict
import math
import re
from typing import Mapping, Any

ID = re.compile(r"^[a-z][a-z0-9-]{0,31}$")
VERSIONS = ("baseline", "candidate")
LABELS = ("normal", "warm", "humid")
MAX_TICK = 2**53 - 1

def integer(v: Any, name: str, lo: int, hi: int) -> int:
    if type(v) is not int or not lo <= v <= hi:
        raise ValueError(f"invalid {name}")
    return v

def number(v: Any, name: str, lo: float, hi: float) -> float:
    if type(v) not in (int, float) or not lo <= v <= hi or not math.isfinite(v):
        raise ValueError(f"invalid {name}")
    return float(v)

def ident(v: Any, name: str) -> str:
    if type(v) is not str or not ID.fullmatch(v):
        raise ValueError(f"invalid {name}")
    return v

@dataclass(frozen=True, slots=True)
class Sample:
    device: str
    session: str
    sequence: int
    observed_tick: int
    model: str
    temperature_c: float
    humidity_pct: float
    inference_ms: float
    confidence: float
    prediction: str
    truth: str

    @classmethod
    def parse(cls, obj: Mapping[str, Any]) -> "Sample":
        if not isinstance(obj, Mapping) or set(obj) != set(cls.__dataclass_fields__):
            raise ValueError("unexpected sample fields")
        if obj["model"] not in VERSIONS or type(obj["model"]) is not str:
            raise ValueError("invalid model")
        if any(type(obj[k]) is not str or obj[k] not in LABELS for k in ("prediction", "truth")):
            raise ValueError("invalid class")
        return cls(
            ident(obj["device"],"device"), ident(obj["session"],"session"),
            integer(obj["sequence"],"sequence",0,MAX_TICK),
            integer(obj["observed_tick"],"observed_tick",0,MAX_TICK),
            obj["model"], number(obj["temperature_c"],"temperature_c",-40,85),
            number(obj["humidity_pct"],"humidity_pct",0,100),
            number(obj["inference_ms"],"inference_ms",0,10000),
            number(obj["confidence"],"confidence",0,1), obj["prediction"], obj["truth"]
        )

    def to_dict(self):
        return asdict(self)

    @property
    def key(self):
        return self.device, self.session, self.sequence
