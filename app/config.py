"""Central configuration. Every provider, model and key comes from the environment (app/.env locally)."""
import datetime as dt
import os

APP_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(APP_DIR)

# Read app/.env if present. A variable already set in the environment wins (so the hidden test's DATA_DIR applies).
_ENV = os.path.join(APP_DIR, ".env")
if os.path.exists(_ENV):
    for _line in open(_ENV, encoding="utf-8-sig"):
        _key, _eq, _val = _line.strip().partition("=")
        if _eq and not _key.startswith("#") and _val.strip():
            os.environ.setdefault(_key.strip(), _val.strip())

DATA_DIR = os.path.abspath(os.environ.get("DATA_DIR", os.path.join(ROOT_DIR, "data")))
DOCS_DIR = os.path.join(DATA_DIR, "documents")
DB_PATH = os.path.join(DATA_DIR, "database", "lanesure_claims.db")
CACHE_DIR = os.path.join(APP_DIR, "cache")

# The scenario date. "Today" in any question means this date (hackathon/DATA.md).
TODAY = dt.date.fromisoformat(os.environ.get("TODAY", "2026-12-18"))

# Evaluation mode: when a request carries no session token, trust the `user` object in the body, as the
# official /ask contract requires. With a token, the server-side session decides the user and role.
EVAL_MODE = os.environ.get("EVAL_MODE", "true").lower() == "true"
DEMO_OTP = os.environ.get("DEMO_OTP", "000000")  # development only, shown on the login screen
SESSION_SECRET = os.environ.get("SESSION_SECRET", "dev-only-change-me")

# LLM chain: base_url|model|KEY_ENV_NAME, comma separated, tried in order. Free tiers only.
LLM_CHAIN = [m.split("|") for m in os.environ.get("LLM_CHAIN", "").split(",") if m.count("|") == 2]
LLM_TIMEOUT = float(os.environ.get("LLM_TIMEOUT", "25"))
LLM_ENABLED = os.environ.get("LLM_ENABLED", "true").lower() == "true"

# Optional services
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
GEMINI_VISION_MODEL = os.environ.get("GEMINI_VISION_MODEL", "")  # set to a free-tier Flash model id
GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "")
GROQ_WHISPER_MODEL = os.environ.get("GROQ_WHISPER_MODEL", "whisper-large-v3")
SARVAM_API_KEY = os.environ.get("SARVAM_API_KEY", "")
SARVAM_STT_MODEL = os.environ.get("SARVAM_STT_MODEL", "saaras:v4")
SARVAM_TTS_MODEL = os.environ.get("SARVAM_TTS_MODEL", "bulbul:v4-flash")
SIU_PDF_PASSWORD = os.environ.get("SIU_PDF_PASSWORD", "")  # issued by IT to Claims Managers; never committed

DENSE_ENABLED = os.environ.get("DENSE_ENABLED", "true").lower() == "true"
EMBED_MODEL = os.environ.get("EMBED_MODEL", "BAAI/bge-small-en-v1.5")
RERANK_ENABLED = os.environ.get("RERANK_ENABLED", "false").lower() == "true"
RERANK_MODEL = os.environ.get("RERANK_MODEL", "Xenova/ms-marco-MiniLM-L-6-v2")

CORS_ORIGINS = [o.strip() for o in os.environ.get("CORS_ORIGINS", "*").split(",") if o.strip()]
MAX_UPLOAD_MB = int(os.environ.get("MAX_UPLOAD_MB", "10"))
SARVAM_TTS_SPEAKER = os.environ.get("SARVAM_TTS_SPEAKER", "")
SARVAM_TRANSLATE_MODEL = os.environ.get("SARVAM_TRANSLATE_MODEL", "mayura:v1")
# Vision for photos the user uploads: OpenAI-compatible endpoints, base_url|model|KEY_ENV, tried in order (free tiers).
VISION_CHAIN = [m.split("|") for m in os.environ.get("VISION_CHAIN", "").split(",") if m.count("|") == 2]
