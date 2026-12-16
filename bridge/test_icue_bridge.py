"""Run on any machine, no iCUE needed: python3 -m unittest discover -s bridge"""

import json
import tempfile
import threading
import types
import unittest
import urllib.error
import urllib.request
from dataclasses import dataclass
from enum import Enum
from http.server import ThreadingHTTPServer
from pathlib import Path

from icue_bridge import WM_APP, WM_HOTKEY, AppLauncher, HotkeyListener, parse_combo
from icue_bridge import BridgeConfig, BridgeServer, ICueLights, ICueUnavailable, led_name, make_handler, parse_keys, parse_rgb, watch, OpenRgbProcess
from icue_bridge import DesktopWallpaper
import base64

TOKEN = "t" * 32


class Error(Enum):
    CE_Success = 0
    CE_NoControl = 2


class State(Enum):
    CSS_ConnectionLost = 5
    CSS_Connected = 6


@dataclass
class Color:
    id: int
    r: int
    g: int
    b: int
    a: int


FAKE_TYPES = types.SimpleNamespace(
    CorsairError=Error,
    CorsairSessionState=State,
    CorsairDeviceFilter=lambda device_type_mask: device_type_mask,
    CorsairDeviceType=types.SimpleNamespace(CDT_Keyboard=1, CDT_Mouse=2, CDT_Cooler=256),
    CorsairAccessLevel=types.SimpleNamespace(CAL_ExclusiveLightingControl=1),
    CorsairLedColor=Color,
)


class FakeSdk:
    def __init__(self):
        self.controlled, self.painted = [], {}
        self.result = Error.CE_Success
        self.models = {"K70": ("id-k", 3), "Harpoon": ("id-m", 2)}

    def connect(self, handler):
        self.handler = handler
        return Error.CE_Success

    def get_devices(self, wanted):
        self.wanted = wanted
        return [
            types.SimpleNamespace(device_id=device_id, model=model)
            for model, (device_id, _) in self.models.items()
        ], Error.CE_Success

    def get_led_positions(self, device_id):
        count = next(leds for known, leds in self.models.values() if known == device_id)
        return [types.SimpleNamespace(id=index + 100) for index in range(count)], Error.CE_Success

    def request_control(self, device_id, level):
        if (device_id, level) in self.controlled:
            return Error.CE_NoControl  # as real iCUE did for a repeat request
        self.controlled.append((device_id, level))
        return Error.CE_Success

    def set_led_colors(self, device_id, colors):
        self.painted[device_id] = colors
        return self.result


