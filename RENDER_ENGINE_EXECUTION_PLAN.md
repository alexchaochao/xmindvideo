# Render Engine Execution Plan

This repository is scoped as a rendering engine that accepts normalized JSON and outputs voiced short videos. Content generation, image generation, and workflow orchestration remain outside this project.

## Priority Order

### P0 Must Do

1. Input validation layer
   - Add JSON schema-like validation before rendering.
   - Validate node fields, media references, and optional voice manifest alignment.
   - Expose a dedicated `validate-json` CLI command.

2. Pre-render resource checks
   - Check ffmpeg/manim availability.
   - Check image existence.
   - Check voice manifest paths and node alignment.

3. Fallback and downgrade rules
   - Centralize fallback behavior for missing `present` fields.
   - Keep old input renderable.

### P1 Quality Improvements

4. Upgrade content area from full-card swapping to a stable content panel.
5. Upgrade overview to root + level-1 branches + current branch level-2 nodes.
6. Add a real ending summary card instead of clearing the middle zone.

### P2 Rendering Stability

7. Formalize template constraints.
8. Refine subtitle display rules for explanatory narration.
9. Improve machine-readable CLI output for workflow systems.

### P3 Later

10. Audio provider abstraction.
11. Background music and loudness normalization.
12. Video clip support in the content zone.

## Execution Log

- Done: voice generation, subtitle export, audio-backed timing, audio mix into final MP4.
- Done: P0.1 input validation layer.
- Done: P0.2 pre-render validation and tool checks.
- Done: P0.3 centralized downgrade rules for node templates and missing presentation data.
- Done: P1.1 content area now keeps a stable panel shell within a branch and only swaps content.
- Done: P1.2 overview now shows current-branch node details in addition to root + level-1 branches.
- Done: P1.3 ending summary card now keeps the middle area informative during outro.
- Done: P2.3 core CLI commands now support `--result-json` for workflow-safe structured outputs.

## Web API Packaging Guidance

Reuse the existing FastAPI app in `web_app.py` instead of adding a second service.

- `POST /api/validate`:
   - input: normalized JSON payload and optional voice manifest
   - output: directly return the same structure as `validate-json --result-json`
- `POST /api/voice`:
   - input: normalized JSON payload and TTS options
   - output: voice manifest path, audio directory, node count
- `POST /api/subtitle`:
   - input: normalized JSON payload and optional voice manifest
   - output: subtitle artifact paths and segment count
- `POST /api/short-video`:
   - input: normalized JSON payload, render options, optional voice manifest or `auto_voice`
   - output: rendered video path, voiced video path, manifest path, validation summary

These endpoints should share one result contract with the CLI so workflow systems can switch between local CLI and HTTP mode without changing downstream parsing.
