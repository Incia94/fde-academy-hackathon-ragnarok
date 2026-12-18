"""Entry point kept at the starter's path so the kit's Dockerfile (`python app/app.py`) still works.
The service itself is in main.py; ingestion in ingestion/, agents in agents/, guardrails in guardrails/.

Run (from the repository folder):
       pip install -r app/requirements.txt
       cp app/.env.example app/.env        then paste a free key into app/.env (optional: the scorer path needs none)
       python app/app.py
Test:  python tools/runner.py --url http://127.0.0.1:8000/ask --questions scenarios/questions.jsonl --out answers.jsonl
       python tools/score.py --scorecard SCORECARD.md
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from main import app  # noqa: E402

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", 8000)))
