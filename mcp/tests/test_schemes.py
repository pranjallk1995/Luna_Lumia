import asyncio
import time
import unittest

from pydantic import ValidationError

from app.core.errors import NotFoundError
from app.core.models import SceneCreate, SceneStep
from app.services.playback import ColorMath, SceneEngine, Step
from app.services.presets import (
    MUSIC_SEQUENCES, MUSIC_SOLIDS, SEQUENCES, SOLIDS, TRANSITIONS, WEATHER_SEQUENCES, WEATHER_SOLIDS,
    PresetCatalog,
)
from app.services.application import SceneService, TransitionService


def step(brightness=50, hold_s=0.0, fade_s=0.0, curve="linear", **light):
    return Step(light.get("color"), light.get("color_temp"), brightness, hold_s, fade_s, curve)


class ColorMathTests(unittest.TestCase):
    def test_warm_whites_are_red_heavy_and_daylight_is_neutral(self):
        red, green, blue = ColorMath.kelvin_to_rgb(2200)
        self.assertEqual(red, 255)
        self.assertLess(blue, green)
        self.assertGreater(min(ColorMath.kelvin_to_rgb(6500)), 240)

    def test_curves_start_and_end_on_their_endpoints(self):
        for curve in ColorMath.CURVES:
            self.assertEqual(ColorMath.ease(curve, 0), 0)
            self.assertEqual(ColorMath.ease(curve, 1), 1)
        self.assertLess(ColorMath.ease("ease-in", 0.5), 0.5)


class SchemeModelTests(unittest.TestCase):
    def test_original_solid_color_shape_is_still_valid(self):
        scene = SceneCreate(name="Sunset", color="#ff8a5b", brightness=70)
        self.assertEqual((scene.kind, scene.color), ("solid", "#FF8A5B"))

    def test_solid_needs_exactly_one_color_mode(self):
        with self.assertRaises(ValidationError):
            SceneCreate(name="Both", color="#FFFFFF", color_temp=3000, brightness=50)
        with self.assertRaises(ValidationError):
            SceneCreate(name="Neither", brightness=50)

    def test_sequence_needs_two_steps(self):
        one = [SceneStep(color="#FF0000", brightness=50)]
        with self.assertRaises(ValidationError):
            SceneCreate(name="Short", kind="sequence", steps=one)


class StepTests(unittest.TestCase):
    def test_temperature_fades_stay_in_white_mode(self):
        state = step(color_temp=4000).blend(step(color_temp=2000 + 200), 0.5)
        self.assertEqual(state["color_temp"], 3100)

    def test_color_to_temperature_fades_through_rgb(self):
        state = step(brightness=100, color_temp=6500).blend(step(brightness=0 + 1, color="#FF0000"), 0.5)
        self.assertIn("color", state)
        self.assertEqual(state["brightness"], 50)

    def test_unknown_transition_is_instant(self):
        scene = {"steps": [{"color": "#FF0000", "brightness": 50, "hold_ms": 200, "transition_id": 99}]}
        self.assertEqual(Step.from_scene(scene, {})[0].fade_s, 0)


