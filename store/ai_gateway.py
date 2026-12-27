"""The AI provider gateway: one way for the store to talk to any AI company.

Each provider is one entry in PROVIDERS with two functions, first() and next(), which both return
(text, tool_calls [{id, name, args}], usage {input_tokens, output_tokens}, state). `state` belongs to the provider that
made it: a conversation that has started stays with that provider.

* Which provider: DOGEAI_PROVIDER, or whichever of Anthropic and OpenAI has a key. Gemini is only ever used when it's named.
* Fallback: the admin setting `dogeai_fallback_providers`, blank by default, because every provider listed there may
  receive what DogeAI is told. It's used only when the first call of a conversation fails, so no tool ever runs twice.
* Cost: an estimate from list prices (DOGEAI_PRICES). A model without a price is reported as unknown, never as free.
"""
import json
import time
import urllib.error
import urllib.request
from collections import namedtuple

from flask import current_app

from . import settings


class DogeAIError(Exception):
    def __init__(self, message, code="error"):
        super().__init__(message)
        self.code = code


# ---------------- HTTP ----------------
def _headers(name, cfg):
    h = {"content-type": "application/json"}
    if name == "openai":
        h["authorization"] = f"Bearer {cfg['DOGEAI_OPENAI_API_KEY']}"
    elif name == "gemini":
        h["x-goog-api-key"] = cfg["DOGEAI_GEMINI_API_KEY"]
    else:
        h.update({"anthropic-version": "2023-06-01", "x-api-key": cfg["DOGEAI_API_KEY"]})
    return h


def _post(name, payload, model=""):
    """One API call. Tests swap this via app.config['DOGEAI_TRANSPORT']."""
    fake = current_app.config.get("DOGEAI_TRANSPORT")
    if fake:
        return fake(payload)
    cfg = current_app.config
    url = cfg[PROVIDERS[name].url].replace("{model}", model)
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), method="POST", headers=_headers(name, cfg))
    last = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=90) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            last = e
            if e.code in (429, 500, 502, 503, 529) and attempt < 2:
                time.sleep(1.5 * (attempt + 1)); continue
            detail = e.read()[:400].decode("utf-8", "replace")
            current_app.logger.warning("DogeAI provider error %s: %s", e.code, detail)
            hint = ""
            if e.code in (401, 403):
                hint = " Check the API key."
            elif e.code in (400, 404) and "model" in detail.lower():
                hint = " The model name may be wrong; set DOGEAI_OPENAI_MODEL / DOGEAI_MODEL / DOGEAI_GEMINI_MODEL."
            elif e.code == 429:
                hint = " Rate or spending limit reached at the AI provider."
            raise DogeAIError(f"The AI service answered {e.code}.{hint}", "provider") from e
        except (urllib.error.URLError, TimeoutError) as e:
            last = e
            if attempt < 2:
                time.sleep(1.5 * (attempt + 1)); continue
    raise DogeAIError("Couldn't reach the AI service.", "provider") from last


# ---------------- Anthropic (Messages API) ----------------
def _text(content):
    return "".join(b.get("text", "") for b in content if b.get("type") == "text").strip()


def _anth_first(model, system, msgs, tools, max_tokens):
    payload = {"model": model, "max_tokens": max_tokens, "system": system, "messages": msgs}
    if tools:
        payload["tools"] = tools
    return _anth_step(payload)


def _anth_step(payload):
    resp = _post("anthropic", payload)
    content = resp.get("content", [])
    calls = [{"id": b.get("id"), "name": b.get("name"), "args": b.get("input") or {}} for b in content if b.get("type") == "tool_use"]
    if resp.get("stop_reason") != "tool_use":
        calls = []
    return _text(content), calls, resp.get("usage", {}), {"payload": payload, "content": content}


