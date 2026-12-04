import unittest

from app.integrations import image_style


class ImageStyleTests(unittest.TestCase):
    def test_only_the_subject_changes(self):
        bulb, mouse = (image_style.prompt("device", subject) for subject in ("a {smart}  bulb.", "a mouse"))
        self.assertIn("Product photograph of a {smart} bulb, the only", bulb)
        self.assertEqual(bulb.replace("a {smart} bulb", "a mouse"), mouse)
        self.assertIn("no logos", image_style.prompt("room", "a kitchen"))

    def test_bad_requests_are_refused(self):
        for kind, subject in (("device", "  "), ("device", "x" * 201), ("poster", "a bulb")):
            with self.assertRaises(ValueError):
                image_style.prompt(kind, subject)


if __name__ == "__main__":
    unittest.main()
