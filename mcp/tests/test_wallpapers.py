import asyncio
import base64
import unittest

from app.core import tenancy
from app.core.errors import NotFoundError
from app.services.application import SceneService, TransitionService
from app.services.wallpapers import DesktopWallpapers
from tests.test_schemes import FakeControl, FakeEngine, FakeScenes, FakeTransitions

PAPER = "https://visia.example/api/public/images/1"
KEYBOARD = {"id": 1, "protocol": "icue", "ip_address": "192.168.1.11", "port": None}
BANNER = {"id": 2, "protocol": "openrgb", "ip_address": "192.168.1.11", "port": 6742}
OTHER_PC = {"id": 3, "protocol": "openrgb", "ip_address": "192.168.1.20", "port": 6742}
BULB = {"id": 4, "protocol": "wiz", "ip_address": "192.168.1.50", "port": None}


class FakeBridges:
    def __init__(self, refuse=()):
        self.sent, self.refuse = [], refuse

    def set_wallpaper(self, host, port, image_base64, style="fill"):
        if host in self.refuse:
            raise ConnectionError("unreachable")
        self.sent.append((host, port, base64.b64decode(image_base64)))
        return {"ok": True}


class DesktopWallpaperTests(unittest.TestCase):
    def setUp(self):
        self.fetched, self.bridges = [], FakeBridges()
        self.desktop = DesktopWallpapers(self.bridges, lambda url: self.fetched.append(url) or b"jpeg", lambda work: work())

    def test_each_pc_among_the_lights_gets_the_wallpaper_once_through_its_bridge(self):
        every = [KEYBOARD, BANNER, OTHER_PC, BULB]
        self.assertEqual(self.desktop.show(PAPER, [KEYBOARD, BANNER, OTHER_PC, BULB], every), ["192.168.1.11", "192.168.1.20"])
        self.assertEqual(self.bridges.sent, [("192.168.1.11", 6743, b"jpeg"), ("192.168.1.20", 6743, b"jpeg")])

    def test_banners_alone_still_reach_their_pcs_bridge(self):
        self.assertEqual(self.desktop.show(PAPER, [BANNER], [KEYBOARD, BANNER]), ["192.168.1.11"])
        self.assertEqual(self.bridges.sent, [("192.168.1.11", 6743, b"jpeg")])

    def test_bulbs_and_schemes_without_a_wallpaper_leave_the_desktop_alone(self):
        self.assertEqual(self.desktop.show(PAPER, [BULB], [BULB, KEYBOARD]), [])
        self.assertEqual(self.desktop.show(None, [KEYBOARD], [KEYBOARD]), [])
        self.assertEqual((self.bridges.sent, self.fetched), ([], []))

    def test_the_picture_is_fetched_once_and_an_unreachable_pc_does_not_stop_the_others(self):
        self.bridges.refuse = ("192.168.1.11",)
        self.desktop.show(PAPER, [KEYBOARD, OTHER_PC], [KEYBOARD])
        self.desktop.show(PAPER, [OTHER_PC], [KEYBOARD])
        self.assertEqual(self.fetched, [PAPER])
        self.assertEqual([host for host, _, _ in self.bridges.sent], ["192.168.1.20", "192.168.1.20"])

    def test_a_picture_that_cannot_be_fetched_sends_nothing(self):
        def broken(url):
            raise OSError("down")
        desktop = DesktopWallpapers(self.bridges, broken, lambda work: work())
        self.assertEqual(desktop.show(PAPER, [KEYBOARD], [KEYBOARD]), ["192.168.1.11"])
        self.assertEqual(self.bridges.sent, [])


class RecordingDesktop:
    def __init__(self): self.shown = []
    def show(self, url, targets, every_light):
        self.shown.append(url)
        return ["192.168.1.11"]


class Papered(FakeScenes):
    ROWS = {**FakeScenes.ROWS, 2: {**FakeScenes.ROWS[2], "wallpaper_url": PAPER}}


