"""
AnimLab Story Engine — Book Chapter / Short Story -> Full Animated Cartoon Episode.

Pipeline (all lessons from Cabin in the Woods & SongStudio baked in):
  1. Plan Story (Qwen LLM :8081): breaks a pasted book chapter or story into N shots
     (10 = ~30s, 20 = ~1m, 40 = ~2m), each with wide-action Flux start frame (Redux=0.00,
     consistent Hero signature outfit, explicit solo-character guard), Wan 2.2 14B motion
     verb, optional Kokoro narration, and optional character dialogue ('talking' beat).
  2. Storyboard Preview & Re-Roll: generate all Flux start frames first so you can visually
     inspect every shot and re-roll any twin/pose quirk in 10s BEFORE animating!
  3. Full Checkpointed Build:
     - Kokoro TTS via QMS :4000 (narration + character dialogue)
     - Wan 2.2 14B (3.0s) for every 'action' shot
     - Saturday-Morning Cartoon cel-shaded lip-sync (or Sonic for realistic) for 'talking' shots
     - FFmpeg stitch + soft background music bed + clean episode.mp4 export!
"""
import base64
import io
import json
import math
import os
import random
import re
import shutil
import subprocess
import time
import urllib.parse
import urllib.request
import uuid
import wave
import numpy as np
from PIL import Image, ImageDraw

import engine

STORIES_DIR = os.path.join(engine.ROOT, "stories")
os.makedirs(STORIES_DIR, exist_ok=True)

LLM_URL = os.environ.get("ANIMLAB_LLM_URL", "http://127.0.0.1:8081/v1/chat/completions")
LLM_MODELS_URL = os.environ.get("ANIMLAB_LLM_MODELS", "http://127.0.0.1:8081/v1/models")
MUSIC_DIR = r"C:\Projects\StoryStudio\music"

CARTOON_STYLES = {
    "classic_2d": {
        "label": "Classic 2D Cartoon (Ghibli / Gravity Falls)",
        "tags": "bold clean black ink outlines, vibrant flat cel-shaded classic 2D cartoon animation style, Studio Ghibli and Gravity Falls inspired",
    },
    "storybook_3d": {
        "label": "Warm 3D Storybook (Pixar-like)",
        "tags": "warm storybook 3D animation style, Pixar-like soft cinematic lighting, expressive eyes, rich tactile textures",
    },
    "watercolor_anime": {
        "label": "Hand-Drawn Watercolor Anime",
        "tags": "hand-drawn Japanese storybook anime style, soft watercolor gouache backgrounds, expressive cel-shaded characters, warm golden hour lighting",
    },
    "cinematic_real": {
        "label": "Cinematic Realistic (35mm Film)",
        "tags": "cinematic photorealistic 35mm film still, natural dramatic lighting, shallow depth of field",
    },
}

KOKORO_VOICES = {
    "bm_lewis": "Lewis (Warm Wise British Male — Zen/Master)",
    "bm_george": "George (Warm British Narrator)",
    "bm_daniel": "Daniel (Calm Dignified British Male)",
    "bm_fable": "Fable (Storybook British Male)",
    "am_onyx": "Onyx (Deep Serene American Male)",
    "am_echo": "Echo (Soft Peaceful American Male)",
    "am_adam": "Adam (Deep American Male)",
    "am_michael": "Michael (Friendly Male)",
    "am_puck": "Puck (Playful Young Boy / Male)",
    "am_santa": "Santa (Deep Warm Grandfather Male)",
    "bf_emma": "Emma (Warm British Female Narrator)",
    "bf_isabella": "Isabella (Gentle Storybook Female)",
    "af_heart": "Heart (Warm American Female)",
    "af_bella": "Bella (Bright Young Female)",
    "af_nova": "Nova (Clear Modern Female)",
    "af_sky": "Sky (Soft Airy Female)",
}


def slugify(text):
    s = re.sub(r"[^a-zA-Z0-9]+", "_", (text or "story").strip().lower()).strip("_")
    return s[:48] or f"story_{int(time.time())}"


def story_dir(sid):
    return os.path.join(STORIES_DIR, slugify(sid))


def story_json_path(sid):
    return os.path.join(story_dir(sid), "story.json")


def list_music():
    if not os.path.isdir(MUSIC_DIR):
        return []
    return sorted([f for f in os.listdir(MUSIC_DIR) if f.lower().endswith((".wav", ".mp3"))])


def list_stories():
    out = []
    for name in sorted(os.listdir(STORIES_DIR), reverse=True):
        pj = os.path.join(STORIES_DIR, name, "story.json")
        if os.path.isfile(pj):
            try:
                with open(pj, "r", encoding="utf-8") as f:
                    d = json.load(f)
                out.append({
                    "id": d.get("id", name),
                    "title": d.get("title", name),
                    "shot_count": len(d.get("shots") or []),
                    "has_video": os.path.isfile(os.path.join(STORIES_DIR, name, "episode.mp4")),
                    "updated_at": d.get("updated_at", 0),
                })
            except Exception:
                pass
    out.sort(key=lambda x: x.get("updated_at", 0), reverse=True)
    return out


def load_story(sid):
    pj = story_json_path(sid)
    if not os.path.isfile(pj):
        raise FileNotFoundError(f"Story not found: {sid}")
    with open(pj, "r", encoding="utf-8") as f:
        return json.load(f)


