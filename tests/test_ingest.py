"""코드 수정 없이 새 도메인 문서를 등록해도 같은 엔진이 판 비교·검증을 하는지 확인한다(임대 안내 예시)."""
import os, sys, tempfile
ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, ROOT)
os.environ["STORE_DIR"] = tempfile.mkdtemp()
from app.kb import Registry
from app import review

REG = Registry()
REG.ingest("rental", "RENT-2025", "2025판", "2025-01-01",
           "제1조(보증금) 보증금은 월세의 10배로 한다.\n\n제2조(연체) 월세를 3일 넘게 내지 않으면 연체료 2%를 부과한다.")
REG.ingest("rental", "RENT-2026", "2026판", "2026-01-01",
           "제1조(보증금) 보증금은 월세의 8배로 한다.\n\n제2조(연체) 월세를 5일 넘게 내지 않으면 연체료 3%를 부과한다.")
kb = REG.get("rental")
r = review.review_call(kb, "상담원: 보증금은 월세의 10배입니다.")
assert r["overall"] == "fail" and "OUTDATED_VERSION" in r["reason_codes"], r
r = review.review_call(kb, "상담원: 월세를 5일 넘게 안 내면 연체료 3%를 받습니다.")
assert r["overall"] == "pass", r
r = review.review_call(kb, "상담원: 연체료는 5%입니다.")
assert r["overall"] == "fail", r
d = review.compare_versions(kb)
assert len(d["changes"]) == 3, d   # 10배→8배, 3일→5일, 2%→3%
print("OK ingest/generic domain:", len(d["changes"]), "changes")
