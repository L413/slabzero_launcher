import os
import re
import json
import zipfile
from flask import Flask, request, redirect, render_template_string

app = Flask(__name__)

# Base path: points to root 'content/' directory (2 levels up from content/System/web_manager/)
CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
CONTENT_DIR = os.path.abspath(os.path.join(CURRENT_DIR, "..", ".."))

HTML_TEMPLATE = """
<!DOCTYPE html>
<html>
<head>
    <title>Slab Zero - Content Manager</title>
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <style>
        body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: #0b1320; color: #e2e8f0; margin: 0; padding: 25px; display: flex; justify-content: center; }
        .card { background: #162238; border-radius: 12px; padding: 28px; max-width: 520px; width: 100%; box-shadow: 0 8px 24px rgba(0,0,0,0.6); border: 1px solid #1e3a5f; }
        h2 { margin-top: 0; color: #38bdf8; font-size: 22px; }
        label { display: block; margin: 14px 0 6px; font-weight: 600; font-size: 13px; color: #94a3b8; text-transform: uppercase; letter-spacing: 0.5px; }
        input[type="text"], select, input[type="file"], input[type="submit"] { width: 100%; box-sizing: border-box; padding: 10px 12px; border-radius: 6px; border: 1px solid #2d4263; background: #0a0f1d; color: white; font-size: 14px; outline: none; }
        input[type="text"]:focus, select:focus { border-color: #38bdf8; }
        .row { display: flex; gap: 10px; margin-top: 4px; }
        .row > * { flex: 1; }
        input[type="submit"] { background: #0284c7; border: none; font-weight: bold; cursor: pointer; margin-top: 20px; padding: 12px; transition: background 0.2s; }
        input[type="submit"]:hover { background: #0369a1; }
        .hint { font-size: 11px; color: #64748b; margin-top: 4px; }
    </style>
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
        <h2>Slab Zero Content Installer</h2>
        <form method="POST" action="/upload" enctype="multipart/form-data">
            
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
    </div>
</body>
</html>
"""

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
    return render_template_string(HTML_TEMPLATE, categories=get_categories())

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
    app.run(host="0.0.0.0", port=8080)