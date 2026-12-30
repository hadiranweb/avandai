"""
extractors.py — Where the breakdown's structured extraction comes from.

Two implementations behind one interface: extract(scenario_text, brief_text) -> dict

- RecordedExtractor: CI path. Reads recorded responses from a directory.
  Each recording stores the input_sha it answers; a missing recording raises
  RecordingMissing (never a silent fallback).
- AnthropicExtractor: live path. Calls Claude with assets/prompts/breakdown_extract.md.
  Optionally writes a recording so the response can be replayed in CI.
"""

import hashlib
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2]
PROMPT_FILE = BACKEND / "assets" / "prompts" / "breakdown_extract.md"

# Bump when the prompt or the output contract changes; recordings then go stale
# on purpose.
PROMPT_VERSION = "breakdown-extract@1"
DEFAULT_MODEL = "claude-sonnet-4-20250514"


class RecordingMissing(LookupError):
    pass


def input_sha(scenario_text: str, brief_text: str) -> str:
    h = hashlib.sha256()
    h.update(PROMPT_VERSION.encode("utf-8"))
    h.update(b"\x00")
    h.update(scenario_text.encode("utf-8"))
    h.update(b"\x00")
    h.update(brief_text.encode("utf-8"))
    return h.hexdigest()


class RecordedExtractor:
    """Replays recorded LLM responses. Deterministic; no network."""

    def __init__(self, recordings_dir):
        self.dir = Path(recordings_dir)
        self._by_sha: dict = {}
        for path in sorted(self.dir.glob("*.json")):
            doc = json.loads(path.read_text(encoding="utf-8"))
            if doc.get("prompt_version") != PROMPT_VERSION:
                continue  # stale recording: ignored, will surface as RecordingMissing
            self._by_sha[doc["input_sha"]] = doc["response"]

    def extract(self, scenario_text: str, brief_text: str) -> dict:
        sha = input_sha(scenario_text, brief_text)
        if sha not in self._by_sha:
            raise RecordingMissing(
                f"no recording for input {sha[:12]} (prompt {PROMPT_VERSION}) in {self.dir}")
        return json.loads(json.dumps(self._by_sha[sha]))  # defensive copy


def _parse_json_object(text: str) -> dict:
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise ValueError("model response contains no JSON object")
    return json.loads(text[start:end + 1])


class AnthropicExtractor:
    """Live extraction through the Anthropic API."""

    def __init__(self, api_key: str = None, model: str = None,
                 record_dir=None, max_tokens: int = 8000):
        import anthropic
        self.api_key = api_key or os.environ.get("ANTHROPIC_API_KEY")
        if not self.api_key:
            raise ValueError("ANTHROPIC_API_KEY not set")
        self.model = model or os.environ.get("AVANDAI_BREAKDOWN_MODEL", DEFAULT_MODEL)
        self.client = anthropic.Anthropic(api_key=self.api_key)
        self.record_dir = Path(record_dir) if record_dir else None
        self.max_tokens = max_tokens

    def extract(self, scenario_text: str, brief_text: str) -> dict:
        system = PROMPT_FILE.read_text(encoding="utf-8")
        user = (f"## scenario.md\n{scenario_text}\n\n"
                f"## creative_brief.md\n{brief_text}\n")
        resp = self.client.messages.create(
            model=self.model, max_tokens=self.max_tokens, system=system,
            messages=[{"role": "user", "content": user}])
        text = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")
        response = _parse_json_object(text)

        if self.record_dir:
            self.record_dir.mkdir(parents=True, exist_ok=True)
            doc = {
                "input_sha": input_sha(scenario_text, brief_text),
                "prompt_version": PROMPT_VERSION,
                "model": self.model,
                "recorded_at": datetime.now(timezone.utc).isoformat(),
                "response": response,
            }
            name = f"live_{doc['input_sha'][:12]}.json"
            (self.record_dir / name).write_text(
                json.dumps(doc, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                encoding="utf-8")
        return response
