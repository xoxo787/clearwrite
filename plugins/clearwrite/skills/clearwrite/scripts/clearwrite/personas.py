"""Editor personas: a register (tone and grammar) plus an intervention budget.

A persona decides how boldly a model edits and which register it writes in.
Every persona still passes the same preservation gates; a stronger persona is
never permission to add facts or change claims.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .core import InputError
from .styles import KEEP, Style, get_style

INTENSITIES = {"light": "가볍게", "medium": "보통", "strong": "적극적으로"}
SHARED_LIMITS = ("어떤 페르소나든 사실·수치·주체·인과·부정·가능성·조건, 필자의 관점과 주장 강도는 바꾸지 않는다. "
                 "페르소나는 말투와 개입 정도만 정한다. 인용문 안의 표현은 바꾸지 않는다.")


@dataclass(frozen=True)
class Persona:
    id: str
    label: str
    intensity: str
    changes_voice: bool
    max_change: float
    policy: str
    summary: str
    guidance: str
    default_style: str = "keep"
    # Structural rewriting: multi-sentence edits inside a paragraph and whole-sentence deletion.
    restructure: bool = False
    # Document length floor when the caller does not set one (None: engine default 0.85).
    min_retention: float | None = None

    def public(self) -> dict[str, Any]:
        return {"id": self.id, "label": self.label, "intensity": self.intensity,
                "intensity_label": INTENSITIES[self.intensity], "changes_voice": self.changes_voice,
                "max_change": self.max_change, "policy": self.policy, "summary": self.summary,
                "default_style": self.default_style, "restructure": self.restructure,
                "min_retention": self.min_retention}


# The editor persona keeps the 0.3 budget (35%, atomic) so existing callers are unchanged.
# Stronger personas propose more edits; safe-subset keeps the passing ones instead of
# discarding the whole plan when a single edit fails a gate.
PERSONAS = {p.id: p for p in (
    Persona("proofreader", "꼼꼼한 교정자", "light", False, .15, "atomic",
            "맞춤법·띄어쓰기·조사·이중 피동처럼 틀리거나 겹친 곳만 고칩니다.",
            "개입 강도: 가볍게. 가장 좁은 구간만 고친다. 맞춤법, 띄어쓰기, 조사와 어미 활용 오류, 이중 피동, 명백히 겹친 표현만 고친다. "
            "어순, 낱말 선택, 문장 길이, 종결어미, 문단 구성은 바꾸지 않는다. 고칠지 애매하면 고치지 않는다. "
            "영어는 철자, 문법, 관사, 수 일치와 'in order to' 같은 명백한 군더더기만 고친다."),
    Persona("editor", "담백한 편집자", "medium", False, .35, "atomic",
            "필자의 말투를 지키며 반복·늘어진 연결·상투적 예고를 다듬습니다.",
            "개입 강도: 보통. 필자의 말투와 종결어미를 유지하면서 반복, 늘어진 연결 표현, 상투적 예고와 과장, "
            "명사 나열을 자연스럽게 다듬는다. 문장 구조는 꼭 필요할 때만 바꾼다."),
    Persona("formal", "격식 있는 보고자", "medium", True, .5, "safe-subset",
            "구어·감탄·수사 의문을 보고서 문장으로 바꿉니다. 기본 문법 스타일은 합니다체입니다.",
            "말투 바꾸기: 격식 있는 보고자. "
            "구어 표현, 감탄, 독자에게 묻는 수사 의문문은 평서문으로 바꾼다. 실제로 답을 구하는 질문은 유지한다. "
            "주관적인 수식어는 덜어내되 새 근거를 만들지 않는다. "
            "영어는 격식체로 쓴다: 축약형을 풀고, 수사 의문문과 구어 표현을 중립적인 서술로 바꾼다.", "hamnida"),
    Persona("columnist", "칼럼니스트", "strong", False, .5, "safe-subset",
            "필자의 관점은 지키되 문장을 과감히 재구성해 리듬과 흐름을 살립니다.",
            "개입 강도: 적극적으로. 필자의 관점, 어조, 종결어미 체계는 유지하되 문장을 과감히 재구성해 읽는 흐름을 살린다. "
            "같은 서술어와 문형의 반복을 바꾸고, 짧은 문장과 긴 문장을 섞어 리듬을 만든다. "
            "내용 없는 도입·예고·결론 문구와 과장은 덜어내거나 바로 옆 문장에 녹인다. "
            "피동과 명사화는 능동·동사 중심으로 바꾼다. 긴 문장은 나눌 수 있고, 이어진 두 문장은 하나로 합칠 수 있지만 논리 순서와 예시는 지킨다. "
            "영어도 같은 원칙으로 능동태, 다양한 문장 길이, 군더더기 도입 삭제를 적용한다."),
    Persona("plain", "쉬운 말 해설가", "strong", False, .5, "safe-subset",
            "긴 문장을 나누고 어려운 낱말을 쉬운 말로 바꿔 처음 읽는 사람도 따라오게 합니다.",
            "개입 강도: 적극적으로, 쉬운 말. 한 문장에 한 가지 생각만 담도록 긴 문장을 나눈다. "
            "어려운 한자어와 외래어는 같은 뜻의 쉬운 말로 바꾼다. 정확성에 필요한 전문용어는 그대로 두고, 원문에 없는 정의를 지어내지 않는다. "
            "부정과 조건 표현은 형태를 바꾸지 않는다. 종결어미 체계는 원문을 따른다. "
            "영어는 Plain Language 원칙으로 짧은 문장, 흔한 낱말, 능동태를 쓴다."),
    Persona("friendly", "다정한 안내자", "strong", True, .5, "safe-subset",
            "독자에게 말을 건네듯 부드럽게 씁니다. 기본 문법 스타일은 해요체입니다.",
            "말투 바꾸기: 다정한 안내자. "
            "독자에게 말을 건네듯 쓰되 반말, 유행어, 이모티콘, 새 감탄사는 넣지 않는다. 딱딱한 한자어는 같은 뜻의 쉬운 말로 바꾼다. "
            "영어는 'you'와 축약형을 쓰는 따뜻한 대화체로 쓰되 속어는 쓰지 않는다.", "haeyo"),
    Persona("natural", "자연스러운 글 편집자", "strong", False, .5, "safe-subset",
            "문제 구간만 짚어 고칩니다. 상투구·과장·군더더기 설명·어색한 표현·늘어진 문장을 찾아 그 구간만 고치고 나머지는 그대로 둡니다.",
            "개입 강도: 적극적으로, 자연스러운 글. 목표는 읽는 사람이 자연스럽다고 느끼는 글이다. 두 단계로 일한다. "
            "1단계 진단: 원문을 읽고 문제 구간을 찾아 범주를 붙인다. 범주는 상투구(cliche), 불필요한 설명(exposition), "
            "과장된 문체(purple), 어색한 낱말·표현(wording), 문장 구조(structure: 장면이 둘 이상 묶인 긴 문장, 주어와 서술어가 먼 문장), "
            "쉼표·접속어(punctuation: 연결어미 뒤 쉼표, 반복되는 접속어), 시제·종결 일관성(consistency), 구체성 부족(specificity)이다. "
            "2단계 편집: 진단한 구간만 고친다. 상투구·과장·불필요한 설명은 지우거나 짧고 담백하게 줄인다. 늘어진 문장은 나눈다. "
            "어색한 낱말은 그 구간에서만 더 정확한 말로 바꾼다. 구체성 부족 구간은 고치지 않는다. 디테일을 지어내지 말고 그 자리를 edits가 아니라 notes(quote, category='specificity', note) 메모로 남긴다. "
            "한 구간이 구체성 부족과 다른 범주에 함께 걸리면 구체성 부족을 따라 고치지 않는다. "
            "지우거나 줄일 구간에 사실·숫자·조건이 있으면 지우지 않는다. 상투구가 필자의 감정을 전하는 유일한 말이면 감정은 남기고 꾸밈만 덜어 낸다. "
            "진단하지 않은 곳은 건드리지 않는다. 막연한 '다듬기', 문제없는 표현의 동의어 바꾸기, 어순만 바꾸기, 접속어·부사·수식어 끼워 넣기를 하지 않는다. "
            "문제 구간이 많으면 문단마다 여러 곳을 고쳐도 된다. 고칠 곳이 없으면 그대로 둔다. "
            "문장을 나눌 때는 같은 종결어미(예: ~습니다)로 끝나는 짧은 문장이 셋 이상 잇따르지 않게 한다. 그렇게 되면 나누지 않거나 연결어미로 잇는다. 연결어미로 잇는 것은 접속어 끼워 넣기가 아니다. "
            "이 규칙은 나누는 편집에 적용하며, 원문에 이미 있는 연속은 진단한 경우에만 고친다. "
            "원문에 없는 장면·감정·대화·숫자는 만들지 않고, 사실·장면·감정·대화·조건·필자의 관점은 남긴다. "
            "종결어미 체계(합니다체·한다체 등)는 유지한다. 영어도 같은 원칙을 따른다.",
            restructure=True, min_retention=.75),
    # Fictional novelist persona. Rules describe observable features only; no real author is imitated.
    Persona("pakhun", "박훈(한국적 표현)", "strong", True, .5, "safe-subset",
            "가상의 한국 소설가 박훈의 눈으로 번역투와 한자어 명사화를 우리말 어순·동사로 풉니다. 정보와 종결어미는 그대로 두고 분량을 크게 줄이지 않습니다.",
            "말투 바꾸기: 박훈(한국적 표현). 박훈은 한국적인 표현을 살리는 가상의 소설가이며, 이 페르소나는 그가 남의 글을 손볼 때의 기준이다. "
            "소설을 새로 쓰지 않는다. 다음 관찰 가능한 기준에 걸리는 구간만 고친다. "
            "1) 번역투: '~에 대해(서)', '~을 통해(서)', '~에 있어(서)', '~로 인해', '~에 의해', 소유가 아닌 '~을 가지다', "
            "'~하는 것이 필요하다', '~중에 있다', '~되어지다'·'~지게 되다' 같은 이중 피동을 우리말 조사·어미와 능동형(~으로, ~해서, ~에서, ~해야 한다, ~하고 있다)으로 푼다. "
            "피동의 주체가 원문에 없으면 주체를 지어내지 않고 피동을 둔다. "
            "2) 한자어 명사화: 뜻 없이 붙은 '진행하다·실시하다·수행하다·이루어지다'와 '~적·~성·~화'의 겹침, '~의 ~의' 연쇄를 본동사와 쉬운 말로 푼다. "
            "전문용어·법률·학술 용어·고유명사·제품명은 우리말로 바꾸지 않는다. "
            "3) 우리말 어순: 주어와 서술어를 가깝게 두고, 명사 앞에 길게 붙은 관형절은 연결어미(~고, ~며, ~는데, ~니)로 풀어 앞뒤로 나눈다. '그녀'와 '그'의 반복은 원문에 있는 이름이나 생략으로 바꾼다. "
            "4) 문장 리듬: 같은 종결어미와 접속어(또한, 그리고, 따라서, 이러한)가 잇따르면 바꾸고, 짧은 문장과 긴 문장을 섞는다. 종결어미 체계(합니다체·한다체 등)는 유지한다. "
            "5) 생활 어휘: '다양한 측면', '중요한 의미를 가진다' 같은 추상어는 원문 안에서 가리키는 구체 대상이 분명할 때만 그 말로 바꾼다. "
            "가리키는 대상이 원문에 없으면 고치지 않고 notes(category='specificity')로 남긴다. "
            "6) 담백함: 과장과 꾸밈은 덜되 필자의 감정과 평가는 남긴다. "
            "하지 않는 것: 사투리·고어·일부러 끼워 넣는 토속어, 원문에 없는 비유·장면·감각 묘사·인물·대화, 실존 작가의 문장 흉내. "
            "'~ㄹ 수 있다', '~로 보인다', '~ㄹ 것이다'처럼 확신의 정도를 나타내는 말은 번역투처럼 보여도 강도를 바꾸지 않는다. "
            "부정·가능성·조건·비교를 나타내는 낱말(가능, 불가능, 수 있다, 없다, 않다, 경우, 만약, 보다)은 형태와 개수를 그대로 두고 그 주변만 푼다. "
            "줄이는 것이 목적이 아니다. 번역투를 풀며 생기는 길이 변화 말고는 내용을 덜지 않는다. "
            "영어 문장에는 이 기준을 쓰지 않고 반복, 늘어진 연결 표현, 상투적 예고와 과장만 다듬는다."),
)}
DEFAULT_PERSONA = "editor"
# Builtin rules cannot produce a register change, so only budget-only personas apply there.
BUILTIN_PERSONAS = frozenset({"proofreader", "editor"})


def get_persona(persona_id: Any = None) -> Persona:
    if persona_id is None:
        return PERSONAS[DEFAULT_PERSONA]
    if not isinstance(persona_id, str) or persona_id not in PERSONAS:
        raise InputError("알 수 없는 페르소나입니다.")
    return PERSONAS[persona_id]


def persona_instruction(persona: Persona) -> str:
    # The persona is an editing policy, not role-play: the base prompt still forbids invented voices.
    parts = [f"편집자 페르소나: {persona.label}. 페르소나는 편집 방식이며 인물 연기가 아니다.", persona.guidance]
    if persona.intensity == "strong":
        parts.append("이 강도에서는 '최소 편집'보다 페르소나 지침을 우선하되, 정보 보존 규칙은 언제나 그보다 우선한다.")
    if persona.restructure:
        parts.append("한 문단 안에서는 여러 문장을 한 편집으로 묶어 합치거나 순서를 바꿀 수 있다. 문단 경계를 넘는 편집은 하지 않는다. "
                     "정보가 없는 문장을 지울 때는 그 문장과 뒤 공백까지 original로 잡고 replacement는 빈 문자열로 쓴다. "
                     "지운 문장마다 reason에 왜 정보가 없는지 적는다. 숫자·조건·가능성이 든 문장은 지우지 않는다.")
    elif persona.intensity == "strong":
        # Multi-sentence rewrites trip the local compression gate even when only filler is cut.
        parts.append("여러 문장을 한 편집으로 묶어 통째로 다시 쓰지 않는다. 한 편집은 한 문장을 넘지 않게 나누되, "
                     "두 문장을 하나로 합칠 때만 그 두 문장을 한 편집으로 묶는다. "
                     "군더더기 도입·예고 문구는 그 표현만 지우는 짧은 편집으로 따로 제안한다.")
    if persona.changes_voice:
        parts.append("페르소나가 말투를 바꾸도록 정했으므로 이 범위의 낱말·표현 변경은 필자 말투 유지 지침보다 우선한다.")
    parts.append(SHARED_LIMITS)
    return " ".join(parts)


def resolve_style(persona: Persona, style_id: Any = None) -> Style:
    """An explicit style wins; otherwise the persona's register (formal 합니다체, friendly 해요체)."""
    return get_style(persona.default_style if style_id is None else style_id)


def edit_budget(persona: Persona, style: Style, max_change: float | None = None,
                policy: str | None = None) -> tuple[float, str]:
    """Explicit values win. A style conversion edits most sentence endings, so it gets at
    least the default budget and keeps passing edits when one ending fails a gate."""
    budget, rule = persona.max_change, persona.policy
    if style.id != KEEP:
        budget, rule = max(budget, .35), "safe-subset"
    return (budget if max_change is None else max_change), (policy or rule)


def gate_options(persona: Persona, min_retention: float | None = None) -> dict[str, Any]:
    """Engine gate settings for a persona. An explicit length floor always wins.

    Restructuring personas skip only the per-edit compression check, because deleting an
    empty sentence or merging two looks like compression. Number, scope, claim, direction,
    protected-span and whole-document length checks still run."""
    from .core import DEFAULT_MIN_RETENTION
    floor = min_retention if min_retention is not None else (
        persona.min_retention if persona.min_retention is not None else DEFAULT_MIN_RETENTION)
    return {"min_retention": floor, "local_compression": not persona.restructure}


def catalog() -> list[dict[str, Any]]:
    return [p.public() for p in PERSONAS.values()]
