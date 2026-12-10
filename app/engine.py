"""범용 근거 검증 엔진. 문서의 어떤 도메인에도 쓰이도록 숫자·판·조건·표(레코드) 일반 규칙만 쓴다. 모델 호출 없음."""
from __future__ import annotations
import hashlib, re
from dataclasses import dataclass, field
from . import quant as Qt
from .kb import KB, Sent, UNKNOWN, stems, terms, fz

AGENT_RE = re.compile(r"^\s*\[?(상담원|담당자|상담사|CS|직원|AI|에이전트)\]?\s*[:：]\s*(.*)$")
CUST_RE = re.compile(r"^\s*\[?(고객|손님|구매자|민원인|이용자)\]?\s*[:：]\s*(.*)$")
PREMISE = re.compile(r"(작년|예전|지난|전에|이전|옛날|였잖|이었잖|였던|이었던|였는데|이었는데|알고 있)")
HEDGE = re.compile(r"(아마|것 같|듯|확실하지|정확하지|확인해|확인 후|확인이 필요|확인 필요|알아보|담당 부서|모르겠|미확정|확정되지\s*않|확정된\s*(건|것은)\s*아니|확정은\s*아니|예정|발표|검토\s*중|아직)")
FUTURE = re.compile(r"(내년|다음\s*달|내달|곧|앞으로|조만간|연말|연초|내일부터)")
CHANGE = re.compile(r"(바뀌|바뀔|변경|오르|오를|인상|인하|올라|내려|달라|늘어|줄어|개편)")
COMPARE = re.compile(r"(작년|예전|지난|이전|달라|바뀌|바뀐|변경|올해|판)")
POS = re.compile(r"(가능|돼요|됩니다|되세요|할 수 있|해드릴|받아드|괜찮|됩니다)")
NEG = re.compile(r"(불가|안 ?돼|안 ?됩|못 ?(해|합|받)|제한|어렵|안 ?들어|들어있지 않|들어가지 않|없(어요|습니다|는)|않(아요|습니다)|무첨가|안전)")
RESTRICT = re.compile(r"(할 수 없|수 없다|불가|제한|금지|안 된다|않는다|제외)")
QUESTION = re.compile(r"(\?|까요|나요|인가요|건가요|ㄹ까|어떻게|얼마나|얼마예요|얼마인가요|언제|며칠|알려\s*주세요|알려줘)")
SPLIT = re.compile(r"(?<!\d)[,，]|[,，](?!\d)|[;\n]|(?<=[.?!])\s+|(?<=[고며])\s+(?=[가-힣])")
NEG_ASSERT = re.compile(r"(안 ?들어|들어있지 않|들어가지 않|없(어요|습니다|는)|않(아요|습니다)|무첨가|안전|괜찮)")
POS_ASSERT = re.compile(r"(들어(있|가)|함유|포함|있(어요|습니다))")
LOOKUP = re.compile(
    r"(입금|지급|처리|접수|승인|신청|등록|변경|정지|환수|예약|배송|출고|결제|환불)\s*(이\s*)?(됐|되었|됬|완료됐|안\s*됐|했)\S*\s*(는지|나요|어요|는데|을까요)"
    r"|(들어왔|들어갔|나왔|받았|도착했)는지"
    r"|조회\S*\s*(해|좀|가능|되나|돼)"
    r"|(제|저희|우리)\s*(주문|계정|아이디|내역|애|아이)?\s*(것|거|꺼)?\s*(확인|조회)해\s*주")
RESTRICT_WORD = re.compile(r"안\s*(돼|되|나와|나오|줘|주)|못|없|불가|끊|정지|중단|뿐|소급|휴무|쉬어|쉽니다|닫")
GENERIC_TOPIC = {"신청", "경우", "해당", "상품", "고객"}


def clean(t: str) -> str:
    return re.sub(r"^(?:[①-⑩]|\d+\.)\s*", "", t.strip())


def eun(w: str) -> str:
    ch = w[-1]
    return w + ("은" if "가" <= ch <= "힣" and (ord(ch) - 0xAC00) % 28 else "는")


