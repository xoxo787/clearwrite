# 페르소나 비교 지표

휴리스틱 표현 지표입니다. AI 작성 확률, 사람다움 점수, 품질 증명이 아닙니다. 패턴은 어휘 일치로 세므로 오탐과 누락이 있습니다.

## 예시별 보존·분량

| 예시 | 변형 | 상태 | 적용/제외 | 보존 검사 실패 | 분량 비율 | 표현 지표/1000자 | 문장 길이 CV |
| --- | --- | --- | --- | --- | --- | --- | --- |
| app_update | 원문 | - | - | - | 1.000 | 39.27 | 0.284 |
| app_update | off | blocked | 0/1 | 없음 | 1.0 | 39.27 | 0.284 |
| app_update | offss | edited | 6/0 | 없음 | 0.894 | 10.17 | 0.257 |
| app_update | onv1 | edited | 6/1 | 없음 | 0.906 | 16.72 | 0.328 |
| app_update | on | edited | 10/0 | 없음 | 0.906 | 6.71 | 0.301 |
| blog_garden | 원문 | - | - | - | 1.000 | 42.25 | 0.238 |
| blog_garden | off | edited | 8/0 | 없음 | 0.872 | 6.47 | 0.223 |
| blog_garden | offss | edited | 7/0 | 없음 | 0.878 | 9.65 | 0.212 |
| blog_garden | onv1 | edited | 7/1 | 없음 | 0.882 | 6.39 | 0.237 |
| blog_garden | on | edited | 10/0 | 없음 | 0.9 | 12.46 | 0.258 |
| notice_water | 원문 | - | - | - | 1.000 | 20.2 | 0.285 |
| notice_water | off | blocked | 0/1 | 없음 | 1.0 | 20.2 | 0.285 |
| notice_water | offss | edited | 3/1 | 없음 | 0.936 | 10.79 | 0.292 |
| notice_water | onv1 | edited | 6/1 | 없음 | 0.969 | 6.92 | 0.278 |
| notice_water | on | edited | 6/1 | 없음 | 0.964 | 6.97 | 0.274 |
| story_bus | 원문 | - | - | - | 1.000 | 34.97 | 0.341 |
| story_bus | off | blocked | 0/2 | 없음 | 1.0 | 34.97 | 0.341 |
| story_bus | offss | edited | 4/0 | 없음 | 0.903 | 23.26 | 0.315 |
| story_bus | onv1 | edited | 3/1 | 없음 | 0.926 | 33.96 | 0.357 |
| story_bus | on | edited | 3/1 | 없음 | 0.926 | 33.96 | 0.357 |
| tech_venv | 원문 | - | - | - | 1.000 | 15.62 | 0.157 |
| tech_venv | off | edited | 3/0 | 없음 | 0.94 | 6.64 | 0.175 |
| tech_venv | offss | edited | 3/0 | 없음 | 0.943 | 6.62 | 0.173 |
| tech_venv | onv1 | edited | 4/0 | 없음 | 0.943 | 3.33 | 0.17 |
| tech_venv | on | edited | 4/0 | 없음 | 0.935 | 0.0 | 0.164 |

## 집단 평균

| 집단 | 글 수 | 표현 지표/1000자 | 번역투/1000자 | 명사화 서술/1000자 | 문장 길이 평균 | 문장 길이 CV | 최다 어미 비율 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 예시 원문(AI) | 5 | 30.46 | 9.86 | 5.51 | 36.28 | 0.26 | 0.45 |
| 예시 off | 5 | 21.51 | 7.69 | 4.43 | 34.92 | 0.26 | 0.47 |
| 예시 offss | 5 | 12.1 | 2.68 | 1.38 | 33.02 | 0.25 | 0.49 |
| 예시 onv1 | 5 | 13.46 | 2.85 | 2.03 | 33.5 | 0.27 | 0.45 |
| 예시 on | 5 | 12.02 | 1.51 | 1.37 | 33.56 | 0.27 | 0.47 |
| 코퍼스 human_reference | 2 | 10.21 | 2.96 | 0.0 | 52.35 | 0.44 | 0.46 |
| 코퍼스 human_historical | 2 | 1.71 | 1.71 | 0.0 | 51.55 | 0.73 | 0.31 |
| 코퍼스 ai_generated | 4 | 4.91 | 0.0 | 0.78 | 25.52 | 0.26 | 0.21 |

## 사람 글 출처

- `human_ko_venv` (technical): https://docs.python.org/ko/3.9/tutorial/venv.html — PSF-2.0
- `human_ko_automation` (technical): https://docs.python.org/ko/3.9/tutorial/appetite.html — PSF-2.0
- `human_ko_rain` (fiction): https://ko.wikisource.org/wiki/운수_좋은_날 — Public-domain underlying work; see data/NOTICE.md
- `human_ko_spring` (fiction): https://ko.wikisource.org/wiki/배따라기 — Public-domain underlying work; see data/NOTICE.md
