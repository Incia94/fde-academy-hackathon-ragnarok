"""GeoGuard providers: official disaster alerts and weather forecasts for a customer's registered vehicle location.

Live sources (free, no key), used when GUARDIAN_LIVE_FEEDS is true and the network allows them:
  - NDMA SACHET CAP RSS feed (all-India; carries IMD, CWC and state disaster authority warnings),
    https://sachet.ndma.gov.in/cap_public_website/rss/rss_india.xml (override with SACHET_RSS_URL).
  - Open-Meteo daily forecast (rain, thunderstorm and hail codes, wind gusts), via services.alerts.forecast.
IMD's own warning APIs need IP whitelisting by IMD, so they are reached through SACHET here.

Mock provider: deterministic events injected by the Live Demo Simulator (or tests). Every alert carries live=True/False,
and simulated alerts are labelled as such in the app. Matching is by the registered city (and its state for state-wide
feeds); being in an affected area never means the vehicle was damaged."""
import hashlib
import os
import re
import time
import xml.etree.ElementTree as ET

SACHET_URL = os.environ.get("SACHET_RSS_URL", "https://sachet.ndma.gov.in/cap_public_website/rss/rss_india.xml")
CITY_STATE = {"Mumbai": "Maharashtra", "Pune": "Maharashtra", "Thane": "Maharashtra", "Nashik": "Maharashtra",
              "Kolhapur": "Maharashtra", "Satara": "Maharashtra", "Sangli": "Maharashtra", "Delhi": "Delhi",
              "Gurugram": "Haryana", "Noida": "Uttar Pradesh", "Ghaziabad": "Uttar Pradesh", "Bengaluru": "Karnataka",
              "Mysuru": "Karnataka", "Chennai": "Tamil Nadu", "Coimbatore": "Tamil Nadu", "Hyderabad": "Telangana",
              "Kolkata": "West Bengal", "Goa": "Goa"}
HAZARDS = {  # hazard -> words that identify it in a feed, and the policy wording's own term for the peril (clause C1)
    "heavy_rainfall": (r"heavy (to very heavy )?rain|extremely heavy rain|heavy rainfall", "flood and inundation"),
    "flood": (r"\bflood|inundat|waterlog", "flood and inundation"),
    "hailstorm": (r"\bhail", None),
    "cyclone": (r"cyclon", "cyclone"),
    "landslide": (r"landslide|landslip|mudslide", None),
    "thunderstorm": (r"thunderstorm|lightning|squall", "storm and lightning"),
}
LABEL = {"heavy_rainfall": "Heavy rainfall", "flood": "Flooding", "hailstorm": "Hailstorm", "cyclone": "Cyclone",
         "landslide": "Landslide", "thunderstorm": "Severe thunderstorm"}
_cache = {"at": 0, "items": []}


def live_enabled():
    return os.environ.get("GUARDIAN_LIVE_FEEDS", "true").lower() == "true"


def hazard_of(text):
    for h, (pat, _) in HAZARDS.items():
        if re.search(pat, text or "", re.I):
            return h
    return None


def sachet_items():
    """Parsed SACHET RSS items, cached for 10 minutes. [] when the feed is unreachable."""
    if not live_enabled():
        return []
    if time.time() - _cache["at"] < 600:
        return _cache["items"]
    items = []
    try:
        import httpx
        r = httpx.get(SACHET_URL, timeout=5, follow_redirects=True)
        r.raise_for_status()
        root = ET.fromstring(r.content)
        for it in root.iter("item"):
            title = (it.findtext("title") or "").strip()
            desc = (it.findtext("description") or "").strip()
            items.append({"title": title, "description": desc[:500], "link": (it.findtext("link") or "").strip(),
                          "published": (it.findtext("pubDate") or "").strip()})
    except Exception:
        items = []
    _cache.update(at=time.time(), items=items)
    return items


def live_alerts(city):
    """Live alerts that name the city (or, for state-wide items, its state)."""
    out = []
    state = CITY_STATE.get(city, "")
    for it in sachet_items():
        text = it["title"] + " " + it["description"]
        h = hazard_of(text)
        if not h:
            continue
        if not (re.search(r"\b" + re.escape(city) + r"\b", text, re.I) or (state and re.search(r"\b" + re.escape(state) + r"\b", text, re.I))):
            continue
        out.append({"hazard": h, "phase": "preventive", "title": it["title"][:140], "detail": it["description"][:300],
                    "area": city if re.search(re.escape(city), text, re.I) else state, "provider": "NDMA SACHET (CAP)",
                    "link": it["link"], "live": True, "simulated": False,
                    "key": hashlib.sha1(("sachet" + it["title"] + it["published"]).encode()).hexdigest()[:16]})
    try:
        from services.alerts import forecast
        days = forecast(city) or []
    except Exception:
        days = []
    for d in days:
        if d["rain_mm"] >= 64.5:  # IMD's threshold for "heavy rain" in a day
            out.append({"hazard": "heavy_rainfall", "phase": "preventive", "title": f"Heavy rainfall forecast in {city}",
                        "detail": f"{d['rain_mm']:.0f} mm forecast on {d['date']}.", "area": city, "provider": "Open-Meteo forecast",
                        "live": True, "simulated": False, "key": f"om-{city}-{d['date']}-rain"})
        if d["code"] in (96, 99):
            out.append({"hazard": "hailstorm", "phase": "preventive", "title": f"Thunderstorm with hail forecast in {city}",
                        "detail": f"Forecast for {d['date']}.", "area": city, "provider": "Open-Meteo forecast",
                        "live": True, "simulated": False, "key": f"om-{city}-{d['date']}-hail"})
        elif d["code"] == 95 or d["gust_kmh"] >= 70:
            out.append({"hazard": "thunderstorm", "phase": "preventive", "title": f"Severe thunderstorm forecast in {city}",
                        "detail": f"Gusts up to {d['gust_kmh']:.0f} km/h on {d['date']}.", "area": city,
                        "provider": "Open-Meteo forecast", "live": True, "simulated": False, "key": f"om-{city}-{d['date']}-storm"})
    return out


def mock_alert(city, hazard="heavy_rainfall", phase="preventive"):
    """A deterministic simulated alert for the demo (and tests)."""
    if phase == "preventive":
        title = f"{LABEL[hazard]} forecast near {city} (simulated)"
        detail = f"Simulated IMD-style warning: {LABEL[hazard].lower()} expected in {city} over the next 24 to 48 hours."
    else:
        title = f"{LABEL[hazard]} reported in {city} (simulated)"
        detail = f"Simulated NDMA-style alert: {LABEL[hazard].lower()} has affected parts of {city} in the last 24 hours."
    return {"hazard": hazard, "phase": phase, "title": title, "detail": detail, "area": city, "provider": "Demo simulator",
            "live": False, "simulated": True, "key": f"mock-{city}-{hazard}-{phase}"}
