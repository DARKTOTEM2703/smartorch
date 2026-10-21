"""SessionMetrics: observabilidad de sesión para SmartOrch."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class SessionMetrics:
    # Tokens
    tokens_in: int = 0
    tokens_out: int = 0

    # Contexto
    context_evictions: int = 0
    context_recalls: int = 0

    # Técnicas activadas
    technique_activations: dict[str, int] = field(default_factory=dict)

    # Calidad
    confidence_scores: list[int] = field(default_factory=list)
    test_pass_rate: Optional[float] = None
    backtrack_count: int = 0
    repair_count: int = 0

    # Tiempo
    _start: float = field(default_factory=time.time)

    def elapsed_seconds(self) -> float:
        return round(time.time() - self._start, 2)

    def activate(self, technique: str) -> None:
        self.technique_activations[technique] = self.technique_activations.get(technique, 0) + 1

    def add_confidence(self, score: int) -> None:
        self.confidence_scores.append(score)

    def avg_confidence(self) -> Optional[float]:
        if not self.confidence_scores:
            return None
        return round(sum(self.confidence_scores) / len(self.confidence_scores), 1)

    def to_dict(self) -> dict:
        return {
            "tokens_in": self.tokens_in,
            "tokens_out": self.tokens_out,
            "context_evictions": self.context_evictions,
            "context_recalls": self.context_recalls,
            "technique_activations": self.technique_activations,
            "avg_confidence": self.avg_confidence(),
            "test_pass_rate": self.test_pass_rate,
            "backtrack_count": self.backtrack_count,
            "repair_count": self.repair_count,
            "elapsed_seconds": self.elapsed_seconds(),
        }
