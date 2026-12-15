"""One-command clipper for a self-hosted OpenShorts.

Runs INSIDE the backend container (clip.ps1 pipes it in). Steps:
  1. submit the URL to the local API (or reuse the job of an earlier run) and wait
  2. find where the STREAMER changes inside the windows the model picked
     (overlay persistence, see same_streamer); plain gameplay cuts are ignored
  3. recut every clip so it sits inside one streamer's stretch, TRACK framing
  4. bold karaoke captions (preset "hormozi")
  5. copy only the finished files to clips/<name>_final/
  6. check each clip: one streamer across samples every 2 s, plus a contact sheet
"""
import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

import cv2
import numpy as np

try:  # the app reads LLM_BASE_URL / LLM_MODEL from .env, not the container env
    from dotenv import load_dotenv
    load_dotenv("/app/.env")
except ImportError:
    pass

API ="http://localhost:8000"
OUT = "/app/output"
# OpenShorts deletes every non-dot folder in output/ after JOB_RETENTION_SECONDS,
# so the work state lives in a dot folder (skipped by the sweep) and finished
# clips go to /app/clips (= %USERPROFILE%\openshorts\clips, mounted by
# docker-compose.override.yml), which the sweep never sees.
WORK = os.path.join(OUT, ".clipwork")
FINALS = "/app/clips"
FONT = "/app/fonts/Anton-Regular.ttf"

# Streamer-change detection (measured on the GTA compilation, 15 streamer
# changes and 13 same-streamer cuts: changes scored 0.05-0.14, same-streamer
# cuts 0.35-0.98).
SIG_W, SIG_H = 160, 90
STATIC_STD = 6.0          # gray levels: a pixel this steady across a scene is overlay
MATCH_DIFF = 25           # per-channel difference still counted as the same overlay
SAME_THRESHOLD = 0.25
SMALL_MASK = 0.008        # fraction of the frame: below this a scene has no overlay
FLASH = 0.8               # scenes shorter than this (flashes, transitions) are skipped
EDGE = 0.08               # seconds kept clear of a streamer change
CAPTION_PRESET = "hormozi"


def log(msg):
    print(msg, flush=True)


# ------------------------------------------------------------------ HTTP ----
def api(method, path, body=None, timeout=3600):
    data = None
    headers = {}
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(API + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")[:500]
        raise RuntimeError(f"{method} {path} -> HTTP {e.code}: {detail}")


# --------------------------------------------------------------- helpers ----
def ascii_slug(text, words=5, maxlen=48):
    t = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode()
    t = re.sub(r"[^A-Za-z0-9]+", " ", t).strip().lower().split()
    s = "_".join(t[:words])[:maxlen].strip("_")
    return s or "clip"


def safe(text):
    return unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode()


def url_key(url, start, end):
    u = urllib.parse.urlparse(url)
    q = urllib.parse.parse_qs(u.query)
    if "v" in q:
        key = "yt_" + q["v"][0]
    elif "youtu.be" in u.netloc:
        key = "yt_" + u.path.strip("/")
    elif "twitch.tv" in u.netloc:
        m = re.search(r"/videos/(\d+)", u.path)
        c = re.search(r"/clip/([^/?]+)", u.path) or (re.search(r"^/([^/?]+)$", u.path) if "clips." in u.netloc else None)
        key = ("twitch_vod_" + m.group(1)) if m else ("twitch_clip_" + c.group(1)) if c else "twitch_" + ascii_slug(u.path)
    else:
        key = ascii_slug(u.netloc + u.path, words=8)
    if start is not None or end is not None:
        key += f"_{int(start or 0)}-{int(end) if end is not None else 'end'}"
    return re.sub(r"[^A-Za-z0-9_\-]", "_", key)[:80]


def parse_time(v):
    if v is None or v == "":
        return None
    parts = [float(p) for p in str(v).split(":")]
    sec = 0.0
    for p in parts:
        sec = sec * 60 + p
    return sec


def ffprobe_duration(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                          "-of", "csv=p=0", path], capture_output=True, text=True).stdout
    try:
        return float(out.strip())
    except ValueError:
        return None


