import json
from pathlib import Path


THEME_PATH = Path(__file__).with_name("theme.json")
REQUIRED = frozenset({
    "gradient_top", "gradient_bottom", "text", "text_muted", "text_on_accent",
    "text_overlay_icon", "surface_dark", "surface", "surface_light", "accent",
    "accent_alt", "accent_confirm", "accent_dim", "accent_warning", "border",
    "temperature_warning", "temperature_critical",
    "glass", "specular", "charge_bubble", "charge_specular", "charge_glow",
    "night_tint", "warning_shade", "transparent",
})


def load_theme(path=THEME_PATH):
    with open(path, encoding="utf-8") as file:
        values = json.load(file)
    if not isinstance(values, dict):
        raise ValueError("Theme must be a JSON object")
    missing = REQUIRED - values.keys()
    if missing:
        raise ValueError("Theme is missing colors: " + ", ".join(sorted(missing)))
    for name, value in values.items():
        if (not isinstance(value, list) or len(value) not in (3, 4)
                or any(type(component) is not int or not 0 <= component <= 255 for component in value)):
            raise ValueError(f"Invalid theme color: {name}")
    return {name: tuple(value) for name, value in values.items()}


COLORS = load_theme()


def color(name, alpha=None):
    value = COLORS[name]
    return value if alpha is None else value[:3] + (alpha,)
