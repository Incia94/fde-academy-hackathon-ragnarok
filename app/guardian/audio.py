"""EngineSense: acoustic anomaly screening of an engine recording.

What it does: reads a WAV recording (the browser converts microphone recordings and MP3/other uploads to 16 kHz mono WAV
before upload), checks that the recording is good enough to judge, extracts log-mel / MFCC features (librosa when it is
installed, an equivalent NumPy implementation otherwise), and compares them with a reference recording of a normal engine.

Three outcomes, nothing more: "normal" (no significant anomaly detected), "anomaly" (unusual acoustic pattern detected) or
"insufficient" (insufficient audio quality to assess). The anomaly index is a distance from the reference, in units of
the reference's own variation; it is NOT a probability of a fault or of a claim, and nothing here diagnoses a specific
mechanical failure."""
import io
import os
import wave

import numpy as np

SR = 16000
N_FFT, HOP, N_MELS, N_MFCC = 1024, 512, 40, 20
MIN_SECONDS, MAX_SECONDS = 2.0, 60.0
THRESHOLD = float(os.environ.get("ENGINESENSE_THRESHOLD", "1.0"))  # anomaly index above this is "unusual"
HERE = os.path.dirname(__file__)
SAMPLES_DIR = os.path.join(os.path.dirname(HERE), "static", "guardian")
REFERENCE = os.path.join(SAMPLES_DIR, "reference_normal_engine.wav")

try:  # librosa is used when available (Docker / local); the serverless build uses the NumPy path below.
    import librosa  # noqa: F401
    HAVE_LIBROSA = True
except Exception:  # pragma: no cover
    HAVE_LIBROSA = False


class AudioError(ValueError):
    """The file is not audio this module can read (unsupported or corrupted)."""