# ------------------------------------------------------------- 1. submit ----
def submit_and_wait(args, state, key):
    job = state.get("job_id")
    if job:
        try:
            st = api("GET", f"/api/status/{job}", timeout=60)
        except RuntimeError:
            st = None
        if st and st.get("status") == "completed" and metadata_path(job):
            log(f"[1/6] Reusing finished job {job} from an earlier run.")
            return job
        if st and st.get("status") in ("queued", "processing"):
            log(f"[1/6] Job {job} from an earlier run is still {st['status']}; waiting for it.")
            return wait_job(job)
        log("[1/6] Earlier job is gone or failed; submitting again.")
    body = {"url": args.url, "acknowledged": True, "layouts": ["none"],
            "clip_min_seconds": max(5, int(args.min)),
            "clip_max_seconds": max(int(args.max), int(args.min) + 5)}
    if args.clips:
        body["target_clips"] = max(1, min(15, args.clips))
    if args.start is not None:
        body["source_start"] = args.start
    if args.end is not None:
        body["source_end"] = args.end
    r = api("POST", "/api/process", body, timeout=600)
    if r.get("needs_confirmation"):
        log(f"      Source is below the 720p quality gate ({r.get('quality_check')}); continuing anyway.")
        body["force_low_quality"] = True
        r = api("POST", "/api/process", body, timeout=600)
    job = r.get("job_id")
    if not job:
        raise RuntimeError(f"OpenShorts did not return a job id: {r}")
    state["job_id"] = job
    save_state(key, state)
    log(f"[1/6] Submitted. Job {job}. Processing takes about 1 min per min of video on a laptop CPU.")
    return wait_job(job)


def wait_job(job):
    t0 = time.time()
    last = 0
    while True:
        st = api("GET", f"/api/status/{job}", timeout=120)
        s = st.get("status")
        if s == "completed":
            log(f"      OpenShorts finished in {(time.time() - t0) / 60:.1f} min.")
            return job
        if s == "failed":
            tail = [safe(x) for x in (st.get("logs") or [])[-8:]]
            raise RuntimeError("OpenShorts job failed:\n  " + "\n  ".join(tail))
        if time.time() - last > 60:
            logs = st.get("logs") or []
            line = safe(logs[-1])[:110] if logs else ""
            log(f"      ...{s}, {(time.time() - t0) / 60:.0f} min: {line}")
            last = time.time()
        time.sleep(15)


def metadata_path(job):
    files = glob.glob(os.path.join(OUT, job, "*_metadata.json"))
    return files[0] if files else None


def source_path(job):
    d = os.path.join(OUT, job)
    cands = [f for f in glob.glob(os.path.join(d, "*.mp4"))
             if "_clip_" not in os.path.basename(f)
             and not os.path.basename(f).startswith(("subtitled_", "temp_", "recut_"))]
    return max(cands, key=os.path.getsize) if cands else None


# ------------------------------------------------- 2. streamer changes -----
def scene_cuts(path, start, end, thr=0.30):
    cmd = ["ffmpeg", "-hide_banner", "-nostats", "-ss", f"{start:.3f}", "-to", f"{end:.3f}",
           "-i", path, "-vf", f"scale=320:-1,select=gt(scene\\,{thr}),showinfo", "-an", "-f", "null", "-"]
    err = subprocess.run(cmd, capture_output=True, text=True).stderr
    return [start + float(x) for x in re.findall(r"pts_time:([0-9.]+)", err)]


def grab(cap, t):
    cap.set(cv2.CAP_PROP_POS_MSEC, max(0.0, t) * 1000.0)
    ok, fr = cap.read()
    if not ok:
        return None
    return cv2.resize(fr, (SIG_W, SIG_H), interpolation=cv2.INTER_AREA).astype(np.int16)


def signature(cap, times):
    fs = [f for f in (grab(cap, t) for t in times) if f is not None]
    if len(fs) < 2:
        return None
    st = np.stack(fs)
    static = st.mean(axis=3).std(axis=0) < STATIC_STD
    return static, np.median(st, axis=0)


def scene_signature(cap, a, b, n=6):
    pad = min(0.15, (b - a) / 4)
    return signature(cap, np.linspace(a + pad, b - pad, n))


