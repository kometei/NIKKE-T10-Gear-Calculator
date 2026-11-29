"""NIKKE T10 装备计算器 — Unified Desktop Application Entrypoint.

Features:
- Exact MDP dynamic programming solver for NIKKE T10 Overload Gear:
  1. Unified Single-Piece Optimizer (Change Effects + Reset Values 1-15 Tiers)
  2. 4-Piece Global Stone Allocation Planner (Head / Chest / Gloves / Boots)
  3. Permanent Lock (Custom Modules) vs Temporary Lock (Custom Lock Keys) break-even solver
- 100% offline Ark Tactical UI served via local loopback HTTP inside Edge WebView2.
- Custom Q-version Scarlet icon injected into both Windows taskbar & window titlebar.
"""

from __future__ import annotations
import ctypes
import json
import sys
import threading
import time
import webbrowser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Optional, Tuple

from engine.constants import (
    AFFIXES,
    AFFIX_ORDER,
    CHARACTER_PRESETS,
    GEAR_SLOTS,
    SLOT_PROBS,
    TIER_PROBS,
    CostConfig,
)
from engine.solver_unified import UnifiedTarget, solve_unified_comparison
from engine.solver_quad import solve_quad_allocation

APP_TITLE = "NIKKE T10 装备计算器"
APP_USER_MODEL_ID = "Nikke.T10.GearCalculator.v1"


