from dataclasses import asdict, dataclass


@dataclass
class Verdict:
    name: str
    stage: str  # input | tool | output
    passed: bool
    reason: str = ""
    latency_ms: float = 0.0

    def to_dict(self) -> dict:
        return asdict(self)
