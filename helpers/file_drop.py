import hmac
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import URLError
from urllib.parse import unquote
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
STATE_DIR = Path(os.environ.get("XDG_RUNTIME_DIR", Path.home() / ".cache")) / "slabzero"
STATE = STATE_DIR / "file-drop.json"
LIMIT = 512 * 1024 * 1024
PAGE = b"""<!doctype html><meta name="viewport" content="width=device-width">
<title>Slab Zero File Drop</title><style>body{font:18px sans-serif;background:#084548;color:#ddfff5;
max-width:40em;margin:3em auto;padding:1em}input,button{padding:.7em}#drop{border:2px dashed #7ef5d0;
padding:3em;text-align:center}</style><h1>Slab Zero File Drop</h1>
<p>Trusted networks only: HTTP is not encrypted. Files go to the upload inbox and are not installed.</p>
<label>Code from Settings <input id="code" autocomplete="off"></label>
<p id="drop">Drop files here or choose files <input id="files" type="file" multiple></p>
<p id="status"></p><script>
async function upload(files){for(const f of files){document.querySelector('#status').textContent='Uploading '+f.name;
let r=await fetch('/upload',{method:'POST',headers:{'X-Code':document.querySelector('#code').value,
'X-Filename':encodeURIComponent(f.name)},body:f});let t=await r.text();
document.querySelector('#status').textContent=f.name+': '+t;if(!r.ok)break;}}
let d=document.querySelector('#drop');d.ondragover=e=>e.preventDefault();
d.ondrop=e=>{e.preventDefault();upload(e.dataTransfer.files)};
document.querySelector('#files').onchange=e=>upload(e.target.files);
</script>"""


def _request(state, path, method="GET"):
    request = Request(f"http://127.0.0.1:{state['port']}{path}", method=method,
                      headers={"X-Code": state["code"]})
    with urlopen(request, timeout=1) as response:
        return response.read()


def status():
    try:
        state = json.loads(STATE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as error:
        raise RuntimeError(f"Cannot read file drop state: {error}") from error
    if (not isinstance(state, dict) or type(state.get("port")) is not int
            or not 1 <= state["port"] <= 65535 or not isinstance(state.get("code"), str)
            or state.get("root") != str(ROOT)):
        raise RuntimeError("Invalid file drop state")
    try:
        if _request(state, "/_status") != b"slabzero-file-drop":
            raise RuntimeError("Unexpected service on file drop port")
    except (OSError, URLError) as error:
        raise RuntimeError(f"File drop state is stale or unreachable: {error}") from error
    return state


def start():
    current = status()
    if current:
        return current
    STATE_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    log_path = STATE_DIR / "file-drop.log"
    with os.fdopen(os.open(log_path, os.O_CREAT | os.O_APPEND | os.O_WRONLY, 0o600), "a") as log:
        process = subprocess.Popen([sys.executable, str(Path(__file__)), "--serve"], cwd=ROOT,
                                   stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                   start_new_session=True)
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"File drop failed to start; see {log_path}")
        if STATE.exists():
            return status()
        time.sleep(0.05)
    process.terminate()
    process.wait(timeout=5)
    raise RuntimeError(f"File drop did not become ready; see {log_path}")


def stop():
    state = status()
    if not state:
        return
    try:
        _request(state, "/_stop", "POST")
    except (OSError, URLError) as error:
        raise RuntimeError(f"Cannot stop file drop: {error}") from error
    deadline = time.monotonic() + 5
    while STATE.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    if STATE.exists():
        raise RuntimeError("File drop did not stop")


def serve(host="0.0.0.0", port=8080):
    code = secrets.token_hex(12)
    inbox = ROOT / "uploads"
    inbox.mkdir(mode=0o700, exist_ok=True)
    if inbox.is_symlink() or not inbox.is_dir():
        raise RuntimeError("Upload inbox must be a real directory")
    attempts = {}

    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(30)

        def log_message(self, format, *args):
            pass

        def reply(self, status_code, body, content_type="text/plain; charset=utf-8"):
            self.send_response(status_code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def authorized(self):
            address = self.client_address[0]
            now = time.monotonic()
            recent = [t for t in attempts.get(address, []) if now - t < 60]
            attempts[address] = recent
            if len(recent) >= 5:
                self.reply(429, b"Too many attempts")
                return False
            supplied = self.headers.get("X-Code", "")
            if not supplied.isascii() or not hmac.compare_digest(supplied, code):
                recent.append(now)
                self.reply(403, b"Incorrect code")
                return False
            return True

        def do_GET(self):
            if self.path == "/":
                self.reply(200, PAGE, "text/html; charset=utf-8")
            elif self.path == "/_status" and self.client_address[0] == "127.0.0.1":
                if self.authorized():
                    self.reply(200, b"slabzero-file-drop")
            else:
                self.reply(404, b"Not found")

        def do_POST(self):
            if not self.authorized():
                return
            if self.path == "/_stop" and self.client_address[0] == "127.0.0.1":
                self.reply(200, b"Stopping")
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return
            if self.path != "/upload":
                self.reply(404, b"Not found")
                return
            name = unquote(self.headers.get("X-Filename", ""))
            if (not name or name in (".", "..") or len(name.encode("utf-8")) > 200
                    or any(ch in name for ch in ("/", "\\", "\0"))):
                self.reply(400, b"Invalid filename")
                return
            try:
                length = int(self.headers.get("Content-Length", ""))
            except ValueError:
                self.reply(411, b"Content length required")
                return
            if length < 0 or length > LIMIT:
                self.reply(413, b"File exceeds upload limit")
                return
            temp = None
            try:
                with tempfile.NamedTemporaryFile(dir=inbox, prefix=".upload-", delete=False) as file:
                    temp = Path(file.name)
                    remaining = length
                    while remaining:
                        chunk = self.rfile.read(min(65536, remaining))
                        if not chunk:
                            raise OSError("Upload interrupted")
                        file.write(chunk)
                        remaining -= len(chunk)
                os.link(temp, inbox / name)
                self.reply(201, b"Saved in uploads/")
            except FileExistsError:
                self.reply(409, b"File already exists")
            except OSError as error:
                print(f"Upload failed: {error}", file=sys.stderr)
                self.reply(500, b"Upload failed; check device log")
            finally:
                if temp is not None:
                    temp.unlink(missing_ok=True)

    STATE_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    with ThreadingHTTPServer((host, port), Handler) as server:
        state = {"port": server.server_port, "code": code, "root": str(ROOT)}
        temp = None
        try:
            with tempfile.NamedTemporaryFile("w", dir=STATE_DIR, encoding="utf-8", delete=False) as file:
                temp = Path(file.name)
                json.dump(state, file)
            os.link(temp, STATE)
            temp.unlink()
            temp = None
            server.serve_forever(poll_interval=0.2)
        finally:
            if temp is not None:
                temp.unlink(missing_ok=True)
            else:
                STATE.unlink(missing_ok=True)


if __name__ == "__main__" and sys.argv[1:] == ["--serve"]:
    serve()