def same_streamer(sa, sb):
    """Overlay persistence: a streamer's facecam frame, room background, chat
    box and alerts stay put through gameplay cuts; a different streamer's
    overlay sits elsewhere or looks different. Returns (same?, score)."""
    ma, meda = sa
    mb, medb = sb
    small = SMALL_MASK * SIG_W * SIG_H
    na, nb = int(ma.sum()), int(mb.sum())
    if na < small and nb < small:
        return True, None            # no overlay on either side: a plain cut
    if (na < small) != (nb < small):
        return False, 0.0            # an overlay appeared or vanished
    close = np.abs(meda - medb).max(axis=2) < MATCH_DIFF
    score = float((ma & mb & close).sum()) / min(na, nb)
    return score >= SAME_THRESHOLD, score


def streamer_segments(cap, src, w0, w1):
    """Split [w0, w1] into stretches that each show one streamer."""
    cuts = [c for c in scene_cuts(src, max(0.0, w0 - 1.0), w1 + 1.0) if w0 < c < w1]
    bounds = [w0] + cuts + [w1]
    scenes = list(zip(bounds, bounds[1:]))
    segs = []                         # [start, end, last_real_scene_signature]
    for a, b in scenes:
        if b - a < FLASH:
            continue
        sig = scene_signature(cap, a, b)
        if sig is None:
            continue
        if segs and same_streamer(segs[-1][2], sig)[0]:
            segs[-1][1] = b
            segs[-1][2] = sig
        else:
            segs.append([a, b, sig])
    return [(a, b) for a, b, _ in segs]


# -------------------------------------------------------- 3. pick pieces ---
def words_in(transcript, a, b):
    out = []
    for seg in transcript.get("segments", []):
        if seg.get("end", 0) < a or seg.get("start", 0) > b:
            continue
        for w in seg.get("words") or []:
            if w.get("start", 0) >= a and w.get("end", 0) <= b + 0.05:
                out.append(w)
    return out


def best_window(transcript, a, b, max_len):
    """Trim [a, b] to max_len seconds around the most speech."""
    if b - a <= max_len:
        return a, b
    ws = words_in(transcript, a, b)
    best, best_n = (a, a + max_len), -1
    starts = [a] + [max(a, w["start"] - 0.3) for w in ws]
    for s in starts:
        e = min(b, s + max_len)
        n = sum(1 for w in ws if w["start"] >= s and w["end"] <= e)
        if n > best_n:
            best, best_n = (s, e), n
    return best


def ollama_title(text, fallback):
    base = os.environ.get("LLM_BASE_URL")
    model = os.environ.get("LLM_MODEL")
    if not base or not model or not text.strip():
        return fallback
    prompt = ("Write a punchy title of 2 to 6 words for a short gaming clip where a streamer says: \""
              + text.strip()[:600] + "\". Reply with the title only, no quotes, no hashtags.")
    body = {"model": model, "messages": [{"role": "user", "content": prompt}], "temperature": 0.4}
    try:
        req = urllib.request.Request(base.rstrip("/") + "/chat/completions",
                                     data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=180) as r:
            t = json.loads(r.read().decode())["choices"][0]["message"]["content"]
        t = re.sub(r"[#\"*]", "", t).strip().splitlines()[0].strip()
        return t[:60] or fallback
    except Exception:
        return fallback


def motion(cap, t):
    """How much the picture changes in 0.1 s (mean gray difference, 0-255).
    A whip-pan scores many times a normal handheld shot."""
    a, b = grab(cap, t), grab(cap, t + 0.1)
    if a is None or b is None:
        return None
    return float(np.abs(a.mean(axis=2) - b.mean(axis=2)).mean())


