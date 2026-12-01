# CH4. RAG 통합 시스템 구축 및 정량 평가

FastAPI + LangChain + PGVector 기반 RAG 시스템 (사내 규정 챗봇 / 하이브리드 상품 추천 / RAGAS 정량 평가).

## 실행

```bash
cp .env.example .env            # OPENAI_API_KEY, DB_* 입력
# DB: pgvector가 켜진 PostgreSQL이면 무엇이든 가능
#  - Docker:   docker compose up -d   (pgvector/pgvector:pg16)
#  - Supabase: Database > Extensions 에서 vector 활성화 후, Session pooler 접속 정보를 .env의 DB_* 에 입력
uv sync                         # package = false
uv run uvicorn src.main:app --reload
# Swagger UI: http://localhost:8000/docs
```

## 구조

```
shared/core/   config.py, logger.py, vector_store.py(팩토리), schemas.py(APIResponse[T]),
               exceptions.py, exception_handlers.py
src/main.py    lifespan (샘플 파일 생성 + PGVector 컬렉션 초기화)
src/chatbot/   사내 규정 챗봇   /v1/chatbot/*
src/recommend/ 하이브리드 추천  /v1/recommend/*
src/evaluation/ RAGAS 평가      /v1/evaluations/*
```

설계 포인트
- `get_llm()/get_embeddings()/get_vector_store()/get_raw_db_connection()`은 `BaseChatModel / Embeddings / VectorStore / DBConnection(Protocol)` 추상 타입을 반환 → 환경변수(`LLM_PROVIDER`, `VECTOR_BACKEND` 등)만으로 교체 가능.
- 예외 3단계: 비즈니스(`SharedException`) / 검증(`RequestValidationError`→422, 필드별) / 시스템(500) 모두 `APIResponse.fail` 포맷.
- `ragas`는 0.2.x로 고정 (최신 버전은 Windows에서 `scikit-network` C++ 빌드 필요). RAGAS 내부 vertexai 참조는 stub 패치 (`ragas_runner.py`).

## 실행 환경 메모
- LLM: `LLM_MODEL=gpt-6-luna` (`.env`에서 교체 가능, 코드 기본값은 gpt-5-mini + reasoning_effort="low"). 추론 모델은 `temperature` 제약이 있어 RAGAS judge 호출 시 payload에서 제거하는 패치를 적용했습니다(`ragas_runner._judge_llm`).
- DB: Supabase(PostgreSQL + pgvector, Session pooler). 아래 결과는 모두 실제 호출 결과입니다(이미지 캡처 대신 텍스트 로그로 첨부).

## 1. 공통 인프라

### lifespan 초기화 로그 (`docs/server_start.log`)
```
INFO:     Started server process [39812]
INFO:     Waiting for application startup.
2026-12-01 11:22:15,816 | INFO    | lifespan | === 서버 시작: lifespan 초기화 ===
2026-12-01 11:22:15,817 | INFO    | src.bootstrap | 샘플 파일 준비 완료 (신규 생성: 없음)
2026-12-01 11:22:24,018 | INFO    | src.bootstrap | PGVector 컬렉션 초기화 완료: company_policies
2026-12-01 11:22:31,410 | INFO    | src.bootstrap | PGVector 컬렉션 초기화 완료: korean_products
2026-12-01 11:22:31,410 | INFO    | lifespan | === 초기화 완료: 요청 수신 준비 ===
INFO:     Application startup complete.
INFO:     Uvicorn running on http://127.0.0.1:8004 (Press CTRL+C to quit)
```

### 422 검증 실패 → APIResponse.fail (`docs/422_response.json`)
`POST /v1/chatbot/ask` 에 `{}` 전송:
```json
{"success":false,"data":null,"error":{"code":"VALIDATION_ERROR","message":"요청 값이 올바르지 않습니다.","details":[{"field":"question","message":"Field required","type":"missing"}]}}
```

