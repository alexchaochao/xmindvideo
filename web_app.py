from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import uuid
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

ROOT_DIR = Path(__file__).resolve().parent
WEB_DIR = ROOT_DIR / "web"
JOBS_DIR = ROOT_DIR / "web_jobs"
JOBS_DIR.mkdir(parents=True, exist_ok=True)

ALLOWED_GROWTH_STYLES = {"line_then_node", "grow_from_parent", "cascade"}
ALLOWED_QUALITY = {"l", "m", "h", "p", "k"}
ALLOWED_LAYOUT_MODE = {"hierarchical", "directional"}
ALLOWED_CONNECTOR_STYLE = {"orthogonal", "straight"}


@dataclass
class RenderJob:
    id: str
    status: str
    created_at: str
    updated_at: str
    work_dir: Path
    log_path: Path
    quality: str
    outputs: list[str] = field(default_factory=list)
    artifacts: dict[str, Any] = field(default_factory=dict)
    result_payload: dict[str, Any] = field(default_factory=dict)
    error: str = ""
    command: list[str] = field(default_factory=list)
    manim_file: str = "short_video_renderer.py"
    render_mode: str = "batch"
    output_name: str = ""
    result_json_path: Path | None = None


class RenderStartRequest(BaseModel):
    json_data: dict[str, Any] | list[Any]
    quality: str = "l"
    growth_style: str = "line_then_node"
    split_level: int = 0
    scene_name: str = "ShortVideoRendererScene"
    manim_file: str = "short_video_renderer.py"
    output_name: str | None = None
    auto_voice: bool = True
    voice_manifest_json: str | None = None
    voice: str = "zh-CN-XiaoxiaoNeural"
    rate: str = "+0%"
    pitch: str = "+0Hz"
    volume: str = "+0%"
    params: dict[str, Any] = Field(default_factory=dict)


COMMON_PARAM_HINTS: dict[str, str] = {
    "MINDMAP_BACKGROUND_COLOR": "Background color, e.g. #FDE68A",
    "MINDMAP_TEXT_COLOR_SCHEME": "Text colors separated by comma, e.g. #1F2937,#111827,#334155",
    "MINDMAP_TEXT_COLOR": "Unified text color, e.g. #111827",
    "MINDMAP_NODE_SCALE": "Node scale, e.g. 1.15",
    "MINDMAP_MIN_FIT_SCALE": "Minimum fit scale, e.g. 0.78",
    "MINDMAP_FRAME_PADDING": "Frame padding, e.g. 0.2",
    "MINDMAP_WRAP_CHARS": "Auto wrap chars, e.g. 20",
    "MINDMAP_LAYOUT_MODE": "Layout mode: hierarchical or directional",
    "MINDMAP_HORIZONTAL_GAP": "Horizontal gap, e.g. 1.8",
    "MINDMAP_VERTICAL_GAP": "Vertical gap, e.g. 2.0",
    "MINDMAP_CONNECTOR_STYLE": "Connector style: orthogonal or straight",
    "MINDMAP_CONNECTOR_COLOR": "Parent-child connector color, e.g. #93A3BC",
    "MINDMAP_SUMMARY_CONNECTOR_COLOR": "Summary bracket line color, e.g. #A7F3D0",
    "MINDMAP_RELATION_LINE_COLOR": "Relation dashed line + label color, e.g. #FDE68A",
    "MINDMAP_PRESENTATION_MODE": "Presentation mode: branch_first_root_last or root_first",
    "MINDMAP_CAMERA_MODE": "Camera mode: dual_layer_center, branch_focus, or branch_layer_center",
    "MINDMAP_CAMERA_FOCUS_PADDING": "Focus framing padding, e.g. 0.22",
    "MINDMAP_CAMERA_MAX_FOCUS_SCALE": "Max zoom scale in focus stage, e.g. 2.8 (lower value = less dramatic zoom)",
    "MINDMAP_CAMERA_FOCUS_RUN_TIME": "Camera/focus in animation duration, e.g. 0.52",
    "MINDMAP_CAMERA_RETURN_RUN_TIME": "Camera/focus return duration, e.g. 0.42",
    "MINDMAP_BRANCH_SWITCH_DELAY": "Delay between branch presentations, e.g. 0.22",
    "MINDMAP_ROOT_TO_FIRST_BRANCH_DELAY": "Delay before the first branch starts, e.g. 0.16",
    "MINDMAP_ROOT_REVEAL_DELAY": "Delay before root reveal in branch-first mode, e.g. 0.20",
    "MINDMAP_OVERVIEW_DIM_OPACITY": "Overview dim opacity in dual-layer mode, e.g. 0.08",
    "MINDMAP_FOCUS_LAYER_Z_INDEX": "Focus layer z-index, e.g. 120",
    "MINDMAP_OVERVIEW_LAYER_Z_INDEX": "Overview layer z-index, e.g. 1",
    "MINDMAP_FOCUS_CHILD_TEXT_COLOR": "Focus-layer child text color, e.g. #0F172A",
    "MINDMAP_RELATION_REVEAL_MODE": "Relation reveal mode: progressive or deferred",
    "MINDMAP_SPEED_FACTOR": "Speed factor, values >1 are faster",
    "MINDMAP_TARGET_DURATION": "Target total duration in seconds",
    "MINDMAP_FINAL_WAIT": "Final wait in seconds",
    "MINDMAP_FONT_SIZE": "Font size, e.g. 28",
    "MINDMAP_FOCUS_BRANCH_SCALE": "DEPRECATED: ignored",
    "MINDMAP_COMPLETED_BRANCH_OPACITY": "DEPRECATED: ignored",
    "MINDMAP_ACTIVE_BRANCH_OPACITY": "DEPRECATED: ignored",
    "MINDMAP_CAMERA_FOCUS_X_BIAS_RATIO": "DEPRECATED: ignored",
    "MINDMAP_CAMERA_FOCUS_Y_BIAS_RATIO": "DEPRECATED: ignored",
}


