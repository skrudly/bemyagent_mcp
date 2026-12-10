"""근거 검증 전화 응대 MCP (Streamable HTTP, stateless). 모델을 호출하지 않는다."""
from __future__ import annotations
import os
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from . import review
from .kb import Registry

REG = Registry()

mcp = FastMCP(
    "evidence-call-mcp",
    instructions=(
        "통화 상담의 안내가 등록 문서(정책·약관·메뉴판 등)와 맞는지 근거로 검증한다. "
        "kb_id로 문서 묶음을 고른다(list_kbs). 통화 대본 전체는 review_call, 고객 질문 하나는 answer_with_evidence, "
        "상담원 발화 하나는 check_utterance.결과의 evidence.quote는 원문 그대로이며 답변 문장은 호스트가 이 인용만으로 쓴다. "
        "문서에 없으면 추측하지 말고 NO_EVIDENCE로 안내한다."
    ),
    host="0.0.0.0", port=int(os.environ.get("PORT", "8000")), streamable_http_path="/mcp",
    stateless_http=True, json_response=True,
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
)


def _kb(kb_id: str):
    return REG.get(kb_id or None)


@mcp.tool()
def list_kbs() -> dict:
    """사용 가능한 문서 묶음(kb_id)과 각 문서의 판(版)·시행일·현행 여부를 돌려준다."""
    return {"kbs": [{"kb_id": k, "title": v.pack.title, "documents": v.docs()} for k, v in REG.kbs.items()]}


@mcp.tool()
def ingest_docs(kb_id: str, name: str, version: str, effective_date: str, text: str, unconfirmed: bool = False) -> dict:
    """새 문서를 문서 묶음에 등록한다(판·시행일 필요). 같은 문서군에서 시행일이 가장 늦은 판이 현행이 된다. 문단은 빈 줄로 나눈다.
    unconfirmed=true면 아직 확정되지 않은 개편안으로 등록해, 확정된 기준처럼 안내하면 UNCONFIRMED_AS_FACT로 잡는다."""
    try:
        return REG.ingest(kb_id, name, version, effective_date, text, unconfirmed)
    except ValueError as e:
        return {"error": str(e)}


@mcp.tool()
def search_docs(query: str, kb_id: str = "", scope: str = "current", top_k: int = 4) -> dict:
    """문서에서 질의와 가까운 조각을 원문 인용과 함께 찾는다. scope: current(현행 판) | all(이전 판 포함) | unconfirmed(미확정 개편안)."""
    kb = _kb(kb_id)
    sc = scope if scope in ("current", "all", "unconfirmed") else "current"
    hits = kb.search(query, sc, max(1, min(top_k, 8)))
    return {"kb_id": kb.pack.kb_id, "query": query, "hits": [
        {"doc": s.doc, "version": s.version, "article": s.article or s.heading or "표", "status": s.status, "score": sc_, "quote": s.text}
        for sc_, s in hits]}


@mcp.tool()
def answer_with_evidence(question: str, kb_id: str = "", mode: str = "assist") -> dict:
    """질문 하나에 현행 문서의 근거와 원문 인용을 붙여 돌려준다. mode: assist(담당자 보조) | auto(AI가 고객에게 직접 응대).
    근거가 없으면 status=NO_EVIDENCE, 개인 내역 조회 요청이면 status=PERSONAL_LOOKUP(답하지 말고 넘길 것)."""
    return review.answer(_kb(kb_id), question, mode)


@mcp.tool()
def check_utterance(utterance: str, kb_id: str = "", speaker: str = "human", context: str = "") -> dict:
    """안내 발화를 문서와 대조해 supported/contradicted/outdated/unverifiable로 판정한다. speaker: human(담당자) | ai(AI가 고객에게 보낼 답).
    ai이고 근거가 없으면 fail이니 내보내지 말고 handoff_memo로 넘긴다. context에 고객 질문을 넣으면 더 정확하다."""
    t = (f"고객: {context}\n" if context else "") + f"상담원: {utterance}"
    return review.review_call(_kb(kb_id), t, speaker)


@mcp.tool()
def review_call(transcript: str, kb_id: str = "", speaker: str = "human") -> dict:
    """'고객:'/'상담원:' 줄로 된 통화 대본 전체를 검토한다. 항목별 판정, 종합(overall), 판 비교, 현행 값 기준 문자 초안, 넘겨야 할 질문(unanswered)을 한 번에 돌려준다."""
    return review.review_call(_kb(kb_id), transcript, speaker)


@mcp.tool()
def compare_versions(topic: str = "", kb_id: str = "") -> dict:
    """같은 문서군의 이전 판과 현행 판에서 달라진 수치를 비교한다. 미확정 개편안이 있으면 unconfirmed로 함께 알려 준다. topic을 비우면 전체."""
    return review.compare_versions(_kb(kb_id), topic)


