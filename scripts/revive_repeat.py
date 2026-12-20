#!/usr/bin/env python3
"""Repeated-run analysis for revive: is a prompt change larger than run-to-run noise? Standard library only.

Reads revive-1.0 reports laid out as RUNS/<condition>/<id>.r<k>.revive.json and the source texts in
EXAMPLES/<id>.txt. For each example, condition and basis (all additions selected / none selected) it
reports mean, sample standard deviation and range of: sentence-length CV, share of sentences of 15 or
fewer non-space characters, translationese per 1,000 characters, core items missing or changed,
numbers kept, length ratio and speech-level agreement with the source. Two conditions are compared
with an exact two-sided permutation test on the difference of means.

The signals are heuristic writing-style counts, not AI-authorship probabilities or a quality proof.

Usage:
  python scripts/revive_repeat.py --runs RUNS --conditions before current --out reports/revive
"""
from __future__ import annotations

import argparse
import itertools
import json
import re
import statistics
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from clearwrite.revive import GENRES  # noqa: E402
from clearwrite.rhythm import sentences, signals  # noqa: E402

GENRE_OF = {"blog_garden": "blog", "essay_walk": "essay", "fiction_bus": "fiction"}
METRICS = ("sentence_len_cv", "short_share", "translationese", "core_missing", "core_changed",
           "numbers_kept", "length_ratio", "speech_level_match")
LABELS = {"sentence_len_cv": "문장 길이 CV", "short_share": "15자 이하 비율", "translationese": "번역투/1000자",
          "core_missing": "핵심 빠짐(개)", "core_changed": "핵심 바뀜(개)", "numbers_kept": "숫자 보존 비율",
          "length_ratio": "분량 배율", "speech_level_match": "말높이 일치 비율"}
# Known run folders: short name and the prompt they were generated with.
CONDITION_NAMES = {
    "before": ("보강 전", "리듬 규칙 넣기 전 지시(커밋 2fdb3bf)"),
    "current": ("현재", "리듬 규칙 + 긴 필자 논평 허용(커밋 667f1a5)"),
    "prev667": ("직전", "리듬 규칙 + 긴 필자 논평 허용(커밋 667f1a5)"),
    "body": ("본문 긴 문장", "직전 + 본문에도 긴 문장·짧은 문장 섞기(BODY_RHYTHM_RULE)"),
}
DISCLAIMER = ("휴리스틱 표현 지표입니다. AI 작성 확률, 사람다움 점수, 품질 증명이 아닙니다. "
              "목표 범위는 사람 글 9편에서 잰 참고값이며 미검증 초기값입니다. 순열 검정은 실행 횟수가 적어 검정력이 낮습니다.")


def speech_level(sentence: str) -> str:
    core = re.sub(r"[^가-힣]", "", sentence)
    if re.search(r"(?:니다|니까)$", core):
        return "hamnida"
    if core.endswith("요"):
        return "haeyo"
    return "plain"


def dominant_level(text: str) -> str:
    levels = [speech_level(s) for s in sentences(text) if re.search(r"[가-힣]", s)]
    return max(set(levels), key=levels.count) if levels else "plain"


def level_match(text: str, level: str) -> float:
    levels = [speech_level(s) for s in sentences(text) if re.search(r"[가-힣]", s)]
    return round(sum(x == level for x in levels) / len(levels), 3) if levels else 0.0


def measure(text: str, source_len: int, level: str) -> dict[str, float]:
    sig = signals(text)
    return {"sentence_len_cv": sig["sentence_len_cv"], "short_share": sig["short_share"],
            "translationese": sig["per_1000_chars"]["translationese"],
            "length_ratio": round(sig["chars_no_space"] / source_len, 3) if source_len else 0.0,
            "speech_level_match": level_match(text, level)}


def run_rows(report: dict[str, Any], source: str) -> dict[str, dict[str, float]]:
    level = dominant_level(source)
    source_len = signals(source)["chars_no_space"]
    items = report["core_check"]["items"]
    numbers = [i for i in items if i["type"] == "number"]
    shared = {"core_missing": sum(i["verdict"] == "missing" for i in items),
              "core_changed": sum(i["verdict"] == "changed" for i in items),
              "numbers_kept": round(sum(i["verdict"] == "kept" for i in numbers) / len(numbers), 3) if numbers else 1.0}
    out = {}
    for basis, key in (("none", "base_text"), ("all", "result_text")):
        out[basis] = {**measure(report[key], source_len, level), **shared}
    adds = report["additions"]
    out["additions"] = {"count": len(adds), "commentary": sum(a["kind"] == "commentary" for a in adds),
                        "first_person": sum(a["first_person_experience"] for a in adds),
                        "mean_chars": round(statistics.mean(len(re.sub(r"\s+", "", a["text"])) for a in adds), 1) if adds else 0.0,
                        "share": report["metrics"]["addition_share"]}
    return out