class KeySchemeTests(unittest.TestCase):
    def test_a_key_scheme_needs_keys_and_takes_one_step(self):
        scheme = SceneCreate(name="WASD", kind="keys", steps=[{"color": "#000000", "brightness": 80, "keys": {"wasd": "#ff0000"}}])
        self.assertEqual(scheme.steps[0].keys, {"wasd": "#FF0000"})
        for bad in (
            {"kind": "keys", "steps": [{"color": "#000000", "brightness": 80}]},
            {"kind": "keys", "steps": [{"color": "#000000", "brightness": 80, "keys": {"W/": "#FF0000"}}]},
            {"kind": "keys", "steps": [{"color": "#000000", "brightness": 80, "keys": {"W": "red"}}]},
            {"kind": "sequence", "steps": [{"color": "#000000", "brightness": 80, "keys": {"W": "#FF0000"}}] * 2},
        ):
            with self.subTest(bad), self.assertRaises(ValidationError):
                SceneCreate(name="x", **bad)

    def test_keys_fade_one_by_one_and_unlisted_keys_take_the_default(self):
        dark = Step("#000000", None, 100, 0, 0, "linear", keys={"W": "#FF0000"})
        lit = Step("#0000FF", None, 100, 0, 1, "linear", keys={"A": "#00FF00"})
        halfway = lit.blend(dark, 0.5)
        self.assertEqual(halfway["keys"], {"W": ColorMath.rgb_to_hex((127.5, 0, 127.5)), "A": ColorMath.rgb_to_hex((0, 127.5, 0))})
        self.assertEqual(halfway["color"], ColorMath.rgb_to_hex((0, 0, 127.5)))
        self.assertEqual(lit.state, {"brightness": 100, "color": "#0000FF", "keys": {"A": "#00FF00"}})
        self.assertEqual(Step.from_scene({"steps": [{"color": "#000000", "brightness": 5, "keys": {"W": "#FFFFFF"}}]}, {})[0].keys, {"W": "#FFFFFF"})


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.frames = []

        async def send(ip, **state):
            self.frames.append((ip, state))

        self.engine = SceneEngine(send)
        self.engine.start()
        self.addCleanup(self.engine.close)

    def wait_until(self, condition, timeout=3.0):
        deadline = time.monotonic() + timeout
        while not condition() and time.monotonic() < deadline:
            time.sleep(0.02)
        return condition()

    def test_plays_fade_frames_then_finishes_on_last_step(self):
        steps = [step(color="#000000", brightness=10), step(color="#FFFFFF", brightness=90, fade_s=0.36)]
        self.engine.play(1, steps, False, [{"id": 7, "ip_address": "10.0.0.7"}])
        self.assertEqual(self.engine.playing(), {7: 1})
        self.assertTrue(self.wait_until(lambda: not self.engine.playing()))
        self.assertEqual(self.frames[-1][1], {"brightness": 90, "color": "#FFFFFF"})
        self.assertGreaterEqual(len(self.frames), 3)  # first step + interpolated frames

    def test_looping_sequence_runs_until_stopped(self):
        steps = [step(color="#FF0000", hold_s=0.05), step(color="#0000FF", hold_s=0.05)]
        self.engine.play(2, steps, True, [{"id": 1, "ip_address": "a"}, {"id": 2, "ip_address": "b"}])
        self.assertTrue(self.wait_until(lambda: len(self.frames) >= 8))
        self.engine.stop([1])
        self.assertEqual(self.engine.playing(), {2: 2})
        self.engine.stop([2])
        count = len(self.frames)
        time.sleep(0.2)
        self.assertEqual(self.engine.playing(), {})
        self.assertLessEqual(len(self.frames) - count, 1)


class FakeEngine:
    def __init__(self): self.played, self.stopped, self.active = [], [], {}
    def play(self, scene_id, steps, loops, lights): self.played.append((scene_id, len(steps), loops, lights))
    def stop(self, ids): self.stopped.append(ids)
    def playing(self): return self.active


class FakeLights:
    def __init__(self): self.updates = []
    def targets(self, target_type, target_id): return [{"id": 3, "ip_address": "10.0.0.3"}]
    def update_state(self, light_id, **values): self.updates.append((light_id, values))


class FakeControl:
    UNSCOPED_TARGETS = ("all", "on")
    def __init__(self): self.lights, self.states = FakeLights(), []
    def resolve_targets(self, target_type, target_id): return self.lights.targets(target_type, target_id)
    async def control(self, target_type, target_id, state): self.states.append(state); return []


class FakeScenes:
    ROWS = {
        1: {"id": 1, "name": "Focus", "kind": "solid", "color": None, "color_temp": 5000,
            "brightness": 100, "steps": [], "loops": False, "is_preset": True},
        2: {"id": 2, "name": "Pulse", "kind": "sequence", "color": None, "color_temp": None,
            "brightness": None, "loops": True, "is_preset": False,
            "steps": [{"color_temp": 2700, "brightness": 100, "hold_ms": 300, "transition_id": 5},
                      {"color_temp": 2700, "brightness": 15, "hold_ms": 300, "transition_id": 5}]},
    }
    def get(self, scene_id): return self.ROWS.get(scene_id)
    def list(self): return list(self.ROWS.values())
    def delete(self, scene_id): return True
    def update_wallpaper(self, scene_id, wallpaper_url):
        row = self.ROWS.get(scene_id)
        return {**row, "wallpaper_url": wallpaper_url} if row else None
    def update(self, scene_id, entry):
        row = self.ROWS.get(scene_id)
        if not row or row["is_preset"]:
            return None
        return {**row, "name": entry.name, "kind": entry.kind, "loops": entry.loops,
                "steps": [step.model_dump() for step in entry.steps]}


