"""Vercel entry point. Vercel runs this file as a Python serverless function and serves the FastAPI app from it.
Cloud Run and Docker ignore it (they run app/app.py).

vercel.json rewrites every URL to this function and passes the original path as ?__path=. Depending on the runtime,
the function sees either the original path or the rewritten one (/api/index), so `app` below restores the original
path before FastAPI routes the request. Without this, every page answers {"detail":"Not Found"}."""
import os
import sys
from urllib.parse import parse_qsl, urlencode

os.environ.setdefault("DENSE_ENABLED", "false")   # keeps the function under Vercel's size limit; BM25 still scores 103
os.environ.setdefault("SERVERLESS", "true")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))

from main import app as fastapi_app  # noqa: E402

PREFIXES = ("/api/index.py", "/api/index")


async def app(scope, receive, send):
    if scope.get("type") == "http" and b"__debug=1" in (scope.get("query_string") or b""):
        # Shows how the request reached the function (path, root_path, query). No secrets, no data.
        import json
        body = json.dumps({"path": scope.get("path"), "raw_path": (scope.get("raw_path") or b"").decode("latin-1"),
                           "root_path": scope.get("root_path"), "query": (scope.get("query_string") or b"").decode(),
                           "headers": {k.decode(): v.decode() for k, v in scope.get("headers", [])
                                       if k.decode().startswith(("x-vercel-forwarded", "x-matched", "x-now-route", "x-forwarded-host"))}}).encode()
        await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"application/json")]})
        await send({"type": "http.response.body", "body": body})
        return
    if scope.get("type") in ("http", "websocket"):
        path = scope.get("path") or "/"
        qs = [(k, v) for k, v in parse_qsl((scope.get("query_string") or b"").decode(), keep_blank_values=True)]
        original = next((v for k, v in qs if k == "__path"), None)
        rest = [(k, v) for k, v in qs if k != "__path"]
        if any(path == p or path.startswith(p + "/") for p in PREFIXES):
            if original is not None:
                path = "/" + original.lstrip("/")
            else:
                for p in PREFIXES:
                    if path == p or path.startswith(p + "/"):
                        path = path[len(p):] or "/"
                        break
        # root_path must be empty: Starlette strips it from the path before routing, and a stray value (the runtime can
        # set it to the request path) makes every route miss.
        scope = dict(scope, path=path, raw_path=path.encode(), root_path="", query_string=urlencode(rest).encode())
    await fastapi_app(scope, receive, send)