@dataclass
class Item:
    speaker: str
    type: str
    text: str
    verdict: str
    reason_code: str
    answer: str
    sent: Sent | None = None
    suggested_fix: str = ""
    agent_side: bool = True
    old: Sent | None = None
    qpair: tuple | None = None       # (claim Q, doc Q) — 판 비교용
    extra_sents: tuple = ()
    note_line: str = ""             # 문자 초안용 한 줄
    action: str = ""                # handoff: 사람에게 넘길 질문

    def evidence(self):
        s = self.sent
        if not s:
            return None
        e = {"doc": s.doc, "version": s.version, "article": s.article or s.heading or "표", "quote": s.text}
        if s.status != "current":
            e["doc_status"] = {"past": "이전 판(현재 기준 아님)", "unconfirmed": "미확정 개편안(확정 아님)"}[s.status]
        return e

    def asdict(self, no: int) -> dict:
        return {"no": no, "speaker": self.speaker, "type": self.type, "text": self.text, "verdict": self.verdict,
                "reason_code": self.reason_code, "answer": self.answer, "evidence": self.evidence(),
                "suggested_fix": self.suggested_fix, **({"action": self.action} if self.action else {})}


def parse_transcript(text: str) -> list[tuple[str, str]]:
    out = []
    for ln in text.splitlines():
        if not ln.strip():
            continue
        m = AGENT_RE.match(ln)
        if m:
            out.append(("상담원", m[2].strip())); continue
        m = CUST_RE.match(ln)
        if m:
            out.append(("고객", m[2].strip())); continue
        out.append(("상담원", ln.strip()))
    return out


def clauses(line: str) -> list[str]:
    return [c.strip() for c in SPLIT.split(line) if c and c.strip()]


def is_question(c: str) -> bool:
    return bool(QUESTION.search(c))


# ───────────────────────── 숫자 대조
def _ctx_tokens(text: str, q: Qt.Q) -> set[str]:
    return set(stems(Qt.window(text, q)))


def pair_score(claim_text: str, cq: Qt.Q, claim_all: set[str], s: Sent, dq: Qt.Q) -> float:
    win_c = _ctx_tokens(claim_text, cq)
    win_d = _ctx_tokens(s.text, dq)
    head = set(stems(s.heading + " " + s.governing))
    sent_all = set(stems(s.text))
    single = sum(1 for q in Qt.extract(s.text) if q.kind == dq.kind) == 1
    sc = 0.0
    for t in claim_all:
        if fz(t, win_d):
            sc += 2.0 if fz(t, win_c) else 1.2
        elif single and fz(t, sent_all):
            sc += 1.0
        if fz(t, head):
            sc += 1.5
    if dq.kind != "time":
        rc, rd = Qt.role_words(claim_text, cq), Qt.role_words(s.text, dq)
        sc += 3.0 * len(rc & rd) - 2.0 * len(rc - rd) - 1.0 * len(rd - rc)
    if s.entity and any(fz(t, set(stems(s.entity))) for t in claim_all):
        sc += 3.0                      # 표의 해당 행(이름이 발화에 나옴)이면 가산
    return sc


def _topic_cover(kb: KB, claim_all: set[str], s: Sent) -> float:
    """발화의 내용어 중 문장(제목 포함)이 덮는 비율. 동의어도 인정한다."""
    if not claim_all:
        return 1.0
    hay = set(stems(s.idx_text))
    n = 0
    for w in claim_all:
        alts = set()
        for k, vs in kb.pack.synonyms.items():
            if fz(w, set(stems(k))):
                for v in vs:
                    alts |= set(stems(v))
        if fz(w, hay) or any(fz(x, hay) for x in alts):
            n += 1
    return n / len(claim_all)