def save_story(story):
    sid = slugify(story.get("id") or story.get("title") or "story")
    story["id"] = sid
    story["updated_at"] = time.time()
    sdir = story_dir(sid)
    os.makedirs(sdir, exist_ok=True)
    with open(story_json_path(sid), "w", encoding="utf-8") as f:
        json.dump(story, f, indent=2)
    return story


def create_story(title, chapter_text="", hero_desc="", style="classic_2d",
                 narrator_voice="bm_george", hero_voice="am_puck",
                 music="adventure_fantasy.wav", target_shots=10, shot_duration=4.0):
    sid = slugify(title)
    if os.path.isfile(story_json_path(sid)):
        sid = f"{sid}_{int(time.time()) % 10000}"
    story = {
        "id": sid,
        "title": title.strip() or "Untitled Cartoon",
        "chapter_text": chapter_text,
        "hero_desc": hero_desc or "a 10-year-old cartoon boy with messy dark brown hair, bright red zip jacket, khaki shorts, white sneakers, and a small brown backpack",
        "style": style,
        "narrator_voice": narrator_voice,
        "hero_voice": hero_voice,
        "music": music,
        "target_shots": int(target_shots),
        "shot_duration": float(shot_duration),
        "shots": [],
        "output_video": "",
    }
    return save_story(story)


def import_story_json(data):
    """Create a Story Studio project directly from a JSON recipe dict."""
    if not isinstance(data, dict):
        raise ValueError("Story JSON must be an object")
    valid_styles = set(CARTOON_STYLES.keys())
    valid_voices = set(KOKORO_VOICES.keys())
    valid_music = set(list_music())

    style = data.get("style", "storybook_3d")
    if style not in valid_styles:
        style = "storybook_3d"
    nv = data.get("narrator_voice", "bm_george")
    if nv != "none" and nv not in valid_voices:
        nv = "bm_george"
    hv = data.get("hero_voice", "am_puck")
    if hv not in valid_voices:
        hv = "am_puck"
    mus = data.get("music", "adventure_fantasy.wav")
    if mus and mus not in valid_music:
        mus = "adventure_fantasy.wav" if "adventure_fantasy.wav" in valid_music else (next(iter(valid_music), ""))

    st = create_story(
        title=str(data.get("title") or "Untitled Story"),
        chapter_text=str(data.get("chapter_text") or data.get("story") or ""),
        hero_desc=str(data.get("hero_desc") or data.get("hero_bible") or ""),
        style=style,
        narrator_voice=nv,
        hero_voice=hv,
        music=mus,
        target_shots=max(4, min(45, int(data.get("target_shots") or 20))),
        shot_duration=float(data.get("shot_duration") or 4.0),
    )
    if isinstance(data.get("shots"), list) and data["shots"]:
        st["shots"] = data["shots"]
        st = save_story(st)
    return st


def quick_fill_story(idea, auto_plan=False, log_fn=print):
    """Turn any freeform user idea into a complete Story Studio JSON recipe via local Qwen."""
    idea = (idea or "").strip()
    if not idea:
        raise ValueError("Enter a story idea first!")
    styles_info = {k: v["label"] for k, v in CARTOON_STYLES.items()}
    music_files = list_music()

    log_fn(f"[QuickStory] Drafting complete story recipe for: {idea[:80]}...")
    sys_p = f"""You are a creative showrunner designing a complete AnimLab Story Studio JSON recipe from a user's idea.

AVAILABLE OPTIONS (use exact keys):
- style: {json.dumps(styles_info)}
- narrator_voice: "none" (use when the user wants NO narration / pure visuals + music) OR one of {json.dumps(KOKORO_VOICES)}
- hero_voice: {json.dumps(KOKORO_VOICES)}
- music: {json.dumps(music_files)}
- target_shots: 10 (~40s), 20 (~1.3 min), or 30 (~2 min)
- shot_duration: 3.0, 4.0, or 5.0 (4.0 is the sweet spot)

RULES:
1. STRICTLY HONOR any art style, tone, shot count, voice, or genre hints in the user's idea (e.g. if they say "no narration" or "silent", set "narrator_voice": "none"; if they say "Cinematic Realistic", pick "cinematic_real"; if they say "Tai Chi / Yoga", pick "zen_tai_chi.wav" and calm voice like "bm_lewis").
2. Make the story genuinely engaging, vivid, and visual — with clear physical action, momentum, stakes, or humor (not dull!), plus 1-2 short punchy quoted dialogue lines if it's a narrative story.
3. Write a crisp, unmistakable "hero_desc" (Hero Bible) with distinctive colors/clothing/features so Flux keeps the hero consistent across every wide shot.
4. Return ONLY valid JSON with these exact keys:
{{
  "title": "Catchy Story Title",
  "style": "classic_2d | storybook_3d | watercolor_anime | cinematic_real",
  "target_shots": 20,
  "shot_duration": 4.0,
  "narrator_voice": "bm_george",
  "hero_voice": "am_puck",
  "music": "adventure_fantasy.wav",
  "hero_desc": "Detailed consistent visual appearance of the hero...",
  "chapter_text": "Full vivid 150-300 word story or routine script..."
}}"""

    raw = _llm_chat(sys_p, f"User Story Idea:\n{idea}", temperature=0.72, max_tokens=2200)
    m = re.search(r"\{.*\}", raw, flags=re.S)
    if not m:
        raise RuntimeError(f"QuickStory did not return JSON: {raw[:300]}")
    recipe = json.loads(m.group(0))
    story = import_story_json(recipe)
    log_fn(f"[QuickStory] Created '{story['title']}' ({story['style']}, {story['target_shots']} shots, {story['narrator_voice']}, {story['music']})")
    if auto_plan:
        story = plan_story(story, log_fn=log_fn)
    return story


