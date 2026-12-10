"""Yaqeen downloader bot: TikTok / Instagram / Facebook -> video or MP3.
Mandatory channel subscription with a re-check every 5 days."""
import json, os, re, shutil, subprocess, tempfile, threading, time, traceback
from http.server import BaseHTTPRequestHandler, HTTPServer
import requests

TOKEN = os.environ.get("BOT_TOKEN", "").strip()
CHANNEL = os.environ.get("CHANNEL_ID", "").strip()      # @username or -100...
SECRET = os.environ.get("WEBHOOK_SECRET", "yaqeen-hook").strip()
BASE = (os.environ.get("RENDER_EXTERNAL_URL") or os.environ.get("BASE_URL") or "").rstrip("/")
ADMIN = os.environ.get("ADMIN_ID", "").strip()
API = f"https://api.telegram.org/bot{TOKEN}"
RECHECK_SECONDS = 5 * 24 * 3600
MAX_UPLOAD = 49 * 1024 * 1024
STATE_PATH = "/tmp/state.json"
LOCK = threading.Lock()

try:
    import imageio_ffmpeg
    FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
except Exception:
    FFMPEG = shutil.which("ffmpeg") or ""

STATE = {"users": {}, "started": {}}


def load_state():
    global STATE
    try:
        with open(STATE_PATH) as f:
            STATE = json.load(f)
    except Exception:
        pass
    STATE.setdefault("users", {})
    STATE.setdefault("started", {})


def save_state():
    try:
        with open(STATE_PATH, "w") as f:
            json.dump(STATE, f)
    except Exception:
        pass


def api(method, timeout=30, **params):
    try:
        r = requests.post(f"{API}/{method}", json=params, timeout=timeout)
        return r.json()
    except Exception:
        return {"ok": False, "description": "network error"}


def send(chat_id, text, keyboard=None):
    data = {"chat_id": chat_id, "text": text, "disable_web_page_preview": True}
    if keyboard:
        data["reply_markup"] = {"inline_keyboard": keyboard}
    return api("sendMessage", **data)


def is_member(user_id):
    if not CHANNEL:
        return True
    res = api("getChatMember", chat_id=CHANNEL, user_id=user_id)
    if not res.get("ok"):
        return None
    return res["result"].get("status") in ("creator", "administrator", "member")


def join_keyboard():
    rows = []
    if CHANNEL.startswith("@"):
        rows.append([{"text": "اشترك في قناة يقين", "url": f"https://t.me/{CHANNEL[1:]}"}])
    rows.append([{"text": "تحققت من الاشتراك ✅", "callback_data": "check"}])
    return rows


GATE_TEXT = ("قبل ما تبدأ، لازم تكون مشترك في قناة «يقين» على تليجرام.\n"
             "اشترك وبعدين دوس «تحققت من الاشتراك».")


def remember(user_id, ok):
    with LOCK:
        STATE["users"][str(user_id)] = {"ok": bool(ok), "checked": int(time.time())}
        save_state()


def allowed(user_id):
    if not CHANNEL:
        return True
    rec = STATE["users"].get(str(user_id))
    if rec and rec.get("ok") and time.time() - rec.get("checked", 0) < RECHECK_SECONDS:
        return True
    ok = is_member(user_id)
    if ok is None:                       # channel not reachable: do not lock people out silently
        return bool(rec and rec.get("ok"))
    remember(user_id, ok)
    return ok


def ytdlp_args():
    return ["yt-dlp", "--no-warnings", "--no-playlist", "--restrict-filenames",
            "--ffmpeg-location", FFMPEG] if FFMPEG else ["yt-dlp", "--no-warnings", "--no-playlist"]


def download(url, outdir, audio_only=False):
    cmd = ytdlp_args()
    if audio_only:
        cmd += ["-x", "--audio-format", "mp3", "--audio-quality", "5"]
    else:
        # prefer h264 (plays everywhere) and keep the file under Telegram's 50MB ceiling
        cmd += ["-f", "bv*[vcodec^=h264][filesize<45M]+ba/b[filesize<45M]/bv*[vcodec^=h264]+ba/b/b",
                "--merge-output-format", "mp4"]
    cmd += ["-o", os.path.join(outdir, "%(id)s.%(ext)s"), url]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    files = [os.path.join(outdir, f) for f in sorted(os.listdir(outdir))]
    files = [f for f in files if os.path.isfile(f) and os.path.getsize(f) > 0]
    if not files:
        raise RuntimeError((p.stderr or p.stdout or "download failed").strip()[-400:])
    return max(files, key=os.path.getsize)


def split_video(path, part_seconds=150):
    outdir = os.path.dirname(path)
    pattern = os.path.join(outdir, "part_%03d.mp4")
    subprocess.run([FFMPEG, "-y", "-i", path, "-c", "copy", "-map", "0",
                    "-f", "segment", "-segment_time", str(part_seconds),
                    "-reset_timestamps", "1", pattern],
                   capture_output=True, timeout=900)
    return [os.path.join(outdir, f) for f in sorted(os.listdir(outdir)) if f.startswith("part_")]


def upload(chat_id, path, as_audio=False, caption=None):
    kind = "sendAudio" if as_audio else "sendVideo"
    field = "audio" if as_audio else "video"
    with open(path, "rb") as fh:
        data = {"chat_id": chat_id}
        if caption:
            data["caption"] = caption[:900]
        r = requests.post(f"{API}/{kind}", data=data,
                          files={field: (os.path.basename(path), fh)}, timeout=300)
    return r.json()


