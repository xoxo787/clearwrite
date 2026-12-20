"""Observable Korean expression and sentence-rhythm signals. Standard library only.

Counts lexical cues (translationese, nominalised predicates, '-적' suffixes, double
passives, pronoun repetition, abstract filler) and sentence rhythm. The counts are
heuristic writing-style signals. They are not AI-authorship probabilities, not a
human-likeness score and not a quality proof.
"""
from __future__ import annotations

import re
import statistics
from typing import Any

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
SENTENCE_RE = re.compile(r"[^.!?。！？\n]+(?:[.!?。！？]+[\"'”’)\]」』]*|(?=\n)|$)")


def sentences(text: str) -> list[str]:
    # A dot between ASCII letters or digits (3.14, hipass.co.kr) does not end a sentence; a line
    # without final punctuation still counts as one sentence.
    joined = re.sub(r"(?<=[0-9A-Za-z])\.(?=[0-9A-Za-z])", "\u2024", text)
    parts = [s.strip() for s in SENTENCE_RE.findall(joined) if s.strip()]
    # Put the joined dots back so excerpts match the source (unless the source itself uses U+2024).
    return parts if "\u2024" in text else [s.replace("\u2024", ".") for s in parts]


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
