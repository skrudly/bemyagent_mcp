"""도구가 호출하는 조립 계층: 통화 검토, 근거 답변, 판 비교, 문자 초안, 인계 메모."""
from __future__ import annotations
import re
from . import quant as Qt
from .engine import (LOOKUP, FUTURE, PREMISE, clean as _c2, Item, parse_transcript, clauses, analyze_clause, overall, trace_id, COMPARE)
from .kb import KB, Sent


def analyze(kb: KB, transcript: str) -> list[Item]:
    items: list[Item] = []
    ctx: list[Sent] = []
    prev = ""
    for speaker, line in parse_transcript(transcript):
        for c in clauses(line):
            found = kb.entity_mentions(c)
            if found:
                ctx = found
            items.extend(analyze_clause(kb, speaker, c, ctx, prev))
        if speaker == "고객":
            prev = line
    return items


def _label(s: Sent) -> str:
    return s.heading or s.entity or s.doc


def diff_rows(kb: KB, sents: list[Sent], kinds: set[str] | None = None) -> list[dict]:
    rows, seen = [], set()
    for s in sents:
        if not s.current:
            continue
        nq = Qt.extract(s.text)
        for o in kb.old_counterparts(s)[:1]:
            oq = Qt.extract(o.text)
            for kind in sorted({q.kind for q in nq} & {q.kind for q in oq}):
                if kinds and kind not in kinds:
                    continue
                a = [q for q in oq if q.kind == kind]
                b = [q for q in nq if q.kind == kind]
                for x, y in zip(a, b):
                    if x.vals != y.vals and (s.id, o.id, x.raw, y.raw) not in seen:
                        seen.add((s.id, o.id, x.raw, y.raw))
                        rows.append({
                            "item": f"{_label(s)} — {_clean(s.text)[:40]}",
                            "old": {"doc": o.doc, "version": o.version, "value": x.raw, "quote": o.text},
                            "new": {"doc": s.doc, "version": s.version, "value": y.raw, "quote": s.text},
                        })
    return rows


def version_diff(kb: KB, items: list[Item]) -> list[dict]:
    sents, kinds = [], {}
    for it in items:
        if it.sent and (it.reason_code == "OUTDATED_VERSION" or it.type == "premise" or COMPARE.search(it.text)):
            if it.sent not in sents:
                sents.append(it.sent)
            if it.qpair:
                kinds.setdefault(it.sent.id, set()).add(it.qpair[1].kind)
    rows = []
    for s in sents:
        rows.extend(diff_rows(kb, [s], kinds.get(s.id)))
    return rows


def _clean(t: str) -> str:
    return re.sub(r"^(?:[①-⑩]|\d+\.)\s*", "", t.strip())


def _trace(kb: KB, tool: str, payload: str) -> str:
    return trace_id(tool, kb.fingerprint() + "|" + payload)


def sms_for(kb: KB, items: list[Item]) -> tuple[str, str, list[dict]]:
    """현행 근거가 있는 안내만 문자에 담는다. 틀린 안내는 현행 값으로 바로잡아 담고, 어떤 안내를 바꿨는지 excluded로 알린다."""
    lines: list[str] = []
    excluded: list[dict] = []
    for it in items:
        if it.agent_side and it.verdict in ("contradicted", "outdated") and it.suggested_fix:
            excluded.append({"said": it.text, "reason_code": it.reason_code, "replaced_with": it.suggested_fix})
        if it.verdict == "unverifiable" and not it.note_line:
            continue
        if it.reason_code in ("UNCONFIRMED_AS_FACT", "UNCONFIRMED_HEDGED"):
            continue            # 미확정 값은 문자에 담지 않는다
        if it.note_line:
            line = it.note_line
        elif it.sent and it.sent.current and not it.sent.entity:
            ent = it.extra_sents[0].entity + ": " if it.extra_sents else ""
            line = ent + _clean(it.sent.text)
            if re.search(r"다음\s*(각\s*호|중)", line):
                continue            # 뒤따르는 목록 없이는 뜻이 없는 서두 문장은 문자에 담지 않는다
        else:
            continue
        if line not in lines:
            lines.append(line)
    if not lines:
        return "", "", excluded
    vers = sorted({it.sent.version for it in items if it.sent and it.sent.current and it.sent.version})
    long_ = "[안내]\n" + "\n".join(f"- {l}" for l in lines) + (f"\n※ 현행 기준({', '.join(vers)}) · 담당자 확인 후 발송됩니다." if vers else "")
    short = "[안내] "
    for i, l in enumerate(lines):
        cand = short + l + " "
        if len(cand) > 90:
            short += f"외 {len(lines) - i}건"
            break
        short = cand
    return long_, short.strip(), excluded