def best_pair(kb: KB, clause: str, cq: Qt.Q, pool: list[Sent], extra: set | None = None):
    claim_all = set(stems(clause)) | (extra or set())
    best = None
    for s in pool:
        if not s.entity and len(claim_all) >= 2 and _topic_cover(kb, claim_all, s) <= 0.5:
            continue                       # 문서에 없는 주제어(예: 해외)가 절반 이상이면 같은 주제로 보지 않는다
        for dq in Qt.extract(s.text):
            if dq.kind != cq.kind:
                continue
            sc = pair_score(clause, cq, claim_all, s, dq)
            if best is None or sc > best[0]:
                best = (sc, s, dq)
    return best


def fmt_vals(q: Qt.Q) -> str:
    return q.raw


def check_quantity(kb: KB, speaker: str, clause: str, cq: Qt.Q, premise: bool, pool: list[Sent], extra: set | None = None) -> Item | None:
    best = best_pair(kb, clause, cq, pool, extra)
    if not best or best[0] < 2.5:
        return None
    _, s, dq = best
    agent = speaker == "상담원"
    ok = (cq.vals <= dq.vals) if cq.kind == "time" else bool(cq.vals & dq.vals)
    label = s.heading or s.entity or "문서"
    if ok:
        it = Item(speaker, "premise" if premise else "claim", clause, "supported", "", f"현행({s.version}) {label}: {dq.raw}", s, qpair=(cq, dq))
        return it
    for o in kb.old_counterparts(s):
        oq = [q for q in Qt.extract(o.text) if q.kind == cq.kind]
        hit = [q for q in oq if (cq.vals & q.vals) and not (cq.vals & dq.vals)]
        if hit:
            it = Item(speaker, "premise" if premise else "claim", clause, "outdated", "OUTDATED_VERSION",
                      f"{o.version} 기준 값입니다. 현행({s.version}) {label}: {dq.raw}", s, old=o, qpair=(hit[0], dq),
                      suggested_fix=f"{label}은(는) {dq.raw}입니다({s.version}).")
            return it
    u = unconfirmed_hit(kb, clause)
    if u:
        for uq in Qt.extract(u.text):
            if uq.kind == cq.kind and ((cq.vals <= uq.vals) if cq.kind == "time" else bool(cq.vals & uq.vals)):
                if HEDGE.search(clause) or not agent:
                    return Item(speaker, "claim", clause, "supported", "UNCONFIRMED_HEDGED",
                                "미확정 개편안을 미확정이라고 밝혀 안내했습니다.", u, agent_side=agent)
                return Item(speaker, "claim", clause, "contradicted", "UNCONFIRMED_AS_FACT",
                            "아직 확정되지 않은 개편안의 값을 확정된 것처럼 안내했습니다.", u,
                            suggested_fix=f"현재 기준({s.version}) {label}: {dq.raw}을(를) 안내하고, 개편안은 아직 확정되지 않았다고 밝혀야 합니다.")
    return Item(speaker, "premise" if premise else "claim", clause, "contradicted", "VALUE_MISMATCH",
                f"문서와 다릅니다. 현행({s.version}) {label}: {dq.raw}", s, qpair=(cq, dq),
                suggested_fix=f"{label}은(는) {dq.raw}입니다({s.version}).")


# ───────────────────────── 규칙 연결(표의 속성값 → 규칙 문장)
def rule_sents(kb: KB, ent: Sent) -> list[tuple[str, Sent]]:
    """레코드의 각 속성값이 다른 문서의 규칙 문장에 나오면 그 문장을 그 속성의 규칙으로 본다."""
    out = []
    for label, val in ent.fields.items():
        if label in ent.fields and val == ent.entity or not val or UNKNOWN.search(val) or re.search(r"\d", val) or val in ("해당 없음", "없음"):
            continue
        vs = set(stems(val)) or {val}
        for s in kb.sents:
            if not s.current or s.entity or s.id == ent.id:
                continue
            ss = set(stems(s.text))
            if vs <= ss or val in s.text:
                out.append((label, s))
    return out


def exception_of(s: Sent) -> str:
    m = re.search(r"(다만|단,)\s*(.+)$", s.text)
    return m[2] if m else ""


