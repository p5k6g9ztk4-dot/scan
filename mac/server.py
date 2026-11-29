#!/usr/bin/env python3
"""掃碼網頁（Mac 端，固定網址＋通道版）
- iPhone 打開固定的掃描網頁（GitHub Pages），每支手機只要配對一次
- 這台 Mac 用 Cloudflare 免帳號通道開一個 https 入口，條碼直接傳到這裡（沒有筆數上限）
- 通道網址每次啟動會變，所以把「目前的網址」放到 ntfy.sh 的專屬頻道，手機打開時去讀
  （ntfy 只在 Mac 啟動時寫一次、每 6 小時更新一次，條碼本身不經過 ntfy）
- http://127.0.0.1:8764/  只在這台 Mac 看得到的配對 QR 碼頁
"""
import http.server, subprocess, sys, os, threading, re, time, secrets, json

HERE = os.path.dirname(os.path.abspath(__file__))
VERSION = "11/29-3"
PAGE = "https://p5k6g9ztk4-dot.github.io/scan/"
RELAY = "https://ntfy.sh/"
SCAN_PORT, QR_PORT = 8765, 8764
ENTER = os.environ.get("SCAN_ENTER", "1") == "1"
ALLOWED = re.compile(r"[^A-Za-z0-9 ._/:+=#*@\-]")
DIR = os.path.expanduser("~/.scanbridge")
CLOUDFLARED = sys.argv[1] if len(sys.argv) > 1 else os.path.join(DIR, "cloudflared")
STATE = {"url": "", "error": "", "published": 0}

def topic():
    """每台 Mac 一組固定的隨機配對碼（存在 ~/.scanbridge/topic）"""
    os.makedirs(DIR, exist_ok=True)
    p = os.path.join(DIR, "topic")
    if os.path.exists(p):
        t = open(p).read().strip()
        if re.fullmatch(r"[A-Za-z0-9_-]{20,64}", t):
            return t, False
    t = "qscan_" + secrets.token_urlsafe(18).replace("-", "x").replace("_", "y")
    with open(p, "w") as f:
        f.write(t)
    return t, True

TOPIC, NEW = topic()

def version_changed():
    """這次啟動的程式版本和上次不同（有更新）就回 True，並記下新版本"""
    p = os.path.join(DIR, "last_version")
    old = open(p).read().strip() if os.path.exists(p) else ""
    if old != VERSION:
        with open(p, "w") as f:
            f.write(VERSION)
        return True
    return False

UPDATED = version_changed()
LINK = PAGE + "?t=" + TOPIC

IME_CHECK = os.environ.get("SCAN_IME_CHECK", "1") == "1"

def ime_ok():
    """目前輸入法是英文（ABC 等鍵盤配置）才回 True；讀不到就當作可以輸入"""
    if not IME_CHECK:
        return True
    try:
        r = subprocess.run(["defaults", "read", "com.apple.HIToolbox", "AppleSelectedInputSources"],
                           capture_output=True, text=True, timeout=3)
        return '"Input Mode"' not in r.stdout
    except Exception:
        return True

def type_code(code: str):
    code = ALLOWED.sub("", code)[:200]
    if not code:
        return ""
    try:
        # 用參數傳入，避免條碼內容被當成指令
        subprocess.run(["osascript", "-e", "on run argv", "-e",
                        'tell application "System Events" to keystroke (item 1 of argv)',
                        "-e", "end run", code], capture_output=True, timeout=10)
        if ENTER:
            subprocess.run(["osascript", "-e", 'tell application "System Events" to key code 36'],
                           capture_output=True, timeout=10)
    except Exception as e:
        print("打字失敗：", e, flush=True)
    return code

def read_file(name):
    with open(os.path.join(HERE, name), "rb") as f:
        return f.read()

