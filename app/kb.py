"""지식 베이스: 문서 팩 적재 → 문장 단위 조각, 판(版) 정렬, 레코드(표) 파싱, BM25 검색. 도메인 규칙은 pack.json에만 둔다."""
from __future__ import annotations
import hashlib, json, math, os, re
from collections import Counter
from dataclasses import dataclass, field

PACKS_DIR = os.environ.get("PACKS_DIR", os.path.join(os.path.dirname(__file__), "..", "data", "packs"))
USER_DIR = os.environ.get("STORE_DIR", "/tmp/evidence-kb")
HEAD = re.compile(r"^\[(?P<doc>[^|\]]+?)\s*\|\s*(?P<ver>[^|\]]+?)\s*\|\s*시행일\s*(?P<date>\d{4}-\d{2}-\d{2})(?:\s*\|\s*(?P<flag>미확정))?\]\s*(?P<body>.+)$", re.S)
ARTICLE = re.compile(r"^제(?P<no>\d+)조\((?P<title>[^)]+)\)\s*")
UNKNOWN = re.compile(r"(확인\s*필요|미확인|미정|추후|TBD|문의)")
JOSA = re.compile(r"(하시면|합니다|됩니다|한다|된다|하고|하는|하면|해야|했다|해요|으로|에서|에게|입니다|이랑|이다|은|는|이|가|을|를|에|의|도|로|과|와|랑|만|께|요)$")
STOP = {"그", "저", "및", "등", "수", "것", "때", "경우", "있", "없", "하", "되", "네", "예", "아", "제", "더", "좀", "저희", "우리", "오전", "오후", "아침", "저녁", "올해", "내년", "작년", "혹시", "그럼", "근데", "지금", "정말", "와요", "오나요", "돼요", "되나요", "됩니다", "되는", "해요", "하나요", "있나요", "있어요", "가능해요", "가능한가요", "주세요", "알려주세요", "싶어요"}
QWORDS = {"언제", "얼마", "며칠", "어떻게", "가능", "알려", "주세", "되나요", "나요", "까요", "인가요", "건가요", "얼마나"}


def stem(w: str) -> str:
    for _ in range(2):
        s = JOSA.sub("", w)
        if len(s) < 2:
            break
        w = s
    return w


def stems(text: str, drop_q: bool = True) -> list[str]:
    out = []
    for w in re.findall(r"[0-9A-Za-z가-힣]+", text):
        if re.search(r"\d", w):
            continue
        if JOSA.fullmatch(w):
            continue                       # "입니다" 같은 어미만 남는 단어
        s = stem(w)
        if len(s) >= 2 and s not in STOP and not (drop_q and any(s.startswith(q) for q in QWORDS)):
            out.append(s)
    return out


def fz(t: str, pool) -> bool:
    """어미·조사가 붙은 형태까지 허용하는 어간 일치."""
    if t in pool:
        return True
    return len(t) >= 2 and any(len(w) >= 2 and (w.startswith(t) or t.startswith(w)) for w in pool)


def terms(text: str) -> list[str]:
    out = []
    for s in stems(text, drop_q=False):
        out.append(s)
        out.extend(s[i:i + 2] for i in range(len(s) - 1))
    return out


def family_of(doc: str) -> str:
    return re.sub(r"[-_ ]?(?:v?\d{4}(?:[-_]\d{2})?|v\d+)(?:[-_ ]?판)?$", "", doc.strip()) or doc


@dataclass
class Sent:
    id: int
    doc: str
    family: str
    version: str
    date: str
    article: str
    heading: str
    text: str                    # 원문 그대로 인용 가능한 조각
    governing: str = ""          # 목록 항목의 상위 문장(예: "다음 각 호에 해당하면 ~할 수 없다.")
    entity: str = ""             # 레코드(표)의 대표 이름
    fields: dict = field(default_factory=dict)
    segs: list = field(default_factory=list)
    status: str = "current"          # current | past | unconfirmed(미확정 개편안)
    current: bool = True

    @property
    def idx_text(self) -> str:
        return f"{self.heading} {self.governing} {self.text}"


