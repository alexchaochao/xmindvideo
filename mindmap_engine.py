from __future__ import annotations

import argparse
import copy
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Tuple
from xml.etree import ElementTree as ET

import numpy as np
from input_validator import validate_payload
from subtitle_export import write_subtitle_outputs
from timeline_planner import build_timeline_plans
from voice_pipeline import generate_voice_manifest, write_voice_manifest

from manim import (
    WHITE,
    ORIGIN,
    DOWN,
    config,
    Circle,
    Create,
    FadeIn,
    FadeOut,
    LaggedStart,
    Restore,
    Line,
    DashedLine,
    Mobject,
    Rectangle,
    RoundedRectangle,
    ImageMobject,
    MovingCameraScene,
    Text,
    VGroup,
    smooth,
)

try:
    from manimpango import list_fonts
except Exception:
    list_fonts = None


@dataclass
class TreeNode:
    topic: str
    node_id: str | None = None
    node_type: str = "normal"
    summary_range: Tuple[int, int] | None = None
    style: Dict[str, Any] = field(default_factory=dict)
    present: Dict[str, Any] = field(default_factory=dict)
    summaries: List["TreeNode"] = field(default_factory=list)
    children: List["TreeNode"] = field(default_factory=list)


@dataclass
class NodeVisual:
    node_group: VGroup
    line_from_parent: Mobject | None
    radius: float
    depth: int
    parent: "NodeVisual | None" = None
    node_id: str | None = None
    node_type: str = "normal"
    summary_range: Tuple[int, int] | None = None
    present: Dict[str, Any] = field(default_factory=dict)
    branch_root: "NodeVisual | None" = None
    subtree_width: float = 0.0
    subtree_height: float = 0.0
    children: List["NodeVisual"] = field(default_factory=list)
    summaries: List["NodeVisual"] = field(default_factory=list)


@dataclass
class RelationVisual:
    source_id: str
    target_id: str
    source_node: NodeVisual
    target_node: NodeVisual
    line: Mobject
    label: Mobject | None = None
    shown: bool = False


@dataclass
class BatchJob:
    name: str
    data: Dict
    growth_style: str


