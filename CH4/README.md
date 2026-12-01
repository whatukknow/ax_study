# CH4. RAG 통합 시스템 구축 및 정량 평가

FastAPI + LangChain + PGVector 기반 RAG 시스템 (사내 규정 챗봇 / 하이브리드 상품 추천 / RAGAS 정량 평가).

## 실행

```bash
cp .env.example .env            # OPENAI_API_KEY 입력
docker compose up -d            # pgvector/pgvector:pg16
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

## 1. 공통 인프라

### lifespan 초기화 로그 (`docs/server_start.log`)
```
2026-12-01 10:53:44,553 | INFO    | lifespan | === 서버 시작: lifespan 초기화 ===
2026-12-01 10:53:44,553 | INFO    | src.bootstrap | 샘플 파일 준비 완료 (신규 생성: 없음)
...
2026-12-01 10:53:57,156 | INFO    | lifespan | === 초기화 완료: 요청 수신 준비 ===
```
> 위 로그는 DB 미기동 상태에서 캡처되어 컬렉션 초기화 WARNING이 포함되어 있습니다. DB 기동 후 로그(`PGVector 컬렉션 초기화 완료`) 캡처: `docs/images/lifespan.png` (TODO)

### 422 검증 실패 → APIResponse.fail (`docs/422_response.json`)
`POST /v1/chatbot/ask` 에 `{}` 전송:
```json
{"success":false,"data":null,"error":{"code":"VALIDATION_ERROR","message":"요청 값이 올바르지 않습니다.","details":[{"field":"question","message":"Field required","type":"missing"}]}}
```

## 2. 사내 규정 챗봇
- `POST /v1/chatbot/chunks/preview` — small/large chunk_size 비교
- `POST /v1/chatbot/documents/index` — SHA-256 해시 대조 증분 인덱싱 (ID: `{doc_id}_{chunk_index}_{hash[:8]}`), 2차 호출 시 `skipped_chunks`
- `POST /v1/chatbot/ask` — 부서 Pre-filter + score_threshold + `with_structured_output(CitedAnswerOutput)`, 실제 인용 번호만 출처로 반환

캡처 (TODO: DB/API 키 환경에서 실행 후 `docs/images/`에 추가)

## 3. 하이브리드 상품 추천
- `POST /v1/recommend/catalog/sync` — 1,000건 / 100건 배치 / 중복 스킵
- `POST /v1/recommend/search/hybrid` — 모델코드 토크나이저 + BM25Okapi + PGVector 코사인 + 가중치 RRF
- `POST /v1/recommend/personalized` — 활동 로그 Query Rewrite(키워드/시맨틱) + 2단계 Re-ranking

캡처 (TODO)

## 4. RAGAS 평가
- `GET /v1/evaluations/dataset`, `POST /v1/evaluations/run`, `POST /v1/evaluations/regression`
- 실패 진단: `RETRIEVAL_FAILURE`(Recall↓) / `RANKING_FAILURE`(Precision↓) / `HALLUCINATION`(Faithfulness↓) / `ANSWER_OFF_TOPIC`(Relevancy↓)

캡처 (TODO)
