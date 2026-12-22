"""Turns results/*.json from scripts/e2e.sh into a Markdown table.  python scripts/summary.py START PEAK END"""
import json
import sys
from pathlib import Path

results = Path(__file__).resolve().parent.parent / "results"
rows = [("spike-climb", "Traffic jump, pods being added"), ("spike-scaled", "Same traffic, after scaling"),
        ("rollout", "New version rolled out"), ("bad-release", "Broken release, rolled back"),
        ("node-drain", "Node emptied for maintenance")]
print("| Scenario | Requests | Failed | p50 | p95 | Answered by |\n|---|---|---|---|---|---|")
for name, title in rows:
    r = json.loads((results / f"{name}.json").read_text())
    failed = round(r["requests"] * r["failed_share"])
    ms = r["latency_ms"]
    versions = ", ".join(f"{v}: {n:.0f}" for v, n in sorted(r["versions"].items()))
    print(f"| {title} | {r['requests']} | {failed} | {ms['med']:.0f} ms | {ms['p(95)']:.0f} ms | {versions} |")
start, peak, end = sys.argv[1:4]
print(f"\nPods: {start} at the start, {peak} at the peak, {end} after the traffic stopped. "
      f"{(results / 'scale-up.txt').read_text().strip()}.")
