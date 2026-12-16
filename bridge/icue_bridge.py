"""Bridge between Luna Lumia and Corsair iCUE. Runs on the Windows PC that runs iCUE.

iCUE's SDK only works on the same machine, while Lumia runs in Docker, so this
small HTTP server takes whole-device colors from Lumia and hands them to iCUE.
It holds exclusive lighting control while it runs, so iCUE's own effects stay
hidden; stop the bridge and iCUE's lighting returns.

Needs the ``cuesdk`` package and a token (at least 32 characters) in
``icue_token.txt`` beside this file, matching this PC's token on the Lumia side.
``install.ps1`` sets all of this up. ``icue_bridge.json`` beside this file is optional:

    {"bind": "0.0.0.0", "port": 6743, "device_types": ["keyboard", "mouse"]}

``device_types`` picks what the bridge controls, from the names in DEVICE_TYPES. Leave out
anything another program drives; iCUE also lists ASUS boards, which OpenRGB usually drives.

    GET /devices                    -> [{"device": name, "led_count": n}, ...]
    PUT /devices/<name>/color       {"rgb": [r, g, b]}
    GET /devices/<name>/keys        -> [{"key": "W", "x": x, "y": y}, ...]  every LED, by name
    PUT /devices/<name>/keys        {"default": [r, g, b] or null, "keys": {"W": [r, g, b], ...}}
    PUT /hotkeys                    {"combos": ["Ctrl+Alt+1", ...], "open": {"Ctrl+Alt+U": "ubuntu"}}
                                    -> {"boot", "registered", "refused": {combo: why}}
    GET /hotkeys/presses?after=n&wait=s -> {"boot", "seq", "presses": [{"seq", "combo", "at", "opened"?}, ...]}
    GET /apps                       -> [{"app": "vscode", "label": "Visual Studio Code"}, ...]
    POST /apps/<app>/open           -> {"ok": true}
    GET /fans                       -> {"mode", "modes", "ready", "fans": [{"id", "name"}], "presets", "floor",
                                        "running", "fan_control", "error"}
    PUT /fans                       {"mode": "silent" | "standard" | "turbo" | "full speed",
                                     "speeds": {fan id: percent, ...}?}
    PUT /wallpaper                  {"image_base64": JPEG, PNG or BMP, "style": "fill" | "fit" | ...?}
                                    -> {"ok": true, "file": name}

The wallpaper is a scheme's, sent by Lumia when the scheme plays on this PC's lights. The bridge keeps only the
picture it shows now, in wallpapers\ beside this file, and sets it for the signed-in user.

Fan modes are presets of a speed per motherboard fan, applied through FanControl by the fan helper
(lumia_fans.ps1, run as admin at sign-in by ``install.ps1 -Fans``) because FanControl runs as admin.
``speeds`` changes that mode's preset as it switches. The bridge asks the helper through
fans_request.json beside this file and reads fans_state.json, so it never runs as admin itself.

A hotkey in "open" opens that app here, at once, without waiting for Lumia. Apps come only from this
PC's own list (APPS below, plus "apps" in icue_bridge.json), so Lumia names an app and never sends a
command: whoever holds the token can open these apps and nothing else.

Hotkeys are key combinations Windows hands to the bridge (RegisterHotKey) wherever they are pressed;
Lumia waits on /hotkeys/presses for them and plays the scheme each one is for. A combination another
program already holds is refused, and said so. ``boot`` changes when the bridge restarts, so Lumia
knows to send its hotkeys again.

A keyboard's LEDs are named after their keys (``Escape``, ``W``, ``Space``, ``Keypad7``), from
iCUE's key IDs; other LEDs are named by their group and number (``Mouse 1``). ``x`` and ``y``
are the LED's center in iCUE's layout units from the device's top left, so patterns can follow rows,
columns, or distance. Keys left out keep their color, or take ``default`` when it is given.
"""

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from functools import reduce
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from operator import or_
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

NOT_FOUND = "Not found"
# A lights request waits this long for the one before it; an iCUE call stuck this long makes the bridge restart.
LIGHTS_WAIT_SECONDS = 5.0
STUCK_SECONDS = 20.0
NOT_ANSWERING = "iCUE is not answering; the bridge restarts itself shortly"
ALPHA = 255
MAX_BODY_BYTES = 1024
MAX_KEYS_BODY_BYTES = 64 * 1024  # a color for each of a full keyboard's keys
MAX_WALLPAPER_BODY_BYTES = 32 * 1024 * 1024  # a large picture, in base64
DEVICE_TYPES = {
    "keyboard": "CDT_Keyboard",
    "mouse": "CDT_Mouse",
    "mousemat": "CDT_Mousemat",
    "headset": "CDT_Headset",
    "headset_stand": "CDT_HeadsetStand",
    "fan_led_controller": "CDT_FanLedController",
    "led_controller": "CDT_LedController",
    "memory_module": "CDT_MemoryModule",
    "cooler": "CDT_Cooler",
    "motherboard": "CDT_Motherboard",
    "graphics_card": "CDT_GraphicsCard",
    "touchbar": "CDT_Touchbar",
    "game_controller": "CDT_GameController",
}

