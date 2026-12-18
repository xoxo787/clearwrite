"""Journal and institutional AI-disclosure statement drafts from ClearWrite reports.

Generates transparent, verifiable disclosure drafts grounded in actual report
metadata (intervention level, character change rate, preservation checks, and
SHA-256 digests). These drafts are reference templates, not legal or publisher
approval; authors must review every edit and verify their target venue's policy.
"""
from __future__ import annotations

from datetime import datetime, timezone
import math
from typing import Any

from . import __version__
from .core import InputError

DISCLAIMER_KO = (
    "이 문구는 검수 기록을 바탕으로 만든 참고 초안입니다. 최종 투고 저널·학회의 최신 AI 공개 지침을 "
    "직접 확인하고, 저자가 모든 수정 내용을 검토·승인한 뒤 사용하세요."
)
DISCLAIMER_EN = (
    "This draft is generated from the ClearWrite review report for convenience. "
    "Authors must verify their target venue's current policy and take full responsibility for the final text."
)

PRESETS: dict[str, dict[str, str]] = {
    "stm": {
        "id": "stm",
        "label": "STM 분류 표준 (Basic / Advanced Refinement)",
        "venue": "STM Association Classification of AI Use",
    },
    "nature": {
        "id": "nature",
        "label": "Springer Nature / Nature Portfolio",
        "venue": "Springer Nature / Nature Portfolio",
    },
    "elsevier": {
        "id": "elsevier",
        "label": "Elsevier / Cell Press",
        "venue": "Elsevier / Cell Press",
    },
    "icmje": {
        "id": "icmje",
        "label": "ICMJE · AAAS Science (NEJM / Lancet / JAMA)",
        "venue": "ICMJE / AAAS Science",
    },
    "icml": {
        "id": "icml",
        "label": "ICML · ACL · NeurIPS · ACM CHI",
        "venue": "ML/NLP/HCI Conferences (ICML/ACL/NeurIPS/ACM)",
    },
    "kci": {
        "id": "kci",
        "label": "한국연구재단(NRF) · KCI 학술지",
        "venue": "NRF / KCI Journals",
    },
    "gaidet": {
        "id": "gaidet",
        "label": "GAIDeT 위임 분류 (비영어권 연구자 표준 선언)",
        "venue": "GAIDeT Taxonomy",
    },
}

BACKEND_NAMES = {
    "codex": "OpenAI Codex CLI",
    "claude": "Anthropic Claude Code CLI",
    "ollama": "local Ollama model",
    "builtin": "ClearWrite deterministic rules (no generative AI)",
    "preserve": "ClearWrite preservation check only (no edits)",
    "supplied-plan": "host LLM session via ClearWrite review engine",
    "demo": "ClearWrite built-in demonstration (no model call)",
    "local": "ClearWrite local re-application",
}

ADVANCED_PERSONAS = frozenset({"columnist", "plain", "friendly", "natural"})


