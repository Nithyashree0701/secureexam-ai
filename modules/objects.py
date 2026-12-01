from pathlib import Path

MODEL_PATH = Path(__file__).resolve().parent.parent / "models" / "yolov8n.pt"

# COCO class id -> (violation type, minimum confidence)
WATCHED = {
    67: ("PHONE_DETECTED", 0.45),   # cell phone
    73: ("BOOK_DETECTED", 0.50),    # book
    63: ("SECOND_SCREEN", 0.55),    # laptop
    62: ("SECOND_SCREEN", 0.55),    # tv
}
PERSON_CLASS = 0
PERSON_CONFIDENCE = 0.50

_model = None


def load():
    """Load the model once. The first call downloads about 6 MB."""
    global _model
    if _model is None:
        from ultralytics import YOLO
        MODEL_PATH.parent.mkdir(exist_ok=True)
        _model = YOLO(str(MODEL_PATH))
    return _model


def detect(image):
    """Return a list of {type, confidence}, one entry per violation type."""
    model = load()
    result = model.predict(image, imgsz=640, conf=0.35, verbose=False)[0]

    best = {}
    people = 0
    for box in result.boxes:
        cls = int(box.cls[0])
        conf = float(box.conf[0])
        if cls == PERSON_CLASS and conf >= PERSON_CONFIDENCE:
            people += 1
        elif cls in WATCHED:
            vtype, minimum = WATCHED[cls]
            if conf >= minimum and conf > best.get(vtype, 0):
                best[vtype] = conf

    if people >= 2:
        best["EXTRA_PERSON"] = 1.0

    return [{"type": t, "confidence": round(c, 2)} for t, c in best.items()]