# ------------------------------------------------------------------ decoding
def decode(data: bytes):
    """WAV (PCM 8/16/24/32-bit, mono or stereo, any rate) -> float32 mono at 16 kHz. Anything else is AudioError.
    MP3 and browser formats are decoded to WAV in the browser; with librosa installed, MP3 is also read here."""
    if not data or len(data) < 64:
        raise AudioError("The file is empty or too small to be a recording.")
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        try:
            with wave.open(io.BytesIO(data)) as w:
                ch, width, rate, n = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()
                raw = w.readframes(n)
        except (wave.Error, EOFError) as e:
            raise AudioError(f"The WAV file is damaged ({e}).")
        if width == 1:
            x = (np.frombuffer(raw, np.uint8).astype(np.float32) - 128) / 128
        elif width == 2:
            x = np.frombuffer(raw, "<i2").astype(np.float32) / 32768
        elif width == 3:
            b = np.frombuffer(raw, np.uint8).reshape(-1, 3)
            v = (b[:, 0].astype(np.int32) | (b[:, 1].astype(np.int32) << 8) | (b[:, 2].astype(np.int32) << 16))
            x = (np.where(v >= 1 << 23, v - (1 << 24), v) / float(1 << 23)).astype(np.float32)
        elif width == 4:
            x = np.frombuffer(raw, "<i4").astype(np.float32) / 2147483648
        else:
            raise AudioError("Unsupported WAV sample format.")
        if ch > 1:
            x = x[: len(x) // ch * ch].reshape(-1, ch).mean(axis=1)
        if not len(x):
            raise AudioError("The WAV file has no audio in it.")
        return _resample(x, rate)
    if HAVE_LIBROSA and (data[:3] == b"ID3" or data[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2")):
        try:
            import soundfile  # noqa: F401  (librosa's MP3 path)
            y, _ = librosa.load(io.BytesIO(data), sr=SR, mono=True)
            return y.astype(np.float32)
        except Exception as e:
            raise AudioError(f"The MP3 file could not be read ({type(e).__name__}).")
    raise AudioError("Unsupported audio format. Please record in the app, or upload a WAV or MP3 file.")


def _resample(x, rate):
    if rate == SR:
        return x.astype(np.float32)
    n = int(round(len(x) * SR / rate))
    return np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x).astype(np.float32)


# ------------------------------------------------------------------ features
def _mel_filters():
    def hz2mel(f):
        return 2595 * np.log10(1 + f / 700)

    def mel2hz(m):
        return 700 * (10 ** (m / 2595) - 1)
    pts = mel2hz(np.linspace(hz2mel(20), hz2mel(SR / 2), N_MELS + 2))
    bins = np.floor((N_FFT + 1) * pts / SR).astype(int)
    fb = np.zeros((N_MELS, N_FFT // 2 + 1))
    for m in range(1, N_MELS + 1):
        a, b, c = bins[m - 1], bins[m], bins[m + 1]
        for k in range(a, b):
            fb[m - 1, k] = (k - a) / max(b - a, 1)
        for k in range(b, c):
            fb[m - 1, k] = (c - k) / max(c - b, 1)
    return fb


_FB = None
_DCT = None


def _stft_power(y):
    win = np.hanning(N_FFT)
    n = 1 + max(0, (len(y) - N_FFT) // HOP)
    frames = np.stack([y[i * HOP: i * HOP + N_FFT] * win for i in range(n)]) if len(y) >= N_FFT else np.zeros((1, N_FFT))
    return np.abs(np.fft.rfft(frames, axis=1)) ** 2  # (frames, bins)


def features(y):
    """Returns log-mel (frames x mels), MFCC (frames x 20), the power spectrum and per-frame RMS."""
    global _FB, _DCT
    P = _stft_power(y)
    if HAVE_LIBROSA:
        mel = librosa.feature.melspectrogram(S=P.T, sr=SR, n_mels=N_MELS, fmin=20).T
        logmel = np.log(mel + 1e-10)
        mfcc = librosa.feature.mfcc(S=librosa.power_to_db(mel.T), n_mfcc=N_MFCC).T
    else:
        if _FB is None:
            _FB = _mel_filters()
            k = np.arange(N_MELS)
            _DCT = np.cos(np.pi / N_MELS * (k[None, :] + 0.5) * np.arange(N_MFCC)[:, None]) * np.sqrt(2 / N_MELS)
        mel = P @ _FB.T
        logmel = np.log(mel + 1e-10)
        mfcc = (10 * np.log10(mel + 1e-10)) @ _DCT.T
    rms = np.sqrt(np.mean(np.stack([y[i * HOP: i * HOP + N_FFT] for i in range(len(P))]) ** 2, axis=1)) if len(y) >= N_FFT else np.array([0.0])
    return logmel, mfcc, P, rms


def _profile(y):
    logmel, mfcc, P, rms = features(y)
    freqs = np.fft.rfftfreq(N_FFT, 1 / SR)
    total = P.sum(axis=1) + 1e-12
    hf = P[:, freqs >= 3000].sum(axis=1) / total               # share of energy above 3 kHz (squeal, knock)
    flux = np.sqrt((np.diff(logmel, axis=0).clip(min=0) ** 2).mean(axis=1)) if len(logmel) > 1 else np.zeros(1)
    flat = np.exp(np.mean(np.log(P + 1e-12), axis=1)) / (np.mean(P, axis=1) + 1e-12)
    return {"mfcc_mean": mfcc.mean(axis=0), "mfcc_std": mfcc.std(axis=0) + 1e-6, "hf": hf, "flux": flux,
            "flatness": float(np.mean(flat)), "rms": rms, "logmel": logmel}


def summary(p):
    """The parts of a profile needed for comparison, as plain numbers (storable as a customer's baseline)."""
    thr = float(np.mean(p["flux"]) + 4 * np.std(p["flux"]))
    return {"mfcc_mean": [float(v) for v in p["mfcc_mean"]], "mfcc_std": [float(v) for v in p["mfcc_std"]],
            "hf": float(np.mean(p["hf"])), "flux_thr": thr, "flux_peaks": float(np.mean(p["flux"] > thr)),
            "rms_var": float(np.std(p["rms"]) / (np.mean(p["rms"]) + 1e-9))}


_REF = None


def reference():
    global _REF
    if _REF is None:
        if not os.path.exists(REFERENCE):
            from guardian import samples
            samples.ensure()
        _REF = summary(_profile(decode(open(REFERENCE, "rb").read())))
    return _REF


# ------------------------------------------------------------------ speech or engine?
def looks_like_speech(y):
    """Speech has pauses and a syllable rhythm (energy rising and falling 2 to 8 times a second); an idling engine is a
    steady drone. Used to route an uploaded recording to transcription or to EngineSense."""
    fr = int(0.02 * SR)
    n = len(y) // fr
    if n < 50:
        return False
    rms = np.sqrt(np.mean(y[: n * fr].reshape(n, fr) ** 2, axis=1)) + 1e-9
    p90 = np.percentile(rms, 90)
    pauses = float(np.mean(rms < 0.15 * p90))
    env = np.log(rms) - np.mean(np.log(rms))
    spec = np.abs(np.fft.rfft(env)) ** 2
    f = np.fft.rfftfreq(len(env), 0.02)
    syll = float(spec[(f >= 2) & (f <= 8)].sum() / (spec[(f > 0.2)].sum() + 1e-9))
    cv = float(np.std(rms) / np.mean(rms))
    return (pauses > 0.12 and cv > 0.6) or (syll > 0.35 and cv > 0.5)


def speech_stats(y):
    fr = int(0.02 * SR)
    n = len(y) // fr
    rms = np.sqrt(np.mean(y[: n * fr].reshape(n, fr) ** 2, axis=1)) + 1e-9
    return {"pauses": round(float(np.mean(rms < 0.15 * np.percentile(rms, 90))), 3), "cv": round(float(np.std(rms) / np.mean(rms)), 3)}


# ------------------------------------------------------------------ assessment
def envelope(y, points=240):
    """A small waveform outline for the UI."""
    if not len(y):
        return []
    step = max(1, len(y) // points)
    return [round(float(np.max(np.abs(y[i:i + step]))), 3) for i in range(0, step * points, step) if i < len(y)]


def assess(data: bytes, source="upload", baseline=None):
    """Returns {result, label, anomaly_index, threshold, signals, quality, waveform, method, notes}."""
    y = decode(data)
    dur = len(y) / SR
    out = {"duration_s": round(dur, 2), "waveform": envelope(y), "method": "librosa" if HAVE_LIBROSA else "numpy",
           "threshold": THRESHOLD, "source": source}
    peak = float(np.max(np.abs(y))) if len(y) else 0.0
    rms = float(np.sqrt(np.mean(y ** 2))) if len(y) else 0.0
    clip = float(np.mean(np.abs(y) > 0.985)) if len(y) else 0.0
    q = {"duration_s": round(dur, 2), "rms": round(rms, 4), "peak": round(peak, 3), "clipping_ratio": round(clip, 4)}
    problems = []
    if dur < MIN_SECONDS:
        problems.append(f"the recording is only {dur:.1f} s long; at least {MIN_SECONDS:.0f} s are needed")
    if dur > MAX_SECONDS:
        problems.append(f"the recording is longer than {MAX_SECONDS:.0f} s")
    if rms < 0.004:
        problems.append("the recording is almost silent; hold the phone closer to the engine bay")
    if clip > 0.05:
        problems.append("the recording is distorted (too loud); hold the phone a little further away")
    if not problems:
        p = _profile(y)
        q["spectral_flatness"] = round(p["flatness"], 3)
        if p["flatness"] > 0.45:
            problems.append("it sounds mostly like wind or background noise rather than an engine")
    out["quality"] = q
    if problems:
        out.update(result="insufficient", label="Insufficient audio quality to assess", anomaly_index=None,
                   signals={}, notes=["Could not assess: " + "; ".join(problems) + ". Please record 5 to 15 seconds "
                                      "with the engine idling, the bonnet open and the phone about 30 cm away."])
        return out
    r = baseline or reference()
    out["compared_with"] = ("your own baseline recording of this engine" if baseline else
                            "LaneSure's generic reference recording of a normal idling engine")
    out["profile"] = summary(p)
    mm, ms = np.array(r["mfcc_mean"]), np.array(r["mfcc_std"])
    timbre = float(np.mean(np.abs(p["mfcc_mean"][1:] - mm[1:]) / ms[1:]))
    if not baseline:
        timbre /= 2  # different phones and engines sound different; the generic reference weighs timbre less
    hf_ratio = float(np.mean(p["hf"]) / (r["hf"] + 1e-9))
    flux_peaks = float(np.mean(p["flux"] > r["flux_thr"]))
    ref_peaks = r["flux_peaks"]
    loud_var = float(np.std(p["rms"]) / (np.mean(p["rms"]) + 1e-9))
    ref_var = r["rms_var"]
    # Each component is scaled so that 1.0 is "clearly outside a normal idle"; the index is the largest.
    comps = {"timbre_shift": timbre / 1.5,
             "high_frequency_energy": max(0.0, hf_ratio - 1.0) / 2.0,
             "transient_knocks": max(0.0, flux_peaks - ref_peaks) / 0.04,
             "rhythm_irregularity": max(0.0, loud_var - ref_var) / 0.25}
    idx = max(comps.values())
    out["signals"] = {k: round(v, 2) for k, v in comps.items()}
    out["anomaly_index"] = round(idx, 2)
    drivers = [k for k, v in sorted(comps.items(), key=lambda kv: -kv[1]) if v > THRESHOLD]
    names = {"timbre_shift": "overall sound differs from a normal idle", "high_frequency_energy": "more high-pitched energy "
             "than normal (for example a squeal or whine)", "transient_knocks": "repeated sharp knocking or ticking sounds",
             "rhythm_irregularity": "an uneven rhythm (for example a stumble or misfire-like pattern)"}
    if idx > THRESHOLD:
        out.update(result="anomaly", label="Unusual acoustic pattern detected",
                   notes=["Signals: " + "; ".join(names[d] for d in drivers) + ".",
                          "This is a screening of the sound only. It does not identify a specific fault."])
    else:
        out.update(result="normal", label="No significant anomaly detected",
                   notes=["The recording is close to a normal idling engine. This does not rule out a fault that "
                          "makes no unusual sound."])
    return out
