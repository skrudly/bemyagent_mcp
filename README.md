# 근거 검증 전화 응대 MCP

통화 상담에서 나온 안내가 **등록된 문서(정책·약관·메뉴판 등)와 맞는지** 근거 인용과 함께 검증하는 범용 MCP 서버입니다. 도메인(쇼핑몰, 카페, 임대 …)은 문서 팩으로 갈아 끼우며, 엔진 코드는 도메인을 모릅니다. 모델을 호출하지 않아서 같은 입력이면 같은 출력과 같은 `trace_id`가 나옵니다.

## 엔진이 일반 규칙으로 하는 일
- **수치 대조**: 금액·기간·시각·비율·개수·배수 등을 단위별로 정규화해 문서의 같은 맥락의 수치와 비교
- **판(版) 비교**: 같은 문서군의 이전 판과 문장을 정렬해 `OUTDATED_VERSION`(옛 값을 말함)과 달라진 값 목록을 만듦
- **조건 누락**: 규칙 문장의 "다만·예외"를 상대가 함께 안내했는지 확인 → `MISSING_CONDITION`
- **표(레코드) ↔ 규칙 연결**: 표의 속성값(예: 구분=주문 제작)이 규칙 문장에 나오면 그 규칙을 적용
- **확인 필요 값**: 표에 "확인 필요"인 칸을 단정하면 `UNSAFE_CLAIM`
- **문서에 없는 말**: 앞으로의 변경·근거 없는 수치는 `NO_EVIDENCE`/`UNCONFIRMED_AS_FACT`

## 문서 팩
`data/packs/<kb_id>/` 아래 `.md` 파일과 선택적 `pack.json`(동의어, 표의 속성 별칭). 문단 형식: `[문서ID | 판 | 시행일 YYYY-MM-DD] 본문`. `제N조(제목)` 조문과 `키 값 | 키 값` 표 한 줄 레코드를 읽습니다.
포함된 팩: `shop`(가상 쇼핑몰 CS), `cafe`(가상 카페). 실행 중에도 `ingest_docs`로 새 문서를 등록할 수 있습니다(`tests/test_ingest.py`가 임대 안내 예시로 검증).

## 도구
`list_kbs` · `ingest_docs` · `search_docs` · `answer_with_evidence` · `check_utterance` · `review_call` · `compare_versions` · `call_summary_sms` · `handoff_memo`

- **미확정 개편안**: 문서 머리표에 `| 미확정`을 붙이거나 `ingest_docs(unconfirmed=true)`로 등록하면 현행 기준에서 빠지고, 확정처럼 안내하면 `UNCONFIRMED_AS_FACT`, 미확정이라 밝혀 안내하면 `UNCONFIRMED_HEDGED`로 판정
- **개인 내역 조회**(주문·입금 처리 여부 등)는 `PERSONAL_LOOKUP`으로 분류해 답하지 않고 넘김
- **서술형 안내**(숫자 없는 제한 표현)는 `NEEDS_REVIEW`로 근거를 붙여 확인 요청
- **speaker=ai**: AI가 고객에게 보낼 답은 근거가 없으면 fail, 내보내지 않고 `handoff_memo`로 전달
- 빌더 에이전트 지시문: `docs/agent_prompt.md`

판정: supported / contradicted / outdated / unverifiable. 사유: VALUE_MISMATCH, OUTDATED_VERSION, MISSING_CONDITION, UNCONFIRMED_AS_FACT, NO_EVIDENCE, UNSAFE_CLAIM, NEEDS_REVIEW, PERSONAL_LOOKUP.

## 실행
```
python -m venv .venv && .venv\Scripts\activate     # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python tests/run_scenarios.py        # 42개 시나리오 (shop, cafe)
python tests/test_ingest.py          # 새 도메인 등록 검증
python -m app.server                 # http://localhost:8000/mcp
python tests/mcp_client_check.py http://localhost:8000/mcp
```
빌더 등록: Git 소스 빌드, Dockerfile `Dockerfile`, 컨테이너 포트 8000, 엔드포인트 `/mcp`, 환경변수·시크릿 없음. 등록 문서는 컨테이너 재시작 시 초기화됩니다(stateless).

## 시연 화면
서버를 띄우면 `http://localhost:8000/ui`에서 웹 화면을 쓸 수 있습니다(배포 시 `<서버 주소>/ui`). 화면은 에이전트를 거치지 않고 같은 규칙 엔진을 HTTP로 직접 호출합니다(키·로그인 없음, 가상 데이터).
- `GET /api/kbs`, `POST /api/review`(`transcript`,`kb_id`,`speaker`), `POST /api/answer`(`question`,`kb_id`,`mode`), `POST /api/handoff`(`transcript`,`unanswered`,`store_name`)
- 입력은 6000자까지입니다. 같은 입력을 다시 실행하면 같은 trace_id가 나옵니다.

## 한계
규칙 기반이라 문서에 없는 표현의 문장은 놓칠 수 있습니다. 숫자가 없고 문서와 겹치는 말이 적은 안내(예: "해외 배송도 가능합니다")는 AI 모드에서도 항목으로 잡지 못합니다. 답변 문장은 호스트(에이전트)의 모델이 인용만으로 작성합니다.
