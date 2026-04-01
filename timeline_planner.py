from __future__ import annotations

from dataclasses import asdict
from typing import Any, Dict, List, Tuple

from presentation_schema import ImageSpec, PresentationSpec, TimelineEvent


ALLOWED_NODE_TYPES = {"chapter", "point", "example", "summary", "transition", "question"}
ALLOWED_CARD_TEMPLATES = {"title_only", "quote", "compare", "example", "summary", "image_bullets"}


def _normalize_node_type(value: Any) -> str:
    text = str(value or "").strip().lower()
    if not text:
        return "point"
    if text == "normal":
        return "point"
    if text in ALLOWED_NODE_TYPES:
        return text
    return "point"


def _default_card_template(node_type: str) -> str:
    if node_type == "chapter":
        return "title_only"
    if node_type == "example":
        return "example"
    if node_type == "summary":
        return "summary"
    if node_type == "question":
        return "quote"
    if node_type == "transition":
        return "title_only"
    return "image_bullets"


def _normalize_card_template(
    requested_template: Any,
    node_type: str,
    bullets: List[str],
    image: ImageSpec,
    subtitle_text: str,
    narration: str,
    title: str,
) -> str:
    text = str(requested_template or "").strip().lower()
    template = text if text in ALLOWED_CARD_TEMPLATES else _default_card_template(node_type)

    has_image = bool(image.src.strip())
    bullet_count = len(bullets)
    has_body_text = bool((subtitle_text or narration or title).strip())

    if template == "compare":
        if bullet_count >= 2:
            return "compare"
        return "summary" if bullet_count else "title_only"

    if template == "summary":
        return "summary" if bullet_count else "title_only"

    if template == "quote":
        return "quote" if has_body_text else "title_only"

    if template == "example":
        if has_image:
            return "example"
        if bullet_count:
            return "summary"
        return "quote" if has_body_text else "title_only"

    if template == "image_bullets":
        if has_image and bullet_count:
            return "image_bullets"
        if has_image:
            return "example" if has_body_text else "title_only"
        if bullet_count:
            return "summary"
        return "quote" if has_body_text else "title_only"

    return template


def _text_list(value: Any) -> List[str]:
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    if isinstance(value, str) and value.strip():
        return [value.strip()]
    return []


def _normalize_image(value: Any) -> ImageSpec:
    if not isinstance(value, dict):
        return ImageSpec()
    src = str(value.get("src", "")).strip()
    fit = str(value.get("fit", "cover")).strip() or "cover"
    focal = str(value.get("focal", "center")).strip() or "center"
    return ImageSpec(src=src, fit=fit, focal=focal)


def normalize_present_spec(node: Dict[str, Any]) -> PresentationSpec:
    topic = str(node.get("topic", "Untitled")).strip() or "Untitled"
    node_type = _normalize_node_type(node.get("node_type", "point"))
    present = node.get("present", {})
    if not isinstance(present, dict):
        present = {}

    title = str(present.get("title", topic)).strip() or topic
    subtitle = str(present.get("subtitle", "")).strip()
    bullets = _text_list(present.get("bullets", []))
    keywords = _text_list(present.get("keywords", []))
    narration = str(present.get("narration", subtitle or title)).strip() or title
    subtitle_text = str(present.get("subtitle_text", narration)).strip() or narration
    image = _normalize_image(present.get("image", {}))
    card_template = _normalize_card_template(
        requested_template=present.get("card_template", _default_card_template(node_type)),
        node_type=node_type,
        bullets=bullets,
        image=image,
        subtitle_text=subtitle_text,
        narration=narration,
        title=title,
    )
    emphasis_ranges = present.get("emphasis_ranges", [])
    if not isinstance(emphasis_ranges, list):
        emphasis_ranges = []

    min_duration = present.get("min_duration", 1.8)
    pause_after = present.get("pause_after", 0.2)
    try:
        min_duration_value = max(0.8, float(min_duration))
    except (TypeError, ValueError):
        min_duration_value = 1.8
    try:
        pause_after_value = max(0.0, float(pause_after))
    except (TypeError, ValueError):
        pause_after_value = 0.2

    return PresentationSpec(
        node_type=node_type,
        title=title,
        subtitle=subtitle,
        bullets=bullets,
        keywords=keywords,
        narration=narration,
        subtitle_text=subtitle_text,
        image=image,
        card_template=card_template,
        min_duration=min_duration_value,
        pause_after=pause_after_value,
        emphasis_ranges=[item for item in emphasis_ranges if isinstance(item, dict)],
    )


def _count_cjk_chars(text: str) -> int:
    total = 0
    for char in text:
        if "\u4e00" <= char <= "\u9fff":
            total += 1
    return total


