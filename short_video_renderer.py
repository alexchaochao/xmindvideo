from __future__ import annotations

import copy
import json
import os
from hashlib import md5
from pathlib import Path
from typing import Any, Dict, List, Tuple

from manim import (
    DOWN,
    LEFT,
    Line,
    ORIGIN,
    RIGHT,
    UP,
    FadeIn,
    FadeOut,
    ImageMobject,
    MovingCameraScene,
    RoundedRectangle,
    Text,
    VGroup,
    config,
)

from timeline_planner import build_timeline_plans, normalize_present_spec

try:
    from PIL import Image
except Exception:
    Image = None


ROOT_DIR = Path(__file__).resolve().parent
CACHE_DIR = ROOT_DIR / ".cache" / "short_video_renderer"


config.pixel_width = int(os.getenv("SHORT_VIDEO_PIXEL_WIDTH", "1080"))
config.pixel_height = int(os.getenv("SHORT_VIDEO_PIXEL_HEIGHT", "1920"))
config.frame_width = float(os.getenv("SHORT_VIDEO_FRAME_WIDTH", "9"))
config.frame_height = float(os.getenv("SHORT_VIDEO_FRAME_HEIGHT", "16"))


class ShortVideoRendererScene(MovingCameraScene):
    """Short-video renderer for overview + card + subtitle layout."""

    TOP_BAR_RATIO = 0.11
    OVERVIEW_RATIO = 0.25
    SUBTITLE_RATIO = 0.14
    ZONE_SIDE_PADDING = 0.35
    ZONE_EDGE_PADDING = 0.2
    ZONE_GAP = 0.18

    DATA: Dict[str, Any] = {
        "topic": "AI Learning",
        "children": [
            {
                "id": "branch-1",
                "topic": "Start Here",
                "present": {
                    "title": "Start With Real Tools",
                    "subtitle": "Do not learn concepts in the abstract",
                    "subtitle_text": "Start with real tools, not abstract concepts.",
                    "bullets": [
                        "Try one strong model first",
                        "Write down concrete use cases",
                    ],
                    "keywords": ["tools", "use cases"],
                },
                "children": [
                    {
                        "id": "node-1",
                        "topic": "Try Models",
                        "present": {
                            "title": "Compare Good Models",
                            "subtitle_text": "Compare a few strong models before going deep.",
                            "bullets": ["OpenAI", "Claude", "Gemini"],
                            "keywords": ["OpenAI", "Claude", "Gemini"],
                        },
                    }
                ],
            },
            {
                "id": "branch-2",
                "topic": "Build Something",
                "present": {
                    "title": "Build Around Your Context",
                    "subtitle_text": "The fastest path is solving your own problem first.",
                    "bullets": [
                        "Pick one repeated task",
                        "Turn it into a small workflow",
                    ],
                },
            },
        ],
    }

    BACKGROUND_COLOR = "#F4EBDC"
    HEADER_BG = "#10233F"
    HEADER_TEXT = "#F8FAFC"
    OVERVIEW_CARD_BG = "#F8F1E3"
    OVERVIEW_CARD_ACTIVE_BG = "#DCEBFF"
    OVERVIEW_CARD_DONE_BG = "#E7E5E4"
    OVERVIEW_CARD_STROKE = "#C9B89D"
    OVERVIEW_CARD_ACTIVE_STROKE = "#3B82F6"
    OVERVIEW_ROOT_BG = "#FFF6E7"
    OVERVIEW_ROOT_STROKE = "#D9A441"
    OVERVIEW_CONNECTOR = "#C7B9A1"
    OVERVIEW_CONNECTOR_ACTIVE = "#2563EB"
    OVERVIEW_DETAIL_BG = "#FFF9EF"
    OVERVIEW_DETAIL_STROKE = "#E5D5B8"
    OVERVIEW_DETAIL_ACTIVE_BG = "#DBEAFE"
    OVERVIEW_DETAIL_DONE_BG = "#E7E5E4"
    CONTENT_CARD_BG = "#FFFDF8"
    CONTENT_CARD_STROKE = "#D6C7AF"
    SUBTITLE_BG = "#1F2937"
    SUBTITLE_TEXT = "#F9FAFB"
    TITLE_TEXT = "#0F172A"
    SECONDARY_TEXT = "#475569"
    ACCENT_TEXT = "#1D4ED8"
    IMAGE_PLACEHOLDER_BG = "#E5E7EB"
    IMAGE_PLACEHOLDER_STROKE = "#94A3B8"
    PROGRESS_TRACK_BG = "#334155"
    PROGRESS_FILL_BG = "#60A5FA"
    CARD_TINT_BG = "#EEF4FF"
    KEYWORD_BG = "#DBEAFE"
    KEYWORD_TEXT = "#1E3A8A"

    def construct(self) -> None:
        self.camera.background_color = self.BACKGROUND_COLOR
        payload = self._load_payload()
        plan = self._load_plan(payload)
        node_index = self._build_node_index(payload)
        branch_index = self._build_branch_index(plan)
        self._zone_layout = self._build_zone_layout()

        header_widgets = self._build_header(plan)
        overview_widgets = self._build_overview_widgets(plan)
        subtitle_shell = self._build_subtitle_shell()

        self.add(header_widgets["group"])
        self.add(overview_widgets["group"])
        self.add(subtitle_shell)

        intro_title = self._make_text(
            str(plan.get("topic", "Untitled")),
            30,
            self.HEADER_TEXT,
            max_width=header_widgets["shell"].width * 0.72,
        )
        intro_title.move_to(header_widgets["shell"].get_center())
        intro_title.set_opacity(0.0)
        self.add(intro_title)

        current_card_state: Dict[str, Any] | None = None
        current_subtitle: Text | None = None
        completed_branch_ids: set[str] = set()
        branch_total = max(1, len(plan.get("branches", [])))
        card_bundles: Dict[str, Dict[str, Any]] = {}
        shown_images: set[str] = set()
        shown_bullets: set[Tuple[str, int]] = set()
        intro_visible = False
        cursor = 0.0

        for event in sorted(plan.get("events", []), key=lambda item: float(item.get("start", 0.0))):
            event_start = max(0.0, float(event.get("start", 0.0)))
            if event_start > cursor + 1e-6:
                self.wait(event_start - cursor)
                cursor = event_start

            kind = str(event.get("kind", "")).strip()
            branch_id = str(event.get("branch_id", "")).strip()
            node_id = str(event.get("node_id", "")).strip()
            payload_meta = event.get("payload", {}) if isinstance(event.get("payload", {}), dict) else {}
            event_duration = max(1.0 / 15.0, float(event.get("duration", 0.18)))

            if kind == "overview_intro":
                if not intro_visible:
                    self.play(FadeIn(intro_title), run_time=min(0.35, event_duration))
                    intro_visible = True
                continue

            if kind == "branch_focus_on":
                branch_meta = branch_index.get(branch_id, {})
                branch_order = int(branch_meta.get("index", payload_meta.get("index", 1)))
                branch_title = str(branch_meta.get("title", payload_meta.get("title", ""))).strip()
                self._set_progress_state(header_widgets, branch_order, branch_total, branch_title)
                self._set_branch_state(overview_widgets, branch_id, "active", completed_branch_ids)
                continue

            if kind == "node_highlight_on":
                branch_meta = branch_index.get(branch_id, {})
                node_title = str(payload_meta.get("title", node_id)).strip() or node_id
                node_order = int(payload_meta.get("index", 1))
                node_total = int(payload_meta.get("total", branch_meta.get("node_count", 1)))
                self._set_node_state(overview_widgets, branch_id, node_title, node_order, node_total)
                continue

            if kind == "node_card_enter":
                node_payload = node_index.get(node_id)
                if node_payload is None:
                    continue
                branch_meta = branch_index.get(branch_id, {})
                branch_title = str(branch_meta.get("title", payload_meta.get("title", ""))).strip()
                card_bundle = card_bundles.get(node_id)
                if card_bundle is None:
                    spec = normalize_present_spec(node_payload)
                    card_bundle = self._build_content_card(spec, branch_title)
                    card_bundles[node_id] = card_bundle
                next_group = card_bundle["group"]
                next_content = card_bundle["content"]
                animations = []
                same_branch_panel = current_card_state is not None and str(current_card_state.get("branch_id", "")).strip() == branch_id
                if same_branch_panel:
                    animations.extend(
                        [
                            FadeOut(current_card_state["content"], shift=LEFT * 0.08),
                            FadeIn(next_content, shift=RIGHT * 0.08),
                        ]
                    )
                else:
                    animations.append(FadeIn(next_group, shift=RIGHT * 0.12))
                    if current_card_state is not None:
                        animations.insert(0, FadeOut(current_card_state["group"], shift=LEFT * 0.12))
                if current_subtitle is not None:
                    animations.append(FadeOut(current_subtitle))
                if intro_visible:
                    animations.append(FadeOut(intro_title))
                    intro_visible = False
                self.play(*animations, run_time=min(0.32, max(0.2, event_duration)))
                if same_branch_panel:
                    current_card_state["content"] = next_content
                    current_card_state["group"] = VGroup(current_card_state["shell"], current_card_state["content"])
                    current_card_state["node_id"] = node_id
                else:
                    current_card_state = {
                        "group": next_group,
                        "shell": card_bundle["shell"],
                        "content": next_content,
                        "branch_id": branch_id,
                        "node_id": node_id,
                    }
                continue

            if kind == "keyword_emphasis":
                keywords = payload_meta.get("keywords", [])
                if not isinstance(keywords, list):
                    keywords = []
                keyword_text = " / ".join([str(item).strip() for item in keywords if str(item).strip()][:3])
                if not keyword_text:
                    continue
                emphasis_subtitle = self._build_subtitle_text(f"Keywords: {keyword_text}")
                if current_subtitle is None:
                    self.play(FadeIn(emphasis_subtitle), run_time=min(0.2, max(0.1, event_duration)))
                else:
                    self.play(FadeOut(current_subtitle), FadeIn(emphasis_subtitle), run_time=min(0.2, max(0.1, event_duration)))
                current_subtitle = emphasis_subtitle
                continue

            if kind == "subtitle_segment":
                next_subtitle = self._build_subtitle_text(str(payload_meta.get("text", "")).strip())
                if current_subtitle is None:
                    self.play(FadeIn(next_subtitle), run_time=0.18)
                else:
                    self.play(FadeOut(current_subtitle), FadeIn(next_subtitle), run_time=0.18)
                current_subtitle = next_subtitle
                continue

            if kind == "image_enter":
                card_bundle = card_bundles.get(node_id)
                image_box = card_bundle.get("image") if card_bundle else None
                if image_box is not None and node_id not in shown_images:
                    self.play(FadeIn(image_box, shift=UP * 0.05), run_time=min(0.28, max(0.12, event_duration)))
                    shown_images.add(node_id)
                continue

            if kind == "bullet_enter":
                card_bundle = card_bundles.get(node_id)
                bullets = card_bundle.get("bullets", []) if card_bundle else []
                bullet_index = max(1, int(payload_meta.get("index", 1))) - 1
                bullet_key = (node_id, bullet_index)
                if 0 <= bullet_index < len(bullets) and bullet_key not in shown_bullets:
                    self.play(FadeIn(bullets[bullet_index], shift=RIGHT * 0.08), run_time=min(0.22, max(0.1, event_duration)))
                    shown_bullets.add(bullet_key)
                continue

            if kind == "branch_focus_off":
                completed_branch_ids.add(branch_id)
                self._set_branch_state(overview_widgets, branch_id, "done", completed_branch_ids)
                continue

            if kind == "chapter_summary":
                title = str(payload_meta.get("title", "")).strip() or "Branch"
                count = int(payload_meta.get("node_count", 0))
                summary_subtitle = self._build_subtitle_text(f"Summary: {title} ({count} nodes)")
                if current_subtitle is None:
                    self.play(FadeIn(summary_subtitle), run_time=min(0.2, max(0.1, event_duration)))
                else:
                    self.play(FadeOut(current_subtitle), FadeIn(summary_subtitle), run_time=min(0.2, max(0.1, event_duration)))
                current_subtitle = summary_subtitle
                continue

            if kind == "relation_reveal":
                label = str(payload_meta.get("label", "")).strip()
                source_title = str(payload_meta.get("source_title", payload_meta.get("source_id", ""))).strip()
                target_title = str(payload_meta.get("target_title", payload_meta.get("target_id", ""))).strip()
                relation_text = f"Relation: {source_title} -> {target_title}"
                if label:
                    relation_text = f"{relation_text} | {label}"
                relation_subtitle = self._build_subtitle_text(relation_text)
                if current_subtitle is None:
                    self.play(FadeIn(relation_subtitle), run_time=min(0.18, max(0.1, event_duration)))
                else:
                    self.play(FadeOut(current_subtitle), FadeIn(relation_subtitle), run_time=min(0.18, max(0.1, event_duration)))
                current_subtitle = relation_subtitle
                continue

            if kind in {"node_card_exit", "image_exit"}:
                continue

            if kind == "outro_overview":
                outro_card = self._build_outro_summary_card(plan)
                outro_subtitle = self._build_subtitle_text(f"Summary: {plan.get('topic', 'Untitled')}")
                animations = []
                if current_card_state is not None:
                    animations.append(FadeOut(current_card_state["group"]))
                    current_card_state = None
                if current_subtitle is not None:
                    animations.append(FadeOut(current_subtitle))
                if intro_visible:
                    animations.append(FadeOut(intro_title))
                    intro_visible = False
                animations.append(FadeIn(outro_card, shift=UP * 0.08))
                animations.append(FadeIn(outro_subtitle))
                self.play(*animations, run_time=min(0.38, max(0.2, event_duration)))
                current_subtitle = outro_subtitle
                current_card_state = {
                    "group": outro_card,
                    "shell": outro_card,
                    "content": outro_card,
                    "branch_id": "__outro__",
                    "node_id": "__outro__",
                }

    def _load_payload(self) -> Dict[str, Any]:
        raw_plan = os.getenv("MINDMAP_DATA_JSON", "").strip()
        if raw_plan:
            try:
                loaded = json.loads(raw_plan)
                return self._pick_first_payload(loaded)
            except json.JSONDecodeError:
                pass
        return self._pick_first_payload(self.DATA)

    def _pick_first_payload(self, payload: Any) -> Dict[str, Any]:
        if isinstance(payload, dict) and "topic" in payload:
            return payload
        if isinstance(payload, dict):
            for value in payload.values():
                if isinstance(value, dict) and "topic" in value:
                    return value
        if isinstance(payload, list):
            for item in payload:
                if isinstance(item, dict) and "topic" in item:
                    return item
        return self.DATA

    def _load_plan(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        raw_plan = os.getenv("MINDMAP_TIMELINE_JSON", "").strip()
        if raw_plan:
            try:
                loaded = json.loads(raw_plan)
                picked = self._pick_first_plan(loaded)
                if picked is not None:
                    return picked
            except json.JSONDecodeError:
                pass
        plans = build_timeline_plans(payload)
        if plans:
            return plans[0]
        return {
            "topic": payload.get("topic", "Untitled"),
            "branches": [],
            "events": [{"duration": 0.6}],
        }

    def _pick_first_plan(self, payload: Any) -> Dict[str, Any] | None:
        if isinstance(payload, dict) and isinstance(payload.get("events"), list):
            return copy.deepcopy(payload)
        if isinstance(payload, dict) and isinstance(payload.get("plans"), list):
            for item in payload.get("plans", []):
                if isinstance(item, dict) and isinstance(item.get("events"), list):
                    return copy.deepcopy(item)
        if isinstance(payload, list):
            for item in payload:
                if isinstance(item, dict) and isinstance(item.get("events"), list):
                    return copy.deepcopy(item)
        return None

    def _build_node_index(self, payload: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
        index: Dict[str, Dict[str, Any]] = {}
        root_id_value = payload.get("node_id", payload.get("id", "root"))
        root_id = str(root_id_value).strip() or "root"

        def walk(node: Dict[str, Any], path_key: str) -> None:
            node_id = str(node.get("node_id", node.get("id", ""))).strip() or f"{root_id}__{path_key}"
            if node_id:
                index[node_id] = node
            for child_index, child in enumerate(node.get("children", []) or [], start=1):
                if isinstance(child, dict):
                    walk(child, f"{path_key}_c{child_index}")
            for summary_index, summary in enumerate(node.get("summaries", []) or [], start=1):
                if isinstance(summary, dict):
                    walk(summary, f"{path_key}_s{summary_index}")

        walk(payload, "root")
        return index

    def _build_branch_index(self, plan: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
        result: Dict[str, Dict[str, Any]] = {}
        for index, branch in enumerate(plan.get("branches", []), start=1):
            branch_id = str(branch.get("branch_id", "")).strip()
            if not branch_id:
                continue
            result[branch_id] = {
                "index": index,
                "title": str(branch.get("title", branch_id)).strip() or branch_id,
                "node_count": int(branch.get("node_count", len(branch.get("nodes", [])) or 1)),
                "nodes": copy.deepcopy(branch.get("nodes", [])) if isinstance(branch.get("nodes", []), list) else [],
            }
        return result

    def _build_zone_layout(self) -> Dict[str, Dict[str, float]]:
        usable_top = config.frame_height / 2.0 - self.ZONE_EDGE_PADDING
        usable_bottom = -config.frame_height / 2.0 + self.ZONE_EDGE_PADDING
        usable_height = usable_top - usable_bottom
        width = config.frame_width - self.ZONE_SIDE_PADDING * 2.0
        gaps_total = self.ZONE_GAP * 3.0

        header_height = usable_height * self.TOP_BAR_RATIO
        overview_height = usable_height * self.OVERVIEW_RATIO
        subtitle_height = usable_height * self.SUBTITLE_RATIO
        content_height = usable_height - header_height - overview_height - subtitle_height - gaps_total

        cursor_top = usable_top
        header = self._zone_from_top(cursor_top, header_height, width)
        cursor_top = header["bottom"] - self.ZONE_GAP
        overview = self._zone_from_top(cursor_top, overview_height, width)
        cursor_top = overview["bottom"] - self.ZONE_GAP
        content = self._zone_from_top(cursor_top, content_height, width)
        cursor_top = content["bottom"] - self.ZONE_GAP
        subtitle = self._zone_from_top(cursor_top, subtitle_height, width)

        return {
            "header": header,
            "overview": overview,
            "content": content,
            "subtitle": subtitle,
        }

    def _zone_from_top(self, top: float, height: float, width: float) -> Dict[str, float]:
        bottom = top - height
        return {
            "top": top,
            "bottom": bottom,
            "height": height,
            "width": width,
            "center_y": (top + bottom) / 2.0,
        }

    def _build_header(self, plan: Dict[str, Any]) -> Dict[str, Any]:
        zone = self._zone_layout["header"]
        shell = RoundedRectangle(
            width=zone["width"],
            height=zone["height"],
            corner_radius=0.18,
            fill_color=self.HEADER_BG,
            fill_opacity=1.0,
            stroke_width=0,
        )
        shell.move_to([0.0, zone["center_y"], 0.0])
        chapter = self._make_text(
            str(plan.get("topic", "Untitled")),
            20,
            self.HEADER_TEXT,
            max_width=shell.width * 0.55,
        )
        chapter.move_to(shell.get_center() + LEFT * (shell.width * 0.22))
        status = self._make_text(f"0/{len(plan.get('branches', []))}", 16, self.HEADER_TEXT)
        status.move_to(shell.get_center() + RIGHT * (shell.width * 0.3))
        track = RoundedRectangle(
            width=2.0,
            height=0.14,
            corner_radius=0.06,
            fill_color=self.PROGRESS_TRACK_BG,
            fill_opacity=1.0,
            stroke_width=0,
        )
        track.move_to(shell.get_center() + DOWN * 0.22 + RIGHT * (shell.width * 0.03))
        fill = RoundedRectangle(
            width=0.02,
            height=0.14,
            corner_radius=0.06,
            fill_color=self.PROGRESS_FILL_BG,
            fill_opacity=1.0,
            stroke_width=0,
        )
        fill.align_to(track, LEFT)
        fill.move_to(track.get_left() + RIGHT * (fill.width / 2.0))
        group = VGroup(shell, chapter, status, track, fill)
        return {
            "group": group,
            "shell": shell,
            "chapter": chapter,
            "status": status,
            "track": track,
            "fill": fill,
        }

    def _set_progress_state(self, header_widgets: Dict[str, Any], branch_index: int, branch_total: int, branch_title: str) -> None:
        ratio = max(0.0, min(1.0, float(branch_index) / max(1, branch_total)))
        status = header_widgets["status"]
        status.become(self._make_text(f"{branch_index}/{branch_total}", 16, self.HEADER_TEXT))
        status.move_to(header_widgets["shell"].get_center() + RIGHT * (header_widgets["shell"].width * 0.3))
        chapter = header_widgets["chapter"]
        chapter.become(
            self._make_text(
                str(branch_title).strip() or "Current Branch",
                19,
                self.HEADER_TEXT,
                max_width=header_widgets["shell"].width * 0.55,
            )
        )
        chapter.move_to(header_widgets["shell"].get_center() + LEFT * (header_widgets["shell"].width * 0.22))
        track = header_widgets["track"]
        fill = header_widgets["fill"]
        new_width = max(0.02, track.width * ratio)
        fill.stretch_to_fit_width(new_width)
        fill.align_to(track, LEFT)
        fill.move_to(track.get_left() + RIGHT * (new_width / 2.0))

    def _build_overview_widgets(self, plan: Dict[str, Any]) -> Dict[str, Any]:
        zone = self._zone_layout["overview"]
        cards: List[VGroup] = []
        card_map: Dict[str, Dict[str, Any]] = {}
        branch_list = plan.get("branches", [])
        max_cards = max(1, len(branch_list))
        card_width = min(2.55, (zone["width"] - 0.1) / max_cards)
        card_height = max(0.92, zone["height"] * 0.46)

        root_frame = RoundedRectangle(
            width=min(3.4, zone["width"] * 0.46),
            height=max(0.52, zone["height"] * 0.22),
            corner_radius=0.16,
            fill_color=self.OVERVIEW_ROOT_BG,
            fill_opacity=1.0,
            stroke_color=self.OVERVIEW_ROOT_STROKE,
            stroke_width=1.6,
        )
        root_label = self._make_text(str(plan.get("topic", "Untitled")), 16, self.TITLE_TEXT, max_width=root_frame.width - 0.26)
        root_label.move_to(root_frame.get_center())
        root_group = VGroup(root_frame, root_label)

        for branch in branch_list:
            branch_id = str(branch.get("branch_id", "")).strip()
            title = str(branch.get("title", branch_id)).strip() or branch_id
            node_total = max(1, int(branch.get("node_count", len(branch.get("nodes", [])) or 1)))
            frame = RoundedRectangle(
                width=max(1.5, card_width - 0.12),
                height=card_height,
                corner_radius=0.14,
                fill_color=self.OVERVIEW_CARD_BG,
                fill_opacity=1.0,
                stroke_color=self.OVERVIEW_CARD_STROKE,
                stroke_width=1.4,
            )
            label = self._make_text(title, 15, self.TITLE_TEXT, max_width=frame.width - 0.22)
            label.move_to(frame.get_top() + DOWN * 0.23)
            meta = self._make_text(f"0/{node_total}", 12, self.SECONDARY_TEXT, max_width=frame.width - 0.22)
            meta.move_to(frame.get_center() + DOWN * 0.08)
            track = RoundedRectangle(
                width=frame.width - 0.28,
                height=0.08,
                corner_radius=0.04,
                fill_color=self.PROGRESS_TRACK_BG,
                fill_opacity=0.9,
                stroke_width=0,
            )
            track.move_to(frame.get_bottom() + UP * 0.16)
            fill = RoundedRectangle(
                width=0.02,
                height=0.08,
                corner_radius=0.04,
                fill_color=self.PROGRESS_FILL_BG,
                fill_opacity=1.0,
                stroke_width=0,
            )
            fill.align_to(track, LEFT)
            fill.move_to(track.get_left() + RIGHT * (fill.width / 2.0))
            card = VGroup(frame, label, meta, track, fill)
            cards.append(card)
            card_map[branch_id] = {
                "group": card,
                "frame": frame,
                "label": label,
                "meta": meta,
                "track": track,
                "fill": fill,
                "node_total": node_total,
            }

        cards_group = VGroup(*cards) if cards else VGroup()
        if cards:
            cards_group.arrange(RIGHT, buff=0.14)
            if cards_group.width > zone["width"]:
                cards_group.scale_to_fit_width(zone["width"])

        root_y = zone["top"] - root_group.height / 2.0 - 0.04
        cards_y = zone["bottom"] + cards_group.height / 2.0 + 0.05 if cards else zone["center_y"] - 0.12
        root_group.move_to([0.0, root_y, 0.0])
        cards_group.move_to([0.0, cards_y, 0.0])

        detail_group = VGroup()
        if cards:
            detail_y = (root_group.get_bottom()[1] + cards_group.get_top()[1]) / 2.0 - 0.02
        else:
            detail_y = zone["center_y"] - 0.02
        detail_group.become(self._build_overview_detail_group([], active_node_index=0, center_y=detail_y, max_width=zone["width"]))

        connectors: List[Line] = []
        if cards:
            for branch_id, card in card_map.items():
                connector = Line(
                    root_frame.get_bottom(),
                    card["frame"].get_top(),
                    stroke_color=self.OVERVIEW_CONNECTOR,
                    stroke_width=1.5,
                )
                connector.set_z_index(-1)
                connectors.append(connector)
                card["connector"] = connector

        group = VGroup(*connectors, root_group, detail_group, cards_group)
        return {"group": group, "cards": card_map, "root": root_group, "detail_group": detail_group, "detail_y": detail_y, "detail_width": zone["width"]}

    def _build_overview_detail_group(self, nodes: List[Dict[str, Any]], active_node_index: int, center_y: float, max_width: float) -> VGroup:
        if not nodes:
            return VGroup()

        total = len(nodes)
        safe_active = max(1, min(active_node_index or 1, total))
        window = 5
        start = max(0, safe_active - 1 - window // 2)
        end = min(total, start + window)
        start = max(0, end - window)

        items: List[VGroup] = []
        if start > 0:
            ellipsis = self._make_text("...", 11, self.SECONDARY_TEXT)
            items.append(VGroup(ellipsis))

        for index in range(start, end):
            node = nodes[index] if isinstance(nodes[index], dict) else {}
            title = str(node.get("title", node.get("node_id", f"Node {index + 1}"))).strip() or f"Node {index + 1}"
            label = self._make_text(title, 11, self.TITLE_TEXT, max_width=1.25)
            frame = RoundedRectangle(
                width=max(1.0, label.width + 0.22),
                height=0.34,
                corner_radius=0.1,
                fill_color=self.OVERVIEW_DETAIL_BG,
                fill_opacity=1.0,
                stroke_color=self.OVERVIEW_DETAIL_STROKE,
                stroke_width=1.0,
            )
            state_index = index + 1
            if state_index < safe_active:
                frame.set_fill(self.OVERVIEW_DETAIL_DONE_BG, opacity=1.0)
                label.set_color(self.SECONDARY_TEXT)
            elif state_index == safe_active:
                frame.set_fill(self.OVERVIEW_DETAIL_ACTIVE_BG, opacity=1.0)
                frame.set_stroke(self.OVERVIEW_CARD_ACTIVE_STROKE, width=1.4)
                label.set_color(self.ACCENT_TEXT)
            label.move_to(frame.get_center())
            items.append(VGroup(frame, label))

        if end < total:
            ellipsis = self._make_text("...", 11, self.SECONDARY_TEXT)
            items.append(VGroup(ellipsis))

        strip = VGroup(*items)
        strip.arrange(RIGHT, buff=0.08)
        if strip.width > max_width - 0.3:
            strip.scale_to_fit_width(max_width - 0.3)

        panel = RoundedRectangle(
            width=min(max_width, max(1.8, strip.width + 0.32)),
            height=max(0.46, strip.height + 0.16),
            corner_radius=0.14,
            fill_color=self.OVERVIEW_DETAIL_BG,
            fill_opacity=0.92,
            stroke_color=self.OVERVIEW_DETAIL_STROKE,
            stroke_width=1.0,
        )
        strip.move_to(panel.get_center())
        group = VGroup(panel, strip)
        group.move_to([0.0, center_y, 0.0])
        return group

    def _set_branch_detail_state(self, overview_widgets: Dict[str, Any], branch_id: str, active_node_index: int = 0) -> None:
        detail_group = overview_widgets.get("detail_group")
        card = overview_widgets.get("cards", {}).get(branch_id)
        if detail_group is None or card is None:
            return
        nodes = card.get("nodes", [])
        center_y = float(overview_widgets.get("detail_y", 0.0))
        max_width = float(overview_widgets.get("detail_width", config.frame_width - 1.0))
        detail_group.become(self._build_overview_detail_group(nodes, active_node_index=active_node_index, center_y=center_y, max_width=max_width))

    def _set_branch_state(self, overview_widgets: Dict[str, Any], active_branch_id: str, state: str, completed_branch_ids: set[str]) -> None:
        for branch_id, card in overview_widgets.get("cards", {}).items():
            frame = card["frame"]
            label = card["label"]
            meta = card["meta"]
            if branch_id == active_branch_id and state == "active":
                frame.set_fill(self.OVERVIEW_CARD_ACTIVE_BG, opacity=1.0)
                frame.set_stroke(self.OVERVIEW_CARD_ACTIVE_STROKE, width=2.2)
                label.set_color(self.ACCENT_TEXT)
                meta.set_color(self.ACCENT_TEXT)
                connector = card.get("connector")
                if connector is not None:
                    connector.set_stroke(self.OVERVIEW_CONNECTOR_ACTIVE, width=2.2, opacity=1.0)
                self._set_branch_detail_state(overview_widgets, branch_id, active_node_index=0)
            elif branch_id in completed_branch_ids:
                frame.set_fill(self.OVERVIEW_CARD_DONE_BG, opacity=1.0)
                frame.set_stroke(self.OVERVIEW_CARD_STROKE, width=1.2)
                label.set_color(self.SECONDARY_TEXT)
                meta.become(self._make_text(f"{card['node_total']}/{card['node_total']} done", 12, self.SECONDARY_TEXT, max_width=frame.width - 0.22))
                meta.move_to(frame.get_center() + DOWN * 0.08)
                self._set_card_progress(card, card["node_total"], card["node_total"])
                connector = card.get("connector")
                if connector is not None:
                    connector.set_stroke(self.OVERVIEW_CONNECTOR, width=1.4, opacity=0.55)
            else:
                frame.set_fill(self.OVERVIEW_CARD_BG, opacity=1.0)
                frame.set_stroke(self.OVERVIEW_CARD_STROKE, width=1.2)
                label.set_color(self.TITLE_TEXT)
                meta.set_color(self.SECONDARY_TEXT)
                connector = card.get("connector")
                if connector is not None:
                    connector.set_stroke(self.OVERVIEW_CONNECTOR, width=1.5, opacity=1.0)

    def _set_node_state(
        self,
        overview_widgets: Dict[str, Any],
        branch_id: str,
        node_title: str,
        node_index: int,
        node_total: int,
    ) -> None:
        card = overview_widgets.get("cards", {}).get(branch_id)
        if card is None:
            return
        frame = card["frame"]
        meta = card["meta"]
        safe_total = max(1, node_total)
        safe_index = max(1, min(node_index, safe_total))
        meta.become(
            self._make_text(
                f"{safe_index}/{safe_total} {node_title}",
                12,
                self.ACCENT_TEXT,
                max_width=frame.width - 0.22,
            )
        )
        meta.move_to(frame.get_center() + DOWN * 0.08)
        self._set_card_progress(card, safe_index, safe_total)
        self._set_branch_detail_state(overview_widgets, branch_id, active_node_index=safe_index)

    def _set_card_progress(self, card: Dict[str, Any], current: int, total: int) -> None:
        track = card["track"]
        fill = card["fill"]
        ratio = max(0.0, min(1.0, float(current) / max(1, total)))
        new_width = max(0.02, track.width * ratio)
        fill.stretch_to_fit_width(new_width)
        fill.align_to(track, LEFT)
        fill.move_to(track.get_left() + RIGHT * (new_width / 2.0))

    def _build_content_card(self, spec, branch_title: str) -> Dict[str, Any]:
        zone = self._zone_layout["content"]
        frame = RoundedRectangle(
            width=zone["width"],
            height=zone["height"],
            corner_radius=0.22,
            fill_color=self.CONTENT_CARD_BG,
            fill_opacity=1.0,
            stroke_color=self.CONTENT_CARD_STROKE,
            stroke_width=1.8,
        )
        frame.move_to([0.0, zone["center_y"], 0.0])

        branch_label = self._make_text(str(branch_title), 16, self.ACCENT_TEXT, max_width=frame.width - 0.8)
        branch_label.move_to(frame.get_top() + DOWN * 0.34)
        title = self._make_text(spec.title, 28, self.TITLE_TEXT, max_width=frame.width - 0.8)
        title.next_to(branch_label, DOWN, buff=0.12)

        shell_elements: List[Any] = [frame, branch_label]
        content_elements: List[Any] = [title]
        bullet_items: List[Text] = []
        cursor_y = title.get_bottom()[1] - 0.18

        if spec.subtitle:
            subtitle = self._make_text(spec.subtitle, 17, self.SECONDARY_TEXT, max_width=frame.width - 0.85)
            subtitle.next_to(title, DOWN, buff=0.1)
            content_elements.append(subtitle)
            cursor_y = subtitle.get_bottom()[1] - 0.18

        keyword_row = self._build_keyword_row(spec, frame.width - 1.0)
        if keyword_row is not None:
            keyword_row.move_to([frame.get_center()[0], cursor_y - keyword_row.height / 2.0, 0.0])
            content_elements.append(keyword_row)
            cursor_y = keyword_row.get_bottom()[1] - 0.24

        template = str(getattr(spec, "card_template", "image_bullets") or "image_bullets").strip().lower()
        if template == "title_only":
            body = self._build_title_only_body(spec, frame, cursor_y)
        elif template == "quote":
            body = self._build_quote_body(spec, frame, cursor_y)
        elif template == "compare":
            body = self._build_compare_body(spec, frame, cursor_y)
        elif template == "example":
            body = self._build_example_body(spec, frame, cursor_y)
        elif template == "summary":
            body = self._build_summary_body(spec, frame, cursor_y)
        else:
            body = self._build_image_bullets_body(spec, frame, cursor_y)

        image_box = body.get("image")
        if image_box is not None:
            image_box.set_opacity(0.0)
        for item in body.get("bullets", []):
            item.set_opacity(0.0)
            bullet_items.append(item)
        content_elements.extend(body.get("elements", []))

        shell = VGroup(*shell_elements)
        content = VGroup(*content_elements)
        group = VGroup(shell, content)

        return {
            "group": group,
            "shell": shell,
            "content": content,
            "image": image_box,
            "bullets": bullet_items,
        }

    def _build_outro_summary_card(self, plan: Dict[str, Any]) -> VGroup:
        zone = self._zone_layout["content"]
        frame = RoundedRectangle(
            width=zone["width"],
            height=zone["height"],
            corner_radius=0.22,
            fill_color=self.CONTENT_CARD_BG,
            fill_opacity=1.0,
            stroke_color=self.CONTENT_CARD_STROKE,
            stroke_width=1.8,
        )
        frame.move_to([0.0, zone["center_y"], 0.0])

        topic = str(plan.get("topic", "Untitled")).strip() or "Untitled"
        branches = plan.get("branches", []) if isinstance(plan.get("branches", []), list) else []
        branch_count = len(branches)
        node_count = sum(int(branch.get("node_count", len(branch.get("nodes", [])) or 0)) for branch in branches if isinstance(branch, dict))

        eyebrow = self._make_text("Final Summary", 16, self.ACCENT_TEXT, max_width=frame.width - 0.8)
        eyebrow.move_to(frame.get_top() + DOWN * 0.34)
        title = self._make_text(topic, 28, self.TITLE_TEXT, max_width=frame.width - 0.8)
        title.next_to(eyebrow, DOWN, buff=0.12)
        subtitle = self._make_text(
            f"{branch_count} branches - {node_count} nodes",
            17,
            self.SECONDARY_TEXT,
            max_width=frame.width - 0.9,
        )
        subtitle.next_to(title, DOWN, buff=0.1)

        branch_lines: List[str] = []
        for branch in branches[:4]:
            if not isinstance(branch, dict):
                continue
            branch_title = str(branch.get("title", "Branch")).strip() or "Branch"
            branch_nodes = int(branch.get("node_count", len(branch.get("nodes", [])) or 0))
            branch_lines.append(f"{branch_title} ({branch_nodes})")
        if len(branches) > 4:
            branch_lines.append(f"+ {len(branches) - 4} more branches")

        elements: List[Any] = [frame, eyebrow, title, subtitle]
        if branch_lines:
            bullets = VGroup(*[self._make_text(f"- {line}", 18, self.TITLE_TEXT, max_width=frame.width - 1.1) for line in branch_lines])
            bullets.arrange(DOWN, aligned_edge=LEFT, buff=0.18)
            panel = self._build_bullet_panel(bullets, frame.width - 1.0)
            panel.move_to([frame.get_center()[0], subtitle.get_bottom()[1] - panel.height / 2.0 - 0.22, 0.0])
            elements.append(panel)

        takeaway_text = self._make_text(
            "Review the structure, then revisit the branch you want to apply first.",
            17,
            self.SECONDARY_TEXT,
            max_width=frame.width - 1.0,
        )
        takeaway_panel = RoundedRectangle(
            width=frame.width - 1.0,
            height=max(0.95, takeaway_text.height + 0.36),
            corner_radius=0.16,
            fill_color=self.CARD_TINT_BG,
            fill_opacity=1.0,
            stroke_width=0,
        )
        takeaway_panel.move_to([frame.get_center()[0], frame.get_bottom()[1] + takeaway_panel.height / 2.0 + 0.32, 0.0])
        takeaway_text.move_to(takeaway_panel.get_center())
        elements.extend([takeaway_panel, takeaway_text])

        return VGroup(*elements)

    def _build_title_only_body(self, spec, frame: RoundedRectangle, cursor_y: float) -> Dict[str, Any]:
        body_text = getattr(spec, "subtitle_text", "").strip() or getattr(spec, "narration", "").strip() or spec.title
        body = self._make_text(body_text, 26, self.TITLE_TEXT, max_width=frame.width - 1.0)
        body.move_to([frame.get_center()[0], (cursor_y + frame.get_bottom()[1] + 0.5) / 2.0, 0.0])
        return {"elements": [body], "image": None, "bullets": []}

    def _build_quote_body(self, spec, frame: RoundedRectangle, cursor_y: float) -> Dict[str, Any]:
        quote_panel = RoundedRectangle(
            width=frame.width - 0.8,
            height=max(2.6, frame.get_top()[1] - cursor_y + abs(frame.get_bottom()[1]) - 0.7),
            corner_radius=0.18,
            fill_color=self.CARD_TINT_BG,
            fill_opacity=1.0,
            stroke_width=0,
        )
        quote_panel.move_to([frame.get_center()[0], (cursor_y + frame.get_bottom()[1] + 0.45) / 2.0, 0.0])
        quote = self._make_text(
            getattr(spec, "subtitle_text", "").strip() or getattr(spec, "narration", "").strip() or spec.title,
            24,
            self.TITLE_TEXT,
            max_width=quote_panel.width - 0.7,
        )
        quote.move_to(quote_panel.get_center())
        return {"elements": [quote_panel, quote], "image": None, "bullets": []}

    def _build_compare_body(self, spec, frame: RoundedRectangle, cursor_y: float) -> Dict[str, Any]:
        bullets = list(getattr(spec, "bullets", []))
        if len(bullets) < 2:
            return self._build_summary_body(spec, frame, cursor_y)
        left_text = self._make_text(bullets[0], 18, self.TITLE_TEXT, max_width=(frame.width - 1.3) / 2.0)
        right_text = self._make_text(bullets[1], 18, self.TITLE_TEXT, max_width=(frame.width - 1.3) / 2.0)
        left_panel = RoundedRectangle(width=(frame.width - 1.0) / 2.0, height=1.8, corner_radius=0.16, fill_color=self.CARD_TINT_BG, fill_opacity=1.0, stroke_width=0)
        right_panel = RoundedRectangle(width=(frame.width - 1.0) / 2.0, height=1.8, corner_radius=0.16, fill_color=self.CARD_TINT_BG, fill_opacity=1.0, stroke_width=0)
        panels = VGroup(VGroup(left_panel, left_text), VGroup(right_panel, right_text))
        panels.arrange(RIGHT, buff=0.2)
        panels.move_to([frame.get_center()[0], cursor_y - panels.height / 2.0 - 0.1, 0.0])
        left_text.move_to(left_panel.get_center())
        right_text.move_to(right_panel.get_center())
        extra_items: List[Text] = []
        elements: List[Any] = [panels]
        if len(bullets) > 2:
            extra_group = self._build_bullets(type("Spec", (), {"bullets": bullets[2:]})(), frame.width - 1.0)
            if extra_group is not None:
                extra_panel = self._build_bullet_panel(extra_group, frame.width - 1.0)
                extra_panel.move_to([frame.get_center()[0], panels.get_bottom()[1] - extra_panel.height / 2.0 - 0.2, 0.0])
                elements.append(extra_panel)
                extra_items.extend(list(extra_group))
        return {"elements": elements, "image": None, "bullets": extra_items}

    def _build_example_body(self, spec, frame: RoundedRectangle, cursor_y: float) -> Dict[str, Any]:
        elements: List[Any] = []
        bullet_items: List[Text] = []
        image_box = self._build_image_block(spec, width=frame.width - 1.0, height=2.45)
        local_cursor = cursor_y
        if image_box is not None:
            image_box.move_to([frame.get_center()[0], local_cursor - image_box.height / 2.0, 0.0])
            elements.append(image_box)
            local_cursor = image_box.get_bottom()[1] - 0.2
        takeaway = self._make_text(getattr(spec, "subtitle_text", "").strip() or getattr(spec, "narration", "").strip(), 18, self.SECONDARY_TEXT, max_width=frame.width - 1.0)
        takeaway_panel = RoundedRectangle(width=frame.width - 1.0, height=max(1.1, takeaway.height + 0.45), corner_radius=0.16, fill_color=self.CARD_TINT_BG, fill_opacity=1.0, stroke_width=0)
        takeaway_panel.move_to([frame.get_center()[0], local_cursor - takeaway_panel.height / 2.0, 0.0])
        takeaway.move_to(takeaway_panel.get_center())
        elements.extend([takeaway_panel, takeaway])
        local_cursor = takeaway_panel.get_bottom()[1] - 0.2
        bullets = self._build_bullets(spec, frame.width - 1.0)
        if bullets is not None:
            bullet_panel = self._build_bullet_panel(bullets, frame.width - 1.0)
            bullet_panel.move_to([frame.get_center()[0], local_cursor - bullet_panel.height / 2.0, 0.0])
            elements.append(bullet_panel)
            bullet_items.extend(list(bullets))
        return {"elements": elements, "image": image_box, "bullets": bullet_items}

    def _build_summary_body(self, spec, frame: RoundedRectangle, cursor_y: float) -> Dict[str, Any]:
        bullets = self._build_bullets(spec, frame.width - 1.0)
        if bullets is None:
            return self._build_title_only_body(spec, frame, cursor_y)
        header = self._make_text("Takeaway", 16, self.ACCENT_TEXT, max_width=frame.width - 1.0)
        header.move_to([frame.get_center()[0], cursor_y - 0.15, 0.0])
        panel = self._build_bullet_panel(bullets, frame.width - 1.0)
        panel.move_to([frame.get_center()[0], header.get_bottom()[1] - panel.height / 2.0 - 0.18, 0.0])
        return {"elements": [header, panel], "image": None, "bullets": list(bullets)}

    def _build_image_bullets_body(self, spec, frame: RoundedRectangle, cursor_y: float) -> Dict[str, Any]:
        elements: List[Any] = []
        bullet_items: List[Text] = []
        image_box = self._build_image_block(spec, width=frame.width - 1.0, height=2.7)
        local_cursor = cursor_y
        if image_box is not None:
            image_box.move_to([frame.get_center()[0], local_cursor - image_box.height / 2.0, 0.0])
            elements.append(image_box)
            local_cursor = image_box.get_bottom()[1] - 0.22
        bullets = self._build_bullets(spec, frame.width - 1.0)
        if bullets is not None:
            bullet_panel = self._build_bullet_panel(bullets, frame.width - 1.0)
            bullet_panel.move_to([frame.get_center()[0], local_cursor - bullet_panel.height / 2.0, 0.0])
            elements.append(bullet_panel)
            bullet_items.extend(list(bullets))
        return {"elements": elements, "image": image_box, "bullets": bullet_items}

    def _build_image_block(self, spec, width: float, height: float) -> VGroup | None:
        image_path = str(getattr(spec.image, "src", "")).strip()
        frame = RoundedRectangle(
            width=width,
            height=height,
            corner_radius=0.16,
            fill_color=self.IMAGE_PLACEHOLDER_BG,
            fill_opacity=1.0,
            stroke_color=self.IMAGE_PLACEHOLDER_STROKE,
            stroke_width=1.2,
        )
        if image_path:
            resolved = self._resolve_image_path(image_path)
            prepared = self._prepare_image_asset(
                resolved,
                width_px=max(320, int(width * 120)),
                height_px=max(320, int(height * 120)),
                fit=str(getattr(spec.image, "fit", "cover") or "cover").strip().lower(),
                focal=str(getattr(spec.image, "focal", "center") or "center").strip().lower(),
            )
            if prepared is not None and prepared.exists():
                try:
                    image = ImageMobject(str(prepared))
                    image.scale_to_fit_width(frame.width - 0.12)
                    image.scale_to_fit_height(frame.height - 0.12)
                    image.move_to(frame.get_center())
                    return VGroup(frame, image)
                except Exception:
                    pass

        if not image_path:
            return None
        text = self._make_text("IMAGE", 18, self.SECONDARY_TEXT)
        text.move_to(frame.get_center())
        return VGroup(frame, text)

    def _resolve_image_path(self, image_path: str) -> Path:
        resolved = Path(image_path)
        if resolved.is_absolute():
            return resolved
        return ROOT_DIR / resolved

    def _prepare_image_asset(self, image_path: Path, width_px: int, height_px: int, fit: str, focal: str) -> Path | None:
        if Image is None or not image_path.exists():
            return image_path if image_path.exists() else None

        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        cache_key = md5(f"{image_path.resolve()}::{image_path.stat().st_mtime_ns}::{width_px}::{height_px}::{fit}::{focal}".encode("utf-8")).hexdigest()
        output_path = CACHE_DIR / f"{cache_key}.png"
        if output_path.exists():
            return output_path

        try:
            with Image.open(image_path) as source:
                image = source.convert("RGBA")
                if fit == "contain":
                    rendered = self._render_image_contain(image, width_px, height_px)
                else:
                    rendered = self._render_image_cover(image, width_px, height_px, focal)
                rendered.save(output_path)
                return output_path
        except Exception:
            return image_path

    def _render_image_contain(self, image, width_px: int, height_px: int):
        resample = getattr(Image, "Resampling", Image).LANCZOS
        canvas = Image.new("RGBA", (width_px, height_px), (255, 255, 255, 0))
        ratio = min(width_px / max(1, image.width), height_px / max(1, image.height))
        resized = image.resize((max(1, int(image.width * ratio)), max(1, int(image.height * ratio))), resample)
        offset = ((width_px - resized.width) // 2, (height_px - resized.height) // 2)
        canvas.paste(resized, offset, resized)
        return canvas

    def _render_image_cover(self, image, width_px: int, height_px: int, focal: str):
        target_ratio = width_px / max(1, height_px)
        source_ratio = image.width / max(1, image.height)
        if source_ratio > target_ratio:
            crop_height = image.height
            crop_width = int(crop_height * target_ratio)
        else:
            crop_width = image.width
            crop_height = int(crop_width / target_ratio)

        anchor_x, anchor_y = self._focal_anchor(focal)
        max_left = max(0, image.width - crop_width)
        max_top = max(0, image.height - crop_height)
        left = int(max_left * anchor_x)
        top = int(max_top * anchor_y)
        cropped = image.crop((left, top, left + crop_width, top + crop_height))
        resample = getattr(Image, "Resampling", Image).LANCZOS
        return cropped.resize((width_px, height_px), resample)

    def _focal_anchor(self, focal: str) -> Tuple[float, float]:
        text = (focal or "center").strip().lower()
        x = 0.5
        y = 0.5
        if "left" in text:
            x = 0.0
        elif "right" in text:
            x = 1.0
        if "top" in text:
            y = 0.0
        elif "bottom" in text:
            y = 1.0
        return x, y

    def _build_bullets(self, spec, max_width: float) -> VGroup | None:
        bullets: List[Text] = []
        for item in getattr(spec, "bullets", []):
            line = self._make_text(f"- {item}", 18, self.TITLE_TEXT, max_width=max_width - 0.4)
            bullets.append(line)
        if not bullets:
            return None
        group = VGroup(*bullets)
        group.arrange(DOWN, aligned_edge=LEFT, buff=0.18)
        return group

    def _build_bullet_panel(self, bullets: VGroup, max_width: float) -> VGroup:
        panel = RoundedRectangle(
            width=max_width,
            height=bullets.height + 0.55,
            corner_radius=0.16,
            fill_color=self.CARD_TINT_BG,
            fill_opacity=1.0,
            stroke_width=0,
        )
        bullets.align_to(panel.get_left() + RIGHT * 0.28, LEFT)
        bullets.move_to(panel.get_center())
        bullets.shift(LEFT * ((panel.width - bullets.width) / 2.0 - 0.2))
        return VGroup(panel, bullets)

    def _build_keyword_row(self, spec, max_width: float) -> VGroup | None:
        keywords = list(getattr(spec, "keywords", []))[:3]
        if not keywords:
            return None
        chips: List[VGroup] = []
        for keyword in keywords:
            label = self._make_text(keyword, 14, self.KEYWORD_TEXT)
            frame = RoundedRectangle(
                width=label.width + 0.36,
                height=0.42,
                corner_radius=0.12,
                fill_color=self.KEYWORD_BG,
                fill_opacity=1.0,
                stroke_width=0,
            )
            label.move_to(frame.get_center())
            chips.append(VGroup(frame, label))
        group = VGroup(*chips)
        group.arrange(RIGHT, buff=0.12)
        if group.width > max_width:
            group.scale_to_fit_width(max_width)
        return group

    def _build_subtitle_shell(self) -> RoundedRectangle:
        zone = self._zone_layout["subtitle"]
        shell = RoundedRectangle(
            width=zone["width"],
            height=zone["height"],
            corner_radius=0.16,
            fill_color=self.SUBTITLE_BG,
            fill_opacity=0.95,
            stroke_width=0,
        )
        shell.move_to([0.0, zone["center_y"], 0.0])
        return shell

    def _build_subtitle_text(self, text: str) -> Text:
        zone = self._zone_layout["subtitle"]
        subtitle = self._make_text(text or " ", 20, self.SUBTITLE_TEXT, max_width=zone["width"] - 0.4)
        subtitle.move_to([0.0, zone["center_y"], 0.0])
        return subtitle

    def _make_text(self, content: str, font_size: int, color: str, max_width: float | None = None) -> Text:
        text = Text(str(content or " "), font_size=font_size, color=color)
        if max_width is not None and text.width > max_width:
            text.scale_to_fit_width(max_width)
        return text