app = FastAPI(title="MindMap Engine Web")
_job_store: dict[str, RenderJob] = {}
_job_lock = threading.Lock()
_job_queue: deque[str] = deque()
_active_job_id: str | None = None
MAX_QUEUE_SIZE = max(0, int(os.getenv("MINDMAP_RENDER_MAX_QUEUE", "8")))

if WEB_DIR.exists():
    app.mount("/web", StaticFiles(directory=str(WEB_DIR), html=True), name="web")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _tail(path: Path, max_lines: int = 120) -> list[str]:
    if not path.exists():
        return []
    text = _read_text_with_fallback(path)
    lines = text.splitlines()
    return lines[-max_lines:]


def _read_text_with_fallback(path: Path) -> str:
    for encoding in ("utf-8", "utf-8-sig", "gb18030", "gbk"):
        try:
            return path.read_text(encoding=encoding)
        except UnicodeDecodeError:
            continue
    return path.read_bytes().decode("latin1", errors="replace")


def _sanitize_filename(name: str) -> str:
    safe = re.sub(r"[^a-zA-Z0-9._-]+", "_", name)
    return safe.strip("_") or "upload.xmind"


def _normalize_params(params: dict[str, Any]) -> dict[str, str]:
    normalized: dict[str, str] = {}
    for key, value in (params or {}).items():
        key_text = str(key).strip().upper()
        if not re.fullmatch(r"MINDMAP_[A-Z0-9_]+", key_text):
            continue
        value_text = str(value).strip()
        if value_text:
            normalized[key_text] = value_text
    return normalized


def _validate_manim_file(value: str) -> str:
    candidate = (value or "short_video_renderer.py").strip()
    if not candidate.endswith(".py"):
        raise HTTPException(status_code=400, detail="manim_file must be a .py file")

    resolved = (ROOT_DIR / candidate).resolve()
    try:
        resolved.relative_to(ROOT_DIR)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="manim_file must be inside project") from exc

    if not resolved.exists() or not resolved.is_file():
        raise HTTPException(status_code=400, detail="manim_file not found")

    return str(resolved.relative_to(ROOT_DIR))


def _validate_scene_name(value: str) -> str:
    scene_name = (value or "ShortVideoRendererScene").strip()
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", scene_name):
        raise HTTPException(status_code=400, detail="scene_name is invalid")
    return scene_name


