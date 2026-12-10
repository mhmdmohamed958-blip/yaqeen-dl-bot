import json, os, subprocess, threading, time
from http.server import BaseHTTPRequestHandler, HTTPServer

RESULTS = {"state": "starting", "started_at": time.time(), "tests": {}}
FRAME = {"path": None}

def run(cmd, timeout=300, cwd=None):
    t0 = time.time()
    try:
        p = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout, cwd=cwd)
        return {"rc": p.returncode, "secs": round(time.time()-t0, 1),
                "out": (p.stdout or "")[-2000:], "err": (p.stderr or "")[-600:]}
    except subprocess.TimeoutExpired:
        return {"rc": "timeout", "secs": round(time.time()-t0, 1), "out": "", "err": "timeout"}
    except Exception as e:
        return {"rc": "exc", "secs": 0, "out": "", "err": repr(e)}

def probe(name, url, extra=""):
    d = "/tmp/dl_" + name
    os.makedirs(d, exist_ok=True)
    r = run(f"yt-dlp --no-warnings -f 'bv*+ba/b' {extra} -o '{d}/%(id)s.%(ext)s' '{url}'", timeout=240, cwd=d)
    files = []
    for f in sorted(os.listdir(d)):
        p = os.path.join(d, f)
        files.append({"name": f, "bytes": os.path.getsize(p)})
    r["files"] = files
    RESULTS["tests"][name] = r
    RESULTS["state"] = name + " done"

def audio_probe(name, url):
    d = "/tmp/mp3_" + name
    os.makedirs(d, exist_ok=True)
    r = run(f"yt-dlp --no-warnings -x --audio-format mp3 --audio-quality 5 -o '{d}/%(id)s.%(ext)s' '{url}'", timeout=240, cwd=d)
    files = []
    for f in sorted(os.listdir(d)):
        p = os.path.join(d, f)
        files.append({"name": f, "bytes": os.path.getsize(p)})
    r["files"] = files
    RESULTS["tests"][name] = r
    RESULTS["state"] = name + " done"

TT = "https://www.tiktok.com/@etozhehesus/video/7707174390915484929"

def work():
    import imageio_ffmpeg
    ff = imageio_ffmpeg.get_ffmpeg_exe()
    RESULTS["ffmpeg_path"] = ff
    RESULTS["ffmpeg_version"] = run(f"'{ff}' -version | head -2")
    RESULTS["ytdlp_version"] = run("yt-dlp --version")
    RESULTS["python"] = run("python -V")
    RESULTS["telegram_api"] = run("curl -s -o /dev/null -w '%{http_code}' --max-time 20 https://api.telegram.org/bot1:x/getMe")
    RESULTS["ip"] = run("curl -s --max-time 15 https://api.ipify.org")
    os.environ["PATH"] = os.path.dirname(ff) + ":" + os.environ.get("PATH","")
    RESULTS["state"] = "downloading"
    probe("tiktok", TT, f"--ffmpeg-location '{ff}'")
    RESULTS["tiktok_formats"] = run(f"yt-dlp -F --no-warnings '{TT}' 2>&1 | tail -40")
    RESULTS["tiktok_json"] = run(f"yt-dlp -J --no-warnings '{TT}' 2>/dev/null | python -c \"import json,sys; d=json.load(sys.stdin); print(json.dumps([{{k: f.get(k) for k in ('format_id','format_note','vcodec','height','url')}} for f in d.get('formats',[])], indent=1))\" 2>&1 | head -60")
    files = (RESULTS["tests"].get("tiktok") or {}).get("files") or []
    if files:
        src = "/tmp/dl_tiktok/" + files[0]["name"]
        out = "/tmp/frame.jpg"
        RESULTS["frame_ffmpeg"] = run(f"'{ff}' -y -ss 4 -i '{src}' -frames:v 1 -q:v 3 '{out}'")
        if os.path.exists(out):
            FRAME["path"] = out
    probe("instagram", "https://www.instagram.com/reel/C2sAwA5vGaT/", f"--ffmpeg-location '{ff}'")
    probe("facebook", "https://www.facebook.com/share/r/1QzLKegBTA", f"--ffmpeg-location '{ff}'")
    audio_probe("mp3", "https://www.facebook.com/share/r/1QzLKegBTA")
    RESULTS["state"] = "finished"

class H(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.startswith("/frame") and FRAME["path"] and os.path.exists(FRAME["path"]):
            data = open(FRAME["path"], "rb").read()
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        body = json.dumps(RESULTS, indent=1, ensure_ascii=False).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def log_message(self, *a):
        pass

if __name__ == "__main__":
    threading.Thread(target=work, daemon=True).start()
    port = int(os.environ.get("PORT", "10000"))
    HTTPServer(("0.0.0.0", port), H).serve_forever()