def estimate_voice_duration(spec: PresentationSpec) -> float:
    narration = spec.narration.strip()
    if not narration:
        return max(spec.min_duration, 1.2)

    cjk_chars = _count_cjk_chars(narration)
    latin_words = len([part for part in narration.replace("\n", " ").split(" ") if part.strip()])
    bullet_bonus = max(0, len(spec.bullets) - 1) * 0.35
    subtitle_bonus = 0.18 if spec.subtitle else 0.0
    image_bonus = 0.25 if spec.image.src else 0.0

    if cjk_chars > 0:
        spoken = 0.9 + cjk_chars * 0.17
    else:
        spoken = 0.9 + latin_words * 0.28

    type_factor = {
        "chapter": 1.08,
        "point": 1.0,
        "example": 1.16,
        "summary": 0.92,
        "transition": 0.8,
        "question": 1.05,
    }.get(spec.node_type, 1.0)

    base_duration = spoken + bullet_bonus + subtitle_bonus + image_bonus + spec.pause_after
    return max(spec.min_duration, base_duration * type_factor)


def _walk_nodes(node: Dict[str, Any], branch_id: str, path_key: str = "root") -> List[Tuple[str, Dict[str, Any]]]:
    node_id_value = node.get("node_id", node.get("id", ""))
    node_id = str(node_id_value).strip() or f"{branch_id}__{path_key}"
    items: List[Tuple[str, Dict[str, Any]]] = [(node_id, node)]
    for index, child in enumerate(node.get("children", []) or [], start=1):
        if isinstance(child, dict):
            items.extend(_walk_nodes(child, branch_id, path_key=f"{path_key}_c{index}"))
    for index, summary in enumerate(node.get("summaries", []) or [], start=1):
        if isinstance(summary, dict):
            items.extend(_walk_nodes(summary, branch_id, path_key=f"{path_key}_s{index}"))
    return items


def _make_event(event_id: int, kind: str, branch_id: str, node_id: str, start: float, duration: float, payload: Dict[str, Any]) -> TimelineEvent:
    return TimelineEvent(
        id=f"evt-{event_id:04d}",
        kind=kind,
        branch_id=branch_id,
        node_id=node_id,
        start=round(start, 3),
        duration=round(duration, 3),
        payload=payload,
    )


def _voice_asset_for_node(node_id: str, voice_manifest: Dict[str, Any] | None) -> Dict[str, Any]:
    if not isinstance(voice_manifest, dict):
        return {}
    nodes = voice_manifest.get("nodes", {})
    if not isinstance(nodes, dict):
        return {}
    asset = nodes.get(node_id, {})
    return asset if isinstance(asset, dict) else {}


def _resolve_node_duration(spec: PresentationSpec, node_id: str, voice_manifest: Dict[str, Any] | None) -> float:
    voice_asset = _voice_asset_for_node(node_id, voice_manifest)
    if voice_asset:
        try:
            duration = float(voice_asset.get("duration", 0.0)) + float(spec.pause_after)
            return max(spec.min_duration, round(duration, 3))
        except (TypeError, ValueError):
            pass
    return estimate_voice_duration(spec)


def _extract_relations(payload: Dict[str, Any]) -> List[Dict[str, str]]:
    raw_relations = payload.get("relations", payload.get("relationships", []))
    if not isinstance(raw_relations, list):
        return []

    result: List[Dict[str, str]] = []
    for item in raw_relations:
        if not isinstance(item, dict):
            continue
        source = item.get("source", item.get("source_id", item.get("from")))
        target = item.get("target", item.get("target_id", item.get("to")))
        if source in (None, "") or target in (None, ""):
            continue
        label = item.get("label", item.get("text", item.get("relationship", "")))
        result.append(
            {
                "source": str(source).strip(),
                "target": str(target).strip(),
                "label": str(label or "").strip(),
            }
        )
    return result


