from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Set, Tuple

from timeline_planner import ALLOWED_CARD_TEMPLATES, ALLOWED_NODE_TYPES, _walk_nodes



def _is_remote_path(value: str) -> bool:
    lowered = str(value or "").strip().lower()
    return lowered.startswith("http://") or lowered.startswith("https://")


def _iter_branch_nodes(payload: Dict[str, Any]) -> List[Tuple[str, Dict[str, Any]]]:
    results: List[Tuple[str, Dict[str, Any]]] = []
    branches = [child for child in (payload.get("children") or []) if isinstance(child, dict)]
    for index, branch in enumerate(branches, start=1):
        branch_id = str(branch.get("node_id", branch.get("id", f"branch-{index}"))).strip() or f"branch-{index}"
        results.extend(_walk_nodes(branch, branch_id))
    return results


def _append_issue(issues: List[Dict[str, Any]], level: str, path: str, message: str) -> None:
    issues.append({"level": level, "path": path, "message": message})


def _check_text_limits(issues: List[Dict[str, Any]], path: str, present: Dict[str, Any]) -> None:
    title = str(present.get("title", "")).strip()
    subtitle = str(present.get("subtitle", "")).strip()
    subtitle_text = str(present.get("subtitle_text", "")).strip()
    narration = str(present.get("narration", "")).strip()
    bullets = present.get("bullets", [])

    if title and len(title) > 32:
        _append_issue(issues, "warning", path + ".present.title", f"title is long ({len(title)} chars)")
    if subtitle and len(subtitle) > 48:
        _append_issue(issues, "warning", path + ".present.subtitle", f"subtitle is long ({len(subtitle)} chars)")
    if subtitle_text and len(subtitle_text) > 72:
        _append_issue(issues, "warning", path + ".present.subtitle_text", f"subtitle_text is long ({len(subtitle_text)} chars)")
    if narration and len(narration) > 180:
        _append_issue(issues, "warning", path + ".present.narration", f"narration is long ({len(narration)} chars)")
    if isinstance(bullets, list):
        if len(bullets) > 4:
            _append_issue(issues, "warning", path + ".present.bullets", f"too many bullets ({len(bullets)})")
        for index, bullet in enumerate(bullets, start=1):
            bullet_text = str(bullet).strip()
            if bullet_text and len(bullet_text) > 28:
                _append_issue(issues, "warning", f"{path}.present.bullets[{index - 1}]", f"bullet is long ({len(bullet_text)} chars)")


def _validate_node(
    node: Dict[str, Any],
    path: str,
    issues: List[Dict[str, Any]],
    base_dir: Path,
    seen_ids: Set[str],
) -> None:
    topic = str(node.get("topic", "")).strip()
    if not topic:
        _append_issue(issues, "error", path + ".topic", "topic is required")

    node_id = str(node.get("node_id", node.get("id", ""))).strip()
    if node_id:
        if node_id in seen_ids:
            _append_issue(issues, "error", path + ".id", f"duplicate node id: {node_id}")
        seen_ids.add(node_id)

    raw_node_type = str(node.get("node_type", "")).strip().lower()
    if raw_node_type and raw_node_type not in ALLOWED_NODE_TYPES and raw_node_type != "normal":
        _append_issue(issues, "warning", path + ".node_type", f"unknown node_type: {raw_node_type}")

    present = node.get("present", {})
    if present is not None and not isinstance(present, dict):
        _append_issue(issues, "error", path + ".present", "present must be an object")
        present = {}
    if isinstance(present, dict):
        raw_template = str(present.get("card_template", "")).strip().lower()
        if raw_template and raw_template not in ALLOWED_CARD_TEMPLATES:
            _append_issue(issues, "warning", path + ".present.card_template", f"unknown card_template: {raw_template}")

        image = present.get("image", {})
        if image is not None and not isinstance(image, dict):
            _append_issue(issues, "error", path + ".present.image", "image must be an object")
        elif isinstance(image, dict):
            image_src = str(image.get("src", "")).strip()
            if image_src and not _is_remote_path(image_src):
                image_path = Path(image_src)
                resolved = image_path if image_path.is_absolute() else base_dir / image_path
                if not resolved.exists():
                    _append_issue(issues, "warning", path + ".present.image.src", f"image not found: {image_src}")
        _check_text_limits(issues, path, present)

    children = node.get("children", [])
    if children is not None and not isinstance(children, list):
        _append_issue(issues, "error", path + ".children", "children must be an array")
        children = []
    for index, child in enumerate(children or []):
        if not isinstance(child, dict):
            _append_issue(issues, "error", f"{path}.children[{index}]", "child must be an object")
            continue
        _validate_node(child, f"{path}.children[{index}]", issues, base_dir, seen_ids)

    summaries = node.get("summaries", [])
    if summaries is not None and not isinstance(summaries, list):
        _append_issue(issues, "error", path + ".summaries", "summaries must be an array")
        summaries = []
    for index, item in enumerate(summaries or []):
        if not isinstance(item, dict):
            _append_issue(issues, "error", f"{path}.summaries[{index}]", "summary must be an object")
            continue
        _validate_node(item, f"{path}.summaries[{index}]", issues, base_dir, seen_ids)