def _validate_render_params(params: dict[str, str]) -> None:
    layout_mode = params.get("MINDMAP_LAYOUT_MODE")
    if layout_mode and layout_mode.strip().lower() not in ALLOWED_LAYOUT_MODE:
        raise HTTPException(status_code=400, detail="MINDMAP_LAYOUT_MODE must be hierarchical or directional")

    connector_style = params.get("MINDMAP_CONNECTOR_STYLE")
    if connector_style and connector_style.strip().lower() not in ALLOWED_CONNECTOR_STYLE:
        raise HTTPException(status_code=400, detail="MINDMAP_CONNECTOR_STYLE must be orthogonal or straight")


def _normalize_optional_text(value: str | None) -> str | None:
    text = str(value or "").strip()
    return text or None


def _validate_voice_manifest_path(value: str | None) -> str | None:
    path_text = _normalize_optional_text(value)
    if not path_text:
        return None

    candidate = Path(path_text)
    if not candidate.is_absolute():
        candidate = (ROOT_DIR / candidate).resolve()
    if not candidate.exists() or not candidate.is_file():
        raise HTTPException(status_code=400, detail="voice_manifest_json not found")
    return str(candidate)


def _validate_output_name(value: str | None, fallback: str) -> str:
    text = _normalize_optional_text(value) or fallback
    safe = re.sub(r"[^a-zA-Z0-9._-]+", "_", text).strip("._")
    return safe or fallback


@app.get("/api/render/options")
def get_render_options() -> dict[str, Any]:
    return {
        "quality": ["l", "m", "h", "p", "k"],
        "growth_style": ["line_then_node", "grow_from_parent", "cascade"],
        "split_level": [0, 1],
        "layout_mode": ["hierarchical", "directional"],
        "connector_style": ["orthogonal", "straight"],
        "default_scene_name": "ShortVideoRendererScene",
        "default_manim_file": "short_video_renderer.py",
        "default_auto_voice": True,
        "default_voice": "zh-CN-XiaoxiaoNeural",
        "default_rate": "+0%",
        "default_pitch": "+0Hz",
        "default_volume": "+0%",
        "render_presets": {
            "short_video": {
                "scene_name": "ShortVideoRendererScene",
                "manim_file": "short_video_renderer.py",
            },
            "classic_mindmap": {
                "scene_name": "MindMapEngineScene",
                "manim_file": "mindmap_engine.py",
            },
        },
        "queue_limit": MAX_QUEUE_SIZE,
        "param_hints": COMMON_PARAM_HINTS,
    }


def _locate_outputs(rendered_names: list[str], started_at: float, manim_file: str) -> list[str]:
    media_root = ROOT_DIR / "media" / "videos"
    manim_stem = Path(manim_file).stem
    preferred_root = media_root / manim_stem

    candidates: list[Path] = []

    if rendered_names:
        roots = [preferred_root] if preferred_root.exists() else [media_root]
        for root in roots:
            for name in rendered_names:
                for found in root.rglob(name):
                    candidates.append(found)

    if not candidates:
        search_root = preferred_root if preferred_root.exists() else media_root
        if search_root.exists():
            for mp4 in search_root.rglob("*.mp4"):
                try:
                    if mp4.stat().st_mtime >= started_at - 2:
                        candidates.append(mp4)
                except OSError:
                    continue

    unique: dict[str, Path] = {}
    for item in sorted(candidates, key=lambda p: p.stat().st_mtime if p.exists() else 0):
        unique[str(item.resolve())] = item

    relative_paths: list[str] = []
    for file_path in unique.values():
        try:
            relative_paths.append(str(file_path.resolve().relative_to(ROOT_DIR)))
        except ValueError:
            relative_paths.append(str(file_path.resolve()))
    return relative_paths


def _to_job_path(path_value: str | Path) -> str:
    path_obj = Path(path_value)
    if not path_obj.is_absolute():
        return str(path_obj)
    try:
        return str(path_obj.resolve().relative_to(ROOT_DIR))
    except ValueError:
        return str(path_obj.resolve())


def _load_result_payload(path: Path | None) -> dict[str, Any]:
    if path is None or not path.exists():
        return {}
    try:
        payload = json.loads(_read_text_with_fallback(path))
    except json.JSONDecodeError:
        return {}
    return payload if isinstance(payload, dict) else {}