class LightsTests(unittest.TestCase):
    def setUp(self):
        self.sdk = FakeSdk()
        self.lights = ICueLights(self.sdk, FAKE_TYPES)
        self.lights.takeover_attempts, self.lights.takeover_delay_seconds = 3, 0
        self.lights.sync(True)

    def test_connecting_takes_exclusive_control_of_every_device(self):
        self.assertEqual(self.sdk.controlled, [("id-k", 1), ("id-m", 1)])

    def test_asks_only_for_keyboards_and_mice_by_default_so_openrgb_keeps_the_board(self):
        self.assertEqual(self.sdk.wanted, 3)

    def test_device_types_are_tunable(self):
        sdk = FakeSdk()
        ICueLights(sdk, FAKE_TYPES, ("keyboard", "cooler")).sync(True)
        self.assertEqual(sdk.wanted, 257)

    def test_lists_devices_with_led_counts(self):
        self.assertEqual(
            self.lights.list(),
            [{"device": "K70", "led_count": 3}, {"device": "Harpoon", "led_count": 2}],
        )

    def test_color_reaches_every_led_of_the_named_device(self):
        self.lights.set_color("K70", (1, 2, 3))
        self.assertEqual(
            self.sdk.painted["id-k"],
            [Color(100, 1, 2, 3, 255), Color(101, 1, 2, 3, 255), Color(102, 1, 2, 3, 255)],
        )
        self.assertNotIn("id-m", self.sdk.painted)

    def test_unknown_device_is_a_lookup_error(self):
        with self.assertRaises(LookupError):
            self.lights.set_color("Nope", (1, 2, 3))

    def test_unknown_device_leaves_the_known_ones_working(self):
        with self.assertRaises(LookupError):
            self.lights.set_color("Nope", (1, 2, 3))
        self.lights.set_color("K70", (1, 2, 3))
        self.assertEqual(self.sdk.painted["id-k"][0], Color(100, 1, 2, 3, 255))

    def test_failed_reload_keeps_the_known_devices(self):
        self.sdk.get_led_positions = lambda device_id: (None, Error.CE_NoControl)
        with self.assertRaises(ICueUnavailable):
            self.lights.set_color("Nope", (1, 2, 3))
        self.lights.set_color("K70", (1, 2, 3))
        self.assertEqual(self.sdk.painted["id-k"][0], Color(100, 1, 2, 3, 255))

    def test_reconnect_that_cannot_take_control_recovers_on_the_next_command(self):
        self.lights.sync(False)  # iCUE still holds control from before, so the request is refused
        self.lights.sync(True)
        self.assertEqual(self.lights.devices, {})
        self.sdk.controlled.clear()
        self.lights.set_color("K70", (1, 2, 3))
        self.assertEqual(self.sdk.painted["id-k"][0], Color(100, 1, 2, 3, 255))

    def test_devices_listed_late_after_reconnecting_still_get_the_last_color(self):
        self.lights.set_color("K70", (1, 2, 3))
        self.lights.sync(False)
        self.sdk.painted.clear()
        self.sdk.controlled.clear()
        listed = self.sdk.get_devices
        answers = [([], Error.CE_Success)]  # iCUE lists nothing at first, as after a screen saver
        self.sdk.get_devices = lambda wanted: answers.pop() if answers else listed(wanted)
        self.lights.sync(True)
        self.assertEqual(self.sdk.painted["id-k"][0], Color(100, 1, 2, 3, 255))
        self.assertIn(("id-k", 1), self.sdk.controlled)

    def test_disconnected_is_unavailable(self):
        self.lights.sync(False)
        with self.assertRaises(ICueUnavailable):
            self.lights.set_color("K70", (1, 2, 3))

    def test_refused_paint_is_unavailable_and_not_remembered(self):
        self.sdk.result = Error.CE_NoControl
        with self.assertRaises(ICueUnavailable):
            self.lights.set_color("K70", (1, 2, 3))
        self.assertEqual(self.lights.colors, {})

    def test_reconnecting_repaints_the_last_color(self):
        self.lights.set_color("K70", (1, 2, 3))
        self.lights.sync(False)
        self.sdk.painted.clear()
        self.sdk.controlled.clear()  # a restarted iCUE starts a new session
        self.lights.sync(True)
        self.assertEqual(self.sdk.painted["id-k"][0], Color(100, 1, 2, 3, 255))


class StuckTests(unittest.TestCase):
    """An iCUE call that never returns must not hang every later request, and makes the bridge restart."""

    def setUp(self):
        self.lights = ICueLights(FakeSdk(), FAKE_TYPES)
        self.lights.sync(True)

    def test_a_request_behind_a_stuck_call_gives_up(self):
        self.lights.lock.acquire()
        try:
            with self.assertRaisesRegex(ICueUnavailable, "not answering"):
                with self.lights.held(wait=0.05):
                    pass
        finally:
            self.lights.lock.release()
        self.lights.list()  # free again, it answers

    def test_only_a_call_held_past_the_limit_is_stuck(self):
        self.assertFalse(self.lights.stuck())
        with self.lights.held():
            self.assertFalse(self.lights.stuck(limit=60))
            self.assertTrue(self.lights.stuck(limit=-1))
        self.assertFalse(self.lights.stuck(limit=-1))

    def test_the_watchdog_exits_only_when_stuck(self):
        quits = []
        watch(self.lights, quits.append, interval=0, rounds=2)
        self.assertEqual(quits, [])
        self.lights.busy_since = 0.0  # held since long ago
        watch(self.lights, quits.append, interval=0, rounds=1)
        self.assertEqual(quits, [3])