def stm_classification(persona_id: str, backend: str, applied_count: int) -> dict[str, str]:
    """Map ClearWrite persona/backend to STM refinement tiers."""
    if backend in {"builtin", "preserve", "demo"}:
        return {
            "level": "none_or_deterministic",
            "en": "deterministic rule check (no generative AI used)",
            "ko": "생성형 AI 미사용(결정적 규칙 검사 또는 보존 확인)",
            "scope_en": "rule-based text inspection without generative AI",
            "scope_ko": "생성형 AI 없이 결정적 규칙 검사만 수행",
        }
    if applied_count == 0:
        return {
            "level": "generative_no_edits",
            "en": "AI-assisted review with zero edits applied (original manuscript text retained)",
            "ko": "생성형 AI 검토 수행 · 적용된 수정 0곳(원문 그대로 유지)",
            "scope_en": "AI-assisted proofreading check whose proposed edits were not applied",
            "scope_ko": "생성형 AI 검토를 거쳤으나 수정은 적용하지 않고 원문을 유지",
        }
    if persona_id == "proofreader":
        return {
            "level": "basic_refinement",
            "en": "Basic language refinement (spelling, spacing, grammar, and punctuation only)",
            "ko": "기초 언어 교정(맞춤법·띄어쓰기·조사·문법 오류만 수정)",
            "scope_en": "spelling, grammar, and punctuation proofreading without altering content or structure",
            "scope_ko": "내용과 구조를 유지한 맞춤법·문법·띄어쓰기 교정",
        }
    if persona_id in {"editor", "formal"}:
        return {
            "level": "standard_copyediting",
            "en": "AI-assisted copyediting (clarity, conciseness, and register consistency)",
            "ko": "표준 언어 윤문(반복·어색한 표현 정리 및 문체 일관성 개선)",
            "scope_en": "language polishing and readability improvement on author-written prose",
            "scope_ko": "저자가 작성한 원고의 표현 다듬기 및 가독성 개선",
        }
    if persona_id in ADVANCED_PERSONAS:
        return {
            "level": "advanced_refinement",
            "en": "Advanced language refinement (sentence-level restructuring for readability while preserving claims and data)",
            "ko": "심화 언어 윤문(사실·수치·주장을 보존하며 문장 구조와 흐름을 재구성)",
            "scope_en": "readability-focused sentence restructuring and phrasing refinement without content generation",
            "scope_ko": "새 내용 생성 없이 가독성을 위한 문장 구조·흐름 재구성",
        }
    return {
        "level": "unspecified_refinement",
        "en": "AI-assisted language editing (custom or unspecified editing profile)",
        "ko": "AI 보조 언어 편집(미지정 또는 사용자 정의 편집 기준)",
        "scope_en": "AI-assisted language editing of author-written prose",
        "scope_ko": "저자가 작성한 원고의 AI 보조 언어 편집",
    }


def _guidance(preset: str, level: str) -> dict[str, str]:
    if level == "none_or_deterministic":
        return {
            "status": "not_required",
            "ko": "생성형 AI를 사용하지 않아 일반적으로 AI 활용 공개 대상이 아닙니다.",
            "en": "No generative AI was used; AI disclosure is generally not required.",
        }
    if level == "generative_no_edits":
        return {
            "status": "check_threshold",
            "ko": "적용된 수정은 없으나 외부/로컬 생성형 모델에 원문을 입력해 검토했습니다. 투고 저널의 AI 검토·기밀 규정을 확인하세요.",
            "en": "No edits were applied, but a generative model processed the draft; verify venue disclosure and confidentiality rules.",
        }
    if level == "basic_refinement":
        if preset in {"nature", "icml"}:
            return {
                "status": "usually_exempt",
                "ko": "기초 교정(proofreader) 단계는 Nature·ACL·ICML 등에서 보통 공개 면제 영역으로 분류됩니다. 다만 투고처 세부 규정을 확인하세요.",
                "en": "Basic proofreading is typically exempt from disclosure at Nature/ACL/ICML; confirm venue-specific instructions.",
            }
        if preset == "elsevier":
            return {
                "status": "check_threshold",
                "ko": "단순 맞춤법·문법 점검은 면제되는 경우가 많으나, 표현 개선이 포함되면 참고문헌 직전 전용 선언란 기재를 권장합니다.",
                "en": "Routine spell/grammar checks are often exempt; if readability edits are included, declare before References.",
            }
        if preset == "kci":
            return {
                "status": "usually_exempt",
                "ko": "한국연구재단 가이드 기준 단순 맞춤법·문법 교정은 공개가 면제·간소화되는 경우가 많으나, 투고 학회지 규정을 확인하세요.",
                "en": "Basic grammar/spelling checks are often exempt under NRF guidelines; verify the target KCI journal policy.",
            }
        if preset == "icmje":
            return {
                "status": "declare_recommended",
                "ko": "ICMJE·Science 계열은 기초 언어 교정 목적의 AI 활용도 커버레터와 원고(Methods/Acknowledgments)에 도구명·목적을 명시하는 것을 권장·요구합니다.",
                "en": "ICMJE/Science venues generally expect disclosure of AI-assisted editing in the cover letter and manuscript.",
            }
        return {
            "status": "check_threshold",
            "ko": "기초 언어 교정(Basic refinement) 단계입니다. 저널에 따라 공개 면제이거나 간략 선언을 요구하므로 투고 규정을 확인하세요.",
            "en": "Classified as Basic language refinement. Some venues exempt basic proofreading while others request a brief declaration; verify venue rules.",
        }
    if preset == "icmje":
        return {
            "status": "declare_recommended",
            "ko": "ICMJE·Science 계열은 언어 교정 목적의 AI 활용도 커버레터와 원고(Methods/Acknowledgments)에 도구명·목적을 명시하는 것을 권장·요구합니다.",
            "en": "ICMJE/Science venues generally expect disclosure of AI-assisted editing in the cover letter and manuscript.",
        }
    return {
        "status": "declare_recommended",
        "ko": "표준·심화 윤문 단계는 문장 표현·구조 변경을 포함하므로 저널 지정 위치(사사/방법론/AI 선언란)에 투명하게 공개하는 것을 권장합니다.",
        "en": "Standard or advanced language refinement modifies phrasing/structure; transparent disclosure in the venue's designated section is recommended.",
    }


