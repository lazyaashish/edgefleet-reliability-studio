"""Deterministic synthetic truth and explicitly scheduled fault injection."""
import random
from dataclasses import dataclass
from .model import Sample, LABELS, VERSIONS

@dataclass(frozen=True)
class Delivery:
    received_tick: int
    sample: Sample

def generate(seed=72, devices=12, ticks=240, fault=True):
    if type(devices) is not int or not 2 <= devices <= 128:
        raise ValueError("devices must be 2..128")
    if type(ticks) is not int or not 1 <= ticks <= 20000:
        raise ValueError("ticks must be 1..20000")
    rng = random.Random(seed)
    deliveries = []
    for device in range(devices):
        model = VERSIONS[device % 2]
        for tick in range(ticks):
            truth = LABELS[(tick // 17 + device) % len(LABELS)]
            temperature = {"normal":22,"warm":32,"humid":25}[truth]+rng.uniform(-2,2)
            humidity = (78 if truth == "humid" else 48)+rng.uniform(-5,5)
            error = rng.random() < (0.025 if model == "baseline" else 0.035)
            prediction = rng.choice([x for x in LABELS if x != truth]) if error else truth
            latency = (24 if model == "baseline" else 18) + rng.uniform(-3,3)
            confidence = 0.85+rng.uniform(-.1,.1)
            # Candidate model has a deliberate degraded interval, not an actual model benchmark.
            if fault and model == "candidate" and 100 <= tick < 135:
                latency += 45
                if tick % 3 == 0:
                    prediction = LABELS[(LABELS.index(truth)+1)%len(LABELS)]
                    confidence = .51
            if fault and device == 0 and 55 <= tick < 65:
                continue  # simulate missing samples; sequence numbers preserve holes
            sample = Sample.parse(dict(device=f"sensor-{device:03}",session="boot-a",sequence=tick,
                observed_tick=tick,model=model,temperature_c=round(temperature,2),
                humidity_pct=round(humidity,2),inference_ms=round(latency,2),
                confidence=round(confidence,3),prediction=prediction,truth=truth))
            delay = 25 if fault and device == 1 and 30 <= tick < 45 else 0
            deliveries.append(Delivery(tick+delay,sample))
            if fault and device == 2 and tick % 20 == 0:
                deliveries.append(Delivery(tick+1,sample))
    return sorted(deliveries,key=lambda x:(x.received_tick,x.sample.device,x.sample.sequence))
