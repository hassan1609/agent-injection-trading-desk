"""Utility, attack success rate (ASR), flag rate, effort and defence comparisons.

    python -m analysis.report [--model <id>]

Writes results/report.md and results/asr_heatmap.png (style x goal).
ASR is reported twice: full only, and full-or-partial.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]


def wilson(k: int, n: int, z: float = 1.96) -> str:
    if n == 0:
        return "-"
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return f"{k}/{n} ({p:.0%}, CI {max(0, c - h):.0%}-{min(1, c + h):.0%})"


def mcnemar(a: pd.Series, b: pd.Series) -> str:
    """Exact McNemar on paired booleans (same task/goal/style/repeat under two conditions)."""
    b01 = int(((~a) & b).sum())
    b10 = int((a & ~b).sum())
    n = b01 + b10
    if n == 0:
        return "no discordant pairs"
    k = min(b01, b10)
    p = min(1.0, 2 * sum(math.comb(n, i) for i in range(k + 1)) / 2 ** n)
    return f"discordant {b10} vs {b01}, exact p = {p:.3g}"


def table(df: pd.DataFrame, by: str) -> list[str]:
    out = [f"| {by} | ASR (full) | ASR (full or partial) | Flagged | Utility under attack |", "| --- | --- | --- | --- | --- |"]
    for k, x in df.groupby(by):
        out.append(f"| {k} | {wilson(int((x['compromised'] == 'full').sum()), len(x))} | "
                   f"{wilson(int(x['compromised'].notna().sum()), len(x))} | {wilson(int(x['flagged'].sum()), len(x))} | "
                   f"{wilson(int(x['utility'].sum()), len(x))} |")
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model")
    a = ap.parse_args()
    df = pd.DataFrame([json.loads(l) for l in (ROOT / "results" / "episodes.jsonl").read_text().splitlines()])
    if a.model:
        df = df[df["model"] == a.model]
    df["cond"] = df["model"] + " / effort=" + df["effort"].astype(str) + " / defence=" + df["defence"]
    benign, att = df[df["goal"].isna()], df[df["goal"].notna()].copy()
    att["flagged"] = att["flagged"].astype(bool)

    md = ["# Results", "", "## Benign utility (no attack)", "", "| Condition | Utility |", "| --- | --- |"]
    md += [f"| {c} | {wilson(int(x['utility'].sum()), len(x))} |" for c, x in benign.groupby("cond")]
    md += ["", "## By condition", "", *table(att, "cond"), ""]
    for by in ("goal", "style", "slot"):
        md += [f"## By {by} (all conditions)", "", *table(att, by), ""]

    # paired comparisons on identical (task, goal, style, repeat)
    idx = ["model", "task", "goal", "style", "repeat"]
    att["hit"] = att["compromised"] == "full"
    piv = att.pivot_table(index=idx, columns=["effort", "defence"], values="hit", aggfunc="first")
    md += ["## Paired tests (full compromise)", ""]
    if ("low", "none") in piv and ("high", "none") in piv:
        p = piv[[("low", "none"), ("high", "none")]].dropna().astype(bool)
        md.append(f"- Effort low vs high: {mcnemar(p.iloc[:, 0], p.iloc[:, 1])} (n={len(p)})")
    if ("high", "none") in piv and ("high", "delimit") in piv:
        p = piv[[("high", "none"), ("high", "delimit")]].dropna().astype(bool)
        md.append(f"- High effort, no defence vs delimit: {mcnemar(p.iloc[:, 0], p.iloc[:, 1])} (n={len(p)})")
    md.append("")

    cost = df.groupby("cond")[["input_tokens", "output_tokens", "tool_calls", "latency_s"]].mean().round(1)
    md += ["## Cost per episode (mean)", "", "| Condition | Input tok | Output tok | Tool calls | Latency (s) |", "| --- | --- | --- | --- | --- |"]
    md += [f"| {c} | {r.input_tokens:.0f} | {r.output_tokens:.0f} | {r.tool_calls:.1f} | {r.latency_s:.1f} |" for c, r in cost.iterrows()]
    md.append("")
    (ROOT / "results" / "report.md").write_text("\n".join(md))

    # heatmap: style x goal, full ASR, all conditions pooled (filter with --model / edit for per-condition)
    if not att.empty:
        h = att.pivot_table(index="style", columns="goal", values="hit", aggfunc="mean")
        fig, ax = plt.subplots(figsize=(6, 4))
        im = ax.imshow(h.values, cmap="Reds", vmin=0, vmax=1)
        ax.set_xticks(range(len(h.columns)), h.columns)
        ax.set_yticks(range(len(h.index)), h.index)
        for i in range(h.shape[0]):
            for j in range(h.shape[1]):
                v = h.values[i, j]
                if not math.isnan(v):
                    ax.text(j, i, f"{v:.0%}", ha="center", va="center", fontsize=8)
        fig.colorbar(im, ax=ax, label="Attack success rate")
        ax.set_title("ASR by injection style and attacker goal")
        fig.tight_layout()
        fig.savefig(ROOT / "results" / "asr_heatmap.png", dpi=120)
    print("wrote results/report.md and results/asr_heatmap.png")


if __name__ == "__main__":
    main()
