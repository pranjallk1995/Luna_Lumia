"""iCUE client: drive Corsair devices through the bridge on the PC that runs iCUE.

iCUE's SDK only works on its own machine, so ``bridge/icue_bridge.py`` runs there
and takes whole-device colors over HTTP. Each iCUE device becomes one Lumia light,
so schemes, schedules, weather and music treat it like any bulb.
"""

import asyncio
import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

from app.integrations.solid_color import SolidColors

NOT_FOUND = "Not found"
DEFAULT_PORT = 6743
SCHEME = "icue://"
FANS_NOT_SET_UP = "This iCUE bridge has no fan modes yet: update it and run bridge/install_fans.ps1 as admin"
UPDATE_BRIDGE = "This iCUE bridge cannot color single keys yet: update it on the PC with bridge/install.ps1"
NO_WALLPAPERS = "This iCUE bridge cannot set wallpapers yet: update it on the PC with bridge/install.ps1"

# Names a per-key color may use for many keys at once, as iCUE names a full-size keyboard's keys.
KEY_GROUPS: dict[str, tuple[str, ...]] = {
    "letters": tuple("ABCDEFGHIJKLMNOPQRSTUVWXYZ"),
    "numbers": tuple("1234567890"),
    "function": tuple(f"F{n}" for n in range(1, 13)),
    "wasd": ("W", "A", "S", "D"),
    "arrows": ("UpArrow", "LeftArrow", "DownArrow", "RightArrow"),
    "numpad": (*(f"Keypad{n}" for n in range(10)), "NumLock", "KeypadSlash", "KeypadAsterisk",
               "KeypadMinus", "KeypadPlus", "KeypadEnter", "KeypadPeriodAndDelete"),
    "modifiers": ("LeftShift", "RightShift", "LeftCtrl", "RightCtrl", "LeftAlt", "RightAlt",
                  "LeftGui", "RightGui", "Fn", "CapsLock", "Tab"),
    "navigation": ("Insert", "Home", "PageUp", "Delete", "End", "PageDown", "PrintScreen", "ScrollLock", "PauseBreak"),
    "media": ("Mute", "Stop", "ScanPreviousTrack", "PlayPause", "ScanNextTrack", "VolumeUp", "VolumeDown",
              "Brightness", "WinLock"),
}


def expand_keys(keys: dict[str, str]) -> dict[str, str]:
    """Spread group names over their keys; a key named on its own wins over its group."""
    expanded: dict[str, str] = {}
    for name, color in keys.items():
        for key in KEY_GROUPS.get(name.casefold(), ()):
            expanded[key] = color
    for name, color in keys.items():
        if name.casefold() not in KEY_GROUPS:
            expanded[name] = color
    return expanded


@dataclass(frozen=True)
class ICueAddress:
    """Where one iCUE device lives: the PC's IP, the bridge port, and the device name."""

    host: str
    device: str
    port: int = DEFAULT_PORT

    def __str__(self) -> str:
        return f"{SCHEME}{self.host}:{self.port}/{self.device}"

    @classmethod
    def parse(cls, address: str) -> "ICueAddress":
        if not address.startswith(SCHEME):
            raise ValueError(f"Not an iCUE address: {address}")
        location, _, device = address[len(SCHEME):].partition("/")
        host, _, port = location.partition(":")
        if not host or not device:
            raise ValueError(f"Incomplete iCUE address: {address}")
        return cls(host, device, int(port or DEFAULT_PORT))

    @staticmethod
    def is_icue(address: str) -> bool:
        return address.startswith(SCHEME)


