"""Virtual demo data only. Passwords are random per installation (never hard-coded)."""
from __future__ import annotations

import secrets
import uuid
from datetime import date, timedelta
from pathlib import Path

from .auth import hash_password
from .db import DB, dumps

CLIENTS = [
    # id, no, center, name, age, grade, sido, sigungu, income, alone, mobility, expiry_offset, family
    ("cl-kim", "D-1001", "ct-1", "김순자", 82, "3등급", "서울특별시", "중구", "기초연금 수급(확인됨)", "예", "보행 불안", 200, ["김민수"]),
    ("cl-lee", "D-1002", "ct-1", "이영희", 79, "4등급", "서울특별시", "서대문구", "미확인", "예", "독립 보행", 310, ["박상철"]),
    ("cl-park", "D-1003", "ct-1", "박정숙", 85, "2등급", "서울특별시", "마포구", "미확인", "아니오(배우자 동거)", "보행기 사용", 150, ["최영호"]),
    ("cl-choi", "D-1004", "ct-1", "최복남", 88, "3등급", "서울특별시", "중구", "미확인", "미확인", "미확인", 58, ["최정훈"]),
    ("cl-jung", "D-1005", "ct-1", "정말순", 77, "5등급", "서울특별시", "종로구", "미확인", "미확인", "미확인", 400, []),
    ("cl-han", "D-2001", "ct-2", "한옥자", 90, "1등급", "경기도", "수원시", "미확인", "미확인", "미확인", 120, []),
]

# caregiver1 sees kim/lee/park/choi; caregiver2 sees jung; caregiver3 (other center) sees han
ASSIGN = {"cg-1": ["cl-kim", "cl-lee", "cl-park", "cl-choi"], "cg-2": ["cl-jung"], "cg-3": ["cl-han"]}

TODAY_SCHEDULE = [
    ("cg-1", "cl-kim", "09:00", "11:00", "a"),
    ("cg-1", "cl-lee", "11:30", "12:30", "a"),
    ("cg-1", "cl-park", "13:00", "14:00", "a"),
    ("cg-1", "cl-choi", "14:30", "15:30", "a"),
    ("cg-1", "cl-kim", "16:00", "17:00", "b"),
    ("cg-2", "cl-jung", "10:00", "12:00", "a"),
    ("cg-3", "cl-han", "10:00", "12:00", "a"),
]

HISTORY = {
    "cl-kim": [
        (4, "무릎이 시리다고 하심. 보일러에서 덜컹거리는 소리가 남."),
        (11, "식사는 잘 하심. 산책을 10분 정도 함께 함."),
        (19, "아드님이 이번 달 말에 해외 출장을 간다고 하셨다고 함."),
    ],
    "cl-lee": [
        (3, "주말에는 혼자 계셔서 끼니를 대충 드신다고 하심."),
        (10, "도시락은 잘 받고 계심."),
    ],
    "cl-park": [
        (6, "도시락은 평일에 오는데 주말에는 배우자분이 차려 드리기 힘들다고 하심."),
    ],
    "cl-choi": [
        (8, "기분이 좋아 보이심. 손주 이야기를 많이 하심."),
    ],
}


