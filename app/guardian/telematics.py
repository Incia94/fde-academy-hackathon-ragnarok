"""ImpactSense: a configurable sensor-fusion rule engine for vehicle telematics.

Input: a short window of readings, each {t (s), speed_kmh, ax, ay, az (g; az includes gravity, about 1 g), gx, gy, gz
(deg/s)}. In this prototype the readings are SIMULATED (demo scenarios below, or posted by a test harness); the web app is
not a continuous crash-detection system. A future in-car device or phone SDK would post the same shape.

Classes: normal, hard_braking, pothole_impact, possible_collision. Rules are deterministic and their thresholds come
from DEFAULT_RULES, overridable with the GUARDIAN_IMPACT_RULES environment variable (JSON). A classification is a signal
to check on the customer, never a confirmed accident."""
import json
import math
import os

DEFAULT_RULES = {
    "collision_g": 4.0,            # horizontal acceleration peak (g) typical of an impact, not of braking
    "collision_speed_drop_kmh": 15,  # speed lost within the window after the peak
    "collision_window_s": 1.5,
    "rollover_rotation_dps": 180,  # gyroscope rate that, with a strong jolt, suggests a spin or rollover
    "rollover_min_g": 3.0,
    "pothole_vertical_g": 2.0,     # vertical jolt (|az - 1|)
    "pothole_max_horizontal_g": 2.5,
    "braking_g": 0.45,             # sustained deceleration
    "braking_max_g": 1.3,
}


def rules():
    r = dict(DEFAULT_RULES)
    try:
        r.update(json.loads(os.environ.get("GUARDIAN_IMPACT_RULES") or "{}"))
    except ValueError:
        pass
    return r


def validate(readings):
    if not isinstance(readings, list) or len(readings) < 5:
        raise ValueError("At least 5 telematics readings are needed.")
    if len(readings) > 5000:
        raise ValueError("Too many readings in one window (max 5000).")
    out = []
    for i, r in enumerate(readings):
        try:
            row = {k: float(r.get(k, 0.0)) for k in ("t", "speed_kmh", "ax", "ay", "az", "gx", "gy", "gz")}
        except (TypeError, ValueError, AttributeError):
            raise ValueError(f"Reading {i} is not valid.")
        if any(math.isnan(v) or math.isinf(v) for v in row.values()):
            raise ValueError(f"Reading {i} has an invalid number.")
        if not (0 <= row["speed_kmh"] <= 300) or max(abs(row["ax"]), abs(row["ay"]), abs(row["az"])) > 50:
            raise ValueError(f"Reading {i} is outside physical limits.")
        out.append(row)
    return sorted(out, key=lambda r: r["t"])


def classify(readings):
    R = rules()
    rs = validate(readings)
    horiz = [math.hypot(r["ax"], r["ay"]) for r in rs]
    vert = [abs(r["az"] - 1.0) for r in rs]
    rot = [max(abs(r["gx"]), abs(r["gy"]), abs(r["gz"])) for r in rs]
    i_pk = max(range(len(rs)), key=lambda i: horiz[i])
    t_pk = rs[i_pk]["t"]
    before = max([r["speed_kmh"] for r in rs if t_pk - 1.0 <= r["t"] <= t_pk] or [rs[i_pk]["speed_kmh"]])
    after = min([r["speed_kmh"] for r in rs if t_pk <= r["t"] <= t_pk + R["collision_window_s"]] or [rs[i_pk]["speed_kmh"]])
    drop = max(0.0, before - after)
    decel = [-r["ax"] for r in rs]
    sustained = sum(1 for d in decel if R["braking_g"] <= d <= R["braking_max_g"])
    signals = {"peak_horizontal_g": round(horiz[i_pk], 2), "peak_vertical_g": round(max(vert), 2),
               "peak_rotation_dps": round(max(rot), 1), "speed_before_kmh": round(before, 1),
               "speed_after_kmh": round(after, 1), "speed_drop_kmh": round(drop, 1), "at_s": round(t_pk, 2)}
    reasons = []
    if horiz[i_pk] >= R["collision_g"] and drop >= R["collision_speed_drop_kmh"]:
        reasons.append(f"a {horiz[i_pk]:.1f} g jolt with the speed falling by {drop:.0f} km/h within "
                       f"{R['collision_window_s']} s")
    if max(rot) >= R["rollover_rotation_dps"] and horiz[i_pk] >= R["rollover_min_g"]:
        reasons.append(f"a {max(rot):.0f} deg/s rotation together with a {horiz[i_pk]:.1f} g jolt")
    if reasons:
        return {"class": "possible_collision", "label": "Possible vehicle collision", "signals": signals, "reasons": reasons,
                "rules": R}
    if max(vert) >= R["pothole_vertical_g"] and horiz[i_pk] < R["pothole_max_horizontal_g"] and drop < R["collision_speed_drop_kmh"]:
        return {"class": "pothole_impact", "label": "Pothole or road-surface impact", "signals": signals,
                "reasons": [f"a {max(vert):.1f} g vertical jolt without a strong horizontal impact or a sudden stop"], "rules": R}
    if sustained >= 5 and horiz[i_pk] < R["collision_g"]:
        return {"class": "hard_braking", "label": "Sudden braking, no collision", "signals": signals,
                "reasons": ["firm deceleration without an impact spike"], "rules": R}
    return {"class": "normal", "label": "Normal driving", "signals": signals, "reasons": ["no threshold was crossed"], "rules": R}


# ------------------------------------------------------------------ demo scenarios (simulated)
def scenario(name, hz=50, seconds=6.0):
    n = int(hz * seconds)
    out = []
    for i in range(n):
        t = i / hz
        r = {"t": round(t, 3), "speed_kmh": 42.0, "ax": 0.02 * math.sin(t * 3), "ay": 0.03 * math.sin(t * 1.7),
             "az": 1.0 + 0.04 * math.sin(t * 11), "gx": 1.5 * math.sin(t), "gy": 1.0 * math.cos(t), "gz": 2.0 * math.sin(t / 2)}
        if name == "hard_braking" and 2.0 <= t <= 4.0:
            r["ax"] = -0.75
            r["speed_kmh"] = max(0.0, 42 - (t - 2.0) * 21)
        elif name == "hard_braking" and t > 4.0:
            r["speed_kmh"] = 0.0
        elif name == "pothole" and 3.0 <= t <= 3.08:
            r["az"] = 3.6
            r["ax"] = -0.6
        elif name == "collision":
            if 3.0 <= t <= 3.06:
                r["ax"], r["ay"], r["gz"] = -7.8, 2.1, 210.0
            if t >= 3.0:
                r["speed_kmh"] = max(0.0, 42 - (t - 3.0) * 120)
        out.append(r)
    return out


SCENARIOS = {"normal": "Normal driving", "hard_braking": "Sudden braking without a collision", "pothole": "Pothole impact",
             "collision": "Possible vehicle collision"}
