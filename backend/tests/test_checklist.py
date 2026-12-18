"""7-2 — 41 items & 25-change mapping compared one-to-one against the preserved requirements text."""
import re
from pathlib import Path

from app import checklist41

REQ = (Path(__file__).resolve().parents[2] / "docs" / "REQUIREMENTS.md").read_text(encoding="utf-8")


def spec_items():
    sec = REQ.split("### [6-2.")[1].split("### [6-3.")[0]
    return [(int(n), t.strip()) for n, t in re.findall(r"^(\d{2})\. (.+?) — ", sec, re.M)]


def spec_changes():
    sec = REQ.split("### [6-3.")[1].split("### [6-4.")[0]
    return [(lab.strip(), [int(x) for x in nums.split(",")]) for lab, nums in re.findall(r"^- (.+?) → ([\d, ]+)$", sec, re.M)]


def test_41_items_exact_names_order_no_gaps_no_dupes():
    spec = spec_items()
    assert len(spec) == 41
    impl = [(n, t) for n, t, _, _ in checklist41.ITEMS]
    assert impl == spec
    assert [n for n, _ in impl] == list(range(1, 42))
    assert len({t for _, t in impl}) == 41
    assert set(checklist41.QUESTIONS) == set(range(1, 42))


def test_25_change_mapping_exact():
    spec = spec_changes()
    assert len(spec) == 25
    impl = [(lab, items) for _, lab, items in checklist41.CHANGES]
    assert impl == spec


def build(texts, profile=None, ledger=None, cfv=None, logged=None, states=None):
    recs = [{"record": i, "date": "2026-12-18", "text": t} for i, t in enumerate(texts)]
    p = {"sido": "서울특별시", "sigungu": "중구", "age": 82, "contract_first_visit": cfv, **(profile or {})}
    return checklist41.build(recs, p, ledger or [], logged, states or {})


def nos(res, key=None):
    if key:
        return [i["no"] for i in res[key]]
    return sorted(i["no"] for k in ("first", "also") for i in res[k])


def test_bereavement():
    r = build(["지난달 남편분이 돌아가셔서 많이 우심."])
    assert nos(r) == [11, 12, 13, 14]
    assert nos(r, "first") == [11, 12] and nos(r, "also") == [13, 14]


def test_junggu_move_in():
    r = build(["지난주 중구로 이사 오셔서 짐 정리 중."])
    assert sorted(nos(r)) == sorted([14, 15, 17, 18, 16, 30, 40, 41, 28])
    assert nos(r, "first") == [14, 15]


def test_region_display_conditions():
    r = build(["지난주 이사 오셨음."], profile={"sigungu": "마포구"})
    assert 40 not in nos(r) and 41 not in nos(r)
    r = build(["정기적으로 투석을 받으러 다니심."], profile={"sido": "경기도", "sigungu": "수원시"})
    assert 36 not in nos(r) and 35 in nos(r)
    r = build(["지난주 이사 오셨음."], profile={"age": 60})
    assert 40 not in nos(r)


def test_first_visit_conflict():
    r = build([""], cfv="2026-03-01", logged="2026-03-03")
    assert nos(r) == [3]
    assert "2026-03-01" in r["first"][0]["evidence"][0]["ledger"]


def test_negative_cases_not_auto_generated():
    assert nos(build(["옆집 할머니 배우자가 사망하셨다고 들음."])) == []
    assert nos(build(["이사를 가려다가 이사를 취소함."])) == []
    assert nos(build(["아들이 보청기를 교체했다고 함."])) == []
    assert nos(build(["내년에 이사할 계획이라고 하심."])) == []


def test_union_and_dedup_with_merged_evidence():
    r = build(["남편분이 돌아가셨음.", "지난주 이사 오셨음."])
    items = {i["no"]: i for k in ("first", "also") for i in r[k]}
    assert len(items[14]["evidence"]) == 2 and "배우자와 사별" in items[14]["change"] and "이사·전입" in items[14]["change"]
    assert sorted(items) == sorted(set([11, 12, 13, 14, 15, 17, 18, 16, 30, 40, 41, 28]))


def test_dementia_not_applied_ledger_then_stops_after_application():
    led = [{"category": "dementia_treatment", "status": "not_applied", "program_name": "치매치료관리비 지원"}]
    assert nos(build([""], ledger=led)) == [5]
    led2 = led + [{"category": "dementia_treatment", "status": "applying", "program_name": "치매치료관리비 지원"}]
    assert nos(build([""], ledger=led2)) == []


def test_states_move_items_to_done():
    r = build(["남편분이 돌아가셨음."])
    ek = r["first"][0]["evidence_key"]
    r2 = build(["남편분이 돌아가셨음."], states={(11, ek): "done"})
    assert 11 in nos(r2, "done") and 11 not in nos(r2)
    # a new event (new evidence) re-opens review
    r3 = build(["남편분이 돌아가셨음.", "남편분 상을 당하신 뒤 다시 서류를 찾으심."], states={(11, ek): "done"})
    assert 11 in nos(r3)


def test_checklist_endpoint_and_manual_search(env_factory):
    env = env_factory()
    H = env.login()
    vid = env.visit_id(H, "최복남")
    db = env.app.state.db
    # finish 김순자 09:00 is not required (different client); start 최복남
    env.start(H, vid)
    w = env.welfare(H, vid)
    first = [i["no"] for i in w["checklist"]["first"]]
    assert 3 in first and 5 in first  # first-visit mismatch + ledger 미신청
    item = next(i for i in w["checklist"]["first"] if i["no"] == 5)
    r = env.c.put(f"/api/app/visits/{vid}/checklist/5", headers=H, json={"evidence_key": item["evidence_key"], "state": "not_applicable"})
    assert r.status_code == 200
    w = env.welfare(H, vid)
    assert 5 in [i["no"] for i in w["checklist"]["done"]]
    s = env.c.get(f"/api/app/checklist/search?visit_id={vid}&q=교통비", headers=H).json()
    assert [i["no"] for i in s["items"]] == [41]
    assert db.one("SELECT COUNT(*) n FROM cases")["n"] == 0  # checklist state alone never creates a case