class MindMapEngineScene(MovingCameraScene):
    """Reusable Manim mind-map scene.

    Export MP4:
    1) Update DATA with your nested dict.
    2) Run: manim -pqh mindmap_engine.py MindMapEngineScene --format=mp4

    Growth styles (GROWTH_STYLE):
    - "line_then_node": draw line first, then child node (default)
    - "grow_from_parent": node appears from parent direction
    - "cascade": line and node appear with lagged timing
    """

    DATA: Dict = {
        "topic": "Root",
        "children": [
            {
                "topic": "Sub1",
                "children": [
                    {"topic": "Sub1-1"},
                    {"topic": "Sub1-2"},
                ],
            },
            {
                "topic": "Sub2",
                "children": [
                    {"topic": "Sub2-1"},
                    {"topic": "Sub2-2"},
                ],
            },
            {"topic": "Sub3"},
        ],
    }

    GROWTH_STYLE = "line_then_node"
    NODE_RADIUS = 0.45
    FONT_SIZE = 28
    LEVEL_GAP = 2.2
    MIN_NODE_RADIUS = 0.34
    MAX_NODE_RADIUS = 0.86
    NODE_INNER_PADDING = 0.24
    BOX_HORIZONTAL_PADDING = 0.34
    BOX_VERTICAL_PADDING = 0.22
    HORIZONTAL_GAP = 1.8
    VERTICAL_GAP = 2.0
    UNDERLINE_GAP = 0.16
    CHILD_SECTOR_RATIO = 0.72
    MIN_NODE_DISTANCE_FACTOR = 1.14
    LAYOUT_RELAX_STEPS = 20
    LAYOUT_RELAX_STRENGTH = 0.42
    FRAME_PADDING = 0.7
    SUMMARY_HORIZONTAL_GAP = 1.0
    DEFAULT_NODE_SHAPE = "rounded_rect"
    DEFAULT_TEXT_COLOR = "#FFFFFF"
    TEXT_COLOR_SCHEME: List[str] = []
    DEFAULT_WRAP_CHARS = 20
    NODE_SCALE = 1.0
    BACKGROUND_COLOR = "#eee3d3"
    BACKGROUND_IMAGE = ""
    BACKGROUND_IMAGE_OPACITY = 1.0
    LAYOUT_MODE = "hierarchical"
    DIRECTIONAL_SECTOR_DEGREES = 40.0
    GLOBAL_RELAX_STEPS = 18
    GLOBAL_RELAX_STRENGTH = 0.34
    CONNECTOR_STYLE = "orthogonal"
    CONNECTOR_COLOR = "#93A3BC"
    SUMMARY_CONNECTOR_COLOR = "#A7F3D0"
    RELATION_LINE_COLOR = "#FDE68A"
    SPEED_FACTOR = 1.0
    TARGET_DURATION = 0.0
    FINAL_WAIT = 0.8
    MIN_FIT_SCALE = 0.0
    BRANCH_SWITCH_DELAY = 0.22
    ROOT_TO_FIRST_BRANCH_DELAY = 0.16
    PRESENTATION_MODE = "branch_first_root_last"
    ROOT_REVEAL_DELAY = 0.15
    CAMERA_MODE = "branch_focus"
    # branch_focus: move camera frame
    # branch_layer_center: keep camera fixed; move current branch to center and restore later
    # dual_layer_center: decouple overview/focus objects; play branch in focus layer then commit to overview
    CAMERA_FOCUS_PADDING = 0.35
    CAMERA_MAX_FOCUS_SCALE = 2.8
    CAMERA_FOCUS_RUN_TIME = 0.45
    CAMERA_RETURN_RUN_TIME = 0.4
    OVERVIEW_DIM_OPACITY = 0.08
    FOCUS_LAYER_Z_INDEX = 60
    OVERVIEW_LAYER_Z_INDEX = 10
    FOCUS_CHILD_TEXT_COLOR = "#1F2937"
    RELATION_REVEAL_MODE = "progressive"

    def construct(self) -> None:
        self.font_name = self._pick_chinese_font()
        self._load_layout_tuning_from_env()
        self._apply_background()
        data = self._load_data_from_env_or_default()
        self._relation_visuals: List[RelationVisual] = []
        self._shown_node_ids: set[str] = set()
        self._completed_node_ids: set[str] = set()
        self._committed_overview_groups: List[tuple[NodeVisual, VGroup]] = []
        self._active_focus_group: VGroup | None = None
        self._active_focus_branch: NodeVisual | None = None
        self._active_focus_scale: float = 1.0
        self._active_focus_center = np.array(ORIGIN)
        relation_specs = self._extract_relation_specs(data)
        self.GROWTH_STYLE = self._load_growth_style_from_env_or_default()

        root = self._parse_tree(data)
        if self.LAYOUT_MODE == "hierarchical":
            visual_tree = self._build_hierarchical_tree(root, depth=0, parent_visual=None)
        else:
            visual_tree = self._build_visual_tree(root, ORIGIN, 0.0, 6.283185307179586, 0, None)
        self._visual_root = visual_tree

        if self.LAYOUT_MODE == "directional":
            self._relax_global_layout(visual_tree)

        self._annotate_branch_roots(visual_tree)
        self._relation_visuals = self._build_relation_visuals(visual_tree, relation_specs)

        self._fit_layout_to_frame(visual_tree)
        self._overview_camera_center = np.array(self.camera.frame.get_center())
        self._overview_camera_width = float(self.camera.frame.width)
        self._overview_camera_height = float(self.camera.frame.height)
        print(
            f"[mindmap] presentation_mode={self.PRESENTATION_MODE}, camera_mode={self.CAMERA_MODE}, relation_mode={self.RELATION_REVEAL_MODE}"
        )
        self._configure_timing(visual_tree)

        self._animate_tree(visual_tree, depth=0)
        self._reveal_remaining_relations()
        self.wait(self._scaled_time(self.FINAL_WAIT))

    def _pick_chinese_font(self) -> str | None:
        preferred = [
            "Source Han Sans CN",
            "Noto Sans CJK SC",
            "WenQuanYi Zen Hei",
            "Microsoft YaHei",
            "SimHei",
            "PingFang SC",
        ]
        if list_fonts is None:
            return None

        available = set(list_fonts())
        for font in preferred:
            if font in available:
                return font
        return None

    def _load_data_from_env_or_default(self) -> Dict:
        payload = os.getenv("MINDMAP_DATA_JSON", "").strip()
        if not payload:
            return _normalize_payload_text(self.DATA)

        try:
            loaded = json.loads(payload)
        except json.JSONDecodeError:
            return _normalize_payload_text(self.DATA)

        if isinstance(loaded, dict):
            return _normalize_payload_text(loaded)
        return _normalize_payload_text(self.DATA)

    def _load_growth_style_from_env_or_default(self) -> str:
        style = os.getenv("MINDMAP_GROWTH_STYLE", "").strip()
        if style in {"line_then_node", "grow_from_parent", "cascade"}:
            return style
        return self.GROWTH_STYLE

    def _load_layout_tuning_from_env(self) -> None:
        self.LEVEL_GAP = self._env_float("MINDMAP_LEVEL_GAP", self.LEVEL_GAP)
        self.MIN_NODE_DISTANCE_FACTOR = self._env_float(
            "MINDMAP_MIN_DISTANCE_FACTOR", self.MIN_NODE_DISTANCE_FACTOR
        )
        self.LAYOUT_RELAX_STEPS = self._env_int("MINDMAP_RELAX_STEPS", self.LAYOUT_RELAX_STEPS)
        self.DEFAULT_NODE_SHAPE = self._env_str("MINDMAP_NODE_SHAPE", self.DEFAULT_NODE_SHAPE)
        raw_text_color = os.getenv("MINDMAP_TEXT_COLOR", "").strip()
        self._use_uniform_text_color = bool(raw_text_color)
        if raw_text_color:
            self.DEFAULT_TEXT_COLOR = raw_text_color

        scheme_raw = os.getenv("MINDMAP_TEXT_COLOR_SCHEME", "").strip()
        if scheme_raw:
            self.TEXT_COLOR_SCHEME = [
                color.strip()
                for color in re.split(r"[,;|]", scheme_raw)
                if color.strip()
            ]
        else:
            self.TEXT_COLOR_SCHEME = []

        self.FONT_SIZE = self._env_int("MINDMAP_FONT_SIZE", self.FONT_SIZE)
        self.DEFAULT_WRAP_CHARS = self._env_int("MINDMAP_WRAP_CHARS", self.DEFAULT_WRAP_CHARS)
        self.NODE_SCALE = self._env_float("MINDMAP_NODE_SCALE", self.NODE_SCALE)
        self.BACKGROUND_COLOR = self._env_str("MINDMAP_BACKGROUND_COLOR", self.BACKGROUND_COLOR)
        self.BACKGROUND_IMAGE = self._env_str("MINDMAP_BACKGROUND_IMAGE", self.BACKGROUND_IMAGE)
        self.BACKGROUND_IMAGE_OPACITY = self._env_float(
            "MINDMAP_BACKGROUND_IMAGE_OPACITY",
            self.BACKGROUND_IMAGE_OPACITY,
        )
        self.LAYOUT_MODE = self._env_str("MINDMAP_LAYOUT_MODE", self.LAYOUT_MODE).strip().lower()
        self.HORIZONTAL_GAP = self._env_float("MINDMAP_HORIZONTAL_GAP", self.HORIZONTAL_GAP)
        self.VERTICAL_GAP = self._env_float("MINDMAP_VERTICAL_GAP", self.VERTICAL_GAP)
        self.DIRECTIONAL_SECTOR_DEGREES = self._env_float(
            "MINDMAP_DIRECTIONAL_SECTOR_DEG",
            self.DIRECTIONAL_SECTOR_DEGREES,
        )
        self.GLOBAL_RELAX_STEPS = self._env_int("MINDMAP_GLOBAL_RELAX_STEPS", self.GLOBAL_RELAX_STEPS)
        self.GLOBAL_RELAX_STRENGTH = self._env_float(
            "MINDMAP_GLOBAL_RELAX_STRENGTH",
            self.GLOBAL_RELAX_STRENGTH,
        )
        self.CONNECTOR_STYLE = self._env_str("MINDMAP_CONNECTOR_STYLE", self.CONNECTOR_STYLE).strip().lower()
        self.CONNECTOR_COLOR = self._env_str("MINDMAP_CONNECTOR_COLOR", self.CONNECTOR_COLOR)
        self.SUMMARY_CONNECTOR_COLOR = self._env_str("MINDMAP_SUMMARY_CONNECTOR_COLOR", self.SUMMARY_CONNECTOR_COLOR)
        self.RELATION_LINE_COLOR = self._env_str("MINDMAP_RELATION_LINE_COLOR", self.RELATION_LINE_COLOR)
        self.BRANCH_SWITCH_DELAY = self._env_float("MINDMAP_BRANCH_SWITCH_DELAY", self.BRANCH_SWITCH_DELAY)
        self.ROOT_TO_FIRST_BRANCH_DELAY = self._env_float(
            "MINDMAP_ROOT_TO_FIRST_BRANCH_DELAY",
            self.ROOT_TO_FIRST_BRANCH_DELAY,
        )
        self.PRESENTATION_MODE = self._env_str("MINDMAP_PRESENTATION_MODE", self.PRESENTATION_MODE).strip().lower()
        if self.PRESENTATION_MODE in {"branchfirstrootlast", "branch_first", "branch_first_last"}:
            self.PRESENTATION_MODE = "branch_first_root_last"
        elif self.PRESENTATION_MODE not in {"branch_first_root_last", "root_first"}:
            self.PRESENTATION_MODE = "branch_first_root_last"
        self.ROOT_REVEAL_DELAY = self._env_float("MINDMAP_ROOT_REVEAL_DELAY", self.ROOT_REVEAL_DELAY)
        camera_mode_raw = self._env_str("MINDMAP_CAMERA_MODE", self.CAMERA_MODE).strip().lower().replace("-", "_")
        if camera_mode_raw in {"dual", "dual_layer", "dual_layer_center", "dualcenter"}:
            self.CAMERA_MODE = "dual_layer_center"
        elif camera_mode_raw in {"layer", "branch_layer", "branch_layer_center"}:
            self.CAMERA_MODE = "branch_layer_center"
        elif camera_mode_raw in {"focus", "branch_focus", "camera_focus"}:
            self.CAMERA_MODE = "branch_focus"
        else:
            self.CAMERA_MODE = "branch_focus"
        self.CAMERA_FOCUS_PADDING = self._env_float("MINDMAP_CAMERA_FOCUS_PADDING", self.CAMERA_FOCUS_PADDING)
        self.CAMERA_MAX_FOCUS_SCALE = self._env_float("MINDMAP_CAMERA_MAX_FOCUS_SCALE", self.CAMERA_MAX_FOCUS_SCALE)
        self.CAMERA_FOCUS_RUN_TIME = self._env_float("MINDMAP_CAMERA_FOCUS_RUN_TIME", self.CAMERA_FOCUS_RUN_TIME)
        self.CAMERA_RETURN_RUN_TIME = self._env_float("MINDMAP_CAMERA_RETURN_RUN_TIME", self.CAMERA_RETURN_RUN_TIME)
        self.OVERVIEW_DIM_OPACITY = self._env_float("MINDMAP_OVERVIEW_DIM_OPACITY", self.OVERVIEW_DIM_OPACITY)
        self.FOCUS_LAYER_Z_INDEX = self._env_int("MINDMAP_FOCUS_LAYER_Z_INDEX", self.FOCUS_LAYER_Z_INDEX)
        self.OVERVIEW_LAYER_Z_INDEX = self._env_int("MINDMAP_OVERVIEW_LAYER_Z_INDEX", self.OVERVIEW_LAYER_Z_INDEX)
        self.FOCUS_CHILD_TEXT_COLOR = self._env_str("MINDMAP_FOCUS_CHILD_TEXT_COLOR", self.FOCUS_CHILD_TEXT_COLOR)
        relation_mode_raw = self._env_str("MINDMAP_RELATION_REVEAL_MODE", self.RELATION_REVEAL_MODE)
        relation_mode_raw = relation_mode_raw.strip().lower().replace("-", "_")
        if relation_mode_raw in {"progressive", "node_progressive", "step", "stepwise"}:
            self.RELATION_REVEAL_MODE = "progressive"
        elif relation_mode_raw in {"deferred", "final", "end", "all_at_end", "final_only"}:
            self.RELATION_REVEAL_MODE = "deferred"
        else:
            self.RELATION_REVEAL_MODE = "progressive"
        self.SPEED_FACTOR = self._env_float("MINDMAP_SPEED_FACTOR", self.SPEED_FACTOR)
        self.TARGET_DURATION = self._env_float("MINDMAP_TARGET_DURATION", self.TARGET_DURATION)
        self.FINAL_WAIT = self._env_float("MINDMAP_FINAL_WAIT", self.FINAL_WAIT)
        self.FRAME_PADDING = self._env_float("MINDMAP_FRAME_PADDING", self.FRAME_PADDING)
        self.MIN_FIT_SCALE = self._env_float("MINDMAP_MIN_FIT_SCALE", self.MIN_FIT_SCALE)
        self.SUMMARY_HORIZONTAL_GAP = self._env_float(
            "MINDMAP_SUMMARY_HORIZONTAL_GAP",
            self.SUMMARY_HORIZONTAL_GAP,
        )
        self._warn_deprecated_env_params()

    def _warn_deprecated_env_params(self) -> None:
        deprecated = {
            "MINDMAP_FOCUS_BRANCH_SCALE": "Replaced by camera-based focus modes; use MINDMAP_CAMERA_MODE + MINDMAP_CAMERA_FOCUS_PADDING.",
            "MINDMAP_COMPLETED_BRANCH_OPACITY": "No longer used in dual-layer flow; use MINDMAP_OVERVIEW_DIM_OPACITY.",
            "MINDMAP_ACTIVE_BRANCH_OPACITY": "No longer used in dual-layer flow; focus layer controls visibility automatically.",
            "MINDMAP_CAMERA_FOCUS_X_BIAS_RATIO": "Center bias is removed; camera uses centered framing.",
            "MINDMAP_CAMERA_FOCUS_Y_BIAS_RATIO": "Center bias is removed; camera uses centered framing.",
        }
        for key, note in deprecated.items():
            raw = os.getenv(key, "")
            if raw.strip():
                print(f"[mindmap][warn] {key} is ignored. {note}")

    def _env_float(self, key: str, fallback: float) -> float:
        raw = os.getenv(key, "").strip()
        if not raw:
            return fallback
        try:
            return float(raw)
        except ValueError:
            return fallback

    def _env_int(self, key: str, fallback: int) -> int:
        raw = os.getenv(key, "").strip()
        if not raw:
            return fallback
        try:
            return int(raw)
        except ValueError:
            return fallback

    def _env_str(self, key: str, fallback: str) -> str:
        raw = os.getenv(key, "").strip()
        return raw or fallback

    def _apply_background(self) -> None:
        self.camera.background_color = self.BACKGROUND_COLOR

        image_path = self.BACKGROUND_IMAGE.strip()
        if not image_path:
            return

        resolved = Path(image_path).expanduser()
        if not resolved.exists():
            return

        background = ImageMobject(str(resolved))
        if background.width > 1e-6 and background.height > 1e-6:
            scale_ratio = max(
                config.frame_width / background.width,
                config.frame_height / background.height,
            )
            background.scale(scale_ratio)

        background.set_opacity(max(0.0, min(1.0, self.BACKGROUND_IMAGE_OPACITY)))
        background.move_to(ORIGIN)
        self.add(background)

    def _make_text(self, content: str, font_size: int) -> Text:
        if self.font_name:
            return Text(content, font=self.font_name, font_size=font_size)
        return Text(content, font_size=font_size)

    def _parse_tree(self, data: Dict) -> TreeNode:
        topic = _repair_text(str(data.get("topic", "Untitled")))
        node_id_value = data.get("node_id", data.get("id"))
        node_id = str(node_id_value).strip() if node_id_value not in (None, "") else None
        style = data.get("style", {})
        if not isinstance(style, dict):
            style = {}
        present = data.get("present", {})
        if not isinstance(present, dict):
            present = {}

        node_type = str(data.get("node_type", "normal"))
        summary_range = self._normalize_summary_range(data.get("summary_range") or data.get("range"))

        summaries_data = data.get("summaries", []) or []
        summaries = []
        for item in summaries_data:
            if not isinstance(item, dict):
                continue
            summary_node = dict(item)
            summary_node.setdefault("node_type", "summary")
            summaries.append(self._parse_tree(summary_node))

        children_data = data.get("children", []) or []
        children = [self._parse_tree(item) for item in children_data]
        return TreeNode(
            topic=topic,
            node_id=node_id,
            node_type=node_type,
            summary_range=summary_range,
            style=style,
            present=present,
            summaries=summaries,
            children=children,
        )

    def _extract_relation_specs(self, data: Dict[str, Any]) -> List[Dict[str, str]]:
        raw_relations = data.get("relations", data.get("relationships", []))
        if not isinstance(raw_relations, list):
            return []

        relations: List[Dict[str, str]] = []
        for entry in raw_relations:
            if not isinstance(entry, dict):
                continue
            source = entry.get("source") or entry.get("source_id") or entry.get("from")
            target = entry.get("target") or entry.get("target_id") or entry.get("to")
            if source in (None, "") or target in (None, ""):
                continue
            label_raw = entry.get("label", entry.get("title", ""))
            relations.append(
                {
                    "source": str(source).strip(),
                    "target": str(target).strip(),
                    "label": _repair_text(str(label_raw).strip()) if label_raw not in (None, "") else "",
                }
            )
        return relations

    def _normalize_summary_range(self, value: Any) -> Tuple[int, int] | None:
        if value is None:
            return None

        if isinstance(value, (list, tuple)) and len(value) >= 2:
            try:
                start = int(value[0])
                end = int(value[1])
            except (TypeError, ValueError):
                return None
            if end < start:
                start, end = end, start
            return (start, end)

        if isinstance(value, dict):
            start_raw = value.get("start")
            end_raw = value.get("end")
            if start_raw is None or end_raw is None:
                return None
            try:
                start = int(start_raw)
                end = int(end_raw)
            except (TypeError, ValueError):
                return None
            if end < start:
                start, end = end, start
            return (start, end)

        if isinstance(value, str):
            matches = re.findall(r"-?\d+", value)
            if len(matches) >= 2:
                start = int(matches[0])
                end = int(matches[1])
                if end < start:
                    start, end = end, start
                return (start, end)

        return None

    def _build_visual_tree(
        self,
        node: TreeNode,
        center,
        start_angle: float,
        end_angle: float,
        depth: int,
        parent_visual: NodeVisual | None,
        inherited_direction: float | None = None,
    ) -> NodeVisual:
        node_group, node_radius = self._create_node_group(node.topic, center, depth, node.style)
        node_direction = self._resolve_node_direction(node.style, inherited_direction)

        line = None
        current_visual = NodeVisual(
            node_group=node_group,
            line_from_parent=line,
            radius=node_radius,
            depth=depth,
            parent=parent_visual,
            node_id=node.node_id,
            node_type=node.node_type,
            summary_range=node.summary_range,
            present=node.present,
        )

        if parent_visual is not None:
            parent_center = parent_visual.node_group.get_center()
            direction = center - parent_center
            line = Line(
                start=self._node_anchor_point(parent_visual.node_group, direction),
                end=self._node_anchor_point(node_group, -direction),
                stroke_width=2.6,
                color=self.CONNECTOR_COLOR,
                stroke_opacity=0.72,
            )
            current_visual.line_from_parent = line

        children_count = len(node.children)
        if children_count == 0:
            return current_visual

        child_angles = self._compute_child_angles(
            node_style=node.style,
            start_angle=start_angle,
            end_angle=end_angle,
            children_count=children_count,
            node_direction=node_direction,
        )
        base_sector = self._resolve_sector_width(node.style)

        for idx, child in enumerate(node.children):
            child_mid = child_angles[idx]
            child_direction = self._resolve_node_direction(child.style, child_mid)
            child_sector = self._resolve_sector_width(child.style) if self._has_sector_width(child.style) else base_sector

            child_center = center + self.LEVEL_GAP * np.array(
                [np.cos(child_mid), np.sin(child_mid), 0.0]
            )

            narrowed = child_sector * self.CHILD_SECTOR_RATIO
            next_start = child_mid - narrowed / 2.0
            next_end = child_mid + narrowed / 2.0

            child_visual = self._build_visual_tree(
                child,
                child_center,
                next_start,
                next_end,
                depth + 1,
                current_visual,
                inherited_direction=child_direction,
            )
            current_visual.children.append(child_visual)

        self._relax_children_layout(current_visual)

        return current_visual

    def _create_node_group(
        self, topic: str, position, depth: int, style: Dict[str, Any]
    ) -> tuple[VGroup, float]:
        merged_style = self._merged_node_style(depth, style)
        label = self._make_text(
            self._wrap_topic(topic, merged_style["wrap_chars"]),
            merged_style["font_size"],
        )
        label.set_color(merged_style["text_color"])

        shape_name = merged_style["shape"]
        shape, collision_radius = self._build_node_shape(label, merged_style)
        label.move_to(shape.get_center())

        group = VGroup(shape, label)
        node_scale = max(0.5, min(2.0, float(self.NODE_SCALE)))
        if abs(node_scale - 1.0) > 1e-6:
            group.scale(node_scale)
            collision_radius *= node_scale
        group.move_to(position)
        return group, collision_radius

    def _merged_node_style(self, depth: int, style: Dict[str, Any]) -> Dict[str, Any]:
        default_style = self._level_style(depth) if self.LAYOUT_MODE == "hierarchical" else self._default_visual_style(depth)
        merged = dict(default_style)

        if isinstance(style, dict):
            if self.LAYOUT_MODE == "hierarchical":
                allowed = {
                    "text_color",
                    "wrap_chars",
                    "stroke_color",
                    "fill_color",
                    "fill_opacity",
                    "growth_direction",
                    "sector_width",
                }
                merged.update({key: value for key, value in style.items() if key in allowed and value not in (None, "")})
            else:
                merged.update({key: value for key, value in style.items() if value not in (None, "")})

        merged["shape"] = str(merged["shape"]).strip().lower() or self.DEFAULT_NODE_SHAPE
        merged["text_color"] = str(merged["text_color"]).strip() or self.DEFAULT_TEXT_COLOR
        merged["stroke_color"] = str(merged["stroke_color"]).strip() or default_style["stroke_color"]
        merged["fill_color"] = str(merged["fill_color"]).strip() or default_style["fill_color"]
        merged["font_size"] = self._safe_positive_int(merged["font_size"], default_style["font_size"])
        merged["wrap_chars"] = self._safe_positive_int(merged["wrap_chars"], self.DEFAULT_WRAP_CHARS)
        merged["stroke_width"] = self._env_float_or_value(merged.get("stroke_width"), default_style["stroke_width"])
        merged["fill_opacity"] = self._env_float_or_value(merged.get("fill_opacity"), default_style["fill_opacity"])
        return merged

    def _default_visual_style(self, depth: int) -> Dict[str, Any]:
        default_stroke_color, default_fill_color = self._color_for_depth(depth)
        return {
            "shape": self.DEFAULT_NODE_SHAPE,
            "text_color": self.DEFAULT_TEXT_COLOR,
            "font_size": self.FONT_SIZE,
            "wrap_chars": self.DEFAULT_WRAP_CHARS,
            "stroke_color": default_stroke_color,
            "fill_color": default_fill_color,
            "stroke_width": 3.2,
            "fill_opacity": 0.88,
        }

    def _level_style(self, depth: int) -> Dict[str, Any]:
        if depth == 0:
            return {
                "shape": "rounded_rect",
                "text_color": self._resolve_text_color(depth, "#EAF2FF"),
                "font_size": 28,
                "wrap_chars": self.DEFAULT_WRAP_CHARS,
                "stroke_color": "#60A5FA",
                "fill_color": "#183B78",
                "stroke_width": 5.2,
                "fill_opacity": 0.92,
            }
        if depth == 1:
            return {
                "shape": "rounded_rect",
                "text_color": self._resolve_text_color(depth, "#E5F3FF"),
                "font_size": 26,
                "wrap_chars": self.DEFAULT_WRAP_CHARS,
                "stroke_color": "#8CB8FF",
                "fill_color": "#0F274C",
                "stroke_width": 3.8,
                "fill_opacity": 0.85,
            }
        return {
            "shape": "no_border",
            "text_color": self._resolve_text_color(depth, "#1F2937"),
            "font_size": 24,
            "wrap_chars": self.DEFAULT_WRAP_CHARS,
            "stroke_color": "#475569",
            "fill_color": "#0F172A",
            "stroke_width": 0.0,
            "fill_opacity": 0.06,
        }

    def _resolve_text_color(self, depth: int, fallback: str) -> str:
        if self.TEXT_COLOR_SCHEME:
            index = max(0, min(depth, len(self.TEXT_COLOR_SCHEME) - 1))
            return self.TEXT_COLOR_SCHEME[index]
        if getattr(self, "_use_uniform_text_color", False):
            return self.DEFAULT_TEXT_COLOR
        return fallback

    def _env_float_or_value(self, value: Any, fallback: float) -> float:
        if value is None:
            return fallback
        try:
            return float(value)
        except (TypeError, ValueError):
            return fallback

    def _safe_positive_int(self, value: Any, fallback: int) -> int:
        try:
            parsed = int(value)
        except (TypeError, ValueError):
            return fallback
        return parsed if parsed > 0 else fallback

    def _wrap_topic(self, topic: str, wrap_chars: int) -> str:
        normalized = _repair_text(str(topic)).replace("\r\n", "\n").replace("\r", "\n").strip()
        if not normalized:
            return normalized

        parsed_wrap = self._safe_positive_int(wrap_chars, self.DEFAULT_WRAP_CHARS)
        limit = max(1, min(20, parsed_wrap))

        chunks: List[str] = []
        for line in normalized.split("\n"):
            plain = line.strip()
            if plain == "":
                chunks.append("")
                continue
            start = 0
            while start < len(plain):
                chunks.append(plain[start : start + limit])
                start += limit
        return "\n".join(chunks)

    def _build_relation_visuals(self, root: NodeVisual, relation_specs: List[Dict[str, str]]) -> List[RelationVisual]:
        if not relation_specs:
            return []

        node_index = self._build_node_index(root)
        visuals: List[RelationVisual] = []

        for relation in relation_specs:
            source_id = relation["source"]
            target_id = relation["target"]
            source_node = node_index.get(source_id)
            target_node = node_index.get(target_id)
            if source_node is None or target_node is None:
                continue

            source_center = source_node.node_group.get_center()
            target_center = target_node.node_group.get_center()
            direction = target_center - source_center
            if np.linalg.norm(direction[:2]) < 1e-6:
                continue

            start = self._node_side_center_anchor(source_node.node_group, direction)
            end = self._node_side_center_anchor(target_node.node_group, -direction)
            relation_line = DashedLine(
                start=start,
                end=end,
                dash_length=0.16,
                dashed_ratio=0.62,
                stroke_width=2.0,
                color=self.RELATION_LINE_COLOR,
                stroke_opacity=0.78,
            )

            relation_label = relation.get("label", "").strip()
            label_mobject: Mobject | None = None
            if relation_label:
                label_font_size = max(14, min(22, int(self.FONT_SIZE * 0.58)))
                label_text = self._make_text(self._wrap_topic(relation_label, 12), label_font_size)
                label_text.set_color(self.RELATION_LINE_COLOR)
                mid = (start + end) / 2.0
                normal = np.array([-(end - start)[1], (end - start)[0], 0.0])
                normal_norm = np.linalg.norm(normal[:2])
                if normal_norm > 1e-6:
                    normal = normal / normal_norm
                else:
                    normal = np.array([0.0, 1.0, 0.0])
                label_text.move_to(mid + normal * 0.2)
                label_mobject = label_text

            visuals.append(
                RelationVisual(
                    source_id=source_id,
                    target_id=target_id,
                    source_node=source_node,
                    target_node=target_node,
                    line=relation_line,
                    label=label_mobject,
                )
            )

        return visuals

    def _node_side_center_anchor(self, group: VGroup, direction) -> np.ndarray:
        dx = float(direction[0])
        dy = float(direction[1])
        if abs(dx) >= abs(dy):
            side = np.array([1.0 if dx >= 0 else -1.0, 0.0, 0.0])
        else:
            side = np.array([0.0, 1.0 if dy >= 0 else -1.0, 0.0])
        anchor = group.get_critical_point(side)
        return np.array([anchor[0], anchor[1], 0.0])

    def _build_node_index(self, root: NodeVisual) -> Dict[str, NodeVisual]:
        mapping: Dict[str, NodeVisual] = {}
        for node in self._collect_visual_nodes(root):
            if node.node_id:
                mapping[node.node_id] = node
        return mapping

    def _annotate_branch_roots(self, root: NodeVisual) -> None:
        root.branch_root = None
        for child in self._iter_hierarchical_descendants(root):
            self._assign_branch_root(child)

    def _assign_branch_root(self, node: NodeVisual) -> None:
        parent = node.parent
        if parent is None:
            node.branch_root = None
        elif parent.parent is None:
            node.branch_root = node
        else:
            node.branch_root = parent.branch_root

        for child in self._iter_hierarchical_descendants(node):
            self._assign_branch_root(child)

    def _is_displayed_node(self, node: NodeVisual) -> bool:
        return bool(node.node_id) and node.node_id in self._shown_node_ids

    def _mark_node_displayed(self, node: NodeVisual) -> None:
        if node.node_id:
            self._shown_node_ids.add(node.node_id)

    def _mark_node_completed(self, node: NodeVisual) -> None:
        if node.node_id:
            self._completed_node_ids.add(node.node_id)

    def _is_relation_ready(self, relation: RelationVisual) -> bool:
        if not (self._is_displayed_node(relation.source_node) and self._is_displayed_node(relation.target_node)):
            return False
        source_id = relation.source_node.node_id
        target_id = relation.target_node.node_id
        if not source_id or not target_id:
            return False
        return source_id in self._completed_node_ids and target_id in self._completed_node_ids

    def _reveal_relations_for_node(self, node: NodeVisual, branch_root: NodeVisual | None) -> None:
        if self.RELATION_REVEAL_MODE != "progressive":
            return

        for relation in self._relation_visuals:
            if relation.shown:
                continue
            if relation.source_node is not node and relation.target_node is not node:
                continue
            if self._is_relation_ready(relation):
                self._play_relation_visual(relation, weak=False)

    def _flush_branch_relations(self, branch_root: NodeVisual | None) -> None:
        if self.RELATION_REVEAL_MODE != "progressive" or branch_root is None:
            return

        for relation in self._relation_visuals:
            if relation.shown:
                continue
            if not self._is_relation_ready(relation):
                continue

            if relation.source_node.branch_root is branch_root or relation.target_node.branch_root is branch_root:
                self._play_relation_visual(relation, weak=False)

    def _play_relation_visual(self, relation: RelationVisual, weak: bool) -> None:
        if relation.shown:
            return

        self._refresh_relation_geometry(relation)

        if weak:
            relation.line.set_stroke(opacity=0.45, width=1.8)
            line_time = self._scaled_time(0.28)
            label_shift = DOWN * 0.02
            label_opacity = 0.62
        else:
            relation.line.set_stroke(opacity=0.82, width=2.2)
            line_time = self._scaled_time(0.36)
            label_shift = DOWN * 0.04
            label_opacity = 0.9

        self.play(Create(relation.line), run_time=line_time, rate_func=smooth)
        if relation.label is not None:
            relation.label.set_opacity(label_opacity)
            self.play(FadeIn(relation.label, shift=label_shift), run_time=self._scaled_time(0.22), rate_func=smooth)

        relation.shown = True

    def _refresh_relation_geometry(self, relation: RelationVisual) -> None:
        source_center = relation.source_node.node_group.get_center()
        target_center = relation.target_node.node_group.get_center()
        direction = target_center - source_center
        if np.linalg.norm(direction[:2]) < 1e-6:
            return

        start = self._node_side_center_anchor(relation.source_node.node_group, direction)
        end = self._node_side_center_anchor(relation.target_node.node_group, -direction)
        relation.line.put_start_and_end_on(start, end)

        if relation.label is not None:
            mid = (start + end) / 2.0
            normal = np.array([-(end - start)[1], (end - start)[0], 0.0])
            normal_norm = np.linalg.norm(normal[:2])
            if normal_norm > 1e-6:
                normal = normal / normal_norm
            else:
                normal = np.array([0.0, 1.0, 0.0])
            relation.label.move_to(mid + normal * 0.2)

    def _reveal_remaining_relations(self) -> None:
        pending = [relation for relation in self._relation_visuals if not relation.shown]
        for relation in pending:
            self._play_relation_visual(relation, weak=False)

    def _relation_key(self, relation: RelationVisual) -> tuple[str, str, str]:
        label_text = ""
        if relation.label is not None and hasattr(relation.label, "text"):
            label_text = str(getattr(relation.label, "text", ""))
        return (relation.source_id, relation.target_id, label_text)

    def _is_same_branch_relation(self, relation: RelationVisual, branch_root: NodeVisual) -> bool:
        return relation.source_node.branch_root is branch_root and relation.target_node.branch_root is branch_root

    def _play_focus_relation_for_branch(
        self,
        relation: RelationVisual,
        focus_node_index: Dict[str, NodeVisual],
        focus_group: VGroup,
    ) -> None:
        source_focus = focus_node_index.get(relation.source_id)
        target_focus = focus_node_index.get(relation.target_id)
        if source_focus is None or target_focus is None:
            return

        source_center = source_focus.node_group.get_center()
        target_center = target_focus.node_group.get_center()
        direction = target_center - source_center
        if np.linalg.norm(direction[:2]) < 1e-6:
            return

        start = self._node_side_center_anchor(source_focus.node_group, direction)
        end = self._node_side_center_anchor(target_focus.node_group, -direction)
        line = DashedLine(
            start=start,
            end=end,
            dash_length=0.16,
            dashed_ratio=0.62,
            stroke_width=2.0,
            color=self.RELATION_LINE_COLOR,
            stroke_opacity=0.82,
        )
        line.set_z_index(int(self.FOCUS_LAYER_Z_INDEX) + 2)
        focus_group.add(line)
        self.play(Create(line), run_time=self._scaled_time(0.32), rate_func=smooth)

        if relation.label is not None and hasattr(relation.label, "text"):
            label_font_size = max(14, min(22, int(self.FONT_SIZE * 0.58)))
            label_text = self._make_text(self._wrap_topic(str(getattr(relation.label, "text", "")), 12), label_font_size)
            label_text.set_color(self.RELATION_LINE_COLOR)
            mid = (start + end) / 2.0
            normal = np.array([-(end - start)[1], (end - start)[0], 0.0])
            normal_norm = np.linalg.norm(normal[:2])
            if normal_norm > 1e-6:
                normal = normal / normal_norm
            else:
                normal = np.array([0.0, 1.0, 0.0])
            label_text.move_to(mid + normal * 0.2)
            label_text.set_z_index(int(self.FOCUS_LAYER_Z_INDEX) + 3)
            focus_group.add(label_text)
            self.play(FadeIn(label_text, shift=DOWN * 0.03), run_time=self._scaled_time(0.22), rate_func=smooth)

    def _build_node_shape(self, label: Text, style: Dict[str, Any]):
        shape_name = style["shape"]
        stroke_color = style["stroke_color"]
        fill_color = style["fill_color"]
        stroke_width = style["stroke_width"]
        fill_opacity = style["fill_opacity"]

        if shape_name == "underline":
            width = label.width + self.BOX_HORIZONTAL_PADDING * 0.8
            height = label.height + self.BOX_VERTICAL_PADDING * 2
            frame = Rectangle(width=width, height=height, stroke_width=0, fill_opacity=0)
            underline_y = -height / 2.0 + self.UNDERLINE_GAP
            underline = Line(
                start=np.array([-width / 2.0, underline_y, 0.0]),
                end=np.array([width / 2.0, underline_y, 0.0]),
                color=stroke_color,
                stroke_width=stroke_width,
            )
            shape = VGroup(frame, underline)
            collision_radius = np.linalg.norm([width / 2.0, height / 2.0])
            return shape, collision_radius

        if shape_name in {"no_border", "noborder", "plain", "none"}:
            width = label.width + self.BOX_HORIZONTAL_PADDING * 2
            height = label.height + self.BOX_VERTICAL_PADDING * 2
            shape = RoundedRectangle(
                width=width,
                height=height,
                corner_radius=min(width, height) * 0.18,
                stroke_width=0,
                stroke_opacity=0,
                fill_color=fill_color,
                fill_opacity=fill_opacity,
            )
            collision_radius = np.linalg.norm([width / 2.0, height / 2.0])
            return shape, collision_radius

        if shape_name == "rectangle":
            width = label.width + self.BOX_HORIZONTAL_PADDING * 2
            height = label.height + self.BOX_VERTICAL_PADDING * 2
            shape = Rectangle(
                width=width,
                height=height,
                stroke_color=stroke_color,
                stroke_width=stroke_width,
                fill_color=fill_color,
                fill_opacity=fill_opacity,
            )
            collision_radius = np.linalg.norm([width / 2.0, height / 2.0])
            return shape, collision_radius

        if shape_name in {"rounded_rect", "rounded_rectangle", "pill"}:
            width = label.width + self.BOX_HORIZONTAL_PADDING * 2
            height = label.height + self.BOX_VERTICAL_PADDING * 2
            if shape_name == "pill":
                height = max(height, 0.8)
                corner_radius = height / 2.0
            else:
                corner_radius = min(width, height) * 0.22
            shape = RoundedRectangle(
                width=width,
                height=height,
                corner_radius=corner_radius,
                stroke_color=stroke_color,
                stroke_width=stroke_width,
                fill_color=fill_color,
                fill_opacity=fill_opacity,
            )
            collision_radius = np.linalg.norm([width / 2.0, height / 2.0])
            return shape, collision_radius

        adaptive_radius = max(
            self.MIN_NODE_RADIUS,
            max(label.width / 2.0 + self.NODE_INNER_PADDING, label.height / 2.0 + self.NODE_INNER_PADDING),
        )
        adaptive_radius = min(adaptive_radius, self.MAX_NODE_RADIUS)
        shape = Circle(
            radius=adaptive_radius,
            stroke_color=stroke_color,
            stroke_width=stroke_width,
            fill_color=fill_color,
            fill_opacity=fill_opacity,
        )
        label.scale_to_fit_width(min(label.width, adaptive_radius * 1.7))
        return shape, adaptive_radius

    def _build_hierarchical_tree(
        self,
        node: TreeNode,
        depth: int,
        parent_visual: NodeVisual | None,
    ) -> NodeVisual:
        node_group, node_radius = self._create_node_group(node.topic, ORIGIN, depth, node.style)
        current_visual = NodeVisual(
            node_group=node_group,
            line_from_parent=None,
            radius=node_radius,
            depth=depth,
            parent=parent_visual,
            node_id=node.node_id,
            node_type=node.node_type,
            summary_range=node.summary_range,
            present=node.present,
        )

        for child in node.children:
            child_visual = self._build_hierarchical_tree(child, depth + 1, current_visual)
            current_visual.children.append(child_visual)

        for summary in node.summaries:
            summary_visual = self._build_hierarchical_tree(summary, depth + 1, current_visual)
            current_visual.summaries.append(summary_visual)

        self._measure_hierarchical_subtree(current_visual)

        if parent_visual is None:
            self._position_hierarchical_subtree(
                current_visual,
                left_x=0.0,
                top_y=current_visual.subtree_height / 2.0,
            )
            self._position_hierarchical_summaries(current_visual)
            self._create_hierarchical_edges(current_visual)

        return current_visual

    def _measure_hierarchical_subtree(self, visual: NodeVisual) -> tuple[float, float]:
        node_width = visual.node_group.width
        node_height = visual.node_group.height

        if not visual.children:
            visual.subtree_width = node_width
            visual.subtree_height = node_height
            return visual.subtree_width, visual.subtree_height

        child_sizes = [self._measure_hierarchical_subtree(child) for child in visual.children]
        for summary in visual.summaries:
            self._measure_hierarchical_subtree(summary)
        child_heights = [height for _, height in child_sizes]
        child_widths = [width for width, _ in child_sizes]

        children_block_height = sum(child_heights) + self.VERTICAL_GAP * max(len(visual.children) - 1, 0)
        visual.subtree_height = max(node_height, children_block_height)
        visual.subtree_width = node_width + self.HORIZONTAL_GAP + max(child_widths, default=0.0)
        return visual.subtree_width, visual.subtree_height

    def _position_hierarchical_subtree(self, visual: NodeVisual, left_x: float, top_y: float) -> None:
        node_width = visual.node_group.width
        children_block_height = 0.0
        if visual.children:
            children_block_height = sum(child.subtree_height for child in visual.children)
            children_block_height += self.VERTICAL_GAP * max(len(visual.children) - 1, 0)

        if visual.children:
            children_top = top_y - (visual.subtree_height - children_block_height) / 2.0
            current_top = children_top
            child_centers: List[float] = []
            child_left_x = left_x + node_width + self.HORIZONTAL_GAP
            for child in visual.children:
                self._position_hierarchical_subtree(child, child_left_x, current_top)
                child_centers.append(float(child.node_group.get_center()[1]))
                current_top -= child.subtree_height + self.VERTICAL_GAP
            node_center_y = float(sum(child_centers) / len(child_centers))
        else:
            node_center_y = top_y - visual.subtree_height / 2.0

        node_center_x = left_x + node_width / 2.0
        visual.node_group.move_to(np.array([node_center_x, node_center_y, 0.0]))

    def _position_hierarchical_summaries(self, visual: NodeVisual) -> None:
        for child in visual.children:
            self._position_hierarchical_summaries(child)

        if visual.summaries:
            normal_children = visual.children
            placement_plan: List[tuple[float, float, NodeVisual]] = []
            fallback_left_x = float(visual.node_group.get_right()[0]) + self.HORIZONTAL_GAP
            fallback_center_y = float(visual.node_group.get_center()[1])

            for summary in visual.summaries:
                target_nodes = self._resolve_summary_target_nodes(visual, summary)
                if target_nodes:
                    target_top = max(self._subtree_top_edge(node) for node in target_nodes)
                    target_bottom = min(self._subtree_bottom_edge(node) for node in target_nodes)
                    desired_center_y = (target_top + target_bottom) / 2.0
                    summary_left_x = (
                        max(self._subtree_right_edge(node) for node in target_nodes)
                        + self.SUMMARY_HORIZONTAL_GAP
                    )
                else:
                    desired_center_y = fallback_center_y
                    summary_left_x = fallback_left_x

                placement_plan.append((desired_center_y, summary_left_x, summary))

            placement_plan.sort(key=lambda item: item[0], reverse=True)
            placed: List[tuple[float, float]] = []

            for desired_center_y, summary_left_x, summary in placement_plan:
                center_y = desired_center_y
                half_height = summary.subtree_height / 2.0

                if placed:
                    previous_center_y, previous_half_height = placed[-1]
                    min_center_y = previous_center_y - (
                        previous_half_height + half_height + self.VERTICAL_GAP * 0.5
                    )
                    center_y = min(center_y, min_center_y)

                self._position_hierarchical_subtree(
                    summary,
                    left_x=summary_left_x,
                    top_y=center_y + half_height,
                )
                placed.append((center_y, half_height))

            for summary in visual.summaries:
                self._position_hierarchical_summaries(summary)

    def _subtree_right_edge(self, root: NodeVisual) -> float:
        right = float(root.node_group.get_right()[0])
        for child in self._iter_hierarchical_descendants(root):
            right = max(right, self._subtree_right_edge(child))
        return right

    def _subtree_top_edge(self, root: NodeVisual) -> float:
        top = float(root.node_group.get_top()[1])
        for child in self._iter_hierarchical_descendants(root):
            top = max(top, self._subtree_top_edge(child))
        return top

    def _subtree_bottom_edge(self, root: NodeVisual) -> float:
        bottom = float(root.node_group.get_bottom()[1])
        for child in self._iter_hierarchical_descendants(root):
            bottom = min(bottom, self._subtree_bottom_edge(child))
        return bottom

    def _create_hierarchical_edges(self, visual: NodeVisual) -> None:
        for child in self._iter_hierarchical_descendants(visual):
            summary_line = self._make_summary_range_connector(visual, child)
            if child.node_type == "summary":
                child.line_from_parent = summary_line
            else:
                base_line = self._make_connection_line(visual, child)
                child.line_from_parent = VGroup(base_line, summary_line) if summary_line is not None else base_line
            self._create_hierarchical_edges(child)

    def _iter_hierarchical_descendants(self, visual: NodeVisual) -> List[NodeVisual]:
        return [*visual.children, *visual.summaries]

    def _resolve_summary_target_nodes(self, parent: NodeVisual, summary_node: NodeVisual) -> List[NodeVisual]:
        if summary_node.summary_range is None or not parent.children:
            return []

        start_idx, end_idx = summary_node.summary_range
        start_idx = max(0, min(start_idx, len(parent.children) - 1))
        end_idx = max(0, min(end_idx, len(parent.children) - 1))
        if end_idx < start_idx:
            start_idx, end_idx = end_idx, start_idx
        return parent.children[start_idx : end_idx + 1]

    def _make_connection_line(self, parent: NodeVisual, child: NodeVisual) -> Line:
        start = self._node_anchor_point(parent.node_group, np.array([1.0, 0.0, 0.0]))
        end = self._node_anchor_point(child.node_group, np.array([-1.0, 0.0, 0.0]))
        if self.CONNECTOR_STYLE == "straight":
            return Line(
                start=start,
                end=end,
                stroke_width=2.4,
                color=self.CONNECTOR_COLOR,
                stroke_opacity=0.72,
            )

        return self._make_orthogonal_connector(start, end)

    def _make_orthogonal_connector(self, start, end) -> VGroup:
        mid_x = start[0] + (end[0] - start[0]) * 0.42
        p1 = np.array([mid_x, start[1], 0.0])
        p2 = np.array([mid_x, end[1], 0.0])

        seg1 = Line(start=start, end=p1, stroke_width=2.4, color=self.CONNECTOR_COLOR, stroke_opacity=0.72)
        seg2 = Line(start=p1, end=p2, stroke_width=2.4, color=self.CONNECTOR_COLOR, stroke_opacity=0.72)
        seg3 = Line(start=p2, end=end, stroke_width=2.4, color=self.CONNECTOR_COLOR, stroke_opacity=0.72)
        return VGroup(seg1, seg2, seg3)

    def _node_anchor_point(self, group: VGroup, direction) -> np.ndarray:
        anchor = group.get_critical_point(direction)
        return np.array([anchor[0], anchor[1], 0.0])

    def _make_summary_range_connector(self, parent: NodeVisual, summary_node: NodeVisual) -> Mobject | None:
        if summary_node.node_type != "summary" or summary_node.summary_range is None:
            return None

        normal_children = parent.children
        if not normal_children:
            return None

        start_idx, end_idx = summary_node.summary_range
        start_idx = max(0, min(start_idx, len(normal_children) - 1))
        end_idx = max(0, min(end_idx, len(normal_children) - 1))
        if end_idx < start_idx:
            start_idx, end_idx = end_idx, start_idx

        group_nodes = normal_children[start_idx : end_idx + 1]
        if not group_nodes:
            return None

        top = max(self._subtree_top_edge(node) for node in group_nodes)
        bottom = min(self._subtree_bottom_edge(node) for node in group_nodes)
        summary_left = float(summary_node.node_group.get_left()[0])
        brace_x = summary_left - 0.22

        top_seg = Line(
            start=np.array([brace_x - 0.32, top, 0.0]),
            end=np.array([brace_x, top, 0.0]),
            stroke_width=2.0,
            color=self.SUMMARY_CONNECTOR_COLOR,
            stroke_opacity=0.75,
        )
        vertical_seg = Line(
            start=np.array([brace_x, top, 0.0]),
            end=np.array([brace_x, bottom, 0.0]),
            stroke_width=2.0,
            color=self.SUMMARY_CONNECTOR_COLOR,
            stroke_opacity=0.75,
        )
        bottom_seg = Line(
            start=np.array([brace_x - 0.32, bottom, 0.0]),
            end=np.array([brace_x, bottom, 0.0]),
            stroke_width=2.0,
            color=self.SUMMARY_CONNECTOR_COLOR,
            stroke_opacity=0.75,
        )

        return VGroup(top_seg, vertical_seg, bottom_seg)

    def _compute_child_angles(
        self,
        node_style: Dict[str, Any],
        start_angle: float,
        end_angle: float,
        children_count: int,
        node_direction: float | None,
    ) -> List[float]:
        if children_count <= 0:
            return []

        is_directional = self.LAYOUT_MODE == "directional" or node_direction is not None
        if not is_directional:
            sector = end_angle - start_angle
            angle_step = sector / children_count
            return [start_angle + (index + 0.5) * angle_step for index in range(children_count)]

        base = node_direction if node_direction is not None else 0.0
        sector_width = self._resolve_sector_width(node_style)

        if children_count == 1:
            return [base]

        offsets = np.linspace(-0.5, 0.5, children_count)
        return [base + float(offset * sector_width) for offset in offsets]

    def _resolve_node_direction(self, style: Dict[str, Any], inherited_direction: float | None) -> float | None:
        if isinstance(style, dict) and "growth_direction" in style:
            parsed = self._parse_direction(style.get("growth_direction"))
            if parsed is not None:
                return parsed
        return inherited_direction

    def _resolve_sector_width(self, style: Dict[str, Any]) -> float:
        raw = None
        if isinstance(style, dict):
            raw = style.get("sector_width")
        if raw is None:
            raw = self.DIRECTIONAL_SECTOR_DEGREES
        try:
            width_deg = float(raw)
        except (TypeError, ValueError):
            width_deg = self.DIRECTIONAL_SECTOR_DEGREES
        width_deg = max(8.0, min(width_deg, 160.0))
        return np.deg2rad(width_deg)

    def _has_sector_width(self, style: Dict[str, Any]) -> bool:
        return isinstance(style, dict) and "sector_width" in style

    def _parse_direction(self, direction_value: Any) -> float | None:
        if direction_value is None:
            return None

        if isinstance(direction_value, (int, float)):
            return np.deg2rad(float(direction_value))

        text = str(direction_value).strip().lower()
        if not text:
            return None

        mapping = {
            "right": 0,
            "east": 0,
            "r": 0,
            "\u53f3": 0,
            "up": 90,
            "north": 90,
            "u": 90,
            "\u4e0a": 90,
            "left": 180,
            "west": 180,
            "l": 180,
            "\u5de6": 180,
            "down": -90,
            "south": -90,
            "d": -90,
            "\u4e0b": -90,
            "right_up": 45,
            "up_right": 45,
            "ne": 45,
            "\u53f3\u4e0a": 45,
            "right_down": -45,
            "down_right": -45,
            "se": -45,
            "\u53f3\u4e0b": -45,
            "left_up": 135,
            "up_left": 135,
            "nw": 135,
            "\u5de6\u4e0a": 135,
            "left_down": -135,
            "down_left": -135,
            "sw": -135,
            "\u5de6\u4e0b": -135,
        }

        if text in mapping:
            return np.deg2rad(mapping[text])

        if text.endswith("deg"):
            text = text[:-3].strip()

        try:
            return np.deg2rad(float(text))
        except ValueError:
            return None

    def _color_for_depth(self, depth: int) -> tuple[str, str]:
        if depth == 0:
            return "#60A5FA", "#1D4ED8"
        if depth == 1:
            return "#34D399", "#047857"
        if depth == 2:
            return "#FBBF24", "#B45309"
        return "#C4B5FD", "#6D28D9"

    def _relax_children_layout(self, parent: NodeVisual) -> None:
        if len(parent.children) <= 1:
            self._refresh_child_edges(parent)
            return

        parent_center = parent.node_group.get_center()
        for _ in range(max(1, self.LAYOUT_RELAX_STEPS)):
            moved = False
            for i in range(len(parent.children)):
                for j in range(i + 1, len(parent.children)):
                    left = parent.children[i]
                    right = parent.children[j]
                    left_center = left.node_group.get_center()
                    right_center = right.node_group.get_center()

                    delta = right_center - left_center
                    distance = np.linalg.norm(delta[:2])
                    min_distance = (left.radius + right.radius) * self.MIN_NODE_DISTANCE_FACTOR

                    if distance >= min_distance:
                        continue

                    if distance < 1e-5:
                        base = np.array([1.0, 0.0, 0.0])
                    else:
                        base = delta / distance

                    push = (min_distance - max(distance, 1e-5)) * 0.5 * self.LAYOUT_RELAX_STRENGTH
                    left_new = left_center - base * push
                    right_new = right_center + base * push

                    left.node_group.move_to(self._clamp_child_radius(parent_center, left_new, left.radius))
                    right.node_group.move_to(self._clamp_child_radius(parent_center, right_new, right.radius))
                    moved = True

            if not moved:
                break

        self._refresh_child_edges(parent)

    def _clamp_child_radius(self, parent_center, child_center, child_radius: float):
        vector = child_center - parent_center
        distance = np.linalg.norm(vector[:2])
        if distance < 1e-5:
            vector = np.array([1.0, 0.0, 0.0])
            distance = 1.0
        direction = vector / distance
        min_distance = max(self.LEVEL_GAP * 0.72, child_radius + 0.8)
        return parent_center + direction * max(distance, min_distance)

    def _refresh_child_edges(self, parent: NodeVisual) -> None:
        parent_center = parent.node_group.get_center()

        for child in self._iter_hierarchical_descendants(parent):
            if child.line_from_parent is None:
                continue
            if child.node_type == "summary":
                child.line_from_parent = self._make_summary_range_connector(parent, child)
                continue
            child_center = child.node_group.get_center()
            direction = child_center - parent_center
            child.line_from_parent.put_start_and_end_on(
                self._node_anchor_point(parent.node_group, direction),
                self._node_anchor_point(child.node_group, -direction),
            )

    def _fit_layout_to_frame(self, root: NodeVisual) -> None:
        bundle_items = self._collect_render_mobjects(root)
        bundle_items.extend([item.line for item in self._relation_visuals])
        bundle_items.extend([item.label for item in self._relation_visuals if item.label is not None])
        bundle = VGroup(*bundle_items)
        if bundle.width < 1e-6 or bundle.height < 1e-6:
            return

        target_width = config.frame_width - 2 * self.FRAME_PADDING
        target_height = config.frame_height - 2 * self.FRAME_PADDING
        scale = min(target_width / bundle.width, target_height / bundle.height, 1.0)
        min_fit_scale = max(0.0, min(1.0, float(self.MIN_FIT_SCALE)))
        if min_fit_scale > 0:
            scale = max(scale, min_fit_scale)

        if scale < 1.0:
            bundle.scale(scale)
        if self.LAYOUT_MODE == "hierarchical":
            left_target = -config.frame_width / 2.0 + self.FRAME_PADDING
            shift_x = left_target - float(bundle.get_left()[0])
            shift_y = -float(bundle.get_center()[1])
            bundle.shift(np.array([shift_x, shift_y, 0.0]))
        else:
            bundle.move_to(ORIGIN)

    def _relax_global_layout(self, root: NodeVisual) -> None:
        nodes = [node for node in self._collect_visual_nodes(root) if node.parent is not None]
        if len(nodes) <= 1:
            return

        for _ in range(max(1, self.GLOBAL_RELAX_STEPS)):
            moved = False
            for i in range(len(nodes)):
                for j in range(i + 1, len(nodes)):
                    left = nodes[i]
                    right = nodes[j]

                    if self._has_ancestor_relation(left, right):
                        continue

                    left_center = left.node_group.get_center()
                    right_center = right.node_group.get_center()
                    delta = right_center - left_center
                    distance = np.linalg.norm(delta[:2])
                    min_distance = (left.radius + right.radius) * (self.MIN_NODE_DISTANCE_FACTOR + 0.08)

                    if distance >= min_distance:
                        continue

                    if distance < 1e-5:
                        base = np.array([1.0, 0.0, 0.0])
                    else:
                        base = delta / distance

                    push = (min_distance - max(distance, 1e-5)) * 0.5 * self.GLOBAL_RELAX_STRENGTH
                    self._shift_subtree_with_parent_clamp(left, -base * push)
                    self._shift_subtree_with_parent_clamp(right, base * push)
                    moved = True

            if not moved:
                break

        self._refresh_all_edges(root)

    def _collect_visual_nodes(self, root: NodeVisual) -> List[NodeVisual]:
        result: List[NodeVisual] = [root]
        for child in self._iter_hierarchical_descendants(root):
            result.extend(self._collect_visual_nodes(child))
        return result

    def _has_ancestor_relation(self, first: NodeVisual, second: NodeVisual) -> bool:
        return self._is_ancestor(first, second) or self._is_ancestor(second, first)

    def _is_ancestor(self, candidate_ancestor: NodeVisual, node: NodeVisual) -> bool:
        current = node.parent
        while current is not None:
            if current is candidate_ancestor:
                return True
            current = current.parent
        return False

    def _shift_subtree_with_parent_clamp(self, root: NodeVisual, delta) -> None:
        if root.parent is None:
            return

        old_center = root.node_group.get_center()
        target_center = old_center + delta
        clamped_center = self._clamp_child_radius(
            root.parent.node_group.get_center(),
            target_center,
            root.radius,
        )
        actual_delta = clamped_center - old_center
        self._shift_subtree(root, actual_delta)

    def _shift_subtree(self, root: NodeVisual, delta) -> None:
        root.node_group.shift(delta)
        for child in self._iter_hierarchical_descendants(root):
            self._shift_subtree(child, delta)

    def _refresh_all_edges(self, root: NodeVisual) -> None:
        self._refresh_child_edges(root)
        for child in self._iter_hierarchical_descendants(root):
            self._refresh_all_edges(child)

    def _collect_render_mobjects(self, visual: NodeVisual) -> List:
        items: List = [visual.node_group]
        if visual.line_from_parent is not None:
            items.append(visual.line_from_parent)
        for child in self._iter_hierarchical_descendants(visual):
            items.extend(self._collect_render_mobjects(child))
        return items

    def _collect_focus_branch_mobjects(self, branch: NodeVisual) -> List[Mobject]:
        # In branch-first dual mode, the root->branch connector should stay hidden
        # until the global root reveal stage.
        items: List[Mobject] = [branch.node_group]
        for child in self._iter_hierarchical_descendants(branch):
            items.extend(self._collect_render_mobjects(child))
        return items

    def _iter_leaf_mobjects(self, mobject: Mobject) -> List[Mobject]:
        if not getattr(mobject, "submobjects", None):
            return [mobject]

        leaves: List[Mobject] = []
        for sub in mobject.submobjects:
            leaves.extend(self._iter_leaf_mobjects(sub))
        return leaves

    def _remember_leaf_style(self, mobject: Mobject) -> Dict[str, float]:
        cached = getattr(mobject, "_mindmap_base_style", None)
        if isinstance(cached, dict):
            return cached

        style: Dict[str, float] = {}
        if hasattr(mobject, "get_fill_opacity"):
            try:
                style["fill_opacity"] = float(mobject.get_fill_opacity())
            except Exception:
                pass
        if hasattr(mobject, "get_stroke_opacity"):
            try:
                style["stroke_opacity"] = float(mobject.get_stroke_opacity())
            except Exception:
                pass
        if hasattr(mobject, "get_opacity"):
            try:
                style["opacity"] = float(mobject.get_opacity())
            except Exception:
                pass

        setattr(mobject, "_mindmap_base_style", style)
        return style

    def _set_mobject_alpha_preserving_style(self, mobject: Mobject, alpha: float) -> None:
        clamped = max(0.0, min(1.0, float(alpha)))
        for leaf in self._iter_leaf_mobjects(mobject):
            style = self._remember_leaf_style(leaf)
            fill_opacity = style.get("fill_opacity")
            stroke_opacity = style.get("stroke_opacity")
            opacity = style.get("opacity")

            if fill_opacity is not None and hasattr(leaf, "set_fill"):
                leaf.set_fill(opacity=fill_opacity * clamped)
            if stroke_opacity is not None and hasattr(leaf, "set_stroke"):
                leaf.set_stroke(opacity=stroke_opacity * clamped)
            if fill_opacity is None and stroke_opacity is None and opacity is not None and hasattr(leaf, "set_opacity"):
                leaf.set_opacity(opacity * clamped)

    def _clear_mobject_style_cache(self, mobject: Mobject) -> None:
        for leaf in self._iter_leaf_mobjects(mobject):
            if hasattr(leaf, "_mindmap_base_style"):
                delattr(leaf, "_mindmap_base_style")

    def _set_node_group_alpha(self, node_group: VGroup, shape_alpha: float, text_alpha: float) -> None:
        for sub in getattr(node_group, "submobjects", []):
            if isinstance(sub, Text):
                self._set_mobject_alpha_preserving_style(sub, text_alpha)
            else:
                self._set_mobject_alpha_preserving_style(sub, shape_alpha)

    def _mobject_has_visible_fill(self, mobject: Mobject) -> bool:
        for leaf in self._iter_leaf_mobjects(mobject):
            style = self._remember_leaf_style(leaf)
            if style.get("fill_opacity", 0.0) > 0.05:
                return True
        return False

    def _node_is_in_branch(self, node: NodeVisual, branch: NodeVisual | None) -> bool:
        if branch is None:
            return False
        return node is branch or node.branch_root is branch

    def _dim_overview_layer_for_focus(self, dim_opacity: float, active_branch: NodeVisual | None = None) -> None:
        root = getattr(self, "_visual_root", None)
        if root is None:
            return

        base_alpha = max(0.0, min(1.0, float(dim_opacity)))
        branch_shape_alpha = min(1.0, base_alpha * 0.42)
        branch_text_alpha = min(1.0, base_alpha * 0.16)
        deep_shape_alpha = min(1.0, base_alpha * 0.1)
        deep_text_alpha = 0.0
        branch_line_alpha = min(1.0, base_alpha * 0.18)
        relation_line_alpha = min(1.0, base_alpha * 0.12)

        for node in self._collect_visual_nodes(root):
            if not self._is_displayed_node(node):
                continue

            if self._node_is_in_branch(node, active_branch):
                continue

            if node.depth <= 1:
                self._set_node_group_alpha(node.node_group, branch_shape_alpha, branch_text_alpha)
            else:
                self._set_node_group_alpha(node.node_group, deep_shape_alpha, deep_text_alpha)

            if (
                node.line_from_parent is not None
                and node.parent is not None
                and self._is_displayed_node(node.parent)
                and not self._node_is_in_branch(node.parent, active_branch)
            ):
                self._set_mobject_alpha_preserving_style(node.line_from_parent, branch_line_alpha)

        for relation in self._relation_visuals:
            if not relation.shown:
                continue
            if self._node_is_in_branch(relation.source_node, active_branch) or self._node_is_in_branch(relation.target_node, active_branch):
                continue
            self._set_mobject_alpha_preserving_style(relation.line, relation_line_alpha)
            if relation.label is not None:
                self._set_mobject_alpha_preserving_style(relation.label, 0.0)

        committed_alpha = min(1.0, max(0.0, base_alpha * 0.22))
        for committed_branch, committed_group in self._committed_overview_groups:
            if committed_branch is active_branch:
                continue
            self._set_mobject_alpha_preserving_style(committed_group, committed_alpha)

    def _animate_tree(self, visual: NodeVisual, depth: int) -> None:
        if depth != 0:
            return

        if self.PRESENTATION_MODE == "branch_first_root_last":
            self._animate_tree_branch_first_root_last(visual)
            return

        self._animate_tree_root_first(visual)

    def _animate_tree_root_first(self, visual: NodeVisual) -> None:
        self.play(FadeIn(visual.node_group, shift=DOWN * 0.08), run_time=self._scaled_time(0.5))
        self._mark_node_displayed(visual)
        if self.ROOT_TO_FIRST_BRANCH_DELAY > 0:
            self.wait(self._scaled_time(self.ROOT_TO_FIRST_BRANCH_DELAY))

        branches = list(self._iter_hierarchical_descendants(visual))
        if not branches:
            return

        previous_branch: NodeVisual | None = None
        for branch in branches:
            if previous_branch is not None:
                self._return_camera_overview()
                if self.BRANCH_SWITCH_DELAY > 0:
                    self.wait(self._scaled_time(self.BRANCH_SWITCH_DELAY))

            self._animate_edge_and_node(visual, branch)
            self._mark_node_displayed(branch)
            self._reveal_relations_for_node(branch, branch)
            self._focus_camera_on_branch(branch)
            self._animate_subtree_nodes(branch, branch_root=branch)
            self._mark_node_completed(branch)
            self._flush_branch_relations(branch)
            previous_branch = branch

        self._return_camera_overview()

    def _animate_tree_branch_first_root_last(self, root: NodeVisual) -> None:
        if self.CAMERA_MODE == "dual_layer_center":
            self._animate_tree_branch_first_root_last_dual(root)
            return

        branches = list(self._iter_hierarchical_descendants(root))
        if not branches:
            self.play(FadeIn(root.node_group, shift=DOWN * 0.08), run_time=self._scaled_time(0.5))
            self._mark_node_displayed(root)
            return

        previous_branch: NodeVisual | None = None
        for branch in branches:
            if previous_branch is not None:
                self._return_camera_overview()
                if self.BRANCH_SWITCH_DELAY > 0:
                    self.wait(self._scaled_time(self.BRANCH_SWITCH_DELAY))

            self._animate_node_only(branch)
            self._mark_node_displayed(branch)
            self._focus_camera_on_branch(branch)
            self._reveal_relations_for_node(branch, branch)
            self._animate_subtree_nodes(branch, branch_root=branch)
            self._mark_node_completed(branch)
            self._flush_branch_relations(branch)
            previous_branch = branch

        self._return_camera_overview()
        if self.ROOT_REVEAL_DELAY > 0:
            self.wait(self._scaled_time(self.ROOT_REVEAL_DELAY))

        self.play(FadeIn(root.node_group, shift=DOWN * 0.08), run_time=self._scaled_time(0.45))
        self._mark_node_displayed(root)

        root_lines = [
            branch.line_from_parent
            for branch in branches
            if branch.line_from_parent is not None
        ]
        if root_lines:
            self.play(
                *[Create(line) for line in root_lines],
                run_time=self._scaled_time(min(1.0, 0.22 + len(root_lines) * 0.1)),
                rate_func=smooth,
            )
        self._reveal_relations_for_node(root, None)

    def _animate_tree_branch_first_root_last_dual(self, root: NodeVisual) -> None:
        branches = list(self._iter_hierarchical_descendants(root))
        if not branches:
            self.play(FadeIn(root.node_group, shift=DOWN * 0.08), run_time=self._scaled_time(0.5))
            self._mark_node_displayed(root)
            self._mark_node_completed(root)
            return

        for index, branch in enumerate(branches):
            if index > 0 and self.BRANCH_SWITCH_DELAY > 0:
                self.wait(self._scaled_time(self.BRANCH_SWITCH_DELAY))

            focus_payload = self._play_branch_in_focus_layer(branch)
            self._commit_branch_to_overview(branch, focus_payload)
            self._mark_node_completed(branch)
            self._flush_branch_relations(branch)

        if self.ROOT_REVEAL_DELAY > 0:
            self.wait(self._scaled_time(self.ROOT_REVEAL_DELAY))

        self.play(FadeIn(root.node_group, shift=DOWN * 0.08), run_time=self._scaled_time(0.45))
        self._mark_node_displayed(root)
        self._mark_node_completed(root)

        root_lines = [
            branch.line_from_parent
            for branch in branches
            if branch.line_from_parent is not None
        ]
        if root_lines:
            self.play(
                *[Create(line) for line in root_lines],
                run_time=self._scaled_time(min(1.0, 0.22 + len(root_lines) * 0.1)),
                rate_func=smooth,
            )
        self._reveal_relations_for_node(root, None)

    def _animate_node_only(self, node: NodeVisual) -> None:
        self.play(FadeIn(node.node_group), run_time=self._scaled_time(0.34), rate_func=smooth)

    def _clone_branch_for_focus(self, node: NodeVisual, parent_clone: NodeVisual | None = None) -> NodeVisual:
        cloned_group = node.node_group.copy()
        cloned_line = None
        if node.line_from_parent is not None and parent_clone is not None:
            cloned_line = node.line_from_parent.copy()

        clone_visual = NodeVisual(
            node_group=cloned_group,
            line_from_parent=cloned_line,
            radius=node.radius,
            depth=node.depth,
            parent=parent_clone,
            node_id=node.node_id,
            node_type=node.node_type,
            summary_range=node.summary_range,
            branch_root=node.branch_root,
        )

        for child in node.children:
            clone_child = self._clone_branch_for_focus(child, clone_visual)
            clone_visual.children.append(clone_child)
        for summary in node.summaries:
            clone_summary = self._clone_branch_for_focus(summary, clone_visual)
            clone_visual.summaries.append(clone_summary)
        return clone_visual

    def _apply_focus_readability_styles(self, root: NodeVisual) -> None:
        for node in self._collect_visual_nodes(root):
            if not node.node_group.submobjects:
                continue

            shape = node.node_group.submobjects[0]
            has_visible_fill = self._mobject_has_visible_fill(shape)

            if has_visible_fill:
                fill_limit = 0.78 if node.depth <= 1 else 0.58
                stroke_boost = 0.94 if node.depth <= 1 else 0.88
                for leaf in self._iter_leaf_mobjects(shape):
                    if hasattr(leaf, "get_fill_opacity") and hasattr(leaf, "set_fill"):
                        try:
                            current_fill = float(leaf.get_fill_opacity())
                            leaf.set_fill(opacity=min(current_fill, fill_limit))
                        except Exception:
                            pass
                    if hasattr(leaf, "get_stroke_opacity") and hasattr(leaf, "set_stroke"):
                        try:
                            current_stroke = float(leaf.get_stroke_opacity())
                            leaf.set_stroke(opacity=max(current_stroke, stroke_boost))
                        except Exception:
                            pass

            if not self.FOCUS_CHILD_TEXT_COLOR or node.depth < 2 or not has_visible_fill:
                continue
            for sub in node.node_group.submobjects:
                if isinstance(sub, Text):
                    sub.set_color(self.FOCUS_CHILD_TEXT_COLOR)

    def _animate_edge_and_node_visual(self, parent: NodeVisual, child: NodeVisual) -> None:
        line = child.line_from_parent
        node_group = child.node_group
        # In focus layer we enforce strict sequential reveal: line first, then node.
        if line is not None:
            self._set_mobject_alpha_preserving_style(line, 1.0)
            self.play(Create(line), run_time=self._scaled_time(0.36), rate_func=smooth)

        self._set_mobject_alpha_preserving_style(node_group, 1.0)
        self.play(FadeIn(node_group, shift=DOWN * 0.05), run_time=self._scaled_time(0.32), rate_func=smooth)

    def _animate_subtree_nodes_focus(
        self,
        branch_root: NodeVisual,
        current_node: NodeVisual,
        focus_node_index: Dict[str, NodeVisual],
        played_focus_relations: set[tuple[str, str, str]],
        focus_group: VGroup,
    ) -> None:
        for child in self._iter_hierarchical_descendants(current_node):
            self._animate_edge_and_node_visual(current_node, child)
            self._mark_node_displayed(child)
            self._animate_subtree_nodes_focus(
                branch_root,
                child,
                focus_node_index,
                played_focus_relations,
                focus_group,
            )
            self._mark_node_completed(child)

            for relation in self._relation_visuals:
                if relation.shown:
                    continue
                if not self._is_same_branch_relation(relation, branch_root):
                    continue
                if relation.source_node is not child and relation.target_node is not child:
                    continue
                key = self._relation_key(relation)
                if key in played_focus_relations:
                    continue
                if not self._is_relation_ready(relation):
                    continue
                self._play_focus_relation_for_branch(relation, focus_node_index, focus_group)
                played_focus_relations.add(key)

    def _play_branch_in_focus_layer(self, branch: NodeVisual) -> tuple[VGroup, VGroup | None] | None:
        focus_root = branch
        focus_node_index: Dict[str, NodeVisual] = {}
        for item in self._collect_visual_nodes(focus_root):
            if item.node_id:
                focus_node_index[item.node_id] = item
        played_focus_relations: set[tuple[str, str, str]] = set()

        focus_items = self._collect_focus_branch_mobjects(focus_root)
        focus_group = VGroup(*focus_items)
        if focus_group.width < 1e-6 or focus_group.height < 1e-6:
            return None
        focus_group.save_state()
        self._apply_focus_readability_styles(focus_root)
        self._clear_mobject_style_cache(focus_group)

        self._set_overview_layer_zindex()
        overview_items = self._collect_displayed_overview_mobjects()
        overview_group = VGroup(*overview_items) if overview_items else None

        padding = max(0.05, float(self.CAMERA_FOCUS_PADDING))
        target_width = max(0.4, config.frame_width - 2.0 * padding)
        target_height = max(0.4, config.frame_height - 2.0 * padding)
        scale = min(target_width / max(focus_group.width, 1e-6), target_height / max(focus_group.height, 1e-6))
        max_focus_scale = max(0.2, float(self.CAMERA_MAX_FOCUS_SCALE))
        scale = max(0.2, min(scale, max_focus_scale))

        for item in focus_items:
            item.set_z_index(int(self.FOCUS_LAYER_Z_INDEX))

        # Hide all non-root focus items at start; they will be revealed step by step.
        hidden_focus_items = [item for item in focus_items if item is not focus_root.node_group]
        for item in hidden_focus_items:
            self._set_mobject_alpha_preserving_style(item, 0.0)

        # Show focus root first so the layer transition is visually obvious.
        self._set_mobject_alpha_preserving_style(focus_root.node_group, 1.0)
        if overview_group is not None:
            overview_group.save_state()
            dim_opacity = max(0.03, min(1.0, float(self.OVERVIEW_DIM_OPACITY)))
            self._dim_overview_layer_for_focus(dim_opacity, active_branch=branch)

        self.add(focus_group)
        self.play(
            focus_group.animate.scale(scale).move_to(ORIGIN),
            run_time=self._scaled_time(max(0.05, self.CAMERA_FOCUS_RUN_TIME)),
            rate_func=smooth,
        )
        self._mark_node_displayed(branch)
        self._animate_subtree_nodes_focus(
            branch,
            focus_root,
            focus_node_index,
            played_focus_relations,
            focus_group,
        )
        return (focus_group, overview_group)

    def _commit_branch_to_overview(
        self,
        branch: NodeVisual,
        focus_payload: tuple[VGroup, VGroup | None] | None = None,
    ) -> None:
        if focus_payload is None:
            # Fallback compatibility path.
            nodes = self._collect_visual_nodes(branch)
            lines_to_create: List[Mobject] = []
            nodes_to_show: List[Mobject] = []

            for node in nodes:
                nodes_to_show.append(node.node_group)
                if (
                    node.line_from_parent is not None
                    and node.parent is not None
                    and self._is_displayed_node(node.parent)
                ):
                    lines_to_create.append(node.line_from_parent)

            if lines_to_create:
                self.play(
                    *[Create(line) for line in lines_to_create],
                    run_time=self._scaled_time(min(0.7, 0.2 + len(lines_to_create) * 0.06)),
                    rate_func=smooth,
                )
            if nodes_to_show:
                self.play(
                    *[FadeIn(node) for node in nodes_to_show],
                    run_time=self._scaled_time(min(0.55, 0.18 + len(nodes_to_show) * 0.03)),
                    rate_func=smooth,
                )
            self._set_overview_layer_zindex()
            return

        focus_group, overview_group = focus_payload
        animations: List = [Restore(focus_group)]
        if overview_group is not None:
            animations.append(Restore(overview_group))
        self.play(
            *animations,
            run_time=self._scaled_time(max(0.05, self.CAMERA_RETURN_RUN_TIME)),
            rate_func=smooth,
        )
        self._committed_overview_groups.append((branch, focus_group))
        self._clear_mobject_style_cache(focus_group)
        self._set_overview_layer_zindex()

    def _animate_subtree_nodes(self, visual: NodeVisual, branch_root: NodeVisual) -> None:
        for child in self._iter_hierarchical_descendants(visual):
            self._animate_edge_and_node(visual, child)
            self._mark_node_displayed(child)
            self._reveal_relations_for_node(child, branch_root)
            self._animate_subtree_nodes(child, branch_root)
            self._mark_node_completed(child)
            self._reveal_relations_for_node(child, branch_root)

    def _branch_subtree_group(self, branch_root: NodeVisual) -> VGroup:
        return VGroup(*self._collect_render_mobjects(branch_root))

    def _branch_displayed_group(self, branch_root: NodeVisual) -> VGroup:
        items: List[Mobject] = []
        for node in self._collect_visual_nodes(branch_root):
            if self._is_displayed_node(node):
                items.append(node.node_group)
                if (
                    node.line_from_parent is not None
                    and node.parent is not None
                    and self._is_displayed_node(node.parent)
                ):
                    items.append(node.line_from_parent)
        return VGroup(*items) if items else VGroup()

    def _collect_displayed_overview_mobjects(self) -> List[Mobject]:
        root = getattr(self, "_visual_root", None)
        items: List[Mobject] = []
        if root is not None:
            for node in self._collect_visual_nodes(root):
                if not self._is_displayed_node(node):
                    continue
                items.append(node.node_group)
                if (
                    node.line_from_parent is not None
                    and node.parent is not None
                    and self._is_displayed_node(node.parent)
                ):
                    items.append(node.line_from_parent)

            for relation in self._relation_visuals:
                if not relation.shown:
                    continue
                items.append(relation.line)
                if relation.label is not None:
                    items.append(relation.label)

        items.extend(group for _, group in self._committed_overview_groups)

        unique: dict[int, Mobject] = {}
        for item in items:
            unique[id(item)] = item
        return list(unique.values())

    def _set_overview_layer_zindex(self) -> None:
        if self.CAMERA_MODE != "dual_layer_center":
            return
        for item in self._collect_displayed_overview_mobjects():
            item.set_z_index(int(self.OVERVIEW_LAYER_Z_INDEX))

    def _apply_active_focus_transform_to_items(self, items: List[Mobject]) -> None:
        if self.CAMERA_MODE != "branch_layer_center":
            return
        if self._active_focus_group is None or self._active_focus_branch is None:
            return

        for item in items:
            if item is None:
                continue
            item.save_state()
            item.scale(self._active_focus_scale, about_point=self._active_focus_center)
            item.shift(-self._active_focus_center)
            self._active_focus_group.add(item)

    def _refit_active_focus_group(self) -> None:
        if self.CAMERA_MODE != "branch_layer_center":
            return
        if self._active_focus_group is None or self._active_focus_branch is None:
            return

        displayed_group = self._branch_displayed_group(self._active_focus_branch)
        if displayed_group.width < 1e-6 or displayed_group.height < 1e-6:
            return

        padding = max(0.05, float(self.CAMERA_FOCUS_PADDING))
        target_width = max(0.4, config.frame_width - 2.0 * padding)
        target_height = max(0.4, config.frame_height - 2.0 * padding)

        overflow_w = displayed_group.width / target_width
        overflow_h = displayed_group.height / target_height
        overflow = max(overflow_w, overflow_h)
        if overflow <= 1.0:
            return

        # Shrink only when overflow happens to avoid visible pumping.
        adjust = max(0.2, min(1.0 / overflow * 0.98, 1.0))
        if adjust >= 0.999:
            return

        self.play(
            self._active_focus_group.animate.scale(adjust).move_to(ORIGIN),
            run_time=self._scaled_time(0.12),
            rate_func=smooth,
        )
        self._active_focus_scale *= adjust

    def _focus_camera_on_branch(self, branch: NodeVisual) -> None:
        focus_group = self._branch_displayed_group(branch)
        if focus_group.width < 1e-6 or focus_group.height < 1e-6:
            return

        if self.CAMERA_MODE == "branch_layer_center":
            padding = max(0.05, float(self.CAMERA_FOCUS_PADDING))
            displayed_group = self._branch_displayed_group(branch)
            if displayed_group.width < 1e-6 or displayed_group.height < 1e-6:
                return

            target_width = max(0.4, config.frame_width - 2.0 * padding)
            target_height = max(0.4, config.frame_height - 2.0 * padding)
            scale = min(target_width / max(displayed_group.width, 1e-6), target_height / max(displayed_group.height, 1e-6))
            max_focus_scale = max(0.2, float(self.CAMERA_MAX_FOCUS_SCALE))
            scale = max(0.2, min(scale, max_focus_scale))

            self._active_focus_group = displayed_group
            self._active_focus_group.save_state()
            self._active_focus_branch = branch
            self._active_focus_scale = scale
            self._active_focus_center = np.array(displayed_group.get_center())
            self.play(
                self._active_focus_group.animate.scale(scale).move_to(ORIGIN),
                run_time=self._scaled_time(max(0.05, self.CAMERA_FOCUS_RUN_TIME)),
                rate_func=smooth,
            )
            return

        if self.CAMERA_MODE != "branch_focus":
            return

        padding = max(0.05, float(self.CAMERA_FOCUS_PADDING))
        fixed_center = np.array(getattr(self, "_overview_camera_center", ORIGIN))
        aspect = config.frame_width / max(1e-6, config.frame_height)

        # Keep camera center fixed and only zoom to avoid lateral jitter.
        left = float(focus_group.get_left()[0])
        right = float(focus_group.get_right()[0])
        top = float(focus_group.get_top()[1])
        bottom = float(focus_group.get_bottom()[1])

        half_width = max(abs(left - fixed_center[0]), abs(right - fixed_center[0])) + padding
        half_height = max(abs(top - fixed_center[1]), abs(bottom - fixed_center[1])) + padding

        frame_width = max(2.0 * half_width, 2.0 * half_height * aspect, 0.4)
        self.play(
            self.camera.frame.animate.move_to(fixed_center).set(width=frame_width),
            run_time=self._scaled_time(max(0.05, self.CAMERA_FOCUS_RUN_TIME)),
            rate_func=smooth,
        )

    def _return_camera_overview(self) -> None:
        if self.CAMERA_MODE == "branch_layer_center":
            if self._active_focus_group is None:
                return
            self.play(
                Restore(self._active_focus_group),
                run_time=self._scaled_time(max(0.05, self.CAMERA_RETURN_RUN_TIME)),
                rate_func=smooth,
            )
            self._active_focus_group = None
            self._active_focus_branch = None
            self._active_focus_scale = 1.0
            self._active_focus_center = np.array(ORIGIN)
            return

        if self.CAMERA_MODE != "branch_focus":
            return

        if not hasattr(self, "_overview_camera_width"):
            return

        self.play(
            self.camera.frame.animate.move_to(self._overview_camera_center).set(width=self._overview_camera_width),
            run_time=self._scaled_time(max(0.05, self.CAMERA_RETURN_RUN_TIME)),
            rate_func=smooth,
        )

    def _animate_edge_and_node(self, parent: NodeVisual, child: NodeVisual) -> None:
        line = child.line_from_parent
        node_group = child.node_group

        if line is None:
            return

        if (
            self.CAMERA_MODE == "branch_layer_center"
            and self._active_focus_branch is not None
            and child.branch_root is self._active_focus_branch
        ):
            self._apply_active_focus_transform_to_items([line, node_group])

        style = self.GROWTH_STYLE
        if style == "grow_from_parent":
            parent_center = parent.node_group.get_center()
            self.play(Create(line), run_time=self._scaled_time(0.45), rate_func=smooth)
            self.play(
                FadeIn(node_group, target_position=parent_center),
                run_time=self._scaled_time(0.45),
                rate_func=smooth,
            )
        elif style == "cascade":
            self.play(
                LaggedStart(
                    Create(line),
                    FadeIn(node_group),
                    lag_ratio=0.45,
                ),
                run_time=self._scaled_time(0.75),
                rate_func=smooth,
            )
        else:
            self.play(Create(line), run_time=self._scaled_time(0.4), rate_func=smooth)
            self.play(FadeIn(node_group), run_time=self._scaled_time(0.35), rate_func=smooth)

        if (
            self.CAMERA_MODE == "branch_layer_center"
            and self._active_focus_branch is not None
            and child.branch_root is self._active_focus_branch
        ):
            self._refit_active_focus_group()

    def _configure_timing(self, root: NodeVisual) -> None:
        speed = max(0.1, self.SPEED_FACTOR)
        target = max(0.0, self.TARGET_DURATION)

        if target > 0:
            estimated = self._estimate_base_duration(root)
            speed = max(0.1, min(estimated / target, 20.0))

        self._effective_speed_factor = speed

    def _scaled_time(self, base: float) -> float:
        speed = getattr(self, "_effective_speed_factor", max(0.1, self.SPEED_FACTOR))
        return max(0.05, float(base) / max(0.1, speed))

    def _estimate_base_duration(self, root: NodeVisual) -> float:
        nodes = self._collect_visual_nodes(root)
        edge_count = sum(1 for node in nodes if node.line_from_parent is not None)

        if self.GROWTH_STYLE == "grow_from_parent":
            per_edge = 0.9
        elif self.GROWTH_STYLE == "cascade":
            per_edge = 0.75
        else:
            per_edge = 0.75

        duration = 0.5 + edge_count * per_edge
        relation_count = len(self._relation_visuals)
        if relation_count:
            duration += relation_count * 0.5
        duration += self.FINAL_WAIT
        return duration