class FakeTransitions:
    def list(self): return [{"id": 5, "name": "Smooth", "duration_ms": 1500, "curve": "ease-in-out", "is_preset": True}]


class SceneServiceTests(unittest.TestCase):
    def setUp(self):
        self.engine, self.control = FakeEngine(), FakeControl()
        self.service = SceneService(FakeScenes(), TransitionService(FakeTransitions()), self.control, self.engine)

    def test_solid_scheme_sets_temperature_directly(self):
        asyncio.run(self.service.apply("all", None, 1))
        self.assertEqual((self.control.states[0].color_temp, self.control.states[0].brightness), (5000, 100))
        self.assertEqual(self.engine.played, [])

    def test_sequence_scheme_starts_playback_and_marks_lights_on(self):
        result = asyncio.run(self.service.apply("all", None, 2))
        self.assertEqual(self.engine.played[0][:3], (2, 2, True))
        self.assertEqual(self.control.lights.updates, [(3, {"on": True})])
        self.assertTrue(result["playing"])

    def test_apply_reports_only_the_targeted_lights(self):
        result = asyncio.run(self.service.apply("group", 23, 1))
        self.assertEqual(
            (result["target_type"], result["target_id"], result["light_ids"], result["playing"]),
            ("group", 23, [3], False),
        )

    def test_preview_plays_an_unsaved_effect_on_one_light(self):
        from app.core.models import SceneCreate

        played = []
        self.engine.play = lambda scene_id, steps, loops, lights: played.append((scene_id, steps, loops, lights))
        entry = SceneCreate.model_validate({
            "name": "Keyboard live", "kind": "keys", "loops": True,
            "steps": [{"color": "#000000", "brightness": 100, "hold_ms": 0,
                       "keys": {"W": "#FF0000"}, "effects": [{"type": "blink", "keys": ["W"]}]}],
        })
        result = self.service.preview(3, entry)
        scene_id, steps, loops, lights = played[0]
        self.assertEqual((scene_id, loops, [light["id"] for light in lights]), (0, True, [3]))
        self.assertEqual(steps[0].effects[0].type, "blink")
        self.assertEqual(self.control.lights.updates, [(3, {"on": True})])
        self.assertTrue(result["playing"])

    def test_preview_refuses_a_solid_scheme(self):
        from app.core.models import SceneCreate

        with self.assertRaises(ValueError):
            self.service.preview(3, SceneCreate(name="Plain", color="#FF0000", brightness=50))

    def test_list_adds_previews_and_cycle_length(self):
        pulse = next(scene for scene in self.service.list() if scene["id"] == 2)
        self.assertEqual(len(pulse["preview_colors"]), 2)
        self.assertEqual(pulse["cycle_ms"], 2 * (300 + 1500))

    def test_built_in_schemes_cannot_be_edited(self):
        with self.assertRaises(ValueError):
            self.service.update(1, SceneCreate(name="Focus", color_temp=4000, brightness=50))

    def test_editing_a_playing_sequence_restarts_it(self):
        self.engine.active = {3: 2}
        steps = [SceneStep(color="#0B1A4A", brightness=15, hold_ms=2000, transition_id=5),
                 SceneStep(color="#CFE3FF", brightness=45, hold_ms=200, transition_id=5)]
        updated = self.service.update(2, SceneCreate(name="Pulse 2", kind="sequence", steps=steps, loops=True))
        self.assertEqual(updated["name"], "Pulse 2")
        self.assertEqual(self.engine.played[-1][:3], (2, 2, True))
        self.assertEqual([light["id"] for light in self.engine.played[-1][3]], [3])

    def test_built_in_schemes_cannot_be_deleted(self):
        with self.assertRaises(ValueError):
            self.service.delete(1)