class Base(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass
    def _send(self, code, body, ctype, cors=False):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if cors:
            self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

class ScanHandler(Base):
    """經由通道對外：只接受帶正確配對碼的請求"""
    def _ok(self):
        q = self.path.partition("?")[2]
        k = dict(p.split("=", 1) for p in q.split("&") if "=" in p).get("k", "")
        return secrets.compare_digest(k, TOPIC)
    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()
    def do_GET(self):
        if self.path.split("?")[0] == "/ping":
            ok = self._ok()
            return self._send(200 if ok else 403, b"ok" if ok else b"bad key", "text/plain", True)
        self._send(404, b"not found", "text/plain", True)
    def do_POST(self):
        if self.path.split("?")[0] != "/scan":
            return self._send(404, b"not found", "text/plain", True)
        if not self._ok():
            return self._send(403, b"bad key", "text/plain", True)
        n = int(self.headers.get("Content-Length", "0") or 0)
        raw = self.rfile.read(min(n, 1000)).decode("utf-8", "ignore").strip()
        if not ime_ok():
            # 目前是注音等中文輸入法：打出來會變全形或注音，這筆不輸入，請手機提醒
            print(time.strftime("%H:%M:%S"), "  ⚠ Mac 不是英文輸入法，這筆沒有輸入：", ALLOWED.sub("", raw)[:200], flush=True)
            subprocess.Popen(["afplay", "/System/Library/Sounds/Basso.aiff"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return self._send(409, b"ime", "text/plain", True)
        code = type_code(raw)
        if code:
            print(time.strftime("%H:%M:%S"), " ", code, flush=True)
        self._send(200, b"ok", "text/plain", True)

class QrHandler(Base):
    def do_GET(self):
        p = self.path.split("?")[0]
        if p == "/qrcode.js":
            self._send(200, read_file("qrcode.js"), "application/javascript")
        elif p == "/state":
            body = {"link": LINK, "online": bool(STATE["url"] and STATE["published"]), "error": STATE["error"]}
            self._send(200, json.dumps(body).encode(), "application/json")
        else:
            self._send(200, read_file("qr.html"), "text/html; charset=utf-8")

class QuietServer(http.server.ThreadingHTTPServer):
    daemon_threads = True
    def handle_error(self, request, client_address):
        pass

def publish():
    """把目前的通道網址放到專屬頻道（ntfy 保存約 12 小時，所以每 6 小時更新）"""
    url = STATE["url"]
    if not url:
        return False
    r = subprocess.run(["curl", "-s", "-m", "15", "-o", "/dev/null", "-w", "%{http_code}",
                        "-d", url, RELAY + TOPIC + "-url?firebase=no"],
                       capture_output=True, text=True)
    ok = r.stdout.strip() == "200"
    if ok:
        STATE["published"] = time.time()
        STATE["error"] = ""
    else:
        STATE["error"] = "無法連上網路，稍後自動重試…"
    return ok

def keep_published():
    while True:
        if STATE["url"] and (not STATE["published"] or time.time() - STATE["published"] > 6 * 3600):
            if publish():
                print(time.strftime("%H:%M:%S"), "  已連線，iPhone 點主畫面的「掃碼」就能用", flush=True)
                if (NEW or UPDATED) and not STATE.get("opened"):
                    STATE["opened"] = True
                    subprocess.run(["open", "http://127.0.0.1:%d/" % QR_PORT])
        time.sleep(3)

def run_tunnel():
    """啟動 Cloudflare 免帳號通道並抓出 https 網址；斷掉會自動重開"""
    while True:
        try:
            proc = subprocess.Popen([CLOUDFLARED, "tunnel", "--no-autoupdate", "--url",
                                     "http://127.0.0.1:%d" % SCAN_PORT],
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        except Exception as e:
            STATE["error"] = "無法啟動通道程式：%s" % e
            print(STATE["error"], flush=True)
            return
        for line in proc.stdout:
            m = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com", line)
            if m and m.group(0) != STATE["url"]:
                STATE["url"], STATE["published"] = m.group(0), 0
            elif "failed to request quick Tunnel" in line:
                STATE["error"] = "連不上 Cloudflare，請確認 Mac 有網路，稍後自動重試…"
                print(STATE["error"], flush=True)
        proc.wait()
        STATE["url"], STATE["published"] = "", 0
        print(time.strftime("%H:%M:%S"), "  連線中斷，自動重新連線中…", flush=True)
        time.sleep(5)

RAW = "https://raw.githubusercontent.com/p5k6g9ztk4-dot/scan/main/mac/"

def self_update():
    """啟動時繞過快取再確認一次最新版；有新版就換上並重新啟動自己"""
    if os.environ.get("SCAN_NO_UPDATE") == "1":
        return
    import ast
    changed = False
    for name in ("server.py", "qr.html"):
        try:
            r = subprocess.run(["curl", "-fsSL", "-m", "15", RAW + name + "?t=" + str(int(time.time()))],
                               capture_output=True, timeout=20)
            new = r.stdout
            if r.returncode != 0 or len(new) < 500:
                continue
            path = os.path.join(HERE, name)
            if name == "server.py":
                ast.parse(new.decode("utf-8"))
            if open(path, "rb").read() != new:
                with open(path + ".new", "wb") as f:
                    f.write(new)
                os.replace(path + ".new", path)
                changed = changed or name == "server.py"
        except Exception:
            pass
    if changed:
        os.environ["SCAN_NO_UPDATE"] = "1"
        os.execv(sys.executable, [sys.executable, os.path.abspath(__file__)] + sys.argv[1:])

def main():
    self_update()
    print("  程式版本 " + VERSION + ("（已更新）" if UPDATED and not NEW else ""), flush=True)
    scan = QuietServer(("127.0.0.1", SCAN_PORT), ScanHandler)
    try:
        qr = QuietServer(("127.0.0.1", QR_PORT), QrHandler)
        threading.Thread(target=qr.serve_forever, daemon=True).start()
    except OSError:
        pass
    threading.Thread(target=run_tunnel, daemon=True).start()
    threading.Thread(target=keep_published, daemon=True).start()
    if "--qr" in sys.argv:
        subprocess.run(["open", "http://127.0.0.1:%d/" % QR_PORT])
    try:
        scan.serve_forever()
    except KeyboardInterrupt:
        pass

if __name__ == "__main__":
    main()