def _slugify_filename(name: str) -> str:
    fixed = _repair_text(str(name)).replace("\n", " ").strip()
    cleaned = re.sub(r"[^\w\-\u4e00-\u9fff]+", "_", fixed, flags=re.UNICODE)
    cleaned = cleaned.strip("_")
    return cleaned or "mindmap"


def _looks_like_mojibake(text: str) -> bool:
    if not text:
        return False
    if "\ufffd" in text:
        return True
    latin_like = sum(1 for ch in text if 0x00C0 <= ord(ch) <= 0x00FF)
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    return latin_like >= 2 and cjk == 0


def _looks_like_cjk_mojibake(text: str) -> bool:
    if not text:
        return False

    suspicious = {
        "\u934f", "\u51a7", "\u9352", "\u9353", "\u9354", "\u5357", "\u9359", "\u935a",
        "\u935b", "\u935c", "\u935d", "\u935e", "\u935f", "\u9363", "\u93c2", "\u93c3",
        "\u93c4", "\u93c9", "\u93cb", "\u93cd", "\u6669", "\u701b", "\u7035", "\u7039",
        "\u7481", "\u7487", "\u74a7", "\u74ba", "\u6769", "\u56e5", "\u6d60", "\u951b", "\u951f",
    }
    cjk_chars = [ch for ch in text if "\u4e00" <= ch <= "\u9fff"]
    if len(cjk_chars) < 4:
        return False

    hits = sum(1 for ch in cjk_chars if ch in suspicious)
    if hits >= 2 and hits / max(1, len(cjk_chars)) >= 0.2:
        return True

    common_chars = set(
        "\u7684\u4e00\u662f\u4e86\u4e0d\u5728\u4eba\u6709\u6211\u4ed6\u8fd9\u4e2d\u5927\u6765\u4e0a\u4e2a\u56fd\u5230\u8bf4\u4eec\u4e3a\u5b50\u548c\u4f60"
        "\u5730\u51fa\u9053\u4e5f\u65f6\u5e74\u5f97\u5c31\u90a3\u8981\u4e0b\u4ee5\u751f\u4f1a\u81ea\u7740\u53bb\u4e4b\u8fc7\u5bb6\u5b66\u5bf9\u53ef\u5979"
        "\u91cc\u540e\u5c0f\u4e48\u5fc3\u591a\u5929\u800c\u80fd\u597d\u90fd\u7136\u6ca1\u65e5\u4e8e\u8d77\u8fd8\u53d1\u6210\u4e8b\u53ea\u4f5c\u5f53\u60f3\u770b\u6587"
        "\u65e0\u5f00\u624b\u5341\u7528\u4e3b\u884c\u65b9\u53c8\u5982\u524d\u6240\u672c\u89c1\u7ecf\u5934\u9762\u516c\u540c\u4e09"
    )
    common_hits = sum(1 for ch in cjk_chars if ch in common_chars)
    return common_hits == 0
