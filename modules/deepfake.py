import os

import cv2
from PIL import Image

from modules import face_auth

# You can switch models without editing code: set the DEEPFAKE_MODEL environment variable.
MODEL_ID = os.environ.get("DEEPFAKE_MODEL", "dima806/deepfake_vs_real_image_detection")

# A frame is "suspicious" at or above this fake probability.
# Measure your own webcam first (Step 6), then set this above your normal scores.
THRESHOLD = 0.85

_pipe = None


def load():
    global _pipe
    if _pipe is None:
        from transformers import pipeline
        _pipe = pipeline("image-classification", model=MODEL_ID)
    return _pipe


def score(image):
    """Return the fake probability (0 to 1) for the face in the image, or None if no single face."""
    box = face_auth.get_face_box(image)
    if box is None:
        return None

    x, y, w, h = box
    margin = int(0.2 * max(w, h))
    height, width = image.shape[:2]
    crop = image[max(0, y - margin):min(height, y + h + margin),
                 max(0, x - margin):min(width, x + w + margin)]
    rgb = cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)

    results = load()(Image.fromarray(rgb), top_k=None)
    fake = 0.0
    for r in results:
        if "fake" in r["label"].lower():
            fake = max(fake, float(r["score"]))
    return round(fake, 3)