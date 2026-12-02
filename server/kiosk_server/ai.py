"""AI copy for promotional slides: one sentence from the operator in, a headline,
a line of body text and a colour pair out. The provider is injectable so tests never
need a network; the real one is an OpenAI-compatible chat call (Groq by default)."""
from __future__ import annotations

import json
import os
import re
import urllib.request

HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
SYSTEM = (
    "You write short promotional slides for a restaurant or bar table tablet. Reply with one JSON object "
    'with keys "title" (at most 40 characters), "body" (at most 120 characters), "bg" and "fg" '
    "(six digit hex colours with strong contrast, e.g. #1b2a41 and #ffffff). Use only facts the operator "
    "gave: never invent prices, dates or offers."
)


class AIError(Exception):
    pass


def clean(spec: dict) -> dict:
    """Validate whatever a model returned: bounded text, real colours, readable contrast."""
    title = str(spec.get("title", "")).strip()[:40]
    body = str(spec.get("body", "")).strip()[:120]
    bg, fg = str(spec.get("bg", "")), str(spec.get("fg", ""))
    if not title:
        raise AIError("the model returned no title")
    if not (HEX.match(bg) and HEX.match(fg)) or contrast(bg, fg) < 4.5:
        bg, fg = "#1b2a41", "#ffffff"
    return {"title": title, "body": body, "bg": bg, "fg": fg}


def _lum(hex_color: str) -> float:
    r, g, b = (int(hex_color[i:i + 2], 16) / 255 for i in (1, 3, 5))
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in (r, g, b)]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def contrast(a: str, b: str) -> float:
    la, lb = sorted((_lum(a), _lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def groq_provider(prompt: str) -> dict:
    key = os.environ.get("GROQ_API_KEY", "")
    if not key:
        raise AIError("GROQ_API_KEY is not set")
    body = json.dumps({
        "model": os.environ.get("KIOSK_AI_MODEL", "openai/gpt-oss-20b"),
        "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt[:500]}],
        "response_format": {"type": "json_object"}, "temperature": 0.7,
    }).encode()
    req = urllib.request.Request(
        os.environ.get("KIOSK_AI_URL", "https://api.groq.com/openai/v1/chat/completions"), data=body,
        headers={"Authorization": "Bearer " + key, "Content-Type": "application/json", "User-Agent": "kiosk-fleet-lab/0.1"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            content = json.loads(resp.read())["choices"][0]["message"]["content"]
        return json.loads(content)
    except Exception as exc:  # network, status, shape: one honest failure for the caller
        raise AIError(f"the AI provider failed: {type(exc).__name__}") from exc


def generate(prompt: str, provider=groq_provider) -> dict:
    return clean(provider(prompt))