@mcp.tool()
def call_summary_sms(transcript: str, kb_id: str = "") -> dict:
    """통화에 나온 주제를 현행 문서의 문장으로만 정리한 안내 문자(sms_long, sms_short 90자)를 만든다. 틀린 안내는 현행 값으로 바꿔 담고 excluded로 알린다. 미확정 값은 담지 않는다."""
    r = review.review_call(_kb(kb_id), transcript)
    return {"trace_id": r["trace_id"], "sms_long": r["sms_draft"], "sms_short": r["sms_short"], "excluded": r["excluded"],
            "how_to_answer": "sms_long을 그대로 보여 주고, excluded가 있으면 '근거와 다른 안내 N건은 현행 값으로 바꿨다'고 알린다. 문자 내용을 새로 지어 넣지 말 것."}


@mcp.tool()
def handoff_memo(transcript: str, unanswered: str = "", store_name: str = "", kb_id: str = "") -> dict:
    """문서로 답할 수 없거나 개인 내역 조회라 사람에게 넘길 때 쓰는 전달 메모(고객 질문·답하지 못한 것·연락처)를 만든다."""
    return review.handoff_memo(None, transcript, unanswered, store_name)


@mcp.custom_route("/health", methods=["GET"])
async def health(request):
    from starlette.responses import JSONResponse
    return JSONResponse({"status": "ok", "kbs": list(REG.kbs)})


# ── 시연 화면(/ui)과 HTTP JSON 경로(/api/*). 에이전트를 거치지 않고 같은 엔진을 직접 호출한다. 키·로그인 없음(가상 데이터).
UI_DIR = os.path.join(os.path.dirname(__file__), "ui")
MAX_TEXT = 6000


@mcp.custom_route("/ui", methods=["GET"])
async def ui_page(request):
    from starlette.responses import HTMLResponse
    with open(os.path.join(UI_DIR, "index.html"), encoding="utf-8") as f:
        return HTMLResponse(f.read())


async def _body(request) -> dict:
    try:
        d = await request.json()
    except Exception:
        return {}
    return d if isinstance(d, dict) else {}


def _bad(msg: str, code: int = 400):
    from starlette.responses import JSONResponse
    return JSONResponse({"error": msg}, status_code=code)


def _kb_of(d: dict):
    kid = str(d.get("kb_id") or "")
    if kid and kid not in REG.kbs:
        return None
    return _kb(kid)


@mcp.custom_route("/api/kbs", methods=["GET"])
async def api_kbs(request):
    from starlette.responses import JSONResponse
    return JSONResponse(list_kbs())


@mcp.custom_route("/api/review", methods=["POST"])
async def api_review(request):
    from starlette.responses import JSONResponse
    d = await _body(request)
    text = str(d.get("transcript") or "").strip()
    if not text:
        return _bad("통화 대본을 입력해 주세요.")
    if len(text) > MAX_TEXT:
        return _bad(f"대본은 {MAX_TEXT}자 이하로 입력해 주세요.")
    kb = _kb_of(d)
    if kb is None:
        return _bad("알 수 없는 문서 묶음입니다.")
    speaker = "ai" if d.get("speaker") == "ai" else "human"
    return JSONResponse(review.review_call(kb, text, speaker))


@mcp.custom_route("/api/answer", methods=["POST"])
async def api_answer(request):
    from starlette.responses import JSONResponse
    d = await _body(request)
    q = str(d.get("question") or "").strip()
    if not q:
        return _bad("질문을 입력해 주세요.")
    if len(q) > MAX_TEXT:
        return _bad(f"질문은 {MAX_TEXT}자 이하로 입력해 주세요.")
    kb = _kb_of(d)
    if kb is None:
        return _bad("알 수 없는 문서 묶음입니다.")
    return JSONResponse(review.answer(kb, q, "auto" if d.get("mode") == "auto" else "assist"))


@mcp.custom_route("/api/handoff", methods=["POST"])
async def api_handoff(request):
    from starlette.responses import JSONResponse
    d = await _body(request)
    text = str(d.get("transcript") or "").strip()
    if not text:
        return _bad("통화 대본을 입력해 주세요.")
    if len(text) > MAX_TEXT:
        return _bad(f"대본은 {MAX_TEXT}자 이하로 입력해 주세요.")
    return JSONResponse(review.handoff_memo(None, text, str(d.get("unanswered") or "")[:MAX_TEXT], str(d.get("store_name") or "")[:40]))


app = mcp.streamable_http_app()

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8000")))