def describe(values: list[float]) -> dict[str, float]:
    return {"n": len(values), "mean": round(statistics.mean(values), 3),
            "sd": round(statistics.stdev(values), 3) if len(values) > 1 else 0.0,
            "min": round(min(values), 3), "max": round(max(values), 3)}


def permutation_p(a: list[float], b: list[float]) -> float:
    """Exact two-sided permutation test on the difference of means (all splits of the pooled values)."""
    pooled = a + b
    observed = abs(statistics.mean(a) - statistics.mean(b))
    total = hits = 0
    for chosen in itertools.combinations(range(len(pooled)), len(a)):
        group = [pooled[i] for i in chosen]
        rest = [pooled[i] for i in range(len(pooled)) if i not in chosen]
        total += 1
        hits += abs(statistics.mean(group) - statistics.mean(rest)) >= observed - 1e-12
    return round(hits / total, 4)


def verdict(a: dict[str, float], b: dict[str, float], p: float) -> str:
    diff = b["mean"] - a["mean"]
    noise = max(a["sd"], b["sd"])
    separated = a["max"] < b["min"] or b["max"] < a["min"]
    if diff == 0:
        return "차이 없음"
    if p < .05 and abs(diff) > noise:
        return "흔들림보다 큼" + (" (범위 안 겹침)" if separated else "")
    return "흔들림 안(불분명)"


def analyse(runs: Path, examples: Path, conditions: list[str]) -> dict[str, Any]:
    result: dict[str, Any] = {"disclaimer": DISCLAIMER, "conditions": conditions, "examples": {}}
    for rid, genre in GENRE_OF.items():
        source_path = examples / f"{rid}.txt"
        if not source_path.is_file():
            continue
        source = source_path.read_text(encoding="utf-8")
        level = dominant_level(source)
        g = GENRES[genre]
        entry: dict[str, Any] = {"genre": genre, "speech_level": level,
                                 "target": {"sentence_len_cv": list(g.cv_target), "short_share": list(g.short_target)},
                                 "original": {**measure(source, signals(source)["chars_no_space"], level),
                                              "core_missing": 0, "core_changed": 0, "numbers_kept": 1.0},
                                 "conditions": {}, "comparisons": {}}
        per_cond: dict[str, list[dict[str, Any]]] = {}
        for cond in conditions:
            reports = sorted((runs / cond).glob(f"{rid}.r*.revive.json"))
            per_cond[cond] = [run_rows(json.loads(p.read_text(encoding="utf-8")), source) for p in reports]
            rows = per_cond[cond]
            if not rows:
                continue
            entry["conditions"][cond] = {
                "runs": len(rows),
                **{basis: {m: describe([r[basis][m] for r in rows]) for m in METRICS} for basis in ("none", "all")},
                "additions": {k: describe([r["additions"][k] for r in rows]) for k in rows[0]["additions"]},
                "per_run": rows}
        if len(conditions) >= 2 and all(per_cond.get(c) for c in conditions[:2]):
            a_name, b_name = conditions[:2]
            for basis in ("none", "all"):
                comp = {}
                for m in METRICS:
                    a_vals = [r[basis][m] for r in per_cond[a_name]]
                    b_vals = [r[basis][m] for r in per_cond[b_name]]
                    a_d, b_d = describe(a_vals), describe(b_vals)
                    p = permutation_p(a_vals, b_vals)
                    comp[m] = {"diff": round(b_d["mean"] - a_d["mean"], 3), "p": p, "verdict": verdict(a_d, b_d, p)}
                entry["comparisons"][basis] = comp
        result["examples"][rid] = entry
    return result


def fmt(d: dict[str, float], pct: bool = False) -> str:
    f = (lambda v: f"{v:.1%}") if pct else (lambda v: f"{v:.3f}")
    return f"{f(d['mean'])} ± {f(d['sd'])} [{f(d['min'])}~{f(d['max'])}]"


