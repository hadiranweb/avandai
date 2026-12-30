"""
live_breakdown_eval.py — Layer 2: live-LLM evaluation of breakdown_graph.

NOT gating. Calls Claude once per input, runs the same deterministic build and
checks as Layer 1, and writes a JSON + Markdown report. Optionally saves the
response as a recording (--record) so it can be promoted into Layer 1.

Usage (from backend/):
  ANTHROPIC_API_KEY=... python3 scripts/live_breakdown_eval.py \
      --scenario ../sample_project/scenario.md \
      --brief ../sample_project/creative_brief.md \
      --out ../docs/T3_LIVE_EVAL.md [--record ../sample_project/fixtures/llm_recordings_live]
"""

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from core.graphs.extractors import AnthropicExtractor, input_sha, PROMPT_VERSION  # noqa: E402
from core.graphs.breakdown import (  # noqa: E402
    run_breakdown, check_graph, orphan_ref_count,
)

VISUAL_FIELDS = {
    "shot_size", "angle", "lens", "movement", "first_frame_composition", "music_cue",
    "anatomy_proportions", "face_dna", "hair_dna", "default_atmosphere", "spatial_layout",
    "architecture_era", "scale_reference", "hero_elements", "dimensions", "season", "signature_marks",
}


def evaluate(built: dict, errors: list) -> dict:
    nodes = built["nodes"]
    grounding = built["grounding"]
    grounded = {(g["node"], g["field"]) for g in grounding if g["status"] == "grounded"}
    ungrounded = [g for g in grounding if g["status"] != "grounded"]

    visual_total = visual_inferred_or_ambiguous = visual_explicit_grounded = visual_bad = 0
    for n in nodes:
        for field in n["data"]:
            if field not in VISUAL_FIELDS:
                continue
            visual_total += 1
            tag = n["provenance"].get(f"data.{field}")
            if (n["id"], field) in grounded and tag == "explicit":
                visual_explicit_grounded += 1
            elif tag in ("inferred", "ambiguous"):
                visual_inferred_or_ambiguous += 1
            else:
                visual_bad += 1

    tag_counts = {"explicit": 0, "inferred": 0, "ambiguous": 0}
    for n in nodes:
        for tag in n["provenance"].values():
            tag_counts[tag] = tag_counts.get(tag, 0) + 1

    return {
        "nodes": len(nodes),
        "validator_errors": errors,
        "orphan_refs": orphan_ref_count(nodes),
        "provenance_tags": tag_counts,
        "evidence_grounded": sum(1 for g in grounding if g["status"] == "grounded"),
        "evidence_ungrounded": ungrounded,
        "visual_fields_total": visual_total,
        "visual_explicit_grounded": visual_explicit_grounded,
        "visual_inferred_or_ambiguous": visual_inferred_or_ambiguous,
        "visual_unclassified": visual_bad,
        "warnings": built["warnings"],
    }


def to_markdown(meta: dict, metrics: dict) -> str:
    lines = [
        "# T3 Layer 2 — live LLM evaluation (not gating)",
        "",
        f"- run at: {meta['run_at']}",
        f"- model: {meta['model']}",
        f"- prompt: {PROMPT_VERSION}",
        f"- input sha: {meta['input_sha'][:16]}",
        "",
        "| metric | value |",
        "|---|---|",
        f"| nodes | {metrics['nodes']} |",
        f"| validator errors | {len(metrics['validator_errors'])} |",
        f"| orphan refs | {metrics['orphan_refs']} |",
        f"| evidence grounded | {metrics['evidence_grounded']} |",
        f"| evidence ungrounded | {len(metrics['evidence_ungrounded'])} |",
        f"| visual fields (total) | {metrics['visual_fields_total']} |",
        f"| visual explicit & grounded | {metrics['visual_explicit_grounded']} |",
        f"| visual inferred/ambiguous | {metrics['visual_inferred_or_ambiguous']} |",
        f"| visual unclassified | {metrics['visual_unclassified']} |",
        "",
        f"provenance tags: {json.dumps(metrics['provenance_tags'], ensure_ascii=False)}",
    ]
    if metrics["validator_errors"]:
        lines += ["", "## validator errors", ""] + [f"- {e}" for e in metrics["validator_errors"][:50]]
    if metrics["evidence_ungrounded"]:
        lines += ["", "## ungrounded evidence", ""] + [f"- {g}" for g in metrics["evidence_ungrounded"][:50]]
    if metrics["warnings"]:
        lines += ["", "## warnings", ""] + [f"- {w}" for w in metrics["warnings"][:50]]
    return "\n".join(lines) + "\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scenario", required=True)
    ap.add_argument("--brief", required=True)
    ap.add_argument("--out", default=None, help="Markdown report path (default: print JSON only)")
    ap.add_argument("--record", default=None, help="directory to save the live response as a recording")
    args = ap.parse_args()

    scenario = Path(args.scenario).read_text(encoding="utf-8")
    brief = Path(args.brief).read_text(encoding="utf-8")
    ts = datetime.now(timezone.utc).isoformat()

    try:
        extractor = AnthropicExtractor(record_dir=args.record)
    except (ValueError, ImportError) as e:
        print(json.dumps({"status": "error", "error": f"{type(e).__name__}: {e}"}, ensure_ascii=False))
        return 1
    try:
        result = run_breakdown(extractor, scenario, brief, keymap={}, ts=ts)
    except Exception as e:  # noqa: BLE001
        print(json.dumps({"status": "error", "error": f"{type(e).__name__}: {e}"}, ensure_ascii=False))
        return 1

    built = result["built"]
    errors = check_graph(built["nodes"])
    metrics = evaluate(built, errors)
    meta = {"run_at": ts, "model": extractor.model, "input_sha": input_sha(scenario, brief)}

    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(to_markdown(meta, metrics), encoding="utf-8")
    print(json.dumps({"status": "ok", **meta, **{k: v for k, v in metrics.items()
                                                  if k not in ("evidence_ungrounded",)}},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
