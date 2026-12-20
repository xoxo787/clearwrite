# 페르소나 비교 지표

휴리스틱 표현 지표입니다. AI 작성 확률, 사람다움 점수, 품질 증명이 아닙니다. 패턴은 어휘 일치로 세므로 오탐과 누락이 있습니다.

## 예시별 보존·분량

| 예시 | 변형 | 상태 | 적용/제외 | 보존 검사 실패 | 분량 비율 | 표현 지표/1000자 | 문장 길이 CV |
| --- | --- | --- | --- | --- | --- | --- | --- |
| app_update | 원문 | - | - | - | 1.000 | 42.3 | 0.284 |
| app_update | off | blocked | 0/1 | 없음 | 1.0 | 42.3 | 0.284 |
| app_update | offss | edited | 6/0 | 없음 | 0.894 | 13.56 | 0.257 |
| app_update | onv1 | edited | 6/1 | 없음 | 0.906 | 20.07 | 0.328 |
| app_update | on | edited | 10/0 | 없음 | 0.906 | 10.07 | 0.301 |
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
| 예시 원문(AI) | 5 | 31.07 | 9.86 | 5.51 | 36.28 | 0.26 | 0.45 |
| 예시 off | 5 | 22.12 | 7.69 | 4.43 | 34.92 | 0.26 | 0.47 |
| 예시 offss | 5 | 12.78 | 2.68 | 1.38 | 33.02 | 0.25 | 0.49 |
| 예시 onv1 | 5 | 14.13 | 2.85 | 2.03 | 33.5 | 0.27 | 0.45 |
| 예시 on | 5 | 12.69 | 1.51 | 1.37 | 33.56 | 0.27 | 0.47 |
| 코퍼스 human_reference | 2 | 10.21 | 2.96 | 0.0 | 52.35 | 0.44 | 0.46 |
| 코퍼스 human_historical | 2 | 3.02 | 1.71 | 0.0 | 51.55 | 0.73 | 0.31 |
| 코퍼스 ai_generated | 4 | 4.91 | 0.0 | 0.78 | 25.52 | 0.26 | 0.21 |

## 사람 글 출처

- `human_ko_venv` (technical): https://docs.python.org/ko/3.9/tutorial/venv.html — PSF-2.0
- `human_ko_automation` (technical): https://docs.python.org/ko/3.9/tutorial/appetite.html — PSF-2.0
- `human_ko_rain` (fiction): https://ko.wikisource.org/wiki/운수_좋은_날 — Public-domain underlying work; see data/NOTICE.md
- `human_ko_spring` (fiction): https://ko.wikisource.org/wiki/배따라기 — Public-domain underlying work; see data/NOTICE.md

## 외부 사람 글과 비교

원문은 저장소 밖에만 두었습니다. 아래에는 지표, 발췌문 SHA-256, 출처만 남깁니다.

### 전체 발췌(약 1,000자)

| 집단 | 글 수 | 번역투/1000자 | 명사화 서술/1000자 | 문장 길이 평균 | 문장 길이 CV | 이웃 문장 길이 변화 | 짧은 문장 비율(≤15자) | 긴 문장 비율(≥60자) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 예시 원문(AI) | 5 | 9.86 | 5.51 | 36.28 | 0.26 | 0.31 | 0.0 | 0.03 |
| 예시 off | 5 | 7.69 | 4.43 | 34.92 | 0.26 | 0.3 | 0.0 | 0.03 |
| 예시 offss | 5 | 2.68 | 1.38 | 33.02 | 0.25 | 0.3 | 0.0 | 0.0 |
| 예시 onv1 | 5 | 2.85 | 2.03 | 33.5 | 0.27 | 0.33 | 0.03 | 0.0 |
| 예시 on | 5 | 1.51 | 1.37 | 33.56 | 0.27 | 0.33 | 0.0 | 0.0 |
| 사람(essay) | 3 | 0.94 | 0.0 | 38.83 | 0.62 | 0.65 | 0.24 | 0.22 |
| 사람(fiction) | 3 | 0.0 | 0.0 | 30.4 | 0.66 | 0.64 | 0.26 | 0.07 |
| 사람(column) | 1 | 0.0 | 0.0 | 44.7 | 0.81 | 0.52 | 0.33 | 0.4 |
| 사람(news) | 2 | 2.01 | 0.0 | 50.4 | 0.5 | 0.58 | 0.06 | 0.34 |
| 사람 합계 | 9 | 0.76 | 0.0 | 39.24 | 0.63 | 0.62 | 0.22 | 0.22 |

### 길이를 맞춘 비교(모든 글을 앞쪽 문장부터 공백 제외 330자 이상까지)