log = logging.getLogger("icue_bridge")


def led_name(sdk_types, luid: int) -> str:
    """A keyboard key's name ("W", "Space"), or another LED's group and number ("Mouse 1")."""
    group, value = luid >> 16, luid & 0xFFFF
    groups = getattr(getattr(sdk_types, "CorsairLedGroup", None), "_reverse_map_", {})
    keys = getattr(getattr(sdk_types, "CorsairLedId_Keyboard", None), "_reverse_map_", {})
    group_name = groups.get(group, f"CLG_{group}")
    if group_name == "CLG_Keyboard" and value in keys:
        return keys[value].removeprefix("CLK_")
    return f"{group_name.removeprefix('CLG_')} {value}"


@dataclass(frozen=True)
class BridgeConfig:
    bind: str = "0.0.0.0"
    port: int = 6743
    device_types: tuple[str, ...] = ("keyboard", "mouse")
    # More apps a hotkey may open, or changes to the built-in ones: {"name": {"label", "run", "args", "admin"}}.
    apps: tuple[tuple[str, dict], ...] = ()

    @classmethod
    def load(cls, path: Path) -> "BridgeConfig":
        """Read the optional settings file, refusing anything it does not understand."""
        if not path.exists():
            return cls()
        settings = json.loads(path.read_text())
        unknown = set(settings) - {"bind", "port", "device_types", "apps"}
        if unknown:
            raise ValueError(f"Unknown settings in {path.name}: {sorted(unknown)}")
        config = cls(
            settings.get("bind", cls.bind),
            settings.get("port", cls.port),
            tuple(settings.get("device_types", cls.device_types)),
            tuple((settings.get("apps") or {}).items()),
        )
        for name, app in config.apps:
            if not APP_NAME.fullmatch(name) or not isinstance(app, dict) or not isinstance(app.get("run"), str) \
                    or set(app) - {"label", "run", "args", "admin", "fallback"}:
                raise ValueError(f"apps.{name} must be {{\"run\": program, \"args\", \"label\", \"admin\"}}, named a-z 0-9 _ -")
        bad_types = set(config.device_types) - set(DEVICE_TYPES)
        if bad_types or not config.device_types:
            raise ValueError(f"device_types must come from {sorted(DEVICE_TYPES)}")
        if not isinstance(config.port, int) or not 1 <= config.port <= 65535:
            raise ValueError("port must be from 1 to 65535")
        return config


class ICueUnavailable(RuntimeError):
    """iCUE is not running, or refused the SDK session."""