def _require_dict(value: Any, name: str, *, allow_none: bool = True) -> dict[str, Any]:
    if value is None and allow_none:
        return {}
    if not isinstance(value, dict):
        raise InputError(f"리포트의 {name} 필드는 객체(dict)여야 합니다.")
    return value


def _require_list(value: Any, name: str) -> list[Any]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise InputError(f"리포트의 {name} 필드는 배열(list)이어야 합니다.")
    return value


def _parse_rate(stats: dict[str, Any]) -> float:
    if "rate_percent" not in stats:
        return 0.0
    raw = stats["rate_percent"]
    if type(raw) not in (int, float) or not math.isfinite(raw):
        raise InputError("리포트의 change_statistics.rate_percent는 유한한 숫자여야 합니다.")
    return float(raw)


def build_disclosure(
    report: dict[str, Any],
    *,
    preset: str = "stm",
    model_name: str | None = None,
    author_reviewed: bool = False,
) -> dict[str, Any]:
    """Build a verifiable disclosure statement and provenance summary from a ClearWrite report."""
    if not isinstance(report, dict) or "verification" not in report:
        raise InputError("유효한 ClearWrite 검수 리포트 JSON이 아닙니다.")
    if not isinstance(preset, str) or preset not in PRESETS:
        raise InputError(f"알 수 없는 공개문 형식입니다. 사용 가능: {', '.join(PRESETS)}")
    if model_name is not None and not isinstance(model_name, str):
        raise InputError("모델 이름은 문자열이어야 합니다.")
    if type(author_reviewed) is not bool:
        raise InputError("author_reviewed는 불리언이어야 합니다.")

    verification = _require_dict(report.get("verification"), "verification", allow_none=False)
    persona_info = _require_dict(report.get("persona"), "persona")
    stats = _require_dict(report.get("change_statistics"), "change_statistics")
    applied = _require_list(report.get("applied_edits"), "applied_edits")
    rejected = _require_list(report.get("rejected_edits"), "rejected_edits")
    notes = _require_list(report.get("notes"), "notes")

    raw_backend = report.get("backend")
    backend = raw_backend if isinstance(raw_backend, str) and raw_backend.strip() else "supplied-plan"
    raw_persona_id = persona_info.get("id")
    persona_id = raw_persona_id if isinstance(raw_persona_id, str) and raw_persona_id.strip() else "unspecified"
    raw_persona_label = persona_info.get("label")
    persona_label = raw_persona_label if isinstance(raw_persona_label, str) and raw_persona_label.strip() else persona_id

    rate_percent = _parse_rate(stats)

    passed_raw = verification.get("passed")
    if type(passed_raw) is bool:
        verification_status = "passed" if passed_raw else "flagged"
    else:
        verification_status = "not_run"

    orig_sha = str(verification.get("original_sha256") or "")[:12]
    cand_sha = str(verification.get("candidate_sha256") or "")[:12]

    # Prefer explicit model_name; fall back to report['model'] when saved.
    effective_model_raw = model_name if model_name is not None else report.get("model")
    model_clean = effective_model_raw.strip() if isinstance(effective_model_raw, str) and effective_model_raw.strip() else None

    tier = stm_classification(persona_id, backend, len(applied))
    guide = _guidance(preset, tier["level"])
    backend_desc = BACKEND_NAMES.get(backend, backend)
    if model_clean:
        tool_en = f"ClearWrite {__version__} with {backend_desc} ({model_clean})"
        tool_ko = f"ClearWrite {__version__}({backend_desc}, 모델: {model_clean})"
    else:
        tool_en = f"ClearWrite {__version__} with {backend_desc}"
        tool_ko = f"ClearWrite {__version__}({backend_desc})"

    verif_en = {
        "passed": "automated preservation checks passed",
        "flagged": "automated preservation checks flagged issues",
        "not_run": "automated preservation check status unavailable",
    }[verification_status]
    verif_ko = {
        "passed": "수치·인용·조건 보존 검사 통과",
        "flagged": "수치·인용·조건 보존 검사 차단/주의",
        "not_run": "보존 검사 결과 미확인",
    }[verification_status]

    metrics_en = (
        f"{len(applied)} applied edit(s), character change rate {rate_percent:.1f}%, "
        f"{verif_en} (source digest {orig_sha or 'n/a'} -> revised digest {cand_sha or 'n/a'})"
    )
    metrics_ko = (
        f"적용 수정 {len(applied)}곳, 실제 글자 변경률 {rate_percent:.1f}%, "
        f"{verif_ko} (원문 해시 {orig_sha or 'n/a'} → 수정본 해시 {cand_sha or 'n/a'})"
    )
    review_en = (
        "The author(s) individually reviewed and approved every edit and take full responsibility "
        "for the accuracy, originality, and integrity of the final manuscript."
        if author_reviewed else
        "Author review of the proposed edits is still required before final submission."
    )
    review_ko = (
        "저자는 모든 수정 제안과 이유를 직접 검토·승인하였으며, 최종 원고의 정확성·독창성·연구윤리에 대한 "
        "전적인 책임을 집니다."
        if author_reviewed else
        "최종 제출 전 저자의 개별 수정 검토와 확인이 필요합니다."
    )

    if tier["level"] == "none_or_deterministic":
        en = (
            f"No generative AI was used on this manuscript. "
            f"Only ClearWrite {__version__} deterministic inspection ({metrics_en}) was run. {review_en}"
        )
        ko = (
            f"본 원고에는 생성형 AI를 사용하지 않았으며, ClearWrite {__version__}의 결정적 검사"
            f"({metrics_ko})만 수행되었습니다. {review_ko}"
        )
    elif tier["level"] == "generative_no_edits":
        en = (
            f"AI-assisted review disclosure ({PRESETS[preset]['venue']}): {tool_en} was used to inspect the draft, "
            f"but zero edits were applied and the original text was retained ({metrics_en}). {review_en}"
        )
        ko = (
            f"AI 보조 검토 공개({PRESETS[preset]['label']}): {tool_ko}으로 초고를 검토하였으나 "
            f"적용된 수정 없이 원문을 그대로 유지하였습니다({metrics_ko}). {review_ko}"
        )
    elif preset == "elsevier":
        en = (
            "Declaration of generative AI and AI-assisted technologies in the writing process: "
            f"During the preparation of this work, the author(s) used {tool_en} solely for "
            f"{tier['scope_en']} ({metrics_en}). No scientific content, data, references, or "
            f"interpretations were generated by AI. {review_en}"
        )
        ko = (
            "생성형 AI 및 AI 보조 기술 활용 선언(Elsevier/Cell Press 형식): "
            f"저자는 원고 작성 과정에서 {tier['scope_ko']} 목적으로만 {tool_ko}을(를) 활용하였습니다"
            f"({metrics_ko}). AI를 통한 새 사실·데이터·참고문헌 생성은 없었습니다. {review_ko}"
        )
    elif preset == "nature":
        en = (
            f"AI-assisted copyediting statement (Springer Nature): The author(s) used {tool_en} "
            f"for {tier['scope_en']} on human-written text ({metrics_en}). No core arguments, "
            f"methods, results, or citations were AI-generated. {review_en}"
        )
        ko = (
            f"AI 보조 언어 교정 공개(Springer Nature 형식): 저자가 직접 작성한 초고에 대해 "
            f"{tier['scope_ko']} 목적으로 {tool_ko}을(를) 사용하였습니다({metrics_ko}). "
            f"핵심 논지·방법·결과·인용은 AI로 생성하지 않았습니다. {review_ko}"
        )
    elif preset == "icmje":
        en = (
            f"AI-assisted technology disclosure (ICMJE/Science): {tool_en} was used exclusively for "
            f"{tier['scope_en']} ({metrics_en}). AI tools are not listed as authors and were not used "
            f"to generate research data, analyses, or references. {review_en}"
        )
        ko = (
            f"AI 보조 기술 활용 공개(ICMJE/Science 형식): 본 원고의 {tier['scope_ko']}을 위해 "
            f"{tool_ko}을(를) 제한적으로 사용하였습니다({metrics_ko}). AI는 저자로 등재되지 않으며 "
            f"연구 데이터·분석·인용 생성에는 사용하지 않았습니다. {review_ko}"
        )
    elif preset == "icml":
        check_sentence_en = (
            "Automated checks confirmed that equations, numbers, and citations matched the original draft."
            if verification_status == "passed" else
            "Because automated preservation checks did not pass cleanly, all technical claims, equations, "
            "numbers, and citations require manual verification against the original draft."
        )
        check_sentence_ko = (
            "자동 보존 검사에서 수식·수치·인용이 원문과 일치함을 확인하였습니다."
            if verification_status == "passed" else
            "자동 보존 검사가 통과되지 않았으므로 모든 기술적 주장·수식·수치·인용을 원문과 직접 대조해야 합니다."
        )
        en = (
            f"LLM / AI Disclosure Statement: The author(s) used {tool_en} strictly for {tier['scope_en']} "
            f"of author-drafted prose ({metrics_en}). {check_sentence_en} {review_en}"
        )
        ko = (
            f"AI 활용 공개문(ICML/ACL/NeurIPS/ACM 형식): 저자가 작성한 원고의 {tier['scope_ko']}에만 "
            f"{tool_ko}을(를) 사용하였습니다({metrics_ko}). {check_sentence_ko} {review_ko}"
        )
    elif preset == "kci":
        en = (
            f"AI Editing Disclosure (NRF/KCI): The author(s) used {tool_en} as an auxiliary tool for "
            f"{tier['scope_en']} ({metrics_en}). {review_en}"
        )
        ko = (
            f"생성형 AI 활용 공개(한국연구재단·KCI 형식): 저자는 본 논문의 {tier['scope_ko']}을 위해 "
            f"{tool_ko}을(를) 보조적으로 활용하였습니다({metrics_ko}). 원고의 연구 내용·데이터·인용은 "
            f"저자가 직접 작성하였으며, {review_ko}"
        )
    elif preset == "gaidet":
        en = (
            f"GAIDeT Declaration — Task delegated: Writing & Language Editing ({tier['en']}). "
            f"Tool: {tool_en}. Edit audit: {metrics_en}. "
            f"Non-delegated tasks: Conceptualization, methodology, data analysis, citations, and final claims. {review_en}"
        )
        ko = (
            f"GAIDeT 위임 선언 — 위임 영역: 문장 윤문 및 언어 교정({tier['ko']}). "
            f"사용 도구: {tool_ko}. 편집 증적: {metrics_ko}. "
            f"미위임 영역: 연구 설계, 방법론, 데이터 분석, 참고문헌, 핵심 주장. {review_ko}"
        )
    else:  # stm
        en = (
            f"STM AI-Use Disclosure — Classification: {tier['en']}. "
            f"Tool: {tool_en}. Audit trail: {metrics_en}. {review_en}"
        )
        ko = (
            f"STM AI 활용 분류 공개 — 등급: {tier['ko']}. "
            f"도구: {tool_ko}. 검수 증적: {metrics_ko}. {review_ko}"
        )

    provenance = {
        "clearwrite_version": __version__,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "backend": backend,
        "model": model_clean,
        "persona": {"id": persona_id, "label": persona_label},
        "stm_level": tier["level"],
        "applied_edits": len(applied),
        "rejected_edits": len(rejected),
        "author_notes": len(notes),
        "change_rate_percent": round(rate_percent, 4),
        "preservation_passed": passed_raw if type(passed_raw) is bool else None,
        "preservation_status": verification_status,
        "author_reviewed": author_reviewed,
        "original_sha256_short": orig_sha,
        "candidate_sha256_short": cand_sha,
    }
    return {
        "schema_version": "1.0",
        "preset": PRESETS[preset],
        "stm_classification": tier,
        "guidance": guide,
        "statement_en": en,
        "statement_ko": ko,
        "provenance": provenance,
        "disclaimer_ko": DISCLAIMER_KO,
        "disclaimer_en": DISCLAIMER_EN,
    }


def list_presets() -> list[dict[str, str]]:
    return list(PRESETS.values())
