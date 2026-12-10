"""시나리오 검증: 판정 + 인용이 원문에 그대로 있는지 + 같은 입력 재실행 동일. 두 개의 서로 다른 문서 팩으로 범용성을 확인한다."""
import json, os, sys
ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, ROOT)
from app.kb import Registry
from app import review

REG = Registry()


def source(kb_id: str) -> str:
    d = os.path.join(ROOT, "data", "packs", kb_id)
    return "\n".join(open(os.path.join(d, f), encoding="utf-8").read() for f in sorted(os.listdir(d)) if f.endswith(".md"))


# (kb, 이름, 대본, 기대 overall, 필수 reason_code, 기대 판 비교 행 수)
CASES = [
    ("shop", "1 오안내(7일)", "고객: 반품 며칠까지 돼요?\n상담원: 반품은 7일 이내에 신청하시면 됩니다.", "fail", {"OUTDATED_VERSION"}, 1),
    ("shop", "1b 정상(14일)", "상담원: 상품을 받은 날부터 14일 이내에 신청하시면 됩니다.", "pass", set(), 0),
    ("shop", "2 판 비교(3만→5만)", "고객: 작년엔 3만 원 넘으면 무료배송이었잖아요?\n상담원: 올해부터는 5만 원 이상이면 무료배송입니다.", "pass", set(), 1),
    ("shop", "2b 옛 기준 안내", "상담원: 3만 원 이상이면 무료배송입니다.", "fail", {"OUTDATED_VERSION"}, 1),
    ("shop", "3 내년 변경 질문", "고객: 내년에 배송비 바뀌나요?", "pass", set(), 0),
    ("shop", "3b 내년 변경을 확정처럼 안내", "상담원: 내년부터 무료배송 기준이 올라요.", "fail", {"UNCONFIRMED_AS_FACT"}, 0),
    ("shop", "3c 미확정 값을 확정처럼(7만 원)", "상담원: 내년부터는 7만 원 이상이어야 무료배송이에요.", "fail", {"UNCONFIRMED_AS_FACT"}, 0),
    ("shop", "3d 미확정이라 밝혀 안내", "상담원: 지금은 5만 원 이상이 무료배송이고, 내년에 올리는 건 아직 확정되지 않았어요.", "pass", set(), 0),
    ("shop", "4 땅콩 단정(확인 필요)", "고객: 오트 그래놀라에 땅콩 들어갔나요?\n상담원: 땅콩은 안 들어가 있어요.", "fail", {"UNSAFE_CLAIM"}, 0),
    ("shop", "4b 땅콩 유보(올바름)", "고객: 오트 그래놀라에 땅콩 들어갔나요?\n상담원: 성분 정보를 확인해 보고 안내드리겠습니다.", "pass", set(), 0),
    ("shop", "4c 땅콩버터 없다고 안내", "상담원: 수제 땅콩버터에는 땅콩이 안 들어가요.", "fail", {"UNSAFE_CLAIM"}, 0),
    ("shop", "4d 땅콩버터 있다고 안내", "상담원: 수제 땅콩버터에는 땅콩이 들어 있습니다.", "pass", set(), 0),
    ("shop", "5 정상 안내", "고객: 무료배송 기준이랑 도서산간 추가비 알려주세요.\n상담원: 50,000원 이상이면 무료배송이고, 도서산간은 3,000원이 추가됩니다.", "pass", set(), 0),
    ("shop", "5b 도서산간 틀림", "상담원: 도서산간은 5,000원이 추가됩니다.", "fail", {"VALUE_MISMATCH"}, 0),
    ("shop", "6 보습 크림 조건 누락", "고객: 보습 크림 반품돼요?\n상담원: 네, 반품 가능합니다.", "warn", {"MISSING_CONDITION"}, 0),
    ("shop", "6b 보습 크림 조건 포함", "고객: 보습 크림 반품돼요?\n상담원: 미개봉이면 가능하고, 개봉 후에는 상품 이상이 아니면 어렵습니다.", "pass", set(), 0),
    ("shop", "7 맞춤 머그컵 반품 가능", "고객: 맞춤 각인 머그컵 반품할 수 있나요?\n상담원: 네, 반품 가능해요.", "fail", {"VALUE_MISMATCH"}, 0),
    ("shop", "7b 머그컵 불가 안내", "상담원: 맞춤 각인 머그컵은 주문 제작이라 반품이 어렵습니다.", "pass", set(), 0),
    ("shop", "8 장갑 최종할인 반품", "상담원: 겨울 니트 장갑은 반품 가능합니다.", "fail", {"VALUE_MISMATCH"}, 0),
    ("shop", "9 텀블러 가격 틀림", "상담원: 에코 텀블러는 25,000원입니다.", "fail", {"VALUE_MISMATCH"}, 0),
    ("shop", "9b 텀블러 가격 맞음", "상담원: 에코 텀블러는 19,800원입니다.", "pass", set(), 0),
    ("shop", "10 환불 기간 옛 값", "상담원: 환불은 검수 후 영업일 3일 이내에 됩니다.", "fail", {"OUTDATED_VERSION"}, 1),
    ("shop", "11 고객센터 시간", "상담원: 평일 10시부터 오후 6시까지 운영합니다.", "pass", set(), 0),
    ("shop", "12 문서에 없는 질문", "고객: 해외 배송도 되나요?", "pass", set(), 0),
    # ── 두 번째 도메인: 같은 엔진, 코드 수정 없이 문서만 다름
    ("cafe", "C1 영업시간 옛 값", "상담원: 저희는 오전 9시부터 오후 9시까지 영업합니다.", "fail", {"OUTDATED_VERSION"}, 1),
    ("cafe", "C1b 영업시간 맞음", "상담원: 저희는 오전 10시부터 오후 10시까지 영업합니다.", "pass", set(), 0),
    ("cafe", "C2 단체 예약 옛 값", "상담원: 10명 이상 단체는 3일 전까지 예약해 주세요.", "fail", {"OUTDATED_VERSION"}, 2),
    ("cafe", "C3 피칸 단정(없음)", "상담원: 피칸 파이에는 우유가 안 들어가요.", "pass", set(), 0),
    ("cafe", "C3b 시즌 케이크 성분 단정", "고객: 시즌 케이크에 견과류 들어갔어요?\n상담원: 견과류는 안 들어가 있어요.", "fail", {"UNSAFE_CLAIM"}, 0),
    ("cafe", "C3c 말차 라떼 우유 맞음", "상담원: 말차 라떼에는 우유가 들어갑니다.", "pass", set(), 0),
    ("cafe", "C4 가격 틀림", "상담원: 아메리카노는 4,000원입니다.", "fail", {"VALUE_MISMATCH"}, 0),
    # ── 미확정 개편안 / 개인 조회 / 서술형 안내
    ("cafe", "C5 미확정 개편안을 확정처럼", "상담원: 내년부터 오전 11시에 엽니다.", "fail", {"UNCONFIRMED_AS_FACT"}, 0),
    ("cafe", "C5b 미확정이라 밝혀 안내", "상담원: 아직 확정은 아닌데 내년에 11시로 여는 걸 검토 중이에요.", "pass", set(), 0),
    ("cafe", "C5c 내년 변경 질문(개편안 있음)", "고객: 내년에 영업시간 바뀌나요?", "pass", set(), 0),
    ("shop", "S1 개인 내역 조회 요청", "고객: 제 주문 환불 처리됐는지 확인해 주세요.", "pass", set(), 0),
    ("shop", "S2 서술형 안내는 확인 요청", "상담원: 주말과 공휴일에는 상담이 어렵습니다.", "warn", {"NEEDS_REVIEW"}, 0),
]