def _llm_chat(system_prompt, user_prompt, temperature=0.65, max_tokens=4000):
    model = "local"
    try:
        m = engine.http_json(LLM_MODELS_URL, timeout=10)
        if m.get("data"):
            model = m["data"][0]["id"]
    except Exception:
        pass
    r = engine.http_json(LLM_URL, {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": temperature,
        "max_tokens": max_tokens,
        "chat_template_kwargs": {"enable_thinking": False},
    }, timeout=240)
    txt = r["choices"][0]["message"]["content"]
    txt = re.sub(r"<think>.*?</think>", "", txt, flags=re.S).strip()
    return txt


# ------------------------------------------------------------------ Stage 1: Plan Story
def plan_story(story, log_fn=print):
    n_shots = max(4, min(45, int(story.get("target_shots") or 10)))
    style_tags = CARTOON_STYLES.get(story.get("style", "classic_2d"), CARTOON_STYLES["classic_2d"])["tags"]
    hero = story.get("hero_desc", "").strip()
    chapter = story.get("chapter_text", "").strip()
    if not chapter:
        raise ValueError("Paste a story or book chapter first!")

    log_fn(f"[Showrunner] Breaking chapter into {n_shots} animated shots via Qwen...")
    no_narr = (story.get("narrator_voice") == "none")
    narr_rule = (
        '5. Narration: STRICTLY NO NARRATION! Set "narration": "" (empty string) on EVERY single shot — tell the entire piece purely through visual motion and music.'
        if no_narr else
        '5. Narration: Keep narration crisp and storybook-warm (8-16 words max per narrated shot so it fits cleanly in 3-5 seconds; leave narration empty "" on some shots to let the visuals breathe!).'
    )
    sys_p = f"""You are an acclaimed animation director adapting a short story or book chapter into a {n_shots}-shot animated short film (each shot is ~3 seconds of Wan 2.2 14B real character-in-action animation).

CRITICAL DIRECTING RULES:
1. 80-85% of shots MUST be shot_type="action" — WIDE or MEDIUM-WIDE full-body shots showing characters ACTUALLY DOING THINGS in the world (walking, splashing, climbing, opening doors, picking things up, sitting down, reacting).
2. Only 1-3 key emotional/punchline moments (e.g. a quoted exclamation or finale line) should be shot_type="talking" — a front-facing medium close-up where the hero speaks a short quoted line directly!
3. EVERY frame_prompt MUST include:
   - The EXACT hero appearance whenever the hero is on screen: "{hero}"
   - When only 1 person is in the scene, explicitly include "one single character alone in the scene, solo, no duplicate people" so Flux never draws twins!
   - The exact art style: "{style_tags}"
4. EVERY motion_prompt MUST describe ONE clear physical action matching what is visible in frame_prompt (e.g. "walks steadily across the shallow stream splashing water", "pushes open the wooden door and steps inside").
{narr_rule}
6. Dialogue: Put short quoted character lines in "dialogue" (ONLY on "talking" shots, or short voiceover lines).

Return ONLY a valid JSON array of exactly {n_shots} shot objects:
[
  {{
    "title": "Short 2-4 word shot title",
    "shot_type": "action" | "talking",
    "narration": "Short narrator sentence or empty string",
    "dialogue": "Short spoken character line (for talking shots) or empty string",
    "frame_prompt": "Detailed Flux 16:9 start frame prompt...",
    "motion_prompt": "Single clear Wan 2.2 14B physical action..."
  }}
]"""

    usr_p = f"Title: {story.get('title')}\nHero Bible: {hero}\n\nStory / Book Chapter:\n{chapter[:8000]}"
    raw = _llm_chat(sys_p, usr_p, temperature=0.65, max_tokens=12000)
    m = re.search(r"\[.*\]", raw, flags=re.S)
    if m:
        items = json.loads(m.group(0))
    else:
        # Fallback: salvage any complete JSON objects if response hit token ceiling
        objs = re.findall(r"\{[^{}]*\"frame_prompt\"[^{}]*\}", raw, flags=re.S)
        if not objs:
            raise RuntimeError(f"Showrunner did not return JSON array: {raw[:300]}")
        items = [json.loads(o) for o in objs]

    shots = []
    for idx, it in enumerate(items, 1):
        st = "talking" if str(it.get("shot_type", "")).lower() == "talking" else "action"
        shots.append({
            "idx": idx,
            "id": f"s{idx:02d}",
            "title": (it.get("title") or f"Shot {idx}").strip(),
            "shot_type": st,
            "narration": (it.get("narration") or "").strip(),
            "dialogue": (it.get("dialogue") or "").strip(),
            "frame_prompt": (it.get("frame_prompt") or "").strip(),
            "motion_prompt": (it.get("motion_prompt") or "smooth gentle cartoon animation").strip(),
            "frame_seed": 7000 + idx * 17,
            "anim_seed": 8000 + idx * 17,
            "frame_file": "",
            "clip_file": "",
        })
    story["shots"] = shots
    log_fn(f"[Showrunner] Planned {len(shots)} shots ({sum(1 for s in shots if s['shot_type']=='talking')} talking, {sum(1 for s in shots if s['shot_type']=='action')} action)")
    return save_story(story)


