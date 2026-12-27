# Sutra — Agentic AI Live Computer Tutor (Windows)

[![Tests](https://github.com/rfhimanshu/sutra/actions/workflows/tests.yml/badge.svg)](https://github.com/rfhimanshu/sutra/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-orange.svg)](LICENSE)

A lightweight, privacy-first **Windows desktop AI tutor** that teaches real complex software (starting with **Adobe Photoshop**) through app-scoped live observation, 3-zone UI change detection, real-time voice conversation, mistake tracking, and visual region highlighting — implemented per **SPEC-001**.

## Highlights

- **Floating Always-on-Top Companion (`390 × 580`)** — docks cleanly beside Photoshop with mini-pill collapse (`—` / `▢`), visual step progress dots, **`Show Me`** click-through highlight overlay, and a collapsible **Details / Demo / Debug** drawer.
- **Smooth Live Voice + Captions (`gemini-4-live`)** — bidirectional 16 kHz / 24 kHz audio, live input/output captions, auto-greeting on connect, live EN ↔ HI switching, mic RMS level meter, **Mute**, **Hold-to-Talk (`Space`)**, **Speaker Guard**, instant barge-in with tail fade-out, and bounded auto-reconnect.
- **Genuine Agent Loop (12 SPEC-001 Tools)** — `get_lesson_state`, `get_learner_state`, `record_observation`, `record_mistake`, `update_mastery`, `mark_step_complete`, `request_observation`, `change_difficulty`, `highlight_region`, `repeat_instruction`, `advance_lesson`, `pause_tutor` backed by local SQLite.
- **Privacy & Cost Control** — captures *only* the authorized Photoshop window in memory (never saves screenshots to disk), detects changes across 3 zones (`toolbar`, `options_bar`, `canvas`), and enforces cooldowns and frame caps.
- **Offline Ready** — includes built-in offline demo/verification mode (with negation guard & question-vs-action routing) plus a pluggable local **`OllamaLocalVision` (`qwen2.5vl:3b`)** adapter on `127.0.0.1:11434`.

## Architecture

```text
Adobe Photoshop (authorized HWND only)
   ↓
Windows app-scoped capture (mss + Win32 DPI-aware bounds, in-memory only)
   ↓
3-Zone Change Detector (toolbar | options_bar | canvas + cooldown + frame cap)
   ↓
Gemini Live (gemini-4-live, audio + live captions)  OR  Local Ollama (qwen2.5vl:3b)
   ↓
Educational Agent (12 SPEC-001 tools + confidence hedging + SQLite state)
   ↓
Click-through Highlight Overlay + Floating Companion UI (EN / HI)
```

## Quick Start (Windows 10/11)

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
# Add your GEMINI_API_KEY in .env (optional — works offline without it)
.\launch.ps1
```

## Tests

```powershell
pytest tests -v
```

## Contributing & License

See [CONTRIBUTING.md](CONTRIBUTING.md). Released under the [MIT License](LICENSE).
