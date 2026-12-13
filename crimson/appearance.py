"""Appearance settings for Crimson: accent palettes, defaults, validation and the native (GTK) window styling.

Colours are never stored per palette. The whole UI is drawn in the original crimson palette and a palette is just a
hue shift applied to every warm colour (the same maths runs in ui.html), so one number restyles everything.
"""
import colorsys
from typing import Any, Dict

BASE_HUE = 3.4  # hue of the original accent, #ff3b30

# key -> (display name, hue shift in degrees). "crimson" is the original look.
PALETTES: Dict[str, Dict[str, Any]] = {
    "crimson": {"name": "Crimson", "shift": 0},
    "ember": {"name": "Ember", "shift": 21},
    "rose": {"name": "Rose", "shift": -26},
    "violet": {"name": "Violet", "shift": 262},
    "ice": {"name": "Ice", "shift": 205},
    "mint": {"name": "Mint", "shift": 155},
}

DEFAULTS: Dict[str, Any] = {
    "accent": "crimson",  # palette key
    "glass": 0.74,        # window opacity: 0.30 (see-through) .. 1.0 (solid)
    "scale": 1.0,         # interface size
    "viz": "bars",        # bars | ring | wave
    "glow": True,         # blurred cover glow behind the player
    "calm": False,        # no animations or transitions
}
VIZ = ("bars", "ring", "wave")


def rot(r: int, g: int, b: int, shift: float):
    """Rotate the hue of an RGB colour by `shift` degrees (same algorithm as rot() in ui.html)."""
    h, l, s = colorsys.rgb_to_hls(r / 255, g / 255, b / 255)
    h = (h + shift / 360.0) % 1.0
    r2, g2, b2 = colorsys.hls_to_rgb(h, l, s)
    return round(r2 * 255), round(g2 * 255), round(b2 * 255)


def _num(v: Any, lo: float, hi: float, default: float) -> float:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return default
    if x != x:
        return default
    return round(min(hi, max(lo, x)), 2)


def sanitize(values: Any, base: Dict[str, Any] = None) -> Dict[str, Any]:
    """Return a complete, valid settings dict from `base` plus whatever valid keys `values` carries."""
    out = dict(base or DEFAULTS)
    if not isinstance(values, dict):
        return out
    if values.get("accent") in PALETTES:
        out["accent"] = values["accent"]
    if "glass" in values:
        out["glass"] = _num(values["glass"], 0.30, 1.0, out["glass"])
    if "scale" in values:
        out["scale"] = _num(values["scale"], 0.85, 1.30, out["scale"])
    if values.get("viz") in VIZ:
        out["viz"] = values["viz"]
    for k in ("glow", "calm"):
        if isinstance(values.get(k), bool):
            out[k] = values[k]
    return out


def gtk_css(accent: str, glass: float) -> str:
    """Styling for the native window frame and title bar (the rest is drawn by ui.html)."""
    sh = PALETTES.get(accent, PALETTES["crimson"])["shift"]
    c = lambda r, g, b: "%d, %d, %d" % rot(r, g, b, sh)
    acc, tint, rose = c(255, 59, 48), c(255, 180, 168), c(255, 227, 223)
    hexacc = "#%02x%02x%02x" % rot(255, 59, 48, sh)
    return f"""
.crimson-root {{
    background-color: rgba({c(16, 8, 7)}, {glass:.2f});
    border: 1px solid rgba({tint}, 0.15);
}}
.crimson-titlebar {{
    background-color: rgba({c(24, 11, 10)}, {min(0.95, glass * 0.608):.2f});
    border-bottom: 1px solid rgba({tint}, 0.08);
}}
.crimson-dot {{ background-color: {hexacc}; }}
button.win-btn:hover {{ background-color: rgba({tint}, 0.11); color: rgb({rose}); }}
button.win-btn.active {{ color: {hexacc}; background-color: rgba({acc}, 0.14); }}
button.win-btn.close:hover {{ background-color: rgba({acc}, 0.85); color: #ffffff; }}
"""


def public_palettes() -> Dict[str, Dict[str, Any]]:
    return {k: dict(v) for k, v in PALETTES.items()}