def build_timeline_from_payload(
    payload: Dict[str, Any],
    overview_intro: float = 0.8,
    branch_gap: float = 0.35,
    voice_manifest: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    if not isinstance(payload, dict) or "topic" not in payload:
        raise ValueError("payload must be a mindmap dict with topic")

    root_topic = str(payload.get("topic", "Untitled")).strip() or "Untitled"
    branches = [child for child in payload.get("children", []) or [] if isinstance(child, dict)]
    root_id = str(payload.get("node_id", payload.get("id", "root"))).strip() or "root"
    events: List[TimelineEvent] = []
    branches_summary: List[Dict[str, Any]] = []
    all_relations = _extract_relations(payload)
    cursor = 0.0
    event_id = 1

    intro_duration = max(0.2, float(overview_intro))
    events.append(
        _make_event(
            event_id,
            "overview_intro",
            root_id,
            root_id,
            cursor,
            intro_duration,
            {"topic": root_topic, "branch_count": len(branches)},
        )
    )
    event_id += 1
    cursor += intro_duration

    for index, branch in enumerate(branches, start=1):
        branch_id = str(branch.get("node_id", branch.get("id", f"branch-{index}"))).strip() or f"branch-{index}"
        branch_title = str(branch.get("topic", f"Branch {index}")).strip() or f"Branch {index}"
        branch_start = cursor
        walked_nodes = _walk_nodes(branch, branch_id)
        node_order = {node_key: order for order, (node_key, _) in enumerate(walked_nodes, start=1)}
        node_titles = {
            node_key: normalize_present_spec(node_data).title
            for node_key, node_data in walked_nodes
        }
        node_total = len(walked_nodes)
        branch_node_ids = set(node_order)
        branch_relations = []
        for relation in all_relations:
            source = relation["source"]
            target = relation["target"]
            if source not in branch_node_ids or target not in branch_node_ids:
                continue
            branch_relations.append(
                {
                    "source": source,
                    "target": target,
                    "label": relation["label"],
                    "reveal_index": max(node_order[source], node_order[target]),
                }
            )
        events.append(
            _make_event(
                event_id,
                "branch_focus_on",
                branch_id,
                branch_id,
                cursor,
                0.28,
                {"title": branch_title, "index": index, "node_total": node_total},
            )
        )
        event_id += 1
        cursor += 0.28

        node_summaries: List[Dict[str, Any]] = []
        for local_index, (node_id, node) in enumerate(walked_nodes, start=1):
            spec = normalize_present_spec(node)
            voice_asset = _voice_asset_for_node(node_id, voice_manifest)
            subtitle_segments = voice_asset.get("subtitle_segments", []) if isinstance(voice_asset.get("subtitle_segments", []), list) else []
            audio_path = str(voice_asset.get("audio_path", "")).strip()
            node_duration = _resolve_node_duration(spec, node_id, voice_manifest)

            events.append(
                _make_event(
                    event_id,
                    "node_highlight_on",
                    branch_id,
                    node_id,
                    cursor,
                    0.18,
                    {
                        "title": spec.title,
                        "depth": _node_depth(node, branch),
                        "index": local_index,
                        "total": node_total,
                    },
                )
            )
            event_id += 1

            events.append(
                _make_event(
                    event_id,
                    "node_card_enter",
                    branch_id,
                    node_id,
                    cursor,
                    0.24,
                    {
                        "title": spec.title,
                        "subtitle": spec.subtitle,
                        "bullets": spec.bullets,
                        "keywords": spec.keywords,
                        "audio_path": audio_path,
                        "node_type": spec.node_type,
                        "card_template": spec.card_template,
                        "node_index": local_index,
                        "node_total": node_total,
                    },
                )
            )
            event_id += 1

            if spec.keywords:
                emphasis_start = cursor + min(node_duration * 0.42, 0.6)
                events.append(
                    _make_event(
                        event_id,
                        "keyword_emphasis",
                        branch_id,
                        node_id,
                        emphasis_start,
                        0.26,
                        {
                            "keywords": spec.keywords[:3],
                            "node_type": spec.node_type,
                        },
                    )
                )
                event_id += 1

            if spec.image.src:
                events.append(
                    _make_event(
                        event_id,
                        "image_enter",
                        branch_id,
                        node_id,
                        cursor + 0.08,
                        0.22,
                        spec.image.to_dict(),
                    )
                )
                event_id += 1

            for relation in branch_relations:
                if int(relation["reveal_index"]) != local_index:
                    continue
                relation_start = cursor + min(node_duration * 0.72, 0.55)
                events.append(
                    _make_event(
                        event_id,
                        "relation_reveal",
                        branch_id,
                        node_id,
                        relation_start,
                        0.24,
                        {
                            "source_id": relation["source"],
                            "target_id": relation["target"],
                            "source_title": node_titles.get(relation["source"], relation["source"]),
                            "target_title": node_titles.get(relation["target"], relation["target"]),
                            "label": relation["label"],
                        },
                    )
                )
                event_id += 1

            for bullet_index, bullet in enumerate(spec.bullets, start=1):
                bullet_start = cursor + min(node_duration * 0.6, 0.34 + (bullet_index - 1) * 0.38)
                events.append(
                    _make_event(
                        event_id,
                        "bullet_enter",
                        branch_id,
                        node_id,
                        bullet_start,
                        0.18,
                        {"index": bullet_index, "text": bullet},
                    )
                )
                event_id += 1

            events.append(
                _make_event(
                    event_id,
                    "subtitle_segment",
                    branch_id,
                    node_id,
                    cursor,
                    node_duration,
                    {
                        "text": spec.subtitle_text,
                        "keywords": spec.keywords,
                        "segments": subtitle_segments,
                    },
                )
            )
            event_id += 1

            events.append(
                _make_event(
                    event_id,
                    "voice_segment",
                    branch_id,
                    node_id,
                    cursor,
                    node_duration,
                    {
                        "text": spec.narration,
                        "audio_path": audio_path,
                        "provider": str(voice_asset.get("provider", "")).strip(),
                        "voice": str(voice_asset.get("voice", "")).strip(),
                    },
                )
            )
            event_id += 1

            node_summaries.append(
                {
                    "node_id": node_id,
                    "title": spec.title,
                    "start": round(cursor, 3),
                    "duration": round(node_duration, 3),
                    "card_template": spec.card_template,
                    "has_image": bool(spec.image.src),
                    "audio_path": audio_path,
                }
            )
            cursor += node_duration

            events.append(
                _make_event(
                    event_id,
                    "node_card_exit",
                    branch_id,
                    node_id,
                    cursor,
                    0.12,
                    {"node_type": spec.node_type},
                )
            )
            event_id += 1

            if spec.image.src:
                events.append(
                    _make_event(
                        event_id,
                        "image_exit",
                        branch_id,
                        node_id,
                        cursor,
                        0.12,
                        {},
                    )
                )
                event_id += 1

            events.append(
                _make_event(
                    event_id,
                    "node_highlight_off",
                    branch_id,
                    node_id,
                    cursor,
                    0.12,
                    {"index": local_index, "total": node_total},
                )
            )
            event_id += 1

            if local_index < len(walked_nodes):
                cursor += 0.06

        events.append(
            _make_event(
                event_id,
                "chapter_summary",
                branch_id,
                branch_id,
                cursor,
                0.36,
                {
                    "title": branch_title,
                    "node_count": len(node_summaries),
                },
            )
        )
        event_id += 1
        cursor += 0.36

        events.append(
            _make_event(
                event_id,
                "branch_focus_off",
                branch_id,
                branch_id,
                cursor,
                0.22,
                {"title": branch_title},
            )
        )
        event_id += 1
        cursor += 0.22
        branches_summary.append(
            {
                "branch_id": branch_id,
                "title": branch_title,
                "start": round(branch_start, 3),
                "end": round(cursor, 3),
                "node_count": len(node_summaries),
                "nodes": node_summaries,
            }
        )
        if index < len(branches):
            cursor += max(0.0, float(branch_gap))

    events.append(
        _make_event(
            event_id,
            "outro_overview",
            root_id,
            root_id,
            cursor,
            0.8,
            {"topic": root_topic},
        )
    )
    cursor += 0.8

    return {
        "version": 1,
        "topic": root_topic,
        "root_id": root_id,
        "duration": round(cursor, 3),
        "duration_source": "voice_manifest" if voice_manifest else "estimate",
        "branch_count": len(branches),
        "branches": branches_summary,
        "events": [event.to_dict() for event in events],
    }


def build_timeline_plans(
    payload: Any,
    overview_intro: float = 0.8,
    branch_gap: float = 0.35,
    voice_manifest: Dict[str, Any] | None = None,
) -> List[Dict[str, Any]]:
    if isinstance(payload, dict) and "topic" in payload:
        return [
            build_timeline_from_payload(
                payload,
                overview_intro=overview_intro,
                branch_gap=branch_gap,
                voice_manifest=voice_manifest,
            )
        ]
    if isinstance(payload, dict):
        plans: List[Dict[str, Any]] = []
        for value in payload.values():
            if isinstance(value, dict) and "topic" in value:
                plans.append(
                    build_timeline_from_payload(
                        value,
                        overview_intro=overview_intro,
                        branch_gap=branch_gap,
                        voice_manifest=voice_manifest,
                    )
                )
        return plans
    if isinstance(payload, list):
        plans: List[Dict[str, Any]] = []
        for item in payload:
            if isinstance(item, dict) and "topic" in item:
                plans.append(
                    build_timeline_from_payload(
                        item,
                        overview_intro=overview_intro,
                        branch_gap=branch_gap,
                        voice_manifest=voice_manifest,
                    )
                )
        return plans
    return []


def _node_depth(node: Dict[str, Any], branch_root: Dict[str, Any]) -> int:
    if node is branch_root:
        return 1
    queue: List[Tuple[Dict[str, Any], int]] = [(branch_root, 1)]
    while queue:
        current, depth = queue.pop(0)
        for child in current.get("children", []) or []:
            if not isinstance(child, dict):
                continue
            if child is node:
                return depth + 1
            queue.append((child, depth + 1))
        for summary in current.get("summaries", []) or []:
            if not isinstance(summary, dict):
                continue
            if summary is node:
                return depth + 1
            queue.append((summary, depth + 1))
    return 1