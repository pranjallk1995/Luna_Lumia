"""Tests for pictures of lights, rooms, and groups drawn by Luna Sentia's image model."""

import base64
import unittest

from app.core.errors import NotFoundError
from app.services.application import BackgroundImageService
from test_services import FakeCollections, FakeLights, FakeRoomImages


class FakeDrawings:
    """Draws at once, in the caller's thread, so the picture is kept before start returns."""

    def __init__(self, available=True):
        self.available, self.started, self.kept = available, [], []

    def availability(self):
        return {"available": self.available, "reason": "" if self.available else "off"}

    def start(self, subject, prompt, keep, aspect=1.0):
        self.started.append((subject, prompt, aspect))
        self.kept.append(keep(b"png"))
        return {"id": "a" * 32, "subject": subject, "status": "queued"}

    def get(self, drawing_id):
        return {"id": drawing_id, "status": "done"} if drawing_id == "a" * 32 else None


class Tagger:
    def __init__(self):
        self.stored = []

    def store(self, name, tags, content_base64):
        self.stored.append((name, tags, content_base64))
        return {"public_url": "https://visia.example/p.png"}

    def tag(self, url):
        return None


class Lights(FakeLights):
    def __init__(self):
        super().__init__([{"id": 1, "name": "Desk lamp", "ip_address": "192.168.1.8", "device": None}])

    def get(self, light_id):
        return next((dict(row) for row in self.rows if row["id"] == light_id), None)

    def update_image(self, light_id, url):
        return {**self.get(light_id), "background_image_url": url}


class DrawingTests(unittest.TestCase):
    def service(self, drawings=None, tagger=None):
        self.tagger = tagger or Tagger()
        self.drawings = drawings if drawings is not None else FakeDrawings()
        return BackgroundImageService(FakeRoomImages(), Lights(), FakeCollections(), self.tagger, self.drawings)

    def test_a_drawn_room_is_stored_in_visia_and_shown_on_its_card(self):
        images = self.service()
        started = images.draw_image("room", 7)
        self.assertEqual(started["subject"], "room:7")
        subject, prompt, aspect = self.drawings.started[0]
        self.assertTrue(prompt.startswith("Interior photograph of a kitchen:"), prompt)
        self.assertEqual(aspect, 1.5)
        self.assertEqual(self.tagger.stored[0][2], base64.b64encode(b"png").decode())
        self.assertEqual(self.drawings.kept[0], {"kind": "room", "id": 7, "image_url": "https://visia.example/p.png"})

    def test_a_light_shows_the_device_itself_and_takes_the_persons_details(self):
        images = self.service()
        images.draw_image("light", 1, "  a white   LED bulb ")
        prompt = self.drawings.started[0][1]
        self.assertTrue(prompt.startswith("Product photograph of a white LED bulb,"), prompt)
        images.draw_image("light", 1)
        self.assertIn("a smart light, Desk lamp", self.drawings.started[1][1])

    def test_refuses_unknown_items_and_kinds_and_says_when_drawing_is_off(self):
        images = self.service()
        with self.assertRaises(NotFoundError):
            images.draw_image("group", 7)  # 7 is a room
        with self.assertRaises(NotFoundError):
            images.draw_image("light", 99)
        with self.assertRaisesRegex(ValueError, "kind must be"):
            images.draw_image("scene", 1)
        off = BackgroundImageService(FakeRoomImages(), Lights(), FakeCollections(), Tagger())
        self.assertFalse(off.drawing_availability()["available"])
        with self.assertRaisesRegex(ValueError, "turned off"):
            off.draw_image("room", 7)

    def test_a_drawing_is_followed_by_its_id(self):
        images = self.service()
        self.assertEqual(images.drawing("a" * 32)["status"], "done")
        with self.assertRaises(NotFoundError):
            images.drawing("b" * 32)


if __name__ == "__main__":
    unittest.main()