class OpenRgbTests(unittest.TestCase):
    def test_restart_ends_openrgb_for_the_keeper_to_start_again(self):
        calls = []
        process = OpenRgbProcess(lambda command, **options: calls.append(command) or types.SimpleNamespace(returncode=0))
        self.assertEqual(process.restart(), {"restarting": True})
        self.assertEqual(calls, [["taskkill", "/IM", "OpenRGB.exe", "/F"]])

    def test_openrgb_not_running_is_a_lookup_error(self):
        process = OpenRgbProcess(lambda command, **options: types.SimpleNamespace(returncode=128))
        with self.assertRaisesRegex(LookupError, "not running"):
            process.restart()


class ConfigTests(unittest.TestCase):
    def load(self, text):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "icue_bridge.json"
            if text is not None:
                path.write_text(text)
            return BridgeConfig.load(path)

    def test_defaults_without_a_file(self):
        self.assertEqual(self.load(None), BridgeConfig("0.0.0.0", 6743, ("keyboard", "mouse")))

    def test_reads_settings(self):
        config = self.load('{"bind": "127.0.0.1", "port": 7000, "device_types": ["cooler"]}')
        self.assertEqual(config, BridgeConfig("127.0.0.1", 7000, ("cooler",)))

    def test_refuses_bad_settings(self):
        for text in ('{"device_types": ["toaster"]}', '{"device_types": []}', '{"port": 0}', '{"prot": 1}'):
            with self.assertRaises(ValueError, msg=text):
                self.load(text)


class ServerTests(unittest.TestCase):
    def test_a_second_bridge_cannot_share_the_port(self):
        handler = make_handler(ICueLights(FakeSdk(), FAKE_TYPES), TOKEN)
        first = BridgeServer(("127.0.0.1", 0), handler)
        self.addCleanup(first.server_close)
        with self.assertRaises(OSError):
            BridgeServer(first.server_address, handler)


class ParseRgbTests(unittest.TestCase):
    def test_accepts_three_bytes(self):
        self.assertEqual(parse_rgb(b'{"rgb": [0, 128, 255]}'), (0, 128, 255))

    def test_rejects_bad_values(self):
        for body in (b'{"rgb": [0, 0]}', b'{"rgb": [0, 0, 256]}', b'{"rgb": [0, 0, "1"]}'):
            with self.assertRaises(ValueError):
                parse_rgb(body)