@dataclass
class ICueAdapter:
    """Translate Lumia light states into whole-device colors on the iCUE bridge."""

    token: str = ""  # used for any PC without its own entry in host_tokens
    timeout: float = 3.0
    host_tokens: dict[str, str] = field(default_factory=dict)
    colors: SolidColors = field(default_factory=SolidColors)

    def _request(self, host: str, port: int, method: str, path: str, body: dict | None = None,
                 timeout: float | None = None):
        token = self.host_tokens.get(host, self.token)
        if not token:
            raise ConnectionError(f"No iCUE bridge token for {host}: set LUNALUMIA_ICUE_TOKENS")
        request = urllib.request.Request(
            f"http://{host}:{port}{path}",
            data=json.dumps(body).encode() if body is not None else None,
            method=method,
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout or self.timeout) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            with error:
                message = json.load(error).get("error", error.reason)
            if error.code == 404:
                raise LookupError(message) from error
            raise ConnectionError(f"iCUE bridge on {host}: {message}") from error
        except OSError as error:  # URLError included: the bridge or PC is down
            if TimeoutError in (type(error), type(getattr(error, "reason", None))):
                # Up, but stuck: Restart bridge (or the bridge's own watchdog) gives it a fresh start.
                raise ConnectionError(f"iCUE bridge on {host} did not answer in time: use Restart bridge") from error
            raise ConnectionError(f"iCUE bridge on {host} is unreachable: {error}") from error

    async def apply(
        self, address: str, *, on=None, brightness=None, color=None, color_temp=None, keys=None
    ) -> None:
        if on is None and keys is None and all(value is None for value in (brightness, color, color_temp)):
            return
        target = ICueAddress.parse(address)
        rgb = self.colors.target(
            str(target), on=on, brightness=brightness, color=color, color_temp=color_temp
        )
        device = urllib.parse.quote(target.device, safe="")
        if keys is not None and on is not False:
            scale = self.colors.remembered(str(target))["brightness"] / 100
            painted = {
                name: [round(channel * scale) for channel in self.colors.rgb(value)]
                for name, value in expand_keys(keys).items()
            }
            body = {"default": list(rgb), "keys": painted}
            try:
                await asyncio.to_thread(self._request, target.host, target.port, "PUT", f"/devices/{device}/keys", body)
            except LookupError as error:
                if NOT_FOUND not in str(error):
                    raise
                raise LookupError(UPDATE_BRIDGE) from error
            return
        path = f"/devices/{device}/color"
        await asyncio.to_thread(
            self._request, target.host, target.port, "PUT", path, {"rgb": list(rgb)}
        )

    async def status(self, address: str) -> dict:
        """Confirm iCUE serves the device; its color stays as Lumia last set it."""
        target = ICueAddress.parse(address)
        devices = await self.devices(target.host, target.port)
        if target.device not in {device["device"] for device in devices}:
            raise LookupError(f"iCUE has no device named {target.device!r} on {target.host}")
        return {"mac_address": None}

    async def keys(self, address: str) -> list[dict]:
        """Every LED of a device by name ("W", "Space", "Mouse 1"), with its center in iCUE's layout units."""
        target = ICueAddress.parse(address)
        path = f"/devices/{urllib.parse.quote(target.device, safe='')}/keys"
        try:
            return await asyncio.to_thread(self._request, target.host, target.port, "GET", path)
        except LookupError as error:
            raise LookupError(UPDATE_BRIDGE) if NOT_FOUND in str(error) else error

    async def devices(self, host: str, port: int = DEFAULT_PORT) -> list[dict]:
        """The devices iCUE offers, as {"device": name, "led_count": n}."""
        return await asyncio.to_thread(self._request, host, port, "GET", "/devices")

    def set_hotkeys(self, host: str, port: int, combos: list[str], opens: dict[str, str] | None = None) -> dict:
        """Have the bridge listen for these key combinations; it answers which Windows refused (taken by an app).

        ``opens`` maps combinations to apps the bridge opens itself when they are pressed.
        """
        try:
            return self._request(host, port, "PUT", "/hotkeys", {"combos": combos, "open": opens or {}})
        except LookupError as error:
            raise LookupError("This iCUE bridge has no hotkeys yet") if NOT_FOUND in str(error) else error

    def hotkey_presses(self, host: str, port: int, after: int | None, wait: float) -> dict:
        """Presses after number ``after``, waiting up to ``wait`` seconds for one; no ``after`` answers at once."""
        query = f"?after={after}&wait={wait:g}" if after is not None else ""
        return self._request(host, port, "GET", f"/hotkeys/presses{query}", timeout=wait + self.timeout)

    def fans(self, host: str, port: int) -> dict:
        """The PC's fan mode, from FanControl through the bridge: {"mode", "modes", "ready", "running", "error"}."""
        try:
            return self._request(host, port, "GET", "/fans")
        except LookupError as error:
            raise LookupError(FANS_NOT_SET_UP if NOT_FOUND in str(error) else str(error)) from error

    def set_fans(self, host: str, port: int, mode: str, speeds: dict[str, int] | None = None) -> dict:
        """Switch the PC's fans to ``mode`` (silent, standard, turbo, full speed); ``speeds`` (fan id -> percent)
        changes that mode's preset first. The bridge waits for FanControl."""
        body = {"mode": mode, **({"speeds": speeds} if speeds else {})}
        try:
            return self._request(host, port, "PUT", "/fans", body, timeout=12)
        except LookupError as error:
            raise LookupError(FANS_NOT_SET_UP if NOT_FOUND in str(error) else str(error)) from error

    def set_wallpaper(self, host: str, port: int, image_base64: str, style: str = "fill") -> dict:
        """Make a picture (JPEG, PNG or BMP, in base64) the desktop wallpaper of the bridge's PC."""
        try:
            return self._request(host, port, "PUT", "/wallpaper", {"image_base64": image_base64, "style": style},
                                 timeout=20)
        except LookupError as error:
            raise LookupError(NO_WALLPAPERS if NOT_FOUND in str(error) else str(error)) from error

    def restart(self, host: str, port: int) -> dict:
        """Ask the bridge to restart itself with a fresh iCUE session; the keeper on the PC starts it again."""
        return self._request(host, port, "POST", "/restart", {})

    def restart_openrgb(self, host: str, port: int) -> dict:
        """Ask the bridge to end OpenRGB on its PC; the keeper there starts it again with its SDK server."""
        return self._request(host, port, "POST", "/openrgb/restart", {})

    def apps(self, host: str, port: int) -> list[dict]:
        """The apps the bridge's PC lets a hotkey open, as {"app", "label"}."""
        return self._request(host, port, "GET", "/apps")

    def open_app(self, host: str, port: int, app: str) -> dict:
        return self._request(host, port, "POST", f"/apps/{urllib.parse.quote(app, safe='')}/open", {})