def _validate_voice_manifest(
    payload: Dict[str, Any],
    voice_manifest: Dict[str, Any],
    issues: List[Dict[str, Any]],
    base_dir: Path,
) -> None:
    nodes = voice_manifest.get("nodes", {}) if isinstance(voice_manifest, dict) else {}
    if not isinstance(nodes, dict):
        _append_issue(issues, "error", "voice_manifest.nodes", "voice manifest nodes must be an object")
        return

    expected_ids = {node_id for node_id, _ in _iter_branch_nodes(payload)}
    manifest_ids = {str(node_id).strip() for node_id in nodes.keys() if str(node_id).strip()}

    missing_ids = sorted(expected_ids - manifest_ids)
    extra_ids = sorted(manifest_ids - expected_ids)
    if missing_ids:
        _append_issue(issues, "warning", "voice_manifest.nodes", f"missing manifest nodes: {len(missing_ids)}")
    if extra_ids:
        _append_issue(issues, "warning", "voice_manifest.nodes", f"extra manifest nodes: {len(extra_ids)}")

    for node_id, item in nodes.items():
        if not isinstance(item, dict):
            _append_issue(issues, "error", f"voice_manifest.nodes.{node_id}", "manifest node must be an object")
            continue
        audio_path = str(item.get("audio_path", "")).strip()
        if audio_path:
            audio_file = Path(audio_path)
            resolved = audio_file if audio_file.is_absolute() else base_dir / audio_file
            if not resolved.exists():
                _append_issue(issues, "warning", f"voice_manifest.nodes.{node_id}.audio_path", f"audio file not found: {audio_path}")


def validate_payload(
    payload: Any,
    base_dir: str | Path = ".",
    voice_manifest: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    issues: List[Dict[str, Any]] = []
    base_path = Path(base_dir)

    if not isinstance(payload, dict):
        return {
            "valid": False,
            "error_count": 1,
            "warning_count": 0,
            "issues": [{"level": "error", "path": "$", "message": "payload must be an object with topic"}],
            "stats": {},
        }

    seen_ids: Set[str] = set()
    _validate_node(payload, "$", issues, base_path, seen_ids)
    if voice_manifest is not None:
        _validate_voice_manifest(payload, voice_manifest, issues, base_path)

    error_count = sum(1 for issue in issues if issue.get("level") == "error")
    warning_count = sum(1 for issue in issues if issue.get("level") == "warning")
    nodes = _iter_branch_nodes(payload)
    stats = {
        "topic": str(payload.get("topic", "")).strip(),
        "branch_count": len([child for child in (payload.get("children") or []) if isinstance(child, dict)]),
        "node_count": len(nodes),
    }
    return {
        "valid": error_count == 0,
        "error_count": error_count,
        "warning_count": warning_count,
        "issues": issues,
        "stats": stats,
    }