class ICueLights:
    """Whole-device colors through the iCUE SDK, surviving iCUE restarts."""

    def __init__(self, sdk, sdk_types, device_types=BridgeConfig.device_types) -> None:
        self.sdk, self.types = sdk, sdk_types
        kinds = sdk_types.CorsairDeviceType
        self.device_mask = reduce(or_, (getattr(kinds, DEVICE_TYPES[name]) for name in device_types))
        self.lock = threading.Lock()
        self.connected = False
        self.devices: dict[str, list] = {}  # model -> [device id, LED ids]
        self.layouts: dict[str, list[dict]] = {}  # model -> [{"key", "id", "x", "y"}, ...]
        self.controlled: set[str] = set()  # iCUE refuses a second request for the same device
        self.colors: dict[str, tuple[int, int, int]] = {}
        self.key_colors: dict[str, dict[int, tuple[int, int, int]]] = {}  # model -> LED id -> color, for per-key patterns
        # iCUE can list no devices for a moment after a session opens.
        self.takeover_attempts, self.takeover_delay_seconds = 30, 1.0
        self.busy_since: float | None = None  # when the request holding the lock took it

    @contextmanager
    def held(self, wait: float = LIGHTS_WAIT_SECONDS):
        """The lights lock, or ICueUnavailable after ``wait`` seconds when a stuck iCUE call holds it.

        Without the limit every request behind a stuck call waits for ever, and the bridge fills with threads.
        """
        if not self.lock.acquire(timeout=wait):
            raise ICueUnavailable(NOT_ANSWERING)
        self.busy_since = time.monotonic()
        try:
            yield
        finally:
            self.busy_since = None
            self.lock.release()

    def stuck(self, limit: float = STUCK_SECONDS) -> bool:
        """Whether an iCUE call has held the lock for longer than ``limit`` seconds."""
        since = self.busy_since
        return since is not None and time.monotonic() - since > limit

    def start(self) -> None:
        error = self.sdk.connect(self.on_state_changed)
        if error != self.types.CorsairError.CE_Success:
            raise ICueUnavailable(f"Could not start the iCUE session: {error}")

    def on_state_changed(self, event) -> None:
        log.info("iCUE session: %s", event.state)
        connected = event.state == self.types.CorsairSessionState.CSS_Connected
        # SDK calls are not allowed inside its callback.
        threading.Thread(target=self.sync, args=(connected,), daemon=True).start()

    def sync(self, connected: bool) -> None:
        with self.held():
            self.connected = connected
            self.devices, self.controlled = {}, set()
        if connected:
            self._take_over()

    def _take_over(self) -> None:
        """Retake control after a session opens and show what Lumia last set, even with no scheme playing."""
        for _ in range(self.takeover_attempts):
            with self.held():
                if not self.connected:
                    return
                try:
                    self._load_devices()
                    self._repaint()
                    if self.devices:
                        return
                except ICueUnavailable as error:  # a later attempt or Lumia's next command tries again
                    log.warning("Could not take over iCUE's devices: %s", error)
            time.sleep(self.takeover_delay_seconds)

    def _repaint(self) -> None:
        """Show again the colors Lumia last set on each device that is here."""
        for name, rgb in self.colors.items():
            if name in self.devices:
                self._paint(name, rgb)
        for name, colors in self.key_colors.items():
            if name in self.devices:
                self._paint_leds(name, colors)

    def _check(self, error) -> None:
        if error != self.types.CorsairError.CE_Success:
            raise ICueUnavailable(f"iCUE refused the request: {error}")

    def _load_devices(self) -> None:
        wanted = self.types.CorsairDeviceFilter(device_type_mask=self.device_mask)
        found, error = self.sdk.get_devices(wanted)
        self._check(error)
        devices, layouts = {}, {}
        for device in found:
            leds, error = self.sdk.get_led_positions(device.device_id)
            self._check(error)
            layouts[device.model] = [
                {"key": led_name(self.types, led.id), "id": led.id,
                 "x": round(getattr(led, "cx", 0.0), 1), "y": round(getattr(led, "cy", 0.0), 1)}
                for led in leds
            ]
            if device.device_id not in self.controlled:
                self._check(
                    self.sdk.request_control(
                        device.device_id, self.types.CorsairAccessLevel.CAL_ExclusiveLightingControl
                    )
                )
                self.controlled.add(device.device_id)
            devices[device.model] = [device.device_id, [led.id for led in leds]]
        self.devices, self.layouts = devices, layouts
        log.info("iCUE devices: %s", {name: len(item[1]) for name, item in self.devices.items()})

    def _ready(self) -> None:
        if not self.connected:
            raise ICueUnavailable("iCUE is not connected")
        if not self.devices:  # devices can show up after the session opens
            self._load_devices()

    def _paint(self, name: str, rgb: tuple[int, int, int]) -> None:
        device_id, led_ids = self.devices[name]
        colors = [self.types.CorsairLedColor(led_id, *rgb, ALPHA) for led_id in led_ids]
        self._check(self.sdk.set_led_colors(device_id, colors))

    def _paint_leds(self, name: str, colors: dict[int, tuple[int, int, int]]) -> None:
        device_id, _ = self.devices[name]
        self._check(self.sdk.set_led_colors(
            device_id, [self.types.CorsairLedColor(led_id, *rgb, ALPHA) for led_id, rgb in colors.items()]
        ))

    def _device(self, name: str) -> None:
        self._ready()
        if name not in self.devices:
            self._load_devices()  # plugged in after the bridge connected
        if name not in self.devices:
            raise LookupError(f"iCUE has no device named {name!r}")

    def keys(self, name: str) -> list[dict]:
        """Every LED of a device by name, with its position in iCUE's layout units."""
        with self.held():
            self._device(name)
            return [{"key": led["key"], "x": led["x"], "y": led["y"]} for led in self.layouts[name]]

    def set_keys(self, name: str, default: tuple[int, int, int] | None, keys: dict[str, tuple[int, int, int]]) -> dict:
        """Color LEDs by name; the rest keep their color, or take ``default`` when given.

        Names are matched without regard to case. Names the device does not have are
        returned as ``unknown`` rather than refused, so one pattern can serve keyboards
        with and without a keypad or media keys.
        """
        with self.held():
            self._device(name)
            by_name = {led["key"].casefold(): led["id"] for led in self.layouts[name]}
            current = dict(self.key_colors.get(name) or {})
            if not current and name in self.colors:
                current = {led_id: self.colors[name] for led_id in by_name.values()}
            if default is not None:
                current = {led_id: default for led_id in by_name.values()}
            unknown = [key for key in keys if key.casefold() not in by_name]
            for key, rgb in keys.items():
                if key.casefold() in by_name:
                    current[by_name[key.casefold()]] = rgb
            self._paint_leds(name, current)
            self.key_colors[name] = current
            self.colors.pop(name, None)
            return {"ok": True, "painted": len(current), "unknown": unknown}

    def list(self) -> list[dict]:
        with self.held():
            self._ready()
            return [{"device": name, "led_count": len(item[1])} for name, item in self.devices.items()]

    def set_color(self, name: str, rgb: tuple[int, int, int]) -> None:
        with self.held():
            self._ready()
            if name not in self.devices:
                self._load_devices()  # plugged in after the bridge connected
            if name not in self.devices:
                raise LookupError(f"iCUE has no device named {name!r}")
            self._paint(name, rgb)
            self.colors[name] = rgb
            self.key_colors.pop(name, None)


