import json, os, subprocess, threading, time
from http.server import BaseHTTPRequestHandler, HTTPServer

RESULTS = {"state": "starting", "started_at": time.time(), "tests": {}}

def run(cmd, timeout=300, cwd=None):
    t0 = time.time()
    try:
        p = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout, cwd=cwd)
        return {"rc": p.returncode, "secs": round(time.time()-t0, 1),
                "out": (p.stdout or "")[-1200:], "err": (p.stderr or "")[-600:]}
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

def work():
    import imageio_ffmpeg
    ff = imageio_ffmpeg.get_ffmpeg_exe()
    RESULTS["ffmpeg_path"] = ff
    RESULTS["ffmpeg_version"] = run(f"'{ff}' -version | head -2")
    RESULTS["ytdlp_version"] = run("yt-dlp --version")
    RESULTS["python"] = run("python -V")
    RESULTS["free_disk"] = run("df -h /tmp | tail -1")
    RESULTS["mem"] = run("free -m | head -2")
    RESULTS["ip"] = run("curl -s --max-time 15 https://api.ipify.org")
    os.environ["PATH"] = os.path.dirname(ff) + ":" + os.environ.get("PATH","")
    RESULTS["state"] = "downloading"
    probe("tiktok", "https://www.tiktok.com/@etozhehesus/video/7707174390915484929", f"--ffmpeg-location '{ff}'")
    probe("instagram", "https://www.instagram.com/reel/C2sAwA5vGaT/", f"--ffmpeg-location '{ff}'")
    probe("facebook", "https://www.facebook.com/share/r/1QzLKegBTA", f"--ffmpeg-location '{ff}'")
    audio_probe("mp3", "https://www.facebook.com/share/r/1QzLKegBTA")
    RESULTS["state"] = "finished"

class H(BaseHTTPRequestHandler):
    def do_GET(self):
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