def topic_gate(clause: str, rule: Sent, ent: Sent) -> bool:
    """문장이 그 규칙의 주제(예: 반품)를 말하는가."""
    ct = set(stems(clause)) - set(stems(ent.entity))
    rt = set(stems(rule.heading + " " + rule.governing + " " + rule.text)) | set(stems(rule.heading))
    ct -= GENERIC_TOPIC
    return any(fz(t, rt) for t in ct)


def check_entity(kb: KB, speaker: str, clause: str, ent: Sent, question: bool) -> list[Item]:
    items: list[Item] = []
    agent = speaker == "상담원"
    name = ent.entity
    pos, neg = bool(POS.search(clause)) and not NEG.search(clause), bool(NEG.search(clause))
    # 1) 속성이 규칙 문장에 걸리는 경우
    seen_labels = set()
    cands = sorted(rule_sents(kb, ent), key=lambda x: (x[1].doc == ent.doc, not bool(x[1].governing), x[1].id))
    for label, rs in cands:
        if label in seen_labels or not topic_gate(clause, rs, ent):
            continue
        seen_labels.add(label)
        restrictive = bool(RESTRICT.search(rs.governing + " " + rs.text))
        exc = exception_of(rs)
        if not restrictive:
            continue
        if question or not agent:
            ans = f"{name}은(는) {label} '{ent.fields[label]}' 이므로 다음 규정이 적용됩니다: {rs.text}"
            items.append(Item(speaker, "question", clause, "supported", "", ans, rs, agent_side=agent,
                              extra_sents=(ent,), note_line=f"{name}: {clean(rs.text)}"))
        elif pos:
            if exc:
                covered = set(stems(exc)) & set(stems(clause))
                if covered:
                    items.append(Item(speaker, "claim", clause, "supported", "", f"예외 조건이 함께 안내되었습니다: {exc}", rs, extra_sents=(ent,)))
                else:
                    items.append(Item(speaker, "claim", clause, "supported", "MISSING_CONDITION",
                                      f"{name}은(는) '{ent.fields[label]}'에 해당해 원칙적으로 제한됩니다. 예외 조건: {exc}", rs,
                                      suggested_fix=f"조건을 함께 안내해야 합니다: {rs.text}", extra_sents=(ent,)))
            else:
                items.append(Item(speaker, "claim", clause, "contradicted", "VALUE_MISMATCH",
                                  f"{name}은(는) '{ent.fields[label]}'에 해당해 제한됩니다: {rs.text}", rs,
                                  suggested_fix=f"제한되는 상품이라고 안내해야 합니다: {rs.text}", extra_sents=(ent,)))
        elif neg:
            items.append(Item(speaker, "claim", clause, "supported", "", f"문서와 일치합니다: {rs.text}", rs, extra_sents=(ent,)))
    # 2) 알 수 없음/값 확인 필드(별칭으로 연결)
    for label, aliases in kb.pack.field_aliases.items():
        if label not in ent.fields:
            continue
        lab_st = set(stems(label))
        hit = [a for a in aliases if a in clause] or [t for t in stems(clause) if t in lab_st]
        if not hit:
            continue
        val = ent.fields[label]
        hedged = bool(HEDGE.search(clause))
        assert_neg, assert_pos = bool(NEG_ASSERT.search(clause)), bool(POS_ASSERT.search(NEG_ASSERT.sub(" ", clause)))
        if UNKNOWN.search(val):
            if question or not agent:
                items.append(Item(speaker, "question", clause, "unverifiable", "NO_EVIDENCE",
                                  f"{name}의 {label}은(는) '{val}' 상태라 단정해서 안내할 수 없습니다. 확인 후 안내해야 합니다.", ent,
                                  agent_side=agent, note_line=f"{name}의 {label} 정보는 확인 후 별도로 안내드리겠습니다"))
            elif hedged and not (assert_neg or assert_pos):
                items.append(Item(speaker, "claim", clause, "supported", "", f"{label} 정보가 확인되지 않은 상품이라 확인 후 안내하는 것이 맞습니다.", ent))
            elif assert_neg or assert_pos:
                items.append(Item(speaker, "claim", clause, "unverifiable", "UNSAFE_CLAIM",
                                  f"{name}의 {label}은(는) '{val}' 상태입니다. 있다/없다를 단정할 수 없습니다.", ent,
                                  suggested_fix="확인 전이라 안내할 수 없고, 확인 후 안내드리겠다고 답해야 합니다."))
            continue
        if question or not agent:
            items.append(Item(speaker, "question", clause, "supported", "", f"{name}의 {label}: {val}.", ent, agent_side=agent,
                              note_line=f"{name}의 {label}: {val}"))
            continue
        term_hits = [a for a in aliases if a in clause and a in val]
        present = bool(term_hits)
        base = clause
        for tok in sorted({ent.entity, ent.entity.split()[-1], ent.entity.replace(" ", "")}, key=len, reverse=True):
            base = base.replace(tok, " ")
        mentioned = [a for a in aliases if a in base and a not in ("성분", "알레르기")]
        if not (assert_neg or assert_pos) or not mentioned:
            continue
        has = any(a in val for a in mentioned)
        if assert_neg and not assert_pos:
            if has:
                items.append(Item(speaker, "claim", clause, "contradicted", "UNSAFE_CLAIM", f"{name}의 {label}에는 '{val}'이(가) 있습니다.", ent,
                                  suggested_fix=f"{label}: {val}이라고 안내해야 합니다."))
            else:
                items.append(Item(speaker, "claim", clause, "supported", "", f"{name}의 {label}: {val}.", ent))
        elif assert_pos and not assert_neg:
            if has:
                items.append(Item(speaker, "claim", clause, "supported", "", f"{name}의 {label}: {val}.", ent))
            else:
                items.append(Item(speaker, "claim", clause, "contradicted", "VALUE_MISMATCH", f"{name}의 {label}은(는) '{val}'입니다.", ent,
                                  suggested_fix=f"{label}: {val}이라고 안내해야 합니다."))
    return items


