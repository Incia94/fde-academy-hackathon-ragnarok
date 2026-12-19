"""Provider-independent LLM gateway over OpenAI-compatible free tiers (Groq, OpenRouter ':free', Gemini's OpenAI
endpoint, local Ollama). Models are configured in LLM_CHAIN; the gateway never adds a paid provider on its own.
Primary, then fallbacks, each with a timeout and one retry on rate limits. Responses are cached by prompt hash."""
import hashlib
import json
import os
import time

import config

_CACHE = {}
_STATS = {"calls": 0, "fallbacks": 0, "failures": 0, "cache_hits": 0, "last_provider": None}
_COOLDOWN = {}  # model -> time until which it is skipped after a 429


def stats():
    return dict(_STATS)


def _killed():
    try:
        from services import killswitch
        return killswitch.blocked("llm")
    except Exception:
        return False


def available():
    if not config.LLM_ENABLED or _killed():
        return False
    for base, model, key_env in config.LLM_CHAIN:
        if key_env == "NONE" or os.environ.get(key_env):
            return True
    return False


def complete(system, user, max_tokens=500, temperature=0.0, json_mode=False):
    """Returns (text, meta) or (None, meta) when no provider answers. Never raises."""
    if not config.LLM_ENABLED or _killed():
        return None, {"provider": None, "reason": "disabled"}
    key = hashlib.sha256(json.dumps([system, user, max_tokens, json_mode]).encode()).hexdigest()
    if key in _CACHE:
        _STATS["cache_hits"] += 1
        return _CACHE[key], {"provider": "cache"}
    from openai import OpenAI
    errors, first = [], True
    for base, model, key_env in config.LLM_CHAIN:
        api_key = os.environ.get(key_env, "") if key_env != "NONE" else "none"
        if not api_key:
            errors.append(f"{model}: no key")
            continue
        if _COOLDOWN.get(model, 0) > time.time():
            errors.append(f"{model}: cooling down after rate limit")
            continue
        if not first:
            _STATS["fallbacks"] += 1
        first = False
        for attempt in range(2):
            try:
                client = OpenAI(base_url=base, api_key=api_key, timeout=config.LLM_TIMEOUT, max_retries=0)
                kwargs = dict(model=model, max_tokens=max_tokens, temperature=temperature,
                              messages=[{"role": "system", "content": system}, {"role": "user", "content": user}])
                if json_mode:
                    kwargs["response_format"] = {"type": "json_object"}
                t0 = time.time()
                out = client.chat.completions.create(**kwargs)
                text = out.choices[0].message.content or ""
                _STATS["calls"] += 1
                _STATS["last_provider"] = model
                usage = getattr(out, "usage", None)
                meta = {"provider": model, "latency_ms": int((time.time() - t0) * 1000),
                        "tokens": getattr(usage, "total_tokens", None) if usage else None, "fallback_errors": errors}
                _CACHE[key] = text
                return text, meta
            except Exception as e:
                name = type(e).__name__
                if "RateLimit" in name or "429" in str(e):
                    _COOLDOWN[model] = time.time() + 60
                    errors.append(f"{model}: rate limited")
                    break
                if attempt == 0 and ("Timeout" in name or "Connection" in name):
                    continue
                errors.append(f"{model}: {name}")
                break
    _STATS["failures"] += 1
    return None, {"provider": None, "fallback_errors": errors}


def complete_json(system, user, max_tokens=400):
    text, meta = complete(system, user, max_tokens=max_tokens, json_mode=True)
    if not text:
        return None, meta
    try:
        s = text[text.find("{"): text.rfind("}") + 1]
        return json.loads(s), meta
    except Exception:
        return None, meta
