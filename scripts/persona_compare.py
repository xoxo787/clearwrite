#!/usr/bin/env python3
"""Compare persona-off and persona-on rewrites with human reference texts. Standard library only.

Counts observable Korean expression signals (translationese, nominalised predicates,
'-적' suffixes, double passives, pronoun repetition, abstract filler) and sentence
rhythm. The counts are heuristic writing-style signals. They are not AI-authorship
probabilities, not a human-likeness score and not a quality proof.

Usage:
  python scripts/persona_compare.py --examples examples/pakhun --out reports/pakhun
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from clearwrite.core import verify  # noqa: E402

DISCLAIMER = ("휴리스틱 표현 지표입니다. AI 작성 확률, 사람다움 점수, 품질 증명이 아닙니다. "
              "패턴은 어휘 일치로 세므로 오탐과 누락이 있습니다.")

# Each pattern is a lexical cue for a rule in the 박훈 persona guidance.
SIGNALS = {
    "translationese": r"에\s?대(?:해|한|하여)|(?:을|를)\s?통(?:해|하여|한)|에\s?있어|(?:으)?로\s?인(?:해|한|하여)"
                      r"|에\s?의(?:해|한|하여)|(?:을|를)\s?(?:가지|갖)|것이\s?필요|중에\s?있|로서의",
    "nominal_predicate": r"(?:진행|실시|수행|시행)(?:하|했|합|되|됩|된|할|해)|이루어(?:지|졌|집|진)",
    "jeok_suffix": r"[가-힣]{2,}적(?:인|으로|이고|이며|이다|입니다)",
    "double_passive": r"되어지|되어진|지게\s?되|게\s?되었|게\s?됩니|게\s?된다",
    "pronoun": r"그녀",
    "abstract_filler": r"다양한|중요한 의미|측면|이러한|이와 같은",
}
SIGNAL_RE = {k: re.compile(v) for k, v in SIGNALS.items()}
SENTENCE_RE = re.compile(r"[^.!?\n]+[.!?]+")


def sentences(text: str) -> list[str]:
    # Decimals such as 3.14 are not split because the class excludes only '.', and '3.' is followed by a digit.
    joined = re.sub(r"(?<=\d)\.(?=\d)", "\u2024", text)
    return [s.strip() for s in SENTENCE_RE.findall(joined) if s.strip()]


def signals(text: str) -> dict[str, Any]:
    chars = len(re.sub(r"\s+", "", text))
    counts = {k: len(p.findall(text)) for k, p in SIGNAL_RE.items()}
    per_k = {k: round(v * 1000 / chars, 2) if chars else 0.0 for k, v in counts.items()}
    sents = sentences(text)
    lengths = [len(re.sub(r"\s+", "", s)) for s in sents]
    endings = [re.sub(r"[^가-힣]", "", s)[-3:] for s in sents]
    endings = [e for e in endings if e]
    mean = statistics.mean(lengths) if lengths else 0.0
    return {
        "chars_no_space": chars,
        "counts": counts,
        "per_1000_chars": per_k,
        "expression_total_per_1000": round(sum(counts.values()) * 1000 / chars, 2) if chars else 0.0,
        "sentences": len(lengths),
        "sentence_len_mean": round(mean, 1),
        # Coefficient of variation: higher means more mixed short and long sentences.
        "sentence_len_cv": round(statistics.pstdev(lengths) / mean, 3) if len(lengths) > 1 and mean else 0.0,
        "top_ending_share": round(max(endings.count(e) for e in set(endings)) / len(endings), 3) if endings else 0.0,
    }


def preservation(original: str, candidate: str) -> dict[str, Any]:
    report = verify(original, candidate, max_change=.5, min_retention=0)
    failures = [f for f in report["failures"] if f not in {"change_budget_exceeded"}]
    return {"failures": failures, "length_ratio": round(len(candidate) / len(original), 3) if original else 0.0}


def example_rows(folder: Path, variants: tuple[str, ...]) -> list[dict[str, Any]]:
    rows = []
    for source in sorted(folder.glob("*.txt")):
        if source.stem.count(".") or not source.stem:
            continue
        original = source.read_text(encoding="utf-8")
        row: dict[str, Any] = {"id": source.stem, "original": signals(original), "variants": {}}
        for variant in variants:
            text_path = folder / f"{source.stem}.{variant}.txt"
            report_path = folder / f"{source.stem}.{variant}.json"
            if not text_path.is_file():
                continue
            text = text_path.read_text(encoding="utf-8")
            report = json.loads(report_path.read_text(encoding="utf-8")) if report_path.is_file() else {}
            row["variants"][variant] = {
                "signals": signals(text), **preservation(original, text),
                "status": report.get("status"), "applied": len(report.get("applied_edits", [])),
                "rejected": len(report.get("rejected_edits", [])),
                "rejected_reasons": [e.get("reason") for e in report.get("rejected_edits", [])],
                "notes": len(report.get("notes") or []),
            }
        rows.append(row)
    return rows


def corpus_rows(path: Path) -> list[dict[str, Any]]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        item = json.loads(line)
        if item.get("language") != "ko" or item.get("group") not in {"human_historical", "human_reference", "ai_generated"}:
            continue
        rows.append({"id": item["id"], "group": item["group"], "genre": item.get("genre"),
                     "source_url": item.get("source_url"), "license": item.get("license"),
                     "signals": signals(item["text"])})
    return rows


def mean_of(values: list[float]) -> float:
    return round(statistics.mean(values), 2) if values else 0.0


def markdown(rows: list[dict[str, Any]], corpus: list[dict[str, Any]], variants: tuple[str, ...]) -> str:
    out = ["# 페르소나 비교 지표", "", DISCLAIMER, "",
           "## 예시별 보존·분량", "",
           "| 예시 | 변형 | 상태 | 적용/제외 | 보존 검사 실패 | 분량 비율 | 표현 지표/1000자 | 문장 길이 CV |",
           "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for row in rows:
        out.append(f"| {row['id']} | 원문 | - | - | - | 1.000 | {row['original']['expression_total_per_1000']} | "
                   f"{row['original']['sentence_len_cv']} |")
        for name, v in row["variants"].items():
            out.append(f"| {row['id']} | {name} | {v['status']} | {v['applied']}/{v['rejected']} | "
                       f"{', '.join(v['failures']) or '없음'} | {v['length_ratio']} | "
                       f"{v['signals']['expression_total_per_1000']} | {v['signals']['sentence_len_cv']} |")
    out += ["", "## 집단 평균", "", "| 집단 | 글 수 | 표현 지표/1000자 | 번역투/1000자 | 명사화 서술/1000자 | 문장 길이 평균 | 문장 길이 CV | 최다 어미 비율 |",
            "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    groups: dict[str, list[dict[str, Any]]] = {"예시 원문(AI)": [r["original"] for r in rows]}
    for variant in variants:
        groups[f"예시 {variant}"] = [r["variants"][variant]["signals"] for r in rows if variant in r["variants"]]
    for item in corpus:
        groups.setdefault(f"코퍼스 {item['group']}", []).append(item["signals"])
    for name, items in groups.items():
        out.append(f"| {name} | {len(items)} | {mean_of([s['expression_total_per_1000'] for s in items])} | "
                   f"{mean_of([s['per_1000_chars']['translationese'] for s in items])} | "
                   f"{mean_of([s['per_1000_chars']['nominal_predicate'] for s in items])} | "
                   f"{mean_of([s['sentence_len_mean'] for s in items])} | {mean_of([s['sentence_len_cv'] for s in items])} | "
                   f"{mean_of([s['top_ending_share'] for s in items])} |")
    out += ["", "## 사람 글 출처", ""]
    for item in corpus:
        if item["group"].startswith("human"):
            out.append(f"- `{item['id']}` ({item['genre']}): {item['source_url']} — {item['license']}")
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--examples", type=Path, default=ROOT / "examples/pakhun")
    parser.add_argument("--corpus", type=Path, default=ROOT / "data/corpus.jsonl")
    parser.add_argument("--variants", default="off,offss,onv1,on", help="쉼표로 구분한 변형 접미사")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    variants = tuple(v for v in args.variants.split(",") if v)
    rows = example_rows(args.examples, variants)
    corpus = corpus_rows(args.corpus)
    args.out.mkdir(parents=True, exist_ok=True)
    result = {"disclaimer": DISCLAIMER, "signals": SIGNALS, "examples": rows, "corpus": corpus}
    (args.out / "persona_compare.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                                                   encoding="utf-8", newline="\n")
    (args.out / "persona_compare.md").write_text(markdown(rows, corpus, variants), encoding="utf-8", newline="\n")
    print(f"wrote {args.out / 'persona_compare.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