def resource_path(rel_path: str) -> Path:
    """Resolve resource path both in source tree and inside PyInstaller bundle."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / rel_path


def _parse_cost(cfg: Optional[dict]) -> CostConfig:
    c = cfg or {}
    return CostConfig(
        perm_lock_1_stones=float(c.get("perm_lock_1_stones", 2.0)),
        perm_lock_2_stones=float(c.get("perm_lock_2_stones", 3.0)),
        temp_lock_1_keys=float(c.get("temp_lock_1_keys", 20.0)),
        temp_lock_2_keys=float(c.get("temp_lock_2_keys", 30.0)),
        keys_per_stone=float(c.get("keys_per_stone", 60.0)),
        allow_temp_lock=bool(c.get("allow_temp_lock", True)),
        temp_lock_adds_roll_stone=bool(c.get("temp_lock_adds_roll_stone", True)),
    )


def _parse_unified_target(t: dict) -> UnifiedTarget:
    raw_tiers = t.get("target_tiers") or {}
    tiers_clean = {
        k: max(1, min(15, int(v)))
        for k, v in raw_tiers.items()
        if k in AFFIXES
    }
    return UnifiedTarget(
        mode=str(t.get("mode", "count")),
        required=tuple(t.get("required", [])),
        desired=tuple(t.get("desired", ["ELEM", "ATK", "AMMO"])),
        target_count=int(t.get("target_count", 2)),
        target_tiers=tiers_clean,
        weights=t.get("weights"),
        min_score=float(t.get("min_score", 2.0)),
        forbidden=tuple(t.get("forbidden", [])),
    )


class OptimizerAPI:
    """Backend API served to the desktop UI over local loopback HTTP."""

    def get_bootstrap(self) -> dict:
        return {
            "affixes": AFFIXES,
            "affix_order": AFFIX_ORDER,
            "gear_slots": GEAR_SLOTS,
            "slot_probs": list(SLOT_PROBS),
            "tier_probs": list(TIER_PROBS),
            "presets": CHARACTER_PRESETS,
            "default_cost": {
                "perm_lock_1_stones": 2,
                "perm_lock_2_stones": 3,
                "temp_lock_1_keys": 20,
                "temp_lock_2_keys": 30,
                "keys_per_stone": 60,
                "allow_temp_lock": True,
                "temp_lock_adds_roll_stone": True,
            },
        }

    def solve_unified(self, payload: dict) -> dict:
        try:
            slots = [s if s else None for s in payload.get("slots", [None, None, None])]
            tiers = [int(x) if x else 11 for x in payload.get("tiers", [11, 11, 11])]
            locks = [bool(x) for x in payload.get("locks", [False, False, False])]
            target = _parse_unified_target(payload.get("target", {}))
            cost = _parse_cost(payload.get("cost"))
            avail_keys = payload.get("available_keys")
            if avail_keys is not None and avail_keys != "":
                avail_keys = int(avail_keys)
            else:
                avail_keys = None
            return solve_unified_comparison(
                slots, tiers, locks, target, cost, available_keys=avail_keys
            )
        except Exception as exc:
            return {"feasible": False, "error": f"计算出错: {exc}"}

    def solve_quad(self, payload: dict) -> dict:
        try:
            pieces = payload.get("pieces", [])
            norm_pieces = []
            for p in pieces:
                norm_pieces.append({
                    "slots": [s if s else None for s in p.get("slots", [None, None, None])],
                    "locks": [bool(x) for x in p.get("locks", [False, False, False])],
                })
            global_needs = payload.get("global_needs", {})
            forbidden = payload.get("forbidden", [])
            min_total_lines = int(payload.get("min_total_lines", 0))
            desired_pool = payload.get("desired_pool", [])
            cost = _parse_cost(payload.get("cost"))
            avail_keys = payload.get("available_keys")
            if avail_keys is not None and avail_keys != "":
                avail_keys = int(avail_keys)
            else:
                avail_keys = None
            return solve_quad_allocation(
                pieces=norm_pieces,
                global_needs=global_needs,
                cost=cost,
                forbidden=forbidden,
                min_total_lines=min_total_lines,
                desired_pool=desired_pool,
                available_keys=avail_keys,
            )
        except Exception as exc:
            return {"feasible": False, "error": f"四件套规划出错: {exc}"}


def start_http_server(api: OptimizerAPI, ui_dir: Path, port: int = 0) -> Tuple[ThreadingHTTPServer, int]:
    """Tiny local HTTP server serving ui/ and /api/<method>."""

    class Handler(SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(ui_dir), **kwargs)

        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_POST(self) -> None:
            if not self.path.startswith("/api/"):
                self.send_error(404)
                return
            method_name = self.path[len("/api/"):]
            fn = getattr(api, method_name, None)
            if fn is None or method_name.startswith("_"):
                self.send_error(404)
                return
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length > 0 else b"{}"
            try:
                data = json.loads(raw.decode("utf-8")) if raw else {}
                res = fn(data) if method_name != "get_bootstrap" else fn()
            except Exception as exc:
                res = {"error": str(exc)}
            body = json.dumps(res, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            if self.path == "/api/get_bootstrap":
                body = json.dumps(api.get_bootstrap(), ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            super().do_GET()

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    actual_port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    return server, actual_port


def _set_windows_app_id() -> None:
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
    except Exception:
        pass


def _inject_window_icon(window_title: str, ico_path: Path) -> None:
    """Inject multi-res .ico into the live Win32 window (titlebar + taskbar)."""
    if sys.platform != "win32" or not ico_path.exists():
        return
    try:
        user32 = ctypes.windll.user32
        IMAGE_ICON = 1
        LR_LOADFROMFILE = 0x0010
        LR_DEFAULTSIZE = 0x0040
        WM_SETICON = 0x0080
        ICON_SMALL = 0
        ICON_BIG = 1

        ico_str = str(ico_path)
        h_icon_big = user32.LoadImageW(0, ico_str, IMAGE_ICON, 48, 48, LR_LOADFROMFILE)
        h_icon_small = user32.LoadImageW(0, ico_str, IMAGE_ICON, 16, 16, LR_LOADFROMFILE)
        if not h_icon_big:
            h_icon_big = user32.LoadImageW(0, ico_str, IMAGE_ICON, 0, 0, LR_LOADFROMFILE | LR_DEFAULTSIZE)
        if not h_icon_small:
            h_icon_small = h_icon_big

        for _ in range(30):
            hwnd = user32.FindWindowW(None, window_title)
            if hwnd:
                if h_icon_big:
                    user32.SendMessageW(hwnd, WM_SETICON, ICON_BIG, h_icon_big)
                if h_icon_small:
                    user32.SendMessageW(hwnd, WM_SETICON, ICON_SMALL, h_icon_small)
                return
            time.sleep(0.1)
    except Exception:
        pass


def main() -> None:
    _set_windows_app_id()
    api = OptimizerAPI()
    ui_dir = resource_path("ui")
    ico_path = resource_path("assets/app_icon.ico")
    server, port = start_http_server(api, ui_dir, port=0)
    url = f"http://127.0.0.1:{port}/index.html"

    use_web = "--web" in sys.argv
    if not use_web:
        try:
            import webview

            win = webview.create_window(
                title=APP_TITLE,
                url=url,
                width=1340,
                height=880,
                min_size=(1040, 700),
                background_color="#0B0E14",
            )

            def on_started() -> None:
                try:
                    if ico_path.exists() and getattr(win, "native", None) is not None:
                        import System.Drawing  # type: ignore
                        win.native.Icon = System.Drawing.Icon(str(ico_path))
                except Exception:
                    pass
                _inject_window_icon(APP_TITLE, ico_path)

            webview.start(on_started)
            server.shutdown()
            return
        except Exception as exc:
            print(f"[Fallback to browser mode] pywebview unavailable: {exc}")

    print(f"{APP_TITLE} running at {url}")
    if "--no-browser" not in sys.argv:
        webbrowser.open(url)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        server.shutdown()


if __name__ == "__main__":
    main()