class HttpTests(unittest.TestCase):
    def setUp(self):
        self.sdk = FakeSdk()
        lights = ICueLights(self.sdk, FAKE_TYPES)
        lights.sync(True)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(lights, TOKEN))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def call(self, method, path, body=None, token=TOKEN):
        request = urllib.request.Request(
            self.base + path,
            data=json.dumps(body).encode() if body is not None else None,
            method=method,
            headers={"Authorization": f"Bearer {token}"},
        )
        try:
            with urllib.request.urlopen(request, timeout=3) as response:
                return response.status, json.load(response)
        except urllib.error.HTTPError as error:
            return error.code, json.load(error)

    def test_restart_answers_then_exits_and_needs_the_token(self):
        quits = []
        handler = self.server.RequestHandlerClass
        handler.quit = staticmethod(quits.append)
        self.assertEqual(self.call("POST", "/restart", {}, token="x" * 32)[0], 401)
        self.assertEqual(self.call("POST", "/restart", {}), (200, {"restarting": True}))
        for _ in range(40):
            if quits:
                break
            threading.Event().wait(0.05)
        self.assertEqual(quits, [0])

    def test_wallpaper_is_saved_beside_the_bridge_and_shown_and_needs_the_token(self):
        shown = []
        folder = Path(tempfile.mkdtemp())
        self.server.RequestHandlerClass.wallpaper = DesktopWallpaper(folder, lambda *args: shown.append(args))
        jpeg = b"\xff\xd8\xff\xe0" + b"x" * 100
        body = {"image_base64": base64.b64encode(jpeg).decode()}
        self.assertEqual(self.call("PUT", "/wallpaper", body, token="x" * 32)[0], 401)
        self.assertEqual(shown, [])
        status, answer = self.call("PUT", "/wallpaper", body)
        self.assertEqual(status, 200)
        self.assertTrue(answer["file"].startswith("wallpaper_") and answer["file"].endswith(".jpg"))
        self.assertEqual(shown, [(folder / answer["file"], "10", "0")])
        self.assertEqual((folder / answer["file"]).read_bytes(), jpeg)
        # A new picture replaces the old one on disk; Windows keeps its own copy of what it shows.
        png = b"\x89PNG\r\n\x1a\n" + b"y" * 50
        status, second = self.call("PUT", "/wallpaper", {"image_base64": base64.b64encode(png).decode(), "style": "fit"})
        self.assertEqual(shown[-1][1:], ("6", "0"))
        self.assertEqual([path.name for path in folder.iterdir()], [second["file"]])

    def test_wallpaper_must_be_a_picture_in_a_known_style(self):
        shown = []
        self.server.RequestHandlerClass.wallpaper = DesktopWallpaper(Path(tempfile.mkdtemp()), lambda *a: shown.append(a))
        text = base64.b64encode(b"MZ not a picture").decode()
        self.assertEqual(self.call("PUT", "/wallpaper", {"image_base64": text})[0], 400)
        self.assertEqual(self.call("PUT", "/wallpaper", {"image_base64": "%%%"})[0], 400)
        jpeg = base64.b64encode(b"\xff\xd8\xff" + b"z" * 10).decode()
        self.assertEqual(self.call("PUT", "/wallpaper", {"image_base64": jpeg, "style": "melt"})[0], 400)
        self.assertEqual(shown, [])

    def test_openrgb_restart_needs_the_token(self):
        ended = []
        self.server.RequestHandlerClass.openrgb = OpenRgbProcess(
            lambda command, **options: ended.append(command) or types.SimpleNamespace(returncode=0))
        self.assertEqual(self.call("POST", "/openrgb/restart", {}, token="x" * 32)[0], 401)
        self.assertEqual(ended, [])
        self.assertEqual(self.call("POST", "/openrgb/restart", {}), (200, {"restarting": True}))
        self.assertEqual(len(ended), 1)

    def test_wrong_token_is_refused_and_changes_nothing(self):
        status, _ = self.call("PUT", "/devices/K70/color", {"rgb": [1, 2, 3]}, token="x" * 32)
        self.assertEqual(status, 401)
        self.assertEqual(self.sdk.painted, {})

    def test_sets_a_color_by_url_encoded_name(self):
        self.sdk.models["K70 RGB PRO"] = ("id-p", 1)
        self.call("GET", "/devices")
        self.sdk.controlled.clear()
        status, _ = self.call("PUT", "/devices/K70%20RGB%20PRO/color", {"rgb": [9, 8, 7]})
        self.assertEqual(status, 200)
        self.assertEqual(self.sdk.painted["id-p"], [Color(100, 9, 8, 7, 255)])

    def test_unknown_device_is_404_and_bad_body_is_400(self):
        self.assertEqual(self.call("PUT", "/devices/Nope/color", {"rgb": [1, 2, 3]})[0], 404)
        self.assertEqual(self.call("PUT", "/devices/K70/color", {"rgb": [1]})[0], 400)


KEY_TYPES = types.SimpleNamespace(
    **vars(FAKE_TYPES),
    CorsairLedGroup=types.SimpleNamespace(_reverse_map_={0: "CLG_Keyboard", 4: "CLG_Mouse"}),
    CorsairLedId_Keyboard=types.SimpleNamespace(_reverse_map_={1: "CLK_Escape", 30: "CLK_W", 71: "CLK_Space"}),
)
MOUSE_LED = (4 << 16) | 1


class KeyboardSdk(FakeSdk):
    """A keyboard whose LEDs are Escape, W and Space, and a one-LED mouse, with positions."""

    def get_led_positions(self, device_id):
        if device_id == "id-k":
            return [types.SimpleNamespace(id=1, cx=10.0, cy=5.0), types.SimpleNamespace(id=30, cx=40.25, cy=45.0),
                    types.SimpleNamespace(id=71, cx=120.0, cy=100.0)], Error.CE_Success
        return [types.SimpleNamespace(id=MOUSE_LED, cx=0.0, cy=0.0)], Error.CE_Success