def trim_blur(cap, a, b, min_len, max_trim=5.0, transcript=None):
    """Skip a whip-pan at either end: move each edge to the first moment the
    camera has settled (motion under 1.5x the clip's typical motion), but
    never past the first or last spoken word."""
    ref = [m for m in (motion(cap, t) for t in np.arange(a + 1.0, b - 0.5, 2.0)) if m is not None]
    if len(ref) < 3:
        return a, b
    limit = max(4.0, 1.5 * float(np.median(ref)))
    ws = words_in(transcript or {}, a, b)
    if ws:
        max_trim_a = max(0.0, min(max_trim, ws[0]["start"] - 0.15 - a))
        max_trim_b = max(0.0, min(max_trim, b - ws[-1]["end"] - 0.15))
    else:
        max_trim_a = max_trim_b = max_trim

    def calm(t):   # settled for half a second, so one still frame mid-pan doesn't count
        ms = [motion(cap, x) for x in (t, t + 0.25, t + 0.5)]
        return all(m is not None and m <= limit for m in ms)

    new_a = a
    for t in np.arange(a, a + max_trim_a + 0.01, 0.25):
        if calm(t):
            new_a = t
            break
    else:
        new_a = a + max_trim_a          # never settled before the first word: start just before it
    new_b = b
    for t in np.arange(b - 0.6, max(new_a, b - max_trim_b - 0.6), -0.25):
        if calm(t):
            new_b = t + 0.6
            break
    if new_b - new_a < min_len:
        return a, b
    return round(new_a, 2), round(new_b, 2)


# ------------------------------------------------------------ 6. checks ----
def check_one_streamer(cap, a, b):
    """Samples every 2 s over the piece: the overlay that holds for the whole
    piece must be about as large as the one each half holds on its own. A
    streamer change inside would leave almost nothing static across both."""
    ts = np.arange(a + 0.5, b - 0.2, 2.0)
    if len(ts) < 4:
        ts = np.linspace(a + 0.2, b - 0.2, 4)
    half = len(ts) // 2
    whole, h1, h2 = signature(cap, ts), signature(cap, ts[:half]), signature(cap, ts[half:])
    if not whole or not h1 or not h2:
        return "unchecked", len(ts)
    small = SMALL_MASK * SIG_W * SIG_H
    n1, n2, nw = int(h1[0].sum()), int(h2[0].sum()), int(whole[0].sum())
    if n1 < small and n2 < small:
        return "ok (no overlay to compare)", len(ts)
    same, score = same_streamer(h1, h2)
    ratio = nw / max(1, min(n1, n2))
    if same and ratio >= 0.25:
        return f"ok (overlay held, {ratio:.2f})", len(ts)
    return f"CHECK: possible streamer change (score {score if score is None else round(score, 2)}, held {ratio:.2f})", len(ts)