def _spans(body: str) -> list[tuple[int, int]]:
    """본문을 문장/항목 (시작, 끝) 오프셋으로 나눈다. 원문 그대로 자르므로 인용은 항상 원문의 부분 문자열이다."""
    cuts = {0}
    for m in re.finditer(r"[.?!]\s+", body):
        if re.search(r"(?:^|\s)\d+$", body[:m.start()]):
            continue            # "1. " 같은 항목 번호 뒤에서는 자르지 않는다
        cuts.add(m.end())
    for m in re.finditer(r"(?<=\s)(?=[①-⑩])|(?<=\s)(?=\d+\.\s)", body):
        cuts.add(m.start())
    pts = sorted(cuts) + [len(body)]
    spans = []
    for a, b in zip(pts, pts[1:]):
        seg = body[a:b]
        lead = len(seg) - len(seg.lstrip())
        trail = len(seg) - len(seg.rstrip())
        if seg.strip():
            spans.append((a + lead, b - trail))
    return spans


def parse_paragraph(raw: str, doc_default: str = ""):
    raw = raw.strip()
    m = HEAD.match(raw)
    unconf = False
    if m:
        doc, ver, date, body = m["doc"].strip(), m["ver"].strip(), m["date"], m["body"].strip()
        unconf = bool(m["flag"])
    else:
        doc, ver, date, body = doc_default, "", "0000-00-00", raw
    article, heading = "", ""
    a = ARTICLE.match(body)
    if a:
        article, heading = f"제{a['no']}조", f"제{a['no']}조({a['title']})"
        body = body[a.end():]
    sents: list[Sent] = []
    if body.count("|") >= 2:
        segs = [x.strip() for x in body.split("|")]
        head = segs[0]
        entity = head.split(":", 1)[1].strip() if ":" in head else head
        sents.append(Sent(0, doc, family_of(doc), ver, date, article, heading, body, entity=entity, segs=segs))
        return _mark(sents, unconf)
    gov = ""
    for a0, b0 in _spans(body):
        t = body[a0:b0]
        is_item = bool(re.match(r"^(?:\d+\.\s|[①-⑩])", t))
        if re.match(r"^(?:다만|단,|단\s)", t) and sents:
            prev = sents[-1]
            prev.text = body[body.index(prev.text):b0] if prev.text in body else prev.text + " " + t
            continue
        if not is_item:
            gov = t
            sents.append(Sent(0, doc, family_of(doc), ver, date, article, heading, t))
        else:
            sents.append(Sent(0, doc, family_of(doc), ver, date, article, heading, t,
                              governing=gov if re.match(r"^\d+\.\s", t) else ""))
    return _mark(sents, unconf)


def _mark(sents: list, unconf: bool) -> list:
    if unconf:
        for x in sents:
            x.status = "unconfirmed"
    return sents


def assign_fields(sents: list[Sent]) -> None:
    """같은 문서·같은 칸 수의 레코드들에서 칸별 공통 단어 접두어를 라벨로 삼는다(값은 라벨 뒤 나머지)."""
    groups: dict[tuple, list[Sent]] = {}
    for s in sents:
        if s.segs:
            groups.setdefault((s.doc, len(s.segs)), []).append(s)
    for rows in groups.values():
        n = len(rows[0].segs)
        labels = {}
        for i in range(1, n):
            wl = [r.segs[i].split() for r in rows]
            pre = 0
            while True:
                col = {w[pre] if len(w) > pre + 1 else None for w in wl}
                if None in col or len(col) != 1:
                    break
                pre += 1
            labels[i] = max(pre, 1)
        for r in rows:
            f = {}
            head = r.segs[0]
            if ":" in head:
                k, v = head.split(":", 1)
                f[k.strip()] = v.strip()
            for i in range(1, n):
                w = r.segs[i].split()
                f[" ".join(w[:labels[i]])] = " ".join(w[labels[i]:])
            r.fields = f