def _uid(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


def seed_base(db: DB, today: date, cred_path: Path | None) -> dict[str, str]:
    """Create centers/users/clients/ledger once. Returns generated credentials (also written to cred_path)."""
    if db.one("SELECT 1 AS x FROM users LIMIT 1"):
        return {}
    creds = {}
    db.execute("INSERT INTO centers VALUES('ct-1','끄덕 시연 재가센터(가상)')")
    db.execute("INSERT INTO centers VALUES('ct-2','다른 시연 재가센터(가상)')")
    users = [
        ("cg-1", "caregiver1", "caregiver", "ct-1", "한미래 요양보호사"),
        ("cg-2", "caregiver2", "caregiver", "ct-1", "오세린 요양보호사"),
        ("cg-3", "caregiver3", "caregiver", "ct-2", "장도윤 요양보호사"),
        ("cs-1", "center1", "center", "ct-1", "송지현 행정처리원"),
        ("cs-2", "center2", "center", "ct-2", "문하늘 행정처리원"),
    ]
    for uid, uname, role, ct, dn in users:
        pw = secrets.token_urlsafe(9)
        creds[uname] = pw
        db.execute("INSERT INTO users(id,username,role,center_id,display_name,pw_hash) VALUES(?,?,?,?,?,?)",
                   (uid, uname, role, ct, dn, hash_password(pw)))
    for (cid, no, ct, name, age, grade, sido, sgg, inc, alone, mob, exp, fam) in CLIENTS:
        db.execute(
            "INSERT INTO clients(id,client_no,center_id,name,age,grade,sido,sigungu,income_class,lives_alone,mobility,cert_expiry,contract_first_visit,first_visit_logged,family_names) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (cid, no, ct, name, age, grade, sido, sgg, inc, alone, mob, (today + timedelta(days=exp)).isoformat(),
             (today - timedelta(days=292)).isoformat(),
             # 방문일지상 첫 방문일: 최복남만 계약서와 다르게 기록(확인표 03 시연)
             (today - timedelta(days=290 if cid == "cl-choi" else 292)).isoformat(), dumps(fam)),
        )
        db.execute("INSERT INTO tags(uid,client_id,label,kind) VALUES(?,?,?,?)", (f"DEMO-{no}", cid, f"{name} 시연 태그", "demo"))
    for cg, cls in ASSIGN.items():
        for c in cls:
            db.execute("INSERT INTO assignments VALUES(?,?)", (cg, c))
    now = f"{today.isoformat()}T08:00:00+09:00"
    ledger = [
        ("cl-lee", None, "어르신 도시락 배달(센터 기록)", "center", "meal", "providing", ["mon", "wed", "fri"], None, "담당자가 요일 확인함"),
        ("cl-park", None, "어르신 도시락 배달(센터 기록)", "center", "meal", "providing", ["mon", "tue", "wed", "thu", "fri"], None, "담당자가 요일 확인함"),
        ("cl-choi", None, "장기요양 인정 갱신", "center", "renew", "candidate", [], "not_started", "등록 만료일 기준"),
        ("cl-choi", None, "치매치료관리비 지원", "center", "dementia_treatment", "not_applied", [], None, "치료 중이나 지원 미신청으로 기록됨(가상)"),
    ]
    for cid, code, name, src, cat, st, days, rs, note in ledger:
        db.execute(
            "INSERT INTO ledger(id,client_id,program_code,program_name,source,category,status,days_json,renew_status,note,origin,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (_uid("lg"), cid, code, name, src, cat, st, dumps(days), rs, note, "seed", now))
    # A previous center reply waiting for the 09:00 visit of 김순자, with one required question.
    rid = _uid("rp")
    db.execute("INSERT INTO replies(id,client_id,version,text,status,updated_by,updated_at) VALUES(?,?,?,?,?,?,?)",
               (rid, "cl-kim", 1, "지난번 말씀하신 안전손잡이는 구청 담당과 확인 중입니다. 오늘 설치됐는지 한 번 봐 주세요.", "saved", "cs-1", now))
    db.execute("INSERT INTO handover(id,client_id,kind,payload_json,created_at) VALUES(?,?,?,?,?)",
               (_uid("ho"), "cl-kim", "reply", dumps({"reply_id": rid, "version": 1}), now))
    db.execute("INSERT INTO required_questions(id,client_id,qtype,status,rq_version,set_by_reply_id,updated_at) VALUES(?,?,?,?,?,?,?)",
               (_uid("rq"), "cl-kim", "handrail", "active", 1, rid, now))
    if cred_path:
        cred_path.parent.mkdir(parents=True, exist_ok=True)
        lines = ["# 끄덕 시연 계정 (가상). 이 파일은 Git 에서 제외됩니다. 처음 실행 때 무작위로 만들어졌습니다."]
        lines += [f"{k}\t{v}" for k, v in creds.items()]
        cred_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return creds


def ensure_admin(db: DB, cred_path: Path | None) -> str | None:
    """Add the system-settings admin account once (existing DBs included). Only this flag opens /api/admin/*.
    Ordinary center staff (center1, center2) stay non-admin. Returns the generated password when newly created."""
    if db.one("SELECT 1 AS x FROM users WHERE is_admin=1 LIMIT 1"):
        return None
    if db.one("SELECT 1 AS x FROM users WHERE username='admin1'"):
        return None
    pw = secrets.token_urlsafe(12)
    db.execute("INSERT INTO users(id,username,role,center_id,display_name,pw_hash,is_admin) VALUES(?,?,?,?,?,?,1)",
               ("ad-1", "admin1", "center", "ct-1", "시스템 관리자", hash_password(pw)))
    if cred_path:
        cred_path.parent.mkdir(parents=True, exist_ok=True)
        with cred_path.open("a", encoding="utf-8") as f:
            f.write(f"admin1\t{pw}\n")
    return pw


def ensure_today(db: DB, today: date, force: bool = False) -> None:
    """Create today's (KST) schedule + 30-day history if absent. Demo only."""
    t = today.isoformat()
    existing = db.one("SELECT COUNT(*) AS n FROM visits WHERE date=? AND seeded_history=0", (t,))
    if existing["n"] and not force:
        return
    if force:
        ids = [r["id"] for r in db.all("SELECT id FROM visits WHERE date=? AND seeded_history=0", (t,))]
        for vid in ids:
            for tbl in ("memos", "analyses", "rq_answers", "field_status", "care_records", "rec_jobs"):
                db.execute(f"DELETE FROM {tbl} WHERE visit_id=?", (vid,))
            db.execute("UPDATE handover SET delivered_visit_id=NULL WHERE delivered_visit_id=?", (vid,))
            db.execute("DELETE FROM handover WHERE source_visit_id=?", (vid,))
            db.execute("DELETE FROM visits WHERE id=?", (vid,))
    for cg, cl, s, e, suffix in TODAY_SCHEDULE:
        db.execute("INSERT INTO visits(id,client_id,caregiver_id,date,sched_start,sched_end) VALUES(?,?,?,?,?,?)",
                   (f"v-{t.replace('-', '')}-{cl[3:]}-{suffix}", cl, cg, t, s, e))
    # history (only once per date window)
    for cl, items in HISTORY.items():
        cg = next(k for k, v in ASSIGN.items() if cl in v)
        for days_ago, text in items:
            d = (today - timedelta(days=days_ago)).isoformat()
            vid = f"vh-{d.replace('-', '')}-{cl[3:]}"
            if db.one("SELECT 1 AS x FROM visits WHERE id=?", (vid,)):
                continue
            db.execute("INSERT INTO visits(id,client_id,caregiver_id,date,sched_start,sched_end,status,start_method,started_at,ended_at,end_method,seeded_history) "
                       "VALUES(?,?,?,?,?,?,?,?,?,?,?,1)",
                       (vid, cl, cg, d, "09:00", "11:00", "recorded", "demo", f"{d}T09:00:00+09:00", f"{d}T11:00:00+09:00", "demo"))
            import hashlib
            db.execute("INSERT INTO memos(visit_id,version,text,content_hash,created_at) VALUES(?,?,?,?,?)",
                       (vid, 1, text, hashlib.sha256(text.encode()).hexdigest(), f"{d}T10:50:00+09:00"))