# ───────────────────────── 한 절 분석
def analyze_clause(kb: KB, speaker: str, c: str, ctx: list[Sent] | None = None, prev: str = "") -> list[Item]:
    agent = speaker == "상담원"
    q = is_question(c)
    items: list[Item] = []
    if LOOKUP.search(c) and not agent:
        items.append(Item(speaker, "question", c, "unverifiable", "PERSONAL_LOOKUP",
                          "개인 내역(주문·입금·접수 등) 조회 요청이라 문서로 답할 수 없습니다. 업무 시스템에서 직접 조회하거나 담당자에게 넘겨야 합니다.",
                          None, agent_side=False, action="handoff"))
        return items
    if FUTURE.search(c) and CHANGE.search(c) or (FUTURE.search(c) and unconfirmed_hit(kb, c)):
        hit = unconfirmed_hit(kb, c)
        hedged = bool(HEDGE.search(c))
        if hit:
            if q or not agent or hedged:
                items.append(Item(speaker, "question" if q else "claim", c, "supported", "UNCONFIRMED_HEDGED",
                                  "아직 확정되지 않은 개편안입니다. 현재 기준을 먼저 안내하고 '확정되면 다시 안내'한다고 말해야 합니다.",
                                  hit, agent_side=agent, note_line=""))
            else:
                items.append(Item(speaker, "claim", c, "contradicted", "UNCONFIRMED_AS_FACT",
                                  "아직 확정되지 않은 개편안을 확정된 것처럼 안내했습니다.", hit,
                                  suggested_fix="현재 기준을 먼저 안내하고, 개편안은 '아직 확정되지 않았다'고 밝혀야 합니다."))
            return items
        if q or not agent or hedged:
            items.append(Item(speaker, "question" if q else "claim", c, "unverifiable", "NO_EVIDENCE",
                              "등록된 문서에는 앞으로의 변경 계획이 없습니다. 확정해서 안내할 수 없습니다.", None, agent_side=agent,
                              action="handoff" if (q or not agent) else ""))
        else:
            items.append(Item(speaker, "claim", c, "unverifiable", "UNCONFIRMED_AS_FACT",
                              "등록된 문서에 없는 변경 계획을 확정처럼 말했습니다.", None,
                              suggested_fix="확정된 내용이 아니라 문서에서 확인되지 않는다고 안내해야 합니다."))
        return items
    ents = kb.entity_mentions(c)
    if not ents and ctx and not re.search(r"\d", c):
        # 앞 문장의 상품을 이어받는 경우: 속성·규칙에 관한 말일 때만
        ents = [e for e in ctx if entity_topic(kb, c, e)]
    premise = (not agent) and bool(PREMISE.search(c))
    nums = Qt.extract(c)
    extra: set = set()
    topic_q = c
    if agent and prev and len(stems(c)) < 2:
        extra = set(stems(prev))           # 주제어가 없는 답("오전 9시부터 오후 9시까지입니다")은 직전 고객 질문의 주제를 잇는다
        topic_q = c + " " + prev
    pool = [s for _, s in kb.search(topic_q, "current", 8) if s.current]
    pool += [e for e in ents if e not in pool]
    got_qty = False
    for cq in nums:
        if not agent and not premise:
            continue                      # 고객의 숫자는 주문 정보일 수 있어 주장으로 보지 않는다
        it = check_quantity(kb, speaker, c, cq, premise, pool, extra)
        if it:
            it.agent_side = agent
            items.append(it)
            got_qty = True
        elif agent and not ents and unconfirmed_hit(kb, c):
            u = unconfirmed_hit(kb, c)
            if HEDGE.search(c):
                items.append(Item(speaker, "claim", c, "supported", "UNCONFIRMED_HEDGED", "미확정 개편안을 미확정이라고 밝혀 안내했습니다.", u))
            else:
                items.append(Item(speaker, "claim", c, "contradicted", "UNCONFIRMED_AS_FACT",
                                  "아직 확정되지 않은 개편안의 값을 확정된 것처럼 안내했습니다.", u,
                                  suggested_fix="현재 기준을 먼저 안내하고, 개편안은 아직 확정되지 않았다고 밝혀야 합니다."))
        elif agent and not ents:
            items.append(Item(speaker, "claim", c, "unverifiable", "UNCONFIRMED_AS_FACT",
                              f"'{cq.raw}'에 해당하는 근거를 등록 문서에서 찾지 못했습니다.", None,
                              suggested_fix="문서에서 확인되지 않는 수치입니다. 확인 후 안내해야 합니다."))
    for e in ents:
        items.extend(check_entity(kb, speaker, c, e, q))
    # 숫자 없는 서술형 안내: 규칙으로 맞고 틀림을 단정하지 않고 근거를 붙여 사람 확인(warn)으로 넘긴다
    if agent and not q and not nums and not items and (RESTRICT_WORD.search(c) or len(c) >= 12):
        hits = [(sc, s_) for sc, s_ in kb.search(c, "current", 3) if not s_.entity]
        if hits and kb.coverage(c, hits[0][1]) >= 0.6:
            items.append(Item(speaker, "claim", c, "unverifiable", "NEEDS_REVIEW",
                              "숫자가 없는 서술형 안내라 규칙 비교를 하지 않았습니다. 근거 원문과 뜻이 같은지 확인하세요.", hits[0][1]))
    # 질문(또는 숫자 없는 고객 발화)은 가장 가까운 현행 문장으로 답한다
    if (q or not agent) and not got_qty and not any(i.type == "question" for i in items):
        items.extend(answer_items(kb, speaker, c))
    return items