def _normalize_artifacts(artifacts: dict[str, Any]) -> dict[str, Any]:
    normalized: dict[str, Any] = {}
    for key, value in artifacts.items():
        if isinstance(value, str) and value.strip():
            normalized[key] = _to_job_path(value)
            continue
        if isinstance(value, list):
            items: list[Any] = []
            for item in value:
                if isinstance(item, str) and item.strip():
                    items.append(_to_job_path(item))
                else:
                    items.append(item)
            normalized[key] = items
            continue
        normalized[key] = value
    return normalized


def _extract_output_paths_from_result(payload: dict[str, Any]) -> list[str]:
    artifacts = payload.get("artifacts")
    if not isinstance(artifacts, dict):
        return []

    candidates: list[str] = []

    def add_path(value: Any) -> None:
        if not isinstance(value, str):
            return
        text = value.strip()
        if not text or not text.lower().endswith(".mp4"):
            return
        candidates.append(_to_job_path(text))

    for key in ("voiced_video", "rendered_video"):
        add_path(artifacts.get(key))

    videos = artifacts.get("videos")
    if isinstance(videos, list):
        for item in videos:
            add_path(item)

    seen: set[str] = set()
    outputs: list[str] = []
    for item in candidates:
        if item in seen:
            continue
        seen.add(item)
        outputs.append(item)
    return outputs


def _build_job_error(return_code: int, payload: dict[str, Any]) -> str:
    errors = payload.get("errors")
    if isinstance(errors, list):
        messages = [str(item).strip() for item in errors if str(item).strip()]
        if messages:
            return "; ".join(messages)
    if str(payload.get("status", "")).strip().lower() == "failed":
        return "Render command reported failure"
    return f"Render process exited with code {return_code}"


def _pop_next_job_locked() -> str | None:
    global _active_job_id
    if _active_job_id is not None:
        return None
    if not _job_queue:
        return None
    next_job_id = _job_queue.popleft()
    _active_job_id = next_job_id
    return next_job_id


def _launch_worker(job_id: str) -> None:
    thread = threading.Thread(target=_run_render_job, args=(job_id,), daemon=True)
    thread.start()


def _run_render_job(job_id: str) -> None:
    with _job_lock:
        job = _job_store[job_id]
        job.status = "running"
        job.updated_at = _now_iso()
        cmd = list(job.command)
        manim_file = job.manim_file
        result_json_path = job.result_json_path

    started_at = datetime.now(timezone.utc).timestamp()

    rendered_names: list[str] = []

    with job.log_path.open("w", encoding="utf-8") as log_file:
        log_file.write("$ " + " ".join(cmd) + "\n")
        log_file.flush()

        process = subprocess.Popen(
            cmd,
            cwd=str(ROOT_DIR),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )

        assert process.stdout is not None
        for line in process.stdout:
            log_file.write(line)
            log_file.flush()
            matched = re.search(r"Rendering:\s+(.+?\.mp4)", line)
            if matched:
                rendered_names.append(matched.group(1).strip())

        return_code = process.wait()

    next_job_id: str | None = None
    result_payload = _load_result_payload(result_json_path)
    result_outputs = _extract_output_paths_from_result(result_payload)
    result_artifacts = _normalize_artifacts(result_payload.get("artifacts", {})) if isinstance(result_payload.get("artifacts"), dict) else {}
    with _job_lock:
        global _active_job_id
        job = _job_store[job_id]
        job.updated_at = _now_iso()
        job.result_payload = result_payload
        job.artifacts = result_artifacts
        if return_code == 0 and str(result_payload.get("status", "success")).strip().lower() != "failed":
            job.status = "success"
            job.outputs = result_outputs or _locate_outputs(rendered_names, started_at, manim_file)
        else:
            job.status = "failed"
            job.outputs = result_outputs or _locate_outputs(rendered_names, started_at, manim_file)
            job.error = _build_job_error(return_code, result_payload)

        if _active_job_id == job_id:
            _active_job_id = None
        next_job_id = _pop_next_job_locked()

    if next_job_id is not None:
        _launch_worker(next_job_id)


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/", response_class=RedirectResponse)
def home() -> RedirectResponse:
    if WEB_DIR.exists():
        return RedirectResponse(url="/web/")
    return RedirectResponse(url="/legacy")


