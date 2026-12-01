import sys
import time
import urllib.request
from pathlib import Path

BASE = "https://github.com/opencv/opencv_zoo/raw/main/models/"
FILES = {
    "face_detection_yunet_2023mar.onnx": (BASE + "face_detection_yunet/face_detection_yunet_2023mar.onnx", 200),
    "face_recognition_sface_2021dec.onnx": (BASE + "face_recognition_sface/face_recognition_sface_2021dec.onnx", 30000),
}  # (url, minimum expected size in KB)

folder = Path(__file__).parent / "models"
folder.mkdir(exist_ok=True)


def progress(blocks, block_size, total):
    if total > 0:
        done = min(100, blocks * block_size * 100 // total)
        sys.stdout.write(f"\r  {done}%  ({blocks * block_size // 1024} KB)")
        sys.stdout.flush()


opener = urllib.request.build_opener()
opener.addheaders = [("User-Agent", "Mozilla/5.0")]
urllib.request.install_opener(opener)

for name, (url, min_kb) in FILES.items():
    target = folder / name

    if target.exists() and target.stat().st_size // 1024 >= min_kb:
        print(f"{name}: already downloaded, skipping.")
        continue

    target.unlink(missing_ok=True)  # remove any partial file
    print(f"Downloading {name} ...")

    for attempt in range(1, 4):
        try:
            urllib.request.urlretrieve(url, target, progress)
            print()
            break
        except Exception as e:
            print(f"\n  Attempt {attempt} failed: {e}")
            target.unlink(missing_ok=True)
            time.sleep(2)
    else:
        print(f"  Could not download {name}. Use the manual method below.")
        continue

    print(f"  saved, {target.stat().st_size // 1024} KB")

print("Done.")