# ------------------------------------------------------------------ Stage 2: Frames
def gen_shot_frame(story, shot_id, force=False, log_fn=print):
    sdir = story_dir(story["id"])
    os.makedirs(sdir, exist_ok=True)
    shot = next((s for s in story.get("shots", []) if s["id"] == shot_id), None)
    if not shot:
        raise KeyError(f"Shot not found: {shot_id}")
    fname = f"{shot_id}_frame.png"
    out_p = os.path.join(sdir, fname)
    if not force and os.path.isfile(out_p) and os.path.getsize(out_p) > 80_000:
        shot["frame_file"] = fname
        return save_story(story)

    seed = random.randint(1000, 99999) if force else int(shot.get("frame_seed") or 7001)
    log_fn(f"[Flux] Rendering {shot_id} ({shot['title']}, seed={seed})...")
    r = engine.http_json(engine.QMS + "/api/comfy/frame", {
        "prompt": shot["frame_prompt"], "width": 1344, "height": 768, "seed": seed,
    }, timeout=420)
    img_url = r.get("imageUrl")
    if not img_url:
        raise RuntimeError(f"Frame failed for {shot_id}: {r}")
    engine.download(engine.QMS + img_url, out_p)
    shot["frame_seed"] = seed
    shot["frame_file"] = fname
    if force:
        # Invalidate old animated clip when frame changes
        old_clip = os.path.join(sdir, f"{shot_id}_clip.mp4")
        if os.path.isfile(old_clip):
            os.remove(old_clip)
        shot["clip_file"] = ""
    return save_story(story)


def gen_all_frames(story, log_fn=print, progress_fn=None):
    shots = story.get("shots", [])
    total = max(1, len(shots))
    t0 = time.time()
    done = 0
    for idx, s in enumerate(shots, 1):
        if progress_fn:
            eta = ((time.time() - t0) / done * (total - done)) if done > 0 else (total - idx + 1) * 10
            progress_fn(done, total, f"Frame {idx}/{total}: {s['title']}", eta)
        story = gen_shot_frame(story, s["id"], force=False, log_fn=log_fn)
        done += 1
    if progress_fn:
        progress_fn(total, total, "All start frames ready!", 0)
    log_fn("[Storyboard] All start frames ready for inspection!")
    return story


# ------------------------------------------------------------------ Stage 3: TTS + Lip-Sync + Wan 14B Build
def _kokoro_tts(text, voice, out_wav, speed=1.02, boy_pitch=False):
    r = engine.http_json(engine.QMS + "/api/tts", {
        "text": text, "voice": voice, "speed": speed,
    }, timeout=60)
    url = r.get("wavUrl") or r.get("audioUrl")
    if not url:
        raise RuntimeError(f"TTS failed: {r}")
    raw = out_wav + ".raw.wav"
    engine.download(engine.QMS + url if url.startswith("/") else url, raw)
    if boy_pitch:
        engine.run_ffmpeg([
            "-y", "-i", raw,
            "-af", "asetrate=24000*1.10,aresample=44100,atempo=0.909,adelay=180|180,apad=pad_dur=0.45",
            "-ac", "2", "-ar", "44100", out_wav
        ])
    else:
        engine.run_ffmpeg([
            "-y", "-i", raw,
            "-af", "aresample=44100,adelay=150|150,apad=pad_dur=0.30",
            "-ac", "2", "-ar", "44100", out_wav
        ])
    if os.path.isfile(raw):
        os.remove(raw)
    return engine.probe_dur(out_wav)


def _detect_mouth_qwen(image_path):
    """Ask local Qwen4 Vision (:8081) for exact normalized mouth center (cx, cy) and width (mw)."""
    try:
        model = "local"
        try:
            m = engine.http_json(LLM_MODELS_URL, timeout=8)
            if m.get("data"):
                model = m["data"][0]["id"]
        except Exception:
            pass
        im = Image.open(image_path).convert("RGB")
        im.thumbnail((512, 512))
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=85)
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        payload = {
            "model": model,
            "messages": [{
                "role": "user",
                "content": [
                    {"type": "text", "text": (
                        "Locate the main speaking character's MOUTH in this cartoon image. "
                        "Return ONLY valid JSON with normalized coordinates in [0.0, 1.0]: "
                        "{\"cx\": 0.50, \"cy\": 0.55, \"mw\": 0.10} "
                        "where (cx, cy) is the exact center of the mouth/lips and mw is the horizontal mouth width as a fraction of image width."
                    )},
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
                ],
            }],
            "response_format": {"type": "json_object"},
            "chat_template_kwargs": {"enable_thinking": False},
            "max_tokens": 120,
            "temperature": 0.1,
        }
        res = engine.http_json(LLM_URL, payload=payload, timeout=30)
        txt = re.sub(r"<think>.*?</think>", "", res["choices"][0]["message"]["content"], flags=re.S).strip()
        m = re.search(r"\{.*\}", txt, flags=re.S)
        d = json.loads(m.group(0)) if m else {}
        cx = max(0.15, min(0.85, float(d.get("cx", 0.50))))
        cy = max(0.20, min(0.85, float(d.get("cy", 0.55))))
        mw = max(0.05, min(0.14, float(d.get("mw", 0.10)) * 0.65))
        return cx, cy, mw
    except Exception:
        return 0.50, 0.55, 0.09