@dataclass
class Pack:
    kb_id: str
    title: str
    synonyms: dict
    field_aliases: dict
    sents: list[Sent]
    docs: list[dict]


class KB:
    def __init__(self, pack: Pack):
        self.pack = pack
        self.sents = pack.sents
        self.entities = [s for s in self.sents if s.entity]
        fam_latest: dict[str, str] = {}
        for s in self.sents:
            if s.status != "unconfirmed":
                fam_latest[s.family] = max(fam_latest.get(s.family, ""), s.date)
        for s in self.sents:
            if s.status == "unconfirmed":
                s.current = False
            else:
                s.current = s.date == fam_latest[s.family]
                s.status = "current" if s.current else "past"
        self.fam_latest = fam_latest
        self._tok = [(s, Counter(terms(s.idx_text))) for s in self.sents]
        self.n = len(self.sents)
        self.avg = sum(sum(t.values()) for _, t in self._tok) / max(self.n, 1)
        self.df: Counter = Counter()
        for _, t in self._tok:
            self.df.update(t.keys())

    # ── 검색
    def expand(self, q: str) -> str:
        extra = []
        for k, vs in self.pack.synonyms.items():
            if k in q:
                extra.extend(vs)
        return q + " " + " ".join(extra)

    def search(self, query: str, scope: str = "current", k: int = 5) -> list[tuple[float, Sent]]:
        qt = Counter(terms(self.expand(query)))
        scored = []
        for s, t in self._tok:
            if scope == "current" and not s.current:
                continue
            if scope == "unconfirmed" and s.status != "unconfirmed":
                continue
            if scope == "all" and False:
                continue
            ln = sum(t.values())
            sc = 0.0
            for w, qf in qt.items():
                if w in t:
                    idf = math.log(1 + (self.n - self.df[w] + 0.5) / (self.df[w] + 0.5))
                    f = t[w]
                    sc += idf * f * 2.2 / (f + 1.2 * (0.25 + 0.75 * ln / self.avg))
            if sc > 0:
                scored.append((round(sc, 4), s))
        scored.sort(key=lambda x: (-x[0], x[1].doc, x[1].id))
        return scored[:k]

    def coverage(self, query: str, s: Sent) -> float:
        """질의의 내용어 중 문장이 (동의어 포함) 덮는 비율."""
        qs = set(stems(query))
        if not qs:
            return 0.0
        hay = set(terms(s.idx_text))
        syn = {}
        for k, vs in self.pack.synonyms.items():
            if k in query:
                for v in vs:
                    syn.setdefault(k, set()).update(stems(v))
        cov = 0
        for w in qs:
            bg = {w[i:i + 2] for i in range(len(w) - 1)} or {w}
            alt = set()
            for k, vs in syn.items():
                if w in stems(k) or any(w in x or x in w for x in stems(k)):
                    alt |= vs
            if w in hay or bg & hay and len(bg & hay) / len(bg) >= 0.5 or alt & hay or any(a[:2] in hay for a in alt if len(a) >= 2):
                cov += 1
        return cov / len(qs)

    # ── 판 정렬
    def old_counterparts(self, s: Sent) -> list[Sent]:
        out = []
        base = set(stems(s.text))
        for o in self.sents:
            if o.family != s.family or o.doc == s.doc or o.date >= s.date or o.status == "unconfirmed":
                continue
            if s.article and o.article != s.article:
                continue
            ob = set(stems(o.text))
            j = len(base & ob) / max(len(base | ob), 1)
            if (s.article and j >= 0.25) or j >= 0.5:
                out.append((j, o))
        out.sort(key=lambda x: (-x[0], x[1].date), reverse=False)
        return [o for _, o in sorted(out, key=lambda x: (-x[0], x[1].date))]

    def fingerprint(self) -> str:
        return hashlib.sha256("|".join(sorted(f"{s.doc}|{s.version}|{s.text}" for s in self.sents)).encode("utf-8")).hexdigest()[:12]

    def entity_mentions(self, clause: str) -> list[Sent]:
        flat = clause.replace(" ", "")
        res = []
        for e in self.entities:
            name = e.entity
            tail = name.split()[-1]
            if name.replace(" ", "") in flat or (len(tail) >= 2 and tail in flat):
                res.append(e)
        return res

    def docs(self) -> list[dict]:
        seen: dict[str, dict] = {}
        for s in self.sents:
            d = seen.setdefault(s.doc, {"doc": s.doc, "family": s.family, "version": s.version, "effective": s.date, "units": 0, "st": s.status})
            d["units"] += 1
        for d in seen.values():
            d["status"] = {"current": "현행", "past": "이전 판", "unconfirmed": "미확정 개편안(확정 아님)"}[d.pop("st")]
        return sorted(seen.values(), key=lambda d: (d["family"], d["effective"]))


