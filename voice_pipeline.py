from __future__ import annotations

import asyncio
import hashlib
import json
import re
from pathlib import Path
from typing import Any, Dict, List

from pydub import AudioSegment

try:
    from mutagen.mp3 import MP3
except Exception:
    MP3 = None

from timeline_planner import _walk_nodes, normalize_present_spec

try:
    import edge_tts
except Exception:
    edge_tts = None


DEFAULT_PROVIDER = "edge_tts"
DEFAULT_VOICE = "zh-CN-XiaoxiaoNeural"
DEFAULT_RATE = "+0%"
DEFAULT_PITCH = "+0Hz"
DEFAULT_VOLUME = "+0%"
SENTENCE_SPLIT_PATTERN = r"(?<=[\u3002\uff01\uff1f!?\uff1b;,.\uff0c])"
CLAUSE_SPLIT_PATTERN = r"([\uff0c,\u3001\uff1a:])"


def _split_subtitle_text(text: str, max_chars: int = 22) -> List[str]:
    source = str(text or "").strip()
    if not source:
        return []

    sentence_chunks = [part.strip() for part in re.split(SENTENCE_SPLIT_PATTERN, source) if part.strip()]
    if not sentence_chunks:
        sentence_chunks = [source]

    result: List[str] = []
    for chunk in sentence_chunks:
        if len(chunk) <= max_chars:
            result.append(chunk)
            continue
        pieces = re.split(CLAUSE_SPLIT_PATTERN, chunk)
        buffer = ""
        for piece in pieces:
            if not piece:
                continue
            candidate = f"{buffer}{piece}".strip()
            if buffer and len(candidate) > max_chars:
                result.append(buffer.strip())
                buffer = piece.strip()
            else:
                buffer = candidate
        if buffer.strip():
            tail = buffer.strip()
            while len(tail) > max_chars:
                result.append(tail[:max_chars].strip())
                tail = tail[max_chars:].strip()
            if tail:
                result.append(tail)

    return [item for item in result if item]


def _build_relative_subtitle_segments(text: str, duration: float, max_chars: int = 22) -> List[Dict[str, Any]]:
    items = _split_subtitle_text(text, max_chars=max_chars)
    if not items:
        return []

    total_weight = sum(max(1, len(item.replace(" ", ""))) for item in items)
    cursor = 0.0
    segments: List[Dict[str, Any]] = []
    for index, item in enumerate(items, start=1):
        weight = max(1, len(item.replace(" ", "")))
        remaining = max(0.0, duration - cursor)
        if index == len(items):
            seg_duration = remaining
        else:
            seg_duration = duration * (weight / total_weight)
            seg_duration = min(seg_duration, remaining)
        seg_duration = max(0.12, round(seg_duration, 3))
        segments.append(
            {
                "index": index,
                "start": round(cursor, 3),
                "duration": seg_duration,
                "text": item,
            }
        )
        cursor += seg_duration

    if segments:
        total = sum(float(item["duration"]) for item in segments)
        drift = round(duration - total, 3)
        if abs(drift) > 1e-6:
            segments[-1]["duration"] = round(max(0.12, float(segments[-1]["duration"]) + drift), 3)
    return segments