def _upload_to_comfy(local_path, target_name):
    boundary = "----ALBoundary" + uuid.uuid4().hex[:10]
    with open(local_path, "rb") as f:
        fb = f.read()
    mime = "audio/wav" if target_name.lower().endswith(".wav") else "image/png"
    parts = [
        (f'--{boundary}\r\nContent-Disposition: form-data; name="type"\r\n\r\ninput\r\n').encode(),
        (f'--{boundary}\r\nContent-Disposition: form-data; name="overwrite"\r\n\r\ntrue\r\n').encode(),
        (f'--{boundary}\r\nContent-Disposition: form-data; name="image"; filename="{target_name}"\r\nContent-Type: {mime}\r\n\r\n').encode() + fb + b"\r\n",
        (f'--{boundary}--\r\n').encode(),
    ]
    req = urllib.request.Request(
        engine.COMFY + "/upload/image", data=b"".join(parts),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"}, method="POST",
    )
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read().decode("utf-8")).get("name") or target_name


def _render_sonic_lipsync(frame_png, wav_path, out_mp4, prefix="al_talk", seed=2027, log_fn=print):
    """Run Sonic on 5090 for 3D Storybook / Cinematic Realistic talking shots."""
    dur = max(1.0, engine.probe_dur(wav_path))
    img_in = _upload_to_comfy(frame_png, f"{prefix}.png")
    wav_in = _upload_to_comfy(wav_path, f"{prefix}.wav")
    try:
        engine.http_json(engine.COMFY + "/free", {"unload_models": True, "free_memory": True}, timeout=20)
    except Exception:
        pass
    time.sleep(0.4)
    wf = {
        "1": {"class_type": "LoadImage", "inputs": {"image": img_in}},
        "2": {"class_type": "LoadAudio", "inputs": {"audio": wav_in}},
        "3": {"class_type": "SONICNativeLoader",
              "inputs": {"svd_checkpoint": "svd_xt_1_1.safetensors", "sonic_unet": "unet.pth",
                         "ip_audio_scale": 1.15, "dtype": "fp16"}},
        "4": {"class_type": "SONICNativePreData",
              "inputs": {"clip_vision": ["3", 2], "vae": ["3", 1], "audio": ["2", 0],
                         "image": ["1", 0], "min_resolution": 384, "duration": float(dur)}},
        "5": {"class_type": "SONICNativeSampler",
              "inputs": {"model": ["3", 0], "sonic_data": ["4", 0], "seed": int(seed), "steps": 12,
                         "dynamic_scale": 1.1, "fps": 12.5, "appearance_guidance": 2.0,
                         "audio_guidance": 7.5, "strength": 1.0}},
        "6": {"class_type": "VAEDecode", "inputs": {"samples": ["5", 0], "vae": ["3", 1]}},
        "7": {"class_type": "CreateVideo", "inputs": {"images": ["6", 0], "fps": 12.5}},
        "8": {"class_type": "SaveVideo",
              "inputs": {"video": ["7", 0], "filename_prefix": prefix,
                         "format": "mp4", "codec": "h264"}},
    }
    pid = engine.http_json(engine.COMFY + "/prompt", {"prompt": wf}, timeout=30)["prompt_id"]
    log_fn(f"[Sonic] Queued {prefix} ({dur:.2f}s, {pid[:8]})...")
    deadline = time.time() + 360
    items = None
    while time.time() < deadline:
        time.sleep(2)
        entry = engine.http_json(f"{engine.COMFY}/history/{pid}", timeout=20).get(pid)
        if not entry:
            continue
        st = entry.get("status") or {}
        if st.get("status_str") == "error":
            raise RuntimeError(f"Sonic rejected face/audio: {str(st.get('messages'))[:240]}")
        for no in (entry.get("outputs") or {}).values():
            for k in ("videos", "gifs", "images"):
                if no.get(k):
                    items = no[k]
                    break
            if items:
                break
        if items:
            break
    if not items:
        raise TimeoutError(f"Sonic timed out on {prefix}")
    m = items[0]
    qs = urllib.parse.urlencode({"filename": m["filename"], "subfolder": m.get("subfolder", ""), "type": m.get("type", "output")})
    raw_mp4 = out_mp4 + ".sonic_raw.mp4"
    engine.download(engine.COMFY + "/view?" + qs, raw_mp4)
    engine.run_ffmpeg([
        "-y", "-i", raw_mp4,
        "-vf", "scale=768:448:force_original_aspect_ratio=increase,crop=768:448,fps=25,setsar=1",
        "-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p", out_mp4,
    ])
    if os.path.isfile(raw_mp4):
        os.remove(raw_mp4)
    return engine.probe_dur(out_mp4)