class KeyTests(unittest.TestCase):
    def setUp(self):
        self.sdk = KeyboardSdk()
        self.lights = ICueLights(self.sdk, KEY_TYPES)
        self.lights.takeover_attempts, self.lights.takeover_delay_seconds = 3, 0
        self.lights.sync(True)

    def painted(self, device="id-k"):
        return {(color.id): (color.r, color.g, color.b) for color in self.sdk.painted[device]}

    def test_leds_are_named_after_their_keys_with_positions(self):
        self.assertEqual(self.lights.keys("K70"), [
            {"key": "Escape", "x": 10.0, "y": 5.0}, {"key": "W", "x": 40.2, "y": 45.0}, {"key": "Space", "x": 120.0, "y": 100.0},
        ])
        self.assertEqual(self.lights.keys("Harpoon"), [{"key": "Mouse 1", "x": 0.0, "y": 0.0}])
        self.assertEqual(led_name(FAKE_TYPES, 7), "0 7")  # an SDK without key names still names every LED

    def test_named_keys_take_their_colors_and_the_rest_the_default(self):
        result = self.lights.set_keys("K70", (0, 0, 9), {"w": (255, 0, 0), "Numpad5": (1, 1, 1)})
        self.assertEqual(self.painted(), {1: (0, 0, 9), 30: (255, 0, 0), 71: (0, 0, 9)})
        self.assertEqual(result["unknown"], ["Numpad5"])

    def test_keys_left_out_keep_their_color(self):
        self.lights.set_color("K70", (5, 5, 5))
        self.lights.set_keys("K70", None, {"Space": (9, 9, 9)})
        self.assertEqual(self.painted(), {1: (5, 5, 5), 30: (5, 5, 5), 71: (9, 9, 9)})
        self.lights.set_keys("K70", None, {"Escape": (1, 2, 3)})
        self.assertEqual(self.painted(), {1: (1, 2, 3), 30: (5, 5, 5), 71: (9, 9, 9)})

    def test_a_whole_device_color_replaces_a_pattern_and_reconnecting_repaints_the_pattern(self):
        self.lights.set_keys("K70", (0, 0, 0), {"W": (255, 0, 0)})
        self.lights.sync(False)
        self.sdk.painted.clear()
        self.sdk.controlled.clear()
        self.lights.sync(True)
        self.assertEqual(self.painted()[30], (255, 0, 0))
        self.lights.set_color("K70", (7, 7, 7))
        self.assertNotIn("K70", self.lights.key_colors)

    def test_key_bodies_are_checked(self):
        self.assertEqual(parse_keys(b'{"keys": {"W": [1, 2, 3]}}'), (None, {"W": (1, 2, 3)}))
        for bad in (b'{"keys": {"W": [1, 2]}}', b'{"keys": ["W"]}', b'{"default": [300, 0, 0]}'):
            with self.subTest(bad), self.assertRaises(ValueError):
                parse_keys(bad)


class KeyServerTests(unittest.TestCase):
    def setUp(self):
        self.sdk = KeyboardSdk()
        lights = ICueLights(self.sdk, KEY_TYPES)
        lights.takeover_attempts, lights.takeover_delay_seconds = 3, 0
        lights.sync(True)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(lights, TOKEN))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def call(self, method, path, body=None):
        request = urllib.request.Request(self.base + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                         headers={"Authorization": f"Bearer {TOKEN}"})
        with urllib.request.urlopen(request, timeout=5) as response:
            return json.load(response)

    def test_keys_are_listed_and_painted_over_http(self):
        self.assertEqual(self.call("GET", "/devices/K70/keys")[1]["key"], "W")
        keys = {f"Key{n}": [n % 256, 0, 0] for n in range(200)}  # far over the plain color body limit
        answer = self.call("PUT", "/devices/K70/keys", {"default": [0, 0, 0], "keys": {**keys, "W": [0, 255, 0]}})
        self.assertEqual((answer["painted"], len(answer["unknown"])), (3, 200))
        self.assertEqual(self.sdk.painted["id-k"][1], Color(30, 0, 255, 0, 255))