_ACTIONS = {
    ("fail", "ai"): "이 답변은 내보내지 마세요. 근거 있는 부분만 다시 쓰거나, 근거가 없으면 handoff_memo로 사람에게 넘기세요.",
    ("fail", "human"): "담당자에게 경고하고 items의 suggested_fix와 evidence로 정정 문장을 제시하세요.",
    ("warn", "ai"): "근거와 뜻이 같은지 확인한 뒤에만 내보내세요. 조건·예외가 빠졌다면 suggested_fix대로 덧붙이세요.",
    ("warn", "human"): "담당자에게 확인을 요청하세요(조건 누락 또는 서술형 안내).",
}


def review_call(kb: KB, transcript: str, speaker: str = "human") -> dict:
    ai = str(speaker).lower() in ("ai", "agent", "bot", "에이전트")
    items = analyze(kb, transcript)
    level, reasons = overall(items)
    if ai and level != "fail" and any(i.agent_side and i.verdict == "unverifiable" and i.reason_code in ("NO_EVIDENCE", "UNCONFIRMED_AS_FACT") for i in items):
        level = "fail"; reasons = sorted(set(reasons + ["NO_EVIDENCE"]))
    cur = sorted({f"{s.doc}({s.version})" for s in kb.sents if s.current})
    long_, short, excluded = sms_for(kb, items)
    unanswered = [i.text for i in items if i.action == "handoff" or (not i.agent_side and i.reason_code in ("NO_EVIDENCE", "PERSONAL_LOOKUP"))]
    out = {
        "trace_id": _trace(kb, "review_call", transcript + "|" + ("ai" if ai else "human")),
        "kb_id": kb.pack.kb_id,
        "speaker": "ai" if ai else "human",
        "overall": level,
        "reason_codes": reasons,
        "basis": "현행 문서: " + ", ".join(cur),
        "items": [it.asdict(i + 1) for i, it in enumerate(items)],
        "version_diff": version_diff(kb, items),
        "sms_draft": long_,
        "sms_short": short,
        "excluded": excluded,
    }
    if (level, "ai" if ai else "human") in _ACTIONS:
        out["action"] = _ACTIONS[(level, "ai" if ai else "human")]
    if unanswered:
        out["unanswered"] = unanswered
        out["handoff_suggested"] = "문서로 답하지 못한 질문이 있습니다. 사람에게 넘기려면 handoff_memo를 호출하세요."
    if not items:
        out["note"] = "확인할 사실(숫자·조건·가능 여부)이 없거나 등록 문서에서 검증할 내용을 찾지 못했습니다."
    return out


_PAST_Q = re.compile(r"(작년|재작년|예전|전에는|전엔|옛날|원래는|지난해|기존)")