@app.get("/legacy", response_class=HTMLResponse)
def index() -> str:
    html_path = WEB_DIR / "index.html"
    if not html_path.exists():
        raise HTTPException(status_code=404, detail="web/index.html not found")
    return _read_text_with_fallback(html_path)


@app.post("/api/xmind/parse")
def parse_xmind(file: UploadFile = File(...), sheet_index: int = Form(0)) -> dict[str, Any]:
    if not file.filename:
        raise HTTPException(status_code=400, detail="Missing file name")
    if not file.filename.lower().endswith(".xmind"):
        raise HTTPException(status_code=400, detail="Please upload a .xmind file")

    parse_id = uuid.uuid4().hex[:10]
    parse_dir = JOBS_DIR / f"parse_{parse_id}"
    parse_dir.mkdir(parents=True, exist_ok=True)

    upload_name = _sanitize_filename(file.filename)
    upload_path = parse_dir / upload_name
    output_json_path = parse_dir / "parsed.json"

    with upload_path.open("wb") as out_file:
        out_file.write(file.file.read())

    cmd = [
        sys.executable,
        "mindmap_engine.py",
        "xmind",
        "--input",
        str(upload_path),
        "--sheet-index",
        str(max(0, int(sheet_index))),
        "--output-json",
        str(output_json_path),
    ]

    result = subprocess.run(
        cmd,
        cwd=str(ROOT_DIR),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )

    if result.returncode != 0 or not output_json_path.exists():
        detail = (result.stderr or result.stdout or "xmind parse failed").strip()
        raise HTTPException(status_code=400, detail=detail)

    parsed_json = json.loads(_read_text_with_fallback(output_json_path))
    return {
        "json_data": parsed_json,
        "message": "parsed",
        "stdout": (result.stdout or "").splitlines()[-20:],
    }


@app.post("/api/render/start")
def start_render(request: RenderStartRequest) -> dict[str, Any]:
    quality = request.quality.strip().lower() or "l"
    if quality not in ALLOWED_QUALITY:
        raise HTTPException(status_code=400, detail="quality must be one of l/m/h/p/k")

    growth_style = request.growth_style.strip()
    if growth_style not in ALLOWED_GROWTH_STYLES:
        raise HTTPException(status_code=400, detail="unsupported growth_style")

    split_level = int(request.split_level)
    if split_level not in {0, 1}:
        raise HTTPException(status_code=400, detail="split_level must be 0 or 1")

    scene_name = _validate_scene_name(request.scene_name)
    manim_file = _validate_manim_file(request.manim_file)
    voice_manifest_json = _validate_voice_manifest_path(request.voice_manifest_json)

    job_id = uuid.uuid4().hex[:12]
    job_dir = JOBS_DIR / job_id
    job_dir.mkdir(parents=True, exist_ok=True)

    input_json_path = job_dir / "input.json"
    log_path = job_dir / "render.log"
    result_json_path = job_dir / "result.json"
    input_json_path.write_text(json.dumps(request.json_data, ensure_ascii=False, indent=2), encoding="utf-8")

    params = _normalize_params(request.params)
    params.setdefault("MINDMAP_MANIM_DISABLE_CACHING", "1")
    _validate_render_params(params)

    render_mode = "short-video" if scene_name == "ShortVideoRendererScene" or manim_file == "short_video_renderer.py" else "batch"
    output_name = _validate_output_name(request.output_name, f"web_{job_id}")
    if render_mode == "short-video":
        cmd = [
            sys.executable,
            "mindmap_engine.py",
            "short-video",
            "--json",
            str(input_json_path),
            "--quality",
            quality,
            "--scene-name",
            scene_name,
            "--manim-file",
            manim_file,
            "--output-name",
            output_name,
            "--result-json",
            str(result_json_path),
            "--voice",
            request.voice,
            "--rate",
            request.rate,
            "--pitch",
            request.pitch,
            "--volume",
            request.volume,
        ]
        if request.auto_voice:
            cmd.append("--auto-voice")
        if voice_manifest_json:
            cmd.extend(["--voice-manifest-json", voice_manifest_json])
    else:
        if request.auto_voice or voice_manifest_json:
            raise HTTPException(status_code=400, detail="auto_voice and voice_manifest_json are only supported for short_video preset")
        cmd = [
            sys.executable,
            "mindmap_engine.py",
            "batch",
            "--json",
            str(input_json_path),
            "--quality",
            quality,
            "--growth-style",
            growth_style,
            "--split-level",
            str(split_level),
            "--scene-name",
            scene_name,
            "--manim-file",
            manim_file,
            "--result-json",
            str(result_json_path),
        ]
    for key, value in params.items():
        cmd.extend(["--set", f"{key}={value}"])

    now_iso = _now_iso()
    job = RenderJob(
        id=job_id,
        status="queued",
        created_at=now_iso,
        updated_at=now_iso,
        work_dir=job_dir,
        log_path=log_path,
        quality=quality,
        command=cmd,
        manim_file=manim_file,
        render_mode=render_mode,
        output_name=output_name,
        result_json_path=result_json_path,
    )

    should_launch_now = False
    queue_position = 0

    with _job_lock:
        global _active_job_id
        pending_count = len(_job_queue)
        if _active_job_id is not None and pending_count >= MAX_QUEUE_SIZE:
            raise HTTPException(
                status_code=429,
                detail=f"Render queue is full (limit={MAX_QUEUE_SIZE}). Please retry later.",
            )

        _job_store[job_id] = job

        if _active_job_id is None and pending_count == 0:
            _active_job_id = job_id
            should_launch_now = True
            queue_position = 0
        else:
            _job_queue.append(job_id)
            queue_position = len(_job_queue)

    if should_launch_now:
        _launch_worker(job_id)

    return {
        "job_id": job_id,
        "status": "queued",
        "queue_position": queue_position,
        "queue_limit": MAX_QUEUE_SIZE,
        "render_mode": render_mode,
        "output_name": output_name,
    }