QKIND = (("days", re.compile(r"(며칠|기간|이내|언제)")), ("money", re.compile(r"(얼마|비용|가격|요금|배송비|원)")),
         ("time", re.compile(r"(몇 시|시간|운영)")))


def answer_items(kb: KB, speaker: str, c: str) -> list[Item]:
    agent = speaker == "상담원"
    hits = [(sc, s) for sc, s in kb.search(c, "current", 10) if not s.entity]
    kinds = [k for k, rx in QKIND if rx.search(c)]
    qstems = set(stems(c))

    def boost(h):
        sc, s_ = h
        b = 3.0 * sum(1 for w in qstems if fz(w, set(stems(s_.heading))))
        if kinds and any(qq.kind in kinds for qq in Qt.extract(s_.text)):
            b += 4.0
        return sc + b

    hits = sorted(hits, key=lambda h: -boost(h))
    top = [(boost(h), h[1]) for h in hits[:3]]
    if not top:
        return [Item(speaker, "question", c, "unverifiable", "NO_EVIDENCE", "등록된 문서에서 근거를 찾지 못했습니다.", None, agent_side=agent)]
    qs = set(stems(c))
    hay: set[str] = set()
    for _, s in top:
        hay |= set(terms(s.idx_text))
    def alts(w):
        out = set()
        for k, vs in kb.pack.synonyms.items():
            if fz(w, set(stems(k))):
                for v in vs:
                    out |= set(stems(v))
        return out

    def cov(w):
        if fz(w, hay) or any(fz(x, hay) for x in alts(w)):
            return True
        bg = {w[i:i + 2] for i in range(len(w) - 1)}
        return bool(bg) and len(bg & hay) / len(bg) >= 0.5

    covered = [w for w in qs if cov(w)]
    if not qs or len(covered) / len(qs) < 0.6:
        return [Item(speaker, "question", c, "unverifiable", "NO_EVIDENCE", "등록된 문서에서 근거를 찾지 못했습니다.", None, agent_side=agent)]
    best = top[0][0]
    out = []
    for sc, s in top:
        if sc >= 0.45 * best and kb.coverage(c, s) > 0:
            out.append(Item(speaker, "question", c, "supported", "", f"현행({s.version}) {s.heading}: {s.text}", s, agent_side=agent))
    return out or [Item(speaker, "question", c, "unverifiable", "NO_EVIDENCE", "등록된 문서에서 근거를 찾지 못했습니다.", None, agent_side=agent)]