def answer(kb: KB, question: str, mode: str = "assist") -> dict:
    question = (question or "").strip()
    auto = str(mode).lower() in ("auto", "b", "customer")
    trace = _trace(kb, "answer_with_evidence", f"{question}|{mode}")
    if LOOKUP.search(question):
        return {"status": "PERSONAL_LOOKUP", "trace_id": trace, "kb_id": kb.pack.kb_id,
                "reason": "개인 내역 조회 요청이라 문서로 답할 수 없습니다.",
                "how_to_answer": ("모드 assist(담당자 보조): 담당자에게 '업무 시스템에서 직접 조회'를 안내. 모드 auto(고객 응대): 답하지 말고 handoff_memo로 전달."
                                  " 조회 결과를 지어내지 말 것.")}
    items: list[Item] = []
    ctx: list[Sent] = []
    for c in clauses(question):
        found = kb.entity_mentions(c)
        if found:
            ctx = found
        items.extend(analyze_clause(kb, "고객", c, ctx))
    related = [{"doc": s.doc, "version": s.version, "article": s.article or s.heading or "표", "score": sc, "quote": s.text}
               for sc, s in kb.search(question, "current", 3)]
    good = [i for i in items if i.sent and i.verdict in ("supported",)]
    res = {
        "trace_id": trace,
        "kb_id": kb.pack.kb_id,
        "status": "answered" if good else ("unverifiable" if items else "NO_EVIDENCE"),
        "answers": [{"text": i.text, "answer": i.answer, "reason_code": i.reason_code, "evidence": i.evidence()} for i in items],
        "related": related,
    }
    if good:
        res["how_to_answer"] = ("evidence의 quote에 있는 내용만으로 답하라. 숫자·금액·기간·시간은 quote 그대로 쓴다. 답 끝에 근거를 '(문서명, 판)' 형식으로 붙인다."
                                " quote에 답이 없으면 모른다고 한다. 보낼 문장은 check_utterance로 검증한 뒤 내보낸다.")
        if any(i.reason_code == "UNCONFIRMED_HEDGED" for i in items):
            res["note"] = "미확정 개편안이 있습니다. 현재 기준을 먼저 말하고 '아직 확정되지 않았다'고 밝히세요."
    else:
        res["note"] = "문서에서 직접 답할 근거를 찾지 못했습니다. related는 참고용으로 검색된 조각일 뿐 답이 아닙니다."
        res["how_to_answer"] = ("답을 지어내지 말 것. " + ("고객에게는 '담당자에게 전달해 드릴게요'라고 하고 handoff_memo를 호출." if auto else "담당자에게 '지침에서 확인되지 않는다'고 알림."))
    if FUTURE.search(question) or _PAST_Q.search(question):
        res.setdefault("note", "시점이 다른 질문입니다. compare_versions로 이전 판·미확정 개편안도 확인하세요.")
    return res


def compare_versions(kb: KB, topic: str = "") -> dict:
    if topic.strip():
        sents = [s for _, s in kb.search(topic, "current", 6)]
    else:
        sents = [s for s in kb.sents if s.current]
    out = {"trace_id": _trace(kb, "compare_versions", topic), "kb_id": kb.pack.kb_id,
           "changes": diff_rows(kb, sents)}
    unc = [s for _, s in kb.search(topic or "변경 개편", "unconfirmed", 3)]
    if unc:
        out["unconfirmed"] = [{"doc": s.doc, "version": s.version, "article": s.article or s.heading or "표", "quote": s.text,
                               "doc_status": "미확정 개편안(확정 아님)",
                               "warning": "확정된 기준처럼 안내하면 안 됩니다(UNCONFIRMED_AS_FACT)."} for s in unc]
    return out


_PHONE = re.compile(r"01[016789][-\s]?\d{3,4}[-\s]?\d{4}|0\d{1,2}[-\s]?\d{3,4}[-\s]?\d{4}")


def handoff_memo(kb: KB | None, transcript: str, unanswered: str = "", store_name: str = "") -> dict:
    turns = parse_transcript(transcript or "")
    qs = [t for sp, t in turns if sp == "고객" and re.search(r"\?|요$|나요|까요|가요|돼요|되나|있어요|해요", t)]
    phones = sorted(set(_PHONE.findall(transcript or "")))
    pending = [u.strip(" -•") for u in re.split(r"[\n;]|(?<=[?？])\s*", unanswered or "") if u.strip(" -•")]
    lines = [f"[{store_name or '담당자'}] 문의 전달 메모",
             "■ 고객 질문: " + (" / ".join(qs) if qs else "(질문 없음)"),
             "■ 답하지 못한 것: " + (" / ".join(pending) if pending else "(없음)"),
             "■ 연락처: " + (", ".join(phones) if phones else "남기지 않음(다시 연락 오면 확인 필요)"),
             "■ 이유: 등록 문서에 근거가 없거나 개인 내역 조회라 답하지 않았습니다."]
    return {"trace_id": trace_id("handoff_memo", (transcript or "") + "|" + unanswered + "|" + store_name),
            "memo": "\n".join(lines), "questions": qs, "unanswered": pending, "contact": phones,
            "how_to_answer": "고객에게는 '담당자에게 전달해 드릴게요'라고만 하고, memo는 담당자용으로 그대로 보여 준다."}
