#!/usr/bin/env python3
"""Compare persona-off and persona-on rewrites with human reference texts. Standard library only.

Counts observable Korean expression signals (translationese, nominalised predicates,
'-적' suffixes, double passives, pronoun repetition, abstract filler) and sentence
rhythm. The counts are heuristic writing-style signals. They are not AI-authorship
probabilities, not a human-likeness score and not a quality proof.

Usage:
  python scripts/persona_compare.py --examples examples/woorimal --out reports/woorimal
  python scripts/persona_compare.py --out reports/woorimal --human-texts OUTSIDE_REPO/human_texts.jsonl

--human-texts reads a JSONL kept outside the repository ({id, genre, title, author, year,
source_url, license, text}). Outputs keep only metrics, a SHA-256 of the excerpt and the
source fields; the text itself is never written.
"""
from __future__ import annotations

import argparse
import hashlib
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

# Each pattern is a lexical cue for a rule in the woorimal persona guidance.
SIGNALS = {
    "translationese": r"에\s?대(?:해|한|하여)|(?:을|를)\s?통(?:해|하여|한)|에\s?있어(?:서|(?=[\s,]))|(?:으)?로\s?인(?:해|한|하여)"
                      r"|에\s?의(?:해|한|하여)|(?:을|를)\s?(?:가지|갖)|것이\s?필요|중에\s?있|로서의",
    "nominal_predicate": r"(?:진행|실시|수행|시행)(?:하|했|합|되|됩|된|할|해)|이루어(?:지|졌|집|진)",
    "jeok_suffix": r"[가-힣]{2,}적(?=\s|인|으로|이고|이며|이다|입니다)",
    "double_passive": r"되어지|되어진|지게\s?되",
    # '~게 되다' (became to): often translationese, but also natural Korean, so it is counted apart.
    "ge_doeda": r"(?<!지)게\s?(?:되었|되어|되고|됐|됩니|된다)",
    "pronoun": r"그녀",
    "abstract_filler": r"다양한|중요한 의미|측면|이러한|이와 같은",
}
SIGNAL_RE = {k: re.compile(v) for k, v in SIGNALS.items()}
SENTENCE_RE = re.compile(r"[^.!?\n]+(?:[.!?]+[\"'”’)\]」』]*|(?=\n)|$)")


def sentences(text: str) -> list[str]:
    # A dot between ASCII letters or digits (3.14, hipass.co.kr) does not end a sentence; a line
    # without final punctuation still counts as one sentence.
    joined = re.sub(r"(?<=[0-9A-Za-z])\.(?=[0-9A-Za-z])", "\u2024", text)
    return [s.strip() for s in SENTENCE_RE.findall(joined) if s.strip()]


def window(text: str, limit: int) -> str:
    """Leading whole sentences until at least `limit` non-space characters, to compare equal lengths."""
    taken, size = [], 0
    for sentence in sentences(text):
        taken.append(sentence)
        size += len(re.sub(r"\s+", "", sentence))
        if size >= limit:
            break
    return " ".join(taken)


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
        # Rhythm: share of short (<=15) and long (>=60 non-space chars) sentences, and the mean
        # change in length between neighbouring sentences relative to the mean length.
        "short_share": round(sum(n <= 15 for n in lengths) / len(lengths), 3) if lengths else 0.0,
        "long_share": round(sum(n >= 60 for n in lengths) / len(lengths), 3) if lengths else 0.0,
        "adjacent_change": round(statistics.mean(abs(a - b) for a, b in zip(lengths, lengths[1:])) / mean, 3)
        if len(lengths) > 1 and mean else 0.0,
    }


def preservation(original: str, candidate: str) -> dict[str, Any]:
    report = verify(original, candidate, max_change=.5, min_retention=0)
    failures = [f for f in report["failures"] if f not in {"change_budget_exceeded"}]
    return {"failures": failures, "length_ratio": round(len(candidate) / len(original), 3) if original else 0.0}