def contact_sheet(video, out_jpg):
    rows = max(1, -(-int((ffprobe_duration(video) or 20) // 2 + 1) // 10))   # every 2 s, 10 per row
    flt = (f"fps=0.5,scale=216:-1,drawtext=fontfile={FONT}:text='%{{pts\\:hms}}':x=4:y=4:"
           f"fontsize=18:fontcolor=yellow:box=1:boxcolor=black,tile=10x{rows}")
    script = out_jpg + ".filter"
    with open(script, "w") as f:
        f.write(flt)
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", video,
                    "-filter_script:v", script, "-an", "-frames:v", "1", "-update", "1", out_jpg])
    os.remove(script)


# -------------------------------------------------------------- state -------
def state_file(key):
    return os.path.join(WORK, key, "state.json")


def load_state(key):
    try:
        with open(state_file(key)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_state(key, state):
    os.makedirs(os.path.dirname(state_file(key)), exist_ok=True)
    with open(state_file(key), "w") as f:
        json.dump(state, f, indent=1)


def final_dir_for(name, state):
    if not os.path.isdir(FINALS):
        raise RuntimeError("clips folder not mounted: run 'docker compose up -d' in %USERPROFILE%\\openshorts "
                           "so docker-compose.override.yml takes effect")
    base = os.path.join(FINALS, f"{name}_final")
    owned = set(state.get("owned_dirs", []))
    cand, i = base, 2
    while os.path.exists(cand) and cand not in owned:
        cand = f"{base}_{i}"   # never write into a folder this script did not make
        i += 1
    return cand


# --------------------------------------------------------------- main -------
def main():
    p = argparse.ArgumentParser()
    p.add_argument("url")
    p.add_argument("--clips", type=int, default=None, help="max finished clips (also asks the model for this many)")
    p.add_argument("--min", type=float, default=12.0, help="shortest clip kept, seconds")
    p.add_argument("--max", type=float, default=60.0, help="longest clip, seconds")
    p.add_argument("--start", default=None, help="only clip from here (seconds or h:mm:ss)")
    p.add_argument("--end", default=None, help="only clip up to here")
    p.add_argument("--name", default=None, help="output folder name (default: from the video title)")
    p.add_argument("--cleanup", action="store_true", help="delete the job's working files afterwards")
    p.add_argument("--no-split", action="store_true",
                   help="keep the model's moments whole (vlogs, podcasts: no streamer to keep apart)")
    args = p.parse_args()
    args.start, args.end = parse_time(args.start), parse_time(args.end)
    t_start = time.time()

    key = url_key(args.url, args.start, args.end)
    state = load_state(key)
    if state.get("url") and state["url"] != args.url:
        state = {}
    state["url"] = args.url
    save_state(key, state)

    job = submit_and_wait(args, state, key)
    meta_file = metadata_path(job)
    with open(meta_file, encoding="utf-8") as f:
        meta = json.load(f)
    transcript = meta.get("transcript") or {}
    # The model's original windows: recuts rewrite the clip list, so keep the
    # first-run copy for reruns.
    if "windows" not in state:
        state["windows"] = [{"i": i, "start": c["start"], "end": c["end"],
                             "title": c.get("video_title_for_youtube_short") or c.get("title") or f"clip {i + 1}"}
                            for i, c in enumerate(meta.get("shorts", []))]
        save_state(key, state)
    windows = state["windows"]
    if args.start is not None or args.end is not None:
        # Self-hosted OpenShorts ignores source_start/source_end (only its cloud
        # billing path applies them), so the range is enforced here.
        lo, hi = args.start or 0.0, args.end if args.end is not None else float("inf")
        windows = [dict(w, start=max(w["start"], lo), end=min(w["end"], hi))
                   for w in windows if w["end"] > lo and w["start"] < hi]
        log(f"      OpenShorts processed the whole video; keeping the {len(windows)} moment(s) inside your range.")
    src = source_path(job)
    if not src:
        raise RuntimeError("source video not found in the job folder (it may have aged out)")
    title = os.path.splitext(os.path.basename(src))[0]
    name = args.name or ascii_slug(title, words=5)
    log(f"[2/6] '{safe(title)[:70]}': the model picked {len(windows)} moment(s). Looking for streamer changes...")

    cap = cv2.VideoCapture(src)
    pieces = []
    for w in windows:
        segs = [(w["start"], w["end"])] if args.no_split else streamer_segments(cap, src, w["start"], w["end"])
        if len(segs) > 1:
            log(f"      moment {w['i'] + 1} ({w['start']:.0f}-{w['end']:.0f}s) crosses {len(segs) - 1} streamer change(s)")
        for a, b in segs:
            a2 = a + (EDGE if a > w["start"] + 0.01 else 0.0)
            b2 = b - (EDGE if b < w["end"] - 0.01 else 0.0)
            a2, b2 = best_window(transcript, a2, b2, args.max)
            a2, b2 = trim_blur(cap, a2, b2, args.min, transcript=transcript)
            n_words = len(words_in(transcript, a2, b2))
            reason = None
            if b2 - a2 < args.min:
                reason = f"{b2 - a2:.1f}s is under --min {args.min:g}s"
            elif n_words < 3:
                reason = "no speech"
            if reason:
                log(f"      dropped {a2:.1f}-{b2:.1f}s: {reason}")
                continue
            pieces.append({"i": w["i"], "start": round(a2, 2), "end": round(b2, 2), "words": n_words,
                           "window": w, "covers": (b2 - a2) / max(0.1, w["end"] - w["start"])})
    # drop near-duplicates (overlapping moments)
    kept = []
    for pc in sorted(pieces, key=lambda x: -x["words"]):
        if any(min(pc["end"], k["end"]) - max(pc["start"], k["start"]) > 0.5 * (pc["end"] - pc["start"]) for k in kept):
            continue
        kept.append(pc)
    if args.clips:
        kept = kept[:args.clips]
    kept.sort(key=lambda x: x["start"])
    log(f"[3/6] {len(kept)} clip(s) to render, each inside one streamer's stretch.")
    if not kept:
        log("Nothing usable: every candidate was too short or had no speech.")
        return 2

    final_dir = final_dir_for(name, state)
    os.makedirs(final_dir, exist_ok=True)
    for f in glob.glob(os.path.join(final_dir, "*.mp4")):
        os.remove(f)
    state.setdefault("owned_dirs", [])
    if final_dir not in state["owned_dirs"]:
        state["owned_dirs"].append(final_dir)
    save_state(key, state)
    sheets = os.path.join(WORK, key, "sheets")
    shutil.rmtree(sheets, ignore_errors=True)
    os.makedirs(sheets, exist_ok=True)

    results = []
    used_titles = set()
    for n, pc in enumerate(kept, 1):
        text = " ".join(w["word"].strip() for w in words_in(transcript, pc["start"], pc["end"]))
        ctitle = pc["window"]["title"] if pc["covers"] > 0.7 else ollama_title(text, pc["window"]["title"])
        ctitle = re.sub(r"\s*#\w+", "", ctitle).strip() or f"clip {n}"
        if ctitle.lower() in used_titles:      # the model reuses titles; ask for one from this clip's words
            ctitle = re.sub(r"\s*#\w+", "", ollama_title(text, ctitle)).strip() or ctitle
        if ctitle.lower() in used_titles:
            ctitle = f"{ctitle} {n}"
        used_titles.add(ctitle.lower())
        log(f"[4/6] clip {n}: {pc['start']:.1f}-{pc['end']:.1f}s '{safe(ctitle)}' - recut, track framing...")
        r = api("POST", "/api/clip/rerender", {"job_id": job, "clip_index": pc["i"],
                                                "segments": [{"start": pc["start"], "end": pc["end"]}],
                                                "snap_to_words": False, "reapply_captions": True,
                                                "framing": "track"})
        log(f"[5/6] clip {n}: bold captions...")
        r = api("POST", "/api/subtitle", {"job_id": job, "clip_index": pc["i"],
                                          "preset": CAPTION_PRESET, "position": "bottom"})
        rel = urllib.parse.unquote(r["new_video_url"].split("?")[0])
        made = os.path.join(OUT, rel.split("/videos/", 1)[1])
        dest = os.path.join(final_dir, f"{n}_{ascii_slug(ctitle, words=7)}.mp4")
        shutil.copyfile(made, dest)
        verdict, samples = check_one_streamer(cap, pc["start"], pc["end"])
        sheet = os.path.join(sheets, f"{n}_frames.jpg")
        contact_sheet(dest, sheet)
        results.append({"n": n, "title": ctitle, "file": dest, "len": ffprobe_duration(dest) or (pc["end"] - pc["start"]),
                        "src": (pc["start"], pc["end"]), "words": pc["words"], "check": verdict,
                        "samples": samples, "sheet": sheet})
    cap.release()
    state["last_run"] = {"final_dir": final_dir, "clips": [os.path.basename(x["file"]) for x in results]}
    save_state(key, state)

    host = lambda pth: (pth.replace(FINALS, r"%USERPROFILE%\openshorts\clips")
                        .replace(OUT, r"%USERPROFILE%\openshorts\output").replace("/", "\\"))
    log("")
    log(f"[6/6] Done in {(time.time() - t_start) / 60:.1f} min. {len(results)} clip(s) in {host(final_dir)}")
    for x in results:
        log(f"  {x['n']}. {safe(x['title'])}  {x['len']:.1f}s  (source {x['src'][0]:.1f}-{x['src'][1]:.1f}s, "
            f"{x['words']} words)  one-streamer check over {x['samples']} frames: {x['check']}")
        log(f"     {host(x['file'])}")
    log(f"  Frame sheets (every 2 s) for a visual check: {host(sheets)}")
    if args.cleanup:
        shutil.rmtree(os.path.join(OUT, job), ignore_errors=True)
        shutil.rmtree(os.path.join(WORK, key), ignore_errors=True)
        log("  Working files deleted (--cleanup). A rerun will process the video again.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # noqa: BLE001
        log(f"ERROR: {safe(e)}")
        sys.exit(1)