def _score_text_quality(text: str) -> int:
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    replacement = text.count("\ufffd")
    latin_like = sum(1 for ch in text if 0x00C0 <= ord(ch) <= 0x00FF)
    suspicious = {
        "\u934f", "\u51a7", "\u9352", "\u9353", "\u9354", "\u5357", "\u9359", "\u935a",
        "\u935b", "\u935c", "\u935d", "\u935e", "\u935f", "\u9363", "\u93c2", "\u93c3",
        "\u93c4", "\u93c9", "\u93cb", "\u93cd", "\u93c2", "\u6669", "\u93cb", "\u701b",
        "\u7035", "\u7039", "\u7481", "\u7487", "\u74a7", "\u74ba", "\u6769", "\u9352",
        "\u56e5", "\u6d60", "\u951b", "\u951f",
    }
    suspicious_hits = sum(1 for ch in text if ch in suspicious)
    common_chars = (
        "\u7684\u4e00\u662f\u4e86\u4e0d\u5728\u4eba\u6709\u6211\u4ed6\u8fd9\u4e2d\u5927\u6765\u4e0a\u4e2a\u56fd\u5230\u8bf4\u4eec\u4e3a\u5b50\u548c\u4f60"
        "\u5730\u51fa\u9053\u4e5f\u65f6\u5e74\u5f97\u5c31\u90a3\u8981\u4e0b\u4ee5\u751f\u4f1a\u81ea\u7740\u53bb\u4e4b\u8fc7\u5bb6\u5b66\u5bf9\u53ef\u5979"
        "\u91cc\u540e\u5c0f\u4e48\u5fc3\u591a\u5929\u800c\u80fd\u597d\u90fd\u7136\u6ca1\u65e5\u4e8e\u8d77\u8fd8\u53d1\u6210\u4e8b\u53ea\u4f5c\u5f53\u60f3\u770b\u6587"
        "\u65e0\u5f00\u624b\u5341\u7528\u4e3b\u884c\u65b9\u53c8\u5982\u524d\u6240\u672c\u89c1\u7ecf\u5934\u9762\u516c\u540c\u4e09\u5df2\u8001\u4ece\u52a8\u4e24\u957f\u77e5"
        "\u6c11\u6837\u7406\u5c06"
    )
    common_hits = sum(1 for ch in text if ch in common_chars)
    return cjk * 4 + common_hits * 3 - replacement * 5 - latin_like - suspicious_hits * 3


