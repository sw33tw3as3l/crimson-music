"""Hyprland 0.56+ (Lua config) window helpers for Crimson drop-down and corner mini-mode."""
import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, Optional, Tuple


CRIMSON_CLASS = "dev.kiarez.Crimson"
FULL_W, FULL_H = 1040, 660
MINI_W, MINI_H = 376, 124
CORNER_MARGIN = 18


def launch_command() -> str:
    """Command that starts Crimson: the installed launcher, else this checkout."""
    return shutil.which("crimson") or f"{sys.executable} {Path(__file__).resolve().with_name('app.py')}"


def _hypr_json(cmd: str) -> Any:
    out = subprocess.check_output(["hyprctl", cmd, "-j"], text=True, timeout=3)
    return json.loads(out)


def eval_lua(code: str) -> bool:
    try:
        res = subprocess.run(
            ["hyprctl", "eval", code],
            capture_output=True,
            text=True,
            timeout=3,
        )
        return res.returncode == 0
    except Exception:
        return False


def find_crimson() -> Optional[Dict[str, Any]]:
    try:
        clients = _hypr_json("clients")
        for c in clients:
            if c.get("class") == CRIMSON_CLASS:
                return c
    except Exception:
        pass
    return None


def active_workspace() -> Tuple[int, str]:
    try:
        ws = _hypr_json("activeworkspace")
        return int(ws.get("id", 1)), str(ws.get("name", "1"))
    except Exception:
        return 1, "1"


def monitor_logical_rect(monitor_id: Optional[int] = None) -> Tuple[int, int, int, int]:
    """Return (x, y, logical_w, logical_h) for the given or focused monitor."""
    try:
        monitors = _hypr_json("monitors")
        chosen = None
        if monitor_id is not None:
            for m in monitors:
                if m.get("id") == monitor_id:
                    chosen = m
                    break
        if chosen is None:
            for m in monitors:
                if m.get("focused"):
                    chosen = m
                    break
        if chosen is None and monitors:
            chosen = monitors[0]
        if chosen:
            scale = float(chosen.get("scale") or 1.0)
            mx = int(chosen.get("x", 0))
            my = int(chosen.get("y", 0))
            lw = int(round(float(chosen.get("width", 1920)) / scale))
            lh = int(round(float(chosen.get("height", 1080)) / scale))
            return mx, my, lw, lh
    except Exception:
        pass
    return 0, 0, 1728, 972


def enter_mini_corner() -> bool:
    c = find_crimson()
    if not c:
        return False
    addr = f"address:{c['address']}"
    mx, my, lw, lh = monitor_logical_rect(c.get("monitor"))
    tx = mx + lw - MINI_W - CORNER_MARGIN
    ty = my + lh - MINI_H - CORNER_MARGIN
    lines = [f'hl.dispatch(hl.dsp.focus({{ window = "{addr}" }}))']
    if not c.get("floating"):
        lines.append(f'hl.dispatch(hl.dsp.window.float({{ action = "set", window = "{addr}" }}))')
    lines.append(f'hl.dispatch(hl.dsp.window.resize({{ x = {MINI_W}, y = {MINI_H}, "exact", window = "{addr}" }}))')
    lines.append(f'hl.dispatch(hl.dsp.window.move({{ x = {tx}, y = {ty}, "exact", window = "{addr}" }}))')
    if not c.get("pinned"):
        lines.append("hl.dispatch(hl.dsp.window.pin())")
    lines.append("hl.dispatch(hl.dsp.window.bring_to_top())")
    return eval_lua("; ".join(lines))


