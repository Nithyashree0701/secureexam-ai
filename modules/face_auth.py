import base64
from pathlib import Path

import cv2
import numpy as np

MODEL_DIR = Path(__file__).resolve().parent.parent / "models"
DETECTOR_PATH = MODEL_DIR / "face_detection_yunet_2023mar.onnx"
RECOGNIZER_PATH = MODEL_DIR / "face_recognition_sface_2021dec.onnx"

# Cosine similarity needed to accept a match. 0.363 is OpenCV's recommended value.
# Raise it (for example 0.45) to make verification stricter.
MATCH_THRESHOLD = 0.363
MIN_FACE_WIDTH = 80  # pixels; smaller means the candidate is too far away

_detector = None
_recognizer = None


def _load_models():
    global _detector, _recognizer
    if _detector is None:
        _detector = cv2.FaceDetectorYN.create(str(DETECTOR_PATH), "", (320, 320), 0.8, 0.3, 5000)
        _recognizer = cv2.FaceRecognizerSF.create(str(RECOGNIZER_PATH), "")


def decode_image(data_url):
    """Convert a browser data URL (base64 JPEG) into an OpenCV image."""
    try:
        encoded = data_url.split(",", 1)[1]
        buffer = np.frombuffer(base64.b64decode(encoded), np.uint8)
        return cv2.imdecode(buffer, cv2.IMREAD_COLOR)
    except Exception:
        return None


def get_embedding(image):
    """Return (embedding, error_message). Exactly one clear face is required."""
    _load_models()
    height, width = image.shape[:2]
    _detector.setInputSize((width, height))
    _, faces = _detector.detect(image)

    if faces is None or len(faces) == 0:
        return None, "No face detected. Face the camera in good lighting."
    if len(faces) > 1:
        return None, "More than one face detected. Only the candidate may be visible."

    face = faces[0]
    if face[2] < MIN_FACE_WIDTH:
        return None, "Your face is too far from the camera. Move closer."

    aligned = _recognizer.alignCrop(image, face)
    feature = _recognizer.feature(aligned).flatten().astype(np.float32)
    feature /= np.linalg.norm(feature)
    return feature, None


def to_bytes(embedding):
    return embedding.astype(np.float32).tobytes()


def from_bytes(blob):
    return np.frombuffer(blob, dtype=np.float32)


def similarity(a, b):
    """Cosine similarity of two normalised embeddings."""
    return float(np.dot(a, b))

def get_face_box(image):
    """Return (x, y, w, h) of the single detected face, or None."""
    _load_models()
    height, width = image.shape[:2]
    _detector.setInputSize((width, height))
    _, faces = _detector.detect(image)
    if faces is None or len(faces) != 1:
        return None
    x, y, w, h = faces[0][:4]
    return int(x), int(y), int(w), int(h)