def _render_cartoon_lipsync(frame_png, wav_path, out_mp4):
    """Saturday-Morning Cartoon cel-shaded mouth lip-sync using Qwen4 Vision exact mouth locator."""
    im = Image.open(frame_png).convert("RGBA")
    W, H = im.size
    cx_n, cy_n, mw_n = _detect_mouth_qwen(frame_png)
    cx, cy, mw = cx_n * W, cy_n * H, mw_n * W

    with wave.open(wav_path, "rb") as w:
        sr, nch = w.getframerate(), w.getnchannels()
        raw = w.readframes(w.getnframes())
    audio = np.frombuffer(raw, dtype=np.int16).astype(np.float64) / 32768.0
    if nch > 1:
        audio = audio.reshape(-1, nch).mean(axis=1)
    dur = max(1.0, len(audio) / sr)
    fps = 25
    n_frames = int(round(dur * fps))
    hop = max(1, len(audio) // n_frames)
    amps = [float(np.sqrt(np.mean(audio[i*hop:(i+1)*hop]**2))) for i in range(n_frames)]
    max_a = max(amps) + 1e-9
    norm_a = [a / max_a for a in amps]

    fdir = out_mp4 + "_frames"
    os.makedirs(fdir, exist_ok=True)
    for i in range(n_frames):
        frame = im.copy()
        level = norm_a[i]
        if level >= 0.14:
            rx = max(10.0, mw * (0.42 + 0.12 * level))
            ry = max(5.0, mw * (0.14 if level < 0.36 else (0.24 if level < 0.68 else 0.34)))
            top_y = cy - ry * 0.15
            bot_y = top_y + ry * 2.0
            pad = 8
            w_box = int(math.ceil(rx * 2 + pad * 2))
            h_box = int(math.ceil((bot_y - top_y) + pad * 2))
            ox = int(round(cx - rx - pad))
            oy = int(round(top_y - pad))

            mask = Image.new("L", (w_box, h_box), 0)
            mdraw = ImageDraw.Draw(mask)
            m_rect = [pad, pad, w_box - pad, h_box - pad]
            mdraw.rounded_rectangle(m_rect, radius=max(4, int(ry * 0.72)), fill=255)
            mdraw.rectangle([pad + int(rx * 0.18), pad, w_box - pad - int(rx * 0.18), pad + int(ry * 0.45)], fill=255)

            interior = Image.new("RGBA", (w_box, h_box), (0, 0, 0, 0))
            idraw = ImageDraw.Draw(interior)
            idraw.rectangle([0, 0, w_box, h_box], fill=(78, 20, 30, 255))
            if level >= 0.34:
                idraw.ellipse([pad + int(rx * 0.25), pad + int(ry * 1.1), w_box - pad - int(rx * 0.25), h_box - pad + 4],
                              fill=(228, 118, 130, 255))
            idraw.rectangle([pad, pad, w_box - pad, pad + max(4, int(ry * 0.42))], fill=(252, 250, 246, 255))
            clipped = Image.composite(interior, Image.new("RGBA", (w_box, h_box), (0, 0, 0, 0)), mask)
            frame.alpha_composite(clipped, (ox, oy))
            fdraw = ImageDraw.Draw(frame)
            fdraw.rounded_rectangle([ox + pad, oy + pad, ox + w_box - pad, oy + h_box - pad],
                                    radius=max(4, int(ry * 0.72)), outline=(28, 20, 18, 255), width=4)

        bob = int(round(2.0 * math.sin(i * 0.5) * min(1.0, level * 2.0 + 0.12)))
        out_im = frame.convert("RGB").resize((768, 448), Image.LANCZOS)
        if bob != 0:
            shifted = Image.new("RGB", (768, 448), (35, 28, 24))
            shifted.paste(out_im, (0, bob))
            out_im = shifted
        out_im.save(os.path.join(fdir, f"{i+1:04d}.png"))

    engine.run_ffmpeg([
        "-y", "-framerate", "25", "-start_number", "1",
        "-i", os.path.join(fdir, "%04d.png").replace("\\", "/"),
        "-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p", out_mp4
    ])
    shutil.rmtree(fdir, ignore_errors=True)
    return dur


def build_episode(story, log_fn=print, progress_fn=None):
    sdir = story_dir(story["id"])
    os.makedirs(sdir, exist_ok=True)
    shots = story.get("shots") or []
    if not shots:
        raise RuntimeError("Plan your story shots first!")

    # 1. Ensure all Flux start frames exist
    for s in shots:
        story = gen_shot_frame(story, s["id"], force=False, log_fn=log_fn)

    narr_voice = story.get("narrator_voice") or "bm_george"
    hero_voice = story.get("hero_voice") or "am_puck"
    is_boy = hero_voice == "am_puck"

    # 2. Generate per-shot clips + audio tracks
    shot_clips = []
    audio_events = []  # (start_sec, wav_path, vol, end_sec)
    cursor = 0.0
    total = len(shots)
    rendered_times = []

    for idx, s in enumerate(shots, 1):
        sid = s["id"]
        frame_p = os.path.join(sdir, s["frame_file"])
        clip_name = f"{sid}_clip.mp4"
        clip_p = os.path.join(sdir, clip_name)

        if progress_fn:
            # Estimate ETA from rolling average of non-cached shots
            remaining_uncached = sum(
                1 for rem in shots[idx - 1:]
                if not (os.path.isfile(os.path.join(sdir, f"{rem['id']}_clip.mp4"))
                        and os.path.getsize(os.path.join(sdir, f"{rem['id']}_clip.mp4")) > 60_000)
            )
            avg_s = (sum(rendered_times) / len(rendered_times)) if rendered_times else 92.0
            eta = remaining_uncached * avg_s
            progress_fn(idx - 1, total, f"Shot {idx}/{total}: {s['title']}", eta)

        # Generate TTS if narration or dialogue present
        shot_wav = None
        tts_dur = 0.0
        if s["shot_type"] == "talking" and s.get("dialogue"):
            shot_wav = os.path.join(sdir, f"{sid}_dial.wav")
            tts_dur = _kokoro_tts(s["dialogue"], hero_voice, shot_wav, speed=1.02, boy_pitch=is_boy)
            log_fn(f"[TTS] {sid} dialogue ({tts_dur:.2f}s): {s['dialogue'][:40]}")
        elif narr_voice != "none" and s.get("narration"):
            shot_wav = os.path.join(sdir, f"{sid}_narr.wav")
            tts_dur = _kokoro_tts(s["narration"], narr_voice, shot_wav, speed=1.03, boy_pitch=False)
            log_fn(f"[TTS] {sid} narration ({tts_dur:.2f}s): {s['narration'][:40]}")

        # Animate shot (cached if already rendered!)
        shot_t0 = time.time()
        did_render = False
        if not (os.path.isfile(clip_p) and os.path.getsize(clip_p) > 60_000):
            did_render = True
            if s["shot_type"] == "talking" and shot_wav:
                use_sonic = story.get("style") in ("storybook_3d", "cinematic_real")
                if use_sonic:
                    try:
                        log_fn(f"[Sonic] Rendering {sid} 3D/realistic lip-sync ({tts_dur:.2f}s)...")
                        _render_sonic_lipsync(frame_p, shot_wav, clip_p, prefix=f"al_{story['id']}_{sid}",
                                              seed=int(s.get("anim_seed") or 2027), log_fn=log_fn)
                    except Exception as e:
                        # Native 3D/realistic Wan 2.2 14B talking fallback (never slap a flat 2D mouth on 3D!)
                        log_fn(f"[Sonic] Non-human/skipped face on {sid} -> using native 3D Wan14 talking animation")
                        os.makedirs(engine.QMS_CACHE, exist_ok=True)
                        cname = f"al_st_{story['id']}_{sid}.png"
                        shutil.copyfile(frame_p, os.path.join(engine.QMS_CACHE, cname))
                        talk_mp = (
                            f"{s['motion_prompt']}, character speaking cheerfully with expressive face, "
                            "mouth moving naturally as they talk, gentle head nod and eye blink, "
                            "consistent anatomy, stable scene geometry, smooth cinematic animation"
                        )
                        req_dur = min(5.0, max(3.0, tts_dur))
                        r = engine.http_json(engine.QMS + "/api/comfy/animate", {
                            "imageUrl": f"/cache/comfy/{cname}",
                            "prompt": talk_mp, "durationSec": req_dur,
                            "width": 768, "height": 448,
                            "seed": int(s.get("anim_seed") or 8001), "engine": "wan14",
                        }, timeout=720)
                        furls = r.get("frameUrls")
                        if not furls:
                            raise RuntimeError(f"Wan14 talking fallback failed on {sid}: {r}")
                        fdir = os.path.join(sdir, f"_fr_{sid}")
                        os.makedirs(fdir, exist_ok=True)
                        for i, u in enumerate(furls, 1):
                            engine.download(engine.QMS + u, os.path.join(fdir, f"{i:04d}.png"))
                        fps = r.get("fps") or 16
                        vf = "scale=768:448:force_original_aspect_ratio=decrease,pad=768:448:(ow-iw)/2:(oh-ih)/2,setsar=1"
                        engine.run_ffmpeg([
                            "-y", "-framerate", str(fps), "-start_number", "1",
                            "-i", os.path.join(fdir, "%04d.png").replace("\\", "/"),
                            "-vf", f"fps=25,{vf}",
                            "-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p", clip_p
                        ])
                        shutil.rmtree(fdir, ignore_errors=True)
                else:
                    log_fn(f"[LipSync] Rendering {sid} cartoon lip-sync ({tts_dur:.2f}s)...")
                    _render_cartoon_lipsync(frame_p, shot_wav, clip_p)
            else:
                os.makedirs(engine.QMS_CACHE, exist_ok=True)
                cname = f"al_st_{story['id']}_{sid}.png"
                shutil.copyfile(frame_p, os.path.join(engine.QMS_CACHE, cname))
                full_mp = (
                    f"{s['motion_prompt']}, mouth firmly closed, silent, no talking, "
                    "consistent anatomy, stable scene geometry, no morphing, no extra limbs"
                )
                base_dur = float(story.get("shot_duration") or 4.0)
                req_dur = min(5.0, max(base_dur, tts_dur))
                log_fn(f"[Wan14] Animating {sid} ({s['title']}, {req_dur:.1f}s)...")
                r = engine.http_json(engine.QMS + "/api/comfy/animate", {
                    "imageUrl": f"/cache/comfy/{cname}",
                    "prompt": full_mp,
                    "durationSec": req_dur,
                    "width": 768, "height": 448,
                    "seed": int(s.get("anim_seed") or 8001),
                    "engine": "wan14",
                }, timeout=720)
                furls = r.get("frameUrls")
                if not furls:
                    raise RuntimeError(f"Wan14 failed on {sid}: {r}")
                fdir = os.path.join(sdir, f"_fr_{sid}")
                os.makedirs(fdir, exist_ok=True)
                for i, u in enumerate(furls, 1):
                    engine.download(engine.QMS + u, os.path.join(fdir, f"{i:04d}.png"))
                fps = r.get("fps") or 16
                vf = "scale=768:448:force_original_aspect_ratio=decrease,pad=768:448:(ow-iw)/2:(oh-ih)/2,setsar=1"
                engine.run_ffmpeg([
                    "-y", "-framerate", str(fps), "-start_number", "1",
                    "-i", os.path.join(fdir, "%04d.png").replace("\\", "/"),
                    "-vf", f"fps=25,{vf}",
                    "-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p", clip_p
                ])
                shutil.rmtree(fdir, ignore_errors=True)
        else:
            log_fn(f"[Cache] {clip_name} already rendered")

        if did_render:
            rendered_times.append(time.time() - shot_t0)

        s["clip_file"] = clip_name
        cdur = engine.probe_dur(clip_p)
        # ZERO-FREEZE: if narration is slightly longer than clip, smoothly slow-mo stretch (up to 1.22x) instead of freezing last frame!
        final_clip = clip_p
        if s["shot_type"] == "action" and tts_dur > cdur + 0.15:
            stretch = min(1.22, (tts_dur + 0.08) / max(0.5, cdur))
            stretched_p = os.path.join(sdir, f"_{sid}_smooth.mp4")
            engine.run_ffmpeg([
                "-y", "-i", clip_p,
                "-vf", f"setpts=PTS*{stretch:.4f},fps=25",
                "-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p", stretched_p
            ])
            final_clip = stretched_p
            cdur = engine.probe_dur(final_clip)

        shot_clips.append(final_clip)
        if shot_wav:
            # Ensure voice clips never collide with previous narration
            last_end = audio_events[-1][3] if audio_events else 0.0
            start_at = max(cursor + 0.05, last_end + 0.15)
            audio_events.append((start_at, shot_wav, 1.25 if s["shot_type"] == "talking" else 1.18, start_at + tts_dur))
        cursor += cdur
        save_story(story)

    # 3. Concat all video clips
    lst = os.path.join(sdir, "_episode_list.txt")
    with open(lst, "w", encoding="utf-8") as f:
        for p in shot_clips:
            f.write("file '%s'\n" % p.replace("\\", "/"))
    silent_ep = os.path.join(sdir, "_episode_silent.mp4")
    engine.run_ffmpeg([
        "-y", "-f", "concat", "-safe", "0", "-i", lst,
        "-vf", "scale=768:448:force_original_aspect_ratio=increase,crop=768:448,fps=25,setsar=1",
        "-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p", silent_ep
    ])
    total_dur = engine.probe_dur(silent_ep)

    # 4. Mix narration/dialogue + cozy background music bed
    out_ep = os.path.join(sdir, "episode.mp4")
    mus_file = os.path.join(MUSIC_DIR, story.get("music") or "adventure_fantasy.wav")
    inputs = ["-i", silent_ep]
    fc = []
    mix_in = ""
    n_mix = 0

    if os.path.isfile(mus_file):
        inputs += ["-stream_loop", "-1", "-i", mus_file]
        fc.append(f"[1:a]atrim=0:{total_dur:.2f},aresample=44100,aformat=channel_layouts=stereo,volume=0.14,afade=t=in:st=0:d=1.0,afade=t=out:st={max(0.5, total_dur-1.8):.2f}:d=1.8[mus]")
        mix_in += "[mus]"
        n_mix += 1
        idx_base = 2
    else:
        inputs += ["-f", "lavfi", "-i", f"anullsrc=r=44100:cl=stereo:d={total_dur:.2f}"]
        fc.append("[1:a]acopy[mus]")
        mix_in += "[mus]"
        n_mix += 1
        idx_base = 2

    for k, (st_s, wp, vol, _end_s) in enumerate(audio_events):
        in_i = idx_base + k
        inputs += ["-i", wp]
        ms = int(st_s * 1000)
        fc.append(f"[{in_i}:a]aresample=44100,aformat=channel_layouts=stereo,volume={vol:.2f},adelay={ms}|{ms}[v{in_i}]")
        mix_in += f"[v{in_i}]"
        n_mix += 1

    fc.append(f"{mix_in}amix=inputs={n_mix}:duration=first:normalize=0,alimiter=limit=0.95[aout]")
    log_fn(f"[Mux] Mixing {len(audio_events)} voice clips + music -> episode.mp4 ({total_dur:.1f}s)...")
    engine.run_ffmpeg([
        "-y", *inputs,
        "-filter_complex", ";".join(fc),
        "-map", "0:v", "-map", "[aout]",
        "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
        "-t", f"{total_dur:.2f}", "-movflags", "+faststart", out_ep
    ])
    story["output_video"] = "episode.mp4"
    if progress_fn:
        progress_fn(total, total, f"Episode complete ({total_dur:.1f}s)!", 0)
    log_fn(f"[Episode] COMPLETE! {total_dur:.1f}s -> episode.mp4")
    return save_story(story)