# Windows virtual-key codes for the keys a hotkey may end with (the names Lumia's models.HOTKEY_KEYS uses).
MODIFIER_FLAGS = {"Alt": 0x1, "Ctrl": 0x2, "Shift": 0x4, "Win": 0x8}
MOD_NOREPEAT = 0x4000
VIRTUAL_KEYS = {
    **{chr(code): code for code in range(ord("A"), ord("Z") + 1)},
    **{str(digit): 0x30 + digit for digit in range(10)},
    **{f"F{n}": 0x6F + n for n in range(1, 25)},
    **{f"Num{n}": 0x60 + n for n in range(10)},
    "Space": 0x20, "Enter": 0x0D, "Tab": 0x09, "Escape": 0x1B, "Backspace": 0x08, "Insert": 0x2D,
    "Delete": 0x2E, "Home": 0x24, "End": 0x23, "PageUp": 0x21, "PageDown": 0x22, "Up": 0x26, "Down": 0x28,
    "Left": 0x25, "Right": 0x27, "PrintScreen": 0x2C, "Pause": 0x13, "NumMultiply": 0x6A, "NumAdd": 0x6B,
    "NumSubtract": 0x6D, "NumDivide": 0x6F, "NumDecimal": 0x6E, "VolumeUp": 0xAF, "VolumeDown": 0xAE,
    "VolumeMute": 0xAD, "MediaPlayPause": 0xB3, "MediaNext": 0xB0, "MediaPrevious": 0xB1, "MediaStop": 0xB2,
}
MAX_HOTKEYS = 64
APP_NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}")
# What a hotkey may open. "run" goes to ShellExecute, so a program on PATH or in App Paths works, as do
# shell: and URL targets; "admin" asks Windows to run it elevated (it shows the UAC prompt).
APPS: dict[str, dict] = {
    "ubuntu": {"label": "Ubuntu (WSL)", "run": "wsl.exe", "args": "~"},
    "vscode": {"label": "Visual Studio Code", "run": "%LOCALAPPDATA%\\Programs\\Microsoft VS Code\\Code.exe",
               "fallback": "code"},
    "edge": {"label": "Microsoft Edge", "run": "msedge.exe"},
    "explorer": {"label": "File Explorer", "run": "explorer.exe"},
    "powershell-admin": {"label": "PowerShell (admin)", "run": "powershell.exe", "admin": True},
    "powershell": {"label": "PowerShell", "run": "powershell.exe"},
    "terminal": {"label": "Windows Terminal", "run": "wt.exe"},
    "calculator": {"label": "Calculator", "run": "calc.exe"},
    "sticky-notes": {"label": "Sticky Notes", "run": "explorer.exe", "args": "shell:AppsFolder\\Microsoft.MicrosoftStickyNotes_8wekyb3d8bbwe!App"},
    "notepad": {"label": "Notepad", "run": "notepad.exe"},
    "task-manager": {"label": "Task Manager", "run": "taskmgr.exe"},
    "settings": {"label": "Settings", "run": "ms-settings:"},
    "steam": {"label": "Steam", "run": "%ProgramFiles(x86)%\\Steam\\steam.exe", "fallback": "steam://open/main"},
}


class AppLauncher:
    """Open this PC's listed apps by name."""

    def __init__(self, extra: tuple[tuple[str, dict], ...] = (), shell=None) -> None:
        self.apps = {**APPS, **dict(extra)}
        self.shell = shell

    def list(self) -> list[dict]:
        return [{"app": name, "label": app.get("label", name)} for name, app in self.apps.items()]

    def open(self, name: str) -> dict:
        app = self.apps.get(name)
        if app is None:
            raise LookupError(f"This PC has no app named {name!r}; add it under apps in icue_bridge.json")
        import os
        run = os.path.expandvars(app["run"])
        if app.get("fallback") and ("\\" in run or "/" in run) and not os.path.exists(run):
            run = app["fallback"]  # installed somewhere else: let Windows find it on PATH
        if self.shell is not None:
            self.shell(run, app.get("args", ""), bool(app.get("admin")))
            return {"ok": True}
        import ctypes
        verb = "runas" if app.get("admin") else "open"
        # Above 32 means it started; the UAC prompt for an admin app counts as started.
        result = ctypes.windll.shell32.ShellExecuteW(None, verb, run, app.get("args") or None, os.path.expanduser("~"), 1)
        if result <= 32:
            raise ValueError(f"Windows could not open {app.get('label', name)} ({run}): error {result}")
        log.info("Opened %s", name)
        return {"ok": True}
MAX_PRESSES = 100
WM_HOTKEY, WM_APP = 0x0312, 0x8000


