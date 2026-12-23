"""Experiment identity and deterministic startup/replay utilities."""
from dataclasses import dataclass, asdict
from .analytics import Manifest
from .model import integer
from .simulator import generate

@dataclass(frozen=True,slots=True)
class Scenario:
    seed: int=72
    devices: int=12
    ticks: int=240
    faults: bool=True

    def __post_init__(self):
        integer(self.seed,"seed",0,2**32-1)
        Manifest(self.devices,self.ticks)
        if type(self.faults) is not bool: raise ValueError("invalid faults flag")
        # Bound memory as well as the size of a single ingest call.
        if self.devices*self.ticks>100_000:
            raise ValueError("scenario exceeds 100000 expected samples")

    @property
    def manifest(self): return Manifest(self.devices,self.ticks)

    def to_dict(self): return {"schema":"edgefleet-scenario-v1","synthetic":True,**asdict(self)}

def initialize(store,scenario:Scenario):
    store.bind_experiment(scenario.to_dict())

def seed(store,scenario:Scenario):
    initialize(store,scenario)
    deliveries=generate(seed=scenario.seed,devices=scenario.devices,ticks=scenario.ticks,fault=scenario.faults)
    delivery_count=len(deliveries)
    inserted=duplicates=0
    store.begin_seed()
    try:
        for i in range(0,len(deliveries),1000):
            result=store.ingest((x.sample,x.received_tick) for x in deliveries[i:i+1000])
            inserted+=result.inserted
            duplicates+=result.duplicates
        del deliveries
        store.verify_fixture()
    except Exception:
        # A process kill may leave 'seeding'; reopening preserves that
        # state as incomplete work. The next deterministic replay resumes.
        store.mark_seed_failed()
        raise
    return {"deliveries":delivery_count,"inserted":inserted,"duplicates":duplicates}