def _anth_next(state, results):
    payload = dict(state["payload"])
    payload["messages"] = payload["messages"] + [
        {"role": "assistant", "content": state["content"]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": cid, "content": out} for cid, out in results]}]
    return _anth_step(payload)


# ---------------- OpenAI (Responses API) ----------------
def _oai_tools(tools):
    return [{"type": "function", "name": t["name"], "description": t["description"], "parameters": t["input_schema"]} for t in tools]


def _oai_parse(resp):
    text, calls = [], []
    for item in resp.get("output", []):
        if item.get("type") == "message":
            text += [c.get("text", "") for c in item.get("content", []) if c.get("type") in ("output_text", "text")]
        elif item.get("type") == "function_call":
            try:
                args = json.loads(item.get("arguments") or "{}")
            except ValueError:
                args = {}
            calls.append({"id": item.get("call_id"), "name": item.get("name"), "args": args})
    u = resp.get("usage", {})
    return "".join(text).strip(), calls, {"input_tokens": u.get("input_tokens", 0), "output_tokens": u.get("output_tokens", 0)}


def _oai_first(model, system, msgs, tools, max_tokens):
    payload = {"model": model, "instructions": system, "max_output_tokens": max_tokens,
               "input": [{"role": m["role"], "content": m["content"]} for m in msgs]}
    if tools:
        payload["tools"] = _oai_tools(tools)
    resp = _post("openai", payload)
    text, calls, usage = _oai_parse(resp)
    return text, calls, usage, {"payload": payload, "id": resp.get("id")}


def _oai_next(state, results):
    # Continue the same response chain; OpenAI keeps the earlier turns (including any reasoning).
    payload = {k: v for k, v in state["payload"].items() if k != "input"}
    payload["previous_response_id"] = state["id"]
    payload["input"] = [{"type": "function_call_output", "call_id": cid, "output": out} for cid, out in results]
    resp = _post("openai", payload)
    text, calls, usage = _oai_parse(resp)
    return text, calls, usage, {"payload": state["payload"], "id": resp.get("id")}


# ---------------- Google Gemini (generateContent, which keeps nothing between calls) ----------------
_GEM_SCHEMA = ("type", "description", "enum", "required", "minimum", "maximum")


def _gem_schema(s):
    """Gemini reads a subset of JSON Schema, so only the parts it documents are sent."""
    out = {k: s[k] for k in _GEM_SCHEMA if k in s}
    if s.get("properties"):
        out["properties"] = {k: _gem_schema(v) for k, v in s["properties"].items()}
    if s.get("items"):
        out["items"] = _gem_schema(s["items"])
    return out


def _gem_tools(tools):
    decl = []
    for t in tools:
        d = {"name": t["name"], "description": t["description"]}
        if t["input_schema"].get("properties"):         # a tool without inputs leaves the schema out
            d["parameters"] = _gem_schema(t["input_schema"])
        decl.append(d)
    return [{"functionDeclarations": decl}]


def _gem_first(model, system, msgs, tools, max_tokens):
    payload = {"systemInstruction": {"parts": [{"text": system}]}, "generationConfig": {"maxOutputTokens": max_tokens},
               "contents": [{"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["content"]}]} for m in msgs]}
    if tools:
        payload["tools"] = _gem_tools(tools)
    return _gem_step(model, payload)


def _gem_step(model, payload):
    resp = _post("gemini", payload, model)
    content = ((resp.get("candidates") or [{}])[0].get("content")) or {}
    parts = content.get("parts") or []
    if not parts:
        raise DogeAIError("The AI service didn't give an answer to that. Try asking another way.", "declined")
    calls = [{"id": p["functionCall"].get("id") or f"call-{i}", "name": p["functionCall"].get("name"), "args": p["functionCall"].get("args") or {}}
             for i, p in enumerate(parts) if p.get("functionCall")]
    text = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
    u = resp.get("usageMetadata") or {}
    usage = {"input_tokens": u.get("promptTokenCount", 0), "output_tokens": (u.get("candidatesTokenCount") or 0) + (u.get("thoughtsTokenCount") or 0)}
    return text, calls, usage, {"model": model, "payload": payload, "content": content}


def _gem_next(state, results):
    # The model's turn goes back exactly as it came: Gemini refuses tool results if its signed parts were changed.
    asked = [p["functionCall"] for p in state["content"]["parts"] if p.get("functionCall")]
    parts = []
    for fc, (_, out) in zip(asked, results):
        r = {"name": fc.get("name"), "response": {"result": out}}
        if fc.get("id"):
            r["id"] = fc["id"]
        parts.append({"functionResponse": r})
    payload = dict(state["payload"])
    payload["contents"] = payload["contents"] + [{**state["content"], "role": "model"}, {"role": "user", "parts": parts}]
    return _gem_step(state["model"], payload)


# ---------------- registry ----------------
# exec_tokens / guide_tokens: the most one answer may use. Models that think first spend part of it on thinking.
Provider = namedtuple("Provider", "label key url model fast_model first next exec_tokens guide_tokens")
PROVIDERS = {
    "anthropic": Provider("Anthropic", "DOGEAI_API_KEY", "DOGEAI_API_URL", "DOGEAI_MODEL", "DOGEAI_FAST_MODEL", _anth_first, _anth_next, 1500, 300),
    "openai": Provider("OpenAI", "DOGEAI_OPENAI_API_KEY", "DOGEAI_OPENAI_API_URL", "DOGEAI_OPENAI_MODEL", "DOGEAI_OPENAI_FAST_MODEL", _oai_first, _oai_next, 4000, 1200),
    "gemini": Provider("Google Gemini", "DOGEAI_GEMINI_API_KEY", "DOGEAI_GEMINI_API_URL", "DOGEAI_GEMINI_MODEL", "DOGEAI_GEMINI_FAST_MODEL", _gem_first, _gem_next, 4000, 1200),
}


def provider():
    """The main provider: the one DOGEAI_PROVIDER names; if blank, whichever key is set (Anthropic first, never Gemini)."""
    p = (current_app.config.get("DOGEAI_PROVIDER") or "").strip().lower()
    if p in PROVIDERS:
        return p
    return "openai" if not has_key("anthropic") and has_key("openai") else "anthropic"


def has_key(name=None):
    return bool(current_app.config.get(PROVIDERS[name or provider()].key))


def models(mode, name=None):
    p = PROVIDERS[name or provider()]
    return current_app.config[p.model if mode == "executive" else p.fast_model]


def fallbacks():
    """Providers the CEO allowed as stand-ins, in order. Unknown names and ones without a key are left out."""
    names = [n.strip().lower() for n in settings.get("dogeai_fallback_providers").split(",")]
    return [n for n in dict.fromkeys(names) if n in PROVIDERS and n != provider() and has_key(n)]


def ready():
    return has_key() or bool(current_app.config.get("DOGEAI_TRANSPORT")) or bool(fallbacks())


def start(mode, system, msgs, tools=None, on_failure=None):
    """The first call of a conversation, with the main provider or, if it's down, the next one allowed.
    Returns (provider, model, (text, calls, usage, state)). on_failure(provider, model, error) hears about each failure."""
    main = provider()
    names = ([main] if has_key(main) or current_app.config.get("DOGEAI_TRANSPORT") else []) + fallbacks()
    for i, name in enumerate(names or [main]):
        p, model = PROVIDERS[name], models(mode, name)
        try:
            return name, model, p.first(model, system, msgs, tools, p.exec_tokens if mode == "executive" else p.guide_tokens)
        except DogeAIError as e:
            if on_failure:
                on_failure(name, model, e)
            if e.code != "provider" or i + 1 >= len(names):
                raise
            current_app.logger.warning("DogeAI: %s failed (%s); trying %s", name, e, names[i + 1])


def proceed(name, state, results):
    """The next step of a conversation, with the provider that started it."""
    return PROVIDERS[name].next(state, results)


# ---------------- cost ----------------
def cost_microusd(model, usage):
    """Estimated cost at list prices in millionths of a US dollar, or None if the model's price isn't known."""
    price = current_app.config["DOGEAI_PRICES"].get(model)
    if not price:
        return None
    return round(int(usage.get("input_tokens", 0) or 0) * price[0] + int(usage.get("output_tokens", 0) or 0) * price[1])
