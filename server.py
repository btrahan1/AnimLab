"""
AnimLab Web Server (port 5600).
Short-shot AI animation playground for mastering Wan 2.2 5B vs 14B, camera verbs,
Redux framing, instant FFmpeg Post-FX, and multi-shot sequencing.
"""
import json
import mimetypes
import os
import threading
import time
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import engine
import story_engine

HOST = os.environ.get("ANIMLAB_HOST", "127.0.0.1")
PORT = int(os.environ.get("ANIMLAB_PORT", "5600"))
STATIC_DIR = os.path.join(engine.ROOT, "static")

JOBS = {}
JOBS_LOCK = threading.Lock()


def start_job(kind, fn, *args, supports_progress=False, **kwargs):
    jid = f"{kind}_{int(time.time()*1000) % 1000000}"
    job = {"id": jid, "kind": kind, "status": "running", "logs": [], "progress": None, "result": None, "error": None}

    def log_fn(msg):
        line = f"[{time.strftime('%H:%M:%S')}] {msg}"
        print(line, flush=True)
        with JOBS_LOCK:
            job["logs"].append(line)
            if len(job["logs"]) > 200:
                job["logs"] = job["logs"][-200:]

    def progress_fn(done, total, label="", eta_sec=0):
        with JOBS_LOCK:
            job["progress"] = {"done": done, "total": total, "label": label, "eta_sec": round(float(eta_sec), 1)}

    def runner():
        try:
            if supports_progress:
                res = fn(*args, log_fn=log_fn, progress_fn=progress_fn, **kwargs)
            else:
                res = fn(*args, log_fn=log_fn, **kwargs)
            with JOBS_LOCK:
                job["status"] = "done"
                job["result"] = res
        except Exception as e:
            traceback.print_exc()
            log_fn(f"ERROR: {e}")
            with JOBS_LOCK:
                job["status"] = "error"
                job["error"] = str(e)

    with JOBS_LOCK:
        JOBS[jid] = job
    threading.Thread(target=runner, daemon=True).start()
    return jid


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _send_json(self, data, code=200):
        body = json.dumps(data).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self):
        n = int(self.headers.get("Content-Length", "0") or 0)
        return json.loads(self.rfile.read(n).decode("utf-8")) if n > 0 else {}

    def _serve_file(self, path):
        if not os.path.isfile(path):
            self.send_error(404)
            return
        ctype, _ = mimetypes.guess_type(path)
        ctype = ctype or "application/octet-stream"
        size = os.path.getsize(path)
        rng = self.headers.get("Range")
        if rng and rng.startswith("bytes="):
            parts = rng[6:].split("-")
            start = int(parts[0]) if parts[0] else 0
            end = int(parts[1]) if len(parts) > 1 and parts[1] else size - 1
            end = min(end, size - 1)
            length = max(0, end - start + 1)
            self.send_response(206)
            self.send_header("Content-Type", ctype)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.send_header("Content-Length", str(length))
            self.end_headers()
            with open(path, "rb") as f:
                f.seek(start)
                self.wfile.write(f.read(length))
            return
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        with open(path, "rb") as f:
            self.wfile.write(f.read())

    def do_GET(self):
        p = urllib.parse.urlparse(self.path).path
        if p in ("/", "/index.html"):
            return self._serve_file(os.path.join(STATIC_DIR, "index.html"))
        if p.startswith("/cast/"):
            return self._serve_file(os.path.join(engine.SONGS_CAST_DIR, os.path.basename(urllib.parse.unquote(p[6:]))))
        if p.startswith("/frames/"):
            return self._serve_file(os.path.join(engine.FRAMES_DIR, os.path.basename(urllib.parse.unquote(p[8:]))))
        if p.startswith("/takes/"):
            return self._serve_file(os.path.join(engine.TAKES_DIR, os.path.basename(urllib.parse.unquote(p[7:]))))
        if p.startswith("/sequences/"):
            return self._serve_file(os.path.join(engine.SEQ_DIR, os.path.basename(urllib.parse.unquote(p[11:]))))
        if p.startswith("/story_media/"):
            rel = urllib.parse.unquote(p[len("/story_media/"):]).strip("/")
            parts = rel.split("/")
            if len(parts) >= 2:
                return self._serve_file(os.path.join(story_engine.story_dir(parts[0]), os.path.basename(parts[1])))
            return self.send_error(404)

        if p == "/api/state":
            return self._send_json({
                "cast": engine.load_cast(),
                "frames": engine.load_frames(),
                "takes": engine.load_takes(),
                "camera_presets": engine.CAMERA_PRESETS,
                "postfx_grades": {k: v[0] for k, v in engine.POSTFX_GRADES.items()},
                "stories": story_engine.list_stories(),
                "cartoon_styles": story_engine.CARTOON_STYLES,
                "kokoro_voices": story_engine.KOKORO_VOICES,
                "music_list": story_engine.list_music(),
            })
        if p.startswith("/api/stories/"):
            sid = urllib.parse.unquote(p[len("/api/stories/"):]).strip("/")
            try:
                return self._send_json({"story": story_engine.load_story(sid)})
            except FileNotFoundError:
                return self._send_json({"error": "Story not found"}, 404)
        if p.startswith("/api/jobs/"):
            jid = p[len("/api/jobs/"):].strip("/")
            with JOBS_LOCK:
                j = JOBS.get(jid)
                return self._send_json(j) if j else self._send_json({"error": "Job not found"}, 404)
        return self.send_error(404)

    def do_POST(self):
        p = urllib.parse.urlparse(self.path).path
        try:
            body = self._read_json()

            if p == "/api/frame/generate":
                jid = start_job(
                    "frame",
                    engine.generate_keyframe,
                    body.get("prompt", ""),
                    actor_id=body.get("actor_id", ""),
                    ref_strength=float(body.get("ref_strength", 0.0)),
                    seed=body.get("seed") or None,
                )
                return self._send_json({"jobId": jid})

            if p == "/api/frame/upload":
                item = engine.upload_keyframe(body.get("dataUrl", ""), label=body.get("label", "Uploaded Frame"))
                return self._send_json({"frame": item, "frames": engine.load_frames()})

            if p == "/api/animate":
                jid = start_job(
                    "anim",
                    engine.animate_shot,
                    body["frame_file"],
                    body.get("motion_prompt", ""),
                    engine_name=body.get("engine", "wan14"),
                    duration_sec=float(body.get("duration_sec", 3.0)),
                    seed=body.get("seed") or None,
                    closed_mouth=bool(body.get("closed_mouth", True)),
                    stable_geom=bool(body.get("stable_geom", True)),
                    preset=body.get("preset", ""),
                )
                return self._send_json({"jobId": jid})

            if p == "/api/postfx":
                t = engine.apply_postfx(
                    body["take_id"],
                    camera_fx=body.get("camera_fx", "none"),
                    speed=float(body.get("speed", 1.0)),
                    grade=body.get("grade", "none"),
                )
                return self._send_json({"take": t, "takes": engine.load_takes()})

            if p == "/api/sequence":
                res = engine.stitch_sequence(body.get("take_ids", []), transition=body.get("transition", "cut"))
                return self._send_json(res)

            if p == "/api/take/star":
                return self._send_json({"takes": engine.toggle_star(body["take_id"])})

            if p == "/api/take/delete":
                return self._send_json({"takes": engine.delete_take(body["take_id"])})

            # ---- Story Studio (Book Chapter -> Cartoon Episode) ----
            if p == "/api/story/create":
                st = story_engine.create_story(
                    body.get("title", "Untitled Cartoon"),
                    chapter_text=body.get("chapter_text", ""),
                    hero_desc=body.get("hero_desc", ""),
                    style=body.get("style", "classic_2d"),
                    narrator_voice=body.get("narrator_voice", "bm_george"),
                    hero_voice=body.get("hero_voice", "am_puck"),
                    music=body.get("music", "adventure_fantasy.wav"),
                    target_shots=int(body.get("target_shots", 10)),
                )
                return self._send_json({"story": st, "stories": story_engine.list_stories()})

            if p == "/api/story/save":
                st = story_engine.save_story(body)
                return self._send_json({"story": st, "stories": story_engine.list_stories()})

            if p == "/api/story/quick_fill":
                jid = start_job(
                    "quick_story",
                    story_engine.quick_fill_story,
                    body.get("idea", ""),
                    auto_plan=bool(body.get("auto_plan", False)),
                )
                return self._send_json({"jobId": jid})

            if p == "/api/story/import_json":
                st = story_engine.import_story_json(body)
                return self._send_json({"story": st, "stories": story_engine.list_stories()})

            if p == "/api/story/plan":
                st = story_engine.load_story(body["storyId"])
                jid = start_job("story_plan", story_engine.plan_story, st)
                return self._send_json({"jobId": jid})

            if p == "/api/story/gen_frames":
                st = story_engine.load_story(body["storyId"])
                jid = start_job("story_frames", story_engine.gen_all_frames, st, supports_progress=True)
                return self._send_json({"jobId": jid})

            if p == "/api/story/reroll_frame":
                st = story_engine.load_story(body["storyId"])
                sid = body["shotId"]
                for s in st.get("shots", []):
                    if s["id"] == sid:
                        if "frame_prompt" in body: s["frame_prompt"] = body["frame_prompt"]
                        if "motion_prompt" in body: s["motion_prompt"] = body["motion_prompt"]
                        if "narration" in body: s["narration"] = body["narration"]
                        if "dialogue" in body: s["dialogue"] = body["dialogue"]
                        if "shot_type" in body: s["shot_type"] = body["shot_type"]
                story_engine.save_story(st)
                jid = start_job("reroll_shot", story_engine.gen_shot_frame, st, sid, force=True)
                return self._send_json({"jobId": jid})

            if p == "/api/story/build":
                st = story_engine.load_story(body["storyId"])
                jid = start_job("story_build", story_engine.build_episode, st, supports_progress=True)
                return self._send_json({"jobId": jid})

            return self._send_json({"error": "Unknown endpoint"}, 404)
        except Exception as e:
            traceback.print_exc()
            return self._send_json({"error": str(e)}, 500)


if __name__ == "__main__":
    print(f"AnimLab listening on http://{HOST}:{PORT}", flush=True)
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