## 2. 사내 규정 챗봇
- `POST /v1/chatbot/chunks/preview` — small/large chunk_size 비교
- `POST /v1/chatbot/documents/index` — SHA-256 해시 대조 증분 인덱싱 (ID: `{doc_id}_{chunk_index}_{hash[:8]}`)
- `POST /v1/chatbot/ask` — 부서 Pre-filter + score_threshold + `with_structured_output(CitedAnswerOutput)`

**청킹 프리뷰** (`/v1/chatbot/chunks/preview`)
```
hr_leave.txt: small(chunk_size=100) → 6개, large(chunk_size=400) → 2개
```
![chunks preview](docs/images/preview.png)


**증분 인덱싱 1차 호출** → 9건 적재
```json
{"total_chunks":9,"indexed_chunks":9,"skipped_chunks":0,"indexed_ids":["hr_leave_0_7b5863b4","hr_leave_1_a0356968","hr_leave_2_cd1a86e3","ga_expense_0_68c472aa", "..."]}
```
**2차 호출** → 전부 스킵 (`skipped_chunks: 9`)
![index 2차 호출](docs/images/index-2nd.png)
```json
{"total_chunks":9,"indexed_chunks":0,"skipped_chunks":9,"indexed_ids":[]}
```
**출처 표기 질의응답** (`question="연차는 며칠인가요?", department="인사팀"`)
```json
{"answer":"1년간 80% 이상 출근한 직원은 연차휴가 15일을 받으며, 3년 이상 근속하면 2년마다 1일씩 가산되어 최대 25일까지 받을 수 있습니다.[1]",
 "sources":[{"number":1,"doc_id":"hr_leave","title":"연차휴가 규정","department":"인사팀","chunk_index":0,"source":"hr_leave.txt"}]}
```
![ask 실행 결과](docs/images/ask.png)

**근거 없는 질문** (`"회사 주차장 위치는 어디인가요?"`) → 추측 없이 고별 문구 + `sources: []`
```json
{"answer":"죄송합니다. 제공된 사내 규정에서 해당 질문에 대한 근거를 찾을 수 없습니다. 담당 부서에 문의해 주세요.","sources":[]}
```

## 3. 하이브리드 상품 추천
- `POST /v1/recommend/catalog/sync` — 1,000건 / 100건 배치 / 중복 스킵
- `POST /v1/recommend/search/hybrid` — 모델코드 토크나이저 + BM25Okapi + PGVector 코사인 + 가중치 RRF
- `POST /v1/recommend/personalized` — 활동 로그 Query Rewrite(키워드/시맨틱) + 2단계 Re-ranking

**카탈로그 동기화** 1차 / 2차
```json
{"total":1000,"inserted":1000,"skipped":0,"batches":10}
{"total":1000,"inserted":0,"skipped":1000,"batches":0}
```
![catalog sync 2차](docs/images/sync-2nd.png)

**모델코드 검색** (`query="16ZD90SP-KR2267"`) → 1위 `16ZD90SP-KR2267` (rrf 0.0325), 2위 `16ZD90SP-KR9227` (0.0283)
![hybrid 검색](docs/images/hybrid.png)

**개인화 추천** (검색어: "가벼운 노트북", "RTX 4060 노트북", 클릭 P0427, 예산 250만원)
```
keyword_query : LG전자 16ZD90SP-KR2267 가벼운 노트북 RTX 4060 250만원 이하
semantic_query: 250만원 이하에서 가볍게 휴대할 수 있고 RTX 4060을 탑재한 노트북을 찾고 있으며, ...
1위 삼성전자 노트북 16ZD90SP-KR5592 | CPU 인텔 코어 울트라5 / GPU RTX 4060 / RAM 32GB / 저장공간 1TB
   사유: 'RTX 4060 노트북' 검색에 정확히 맞고, 클릭한 LG 모델과 같은 16ZD90SP 계열이며 예산 250만원 이내 ...
```
![personalized](docs/images/personalized.png)