| 집단 | 글 수 | 번역투/1000자 | 명사화 서술/1000자 | 문장 길이 평균 | 문장 길이 CV | 이웃 문장 길이 변화 | 짧은 문장 비율(≤15자) | 긴 문장 비율(≥60자) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 예시 원문(AI) | 5 | 9.86 | 5.51 | 36.28 | 0.26 | 0.31 | 0.0 | 0.03 |
| 예시 off | 5 | 7.69 | 4.43 | 34.92 | 0.26 | 0.3 | 0.0 | 0.03 |
| 예시 offss | 5 | 2.68 | 1.38 | 33.02 | 0.25 | 0.3 | 0.0 | 0.0 |
| 예시 onv1 | 5 | 2.85 | 2.03 | 33.5 | 0.27 | 0.33 | 0.03 | 0.0 |
| 예시 on | 5 | 1.51 | 1.37 | 33.56 | 0.27 | 0.33 | 0.0 | 0.0 |
| 사람(essay) | 3 | 0.0 | 0.0 | 41.73 | 0.62 | 0.77 | 0.22 | 0.18 |
| 사람(fiction) | 3 | 0.0 | 0.0 | 40.17 | 0.62 | 0.65 | 0.18 | 0.14 |
| 사람(column) | 1 | 0.0 | 0.0 | 66.7 | 0.4 | 0.54 | 0.0 | 0.67 |
| 사람(news) | 2 | 2.98 | 0.0 | 49.1 | 0.36 | 0.48 | 0.06 | 0.44 |
| 사람 합계 | 9 | 0.66 | 0.0 | 45.62 | 0.54 | 0.64 | 0.15 | 0.28 |

### 글별 지표(전체 발췌)

| id | 갈래 | 공백 제외 글자 | 문장 수 | 번역투/1000자 | 문장 길이 평균 | 문장 길이 CV | 이웃 변화 | SHA-256(앞 12자) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| h_essay_leaves | essay | 1046 | 28 | 0.96 | 37.4 | 0.741 | 0.76 | 2e064fb38f46 |
| h_essay_moon | essay | 658 | 12 | 0.0 | 54.8 | 0.538 | 0.567 | 4d0b531491f4 |
| h_essay_ennui | essay | 1068 | 44 | 1.87 | 24.3 | 0.572 | 0.628 | 14029b7ac6a6 |
| h_fiction_camellia | fiction | 1173 | 43 | 0.0 | 27.3 | 0.537 | 0.498 | 6cf46027ba2c |
| h_fiction_buckwheat | fiction | 1044 | 44 | 0.0 | 23.7 | 0.655 | 0.575 | 849751010c83 |
| h_fiction_readymade | fiction | 1006 | 25 | 0.0 | 40.2 | 0.789 | 0.843 | f2b1c049e129 |
| h_column_editorial | column | 671 | 15 | 0.0 | 44.7 | 0.805 | 0.516 | b7ec63e3092c |
| h_news_policy | news | 936 | 16 | 1.07 | 58.5 | 0.386 | 0.424 | 5f4bb6c5ff7f |
| h_news_reporter | news | 1016 | 24 | 2.95 | 42.3 | 0.617 | 0.734 | 0c4a3d51d03e |

### 출처

- `h_essay_leaves`: 이효석, 「낙엽을 태우면서」(1938). https://ko.wikisource.org/wiki/낙엽을_태우면서 — Public domain (author d. 1942); Wikisource transcription
- `h_essay_moon`: 나도향, 「그믐달」(1925). https://ko.wikisource.org/wiki/그믐달_(나도향) — Public domain (author d. 1926); Wikisource transcription
- `h_essay_ennui`: 이상, 「권태」(1937). https://ko.wikisource.org/wiki/권태 — Public domain (author d. 1937); Wikisource transcription
- `h_fiction_camellia`: 김유정, 「동백꽃」(1936). https://ko.wikisource.org/wiki/동백꽃 — Public domain (author d. 1937); Wikisource transcription
- `h_fiction_buckwheat`: 이효석, 「메밀꽃 필 무렵」(1936). https://ko.wikisource.org/wiki/메밀꽃_필_무렵 — Public domain (author d. 1942); Wikisource transcription
- `h_fiction_readymade`: 채만식, 「레디메이드 인생」(1934). https://ko.wikisource.org/wiki/레디메이드_인생 — Public domain (author d. 1950); Wikisource transcription
- `h_column_editorial`: 장지연 (원문 1905); 현대어 역은 위키문헌 기여자, 「시일야방성대곡 (현대어 역)」(1905). https://ko.wikisource.org/wiki/시일야방성대곡 — Original public domain; modern translation by Wikisource contributors, CC BY-SA 4.0
- `h_news_policy`: 대한민국 정책브리핑(보건복지부 자료), 「이달 21일부터 모바일 장애인등록증으로 하이패스 통행료 감면」(2026). https://www.korea.kr/news/policyNewsView.do?newsId=148978228 — KOGL Type 1 (공공누리 제1유형, text only); source: 대한민국 정책브리핑
- `h_news_reporter`: 정책기자단 한유민, 「저작권 없는 '공공누리' 제도, 이제부터 제0유형은 출처표시 없이 활용」(2026). https://www.korea.kr/news/reporterView.do?newsId=148959377 — KOGL Type 1 (공공누리 제1유형, text only); source: 대한민국 정책브리핑