def exit_mini_corner() -> bool:
    c = find_crimson()
    if not c:
        return False
    addr = f"address:{c['address']}"
    mx, my, lw, lh = monitor_logical_rect(c.get("monitor"))
    tx = mx + max(20, (lw - FULL_W) // 2)
    ty = my + max(20, (lh - FULL_H) // 2)
    lines = [f'hl.dispatch(hl.dsp.focus({{ window = "{addr}" }}))']
    if c.get("pinned"):
        lines.append("hl.dispatch(hl.dsp.window.pin())")
    if not c.get("floating"):
        lines.append(f'hl.dispatch(hl.dsp.window.float({{ action = "set", window = "{addr}" }}))')
    lines.append(f'hl.dispatch(hl.dsp.window.resize({{ x = {FULL_W}, y = {FULL_H}, "exact", window = "{addr}" }}))')
    lines.append(f'hl.dispatch(hl.dsp.window.move({{ x = {tx}, y = {ty}, "exact", window = "{addr}" }}))')
    return eval_lua("; ".join(lines))


def toggle_dropdown() -> str:
    c = find_crimson()
    if not c:
        eval_lua("hl.exec_cmd(" + json.dumps(launch_command()) + ")")
        return "launched"

    addr = f"address:{c['address']}"
    ws_id, ws_name = active_workspace()
    c_ws = (c.get("workspace") or {}).get("name", "")
    c_ws_id = (c.get("workspace") or {}).get("id", -999)

    if c_ws == "special:crimson":
        mx, my, lw, lh = monitor_logical_rect()
        w, h = (c.get("size") or [FULL_W, FULL_H])
        is_mini = w <= MINI_W + 40 and h <= MINI_H + 40
        lines = [
            f'hl.dispatch(hl.dsp.window.move({{ workspace = "{ws_name}", follow = false, window = "{addr}" }}))',
            f'hl.dispatch(hl.dsp.focus({{ window = "{addr}" }}))',
        ]
        if not c.get("floating"):
            lines.append(f'hl.dispatch(hl.dsp.window.float({{ action = "set", window = "{addr}" }}))')
        if is_mini:
            tx = mx + lw - MINI_W - CORNER_MARGIN
            ty = my + lh - MINI_H - CORNER_MARGIN
            lines.append(f'hl.dispatch(hl.dsp.window.move({{ x = {tx}, y = {ty}, "exact", window = "{addr}" }}))')
            lines.append("hl.dispatch(hl.dsp.window.pin())")
        else:
            tx = mx + max(20, (lw - FULL_W) // 2)
            ty = my + max(20, (lh - FULL_H) // 2)
            lines.append(f'hl.dispatch(hl.dsp.window.resize({{ x = {FULL_W}, y = {FULL_H}, "exact", window = "{addr}" }}))')
            lines.append(f'hl.dispatch(hl.dsp.window.move({{ x = {tx}, y = {ty}, "exact", window = "{addr}" }}))')
        eval_lua("; ".join(lines))
        return "shown"

    if c_ws_id == ws_id or c.get("pinned"):
        lines = []
        if c.get("pinned"):
            lines.append(f'hl.dispatch(hl.dsp.focus({{ window = "{addr}" }}))')
            lines.append("hl.dispatch(hl.dsp.window.pin())")
        lines.append(f'hl.dispatch(hl.dsp.window.move({{ workspace = "special:crimson", follow = false, window = "{addr}" }}))')
        eval_lua("; ".join(lines))
        return "hidden"

    mx, my, lw, lh = monitor_logical_rect()
    lines = [
        f'hl.dispatch(hl.dsp.window.move({{ workspace = "{ws_name}", follow = false, window = "{addr}" }}))',
        f'hl.dispatch(hl.dsp.focus({{ window = "{addr}" }}))',
    ]
    if c.get("floating"):
        w, h = (c.get("size") or [FULL_W, FULL_H])
        tx = mx + max(20, (lw - w) // 2)
        ty = my + max(20, (lh - h) // 2)
        lines.append(f'hl.dispatch(hl.dsp.window.move({{ x = {tx}, y = {ty}, "exact", window = "{addr}" }}))')
    eval_lua("; ".join(lines))
    return "summoned"
