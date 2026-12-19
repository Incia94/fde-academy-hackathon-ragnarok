"""Demonstration engine recordings, synthesised deterministically (fixed seeds) so the demo is reproducible and no
third-party audio is redistributed. They are clearly labelled as demonstration samples wherever they are used.

  reference_normal_engine.wav  the "normal idle" reference EngineSense compares against
  demo_normal_engine.wav       another normal idle (slightly different speed and noise), expected: no significant anomaly
  demo_unusual_engine.wav      the same engine with knocking transients, an intermittent squeal and an uneven rhythm"""
import io
import os
import wave

import numpy as np

from guardian.audio import SAMPLES_DIR, SR

FILES = {"reference": "reference_normal_engine.wav", "normal": "demo_normal_engine.wav", "unusual": "demo_unusual_engine.wav"}


def _engine(seconds, rpm, seed, unusual=False):
    rng = np.random.default_rng(seed)
    t = np.arange(int(seconds * SR)) / SR
    f0 = rpm / 60 * 2  # 4-cylinder, 4-stroke: two firings per revolution
    wobble = 1 + 0.01 * np.sin(2 * np.pi * 0.5 * t)
    phase = 2 * np.pi * f0 * np.cumsum(wobble) / SR
    y = np.zeros_like(t)
    for k in range(1, 60):
        y += (1 / k ** 1.1) * np.sin(k * phase + rng.uniform(0, 2 * np.pi))
    # combustion pulses
    pulse_t = np.arange(0, seconds, 1 / f0)
    env = np.zeros_like(t)
    for i, pt in enumerate(pulse_t):
        if unusual and i % 7 == 3:
            continue  # a skipped firing: uneven rhythm
        idx = int(pt * SR)
        n = min(len(t) - idx, int(0.012 * SR))
        if n > 0:
            env[idx: idx + n] += np.exp(-np.arange(n) / (0.003 * SR))
    noise = np.convolve(rng.normal(0, 1, len(t)), np.ones(4) / 4, mode="same")
    y = 0.5 * y / np.max(np.abs(y)) + 0.35 * env * noise + 0.03 * noise
    if unusual:
        # knocking: short broadband metallic transients, twice a second
        for kt in np.arange(0.2, seconds, 0.5):
            idx = int(kt * SR)
            n = min(len(t) - idx, int(0.02 * SR))
            if n > 0:
                burst = rng.normal(0, 1, n) * np.exp(-np.arange(n) / (0.004 * SR))
                y[idx: idx + n] += 1.2 * (burst + np.sin(2 * np.pi * 4200 * np.arange(n) / SR))
        # intermittent belt squeal around 3.4 kHz
        gate = (np.sin(2 * np.pi * 0.35 * t) > 0.2).astype(float)
        y += 0.18 * gate * np.sin(2 * np.pi * (3400 + 40 * np.sin(2 * np.pi * 3 * t)) * t)
    y = y / np.max(np.abs(y)) * 0.6
    return y.astype(np.float32)


def wav_bytes(y):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((np.clip(y, -1, 1) * 32767).astype("<i2").tobytes())
    return buf.getvalue()


def ensure():
    os.makedirs(SAMPLES_DIR, exist_ok=True)
    spec = {"reference": (8, 780, 1, False), "normal": (6, 820, 2, False), "unusual": (6, 800, 3, True)}
    for key, (sec, rpm, seed, unusual) in spec.items():
        p = os.path.join(SAMPLES_DIR, FILES[key])
        if not os.path.exists(p):
            try:
                open(p, "wb").write(wav_bytes(_engine(sec, rpm, seed, unusual)))
            except OSError:
                pass


def read(key):
    p = os.path.join(SAMPLES_DIR, FILES[key])
    if not os.path.exists(p):
        ensure()
    if os.path.exists(p):
        return open(p, "rb").read()
    return wav_bytes(_engine(6, 800, {"reference": 1, "normal": 2, "unusual": 3}[key], key == "unusual"))