class FakeWindows:
    """RegisterHotKey's stand-in: a message queue, and combinations another program holds."""

    def __init__(self, taken=()):
        import queue
        self.queue, self.taken, self.held = queue.Queue(), set(taken), {}

    def register(self, ident, flags, key):
        if (flags, key) in self.taken:
            return "another program already uses it"
        self.held[ident] = (flags, key)

    def unregister(self, ident):
        self.held.pop(ident, None)

    def thread_id(self):
        return 1

    def wake(self, thread_id):
        self.queue.put((WM_APP, 0))

    def press(self, ident):
        self.queue.put((WM_HOTKEY, ident))

    def messages(self):
        while True:
            yield self.queue.get()


class HotkeyTests(unittest.TestCase):
    def setUp(self):
        self.windows = FakeWindows(taken={parse_combo("Ctrl+Alt+2")})
        self.hotkeys = HotkeyListener(self.windows)
        self.hotkeys.start()

    def test_combos_become_windows_flags_and_keys(self):
        self.assertEqual(parse_combo("Ctrl+Alt+1"), (0x4003, 0x31))
        self.assertEqual(parse_combo("Win+F12"), (0x4008, 0x7B))
        with self.assertRaises(ValueError):
            parse_combo("Hyper+1")

    def test_registers_what_it_can_and_says_what_was_refused(self):
        reply = self.hotkeys.set(["Ctrl+Alt+1", "Ctrl+Alt+2", "Ctrl+Alt+1"])
        self.assertEqual(reply["registered"], ["Ctrl+Alt+1"])
        self.assertEqual(reply["refused"], {"Ctrl+Alt+2": "another program already uses it"})
        self.assertEqual(self.hotkeys.set([])["registered"], [])
        self.assertEqual(self.windows.held, {})

    def test_presses_wait_for_lumia_and_come_once(self):
        self.hotkeys.set(["Ctrl+Alt+1"])
        start = self.hotkeys.wait_presses(None, 0)
        self.assertEqual((start["seq"], start["presses"]), (0, []))
        threading.Timer(0.1, self.windows.press, args=(1,)).start()
        reply = self.hotkeys.wait_presses(0, 5)
        self.assertEqual([press["combo"] for press in reply["presses"]], ["Ctrl+Alt+1"])
        self.assertEqual(self.hotkeys.wait_presses(reply["seq"], 0.05)["presses"], [])

    def test_a_hotkey_for_an_app_opens_it_here_at_once(self):
        opened = []
        self.hotkeys.launcher = AppLauncher((("game", {"run": "C:/Games/game.exe", "label": "Game"}),),
                                            shell=lambda run, args, admin: opened.append((run, args, admin)))
        self.hotkeys.set([], {"Ctrl+Alt+P": "powershell-admin", "Ctrl+Alt+G": "game"})
        self.windows.press(1)
        self.windows.press(2)
        reply = self.hotkeys.wait_presses(0, 5)
        while len(reply["presses"]) < 2:
            reply = self.hotkeys.wait_presses(0, 5)
        self.assertEqual([press.get("opened") for press in reply["presses"]], ["powershell-admin", "game"])
        self.assertEqual(opened, [("powershell.exe", "", True), ("C:/Games/game.exe", "", False)])

    def test_only_listed_apps_open(self):
        launcher = AppLauncher(shell=lambda *args: None)
        with self.assertRaises(LookupError):
            launcher.open("cmd /c del")
        self.assertIn({"app": "sticky-notes", "label": "Sticky Notes"}, launcher.list())
        self.assertIn({"app": "steam", "label": "Steam"}, launcher.list())

    def test_apps_in_the_settings_file_are_checked(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "icue_bridge.json"
            path.write_text(json.dumps({"apps": {"steam": {"run": "steam.exe"}}}))
            self.assertEqual(BridgeConfig.load(path).apps, (("steam", {"run": "steam.exe"}),))
            path.write_text(json.dumps({"apps": {"Bad Name": {"run": "x.exe"}}}))
            with self.assertRaises(ValueError):
                BridgeConfig.load(path)

    def test_the_http_routes_need_the_token(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(None, TOKEN, self.hotkeys))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{server.server_address[1]}"

        def call(method, path, body=None, token=TOKEN):
            request = urllib.request.Request(base + path, method=method, data=json.dumps(body).encode() if body else None,
                                             headers={"Authorization": f"Bearer {token}"})
            with urllib.request.urlopen(request, timeout=5) as response:
                return json.load(response)

        self.assertEqual(call("PUT", "/hotkeys", {"combos": ["Ctrl+Alt+1"]})["registered"], ["Ctrl+Alt+1"])
        self.assertEqual(call("GET", "/hotkeys/presses")["presses"], [])
        with self.assertRaises(urllib.error.HTTPError):
            call("GET", "/hotkeys/presses", token="wrong" * 8)


class FanModeTests(unittest.TestCase):
    """The bridge asks the admin fan helper through two files; a thread stands in for the helper here."""

    def setUp(self):
        import time
        from pathlib import Path
        from icue_bridge import FanModes

        self.folder = Path(tempfile.mkdtemp())
        self.fans = FanModes(self.folder, wait=3)
        self.stop = threading.Event()
        self.refuse = None
        state = self.folder / "fans_state.json"

        def write(mode, ask=None, error=None):
            state.write_text(json.dumps({"at": time.time(), "id": ask, "mode": mode, "error": error,
                                         "ready": "standard", "fan_control": True}))

        def helper():
            write("standard")
            while not self.stop.wait(0.05):
                request = self.folder / "fans_request.json"
                if request.exists():
                    ask = json.loads(request.read_text())
                    request.unlink()
                    self.asked = ask
                    write(ask["mode"], ask["id"], self.refuse)

        self.thread = threading.Thread(target=helper, daemon=True)
        self.thread.start()
        while not state.exists():
            time.sleep(0.01)

    def tearDown(self):
        self.stop.set()
        self.thread.join()

    def test_mode_is_read_and_set(self):
        state = self.fans.state()
        self.assertEqual((state["mode"], state["running"], state["ready"]), ("standard", True, ["standard"]))
        self.assertEqual(self.fans.set(b'{"mode": "Full_Speed"}')["mode"], "full speed")
        self.fans.set(b'{"mode": "silent", "speeds": {"/lpc/nct6701d/control/0": 140, "/lpc/nct6701d/control/1": 40.4}}')
        self.assertEqual(self.asked["speeds"], {"/lpc/nct6701d/control/0": 100, "/lpc/nct6701d/control/1": 40})
        with self.assertRaisesRegex(ValueError, "Not a fan speed"):
            self.fans.set(b'{"mode": "silent", "speeds": {"a b; rm": 40}}')

    def test_bad_modes_and_refusals_are_said(self):
        from icue_bridge import ICueUnavailable

        with self.assertRaisesRegex(ValueError, "silent, standard, turbo, full speed"):
            self.fans.set(b'{"mode": "warp"}')
        self.refuse = "FanControl has no 'Lumia Turbo.json' configuration yet"
        with self.assertRaisesRegex(ICueUnavailable, "no 'Lumia Turbo.json'"):
            self.fans.set(b'{"mode": "turbo"}')

    def test_without_the_helper(self):
        from pathlib import Path
        from icue_bridge import FanModes, ICueUnavailable

        with self.assertRaisesRegex(LookupError, "install.ps1 -Fans"):
            FanModes(Path(tempfile.mkdtemp())).state()
        (self.folder / "fans_state.json").write_text(json.dumps({"at": 1, "mode": "standard"}))
        self.stop.set()
        self.thread.join()
        with self.assertRaisesRegex(ICueUnavailable, "not running"):
            self.fans.set(b'{"mode": "silent"}')


if __name__ == "__main__":
    unittest.main()