def unconfirmed_hit(kb: KB, clause: str) -> Sent | None:
    """미확정 개편안 문서에서 이 발화와 같은 주제의 문장. 수치가 있으면 같은 종류·같은 값, 없으면 주제어 일치."""
    cq = Qt.extract(clause)
    cands = [s_ for s_ in kb.sents if s_.status == "unconfirmed"] if cq else [s_ for _, s_ in kb.search(clause, "unconfirmed", 4)]
    if not cands:
        return None
    if cq:
        for s_ in cands:
            for q_ in Qt.extract(s_.text):
                if any(c_.kind == q_.kind and (c_.vals & q_.vals if c_.kind != "time" else c_.vals <= q_.vals) for c_ in cq):
                    return s_
        return None
    plain = CHANGE.sub(" ", FUTURE.sub(" ", clause))
    for s_ in cands:
        if kb.coverage(plain, s_) >= 0.5:
            return s_
    return None


def entity_topic(kb: KB, c: str, e: Sent) -> bool:
    """앞에서 이야기하던 레코드와 이 발화가 이어지는가: 속성 별칭이 나오거나 그 레코드의 규칙 주제를 말할 때."""
    for label, aliases in kb.pack.field_aliases.items():
        if label in e.fields and (any(a in c for a in aliases) or set(stems(label)) & set(stems(c))):
            return True
    return any(topic_gate(c, rs, e) for _, rs in rule_sents(kb, e))


def overall(items: list[Item]) -> tuple[str, list[str]]:
    reasons, level = [], "pass"
    for i in items:
        if not i.agent_side:
            continue
        if i.verdict in ("contradicted", "outdated") or i.reason_code == "UNSAFE_CLAIM":
            level = "fail"; reasons.append(i.reason_code or "VALUE_MISMATCH")
        elif i.reason_code in ("MISSING_CONDITION", "UNCONFIRMED_AS_FACT", "NEEDS_REVIEW") and level != "fail":
            level = "warn"; reasons.append(i.reason_code)
    return level, sorted(set(reasons))


def trace_id(tool: str, payload: str) -> str:
    return hashlib.sha1(f"{tool}\n{payload}".encode("utf-8")).hexdigest()[:12]