class FakeTagger:
    def __init__(self): self.tagged, self.stored = [], []
    def tag(self, image_url, extra_tags=()):
        self.tagged.append((image_url, tuple(extra_tags)))
        return "tagged" if image_url else None
    def store(self, name, tags, content_base64):
        self.stored.append((name, tags, content_base64))
        return {"public_url": "https://visia.example/api/public/images/00000000-0000-0000-0000-000000000001"}


class SchemeWallpaperTests(unittest.TestCase):
    def setUp(self):
        self.tagger = FakeTagger()
        self.service = SceneService(
            FakeScenes(), TransitionService(FakeTransitions()), FakeControl(), FakeEngine(), self.tagger
        )

    def test_a_wallpaper_is_linked_and_tagged_in_visia(self):
        url = "https://visia.example/api/public/images/00000000-0000-0000-0000-000000000002"
        scene = self.service.set_wallpaper(2, url)
        self.assertEqual(scene["wallpaper_url"], url)
        self.assertEqual(scene["visia_tag"], "tagged")
        self.assertEqual(self.tagger.tagged, [(url, ("wallpaper", "scheme wallpaper", "pulse"))])

    def test_built_in_schemes_can_have_a_wallpaper_too(self):
        self.assertEqual(self.service.set_wallpaper(1, "https://example.com/a.jpg")["wallpaper_url"], "https://example.com/a.jpg")

    def test_none_unlinks_and_bad_urls_are_refused(self):
        self.assertIsNone(self.service.set_wallpaper(2, None)["wallpaper_url"])
        with self.assertRaises(ValueError):
            self.service.set_wallpaper(2, "ftp://example.com/a.jpg")
        with self.assertRaises(NotFoundError):
            self.service.set_wallpaper(99, "https://example.com/a.jpg")

    def test_a_wallpaper_from_the_page_is_stored_in_visia_and_linked(self):
        scene = self.service.store_wallpaper(2, "aGVsbG8=")
        self.assertEqual(self.tagger.stored, [("pulse_wallpaper", ["wallpaper", "scheme wallpaper", "pulse"], "aGVsbG8=")])
        self.assertTrue(scene["wallpaper_url"].endswith("000000000001"))

    def test_storing_needs_visia_and_a_picture(self):
        with self.assertRaises(ValueError):
            self.service.store_wallpaper(2, "")
        bare = SceneService(FakeScenes(), TransitionService(FakeTransitions()), FakeControl(), FakeEngine())
        with self.assertRaises(ValueError):
            bare.store_wallpaper(2, "aGVsbG8=")


class PresetTests(unittest.TestCase):
    def test_valid_presets_referencing_real_transitions(self):
        saved, transitions = [], []

        class Scenes:
            def upsert_preset(self, entry): saved.append(entry)

        class Transitions:
            def upsert_preset(self, entry): transitions.append(entry)
            def list(self): return [{"id": i, "name": t.name} for i, t in enumerate(transitions, 1)]

        PresetCatalog(Scenes(), Transitions()).install()
        self.assertEqual(
            len(saved),
            len(SOLIDS) + len(SEQUENCES) + len(WEATHER_SOLIDS) + len(WEATHER_SEQUENCES)
            + len(MUSIC_SOLIDS) + len(MUSIC_SEQUENCES),
        )
        self.assertEqual(len(saved), 34)
        self.assertEqual(len(transitions), len(TRANSITIONS))
        sequences = [scene for scene in saved if scene.kind == "sequence"]
        self.assertTrue(all(step.transition_id for scene in sequences for step in scene.steps))


if __name__ == "__main__":
    unittest.main()


class BlackFadeTests(unittest.TestCase):
    def test_fade_to_and_from_black_keeps_the_color_pure(self):
        red, black = step(color="#FF0000", brightness=100), step(color="#000000", brightness=10)
        down = [black.blend(red, t / 10) for t in range(1, 10)]
        up = [red.blend(black, t / 10) for t in range(1, 10)]
        self.assertTrue(all(frame["color"] == "#FF0000" for frame in down + up))
        self.assertEqual([frame["brightness"] for frame in down][:3], [91, 82, 73])
        self.assertEqual(up[0]["brightness"], 19)

    def test_fade_from_black_to_white_light_stays_white(self):
        frame = step(color_temp=2700, brightness=80).blend(step(color="#000000", brightness=10), 0.5)
        self.assertEqual((frame.get("color_temp"), frame.get("color")), (2700, None))