def parse_combo(combo: str) -> tuple[int, int]:
    """"Ctrl+Alt+1" -> (modifier flags, virtual-key code)."""
    *modifiers, key = combo.split("+")
    if key not in VIRTUAL_KEYS or any(name not in MODIFIER_FLAGS for name in modifiers):
        raise ValueError(f"{combo!r} is not a hotkey this bridge knows")
    flags = MOD_NOREPEAT
    for name in modifiers:
        flags |= MODIFIER_FLAGS[name]
    return flags, VIRTUAL_KEYS[key]


class Win32Hotkeys:
    """RegisterHotKey on a thread of its own: Windows posts each press to the thread that registered it."""

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes

        self.ctypes, self.wintypes = ctypes, wintypes
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.kernel32 = ctypes.WinDLL("kernel32")

    def register(self, ident: int, flags: int, key: int) -> str | None:
        """None when Windows took it, else why not."""
        if self.user32.RegisterHotKey(None, ident, flags, key):
            return None
        code = self.ctypes.get_last_error()
        return "another program already uses it" if code == 1409 else f"Windows refused it (error {code})"

    def unregister(self, ident: int) -> None:
        self.user32.UnregisterHotKey(None, ident)

    def thread_id(self) -> int:
        return self.kernel32.GetCurrentThreadId()

    def wake(self, thread_id: int) -> None:
        self.user32.PostThreadMessageW(thread_id, WM_APP, 0, 0)

    def messages(self):
        """Yield (message, wParam) until the queue is told to quit."""
        message = self.wintypes.MSG()
        while self.user32.GetMessageW(self.ctypes.byref(message), None, 0, 0) > 0:
            yield message.message, message.wParam


class HotkeyListener:
    """Hold the hotkeys Lumia asks for, and keep their presses for it to collect."""

    def __init__(self, api=None, launcher: AppLauncher | None = None) -> None:
        self.api = api
        self.launcher = launcher or AppLauncher()
        self.opens: dict[str, str] = {}  # combo -> app it opens here
        self.boot = uuid.uuid4().hex[:12]
        self.lock = threading.Condition()
        self.wanted: list[str] = []
        self.registered: dict[int, str] = {}  # id -> combo
        self.refused: dict[str, str] = {}
        self.presses: list[dict] = []
        self.seq = 0
        self.applied = threading.Event()
        self.thread_id: int | None = None

    def start(self) -> None:
        if self.api is None:
            if sys.platform != "win32":
                return
            self.api = Win32Hotkeys()
        ready = threading.Event()
        threading.Thread(target=self._loop, args=(ready,), daemon=True, name="hotkeys").start()
        ready.wait(5)

    def _loop(self, ready: threading.Event) -> None:
        self.thread_id = self.api.thread_id()
        ready.set()
        for message, ident in self.api.messages():
            if message == WM_APP:
                self._apply()
            elif message == WM_HOTKEY:
                self.pressed(ident)

    def _apply(self) -> None:
        """On the hotkey thread: register what is wanted and drop the rest."""
        with self.lock:
            wanted = list(self.wanted)
        for ident in self.registered.copy():
            self.api.unregister(ident)
        registered, refused = {}, {}
        for ident, combo in enumerate(wanted, start=1):
            try:
                why = self.api.register(ident, *parse_combo(combo))
            except ValueError as error:
                why = str(error)
            if why:
                refused[combo] = why
            else:
                registered[ident] = combo
        with self.lock:
            self.registered, self.refused = registered, refused
        log.info("Hotkeys: %s registered, refused %s", sorted(registered.values()), refused)
        self.applied.set()

    def set(self, combos: list[str], opens: dict[str, str] | None = None) -> dict:
        if not isinstance(combos, list) or len(combos) > MAX_HOTKEYS or not all(isinstance(c, str) for c in combos):
            raise ValueError(f"combos must be a list of at most {MAX_HOTKEYS} key combinations")
        opens = opens or {}
        if not isinstance(opens, dict) or not all(isinstance(app, str) for app in opens.values()):
            raise ValueError("open must map key combinations to app names")
        if self.api is None:
            raise ValueError("Hotkeys need Windows")
        with self.lock:
            self.wanted = list(dict.fromkeys([*combos, *opens]))
            self.opens = dict(opens)
        self.applied.clear()
        self.api.wake(self.thread_id)
        self.applied.wait(5)
        with self.lock:
            return {"boot": self.boot, "registered": sorted(self.registered.values()), "refused": dict(self.refused)}

    def pressed(self, ident: int) -> None:
        with self.lock:
            combo = self.registered.get(ident)
            if combo is None:
                return
            app = self.opens.get(combo)
        press = {"combo": combo, "at": time.time()}
        if app:
            try:
                self.launcher.open(app)
                press["opened"] = app
            except (LookupError, ValueError, OSError) as error:
                log.warning("Hotkey %s could not open %s: %s", combo, app, error)
                press["error"] = str(error)
        with self.lock:
            self.seq += 1
            self.presses = [*self.presses, {"seq": self.seq, **press}][-MAX_PRESSES:]
            self.lock.notify_all()

    def wait_presses(self, after: int | None, wait: float) -> dict:
        """Presses after ``after``, waiting up to ``wait`` seconds (at most 25) for one."""
        with self.lock:
            if after is not None:
                self.lock.wait_for(lambda: self.seq > after, timeout=max(0.0, min(wait, 25.0)))
            newer = [press for press in self.presses if after is not None and press["seq"] > after]
            return {"boot": self.boot, "seq": self.seq, "presses": newer}


