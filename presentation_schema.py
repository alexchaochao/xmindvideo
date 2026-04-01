from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List


@dataclass
class ImageSpec:
    src: str = ""
    fit: str = "cover"
    focal: str = "center"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class PresentationSpec:
    node_type: str = "point"
    title: str = ""
    subtitle: str = ""
    bullets: List[str] = field(default_factory=list)
    keywords: List[str] = field(default_factory=list)
    narration: str = ""
    subtitle_text: str = ""
    image: ImageSpec = field(default_factory=ImageSpec)
    card_template: str = "title_only"
    min_duration: float = 1.8
    pause_after: float = 0.2
    emphasis_ranges: List[Dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class TimelineEvent:
    id: str
    kind: str
    branch_id: str
    node_id: str
    start: float
    duration: float
    payload: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)
