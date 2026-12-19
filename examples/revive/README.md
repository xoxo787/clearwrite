# 살리기(revive) 켬·끔 예시

입력 세 편은 모두 AI 문체 초안입니다(`--source ai`, 소설가 동동 목소리).

| 파일 | 글 종류 | 출처 |
| --- | --- | --- |
| `blog_garden.txt` | 블로그(약하게) | `examples/woorimal/blog_garden.txt`와 같은 글. 이 저장소에서 직접 쓴 예시 |
| `essay_walk.txt` | 에세이(강하게) | 이 저장소에서 직접 쓴 예시 |
| `fiction_bus.txt` | 소설(강하게) | `examples/woorimal/story_bus.txt`와 같은 글. 이 저장소에서 직접 쓴 예시 |

- 끔: 원문 그대로입니다(살리기 강도 off는 모델을 부르지 않습니다).
- 켬: `<id>.revive.json`(검수 JSON), `<id>.review.txt`(덧붙임을 `⟦+N⟧…⟦/+N⟧`로 표시한 검토본).
- 다듬기 비교: 블로그와 소설은 `examples/woorimal/<id>.on.txt`(우리말 편집자)와 나란히 봅니다.
- `before-rhythm/`: 리듬 규칙을 넣기 전 실행 기록입니다(2026-12-19 3차 실행). **이름 변경 안내**: 이 기록에는 당시 임시 이름 박훈과 id `pakhun`이 남아 있습니다. 실행 기록이라 고치지 않았습니다. 지금 이름은 동동(`dongdong`)입니다.
- 이 폴더의 `<id>.revive.json`은 리듬 규칙만 넣은 지시(긴 필자 논평 허용 전)로 한 번 돌린 기록입니다. 긴 논평 허용 뒤의 반복 실행 30회는 지표만 `reports/revive/revive_repeat.{md,json}`에 남겼습니다.
- 실행 기록과 지표 표는 `reports/revive/`에 있습니다. 덧붙임은 아무것도 확정하지 않았습니다.