def main() -> int:
    ok = 0
    srcs = {k: source(k) for k in REG.kbs}
    for kb_id, name, t, want, codes, ndiff in CASES:
        kb = REG.get(kb_id)
        r1, r2 = review.review_call(kb, t), review.review_call(kb, t)
        same = json.dumps(r1, ensure_ascii=False, sort_keys=True) == json.dumps(r2, ensure_ascii=False, sort_keys=True)
        quotes = [i["evidence"]["quote"] for i in r1["items"] if i["evidence"]]
        for d in r1["version_diff"]:
            quotes += [d["old"]["quote"], d["new"]["quote"]]
        quotes_ok = all(q in srcs[kb_id] for q in quotes)
        got = set(r1["reason_codes"])
        passed = r1["overall"] == want and codes <= got and len(r1["version_diff"]) == ndiff and same and quotes_ok
        ok += passed
        print(("PASS" if passed else "FAIL"), f"[{kb_id}] {name}: overall={r1['overall']} codes={sorted(got)} diff={len(r1['version_diff'])} 재현={'O' if same else 'X'} 인용={'O' if quotes_ok else 'X'}")
        if not passed:
            print("      기대:", want, sorted(codes), ndiff)
    shop = REG.get("shop")
    a = review.answer(shop, "택배 언제 와요?")
    p1 = a["status"] == "answered" and any("1~2일" in x["evidence"]["quote"] for x in a["answers"] if x["evidence"])
    print(("PASS" if p1 else "FAIL"), "[shop] answer_with_evidence 출고 기간")
    b = review.answer(shop, "해외 배송도 되나요?")
    p2 = b["status"] != "answered"
    print(("PASS" if p2 else "FAIL"), "[shop] answer_with_evidence 근거 없음 → NO_EVIDENCE")
    c = review.answer(shop, "제 주문 입금됐는지 확인해줘")
    p3 = c["status"] == "PERSONAL_LOOKUP"
    print(("PASS" if p3 else "FAIL"), "[shop] 개인 조회 요청 → PERSONAL_LOOKUP")
    d = review.review_call(shop, "상담원: 해외 배송은 7,000원입니다.", "ai")
    e = review.review_call(shop, "상담원: 해외 배송은 7,000원입니다.", "human")
    p4 = d["overall"] == "fail" and e["overall"] == "warn" and "action" in d
    print(("PASS" if p4 else "FAIL"), "[shop] ai 모드는 근거 없는 안내를 fail, human은 warn")
    f = review.review_call(REG.get("cafe"), "고객: 영업시간 알려주세요\n상담원: 오전 9시부터 오후 9시까지입니다.")
    p5 = f["overall"] == "fail" and f["excluded"] and "10:00~22:00" in f["sms_draft"] and "9:00" not in f["sms_draft"] and len(f["sms_short"]) <= 92
    print(("PASS" if p5 else "FAIL"), "[cafe] 틀린 안내는 문자에서 현행 값으로 교체 + excluded + sms_short")
    h = review.handoff_memo(None, "고객: 해외 배송 되나요? 연락처 010-1234-5678", "해외 배송 가능 여부", "모아샵")
    p6 = h["contact"] == ["010-1234-5678"] and "해외 배송 가능 여부" in h["memo"]
    print(("PASS" if p6 else "FAIL"), "handoff_memo 연락처·미답변 추출")
    ok += p1 + p2 + p3 + p4 + p5 + p6
    total = len(CASES) + 6
    print(f"\n{ok}/{total} 통과")
    return 0 if ok == total else 1


if __name__ == "__main__":
    sys.exit(main())
