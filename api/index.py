"""Vercel entry point. Vercel runs this file as a Python serverless function and serves the FastAPI `app` from it.
Cloud Run and Docker ignore it (they run app/app.py)."""
import os
import sys

os.environ.setdefault("DENSE_ENABLED", "false")   # keeps the function under Vercel's size limit; BM25 still scores 103
os.environ.setdefault("SERVERLESS", "true")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))

from main import app  # noqa: E402,F401