def example_rows(folder: Path, variants: tuple[str, ...], limit: int = 330) -> list[dict[str, Any]]:
    rows = []
    for source in sorted(folder.glob("*.txt")):
        if source.stem.count(".") or not source.stem:
            continue
        original = source.read_text(encoding="utf-8")
        row: dict[str, Any] = {"id": source.stem, "original": signals(original),
                               "original_window": signals(window(original, limit)), "variants": {}}
        for variant in variants:
            text_path = folder / f"{source.stem}.{variant}.txt"
            report_path = folder / f"{source.stem}.{variant}.json"
            if not text_path.is_file():
                continue
            text = text_path.read_text(encoding="utf-8")
            report = json.loads(report_path.read_text(encoding="utf-8")) if report_path.is_file() else {}
            row["variants"][variant] = {
                "signals": signals(text), "signals_window": signals(window(text, limit)),
                **preservation(original, text),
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


def human_rows(path: Path, limit: int) -> list[dict[str, Any]]:
    """Metrics for external human texts. The text is hashed and dropped, never returned."""
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        item = json.loads(line)
        text = item["text"]
        rows.append({**{k: item.get(k) for k in ("id", "genre", "title", "author", "year", "source_url", "license")},
                     "group": "human_external", "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                     "signals": signals(text), "signals_window": signals(window(text, limit))})
    return rows


def cell(value: Any) -> str:
    """Markdown table cell: a '|' in a title or genre must not split the column."""
    return str(value).replace("|", "\\|").replace("\n", " ")


def mean_of(values: list[float]) -> float:
    return round(statistics.mean(values), 2) if values else 0.0


RHYTHM = (("sentence_len_mean", "문장 길이 평균"), ("sentence_len_cv", "문장 길이 CV"), ("adjacent_change", "이웃 문장 길이 변화"),
          ("short_share", "짧은 문장 비율(≤15자)"), ("long_share", "긴 문장 비율(≥60자)"))


def rhythm_table(groups: dict[str, list[dict[str, Any]]]) -> list[str]:
    out = ["| 집단 | 글 수 | 번역투/1000자 | 명사화 서술/1000자 | " + " | ".join(label for _, label in RHYTHM) + " |",
           "| --- " * (4 + len(RHYTHM)) + "|"]
    for name, items in groups.items():
        out.append(f"| {cell(name)} | {len(items)} | {mean_of([s['per_1000_chars']['translationese'] for s in items])} | "
                   f"{mean_of([s['per_1000_chars']['nominal_predicate'] for s in items])} | "
                   + " | ".join(str(mean_of([s[key] for s in items])) for key, _ in RHYTHM) + " |")
    return out


def human_markdown(rows: list[dict[str, Any]], human: list[dict[str, Any]], variants: tuple[str, ...], limit: int) -> list[str]:
    out = ["", "## 외부 사람 글과 비교", "",
           "원문은 저장소 밖에만 두었습니다. 아래에는 지표, 발췌문 SHA-256, 출처만 남깁니다.", "",
           "### 전체 발췌(약 1,000자)", ""]
    def grouped(key: str, original_key: str) -> dict[str, list[dict[str, Any]]]:
        # Genre groups are written as "사람(genre)" so no genre value can collide with "사람 합계".
        groups: dict[str, list[dict[str, Any]]] = {"예시 원문(AI)": [r[original_key] for r in rows]}
        for variant in variants:
            groups[f"예시 {variant}"] = [r["variants"][variant][key] for r in rows if variant in r["variants"]]
        for item in human:
            groups.setdefault(f"사람({item['genre']})", []).append(item[key])
        groups["사람 합계"] = [item[key] for item in human]
        return groups

    out += rhythm_table(grouped("signals", "original"))
    out += ["", f"### 길이를 맞춘 비교(모든 글을 앞쪽 문장부터 공백 제외 {limit}자 이상까지)", ""]
    out += rhythm_table(grouped("signals_window", "original_window"))
    out += ["", "### 글별 지표(전체 발췌)", "",
            "| id | 갈래 | 공백 제외 글자 | 문장 수 | 번역투/1000자 | 문장 길이 평균 | 문장 길이 CV | 이웃 변화 | SHA-256(앞 12자) |",
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for item in human:
        s = item["signals"]
        out.append(f"| {cell(item['id'])} | {cell(item['genre'])} | {s['chars_no_space']} | {s['sentences']} | "
                   f"{s['per_1000_chars']['translationese']} | {s['sentence_len_mean']} | {s['sentence_len_cv']} | "
                   f"{s['adjacent_change']} | {item['sha256'][:12]} |")
    out += ["", "### 출처", ""]
    for item in human:
        out.append(f"- `{item['id']}`: {item['author']}, 「{item['title']}」({item['year']}). {item['source_url']} — {item['license']}")
    return out


def markdown(rows: list[dict[str, Any]], corpus: list[dict[str, Any]], variants: tuple[str, ...],
             human: list[dict[str, Any]] | None = None, limit: int = 330) -> str:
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
        out.append(f"| {cell(name)} | {len(items)} | {mean_of([s['expression_total_per_1000'] for s in items])} | "
                   f"{mean_of([s['per_1000_chars']['translationese'] for s in items])} | "
                   f"{mean_of([s['per_1000_chars']['nominal_predicate'] for s in items])} | "
                   f"{mean_of([s['sentence_len_mean'] for s in items])} | {mean_of([s['sentence_len_cv'] for s in items])} | "
                   f"{mean_of([s['top_ending_share'] for s in items])} |")
    out += ["", "## 사람 글 출처", ""]
    for item in corpus:
        if item["group"].startswith("human"):
            out.append(f"- `{item['id']}` ({item['genre']}): {item['source_url']} — {item['license']}")
    if human:
        out += human_markdown(rows, human, variants, limit)
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").strip().split("\n")[0])
    parser.add_argument("--examples", type=Path, default=ROOT / "examples/woorimal")
    parser.add_argument("--corpus", type=Path, default=ROOT / "data/corpus.jsonl")
    parser.add_argument("--variants", default="off,offss,onv1,on", help="쉼표로 구분한 변형 접미사")
    parser.add_argument("--human-texts", type=Path, default=None,
                        help="저장소 밖 사람 글 JSONL. 원문은 출력에 쓰지 않고 지표·해시·출처만 남김")
    parser.add_argument("--window", type=int, default=330, help="길이를 맞춘 비교의 공백 제외 글자 수")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    variants = tuple(v.strip() for v in args.variants.split(",") if v.strip())
    rows = example_rows(args.examples, variants, args.window)
    corpus = corpus_rows(args.corpus)
    human = human_rows(args.human_texts, args.window) if args.human_texts else []
    args.out.mkdir(parents=True, exist_ok=True)
    result = {"disclaimer": DISCLAIMER, "signals": SIGNALS, "examples": rows, "corpus": corpus}
    if human:
        result["human_external"] = human
        result["window_chars"] = args.window
    (args.out / "persona_compare.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                                                   encoding="utf-8", newline="\n")
    (args.out / "persona_compare.md").write_text(markdown(rows, corpus, variants, human, args.window), encoding="utf-8", newline="\n")
    print(f"wrote {args.out / 'persona_compare.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