## 4. RAGAS 평가
- `GET /v1/evaluations/dataset`, `POST /v1/evaluations/run`, `POST /v1/evaluations/regression`
- 실패 진단: `RETRIEVAL_FAILURE`(Recall↓) / `RANKING_FAILURE`(Precision↓) / `HALLUCINATION`(Faithfulness↓) / `ANSWER_OFF_TOPIC`(Relevancy↓) / `EVALUATION_ERROR`(전 지표 결측)
- 회귀 통과 기준: 평균 개선폭 > 0 이고 어떤 지표도 0.1을 넘어 하락하지 않을 것. 두 파이프라인은 RAGAS 이벤트 루프 충돌 방지를 위해 순차 실행.

**Golden QA 조회** (`GET /v1/evaluations/dataset`, 10건)
```
- [exact_keyword] 15S-FQ5-KR0613 모델의 가격과 사양을 알려줘
- [exact_keyword] 14Z90S-KR6326 모델의 가격과 사양을 알려줘
- [exact_keyword] 16ZD90SP-KR8992 모델의 가격과 사양을 알려줘
- [exact_keyword] 15NT950-KR8179 모델의 가격과 사양을 알려줘
- [single_hop] 삼성전자 노트북 NT960XFG-KR8540의 CPU와 RAM은 무엇인가요?
- [single_hop] ASUS 노트북 15S-FQ5-KR1166의 CPU와 RAM은 무엇인가요?
- [single_hop] 레노버 노트북 15NT950-KR9385의 CPU와 RAM은 무엇인가요?
- [multi_hop] GU605MI-KR8697와 14Z90S-KR7488 중 더 저렴한 모델은 무엇이고 가격은 얼마인가요?
- [multi_hop] 82XV00-KR8182와 NT960XFG-KR6906 중 더 저렴한 모델은 무엇이고 가격은 얼마인가요?
- [multi_hop] 14Z90S-KR1517와 15S-FQ5-KR6079 중 더 저렴한 모델은 무엇이고 가격은 얼마인가요?
```

**Golden QA 조회 이미지**
![dataset](docs/images/dataset.png)

**vector_only 실행 (limit=3) — RETRIEVAL_FAILURE 진단** (`docs/run_vector_only_summary.json`)
![run vector_only](docs/images/run-vector-only.png)

```json
{
  "mode": "vector_only",
  "sample_count": 3,
  "average": {
    "context_precision": 0.3333,
    "context_recall": 0.0,
    "faithfulness": 1.0,
    "answer_relevancy": 0.2921
  },
  "overall_diagnosis": {
    "failure_type": "RETRIEVAL_FAILURE",
    "reasons": [
      "context_recall 0.00 < 0.6: 정답 근거가 1차 검색에서 누락됨",
      "context_precision 0.33 < 0.6: 관련 문서가 하위 순위로 밀림",
      "answer_relevancy 0.29 < 0.7: 질문과 답변의 관련성 낮음"
    ],
    "prescription": [
      "BM25 가중치를 높여 모델코드/키워드 매칭 강화",
      "카테고리·예산 등 메타데이터 Pre-filtering 적용",
      "top_k 확대 및 청킹/문서 구성 점검",
      "2단계 Re-ranking(LLM/Cross-encoder) 도입",
      "RRF 가중치 및 상위 k 재조정",
      "질의 변환(Query Rewrite) 적용",
      "답변 형식/질문 의도 반영 프롬프트 개선"
    ]
  }
}
```
**회귀 검증 (Golden QA 10건) — regression_passed: true** (`docs/regression_summary.json`)
![regression 실행 결과](docs/images/regression.png)
> 위 이미지는 실제 API 응답 본문을 렌더링한 화면입니다(Swagger 화면 캡처 아님).

```json
{
  "baseline_vector_only": {
    "context_precision": 0.3167,
    "context_recall": 0.3,
    "faithfulness": 1.0,
    "answer_relevancy": 0.1705
  },
  "improved_hybrid_rerank": {
    "context_precision": 0.7389,
    "context_recall": 0.6,
    "faithfulness": 1.0,
    "answer_relevancy": 0.4072
  },
  "improvement_delta": {
    "context_precision": 0.4222,
    "context_recall": 0.3,
    "faithfulness": 0.0,
    "answer_relevancy": 0.2367
  },
  "mean_delta": 0.2397,
  "regression_passed": true
}
```