def _repair_text(text: str) -> str:
    if not isinstance(text, str):
        return str(text)
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    candidates = [normalized]
    should_try_latin_repair = _looks_like_mojibake(normalized)
    should_try_cjk_repair = _looks_like_cjk_mojibake(normalized)
    base_score = _score_text_quality(normalized)

    if should_try_latin_repair:
        latin_candidates = [normalized]
        utf8_candidate: str | None = None
        try:
            raw_bytes = normalized.encode("latin1")
            for encoding in ("utf-8", "gb18030", "gbk"):
                try:
                    decoded = raw_bytes.decode(encoding)
                    latin_candidates.append(decoded)
                    if encoding == "utf-8":
                        utf8_candidate = decoded
                except UnicodeDecodeError:
                    continue
        except UnicodeEncodeError:
            pass

        if utf8_candidate is not None and _score_text_quality(utf8_candidate) >= base_score + 1:
            return utf8_candidate

        best_latin = max(latin_candidates, key=_score_text_quality)
        if _score_text_quality(best_latin) >= base_score + 2:
            return best_latin

        candidates.extend(latin_candidates[1:])

    if should_try_cjk_repair:
        for source_encoding in ("gb18030", "gbk"):
            try:
                candidates.append(normalized.encode(source_encoding).decode("utf-8"))
            except UnicodeError:
                continue

    best = max(candidates, key=_score_text_quality)
    best_score = _score_text_quality(best)
    return best if best_score >= base_score + 2 else normalized


