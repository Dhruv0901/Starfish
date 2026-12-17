"""Summarise paired snapshot runs without including private queries or results in the shareable file."""
import argparse
import json
from pathlib import Path

from shopping_assistant.retrieval_au_bench import latency, summarise


def summary(report, mode, synthetic):
    method = report["methods"][mode]
    rows = [r for r in method["rows"] if (r["group"] == "synthetic") == synthetic]
    scores = [r["score"] for r in rows]
    timings = {}
    for route in ["all", *sorted({r["route"] for r in rows})]:
        samples = [s for r in rows for s in r["samples"] if route == "all" or r["route"] == route]
        stages = sorted(set().union(*(s.keys() for s in samples)))
        timings[route] = {stage: latency([s[stage] for s in samples if stage in s]) for stage in stages}
    result = {"quality": summarise(scores), "timings_ms": timings, "model_startup_ms": report["model_startup_ms"],
              "first_ms": rows[0]["first_ms"]}
    if not synthetic:
        result["holdout"] = method["quality"]["holdout"]
    return result, rows


def compare(root, before, after, expansion=None):
    public, private = {}, {}
    for snap in ("s0", "s1"):
        old, new = [json.loads((root / f"{snap}-{name}.json").read_text(encoding="utf-8"))
                    for name in (before, after)]
        if (old["snapshot"]["sha256"] != new["snapshot"]["sha256"]
                or any(old[k] != new[k] for k in ("labels_sha256", "passes", "top_n"))):
            raise ValueError("catalogue, labels or parameters differ")
        if snap == "s0":
            public["environment"] = new["environment"]
            public["benchmark"] = {"base": old["commit"], "base_sha256": old["source_sha256"],
                                   "implementation_sha256": new["source_sha256"],
                                   "passes": new["passes"], "top_n": new["top_n"]}
        if any(public["benchmark"][k] != v for k, v in (
                ("base_sha256", old["source_sha256"]), ("implementation_sha256", new["source_sha256"]),
                ("passes", new["passes"]), ("top_n", new["top_n"]))):
            raise ValueError("engines or settings differ between snapshots")
        for synthetic in ([False, True] if snap == "s1" else [False]):
            label = "fresh" if synthetic else snap
            public[label] = {"catalogue_sha256": new["snapshot"]["sha256"], "labels_sha256": new["labels_sha256"],
                             "methods": {}}
            for mode in new["methods"]:
                baseline, left = summary(old, mode, synthetic)
                revised, right = summary(new, mode, synthetic)
                if [r["case"] for r in left] != [r["case"] for r in right]:
                    raise ValueError("paired queries are inconsistent")
                pairs = [(a["score"]["ok"], b["score"]["ok"]) for a, b in zip(left, right, strict=True)]
                change = {"gained": pairs.count((False, True)), "lost": pairs.count((True, False))}
                public[label]["methods"][mode] = {"base": baseline, "revised": revised, "paired": change}
                if mode == "default":
                    private[label] = [dict(case=r["case"], actual=r["public"], score=r["score"],
                                           filters=r["debug"]["filters"], rejected=r["debug"]["rejected"])
                                      for r in right if not r["score"]["ok"]]
    if expansion:
        additional = json.loads((root / f"s2-{expansion}.json").read_text(encoding="utf-8"))
        if additional["source_sha256"] != public["benchmark"]["implementation_sha256"]:
            raise ValueError("S2 must use the same implementation")
        public["s2"] = {"catalogue_sha256": additional["snapshot"]["sha256"],
                        "labels_sha256": additional["labels_sha256"],
                        "methods": {m: summary(additional, m, False)[0] for m in additional["methods"]}}
    return public, private


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before", default="base")
    parser.add_argument("--after", default="revised")
    parser.add_argument("--expansion", help="S2 run label")
    parser.add_argument("--out", type=Path, default=Path(".starfish-local/aggregate.json"))
    args = parser.parse_args()
    folder = Path(".starfish-local")
    report, errors = compare(folder, args.before, args.after, args.expansion)
    for section in ("s0", "s1", "fresh"):
        default = report[section]["methods"]["default"]
        print(section, default["paired"], default["revised"]["quality"])
    (folder / "remaining-errors.json").write_text(json.dumps(errors, indent=2) + "\n", encoding="utf-8")
    args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