class BridgeServer(ThreadingHTTPServer):
    # On Windows, address reuse lets a second bridge share the port, and two bridges fight over the lights.
    allow_reuse_address = False


def parse_rgb(body: bytes) -> tuple[int, int, int]:
    rgb = json.loads(body)["rgb"]
    if len(rgb) != 3 or not all(isinstance(value, int) and 0 <= value <= 255 for value in rgb):
        raise ValueError("rgb must be three integers from 0 to 255")
    return tuple(rgb)


def parse_keys(body: bytes) -> tuple[tuple[int, int, int] | None, dict[str, tuple[int, int, int]]]:
    payload = json.loads(body)
    keys = payload.get("keys") or {}
    if not isinstance(keys, dict) or not all(isinstance(key, str) and key for key in keys):
        raise ValueError("keys must map key names to [r, g, b]")
    default = payload.get("default")
    as_rgb = lambda value: parse_rgb(json.dumps({"rgb": value}).encode())
    return (as_rgb(default) if default is not None else None), {key: as_rgb(rgb) for key, rgb in keys.items()}


FAN_MODES = ("silent", "standard", "turbo", "full speed")
FAN_ID = re.compile(r"[A-Za-z0-9/_.\-]{1,80}")  # FanControl's control ids, e.g. /lpc/nct6701d/control/0
NO_FAN_HELPER = "Fan control is not set up on this PC: run bridge/install.ps1 -Fans from an admin PowerShell"


class FanModes:
    """The motherboard's fan mode, through the fan helper that runs as admin beside the bridge."""

    def __init__(self, folder: Path, wait: float = 8.0, stale: float = 60.0) -> None:
        self.request = folder / "fans_request.json"
        self.state_file = folder / "fans_state.json"
        self.wait, self.stale = wait, stale

    def state(self) -> dict:
        for _ in range(5):  # the helper may be replacing the file just then
            try:
                state = json.loads(self.state_file.read_text(encoding="utf-8-sig"))
                break
            except FileNotFoundError as error:
                raise LookupError(NO_FAN_HELPER) from error
            except (ValueError, PermissionError):
                time.sleep(0.05)
        else:
            raise ICueUnavailable("The fan helper's state could not be read")
        ready = state.get("ready") or []
        state["ready"] = [ready] if isinstance(ready, str) else ready  # PowerShell writes a list of one as the item
        state["running"] = time.time() - float(state.get("at") or 0) < self.stale
        state["modes"] = list(FAN_MODES)
        return state

    @staticmethod
    def parse(body: bytes) -> tuple[str, dict[str, int] | None]:
        ask = json.loads(body or b"{}")
        mode = str(ask.get("mode") or "").strip().lower().replace("_", " ").replace("-", " ")
        mode = "full speed" if mode in ("fullspeed", "full") else mode
        if mode not in FAN_MODES:
            raise ValueError(f"Fan mode must be one of: {', '.join(FAN_MODES)}")
        speeds = ask.get("speeds")
        if speeds is None:
            return mode, None
        if not isinstance(speeds, dict) or len(speeds) > 16:
            raise ValueError("speeds maps fan ids to percents")
        checked = {}
        for fan, percent in speeds.items():
            if not FAN_ID.fullmatch(str(fan)) or isinstance(percent, bool) or not isinstance(percent, (int, float)):
                raise ValueError(f"Not a fan speed: {fan!r}: {percent!r}")
            checked[str(fan)] = max(0, min(100, round(percent)))
        return mode, checked

    def set(self, body: bytes) -> dict:
        mode, speeds = self.parse(body)
        if not self.state()["running"]:
            raise ICueUnavailable("The fan helper is not running: sign out and in, or run install.ps1 -Fans as admin")
        ask = uuid.uuid4().hex
        temporary = self.request.with_suffix(".tmp")
        request = {"id": ask, "mode": mode, **({"speeds": speeds} if speeds else {})}
        temporary.write_text(json.dumps(request), encoding="utf-8")
        temporary.replace(self.request)
        deadline = time.monotonic() + self.wait
        while time.monotonic() < deadline:
            time.sleep(0.2)
            state = self.state()
            if state.get("id") == ask:
                if state.get("error"):
                    raise ICueUnavailable(state["error"])
                return state
        raise ICueUnavailable("The fan helper did not answer")