def target_text(bounds: list[float | None], pct: bool) -> str:
    low, high = bounds
    f = (lambda v: f"{v:.0%}") if pct else (lambda v: f"{v:.2f}")
    return f"{f(low)}~{f(high)}" if high is not None else f"{f(low)} 이상"


def markdown(data: dict[str, Any]) -> str:
    conds = data["conditions"]
    names = {c: CONDITION_NAMES.get(c, (c, ""))[0] for c in conds}
    notes = ", ".join(f"{names[c]} = {CONDITION_NAMES[c][1]}" for c in conds if c in CONDITION_NAMES)
    lines = ["# 살리기 반복 실행 비교", "", f"> {data['disclaimer']}", "",
             "값은 평균 ± 표준편차 [최소~최대]입니다. 덧붙임 기준: 없음=모두 미선택, 모두=모두 선택. "
             "판정은 순열 검정 p<0.05이면서 평균 차이가 두 조건 중 큰 표준편차보다 클 때만 \"흔들림보다 큼\"입니다. "
             f"조건: {notes}.", ""]
    for rid, e in data["examples"].items():
        t = e["target"]
        lines += [f"## {rid} ({e['genre']}, 원문 말높이 {e['speech_level']})", "",
                  f"사람 글 목표: CV {target_text(t['sentence_len_cv'], False)}, 15자 이하 {target_text(t['short_share'], True)}", "",
                  "| 지표 | 원문 | " + " | ".join(f"{names.get(c, c)} · 덧붙임 {b}" for c in conds for b in ("없음", "모두")) + " |",
                  "| --- | --- | " + " | ".join("---" for _ in conds for _ in range(2)) + " |"]
        for m in METRICS:
            pct = m in {"short_share", "numbers_kept", "speech_level_match"}
            orig = e["original"][m]
            cells = [f"{orig:.1%}" if pct else f"{orig:.3f}" if isinstance(orig, float) else str(orig)]
            for c in conds:
                for basis in ("none", "all"):
                    d = e["conditions"].get(c, {}).get(basis, {}).get(m)
                    cells.append(fmt(d, pct) if d else "-")
            lines.append(f"| {LABELS[m]} | " + " | ".join(cells) + " |")
        add_cells = []
        for c in conds:
            a = e["conditions"].get(c, {}).get("additions")
            if a:
                add_cells.append(f"{names.get(c, c)}: 개수 {a['count']['mean']:.1f} [{a['count']['min']:.0f}~{a['count']['max']:.0f}], "
                                 f"논평 {a['commentary']['mean']:.1f}, 1인칭 경험 {a['first_person']['mean']:.1f}, "
                                 f"덧붙임 평균 길이 {a['mean_chars']['mean']:.1f}자, 분량 {a['share']['mean']:.1%}")
        lines += ["", "덧붙임: " + " / ".join(add_cells), ""]
        if e["comparisons"]:
            lines += [f"**{names.get(conds[0], conds[0])} → {names.get(conds[1], conds[1])}**", "",
                      "| 지표 | 덧붙임 없음: 차이(p) · 판정 | 덧붙임 모두: 차이(p) · 판정 |", "| --- | --- | --- |"]
            for m in METRICS:
                cells = []
                for basis in ("none", "all"):
                    c = e["comparisons"][basis][m]
                    cells.append(f"{c['diff']:+.3f} (p={c['p']:.3f}) · {c['verdict']}")
                lines.append(f"| {LABELS[m]} | " + " | ".join(cells) + " |")
            lines.append("")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--runs", required=True, help="folder with <condition>/<id>.r<k>.revive.json")
    p.add_argument("--examples", default=str(ROOT / "examples/revive"))
    p.add_argument("--conditions", nargs="+", default=["before", "current"])
    p.add_argument("--out", required=True)
    p.add_argument("--name", default="revive_repeat", help="output file stem")
    args = p.parse_args(argv)
    data = analyse(Path(args.runs), Path(args.examples), args.conditions)
    if not data["examples"]:
        print("revive_repeat: no runs found", file=sys.stderr)
        return 1
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{args.name}.json").write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                                            encoding="utf-8", newline="\n")
    (out / f"{args.name}.md").write_text(markdown(data), encoding="utf-8", newline="\n")
    print(f"wrote {out / (args.name + '.md')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
