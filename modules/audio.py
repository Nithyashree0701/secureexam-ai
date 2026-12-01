import io

import numpy as np
import librosa

SR = 16000
MIN_VOICED_FRAMES = 40       # not enough speech to judge
MIN_SEMITONE_GAP = 6.0       # two voices must differ by at least this much
MIN_CLUSTER_SHARE = 0.25     # each voice must make up at least 25% of voiced frames
MAX_CLUSTER_SPREAD = 2.5     # a single voice stays tight in semitones


def _two_clusters(x):
    centers = np.array([np.percentile(x, 15), np.percentile(x, 85)])
    labels = np.zeros(len(x), dtype=int)
    for _ in range(25):
        labels = np.abs(x[:, None] - centers[None, :]).argmin(axis=1)
        new = np.array([x[labels == k].mean() if np.any(labels == k) else centers[k] for k in range(2)])
        if np.allclose(new, centers):
            break
        centers = new
    return labels, centers


def analyze(wav_bytes):
    """Estimate whether a clip may contain two different voices. Experimental."""
    y, _ = librosa.load(io.BytesIO(wav_bytes), sr=SR, mono=True)
    result = {"multiple": False, "voiced_frames": 0, "gap": 0.0}
    if len(y) < SR * 2:
        return result

    f0, voiced, _ = librosa.pyin(y, fmin=65, fmax=400, sr=SR, frame_length=1024)
    f0 = f0[voiced & ~np.isnan(f0)]
    result["voiced_frames"] = int(len(f0))
    if len(f0) < MIN_VOICED_FRAMES:
        return result

    semitones = 12 * np.log2(f0 / 55.0)
    labels, centers = _two_clusters(semitones)
    gap = float(abs(centers[0] - centers[1]))
    result["gap"] = round(gap, 1)

    shares = [float(np.mean(labels == k)) for k in range(2)]
    spreads = [float(semitones[labels == k].std()) if np.any(labels == k) else 99 for k in range(2)]

    result["multiple"] = (
        gap >= MIN_SEMITONE_GAP
        and min(shares) >= MIN_CLUSTER_SHARE
        and max(spreads) <= MAX_CLUSTER_SPREAD
    )
    return result


def warmup():
    """The first librosa call compiles code and is slow, so run it once at startup."""
    noise = (np.random.randn(SR * 2) * 0.01).astype(np.float32)
    librosa.pyin(noise, fmin=65, fmax=400, sr=SR, frame_length=1024)