class OpenRgbProcess:
    """Restarts OpenRGB on this PC: ends it, and the keeper starts it again with its SDK server.

    For an OpenRGB that hangs while its server still listens, which the keeper alone would not notice.
    """

    NOT_RUNNING = "OpenRGB is not running on this PC; the keeper starts it within half a minute if it is set up"

    def __init__(self, run=subprocess.run) -> None:
        self.run = run

    def restart(self) -> dict:
        ended = self.run(["taskkill", "/IM", "OpenRGB.exe", "/F"], capture_output=True, text=True,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if ended.returncode != 0:
            raise LookupError(self.NOT_RUNNING)
        log.warning("Ended OpenRGB, as Lumia asked; the keeper starts it again")
        return {"restarting": True}


def windows_wallpaper(path: Path, style: str, tile: str) -> None:
    """Show ``path`` as the signed-in user's desktop wallpaper, and keep it after they sign out."""
    import ctypes
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Control Panel\Desktop", 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, "WallpaperStyle", 0, winreg.REG_SZ, style)
        winreg.SetValueEx(key, "TileWallpaper", 0, winreg.REG_SZ, tile)
    spi_setdeskwallpaper, spif_updateinifile, spif_sendchange = 0x0014, 0x01, 0x02
    if not ctypes.windll.user32.SystemParametersInfoW(spi_setdeskwallpaper, 0, str(path),
                                                      spif_updateinifile | spif_sendchange):
        raise ICueUnavailable("Windows did not take the wallpaper")


class DesktopWallpaper:
    """Sets this PC's desktop wallpaper to a picture Lumia sends: the wallpaper of a scheme it plays here."""

    FORMATS = {b"\xff\xd8\xff": ".jpg", b"\x89PNG\r\n\x1a\n": ".png", b"BM": ".bmp"}
    # Windows' WallpaperStyle and TileWallpaper for each way of laying a picture on the desktop.
    STYLES = {"fill": ("10", "0"), "fit": ("6", "0"), "stretch": ("2", "0"), "center": ("0", "0"),
              "span": ("22", "0"), "tile": ("0", "1")}

    def __init__(self, folder: Path, show=windows_wallpaper) -> None:
        self.folder, self.show = folder, show

    def set(self, body: bytes) -> dict:
        request = json.loads(body)
        if not isinstance(request, dict) or not isinstance(request.get("image_base64"), str):
            raise ValueError("Send the picture as image_base64")
        style = request.get("style", "fill")
        if style not in self.STYLES:
            raise ValueError(f"style must be one of {sorted(self.STYLES)}")
        try:
            picture = base64.b64decode(request["image_base64"], validate=True)
        except ValueError as error:
            raise ValueError("image_base64 is not base64") from error
        suffix = next((suffix for magic, suffix in self.FORMATS.items() if picture.startswith(magic)), None)
        if suffix is None:
            raise ValueError("The wallpaper must be a JPEG, PNG or BMP picture")
        self.folder.mkdir(exist_ok=True)
        # Named by its content, so Windows sees a new file (and redraws) whenever the picture changes.
        path = self.folder / f"wallpaper_{hashlib.sha256(picture).hexdigest()[:16]}{suffix}"
        if not path.exists():
            temporary = path.with_suffix(".tmp")
            temporary.write_bytes(picture)
            temporary.replace(path)
        self.show(path, *self.STYLES[style])
        for old in self.folder.glob("wallpaper_*"):
            if old != path:
                old.unlink(missing_ok=True)
        log.info("Wallpaper set to %s (%s)", path.name, style)
        return {"ok": True, "file": path.name}


class BridgeHandler(BaseHTTPRequestHandler):
    """The bridge's HTTP API; make_handler gives it the lights, token, hotkeys, and fans it serves."""

    lights: ICueLights
    token: str
    hotkeys: HotkeyListener
    fans: FanModes
    openrgb: OpenRgbProcess
    wallpaper: DesktopWallpaper
    quit = staticmethod(os._exit)  # leaves at once, even with a thread stuck in iCUE

    protocol_version = "HTTP/1.1"

    def reply(self, status: int, payload) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def read_body(self, limit: int = MAX_BODY_BYTES) -> bytes:
        size = int(self.headers.get("Content-Length") or 0)
        if size > limit:
            raise ValueError("Body too large")
        return self.rfile.read(size)

    def authorized(self) -> bool:
        supplied = self.headers.get("Authorization", "")
        return hmac.compare_digest(supplied.encode(), f"Bearer {self.token}".encode())

    def guarded(self, action) -> None:
        if not self.authorized():
            self.close_connection = True
            return self.reply(401, {"error": "Unauthorized"})
        try:
            self.reply(200, action())
        except LookupError as error:
            self.reply(404, {"error": str(error)})
        except ICueUnavailable as error:
            self.reply(503, {"error": str(error)})
        except (ValueError, TypeError) as error:
            self.close_connection = True
            self.reply(400, {"error": str(error)})

    def do_GET(self) -> None:
        parts = self.path.split("/")
        url = urlsplit(self.path)
        if url.path == "/hotkeys/presses":
            query = parse_qs(url.query)

            def presses() -> dict:
                after = int(query["after"][0]) if "after" in query else None
                return self.hotkeys.wait_presses(after, float(query.get("wait", ["0"])[0]))

            self.guarded(presses)
        elif self.path == "/apps":
            self.guarded(self.hotkeys.launcher.list)
        elif self.path == "/devices":
            self.guarded(self.lights.list)
        elif self.path == "/fans":
            self.guarded(self.fans.state)
        elif len(parts) == 4 and parts[1] == "devices" and parts[3] == "keys":
            self.guarded(lambda: self.lights.keys(unquote(parts[2])))
        else:
            self.reply(404, {"error": NOT_FOUND})

    def do_PUT(self) -> None:
        parts = self.path.split("/")
        if self.path == "/hotkeys":
            def set_hotkeys() -> dict:
                body = json.loads(self.read_body(MAX_KEYS_BODY_BYTES))
                return self.hotkeys.set(body.get("combos"), body.get("open"))

            self.guarded(set_hotkeys)
        elif self.path == "/fans":
            self.guarded(lambda: self.fans.set(self.read_body()))
        elif self.path == "/wallpaper":
            self.guarded(lambda: self.wallpaper.set(self.read_body(MAX_WALLPAPER_BODY_BYTES)))
        elif len(parts) == 4 and parts[1] == "devices" and parts[3] == "color":
            name = unquote(parts[2])

            def apply() -> dict:
                self.lights.set_color(name, parse_rgb(self.read_body()))
                return {"ok": True}

            self.guarded(apply)
        elif len(parts) == 4 and parts[1] == "devices" and parts[3] == "keys":
            name = unquote(parts[2])
            self.guarded(lambda: self.lights.set_keys(name, *parse_keys(self.read_body(MAX_KEYS_BODY_BYTES))))
        else:
            self.close_connection = True
            self.reply(404, {"error": NOT_FOUND})

    def do_POST(self) -> None:
        parts = self.path.split("/")
        if self.path == "/restart":
            self.read_body()
            self.guarded(self.restart)
        elif self.path == "/openrgb/restart":
            self.read_body()
            self.guarded(self.openrgb.restart)
        elif len(parts) == 4 and parts[1] == "apps" and parts[3] == "open":
            self.read_body()
            self.guarded(lambda: self.hotkeys.launcher.open(unquote(parts[2])))
        else:
            self.close_connection = True
            self.reply(404, {"error": NOT_FOUND})

    def restart(self) -> dict:
        """Exit just after answering; the keeper starts the bridge again within half a minute."""
        log.warning("Restarting, as Lumia asked")
        threading.Timer(0.5, self.quit, args=(0,)).start()
        return {"restarting": True}

    def log_message(self, *args) -> None:
        pass  # scheme frames would flood the log


def make_handler(lights: ICueLights, token: str, hotkeys: HotkeyListener | None = None,
                 fans: FanModes | None = None, openrgb: OpenRgbProcess | None = None,
                 wallpaper: DesktopWallpaper | None = None):
    here = Path(__file__).resolve().parent
    return type("Handler", (BridgeHandler,), {
        "lights": lights, "token": token,
        "hotkeys": hotkeys or HotkeyListener(), "fans": fans or FanModes(here),
        "openrgb": openrgb or OpenRgbProcess(), "wallpaper": wallpaper or DesktopWallpaper(here / "wallpapers"),
    })


def watch(lights: ICueLights, quit=os._exit, interval: float = 5.0, rounds: int | None = None) -> None:
    """Exit when an iCUE call is stuck, so the keeper starts a fresh bridge with a fresh iCUE session."""
    while rounds is None or rounds > 0:
        time.sleep(interval)
        if lights.stuck():
            log.error("An iCUE call has been stuck for over %s seconds; restarting", STUCK_SECONDS)
            quit(3)
        if rounds is not None:
            rounds -= 1


def main() -> None:
    import cuesdk

    here = Path(__file__).resolve().parent
    logging.basicConfig(
        filename=here / "icue_bridge.log",
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    config = BridgeConfig.load(here / "icue_bridge.json")
    token = (here / "icue_token.txt").read_text().strip()
    if len(token) < 32:
        raise SystemExit("icue_token.txt must hold a token of at least 32 characters")
    lights = ICueLights(cuesdk.CueSdk(), cuesdk, config.device_types)
    # Bind first: a bridge that is already running must not see a second iCUE session open.
    try:
        hotkeys = HotkeyListener(launcher=AppLauncher(config.apps))
        server = BridgeServer((config.bind, config.port), make_handler(lights, token, hotkeys, FanModes(here)))
    except OSError as error:
        log.error("Port %s is taken, is another bridge running? %s", config.port, error)
        raise SystemExit(1) from error
    lights.start()
    hotkeys.start()
    threading.Thread(target=watch, args=(lights,), daemon=True).start()
    log.info("Listening on %s:%s for %s", config.bind, config.port, ", ".join(config.device_types))
    server.serve_forever()


if __name__ == "__main__":
    main()
