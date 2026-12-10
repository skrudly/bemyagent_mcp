"""한국어 수량 추출(도메인 무관): 금액·기간·시각·비율·개수·나이 등을 종류(kind)와 값 집합으로 정규화한다."""
from __future__ import annotations
import re
from dataclasses import dataclass

KOR_N = {"한": 1, "하나": 1, "두": 2, "둘": 2, "세": 3, "셋": 3, "네": 4, "넷": 4}
WORD_DAYS = {"일주일": 7, "이주일": 14, "하루": 1, "이틀": 2, "사흘": 3, "나흘": 4, "열흘": 10}
ROLES = ("이상", "이하", "미만", "초과", "이내", "까지", "넘", "추가", "왕복", "최소", "최대", "마다")


@dataclass
class Q:
    kind: str
    vals: frozenset
    start: int
    end: int
    raw: str

    def key(self):
        return (self.kind, tuple(sorted(self.vals)))


def _n(s: str) -> float:
    return float(s.replace(",", ""))


def _i(x: float):
    return int(x) if float(x).is_integer() else x


def extract(text: str) -> list[Q]:
    out: list[Q] = []
    taken: list[tuple[int, int]] = []

    def free(a, b):
        return all(b <= s or a >= e for s, e in taken)

    def add(kind, vals, m, group=0):
        a, b = m.span(group)
        if free(a, b):
            taken.append((a, b))
            out.append(Q(kind, frozenset(vals), a, b, text[a:b].strip()))

    # 금액
    for m in re.finditer(r"(\d+(?:\.\d+)?)\s*만\s*(?:(\d[\d,]*)\s*)?원|(\d+(?:\.\d+)?)\s*만(?=\s*(?:넘|이상|이하|미만|초과|짜리|정도))", text):
        base = _n(m[1] or m[3]) * 10000 + (_n(m[2]) if m[2] else 0)
        add("money", [_i(base)], m)
    for m in re.finditer(r"(\d+)\s*천\s*원", text):
        add("money", [int(m[1]) * 1000], m)
    for m in re.finditer(r"(\d[\d,]*(?:\.\d+)?)\s*원", text):
        add("money", [_i(_n(m[1]))], m)
    # 비율
    for m in re.finditer(r"(\d+(?:\.\d+)?)\s*(?:%|퍼센트|프로)", text):
        add("percent", [_i(_n(m[1]))], m)
    # 시각(문장 안의 모든 시각을 한 묶음으로)
    pts, spans = [], []
    for m in re.finditer(r"(\d{1,2}):(\d{2})", text):
        pts.append(int(m[1]) * 60 + int(m[2])); spans.append(m.span())
    for m in re.finditer(r"(오전|오후|저녁|아침)?\s*(\d{1,2})\s*시(?!간)(?:\s*(\d{1,2})\s*분)?", text):
        if any(a <= m.start(2) < b for a, b in spans):
            continue
        h = int(m[2]) + (12 if m[1] in ("오후", "저녁") and int(m[2]) < 12 else 0)
        pts.append(h * 60 + (int(m[3]) if m[3] else 0)); spans.append(m.span())
    if pts:
        a, b = min(s for s, _ in spans), max(e for _, e in spans)
        if free(a, b):
            taken.append((a, b))
            out.append(Q("time", frozenset(pts), a, b, text[a:b].strip()))
    # 기간(일·주)
    for m in re.finditer(r"(?<!월)(?<!월 )(\d+)\s*[~\-～]\s*(\d+)\s*(?:영업\s*)?일(?!주)", text):
        add("days", [int(m[1]), int(m[2])], m)
    for w, v in WORD_DAYS.items():
        for m in re.finditer(w, text):
            add("days", [v], m)
    for m in re.finditer(r"(\d+)\s*주(?:일)?(?:간)?", text):
        add("days", [int(m[1]) * 7], m)
    for m in re.finditer(r"(?<!월)(?<!월 )(\d+)\s*(?:영업\s*)?일(?!주)", text):
        add("days", [int(m[1])], m)
    for m in re.finditer(r"(\d+(?:\.\d+)?)\s*배(?!송|달|터|우|경|추|열|치|려|출|상|당|분)", text):
        add("ratio", [_i(_n(m[1]))], m)
    for m in re.finditer(r"(\d+(?:\.\d+)?)\s*(㎡|평|kg|g|ml|mL|L|ℓ|km|cm|mm)(?![A-Za-z])", text):
        add("measure:" + m[2], [_i(_n(m[1]))], m)
    for m in re.finditer(r"(\d+)\s*(?:개월|달)", text):
        add("month", [int(m[1])], m)
    for m in re.finditer(r"(?:만\s*)?(\d+)\s*세", text):
        add("age", [int(m[1])], m)
    for m in re.finditer(r"(\d+|한|두|세|네|하나|둘|셋|넷)\s*(장|개|명|회|건|번|인|권|병|잔)", text):
        v = int(m[1]) if m[1].isdigit() else KOR_N[m[1]]
        add("count:" + m[2], [v], m)
    out.sort(key=lambda q: q.start)
    return out


def window(text: str, q: Q) -> str:
    return text[max(0, q.start - 30):q.start] + " " + text[q.end:q.end + 14]


_ROLE_NORM = {"넘": "이상", "초과": "이상", "까지": "이내"}


def role_words(text: str, q: Q) -> set[str]:
    w = text[max(0, q.start - 12):q.start] + " " + text[q.end:q.end + 9]
    return {_ROLE_NORM.get(r, r) for r in ROLES if r in w}
