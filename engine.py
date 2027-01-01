"""
AnimLab Engine — Short-Shot Local AI Animation Playground (port 5600).

Lets you rapidly iterate on 2-5s animation shots, A/B test Wan 2.2 5B vs Wan 2.2 14B
(4-step split-VRAM), experiment with Flux Redux framing sliders, camera verb presets,
1-second FFmpeg Post-FX (push-in, handheld drift, speed, color grade), and stitch
mini multi-shot sequences.
"""
import base64
import json
import os
import random
import re
import shutil
import subprocess
import time
import urllib.request

ROOT = os.path.dirname(os.path.abspath(__file__))
FRAMES_DIR = os.path.join(ROOT, "frames")
TAKES_DIR = os.path.join(ROOT, "takes")
SEQ_DIR = os.path.join(ROOT, "sequences")
os.makedirs(FRAMES_DIR, exist_ok=True)
os.makedirs(TAKES_DIR, exist_ok=True)
os.makedirs(SEQ_DIR, exist_ok=True)

QMS = os.environ.get("ANIMLAB_QMS_URL", "http://127.0.0.1:4000").rstrip("/")
COMFY = os.environ.get("ANIMLAB_COMFY_URL", "http://192.168.0.17:8188").rstrip("/")
FFMPEG = r"C:\Projects\QwenMovieStudio\node_modules\ffmpeg-static\ffmpeg.exe"
QMS_CACHE = r"C:\Projects\QwenMovieStudio\cache\comfy"
SONGS_CAST_DIR = r"C:\Projects\SongStudio\cast"
SONGS_CAST_JSON = os.path.join(SONGS_CAST_DIR, "cast.json")

TAKES_JSON = os.path.join(TAKES_DIR, "takes.json")
FRAMES_JSON = os.path.join(FRAMES_DIR, "frames.json")

CAMERA_PRESETS = {
    "ambient_still": {
        "label": "Ambient Still (Safe)",
        "prompt": "gentle subtle atmospheric motion, light breeze swaying hair and leaves, soft drifting dust motes, static camera, no zoom, smooth natural motion",
    },
    "dolly_in": {
        "label": "Slow Dolly Forward",
        "prompt": "slow smooth cinematic camera dolly pushing gently forward toward the subject, natural subtle breathing and eye blink, atmospheric depth parallax, smooth filmic motion",
    },
    "slow_pan": {
        "label": "Slow Pan Right",
        "prompt": "smooth slow cinematic camera pan gliding gently to the right across the scene, subtle ambient background motion, steady horizon, filmic motion",
    },
    "walk_away": {
        "label": "Walking Away (Silhouette)",
        "prompt": "subject walks slowly and naturally forward away from the camera down the path, steady natural stride, camera glides slowly behind them, atmospheric lighting, smooth cinematic motion",
    },
    "walk_toward": {
        "label": "Walking Toward Camera",
        "prompt": "subject takes slow confident steps forward toward the camera, natural relaxed posture, warm light catching hair and shoulders, shallow depth of field, smooth cinematic motion",
    },
    "portrait_breathe": {
        "label": "Portrait Breathe & Glance",
        "prompt": "subtle natural breathing, gentle eye blink, soft slight head turn looking warmly toward the camera, hair barely swaying in soft breeze, cinematic portrait motion",
    },
    "kinetic_action": {
        "label": "Kinetic Action Burst",
        "prompt": "dynamic energetic movement, crisp decisive body motion, subtle dramatic camera follow, flying dust and fabric motion, punchy cinematic action",
    },
}

POSTFX_GRADES = {
    "none": ("Clean (Original)", ""),
    "golden_hour": ("Golden Hour Warmth", "eq=contrast=1.06:saturation=1.18,colorbalance=rs=0.06:gs=0.02:bs=-0.06"),
    "cinematic_teal": ("Teal & Amber Cinema", "eq=contrast=1.10:saturation=1.12,colorbalance=rs=0.04:gs=-0.01:bs=0.05:rm=0.03:bm=-0.03"),
    "warm_vintage": ("35mm Warm Vintage", "eq=contrast=1.04:brightness=0.02:saturation=0.92,colorbalance=rs=0.05:gs=0.02:bs=-0.05"),
    "noir": ("High-Contrast Noir", "hue=s=0.15,eq=contrast=1.22:brightness=-0.03"),
}


# ------------------------------------------------------------------ Helpers
def http_json(url, payload=None, timeout=60):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        url, data=data, headers={"Content-Type": "application/json"},
        method="POST" if payload is not None else "GET",
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", errors="replace"))


