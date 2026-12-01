import cv2
from modules import deepfake

print("Model:", deepfake.MODEL_ID)
print("Loading model (the first run downloads it)...")
print("Labels:", [l for l in deepfake.load().model.config.id2label.values()])

cap = cv2.VideoCapture(0)
scores = []
for i in range(10):
    for _ in range(5):          # let the camera settle
        cap.read()
    ok, frame = cap.read()
    if not ok:
        break
    s = deepfake.score(frame)
    scores.append(s)
    print(f"Frame {i + 1}: fake probability = {s}")
cap.release()
print("Scores:", scores)