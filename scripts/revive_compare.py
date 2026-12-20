#!/usr/bin/env python3
"""Compare revive on/off examples with polish and the human-text rhythm ranges. Standard library only.

Reads examples/revive/<id>.revive.json (revive-1.0 reports) and, when present, the polish
result examples/woorimal/<polish id>.on.txt. Writes metrics only. The signals are heuristic
writing-style counts, not AI-authorship probabilities or a quality proof.

Usage:
  python scripts/revive_compare.py --examples examples/revive --out reports/revive \
      --before examples/revive/before-rhythm

--before adds a before/after table for the same ids (for example before and after a prompt change).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from clearwrite.rhythm import signals  # noqa: E402

# Same source text under another id in the polish examples.
POLISH_ALIAS = {"blog_garden": "blog_garden", "fiction_bus": "story_bus"}
DISCLAIMER = ("휴리스틱 표현 지표입니다. AI 작성 확률, 사람다움 점수, 품질 증명이 아닙니다. "
              "목표 범위는 사람 글 9편에서 잰 참고값이며 미검증 초기값입니다.")
KEYS = ("sentence_len_cv", "short_share", "translationese", "chars_no_space")


def pick(sig: dict[str, Any]) -> dict[str, Any]:
    return {"sentence_len_cv": sig["sentence_len_cv"], "short_share": sig["short_share"],
            "translationese": sig["per_1000_chars"]["translationese"],
            "expression_total": sig["expression_total_per_1000"], "chars_no_space": sig["chars_no_space"],
            "sentences": sig["sentences"]}


def in_range(value: float, bounds: list[float | None]) -> bool:
    low, high = bounds
    return value >= low and (high is None or value <= high)


def rows(folder: Path, polish: Path) -> list[dict[str, Any]]:
    out = []
    for path in sorted(folder.glob("*.revive.json")):
        report = json.loads(path.read_text(encoding="utf-8"))
        rid = path.name[: -len(".revive.json")]
        metrics = report["metrics"]
        target = metrics["target"]
        conditions = {"off": pick(metrics["source"]), "base": pick(metrics["base"]),
                      "default": pick(metrics["default_selection"]), "all": pick(metrics["all_additions"])}
        alias = POLISH_ALIAS.get(rid)
        polish_path = polish / f"{alias}.on.txt" if alias else None
        if polish_path and polish_path.is_file():
            conditions["polish"] = pick(signals(polish_path.read_text(encoding="utf-8")))
        for cond in conditions.values():
            cond["cv_in_target"] = in_range(cond["sentence_len_cv"], target["sentence_len_cv"])
            cond["short_in_target"] = in_range(cond["short_share"], target["short_share"])
        items = report["core_check"]["items"]
        numbers = [i for i in items if i["type"] == "number"]
        out.append({
            "id": rid, "genre": report["settings"]["genre"], "strength": report["settings"]["strength"],
            "status": report["status"], "target": target, "conditions": conditions,
            "core": report["core_check"]["summary"], "core_items": len(items),
            "numbers_kept": f"{sum(i['verdict'] == 'kept' for i in numbers)}/{len(numbers)}",
            "not_kept": [{"id": i["id"], "type": i["type"], "verdict": i["verdict"], "evidence": i.get("evidence")}
                         for i in items if i["verdict"] != "kept"],
            "additions": len(report["additions"]),
            "additions_by_kind": {k: sum(a["kind"] == k for a in report["additions"])
                                  for k in sorted({a["kind"] for a in report["additions"]})},
            "default_selected": report["default_selected_additions"],
            "first_person": [a["number"] for a in report["additions"] if a["first_person_experience"]],
            "new_fact_flags": [a["number"] for a in report["additions"] if a["new_fact_flags"]],
            "suspected_unmarked": report["core_check"]["suspected_additions"],
            "addition_share": metrics["addition_share"], "addition_limit": report["settings"]["addition_limit"],
            "length_ratio_base": metrics["length_ratio_base"], "length_ratio_all": metrics["length_ratio_all"],
            "length_range": report["settings"]["length_range"],
            "model_requests": report.get("model_requests"), "backend": report.get("backend"),
            "model": report.get("model"), "check_model": report.get("check_model"),
            "warnings": report["warnings"],
        })
    return out


def fmt_range(bounds: list[float | None], pct: bool = False) -> str:
    low, high = bounds
    f = (lambda v: f"{v:.0%}") if pct else (lambda v: f"{v:.2f}")
    return f"{f(low)}~{f(high)}" if high is not None else f"{f(low)} 이상"


def markdown(data: list[dict[str, Any]]) -> str:
    names = {"off": "끔(원문)", "polish": "다듬기(우리말 편집자)", "base": "살리기·덧붙임 모두 뺌",
             "default": "살리기·기본 선택", "all": "살리기·덧붙임 모두"}
    lines = ["# 살리기 켬·끔 비교", "", f"> {DISCLAIMER}", "",
             "## 리듬·번역투 (✓는 목표 범위 안)", "",
             "| 글 | 조건 | 문장 길이 CV | 15자 이하 비율 | 번역투/1000자 | 글자 수(공백 제외) |",
             "| --- | --- | --- | --- | --- | --- |"]
    for row in data:
        t = row["target"]
        lines.append(f"| **{row['id']}** ({row['genre']}·{row['strength']}) | 목표 | "
                     f"{fmt_range(t['sentence_len_cv'])} | {fmt_range(t['short_share'], True)} | 낮을수록 | - |")
        for key in ("off", "polish", "base", "default", "all"):
            c = row["conditions"].get(key)
            if not c:
                continue
            lines.append(f"| | {names[key]} | {c['sentence_len_cv']:.3f}{' ✓' if c['cv_in_target'] else ''} | "
                         f"{c['short_share']:.1%}{' ✓' if c['short_in_target'] else ''} | {c['translationese']:.2f} | "
                         f"{c['chars_no_space']} |")
    lines += ["", "## 핵심 보존과 덧붙임", "",
              "| 글 | 상태 | 핵심(지킴/바뀜/빠짐/확인 필요) | 숫자 지킴 | 덧붙임(종류) | 기본 선택 | 1인칭 경험 | 새 사실 의심 | "
              "표시 안 된 덧붙임 의심 | 덧붙임 분량(한도) | 분량 배율: 뺌 / 모두(범위) |",
              "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for row in data:
        c = row["core"]
        kinds = ", ".join(f"{k} {v}" for k, v in row["additions_by_kind"].items()) or "-"
        lines.append(f"| {row['id']} | {row['status']} | {c['kept']}/{c['changed']}/{c['missing']}/{c['needs_review']} "
                     f"(총 {row['core_items']}) | {row['numbers_kept']} | {row['additions']} ({kinds}) | "
                     f"{row['default_selected'] or '-'} | {row['first_person'] or '-'} | {row['new_fact_flags'] or '-'} | "
                     f"{row['suspected_unmarked'] or '-'} | {row['addition_share']:.1%} ({row['addition_limit']:.0%}) | "
                     f"{row['length_ratio_base']:.2f} / {row['length_ratio_all']:.2f} "
                     f"({row['length_range'][0]}~{row['length_range'][1]}) |")
    lines += ["", "모델: " + ", ".join(sorted({f"{r['backend']} {r['model']} (대조 {r['check_model']})" for r in data}))
              + f" · 모델 호출 합계 {sum(r['model_requests'] or 0 for r in data)}회", ""]
    return "\n".join(lines)


def before_after(before: list[dict[str, Any]], after: list[dict[str, Any]]) -> list[dict[str, Any]]:
    earlier = {row["id"]: row for row in before}
    pairs = []
    for row in after:
        old = earlier.get(row["id"])
        if not old:
            continue
        pairs.append({"id": row["id"], "genre": row["genre"], "target": row["target"],
                      **{f"{side}_{cond}": pick_row(r, cond) for side, r in (("before", old), ("after", row))
                         for cond in ("base", "default", "all")},
                      "before_core": old["core"], "after_core": row["core"],
                      "before_numbers": old["numbers_kept"], "after_numbers": row["numbers_kept"],
                      "before_additions": old["additions"], "after_additions": row["additions"],
                      "before_length_base": old["length_ratio_base"], "after_length_base": row["length_ratio_base"]})
    return pairs


def pick_row(row: dict[str, Any], cond: str) -> dict[str, Any]:
    c = row["conditions"][cond]
    return {k: c[k] for k in ("sentence_len_cv", "short_share", "translationese", "cv_in_target", "short_in_target")}


def before_after_markdown(pairs: list[dict[str, Any]]) -> str:
    lines = ["", "## 보강 전후 (같은 원문, 덧붙임 기본 선택 기준)", "",
             "| 글 | 목표 CV / 짧은 문장 | CV 전 → 후 | 15자 이하 전 → 후 | 번역투/1000자 전 → 후 | "
             "핵심 지킴/바뀜/빠짐/확인 필요 전 → 후 | 숫자 전 → 후 | 덧붙임 수 전 → 후 | 분량(뺌) 전 → 후 |",
             "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for p in pairs:
        b, a, t = p["before_default"], p["after_default"], p["target"]
        core = lambda c: f"{c['kept']}/{c['changed']}/{c['missing']}/{c['needs_review']}"  # noqa: E731
        mark = lambda ok: " ✓" if ok else ""  # noqa: E731
        lines.append(f"| {p['id']} ({p['genre']}) | {fmt_range(t['sentence_len_cv'])} / {fmt_range(t['short_share'], True)} | "
                     f"{b['sentence_len_cv']:.3f}{mark(b['cv_in_target'])} → {a['sentence_len_cv']:.3f}{mark(a['cv_in_target'])} | "
                     f"{b['short_share']:.1%}{mark(b['short_in_target'])} → {a['short_share']:.1%}{mark(a['short_in_target'])} | "
                     f"{b['translationese']:.2f} → {a['translationese']:.2f} | {core(p['before_core'])} → {core(p['after_core'])} | "
                     f"{p['before_numbers']} → {p['after_numbers']} | {p['before_additions']} → {p['after_additions']} | "
                     f"{p['before_length_base']:.3f} → {p['after_length_base']:.3f} |")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--examples", default=str(ROOT / "examples/revive"))
    p.add_argument("--polish", default=str(ROOT / "examples/woorimal"))
    p.add_argument("--out", required=True)
    p.add_argument("--before", help="earlier *.revive.json folder for a before/after table")
    args = p.parse_args(argv)
    data = rows(Path(args.examples), Path(args.polish))
    if not data:
        print("revive_compare: no *.revive.json found", file=sys.stderr)
        return 1
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    payload: dict[str, Any] = {"disclaimer": DISCLAIMER, "examples": data}
    text = markdown(data)
    if args.before:
        pairs = before_after(rows(Path(args.before), Path(args.polish)), data)
        payload["before_after"] = {"before": Path(args.before).as_posix(), "pairs": pairs}
        text += before_after_markdown(pairs)
    (out / "revive_compare.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                                             encoding="utf-8", newline="\n")
    (out / "revive_compare.md").write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote {out / 'revive_compare.md'} ({len(data)} examples)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
