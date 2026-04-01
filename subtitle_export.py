from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List


def _format_srt_timestamp(seconds: float) -> str:
    total_ms = max(0, int(round(seconds * 1000)))
    hours = total_ms // 3600000
    remainder = total_ms % 3600000
    minutes = remainder // 60000
    remainder %= 60000
    secs = remainder // 1000
    millis = remainder % 1000
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def build_subtitle_segments(plan: Dict[str, Any]) -> List[Dict[str, Any]]:
    events = plan.get("events", []) if isinstance(plan, dict) else []
    segments: List[Dict[str, Any]] = []
    order = 1
    for event in events:
        if not isinstance(event, dict) or str(event.get("kind", "")).strip() != "subtitle_segment":
            continue
        payload = event.get("payload", {}) if isinstance(event.get("payload", {}), dict) else {}
        base_start = float(event.get("start", 0.0))
        node_id = str(event.get("node_id", "")).strip()
        relative_segments = payload.get("segments", []) if isinstance(payload.get("segments", []), list) else []
        if relative_segments:
            for item in relative_segments:
                if not isinstance(item, dict):
                    continue
                start = base_start + float(item.get("start", 0.0))
                duration = float(item.get("duration", 0.0))
                text = str(item.get("text", "")).strip()
                if not text:
                    continue
                segments.append(
                    {
                        "index": order,
                        "node_id": node_id,
                        "start": round(start, 3),
                        "end": round(start + duration, 3),
                        "duration": round(duration, 3),
                        "text": text,
                    }
                )
                order += 1
            continue

        text = str(payload.get("text", "")).strip()
        duration = float(event.get("duration", 0.0))
        if not text:
            continue
        segments.append(
            {
                "index": order,
                "node_id": node_id,
                "start": round(base_start, 3),
                "end": round(base_start + duration, 3),
                "duration": round(duration, 3),
                "text": text,
            }
        )
        order += 1
    return segments


def build_srt_text(segments: List[Dict[str, Any]]) -> str:
    blocks: List[str] = []
    for item in segments:
        start = _format_srt_timestamp(float(item.get("start", 0.0)))
        end = _format_srt_timestamp(float(item.get("end", 0.0)))
        text = str(item.get("text", "")).strip()
        if not text:
            continue
        blocks.append(f"{int(item.get('index', len(blocks) + 1))}\n{start} --> {end}\n{text}")
    return "\n\n".join(blocks) + ("\n" if blocks else "")


def write_subtitle_outputs(plan: Dict[str, Any], output_srt: str | Path | None = None, output_json: str | Path | None = None) -> Dict[str, Any]:
    segments = build_subtitle_segments(plan)
    result = {
        "version": 1,
        "topic": plan.get("topic", "Untitled") if isinstance(plan, dict) else "Untitled",
        "count": len(segments),
        "segments": segments,
    }

    if output_json:
        output_json_path = Path(output_json)
        output_json_path.parent.mkdir(parents=True, exist_ok=True)
        output_json_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    if output_srt:
        output_srt_path = Path(output_srt)
        output_srt_path.parent.mkdir(parents=True, exist_ok=True)
        output_srt_path.write_text(build_srt_text(segments), encoding="utf-8")

    return result