def download(url, dest):
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    with urllib.request.urlopen(url, timeout=180) as r:
        with open(dest, "wb") as f:
            f.write(r.read())


def run_ffmpeg(args):
    r = subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error"] + args,
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError("ffmpeg failed: %s" % r.stderr[-800:])


def probe_dur(path):
    r = subprocess.run([FFMPEG, "-i", path], capture_output=True, text=True)
    dm = re.search(r"Duration: (\d+):(\d+):(\d+\.\d+)", r.stderr)
    return int(dm.group(1)) * 3600 + int(dm.group(2)) * 60 + float(dm.group(3)) if dm else 0.0


def load_cast():
    if os.path.isfile(SONGS_CAST_JSON):
        try:
            with open(SONGS_CAST_JSON, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return []


def load_frames():
    if os.path.isfile(FRAMES_JSON):
        try:
            with open(FRAMES_JSON, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return []


def save_frames(items):
    with open(FRAMES_JSON, "w", encoding="utf-8") as f:
        json.dump(items, f, indent=2)


def load_takes():
    if os.path.isfile(TAKES_JSON):
        try:
            with open(TAKES_JSON, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return []


def save_takes(items):
    with open(TAKES_JSON, "w", encoding="utf-8") as f:
        json.dump(items, f, indent=2)


# ------------------------------------------------------------------ Keyframes
def generate_keyframe(prompt, actor_id="", ref_strength=0.0, seed=None, log_fn=print):
    seed = int(seed) if seed else random.randint(1000, 99999)
    ref_strength = float(ref_strength or 0.0)
    body = {"prompt": prompt, "width": 1344, "height": 768, "seed": seed}
    actor_name = ""
    if actor_id and ref_strength > 0.01:
        actor = next((a for a in load_cast() if a["id"] == actor_id), None)
        if actor and actor.get("portrait"):
            src = os.path.join(SONGS_CAST_DIR, actor["portrait"])
            if os.path.isfile(src):
                os.makedirs(QMS_CACHE, exist_ok=True)
                rf = f"al_ref_{actor['id']}.png"
                shutil.copyfile(src, os.path.join(QMS_CACHE, rf))
                body["refImageUrl"] = f"/cache/comfy/{rf}"
                body["refStrength"] = ref_strength
                actor_name = actor["name"]

    log_fn(f"[Flux] Generating keyframe (seed={seed}, redux={ref_strength:.2f}, actor={actor_name or 'none'})...")
    r = http_json(QMS + "/api/comfy/frame", body, timeout=420)
    img_url = r.get("imageUrl")
    if not img_url:
        raise RuntimeError(f"Frame generation failed: {r}")

    fid = f"fr_{int(time.time()*1000) % 10000000}"
    fname = f"{fid}.png"
    out_p = os.path.join(FRAMES_DIR, fname)
    download(QMS + img_url, out_p)

    item = {
        "id": fid,
        "file": fname,
        "prompt": prompt,
        "actor_id": actor_id,
        "actor_name": actor_name,
        "ref_strength": ref_strength,
        "seed": seed,
        "created_at": time.time(),
    }
    frames = load_frames()
    frames.insert(0, item)
    save_frames(frames[:60])
    log_fn(f"[Flux] Saved {fname}")
    return item


def upload_keyframe(data_url, label="Uploaded Frame"):
    b64 = data_url.split(",", 1)[1] if "," in data_url else data_url
    fid = f"up_{int(time.time()*1000) % 10000000}"
    fname = f"{fid}.png"
    out_p = os.path.join(FRAMES_DIR, fname)
    with open(out_p, "wb") as f:
        f.write(base64.b64decode(b64))
    item = {
        "id": fid,
        "file": fname,
        "prompt": label,
        "actor_id": "",
        "actor_name": "",
        "ref_strength": 0.0,
        "seed": 0,
        "created_at": time.time(),
    }
    frames = load_frames()
    frames.insert(0, item)
    save_frames(frames[:60])
    return item


# ------------------------------------------------------------------ Animation
def animate_shot(frame_file, motion_prompt, engine_name="wan14", duration_sec=3.0,
                 seed=None, closed_mouth=True, stable_geom=True, preset="", log_fn=print):
    src = os.path.join(FRAMES_DIR, os.path.basename(frame_file))
    if not os.path.isfile(src):
        raise FileNotFoundError(f"Start frame not found: {frame_file}")

    seed = int(seed) if seed else random.randint(1000, 99999)
    duration_sec = max(1.5, min(6.0, float(duration_sec)))
    eng = "wan14" if engine_name == "wan14" else "wan22"

    parts = [motion_prompt.strip()]
    if closed_mouth:
        parts.append("mouth firmly closed, silent, no talking, no lip movement")
    if stable_geom:
        parts.append("consistent anatomy, stable scene geometry, no morphing, no extra limbs")
    full_prompt = ", ".join(p for p in parts if p)

    os.makedirs(QMS_CACHE, exist_ok=True)
    cache_name = f"al_in_{os.path.basename(frame_file)}"
    shutil.copyfile(src, os.path.join(QMS_CACHE, cache_name))

    t0 = time.time()
    log_fn(f"[{eng.upper()}] Animating {frame_file} ({duration_sec:.1f}s, seed={seed})...")
    r = http_json(QMS + "/api/comfy/animate", {
        "imageUrl": f"/cache/comfy/{cache_name}",
        "prompt": full_prompt,
        "durationSec": duration_sec,
        "width": 768,
        "height": 448,
        "seed": seed,
        "engine": eng,
    }, timeout=720)
    furls = r.get("frameUrls")
    if not furls:
        raise RuntimeError(f"Animate failed ({eng}): {r}")

    tid = f"tk_{int(time.time()*1000) % 10000000}"
    fdir = os.path.join(TAKES_DIR, f"_fr_{tid}")
    os.makedirs(fdir, exist_ok=True)
    for i, u in enumerate(furls, 1):
        download(QMS + u, os.path.join(fdir, f"{i:04d}.png"))

    fps = r.get("fps") or 16
    mp4_name = f"{tid}.mp4"
    out_mp4 = os.path.join(TAKES_DIR, mp4_name)
    vf = "scale=768:448:force_original_aspect_ratio=decrease,pad=768:448:(ow-iw)/2:(oh-ih)/2,setsar=1"
    run_ffmpeg([
        "-y", "-framerate", str(fps), "-start_number", "1",
        "-i", os.path.join(fdir, "%04d.png").replace("\\", "/"),
        "-vf", f"fps=25,{vf}",
        "-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p",
        "-movflags", "+faststart", out_mp4,
    ])
    shutil.rmtree(fdir, ignore_errors=True)
    elapsed = round(time.time() - t0, 1)
    actual_dur = round(probe_dur(out_mp4), 2)

    take = {
        "id": tid,
        "file": mp4_name,
        "frame_file": os.path.basename(frame_file),
        "engine": eng,
        "duration_req": duration_sec,
        "duration": actual_dur,
        "frames": len(furls),
        "fps_src": fps,
        "seed": seed,
        "preset": preset,
        "motion_prompt": motion_prompt,
        "closed_mouth": bool(closed_mouth),
        "stable_geom": bool(stable_geom),
        "render_sec": elapsed,
        "starred": False,
        "postfx": None,
        "created_at": time.time(),
    }
    takes = load_takes()
    takes.insert(0, take)
    save_takes(takes)
    log_fn(f"[{eng.upper()}] Done in {elapsed}s -> {mp4_name} ({actual_dur}s, {len(furls)} src frames)")
    return take


# ------------------------------------------------------------------ Post-FX (Instant FFmpeg)
def apply_postfx(take_id, camera_fx="none", speed=1.0, grade="none"):
    takes = load_takes()
    src_take = next((t for t in takes if t["id"] == take_id), None)
    if not src_take:
        raise KeyError(f"Take not found: {take_id}")
    src_mp4 = os.path.join(TAKES_DIR, src_take["file"])
    if not os.path.isfile(src_mp4):
        raise FileNotFoundError(src_mp4)

    speed = max(0.5, min(2.0, float(speed or 1.0)))
    dur = probe_dur(src_mp4)
    out_dur = max(0.5, dur / speed)

    filters = []
    if abs(speed - 1.0) > 0.01:
        filters.append(f"setpts=PTS/{speed:.4f}")

    # Scale up slightly for smooth camera crop moves without black edges
    if camera_fx == "push_in":
        # Smooth 1.00x -> 1.09x center zoom over clip duration
        filters.append(
            f"scale=1536:896,zoompan=z='1+0.09*in/{max(1, int(out_dur*25))}':d=1:"
            f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s=768x448:fps=25"
        )
    elif camera_fx == "pull_out":
        filters.append(
            f"scale=1536:896,zoompan=z='1.09-0.09*in/{max(1, int(out_dur*25))}':d=1:"
            f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s=768x448:fps=25"
        )
    elif camera_fx == "handheld":
        # Subtle organic handheld camera float (tiny 6px sinusoidal sway on 788x460 overscan)
        filters.append(
            "scale=792:462:force_original_aspect_ratio=increase,"
            "crop=768:448:x='12+8*sin(t*2.1)+3*sin(t*4.7)':y='7+5*cos(t*1.7)+2*cos(t*3.9)',fps=25"
        )
    elif camera_fx == "pan_right":
        filters.append(
            f"scale=864:504:force_original_aspect_ratio=increase,"
            f"crop=768:448:x='min(96, 96*t/{out_dur:.2f})':y=28,fps=25"
        )
    else:
        filters.append("fps=25")

    grade_vf = POSTFX_GRADES.get(grade, ("", ""))[1]
    if grade_vf:
        filters.append(grade_vf)
    filters.append("setsar=1")

    tid = f"fx_{int(time.time()*1000) % 10000000}"
    out_name = f"{tid}.mp4"
    out_mp4 = os.path.join(TAKES_DIR, out_name)
    run_ffmpeg([
        "-y", "-i", src_mp4,
        "-vf", ",".join(filters),
        "-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p",
        "-movflags", "+faststart", out_mp4,
    ])

    new_take = dict(src_take)
    new_take["id"] = tid
    new_take["file"] = out_name
    new_take["duration"] = round(probe_dur(out_mp4), 2)
    new_take["starred"] = False
    new_take["postfx"] = {"camera_fx": camera_fx, "speed": speed, "grade": grade, "from": take_id}
    new_take["created_at"] = time.time()
    takes.insert(0, new_take)
    save_takes(takes)
    return new_take


# ------------------------------------------------------------------ Sequence Stitcher
def stitch_sequence(take_ids, transition="cut"):
    takes = {t["id"]: t for t in load_takes()}
    paths = []
    for tid in take_ids:
        t = takes.get(tid)
        if t:
            p = os.path.join(TAKES_DIR, t["file"])
            if os.path.isfile(p):
                paths.append(p)
    if len(paths) < 2:
        raise ValueError("Select at least 2 clips to stitch a sequence")

    sid = f"seq_{int(time.time()*1000) % 10000000}.mp4"
    out_p = os.path.join(SEQ_DIR, sid)

    if transition == "fade":
        # Chain xfade (0.35s crossfade)
        durs = [probe_dur(p) for p in paths]
        inputs = []
        for p in paths:
            inputs += ["-i", p]
        fc = []
        for i in range(len(paths)):
            fc.append(f"[{i}:v]scale=768:448:force_original_aspect_ratio=increase,crop=768:448,fps=25,setsar=1,format=yuv420p[v{i}]")
        cur = "[v0]"
        offset = max(0.2, durs[0] - 0.35)
        for i in range(1, len(paths)):
            nxt = f"[xf{i}]" if i < len(paths) - 1 else "[vout]"
            fc.append(f"{cur}[v{i}]xfade=transition=fade:duration=0.35:offset={offset:.2f}{nxt}")
            cur = nxt
            offset += max(0.2, durs[i] - 0.35)
        run_ffmpeg(["-y"] + inputs + [
            "-filter_complex", ";".join(fc), "-map", "[vout]",
            "-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p",
            "-movflags", "+faststart", out_p,
        ])
    else:
        lst = os.path.join(SEQ_DIR, "_concat.txt")
        with open(lst, "w", encoding="utf-8") as f:
            for p in paths:
                f.write("file '%s'\n" % p.replace("\\", "/"))
        run_ffmpeg([
            "-y", "-f", "concat", "-safe", "0", "-i", lst,
            "-vf", "scale=768:448:force_original_aspect_ratio=increase,crop=768:448,fps=25,setsar=1",
            "-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p",
            "-movflags", "+faststart", out_p,
        ])
    return {"file": sid, "duration": round(probe_dur(out_p), 2), "clips": len(paths)}


def toggle_star(take_id):
    takes = load_takes()
    for t in takes:
        if t["id"] == take_id:
            t["starred"] = not bool(t.get("starred"))
            break
    save_takes(takes)
    return takes


def delete_take(take_id):
    takes = load_takes()
    kept = []
    for t in takes:
        if t["id"] == take_id:
            p = os.path.join(TAKES_DIR, t["file"])
            if os.path.isfile(p):
                os.remove(p)
        else:
            kept.append(t)
    save_takes(kept)
    return kept