def load_pack(kb_id: str, base: str) -> Pack:
    d = os.path.join(base, kb_id)
    cfg = {}
    cp = os.path.join(d, "pack.json")
    if os.path.exists(cp):
        cfg = json.load(open(cp, encoding="utf-8"))
    sents: list[Sent] = []
    for fn in sorted(os.listdir(d)):
        if not fn.endswith((".md", ".txt")):
            continue
        text = open(os.path.join(d, fn), encoding="utf-8").read()
        stem_name = os.path.splitext(fn)[0]
        for para in re.split(r"\n\s*\n", text.strip()):
            if para.strip():
                sents.extend(parse_paragraph(para, stem_name))
    for i, s in enumerate(sents):
        s.id = i
    assign_fields(sents)
    return Pack(kb_id, cfg.get("title", kb_id), cfg.get("synonyms", {}), cfg.get("field_aliases", {}), sents, [])


class Registry:
    def __init__(self):
        self.kbs: dict[str, KB] = {}
        self.reload()

    def reload(self):
        self.kbs = {}
        for base in (PACKS_DIR, USER_DIR):
            if not os.path.isdir(base):
                continue
            for kb_id in sorted(os.listdir(base)):
                if os.path.isdir(os.path.join(base, kb_id)):
                    try:
                        self.kbs[kb_id] = KB(load_pack(kb_id, base))
                    except Exception:
                        pass

    def get(self, kb_id: str | None) -> KB:
        if kb_id and kb_id in self.kbs:
            return self.kbs[kb_id]
        if kb_id:
            raise KeyError(f"kb_id '{kb_id}' 없음. 사용 가능: {', '.join(self.kbs)}")
        return next(iter(self.kbs.values()))

    def ingest(self, kb_id: str, name: str, version: str, effective_date: str, text: str, unconfirmed: bool = False) -> dict:
        if not re.fullmatch(r"[A-Za-z0-9_\-]{1,40}", kb_id) or not re.fullmatch(r"[A-Za-z0-9_\-가-힣]{1,60}", name):
            raise ValueError("kb_id/name은 영문·숫자·한글·-_ 만 허용(최대 길이 제한)")
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", effective_date) or len(text) > 200_000:
            raise ValueError("effective_date는 YYYY-MM-DD, 본문은 20만 자 이하")
        d = os.path.join(USER_DIR, kb_id)
        os.makedirs(d, exist_ok=True)
        paras = [p.strip() for p in re.split(r"\n\s*\n", text.strip()) if p.strip()]
        out = "\n\n".join(p if HEAD.match(p) else f"[{name} | {version} | 시행일 {effective_date}{' | 미확정' if unconfirmed else ''}] {p}" for p in paras)
        open(os.path.join(d, f"{name}.md"), "w", encoding="utf-8").write(out + "\n")
        self.reload()
        kb = self.kbs[kb_id]
        return {"kb_id": kb_id, "documents": kb.docs()}
