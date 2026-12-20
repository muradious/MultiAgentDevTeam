#!/usr/bin/env python3
"""Aggregate results/results.jsonl into the tables for the report (markdown + CSV).

usage: python summarize.py [results_dir]
"""
import csv
import json
import sys
from collections import defaultdict
from pathlib import Path


def mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else 0.0


def table(rows, headers):
    out = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return "\n".join(out)


def fe_cell(g):
    """Share of runs whose page only calls routes the backend really has (only measured from experiment 2 on)."""
    xs = [r["frontend_ok"] for r in g if r.get("frontend_ok") is not None]
    return f"{100 * mean(xs):.0f}%" if xs else "n/a"


def summarize(rs):
    by_mode = defaultdict(list)
    for r in rs:
        by_mode[r["mode"]].append(r)
    rows = []
    for mode, g in by_mode.items():
        rows.append([
            mode, len(g),
            f"{100 * mean(r['hidden_score'] for r in g):.1f}%",
            f"{100 * mean(r['all_hidden_pass'] for r in g):.0f}%",
            f"{100 * mean(r['builds_and_runs'] for r in g):.0f}%",
            f"{100 * mean(r.get('examples_pass', False) for r in g):.0f}%",
            fe_cell(g),
            f"{mean(r['usage']['calls'] for r in g):.1f}",
            f"{mean(r['usage']['prompt_tokens'] + r['usage']['completion_tokens'] for r in g):.0f}",
            f"{mean(r['rounds'] for r in g):.1f}",
            sum(r.get("rubber_stamp_overrides", 0) for r in g),
            sum(r.get("unsupported_revisions", 0) for r in g),
            sum(bool(r.get("error")) for r in g),
        ])
    return rows


def main():
    d = Path(sys.argv[1] if len(sys.argv) > 1 else "results")
    rs = [json.loads(l) for l in (d / "results.jsonl").read_text().splitlines() if l.strip()]
    head = ["mode", "runs", "mean hidden-test score", "all tests pass", "builds+runs", "example session passes", "page uses only real routes", "mean LLM calls",
            "mean tokens", "mean rounds", "TL rubber-stamps overridden", "TL revisions on a clean report", "crashed runs"]
    md = ["# Results", "", "## By mode (all specs)", "", table(summarize(rs), head)]
    for spec in sorted({r["spec"] for r in rs}):
        sub = [r for r in rs if r["spec"] == spec]
        md += ["", f"## Spec: {spec}", "", table(summarize(sub), head)]
    dec = [r["decomposition"] for r in rs if r.get("decomposition")]
    if dec:
        md += ["", "## TL decomposition quality", "",
               f"- required endpoints present in the TL's contract: {100 * mean(x['endpoint_coverage'] for x in dec):.0f}%",
               f"- plans assigning tasks to db, backend and frontend: {100 * mean(x['owners_covered'] for x in dec):.0f}%",
               f"- mean tasks per plan: {mean(x['n_tasks'] for x in dec):.1f}"]
    fails = defaultdict(int)
    for r in rs:
        for t in r.get("failed_tests", []):
            fails[(r["spec"], t)] += 1
    if fails:
        md += ["", "## Most frequently failed hidden tests", "",
               table([[s, t, n] for (s, t), n in sorted(fails.items(), key=lambda kv: -kv[1])[:10]], ["spec", "test", "failures"])]
    (d / "summary.md").write_text("\n".join(md) + "\n")
    with open(d / "summary.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(head)
        w.writerows(summarize(rs))
    print("\n".join(md))
    print(f"\nwritten: {d / 'summary.md'}, {d / 'summary.csv'}")


if __name__ == "__main__":
    main()
