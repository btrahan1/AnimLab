# AnimLab — Short-Shot AI Animation Playground & Cartoon Story Studio

**100% local AI animation studio** running on an EVO-X2 + RTX 5090 — combines a fast **1-Shot Animation Lab** with a full **Book-Chapter-to-Cartoon Story Studio** capable of producing 2-minute (30-shot) narrated & voiced animated episodes in ~45 minutes.

## Two Built-In Modes (`http://127.0.0.1:5600`)

### 1. 🧪 Shot Lab (Rapid Iteration Sandbox)
- **Start Keyframe Stage:** Pull cast members directly from SongStudio (`cast.json`), upload any image, or generate Flux keyframes with a live **Redux Likeness Lock slider (`0.00 – 0.65`)**.
- **Animation Workbench:** A/B test **Wan 2.2 14B (4-step Split-VRAM)** vs **Wan 2.2 5B**, choose `2.0s–5.0s` duration, pick from 7 **Camera Verb Presets**, toggle **Closed-Mouth** & **No-Morph** guards, and lock seeds.
- **A/B Take Wall + Instant Post-FX:** Looping video cards with **`🧬 Clone Recipe`**, 1-second FFmpeg **Post-FX** (*Slow Push-In*, *Pull-Out*, *Handheld Drift*, *Pan*, *Speed 0.75×–1.35×*, *Color Grades*), and a **Mini Sequence Stitcher** (Hard Cut or 0.35s Crossfade).

### 2. 📖 Story Studio (Book Chapter → Animated Cartoon Episode)
- **Paste a Story or Load `.txt`/`.md`:** Define a consistent **Hero Bible** (signature outfit & silhouette for wide shots), pick an Art Style (`Classic 2D Cartoon`, `Warm 3D Storybook`, `Watercolor Anime`, `Cinematic Realistic`), Narrator & Hero **Kokoro TTS** voices, background music, and episode length (`10 / 20 / 30` shots × `3s / 4s / 5s`).
- **Stage 1 — Qwen Showrunner:** Breaks the chapter into ~85% wide **Wan 2.2 14B** physical-action shots + key **Talking** beats with solo-character guards.
- **Stage 2 — Visual Storyboard & Surgical Re-Roll:** Generates all Flux start frames first so you can inspect every shot and re-roll any single frame before committing GPU time.
- **Stage 3 — Checkpointed Episode Build:** Kokoro TTS narration & dialogue, Wan 2.2 14B action clips with zero-freeze smooth pacing, automatic lip-sync routing (**Qwen4 Vision cel-shaded lip-sync** for 2D/Anime; **Sonic** with automatic fallback for 3D Storybook/Realistic), and FFmpeg music-mixed `episode.mp4` export.

## Quick Start

```powershell
# Launch headless + open http://127.0.0.1:5600
wscript C:\Projects\AnimLab\launch_animlab.vbs

# Or run in terminal
python C:\Projects\AnimLab\server.py
```
