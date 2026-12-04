"""The prompts Lumia's pictures are made with, so every new one looks like the ones there are.

Only the subject changes; the setting, light, and framing are fixed for each kind.
"""

from typing import Literal

PictureKind = Literal["device", "room"]
RULES = "Photorealistic, landscape 3:2 (1536x1024). No people, no text, no letters, no logos, no watermark."
TEMPLATES: dict[str, str] = {
    "device": (
        "Product photograph of {subject}, the only object in focus, centered and filling the middle of the frame, "
        "seen from slightly above on a dark walnut surface. Behind it a softly blurred modern home in warm, neutral "
        "tones, with a hint of greenery. Soft warm light from the left; the device's own light is on and glows gently."
    ),
    "room": (
        "Interior photograph of {subject}: modern and minimalist, warm wood, neutral textiles, indoor plants, large "
        "windows, seen at eye level with a wide lens. Warm, layered lighting with the lamps on."
    ),
}


def prompt(kind: PictureKind, subject: str) -> str:
    """The full prompt for a picture of ``subject``."""
    if kind not in TEMPLATES:
        raise ValueError(f"kind must be one of: {', '.join(TEMPLATES)}.")
    subject = " ".join(subject.split()).rstrip(".")
    if not 1 <= len(subject) <= 200:
        raise ValueError("Say what the picture shows, in at most 200 characters.")
    return f"{TEMPLATES[kind].replace('{subject}', subject)} {RULES}"