def _collect_present_nodes(node: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Walk branches exactly as build_timeline_from_payload does, ensuring node IDs match the timeline plan."""
    results: List[Dict[str, Any]] = []
    branches = [child for child in (node.get("children") or []) if isinstance(child, dict)]
    for index, branch in enumerate(branches, start=1):
        branch_id = str(branch.get("node_id", branch.get("id", f"branch-{index}"))).strip() or f"branch-{index}"
        for node_id, branch_node in _walk_nodes(branch, branch_id):
            results.append({"node_id": node_id, "node": branch_node})
    return results


def _voice_cache_key(node_id: str, text: str, config: Dict[str, Any]) -> str:
    payload = json.dumps(
        {
            "node_id": node_id,
            "text": text,
            "provider": config.get("provider", DEFAULT_PROVIDER),
            "voice": config.get("voice", DEFAULT_VOICE),
            "rate": config.get("rate", DEFAULT_RATE),
            "pitch": config.get("pitch", DEFAULT_PITCH),
            "volume": config.get("volume", DEFAULT_VOLUME),
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.md5(payload.encode("utf-8")).hexdigest()


async def _generate_edge_tts_audio(text: str, output_path: Path, config: Dict[str, Any]) -> None:
    if edge_tts is None:
        raise RuntimeError("edge-tts is not installed")
    communicate = edge_tts.Communicate(
        text,
        config.get("voice", DEFAULT_VOICE),
        rate=config.get("rate", DEFAULT_RATE),
        volume=config.get("volume", DEFAULT_VOLUME),
        pitch=config.get("pitch", DEFAULT_PITCH),
    )
    await communicate.save(str(output_path))


def _audio_duration_seconds(path: Path) -> float:
    if MP3 is not None:
        try:
            return round(float(MP3(path).info.length), 3)
        except Exception:
            pass
    clip = AudioSegment.from_file(path)
    return round(len(clip) / 1000.0, 3)


async def _generate_manifest_async(
    payload: Dict[str, Any],
    output_dir: Path,
    provider: str = DEFAULT_PROVIDER,
    voice: str = DEFAULT_VOICE,
    rate: str = DEFAULT_RATE,
    pitch: str = DEFAULT_PITCH,
    volume: str = DEFAULT_VOLUME,
    force: bool = False,
    subtitle_max_chars: int = 22,
) -> Dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    config: Dict[str, Any] = {
        "provider": provider,
        "voice": voice,
        "rate": rate,
        "pitch": pitch,
        "volume": volume,
    }
    nodes = _collect_present_nodes(payload)
    manifest_nodes: Dict[str, Dict[str, Any]] = {}

    for item in nodes:
        node_id = str(item.get("node_id", "")).strip()
        node = item.get("node", {}) if isinstance(item.get("node", {}), dict) else {}
        if not node_id:
            continue
        spec = normalize_present_spec(node)
        narration = spec.narration.strip()
        subtitle_text = spec.subtitle_text.strip() or narration
        if not narration:
            continue

        cache_key = _voice_cache_key(node_id, narration, config)
        file_name = f"{node_id}_{cache_key[:12]}.mp3"
        audio_path = output_dir / file_name

        if force or not audio_path.exists():
            if provider != DEFAULT_PROVIDER:
                raise ValueError(f"Unsupported voice provider: {provider}")
            await _generate_edge_tts_audio(narration, audio_path, config)

        duration = _audio_duration_seconds(audio_path)
        segments = _build_relative_subtitle_segments(subtitle_text, duration, max_chars=subtitle_max_chars)
        manifest_nodes[node_id] = {
            "node_id": node_id,
            "title": spec.title,
            "provider": provider,
            "voice": voice,
            "rate": rate,
            "pitch": pitch,
            "volume": volume,
            "text": narration,
            "subtitle_text": subtitle_text,
            "audio_path": str(audio_path),
            "duration": duration,
            "subtitle_segments": segments,
        }

    return {
        "version": 1,
        "provider": provider,
        "voice": voice,
        "node_count": len(manifest_nodes),
        "nodes": manifest_nodes,
    }


def generate_voice_manifest(
    payload: Dict[str, Any],
    output_dir: str | Path,
    provider: str = DEFAULT_PROVIDER,
    voice: str = DEFAULT_VOICE,
    rate: str = DEFAULT_RATE,
    pitch: str = DEFAULT_PITCH,
    volume: str = DEFAULT_VOLUME,
    force: bool = False,
    subtitle_max_chars: int = 22,
) -> Dict[str, Any]:
    return asyncio.run(
        _generate_manifest_async(
            payload=payload,
            output_dir=Path(output_dir),
            provider=provider,
            voice=voice,
            rate=rate,
            pitch=pitch,
            volume=volume,
            force=force,
            subtitle_max_chars=subtitle_max_chars,
        )
    )


def write_voice_manifest(manifest: Dict[str, Any], output_json: str | Path) -> Path:
    output_path = Path(output_json)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return output_path