def _normalize_payload_text(value: Any) -> Any:
    if isinstance(value, str):
        return _repair_text(value)
    if isinstance(value, list):
        return [_normalize_payload_text(item) for item in value]
    if isinstance(value, dict):
        normalized: Dict[Any, Any] = {}
        for key, item in value.items():
            new_key = _repair_text(key) if isinstance(key, str) else key
            normalized[new_key] = _normalize_payload_text(item)
        return normalized
    return value


def _read_json_with_fallback(path: Path) -> Any:
    for encoding in ("utf-8", "utf-8-sig", "gb18030", "gbk"):
        try:
            text = path.read_text(encoding=encoding)
            return _normalize_payload_text(json.loads(text))
        except UnicodeDecodeError:
            continue
    raw_text = path.read_bytes().decode("latin1")
    return _normalize_payload_text(json.loads(raw_text))


def _read_json_text_with_fallback(path: Path) -> str:
    for encoding in ("utf-8", "utf-8-sig", "gb18030", "gbk"):
        try:
            text = path.read_text(encoding=encoding)
            json.loads(text)
            return text
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
    raw_text = path.read_bytes().decode("latin1")
    json.loads(raw_text)
    return raw_text


def _normalize_json_file_encoding(input_json: str, output_json: str | None = None) -> Path:
    input_path = Path(input_json)
    if not input_path.exists():
        raise FileNotFoundError(f"JSON file not found: {input_path}")

    payload = _read_json_with_fallback(input_path)
    output_path = Path(output_json) if output_json else input_path
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return output_path


def _jobs_from_json(path: Path, default_style: str) -> List[BatchJob]:
    payload = _read_json_with_fallback(path)
    jobs: List[BatchJob] = []

    if isinstance(payload, dict) and "topic" in payload:
        jobs.append(BatchJob(name=str(payload.get("topic", "mindmap")), data=payload, growth_style=default_style))
        return jobs

    if isinstance(payload, list):
        for index, item in enumerate(payload, start=1):
            if not isinstance(item, dict):
                continue
            data = item.get("data", item)
            if not isinstance(data, dict):
                continue
            name = str(item.get("name") or data.get("topic") or f"mindmap_{index}")
            style = str(item.get("growth_style", default_style))
            jobs.append(BatchJob(name=name, data=data, growth_style=style))
        return jobs

    if isinstance(payload, dict) and isinstance(payload.get("mindmaps"), list):
        for index, item in enumerate(payload["mindmaps"], start=1):
            if not isinstance(item, dict):
                continue
            data = item.get("data")
            if not isinstance(data, dict):
                continue
            name = str(item.get("name") or data.get("topic") or f"mindmap_{index}")
            style = str(item.get("growth_style", default_style))
            jobs.append(BatchJob(name=name, data=data, growth_style=style))
        return jobs

    raise ValueError("Unsupported JSON format. Use a map object, a list, or {'mindmaps': [...]}.")


def _normalize_range_value(value: Any) -> Tuple[int, int] | None:
    if isinstance(value, (list, tuple)) and len(value) >= 2:
        try:
            start = int(value[0])
            end = int(value[1])
        except (TypeError, ValueError):
            return None
        if end < start:
            start, end = end, start
        return (start, end)

    if isinstance(value, dict):
        start_raw = value.get("start")
        end_raw = value.get("end")
        if start_raw is None:
            start_raw = value.get("from")
        if end_raw is None:
            end_raw = value.get("to")
        if start_raw is None or end_raw is None:
            return None
        try:
            start = int(start_raw)
            end = int(end_raw)
        except (TypeError, ValueError):
            return None
        if end < start:
            start, end = end, start
        return (start, end)

    if isinstance(value, str):
        matches = re.findall(r"-?\d+", value)
        if len(matches) >= 2:
            start = int(matches[0])
            end = int(matches[1])
            if end < start:
                start, end = end, start
            return (start, end)

    return None


def _collect_node_ids(node: Dict[str, Any]) -> set[str]:
    found: set[str] = set()

    def walk(item: Any) -> None:
        if not isinstance(item, dict):
            return
        node_id = item.get("id", item.get("node_id"))
        if node_id not in (None, ""):
            found.add(str(node_id))
        for child in item.get("children", []) or []:
            walk(child)
        for summary in item.get("summaries", []) or []:
            walk(summary)

    walk(node)
    return found


def _filter_relations(relations: Any, allowed_ids: set[str]) -> List[Dict[str, Any]]:
    if not isinstance(relations, list) or not allowed_ids:
        return []

    kept: List[Dict[str, Any]] = []
    for entry in relations:
        if not isinstance(entry, dict):
            continue
        source = entry.get("source", entry.get("source_id", entry.get("from")))
        target = entry.get("target", entry.get("target_id", entry.get("to")))
        if source in (None, "") or target in (None, ""):
            continue
        if str(source) in allowed_ids and str(target) in allowed_ids:
            kept.append(copy.deepcopy(entry))
    return kept


def _slice_summaries_for_child(summaries: Any, child_index: int) -> List[Dict[str, Any]]:
    if not isinstance(summaries, list):
        return []

    picked: List[Dict[str, Any]] = []
    for summary in summaries:
        if not isinstance(summary, dict):
            continue
        range_value = summary.get("summary_range", summary.get("range"))
        normalized = _normalize_range_value(range_value)
        if normalized is None:
            continue
        start, end = normalized
        if start <= child_index <= end:
            cloned = copy.deepcopy(summary)
            cloned["summary_range"] = [0, 0]
            picked.append(cloned)
    return picked


def _build_level1_segment_jobs(base_job: BatchJob) -> List[BatchJob]:
    data = base_job.data
    if not isinstance(data, dict):
        return [base_job]

    root_children = data.get("children") or []
    if not isinstance(root_children, list) or not root_children:
        return [base_job]

    overview_name = f"{base_job.name}_\u603b\u89c8"
    jobs: List[BatchJob] = [
        BatchJob(name=overview_name, data=copy.deepcopy(data), growth_style=base_job.growth_style)
    ]

    for idx, child in enumerate(root_children):
        if not isinstance(child, dict):
            continue

        child_copy = copy.deepcopy(child)
        segment_data: Dict[str, Any] = {
            "topic": data.get("topic", "Untitled"),
            "children": [child_copy],
        }
        if "id" in data:
            segment_data["id"] = data.get("id")

        root_summaries = _slice_summaries_for_child(data.get("summaries"), idx)
        if root_summaries:
            segment_data["summaries"] = root_summaries

        source_relations = data.get("relations", data.get("relationships", []))
        allowed_ids = _collect_node_ids(segment_data)
        filtered_relations = _filter_relations(source_relations, allowed_ids)
        if filtered_relations:
            segment_data["relations"] = filtered_relations

        child_name = _repair_text(str(child.get("topic") or f"\u4e00\u7ea7\u5206\u652f{idx + 1}"))
        jobs.append(
            BatchJob(
                name=f"{base_job.name}_{child_name}",
                data=segment_data,
                growth_style=base_job.growth_style,
            )
        )

    return jobs


def _run_batch_render(
    json_file: str,
    quality: str,
    growth_style: str,
    scene_name: str,
    manim_file: str,
    extra_env: Dict[str, str] | None = None,
    split_level: int = 0,
    result_json: str | None = None,
) -> int:
    json_path = Path(json_file)
    if not json_path.exists():
        print(f"JSON file not found: {json_path}")
        _write_result_json(
            result_json,
            _make_result_payload(
                command="batch",
                status="failed",
                errors=[f"JSON file not found: {json_path}"],
            ),
        )
        return 1

    jobs = _jobs_from_json(json_path, default_style=growth_style)
    if split_level not in {0, 1}:
        print("Only split levels 0 and 1 are supported currently.")
        _write_result_json(
            result_json,
            _make_result_payload(
                command="batch",
                status="failed",
                errors=["Only split levels 0 and 1 are supported currently."],
            ),
        )
        return 1
    if split_level == 1:
        expanded: List[BatchJob] = []
        for job in jobs:
            expanded.extend(_build_level1_segment_jobs(job))
        jobs = expanded
    if not jobs:
        print("No valid mind-map jobs found in JSON.")
        _write_result_json(
            result_json,
            _make_result_payload(
                command="batch",
                status="failed",
                errors=["No valid mind-map jobs found in JSON."],
            ),
        )
        return 1

    qflag = quality.strip().lower() or "h"
    if qflag not in {"l", "m", "h", "p", "k"}:
        qflag = "h"

    print(f"Loaded {len(jobs)} job(s) from {json_path}.")
    rendered_videos: List[str] = []

    for idx, job in enumerate(jobs, start=1):
        output_name = _slugify_filename(f"{idx:02d}_{job.name}")
        env = os.environ.copy()
        if extra_env:
            env.update(extra_env)
        env["MINDMAP_DATA_JSON"] = json.dumps(job.data, ensure_ascii=False)
        env["MINDMAP_GROWTH_STYLE"] = job.growth_style
        if _should_attach_short_video_plan(scene_name, manim_file):
            plan_json = _build_short_video_plan_json(job.data)
            if plan_json:
                env["MINDMAP_TIMELINE_JSON"] = plan_json

        disable_cache_raw = str(env.get("MINDMAP_MANIM_DISABLE_CACHING", "")).strip().lower()
        disable_cache = disable_cache_raw in {"1", "true", "yes", "on"}

        cmd = [
            *_get_manim_command(),
            f"-q{qflag}",
            manim_file,
            scene_name,
            "--format=mp4",
            "--output_file",
            output_name,
        ]
        if disable_cache:
            cmd.append("--disable_caching")

        print(f"[{idx}/{len(jobs)}] Rendering: {output_name}.mp4")
        result = subprocess.run(cmd, env=env)
        if result.returncode != 0:
            print(f"Render failed for: {output_name}")
            _write_result_json(
                result_json,
                _make_result_payload(
                    command="batch",
                    status="failed",
                    artifacts={"videos": rendered_videos},
                    errors=[f"Render failed for: {output_name}"],
                    extra={"job_count": len(jobs), "completed_count": len(rendered_videos)},
                ),
            )
            return result.returncode

        rendered_video = _find_rendered_video(output_name, manim_file)
        if rendered_video is not None:
            rendered_videos.append(str(rendered_video))

    print("Batch render completed.")
    _write_result_json(
        result_json,
        _make_result_payload(
            command="batch",
            status="success",
            artifacts={"videos": rendered_videos},
            extra={"job_count": len(jobs)},
        ),
    )
    return 0


def _extract_first_mindmap_payload(payload: Any) -> Dict[str, Any] | None:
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
    return None


def _should_attach_short_video_plan(scene_name: str, manim_file: str) -> bool:
    normalized_scene = str(scene_name or "").strip()
    normalized_file = Path(str(manim_file or "")).name.strip().lower()
    return normalized_scene == "ShortVideoRendererScene" or normalized_file == "short_video_renderer.py"


def _build_short_video_plan_json(payload: Dict[str, Any], voice_manifest: Dict[str, Any] | None = None) -> str:
    plans = build_timeline_plans(payload, voice_manifest=voice_manifest)
    if not plans:
        return ""
    return json.dumps(plans[0], ensure_ascii=False)


def _load_voice_manifest(path: str | None) -> Dict[str, Any] | None:
    if not path:
        return None
    manifest_path = Path(path)
    if not manifest_path.exists():
        raise FileNotFoundError(f"Voice manifest not found: {manifest_path}")
    loaded = _read_json_with_fallback(manifest_path)
    return loaded if isinstance(loaded, dict) else None


def _command_exists(command: str) -> bool:
    text = str(command or "").strip()
    if not text:
        return False
    path = Path(text)
    if path.exists():
        return True
    return shutil.which(text) is not None