class SchemeAppliesItsWallpaperTests(unittest.TestCase):
    def setUp(self):
        self.desktop = RecordingDesktop()
        control = FakeControl()
        control.lights.list = lambda: [KEYBOARD]
        self.service = SceneService(Papered(), TransitionService(FakeTransitions()), control, FakeEngine(), None,
                                    self.desktop)

    def test_playing_a_scheme_with_a_wallpaper_sets_it_on_the_desktop(self):
        with tenancy.acting_as(tenancy.OWNER):
            result = asyncio.run(self.service.apply("all", None, 2))
            plain = asyncio.run(self.service.apply("all", None, 1))
        self.assertEqual(self.desktop.shown, [PAPER])
        self.assertEqual(result["desktop_wallpaper"], ["192.168.1.11"])
        self.assertNotIn("desktop_wallpaper", plain)

    def test_only_the_owners_desktop_follows_schemes(self):
        with tenancy.acting_as("someone"):
            asyncio.run(self.service.apply("all", None, 2))
        self.assertEqual(self.desktop.shown, [])


class StoringTagger:
    def __init__(self): self.stored = []
    def store(self, name, tags, content_base64):
        self.stored.append((name, tags, content_base64))
        return {"public_url": PAPER}


class SetDesktopWallpaperTests(unittest.TestCase):
    def setUp(self):
        self.bridges, self.tagger = FakeBridges(), StoringTagger()
        control = FakeControl()
        control.lights.list = lambda: [KEYBOARD, BANNER, OTHER_PC, BULB]
        desktop = DesktopWallpapers(self.bridges, lambda url: b"jpeg", lambda work: work())
        self.service = SceneService(FakeScenes(), TransitionService(FakeTransitions()), control, FakeEngine(),
                                    self.tagger, desktop)
        owner = tenancy.acting_as(tenancy.OWNER)
        owner.__enter__()
        self.addCleanup(owner.__exit__, None, None, None)

    def test_a_picture_goes_to_every_pc_or_the_one_named(self):
        self.assertEqual(self.service.set_desktop_wallpaper(PAPER),
                         {"image_url": PAPER, "set": ["192.168.1.11", "192.168.1.20"], "failed": {}})
        self.assertEqual(self.service.set_desktop_wallpaper(PAPER, "192.168.1.20")["set"], ["192.168.1.20"])
        self.assertEqual([host for host, _, _ in self.bridges.sent], ["192.168.1.11", "192.168.1.20", "192.168.1.20"])

    def test_a_pc_that_did_not_take_it_is_named_and_all_failing_is_an_error(self):
        self.bridges.refuse = ("192.168.1.20",)
        self.assertEqual(self.service.set_desktop_wallpaper(PAPER)["failed"], {"192.168.1.20": "unreachable"})
        with self.assertRaisesRegex(ConnectionError, "unreachable"):
            self.service.set_desktop_wallpaper(PAPER, "192.168.1.20")

    def test_a_picture_from_the_page_is_stored_in_visia_first(self):
        self.assertEqual(self.service.store_desktop_wallpaper("aGVsbG8=", "192.168.1.11")["set"], ["192.168.1.11"])
        self.assertEqual(self.tagger.stored, [("desktop_wallpaper", ["wallpaper", "desktop wallpaper"], "aGVsbG8=")])

    def test_nothing_is_stored_or_sent_when_it_cannot_be_shown(self):
        with self.assertRaises(NotFoundError):
            self.service.store_desktop_wallpaper("aGVsbG8=", "10.0.0.9")
        for content in ("", None):
            with self.assertRaises(ValueError):
                self.service.store_desktop_wallpaper(content)
        for url in ("", None, "ftp://example.com/a.jpg"):
            with self.assertRaises(ValueError):
                self.service.set_desktop_wallpaper(url)
        with tenancy.acting_as("someone"), self.assertRaises(PermissionError):
            self.service.set_desktop_wallpaper(PAPER)
        self.assertEqual((self.tagger.stored, self.bridges.sent), ([], []))

    def test_an_unreachable_picture_is_explained(self):
        def broken(url):
            raise OSError("down")
        self.service.desktop.fetch = broken
        with self.assertRaisesRegex(ValueError, "could not be fetched: down"):
            self.service.set_desktop_wallpaper(PAPER)