URL_RE = re.compile(r"https?://\S+")
ALLOWED_HOSTS = ("tiktok.com", "facebook.com", "fb.watch", "fb.me")
UNSUPPORTED = {
    "youtube.com": "يوتيوب مش مدعوم في البوت ده.",
    "youtu.be": "يوتيوب مش مدعوم في البوت ده.",
    "instagram.com": "انستجرام مش مدعوم حاليًا.",
}


def check_url(url):
    """None when the link is supported, otherwise the message to show the user."""
    from urllib.parse import urlparse
    host = (urlparse(url).hostname or "").lower()
    for dom, msg in UNSUPPORTED.items():
        if host == dom or host.endswith("." + dom):
            return msg
    if any(host == d or host.endswith("." + d) for d in ALLOWED_HOSTS):
        return None
    return "مش مدعوم حاليًا. البوت بينزّل من تيك توك وفيسبوك بس."


def handle_message(msg):
    chat_id = msg["chat"]["id"]
    user_id = msg["from"]["id"]
    text = (msg.get("text") or "").strip()

    if text.startswith("/start") or text == "/help":
        STATE["started"].setdefault(str(user_id), int(time.time()))
        save_state()
        if allowed(user_id):
            send(chat_id, "ابعتلي لينك فيديو من تيك توك أو فيسبوك، وهنزّله لك.\n"
                          "لو عايز الصوت بس اكتب كلمة mp3 مع اللينك.\n"
                          "نزّل بس اللينكات اللي من حقك تنزّلها.")
        else:
            send(chat_id, GATE_TEXT, join_keyboard())
        return

    if not allowed(user_id):
        send(chat_id, GATE_TEXT, join_keyboard())
        return

    m = URL_RE.search(text)
    if not m:
        send(chat_id, "محتاج لينك فيديو. ابعت اللينك لوحده.")
        return
    url = m.group(0)
    problem = check_url(url)
    if problem:
        send(chat_id, problem)
        return
    audio_only = "mp3" in text.lower() or "صوت" in text
    send(chat_id, "بنزّل... استنى شوية ⏳")
    outdir = tempfile.mkdtemp(prefix="dl_")
    try:
        path = download(url, outdir, audio_only=audio_only)
        size = os.path.getsize(path)
        if size <= MAX_UPLOAD:
            res = upload(chat_id, path, as_audio=audio_only)
            if not res.get("ok"):
                send(chat_id, "حصلت مشكلة في الرفع: " + str(res.get("description"))[:200])
        elif not audio_only and FFMPEG:
            parts = split_video(path)
            send(chat_id, f"الملف {size // (1024*1024)} ميجا، أكبر من حد تليجرام، فهقسّمه لك.")
            for part in parts:
                if os.path.getsize(part) <= MAX_UPLOAD:
                    upload(chat_id, part, caption=os.path.basename(part))
        else:
            send(chat_id, "الملف أكبر من حد تليجرام (50 ميجا). جرّب لينك أقصر أو اطلب mp3.")
    except Exception as exc:
        traceback.print_exc()
        send(chat_id, "مش قادر أنزّل اللينك ده: " + str(exc)[:300])
    finally:
        shutil.rmtree(outdir, ignore_errors=True)


def handle_callback(cb):
    user_id = cb["from"]["id"]
    chat_id = cb["message"]["chat"]["id"]
    if cb.get("data") == "check":
        ok = is_member(user_id)
        remember(user_id, bool(ok))
        api("answerCallbackQuery", callback_query_id=cb["id"],
            text="تمام، شغال ✅" if ok else "لسه مش مشترك ❌")
        if ok:
            send(chat_id, "تمام ✅ ابعتلي لينك الفيديو.")
        else:
            send(chat_id, GATE_TEXT, join_keyboard())


def process_update(update):
    try:
        if "message" in update:
            handle_message(update["message"])
        elif "callback_query" in update:
            handle_callback(update["callback_query"])
    except Exception:
        traceback.print_exc()


def recheck_loop():
    """Every hour, re-check anyone whose last check is 5 days old."""
    while True:
        try:
            now = time.time()
            for uid, rec in list(STATE["users"].items()):
                if now - rec.get("checked", 0) < RECHECK_SECONDS:
                    continue
                ok = is_member(int(uid))
                if ok is None:
                    continue
                if not ok and rec.get("ok"):
                    remember(int(uid), False)
                    send(int(uid), "اشتراكك في قناة «يقين» وقف، فالبوت وقف عنك.\n"
                                   "ارجع اشترك ودوس /start تاني.", join_keyboard())
                else:
                    remember(int(uid), bool(ok))
        except Exception:
            traceback.print_exc()
        time.sleep(3600)


class Hook(BaseHTTPRequestHandler):
    def _ack(self, code=200, body=b"ok"):
        self.send_response(code)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._ack(200, b"yaqeen dl bot alive")

    def do_POST(self):
        if not self.path.startswith(f"/hook/{SECRET}"):
            return self._ack(403, b"no")
        try:
            length = int(self.headers.get("Content-Length") or 0)
            update = json.loads(self.rfile.read(length) or b"{}")
        except Exception:
            return self._ack(400, b"bad")
        self._ack(200)
        threading.Thread(target=process_update, args=(update,), daemon=True).start()

    def log_message(self, *a):
        pass


def main():
    load_state()
    if not TOKEN:
        raise SystemExit("BOT_TOKEN is not set")
    if BASE:
        api("setWebhook", url=f"{BASE}/hook/{SECRET}", allowed_updates=["message", "callback_query"])
    threading.Thread(target=recheck_loop, daemon=True).start()
    port = int(os.environ.get("PORT", "10000"))
    HTTPServer(("0.0.0.0", port), Hook).serve_forever()


if __name__ == "__main__":
    main()
