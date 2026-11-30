import os
import re
import json
import zipfile
import hmac
import secrets
import signal
from flask import Flask, flash, request, redirect, render_template_string, session
from native_installer import InstallError, cancel_builds, install_native

app = Flask(__name__)
app.secret_key = secrets.token_bytes(32)
app.config.update(MAX_CONTENT_LENGTH=512 * 1024 * 1024, SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Strict")
ACCESS_CODE = os.environ.get("SLABZERO_INSTALL_CODE")

# Base path: points to root 'content/' directory (2 levels up from content/System/web_manager/)
CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
CONTENT_DIR = os.path.abspath(os.path.join(CURRENT_DIR, "..", ".."))

AERO_CSS = """
    * { box-sizing: border-box; }
    body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
        background: linear-gradient(160deg, #155a8e, #08767c); color: #effcff;
        margin: 0; min-height: 100vh; padding: 25px; display: flex; justify-content: center; }
    body::before { content: ""; position: fixed; inset: 0; pointer-events: none;
        background: radial-gradient(circle at 15% 16%, transparent 14px, #c9f8ff80 15px, transparent 17px),
            radial-gradient(circle at 80% 24%, transparent 23px, #c9f8ff70 24px, transparent 26px),
            radial-gradient(circle at 70% 75%, transparent 16px, #c9f8ff80 17px, transparent 19px),
            radial-gradient(ellipse at 30% 0%, #c4f6ff38, transparent 55%);
        animation: drift 9s ease-in-out infinite alternate; }
    @keyframes drift { to { transform: translateY(-18px); } }
    @media (prefers-reduced-motion: reduce) { body::before { animation: none; } }
    .card { position: relative; align-self: flex-start; background: linear-gradient(155deg, #3c96adcf, #0c4668ed);
        border-radius: 24px; padding: 28px; max-width: 520px; width: 100%;
        box-shadow: 0 18px 45px #052d4680, inset 0 1px #e9ffff99; border: 1px solid #b6f1ff88; }
    h2 { margin-top: 0; color: #f0ffff; font-size: 22px; }
    label { display: block; margin: 14px 0 6px; font-weight: 600; font-size: 13px;
        color: #d3f4fa; text-transform: uppercase; letter-spacing: 0.5px; }
    input[type="text"], input[name="code"], select, input[type="file"], input[type="submit"], button {
        width: 100%; padding: 10px 12px; border-radius: 12px; border: 1px solid #a7e7f58c;
        background: #0b4568c9; color: white; font: inherit; }
    input:focus, select:focus, button:focus-visible { outline: 2px solid #d5ffff; outline-offset: 2px; }
    input::placeholder { color: #b7dbe6; opacity: 1; }
    select option { background: #164b69; color: white; }
    .row { display: flex; gap: 10px; margin-top: 4px; }
    .row > * { flex: 1; min-width: 0; }
    input[type="submit"], button { background: linear-gradient(#e9ffff, #9ae5ed); color: #124e68;
        font-weight: bold; cursor: pointer; margin-top: 20px; padding: 12px; }
    input[type="submit"]:hover, button:hover { background: #fff; }
    .hint { font-size: 12px; color: #c4eaf3; margin-top: 4px; }
    .message { padding: 12px; margin: 12px 0; border-radius: 12px; background: #174e6d;
        white-space: pre-wrap; overflow-wrap: anywhere; }
    .error { background: #843e4b; }
    summary { cursor: pointer; }
"""

HTML_TEMPLATE = """
<!DOCTYPE html>
<html>
<head>
    <title>Slab Zero - Content Manager</title>
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <style>""" + AERO_CSS + """</style>
    <script>
        function toggleCategoryInput() {
            var select = document.getElementById("category_select");
            var customInput = document.getElementById("custom_category");
            if (select.value === "__NEW__") {
                customInput.style.display = "block";
                customInput.required = true;
                customInput.focus();
            } else {
                customInput.style.display = "none";
                customInput.required = false;
            }
        }
    </script>
</head>
<body>
    <div class="card">
        <h2>Slab Zero Game Installer</h2>
        {% for category, message in get_flashed_messages(with_categories=true) %}
            <div class="message {{ category }}" role="status">{{ message }}</div>
        {% endfor %}
        <form method="POST" action="/install-native" enctype="multipart/form-data" onsubmit="document.getElementById('install-status').textContent = 'Uploading and building. This may take up to 30 minutes; keep this page open.';">
            <input type="hidden" name="csrf" value="{{ csrf }}">
            <label>Game Name</label>
            <input type="text" name="app_name" maxlength="100" required>
            <label>Creator / Author</label>
            <input type="text" name="author" value="Homebrew" maxlength="100">
            <label>Game Type</label>
            <select name="mode">
                <option value="native">ARM64 Linux game or ZIP</option>
                <option value="source">C/C++ source ZIP using CMake</option>
            </select>
            <label>Game File</label>
            <input type="file" name="game_file" required>
            <label>Executable Path (optional)</label>
            <input type="text" name="executable" placeholder="Leave blank to detect a single executable">
            <div class="hint">Relative to the uploaded game folder. Build outputs are in .slabzero-build/.</div>
            <label>Cover Art (optional)</label>
            <input type="file" name="icon_file" accept="image/*">
            <p class="hint">Only install games you trust. Builds run their scripts with your account's permissions. Windows executables and console ROMs cannot be converted to ARM64.</p>
            <label><input type="checkbox" name="trusted" value="yes" required> I trust this game and its build scripts.</label>
            <input type="submit" value="Install Native Game">
            <p id="install-status" role="status"></p>
        </form>

        <details>
        <summary>Advanced: existing content uploader</summary>
        <form method="POST" action="/upload" enctype="multipart/form-data">
            <input type="hidden" name="csrf" value="{{ csrf }}">
            
            <label>Target Category</label>
            <select id="category_select" name="category" onchange="toggleCategoryInput()">
                {% for cat in categories %}
                    <option value="{{ cat }}">{{ cat }}</option>
                {% endfor %}
                <option value="__NEW__">+ Create New Category...</option>
            </select>
            <input type="text" id="custom_category" name="custom_category" placeholder="Enter new category name..." style="display: none; margin-top: 8px;">

            <div class="row">
                <div>
                    <label>Game / App Name</label>
                    <input type="text" name="app_name" placeholder="e.g. Celeste Classic" required>
                </div>
                <div>
                    <label>Creator / Author</label>
                    <input type="text" name="author" placeholder="e.g. Matt Makes Games" value="Homebrew">
                </div>
            </div>

            <label>Execution Command or Target File</label>
            <input type="text" name="exec_cmd" placeholder="Leave blank to run uploaded file automatically">
            <div class="hint">Examples: <code>./sm64.exe -f</code>, <code>mgba -f game.gba</code>, or leave empty.</div>

            <label>Game Payload (.zip, .gba, .p8, binary)</label>
            <input type="file" name="game_file" required>

            <label>Cover Art / Icon (Optional .png, .jpg)</label>
            <input type="file" name="icon_file" accept="image/*">

            <input type="submit" value="Install to Console">
        </form>
        </details>
    </div>
</body>
</html>
"""

LOGIN_TEMPLATE = """
<!doctype html>
<html><head><title>Slab Zero Installer</title><meta name="viewport" content="width=device-width, initial-scale=1">
<style>""" + AERO_CSS + """</style></head>
<body><main class="card">
<h2>Slab Zero Installer</h2>
<p>Enter the access code shown on the handheld.</p>
{% for category, message in get_flashed_messages(with_categories=true) %}<p role="alert">{{ message }}</p>{% endfor %}
<form method="post"><label>Access code <input name="code" autocomplete="off" required></label>
<button type="submit">Continue</button></form>
</main></body></html>
"""


@app.before_request
def require_access():
    if not ACCESS_CODE:
        return "Installer access code is not configured. Start it from the launcher.", 503
    if request.endpoint != "login" and not session.get("authenticated"):
        return redirect("/login")
    if request.method == "POST" and request.endpoint != "login":
        supplied = request.form.get("csrf", "")
        expected = session.get("csrf", "")
        if not expected or not hmac.compare_digest(supplied.encode("utf-8"), expected.encode("utf-8")):
            return "Invalid request token. Reload the installer and try again.", 403


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        supplied = request.form.get("code", "").strip()
        if hmac.compare_digest(supplied.encode("utf-8"), ACCESS_CODE.encode("utf-8")):
            session.clear()
            session["authenticated"] = True
            session["csrf"] = secrets.token_hex(16)
            return redirect("/")
        flash("Incorrect access code.", "error")
    return render_template_string(LOGIN_TEMPLATE)


@app.errorhandler(413)
def upload_too_large(error):
    return "Upload exceeds the 512 MiB limit.", 413

def sanitize_folder_name(name):
    """Converts a friendly title to a filesystem-safe folder name."""
    clean = re.sub(r'[^a-zA-Z0-9_\-]', '_', name.strip().lower())
    return clean or "unnamed_app"

def get_categories():
    if not os.path.exists(CONTENT_DIR):
        return ["Apps"]
    cats = [d for d in os.listdir(CONTENT_DIR) if os.path.isdir(os.path.join(CONTENT_DIR, d))]
    return sorted(cats) if cats else ["Apps"]

@app.route("/")
def index():
    return render_template_string(HTML_TEMPLATE, categories=get_categories(), csrf=session["csrf"])


@app.route("/install-native", methods=["POST"])
def upload_native():
    if request.form.get("trusted") != "yes":
        flash("Confirm that you trust the game and its build scripts.", "error")
        return redirect("/")
    try:
        target = install_native(
            CONTENT_DIR,
            request.files.get("game_file"),
            request.form.get("app_name", ""),
            request.form.get("author", ""),
            request.form.get("mode", ""),
            request.form.get("executable", ""),
            request.files.get("icon_file"),
        )
    except InstallError as exc:
        encoded = str(exc).encode("utf-8")
        if len(encoded) > 1200:
            encoded = encoded[:200] + b"\n...\n" + encoded[-950:]
        message = encoded.decode("utf-8", errors="ignore")
        flash(message, "error")
    except OSError as exc:
        app.logger.exception("Native game installation failed")
        flash(f"Installation failed: {exc}", "error")
    else:
        flash(f"Installed {target.name}. Return to the launcher to see it.", "success")
    return redirect("/")

@app.route("/upload", methods=["POST"])
def upload_file():
    # 1. Resolve Category
    chosen_cat = request.form.get("category", "Apps")
    if chosen_cat == "__NEW__":
        target_cat = request.form.get("custom_category", "Apps").strip()
    else:
        target_cat = chosen_cat
    
    if not target_cat:
        target_cat = "Apps"

    # 2. Extract Metadata
    app_name = request.form.get("app_name", "").strip() or "Untitled App"
    author = request.form.get("author", "").strip() or "Homebrew"
    exec_cmd = request.form.get("exec_cmd", "").strip()

    # 3. Create Dedicated App Folder inside Category
    folder_slug = sanitize_folder_name(app_name)
    app_dir = os.path.join(CONTENT_DIR, target_cat, folder_slug)
    os.makedirs(app_dir, exist_ok=True)

    # 4. Handle Main Game Payload
    game_file = request.files.get("game_file")
    main_filename = ""
    if game_file and game_file.filename:
        filename = game_file.filename
        save_path = os.path.join(app_dir, filename)
        game_file.save(save_path)

        if filename.lower().endswith(".zip"):
            try:
                with zipfile.ZipFile(save_path, 'r') as zip_ref:
                    zip_ref.extractall(app_dir)
                os.remove(save_path)
            except Exception:
                pass
        else:
            main_filename = filename

    # 5. Handle Icon Upload
    icon_file = request.files.get("icon_file")
    if icon_file and icon_file.filename:
        # Standardize to icon.png in the app root
        icon_path = os.path.join(app_dir, "icon.png")
        icon_file.save(icon_path)

    # 6. Generate app.json Manifest
    manifest_path = os.path.join(app_dir, "app.json")
    
    # If app.json already existed in an extracted zip, update it; otherwise create fresh
    manifest_data = {}
    if os.path.exists(manifest_path):
        try:
            with open(manifest_path, "r", encoding="utf-8") as f:
                manifest_data = json.load(f)
        except Exception:
            manifest_data = {}

    manifest_data["name"] = app_name
    manifest_data["author"] = author
    manifest_data["order"] = manifest_data.get("order", 10)

    # Autodetect run command if left blank
    if exec_cmd:
        manifest_data["exec"] = exec_cmd
    elif not manifest_data.get("exec"):
        if main_filename.lower().endswith(".gba"):
            manifest_data["exec"] = f"mgba -f {main_filename}"
        elif main_filename.lower().endswith(".p8"):
            manifest_data["exec"] = f"fake08 {main_filename}"
        elif main_filename:
            manifest_data["exec"] = f"./{main_filename}"
        else:
            manifest_data["exec"] = ""

    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest_data, f, indent=2)

    return redirect("/")

if __name__ == "__main__":
    def stop_server(signum, frame):
        cancel_builds()
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, stop_server)
    signal.signal(signal.SIGINT, stop_server)
    app.run(host="0.0.0.0", port=8080)