def _emit_validation_result(result: Dict[str, Any]) -> None:
    stats = result.get("stats", {}) if isinstance(result.get("stats", {}), dict) else {}
    topic = str(stats.get("topic", "")).strip() or "Untitled"
    print(
        f"Validation summary: topic='{topic}', branches={stats.get('branch_count', 0)}, "
        f"nodes={stats.get('node_count', 0)}, errors={result.get('error_count', 0)}, warnings={result.get('warning_count', 0)}"
    )
    for issue in result.get("issues", [])[:12]:
        if not isinstance(issue, dict):
            continue
        print(f"- {issue.get('level', 'warning').upper()} {issue.get('path', '$')}: {issue.get('message', '')}")
    hidden_count = max(0, len(result.get("issues", [])) - 12)
    if hidden_count:
        print(f"- ... {hidden_count} more issues")


def _get_manim_command() -> List[str]:
    manim_exe = shutil.which("manim")
    if manim_exe:
        return [manim_exe]
    return [sys.executable, "-m", "manim"]


def _write_result_json(path: str | None, payload: Dict[str, Any]) -> None:
    if not path:
        return
    output_path = Path(path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Result JSON written: {output_path}")


def _make_result_payload(
    command: str,
    status: str,
    artifacts: Dict[str, Any] | None = None,
    warnings: List[str] | None = None,
    errors: List[str] | None = None,
    extra: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    payload: Dict[str, Any] = {
        "command": command,
        "status": status,
        "artifacts": artifacts or {},
        "warnings": warnings or [],
        "errors": errors or [],
    }
    if extra:
        payload.update(extra)
    return payload


def _preflight_payload(
    json_path: Path,
    mindmap: Dict[str, Any],
    voice_manifest: Dict[str, Any] | None = None,
    require_manim: bool = False,
    require_ffmpeg: bool = False,
) -> Tuple[int, Dict[str, Any]]:
    result = validate_payload(mindmap, base_dir=json_path.parent, voice_manifest=voice_manifest)
    _emit_validation_result(result)
    if not result.get("valid", False):
        return 1, result

    if require_manim:
        manim_cmd = _get_manim_command()
        if not manim_cmd or not _command_exists(manim_cmd[0]):
            print("Preflight failed: manim is unavailable.")
            return 1, result

    if require_ffmpeg:
        ffmpeg_exe = _get_ffmpeg_exe()
        if not _command_exists(ffmpeg_exe):
            print(f"Preflight failed: ffmpeg executable not found ({ffmpeg_exe}).")
            return 1, result

    return 0, result


def _run_validate_json(
    json_file: str,
    voice_manifest_json: str | None = None,
    output_json: str | None = None,
    result_json: str | None = None,
) -> int:
    json_path = Path(json_file)
    if not json_path.exists():
        print(f"JSON file not found: {json_path}")
        return 1

    payload = _read_json_with_fallback(json_path)
    mindmap = _extract_first_mindmap_payload(payload)
    if not isinstance(mindmap, dict):
        print("No valid mind-map payload found for validation.")
        return 1

    voice_manifest = _load_voice_manifest(voice_manifest_json)
    result = validate_payload(mindmap, base_dir=json_path.parent, voice_manifest=voice_manifest)

    if output_json:
        output_path = Path(output_json)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"Validation report written: {output_path}")
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))

    _write_result_json(
        result_json,
        _make_result_payload(
            command="validate-json",
            status="success" if result.get("valid") else "failed",
            artifacts={"report_json": str(output_json)} if output_json else {},
            extra={"result": result},
        ),
    )

    return 0 if result.get("valid") else 1


def _run_voice_generation(
    json_file: str,
    output_json: str,
    audio_dir: str | None = None,
    provider: str = "edge_tts",
    voice: str = "zh-CN-XiaoxiaoNeural",
    rate: str = "+0%",
    pitch: str = "+0Hz",
    volume: str = "+0%",
    force: bool = False,
    subtitle_max_chars: int = 22,
    result_json: str | None = None,
) -> int:
    json_path = Path(json_file)
    if not json_path.exists():
        print(f"JSON file not found: {json_path}")
        return 1

    payload = _read_json_with_fallback(json_path)
    mindmap = _extract_first_mindmap_payload(payload)
    if not isinstance(mindmap, dict):
        print("No valid mind-map payload found for voice generation.")
        return 1

    preflight_code, validation_result = _preflight_payload(json_path, mindmap)
    if preflight_code != 0:
        _write_result_json(
            result_json,
            _make_result_payload(
                command="voice",
                status="failed",
                errors=["preflight validation failed"],
                extra={"validation": validation_result},
            ),
        )
        return preflight_code

    audio_root = Path(audio_dir) if audio_dir else Path("media") / "audio" / "short_video"
    manifest = generate_voice_manifest(
        payload=mindmap,
        output_dir=audio_root,
        provider=provider,
        voice=voice,
        rate=rate,
        pitch=pitch,
        volume=volume,
        force=force,
        subtitle_max_chars=subtitle_max_chars,
    )
    output_path = write_voice_manifest(manifest, output_json)
    print(f"Generated voice manifest: {output_path}")
    _write_result_json(
        result_json,
        _make_result_payload(
            command="voice",
            status="success",
            artifacts={
                "voice_manifest_json": str(output_path),
                "audio_dir": str(audio_root),
            },
            extra={
                "voice_manifest": {
                    "node_count": manifest.get("node_count", 0),
                    "provider": manifest.get("provider", provider),
                    "voice": manifest.get("voice", voice),
                },
                "validation": validation_result,
            },
        ),
    )
    return 0


def _run_subtitle_export(
    json_file: str,
    output_srt: str,
    output_json: str | None = None,
    voice_manifest_json: str | None = None,
    overview_intro: float = 0.8,
    branch_gap: float = 0.35,
    result_json: str | None = None,
) -> int:
    json_path = Path(json_file)
    if not json_path.exists():
        print(f"JSON file not found: {json_path}")
        return 1

    payload = _read_json_with_fallback(json_path)
    voice_manifest = _load_voice_manifest(voice_manifest_json)
    mindmap = _extract_first_mindmap_payload(payload)
    if not isinstance(mindmap, dict):
        print("No valid mind-map payload found for subtitle export.")
        return 1

    preflight_code, validation_result = _preflight_payload(json_path, mindmap, voice_manifest=voice_manifest)
    if preflight_code != 0:
        _write_result_json(
            result_json,
            _make_result_payload(
                command="subtitle",
                status="failed",
                errors=["preflight validation failed"],
                extra={"validation": validation_result},
            ),
        )
        return preflight_code

    plans = build_timeline_plans(
        payload,
        overview_intro=overview_intro,
        branch_gap=branch_gap,
        voice_manifest=voice_manifest,
    )
    if not plans:
        print("No timeline plan generated for subtitle export.")
        _write_result_json(
            result_json,
            _make_result_payload(
                command="subtitle",
                status="failed",
                errors=["no timeline plan generated"],
                extra={"validation": validation_result},
            ),
        )
        return 1
    result = write_subtitle_outputs(plans[0], output_srt=output_srt, output_json=output_json)
    print(f"Generated subtitles: {output_srt} ({result['count']} segments)")
    _write_result_json(
        result_json,
        _make_result_payload(
            command="subtitle",
            status="success",
            artifacts={
                "subtitle_srt": str(output_srt),
                "subtitle_json": str(output_json) if output_json else None,
            },
            extra={"subtitle": {"count": result.get("count", 0)}, "validation": validation_result},
        ),
    )
    return 0


def _get_ffmpeg_exe() -> str:
    """Return the ffmpeg executable path, trying known locations in order."""
    for var in ("FFMPEG_BINARY", "IMAGEIO_FFMPEG_EXE"):
        val = os.getenv(var, "").strip()
        if val and Path(val).exists():
            return val
    try:
        import imageio_ffmpeg  # type: ignore
        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe:
            return exe
    except Exception:
        pass
    return "ffmpeg"