@app.get("/api/render/{job_id}")
def get_render_status(job_id: str) -> dict[str, Any]:
    with _job_lock:
        job = _job_store.get(job_id)
        queue_snapshot = list(_job_queue)
        active_job_id = _active_job_id

    if job is None:
        raise HTTPException(status_code=404, detail="job not found")

    output_items = []
    for index, rel_path in enumerate(job.outputs):
        output_items.append(
            {
                "index": index,
                "path": rel_path,
                "url": f"/api/render/{job.id}/video?index={index}",
            }
        )

    queue_position = -1
    if job.status == "running":
        queue_position = 0
    elif job.status == "queued":
        try:
            queue_position = queue_snapshot.index(job.id) + 1
        except ValueError:
            queue_position = -1

    return {
        "job_id": job.id,
        "status": job.status,
        "created_at": job.created_at,
        "updated_at": job.updated_at,
        "error": job.error,
        "render_mode": job.render_mode,
        "output_name": job.output_name,
        "queue_position": queue_position,
        "queue_limit": MAX_QUEUE_SIZE,
        "active_job_id": active_job_id,
        "result_json": _to_job_path(job.result_json_path) if job.result_json_path else None,
        "artifacts": job.artifacts,
        "warnings": job.result_payload.get("warnings", []) if isinstance(job.result_payload, dict) else [],
        "errors": job.result_payload.get("errors", []) if isinstance(job.result_payload, dict) else [],
        "outputs": output_items,
        "log_tail": _tail(job.log_path),
    }


@app.get("/api/render/{job_id}/video")
def get_render_video(job_id: str, index: int = Query(0, ge=0)):
    with _job_lock:
        job = _job_store.get(job_id)

    if job is None:
        raise HTTPException(status_code=404, detail="job not found")

    if not job.outputs:
        raise HTTPException(status_code=404, detail="no output video yet")
    if index >= len(job.outputs):
        raise HTTPException(status_code=400, detail="invalid output index")

    rel_path = job.outputs[index]
    video_path = (ROOT_DIR / rel_path).resolve() if not os.path.isabs(rel_path) else Path(rel_path)
    if not video_path.exists():
        raise HTTPException(status_code=404, detail="video not found")

    return FileResponse(str(video_path), media_type="video/mp4", filename=video_path.name)
