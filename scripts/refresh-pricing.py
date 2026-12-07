#!/usr/bin/env python3
"""Refresh models.dev fallbacks, then apply audited official-provider prices."""

from __future__ import annotations

import argparse
import datetime as dt
import importlib.util
import json
import pathlib
import urllib.request

_PROVENANCE_PATH = pathlib.Path(__file__).resolve().parents[1] / "dashboard" / "pricing_provenance.py"
_PROVENANCE_SPEC = importlib.util.spec_from_file_location(
    "hermes_session_usage_pricing_provenance", _PROVENANCE_PATH
)
assert _PROVENANCE_SPEC and _PROVENANCE_SPEC.loader
_PROVENANCE = importlib.util.module_from_spec(_PROVENANCE_SPEC)
_PROVENANCE_SPEC.loader.exec_module(_PROVENANCE)

SOURCE_URL = "https://models.dev/api.json"
OFFICIAL_PRICING_PATH = pathlib.Path("HermesSessionMetrics.Web/data/official-provider-pricing.json")
# First match wins when the same model is offered by multiple direct providers.
DIRECT_PROVIDERS = (
    "openai",
    "xai",
    "deepseek",
    "anthropic",
    "google",
    "mistral",
    "minimax",
    "zhipuai",
    "moonshotai",
    "alibaba",
)


def fetch(url: str) -> dict:
    request = urllib.request.Request(url, headers={"User-Agent": "hermes-session-usage-pricing/1.0"})
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.load(response)


def _validate_official(official: dict) -> None:
    sources = official.get("sources", [])
    source_ids = [source.get("id") for source in sources]
    if any(
        not isinstance(source_id, str) or _PROVENANCE.is_untrimmed_source_id(source_id)
        for source_id in source_ids
    ):
        raise ValueError("Official pricing sources must have trimmed non-empty string IDs")
    normalized_source_ids = [source_id.casefold() for source_id in source_ids]
    if len(normalized_source_ids) != len(set(normalized_source_ids)):
        raise ValueError("Official pricing sources must have unique IDs case-insensitively")
    if "models-dev" in normalized_source_ids:
        raise ValueError("Official pricing sources cannot use the reserved models-dev ID")

    known_sources = set(normalized_source_ids)
    model_ids: set[str] = set()
    required_rates = (
        "inputPerMillion",
        "cacheReadPerMillion",
        "cacheWritePerMillion",
        "outputPerMillion",
    )
    for entry in official.get("models", []):
        raw_model_id = entry.get("model")
        if not isinstance(raw_model_id, str) or not raw_model_id.strip():
            raise ValueError("Official pricing model IDs must be non-empty strings")
        model_id = raw_model_id.casefold()
        if model_id in model_ids:
            raise ValueError("Official pricing model IDs must be unique case-insensitively")
        model_ids.add(model_id)
        if not isinstance(entry.get("provider"), str) or not entry["provider"].strip() or \
           not isinstance(entry.get("basis"), str) or not entry["basis"].strip():
            raise ValueError(f"Official pricing entry {model_id} lacks provider or basis")
        raw_references = entry.get("sourceIds")
        if not isinstance(raw_references, list) or any(
            not isinstance(source_id, str) or _PROVENANCE.is_untrimmed_source_id(source_id)
            for source_id in raw_references
        ):
            raise ValueError(f"Official pricing entry {model_id} has invalid source IDs")
        referenced_sources = {source_id.casefold() for source_id in raw_references}
        if not referenced_sources or not referenced_sources.issubset(known_sources):
            raise ValueError(f"Official pricing entry {model_id} has invalid source IDs")
        if any(not isinstance(entry.get(rate), (int, float)) or entry[rate] < 0 for rate in required_rates):
            raise ValueError(f"Official pricing entry {model_id} has invalid rates")


def create_snapshot(
    catalog: dict,
    source_url: str,
    official: dict | None = None,
    retrieved_at: str | None = None,
) -> dict:
    selected: dict[str, dict] = {}
    for provider_id in DIRECT_PROVIDERS:
        provider = catalog.get(provider_id, {})
        for model_id, model in provider.get("models", {}).items():
            cost = model.get("cost") or {}
            input_rate = cost.get("input")
            output_rate = cost.get("output")
            if input_rate is None or output_rate is None or (input_rate == 0 and output_rate == 0):
                continue
            selected.setdefault(model_id.casefold(), {
                "model": model_id,
                "provider": provider_id,
                "inputPerMillion": input_rate,
                "cacheReadPerMillion": cost.get("cache_read", input_rate),
                "cacheWritePerMillion": cost.get("cache_write", input_rate),
                "outputPerMillion": output_rate,
                "sourceIds": ["models-dev"],
                "basis": "Direct API rates from the models.dev fallback catalog",
            })

    timestamp = retrieved_at or dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    official = official or {"sources": [], "models": []}
    if official.get("sources") or official.get("models"):
        _validate_official(official)
    for entry in official.get("models", []):
        selected[entry["model"].casefold()] = entry

    sources = [
        {**source, "retrievedAt": official.get("retrievedAt", timestamp)}
        for source in official.get("sources", [])
    ]
    sources.append({
        "id": "models-dev",
        "name": "models.dev fallback",
        "url": source_url,
        "retrievedAt": timestamp,
        "basis": "used only for models without an official-provider override",
    })

    return {
        "schemaVersion": 2,
        "source": {
            "id": "merged-snapshot",
            "name": "Official provider pricing with models.dev fallback",
            "url": "data/api-pricing.json",
            "retrievedAt": timestamp,
            "basis": "Compatibility summary; inspect sources and each model's sourceIds for provenance",
        },
        "sources": sources,
        "models": sorted(selected.values(), key=lambda item: item["model"].casefold()),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", default=SOURCE_URL)
    parser.add_argument("--official", default=str(OFFICIAL_PRICING_PATH))
    parser.add_argument("--output", default="HermesSessionMetrics.Web/data/api-pricing.json")
    args = parser.parse_args()

    official = json.loads(pathlib.Path(args.official).read_text(encoding="utf-8"))
    snapshot = create_snapshot(fetch(args.source), args.source, official)
    output = pathlib.Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(snapshot, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Wrote {len(snapshot['models'])} model prices to {output}")


if __name__ == "__main__":
    main()