def _find_rendered_video(output_name: str, manim_file: str) -> Path | None:
    """Find the most recently written MP4 matching output_name under media/videos/."""
    script_stem = Path(manim_file).stem
    base_dir = Path("media") / "videos" / script_stem
    if not base_dir.exists():
        return None
    matches = sorted(
        base_dir.glob(f"**/{output_name}.mp4"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    return matches[0] if matches else None


def _mix_audio_into_video(
    video_path: Path,
    plan: Dict[str, Any],
    ffmpeg_exe: str = "ffmpeg",
) -> Path | None:
    """Mix per-node voice MP3s into a silent video using ffmpeg adelay+amix.

    Returns the path to the voiced output file, or None if no audio was available
    or ffmpeg failed.
    """
    voice_events = [
        ev for ev in plan.get("events", [])
        if isinstance(ev, dict)
        and str(ev.get("kind", "")).strip() == "voice_segment"
        and isinstance(ev.get("payload"), dict)
        and str(ev["payload"].get("audio_path", "")).strip()
        and Path(str(ev["payload"]["audio_path"])).exists()
    ]
    if not voice_events:
        print("[audio-mix] No valid voice_segment events with audio found; skipping audio mix.")
        return None

    output_path = video_path.with_stem(video_path.stem + "_voiced")

    cmd: List[str] = [ffmpeg_exe, "-y", "-i", str(video_path)]
    for ev in voice_events:
        cmd += ["-i", str(ev["payload"]["audio_path"])]

    delay_parts: List[str] = []
    for i, ev in enumerate(voice_events, start=1):
        delay_ms = int(round(float(ev.get("start", 0.0)) * 1000))
        delay_parts.append(f"[{i}:a]adelay={delay_ms}|{delay_ms}[a{i}]")

    mix_inputs = "".join(f"[a{i}]" for i in range(1, len(voice_events) + 1))
    mix_part = f"{mix_inputs}amix=inputs={len(voice_events)}:normalize=0[aout]"
    filter_complex = "; ".join(delay_parts + [mix_part])

    cmd += [
        "-filter_complex", filter_complex,
        "-map", "0:v",
        "-map", "[aout]",
        "-c:v", "copy",
        "-c:a", "aac",
        "-b:a", "192k",
        "-shortest",
        str(output_path),
    ]

    print(f"[audio-mix] Mixing {len(voice_events)} voice segments into {output_path.name} ...")
    result = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if result.returncode != 0:
        print(f"[audio-mix] ffmpeg failed (code {result.returncode}):\n{result.stderr[-2000:]}")
        return None

    print(f"[audio-mix] Done: {output_path}")
    return output_path


def _run_short_video_render(
    json_file: str,
    quality: str,
    scene_name: str,
    manim_file: str,
    output_name: str | None = None,
    extra_env: Dict[str, str] | None = None,
    voice_manifest_json: str | None = None,
    auto_voice: bool = False,
    voice: str = "zh-CN-XiaoxiaoNeural",
    rate: str = "+0%",
    pitch: str = "+0Hz",
    volume: str = "+0%",
    result_json: str | None = None,
) -> int:
    json_path = Path(json_file)
    if not json_path.exists():
        print(f"JSON file not found: {json_path}")
        return 1

    payload = _read_json_with_fallback(json_path)
    mindmap = _extract_first_mindmap_payload(payload)
    if not isinstance(mindmap, dict):
        print("No valid mind-map payload found for short-video rendering.")
        return 1

    qflag = quality.strip().lower() or "h"
    if qflag not in {"l", "m", "h", "p", "k"}:
        qflag = "h"

    env = os.environ.copy()
    if extra_env:
        env.update(extra_env)
    env["MINDMAP_DATA_JSON"] = json.dumps(mindmap, ensure_ascii=False)
    voice_manifest = _load_voice_manifest(voice_manifest_json)

    final_output_name = output_name.strip() if output_name else "short_video"
    generated_manifest_path: Path | None = None
    if voice_manifest is None and auto_voice:
        auto_audio_dir = Path("media") / "audio" / f"{final_output_name}_auto_voice"
        generated_manifest_path = Path("media") / "texts" / f"{final_output_name}.auto_voice_manifest.json"
        print(f"[auto-voice] Generating temporary voice manifest: {generated_manifest_path}")
        voice_manifest = generate_voice_manifest(
            payload=mindmap,
            output_dir=auto_audio_dir,
            voice=voice,
            rate=rate,
            pitch=pitch,
            volume=volume,
        )
        write_voice_manifest(voice_manifest, generated_manifest_path)
        print(f"[auto-voice] Generated {voice_manifest.get('node_count', 0)} voiced nodes")

    preflight_code, validation_result = _preflight_payload(
        json_path,
        mindmap,
        voice_manifest=voice_manifest,
        require_manim=True,
        require_ffmpeg=voice_manifest is not None,
    )
    if preflight_code != 0:
        _write_result_json(
            result_json,
            _make_result_payload(
                command="short-video",
                status="failed",
                artifacts={"voice_manifest_json": str(generated_manifest_path) if generated_manifest_path else voice_manifest_json},
                errors=["preflight validation failed"],
                extra={"validation": validation_result},
            ),
        )
        return preflight_code

    plan_json = ""
    if _should_attach_short_video_plan(scene_name, manim_file):
        plan_json = _build_short_video_plan_json(mindmap, voice_manifest=voice_manifest)
        if plan_json:
            env["MINDMAP_TIMELINE_JSON"] = plan_json

    disable_cache_raw = str(env.get("MINDMAP_MANIM_DISABLE_CACHING", "")).strip().lower()
    disable_cache = disable_cache_raw in {"1", "true", "yes", "on"}

    cmd = [
        *_get_manim_command(),
        f"-q{qflag}",
        manim_file,
        scene_name,
        "--format=mp4",
        "--output_file",
        final_output_name,
    ]
    if disable_cache:
        cmd.append("--disable_caching")

    print(f"Rendering short-video scene: {final_output_name}.mp4")
    result = subprocess.run(cmd, env=env)
    if result.returncode != 0:
        _write_result_json(
            result_json,
            _make_result_payload(
                command="short-video",
                status="failed",
                artifacts={"voice_manifest_json": str(generated_manifest_path) if generated_manifest_path else voice_manifest_json},
                errors=[f"render process exited with code {result.returncode}"],
                extra={"validation": validation_result},
            ),
        )
        return result.returncode

    # Post-process: mix voice audio into the silent rendered video
    mixed_video_path: Path | None = None
    if plan_json and voice_manifest:
        try:
            plan_data = json.loads(plan_json)
        except json.JSONDecodeError:
            plan_data = None
        if isinstance(plan_data, dict):
            rendered_video = _find_rendered_video(final_output_name, manim_file)
            if rendered_video:
                ffmpeg_exe = _get_ffmpeg_exe()
                mixed_video_path = _mix_audio_into_video(rendered_video, plan_data, ffmpeg_exe=ffmpeg_exe)
            else:
                print(f"[audio-mix] Could not locate rendered video '{final_output_name}.mp4'; skipping audio mix.")

    if generated_manifest_path is not None:
        print(f"[auto-voice] Manifest saved at: {generated_manifest_path}")

    rendered_video = _find_rendered_video(final_output_name, manim_file)
    _write_result_json(
        result_json,
        _make_result_payload(
            command="short-video",
            status="success",
            artifacts={
                "rendered_video": str(rendered_video) if rendered_video else None,
                "voiced_video": str(mixed_video_path) if mixed_video_path else None,
                "voice_manifest_json": str(generated_manifest_path) if generated_manifest_path else voice_manifest_json,
            },
            extra={
                "auto_voice": bool(auto_voice),
                "validation": validation_result,
            },
        ),
    )

    return result.returncode


def _collect_env_overrides(config_env_json: str | None, set_items: List[str] | None) -> Dict[str, str]:
    overrides: Dict[str, str] = {}

    if config_env_json:
        config_path = Path(config_env_json)
        if config_path.exists():
            loaded = _read_json_with_fallback(config_path)
            if isinstance(loaded, dict):
                for key, value in loaded.items():
                    key_text = str(key).strip()
                    if key_text:
                        overrides[key_text] = str(value)

    for item in set_items or []:
        if "=" not in item:
            continue
        key, value = item.split("=", 1)
        key = key.strip()
        if key:
            overrides[key] = value

    return overrides


def _xmind_to_map(xmind_file: str, sheet_index: int = 0) -> Dict[str, Any]:
    path = Path(xmind_file)
    if not path.exists():
        raise FileNotFoundError(f"XMind file not found: {path}")

    with zipfile.ZipFile(path, "r") as archive:
        names = set(archive.namelist())
        if "content.json" in names:
            payload = json.loads(archive.read("content.json").decode("utf-8"))
            if not isinstance(payload, list) or not payload:
                raise ValueError("Invalid content.json in xmind file")
            sheet_idx = max(0, min(sheet_index, len(payload) - 1))
            sheet = payload[sheet_idx]
            root_topic = sheet.get("rootTopic") if isinstance(sheet, dict) else None
            if not isinstance(root_topic, dict):
                raise ValueError("No rootTopic found in xmind content.json")
            result = _xmind_topic_to_map(root_topic)
            relationships = _xmind_relationships_to_map(sheet)
            if relationships:
                result["relations"] = relationships
            return result

        if "content.xml" in names:
            xml_bytes = archive.read("content.xml")
            return _xmind_xml_to_map(xml_bytes, sheet_index=sheet_index)

    raise ValueError("Unsupported xmind format: missing content.json/content.xml")


def _xmind_topic_to_map(topic: Dict[str, Any]) -> Dict[str, Any]:
    title = _repair_text(str(topic.get("title") or topic.get("topic") or "Untitled"))
    result: Dict[str, Any] = {"topic": title}
    node_id = topic.get("id")
    if node_id not in (None, ""):
        result["id"] = str(node_id)

    children: List[Dict[str, Any]] = []
    topic_children = topic.get("children", {})
    if isinstance(topic_children, dict):
        attached = topic_children.get("attached", []) or []
        for child in attached:
            if isinstance(child, dict):
                children.append(_xmind_topic_to_map(child))
    if children:
        result["children"] = children

    summaries: List[Dict[str, Any]] = []
    summary_candidates = topic.get("summaries", [])
    if isinstance(summary_candidates, list):
        for index, entry in enumerate(summary_candidates):
            parsed = _xmind_summary_to_map(entry, default_start=index)
            if parsed is not None:
                summaries.append(parsed)
    if summaries:
        result["summaries"] = summaries

    return result


def _xmind_summary_to_map(entry: Any, default_start: int = 0) -> Dict[str, Any] | None:
    if not isinstance(entry, dict):
        return None

    summary_topic = entry.get("topic") if isinstance(entry.get("topic"), dict) else None
    has_range_info = any(key in entry for key in ("startIndex", "endIndex", "start", "end", "range"))
    if not has_range_info:
        return None

    title = None
    if summary_topic:
        title = summary_topic.get("title")
    title = title or entry.get("title") or entry.get("text") or entry.get("summary")
    if title is None:
        return None

    start = entry.get("startIndex", entry.get("start", default_start))
    end = entry.get("endIndex", entry.get("end", start))
    try:
        start_i = int(start)
        end_i = int(end)
    except (TypeError, ValueError):
        start_i, end_i = default_start, default_start

    result: Dict[str, Any] = {
        "topic": _repair_text(str(title)),
        "node_type": "summary",
        "summary_range": [start_i, end_i],
    }

    if summary_topic and isinstance(summary_topic.get("children"), dict):
        attached = summary_topic["children"].get("attached", []) or []
        child_nodes = [_xmind_topic_to_map(item) for item in attached if isinstance(item, dict)]
        if child_nodes:
            result["children"] = child_nodes

    return result


def _xmind_xml_to_map(xml_bytes: bytes, sheet_index: int = 0) -> Dict[str, Any]:
    ns = {
        "x": "urn:xmind:xmap:xmlns:content:2.0",
    }
    root = ET.fromstring(xml_bytes)
    sheets = _xml_children_by_local_name(root, "sheet")
    if not sheets:
        raise ValueError("No sheet found in xmind content.xml")
    sheet_idx = max(0, min(sheet_index, len(sheets) - 1))
    sheet = sheets[sheet_idx]
    topic = _xml_first_child_by_local_name(sheet, "topic")
    if topic is None:
        raise ValueError("No root topic found in xmind content.xml")
    topic_index = _xmind_xml_collect_topic_index(sheet)
    result = _xmind_xml_topic_to_map(topic, ns, topic_index)
    relationships = _xmind_xml_relationships_to_map(sheet, ns)
    if relationships:
        result["relations"] = relationships
    return result


def _xmind_xml_topic_to_map(topic_elem, ns: Dict[str, str], topic_index: Dict[str, Any] | None = None) -> Dict[str, Any]:
    title_elem = _xml_first_child_by_local_name(topic_elem, "title")
    title = (title_elem.text if title_elem is not None else None) or "Untitled"
    result: Dict[str, Any] = {"topic": _repair_text(str(title))}
    node_id = topic_elem.get("id")
    if node_id:
        result["id"] = str(node_id)

    children_block = _xml_first_child_by_local_name(topic_elem, "children")
    if children_block is not None:
        topics: List[Any] = []
        attached = None
        for topics_elem in _xml_children_by_local_name(children_block, "topics"):
            if str(topics_elem.get("type", "")).strip().lower() == "attached":
                attached = topics_elem
                break

        if attached is not None:
            topics = _xml_children_by_local_name(attached, "topic")
        else:
            topics = _xml_children_by_local_name(children_block, "topic")

        direct_children: List[Dict[str, Any]] = [_xmind_xml_topic_to_map(child, ns, topic_index) for child in topics]
        if direct_children:
            result["children"] = direct_children

    summaries_block = _xml_first_child_by_local_name(topic_elem, "summaries")
    if summaries_block is not None:
        summary_nodes: List[Dict[str, Any]] = []
        summary_entries = _xml_children_by_local_name(summaries_block, "summary")
        for entry in summary_entries:
            summary_topic_id = entry.get("topic-id")
            if not summary_topic_id:
                continue
            summary_topic_elem = None
            if isinstance(topic_index, dict):
                summary_topic_elem = topic_index.get(str(summary_topic_id))
            if summary_topic_elem is None:
                continue

            summary_data = _xmind_xml_topic_to_map(summary_topic_elem, ns, topic_index)
            summary_data["node_type"] = "summary"

            normalized_range = _normalize_range_value(entry.get("range"))
            if normalized_range is None:
                normalized_range = _normalize_range_value(
                    {
                        "start": entry.get("start-index", entry.get("start")),
                        "end": entry.get("end-index", entry.get("end")),
                    }
                )
            if normalized_range is not None:
                summary_data["summary_range"] = [normalized_range[0], normalized_range[1]]

            summary_nodes.append(summary_data)

        if summary_nodes:
            result["summaries"] = summary_nodes

    return result


def _xmind_relationships_to_map(sheet: Dict[str, Any]) -> List[Dict[str, str]]:
    relationship_candidates = sheet.get("relationships", []) if isinstance(sheet, dict) else []
    if not isinstance(relationship_candidates, list):
        return []

    relations: List[Dict[str, str]] = []
    for item in relationship_candidates:
        if not isinstance(item, dict):
            continue
        source = item.get("end1Id") or item.get("sourceId") or item.get("source")
        target = item.get("end2Id") or item.get("targetId") or item.get("target")
        if source in (None, "") or target in (None, ""):
            continue
        label = item.get("title") or item.get("label") or ""
        relations.append(
            {
                "source": str(source),
                "target": str(target),
                "label": _repair_text(str(label)) if label else "",
            }
        )
    return relations


def _xmind_xml_relationships_to_map(sheet_elem, ns: Dict[str, str]) -> List[Dict[str, str]]:
    relation_elems = [elem for elem in sheet_elem.iter() if _xml_local_name(getattr(elem, "tag", "")) == "relationship"]
    relations: List[Dict[str, str]] = []
    for rel in relation_elems:
        source = rel.get("end1") or rel.get("source")
        target = rel.get("end2") or rel.get("target")
        if source in (None, "") or target in (None, ""):
            continue
        title_elem = _xml_first_child_by_local_name(rel, "title")
        label = title_elem.text if title_elem is not None else ""
        relations.append(
            {
                "source": str(source),
                "target": str(target),
                "label": _repair_text(str(label)) if label else "",
            }
        )
    return relations


def _xmind_xml_collect_topic_index(sheet_elem) -> Dict[str, Any]:
    topic_index: Dict[str, Any] = {}
    for elem in sheet_elem.iter():
        if _xml_local_name(getattr(elem, "tag", "")) != "topic":
            continue
        topic_id = elem.get("id")
        if topic_id:
            topic_index[str(topic_id)] = elem
    return topic_index


def _xml_local_name(tag: str) -> str:
    if not isinstance(tag, str):
        return ""
    if "}" in tag:
        return tag.split("}", 1)[1]
    return tag


def _xml_children_by_local_name(elem, local_name: str) -> List[Any]:
    if elem is None:
        return []
    return [child for child in list(elem) if _xml_local_name(child.tag) == local_name]


def _xml_first_child_by_local_name(elem, local_name: str):
    children = _xml_children_by_local_name(elem, local_name)
    return children[0] if children else None


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Mind-map video helper")
    sub = parser.add_subparsers(dest="command")

    batch = sub.add_parser("batch", help="Render multiple MP4 files from a JSON file")
    batch.add_argument("--json", required=True, help="Path to mind-map JSON file")
    batch.add_argument("--quality", default="h", help="Manim quality: l/m/h/p/k")
    batch.add_argument(
        "--growth-style",
        default="line_then_node",
        choices=["line_then_node", "grow_from_parent", "cascade"],
        help="Default growth style for all maps unless per-item style is provided",
    )
    batch.add_argument(
        "--scene-name",
        default="MindMapEngineScene",
        help="Scene class name to render",
    )
    batch.add_argument(
        "--manim-file",
        default="mindmap_engine.py",
        help="Manim scene file path",
    )
    batch.add_argument(
        "--config-env-json",
        help="JSON file mapping environment variables for rendering",
    )
    batch.add_argument(
        "--set",
        action="append",
        default=[],
        help="Override environment variable, e.g. --set MINDMAP_VERTICAL_GAP=2.2",
    )
    batch.add_argument(
        "--split-level",
        type=int,
        default=0,
        help="Split output by tree level. 0: no split (default), 1: overview + each first-level branch",
    )
    batch.add_argument("--result-json", help="Optional path to write structured command result JSON")

    xmind = sub.add_parser("xmind", help="Convert an XMind file to JSON and optionally render")
    xmind.add_argument("--input", required=True, help="Path to .xmind file")
    xmind.add_argument("--sheet-index", type=int, default=0, help="Sheet index to parse")
    xmind.add_argument("--output-json", required=True, help="Output JSON path")
    xmind.add_argument("--render", action="store_true", help="Render MP4 after conversion")
    xmind.add_argument("--quality", default="h", help="Manim quality: l/m/h/p/k")
    xmind.add_argument(
        "--growth-style",
        default="line_then_node",
        choices=["line_then_node", "grow_from_parent", "cascade"],
        help="Default growth style when rendering",
    )
    xmind.add_argument(
        "--scene-name",
        default="MindMapEngineScene",
        help="Scene class name to render",
    )
    xmind.add_argument(
        "--manim-file",
        default="mindmap_engine.py",
        help="Manim scene file path",
    )
    xmind.add_argument(
        "--config-env-json",
        help="JSON file mapping environment variables for rendering",
    )
    xmind.add_argument(
        "--set",
        action="append",
        default=[],
        help="Override environment variable, e.g. --set MINDMAP_VERTICAL_GAP=2.2",
    )

    timeline = sub.add_parser("timeline", help="Generate short-video timeline plan from normalized JSON")
    timeline.add_argument("--json", required=True, help="Path to normalized mind-map JSON file")
    timeline.add_argument("--output-json", help="Path to write generated timeline JSON")
    timeline.add_argument("--result-json", help="Optional path to write structured command result JSON")
    timeline.add_argument(
        "--overview-intro",
        type=float,
        default=0.8,
        help="Overview intro duration in seconds",
    )
    timeline.add_argument(
        "--branch-gap",
        type=float,
        default=0.35,
        help="Gap between first-level branches in seconds",
    )
    timeline.add_argument(
        "--voice-manifest-json",
        help="Optional voice manifest JSON used to back-fill real audio durations",
    )

    validate_json = sub.add_parser("validate-json", help="Validate normalized JSON payload before rendering")
    validate_json.add_argument("--json", required=True, help="Path to normalized mind-map JSON file")
    validate_json.add_argument("--voice-manifest-json", help="Optional voice manifest JSON to validate against node ids and audio paths")
    validate_json.add_argument("--output-json", help="Optional path to write validation report JSON")
    validate_json.add_argument("--result-json", help="Optional path to write structured command result JSON")

    normalize_json = sub.add_parser("normalize-json", help="Rewrite a JSON file as normalized UTF-8")
    normalize_json.add_argument("--input-json", required=True, help="Path to source JSON file")
    normalize_json.add_argument("--output-json", help="Optional output path; default rewrites source file")

    voice = sub.add_parser("voice", help="Generate per-node narration audio and voice manifest")
    voice.add_argument("--json", required=True, help="Path to normalized mind-map JSON file")
    voice.add_argument("--output-json", required=True, help="Path to write voice manifest JSON")
    voice.add_argument("--audio-dir", help="Directory to write generated audio assets")
    voice.add_argument("--provider", default="edge_tts", help="Voice provider id")
    voice.add_argument("--voice", default="zh-CN-XiaoxiaoNeural", help="Voice id")
    voice.add_argument("--rate", default="+0%", help="Voice rate, e.g. +10%")
    voice.add_argument("--pitch", default="+0Hz", help="Voice pitch, e.g. +0Hz")
    voice.add_argument("--volume", default="+0%", help="Voice volume, e.g. +0%")
    voice.add_argument("--force", action="store_true", help="Regenerate existing cached audio")
    voice.add_argument("--subtitle-max-chars", type=int, default=22, help="Max chars per auto subtitle segment")
    voice.add_argument("--result-json", help="Optional path to write structured command result JSON")

    subtitle = sub.add_parser("subtitle", help="Export subtitles from timeline and optional voice manifest")
    subtitle.add_argument("--json", required=True, help="Path to normalized mind-map JSON file")
    subtitle.add_argument("--output-srt", required=True, help="Path to write SRT subtitles")
    subtitle.add_argument("--output-json", help="Path to write subtitle JSON")
    subtitle.add_argument("--voice-manifest-json", help="Optional voice manifest JSON for real audio durations")
    subtitle.add_argument("--overview-intro", type=float, default=0.8, help="Overview intro duration in seconds")
    subtitle.add_argument("--branch-gap", type=float, default=0.35, help="Gap between first-level branches in seconds")
    subtitle.add_argument("--result-json", help="Optional path to write structured command result JSON")

    short_video = sub.add_parser("short-video", help="Render the short-video template scene from normalized JSON")
    short_video.add_argument("--json", required=True, help="Path to normalized mind-map JSON file")
    short_video.add_argument("--quality", default="m", help="Manim quality: l/m/h/p/k")
    short_video.add_argument(
        "--scene-name",
        default="ShortVideoRendererScene",
        help="Short-video scene class name to render",
    )
    short_video.add_argument(
        "--manim-file",
        default="short_video_renderer.py",
        help="Manim short-video scene file path",
    )
    short_video.add_argument(
        "--output-name",
        default="short_video",
        help="Output video base name",
    )
    short_video.add_argument(
        "--config-env-json",
        help="JSON file mapping environment variables for rendering",
    )
    short_video.add_argument(
        "--set",
        action="append",
        default=[],
        help="Override environment variable, e.g. --set MINDMAP_MANIM_DISABLE_CACHING=1",
    )
    short_video.add_argument(
        "--voice-manifest-json",
        help="Optional voice manifest JSON used to align rendering with real audio durations",
    )
    short_video.add_argument("--result-json", help="Optional path to write structured command result JSON")
    short_video.add_argument(
        "--auto-voice",
        action="store_true",
        help="Automatically generate a temporary voice manifest and mix audio into the rendered MP4",
    )
    short_video.add_argument("--voice", default="zh-CN-XiaoxiaoNeural", help="Voice id used with --auto-voice")
    short_video.add_argument("--rate", default="+0%", help="Voice rate used with --auto-voice")
    short_video.add_argument("--pitch", default="+0Hz", help="Voice pitch used with --auto-voice")
    short_video.add_argument("--volume", default="+0%", help="Voice volume used with --auto-voice")

    return parser


def main() -> int:
    parser = _build_arg_parser()
    args = parser.parse_args()

    if args.command == "batch":
        overrides = _collect_env_overrides(args.config_env_json, args.set)
        return _run_batch_render(
            json_file=args.json,
            quality=args.quality,
            growth_style=args.growth_style,
            scene_name=args.scene_name,
            manim_file=args.manim_file,
            extra_env=overrides,
            split_level=args.split_level,
            result_json=args.result_json,
        )

    if args.command == "xmind":
        mindmap = _xmind_to_map(args.input, sheet_index=args.sheet_index)
        out_path = Path(args.output_json)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(mindmap, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"Converted xmind to JSON: {out_path}")

        if not args.render:
            return 0

        overrides = _collect_env_overrides(args.config_env_json, args.set)
        return _run_batch_render(
            json_file=str(out_path),
            quality=args.quality,
            growth_style=args.growth_style,
            scene_name=args.scene_name,
            manim_file=args.manim_file,
            extra_env=overrides,
            result_json=None,
        )

    if args.command == "timeline":
        payload = _read_json_with_fallback(Path(args.json))
        voice_manifest = _load_voice_manifest(args.voice_manifest_json)
        plans = build_timeline_plans(
            payload,
            overview_intro=args.overview_intro,
            branch_gap=args.branch_gap,
            voice_manifest=voice_manifest,
        )
        result: Dict[str, Any]
        if len(plans) == 1:
            result = plans[0]
        else:
            result = {"plans": plans, "count": len(plans)}

        if args.output_json:
            out_path = Path(args.output_json)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"Generated timeline JSON: {out_path}")
            _write_result_json(
                args.result_json,
                _make_result_payload(
                    command="timeline",
                    status="success",
                    artifacts={"timeline_json": str(out_path)},
                    extra={"plan_count": len(plans)},
                ),
            )
            return 0

        print(json.dumps(result, ensure_ascii=False, indent=2))
        _write_result_json(
            args.result_json,
            _make_result_payload(
                command="timeline",
                status="success",
                extra={"plan_count": len(plans)},
            ),
        )
        return 0

    if args.command == "validate-json":
        return _run_validate_json(
            json_file=args.json,
            voice_manifest_json=args.voice_manifest_json,
            output_json=args.output_json,
            result_json=args.result_json,
        )

    if args.command == "normalize-json":
        out_path = _normalize_json_file_encoding(args.input_json, args.output_json)
        print(f"Normalized JSON encoding: {out_path}")
        return 0

    if args.command == "voice":
        return _run_voice_generation(
            json_file=args.json,
            output_json=args.output_json,
            audio_dir=args.audio_dir,
            provider=args.provider,
            voice=args.voice,
            rate=args.rate,
            pitch=args.pitch,
            volume=args.volume,
            force=args.force,
            subtitle_max_chars=args.subtitle_max_chars,
            result_json=args.result_json,
        )

    if args.command == "subtitle":
        return _run_subtitle_export(
            json_file=args.json,
            output_srt=args.output_srt,
            output_json=args.output_json,
            voice_manifest_json=args.voice_manifest_json,
            overview_intro=args.overview_intro,
            branch_gap=args.branch_gap,
            result_json=args.result_json,
        )

    if args.command == "short-video":
        overrides = _collect_env_overrides(args.config_env_json, args.set)
        return _run_short_video_render(
            json_file=args.json,
            quality=args.quality,
            scene_name=args.scene_name,
            manim_file=args.manim_file,
            output_name=args.output_name,
            extra_env=overrides,
            voice_manifest_json=args.voice_manifest_json,
            auto_voice=args.auto_voice,
            voice=args.voice,
            rate=args.rate,
            pitch=args.pitch,
            volume=args.volume,
            result_json=args.result_json,
        )

    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
