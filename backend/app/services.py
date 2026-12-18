"""Business logic shared by the caregiver API and the center web."""
from __future__ import annotations

import hashlib
import threading
import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import date, timedelta

from . import checklist41, documents as docs_mod, memo as memo_mod
from .auth import err
from .clock import parse_iso
from .db import dumps, loads
from .memo import TOPIC_LABEL
from .nfc import NFC_LABEL, UidError, normalize_uid, pretty
from .openrouter import CENTER_DRAFT_SCHEMA, PROVIDER_LABEL, AIError
from .pii import deidentify
from .recommend import ACTIVE_LEDGER, Recommender, input_key, norm_name

RQ_DEFS = {
    "lunchbox": ("도시락을 받으셨나요?", ["정상 수령", "미수령", "문제 발생", "확인 못함"]),
    "meal_amount": ("오늘 식사는 얼마나 드셨나요?", ["대부분 드심", "절반 정도", "거의 못 드심", "확인 못함"]),
    "handrail": ("안전손잡이가 설치됐나요?", ["설치 완료", "미설치", "사용 불편", "확인 못함"]),
    "heating": ("난방이 정상적으로 작동하나요?", ["정상 작동", "작동 안 됨", "문제 발생", "확인 못함"]),
    "helper": ("지금 도와줄 분이 계신가요?", ["도움받는 중", "도움 공백", "확인 못함"]),
    "center_request": ("센터가 요청한 사항을 확인하셨나요?", ["확인 완료", "추가 도움 필요", "확인 못함"]),
}
FOLLOWUP_ANSWERS = {"미수령", "문제 발생", "작동 안 됨", "도움 공백", "추가 도움 필요"}
UNSURE = "확인 못함"

HELP_ITEMS = ["도시락 지원", "장기요양 인정 갱신", "안전 손잡이 지원", "이동 보조기구 지원", "난방비 지원",
              "생활비 지원", "의료비 지원", "말벗 서비스", "돌봄 서비스"]
TOPIC_HELP = {"meal": "도시락 지원", "fall": "안전 손잡이 지원", "walk": "이동 보조기구 지원", "home": "난방비 지원",
              "cost": "생활비 지원", "medical": "의료비 지원", "mood": "말벗 서비스", "care": "돌봄 서비스", "renew": "장기요양 인정 갱신"}
HELP_CATEGORY = {"도시락 지원": "meal", "장기요양 인정 갱신": "renew", "안전 손잡이 지원": "fall", "이동 보조기구 지원": "walk",
                 "난방비 지원": "home", "생활비 지원": "cost", "의료비 지원": "medical", "말벗 서비스": "mood", "돌봄 서비스": "care"}
FIELD_OPTIONS = ["이용하지 않음", "일부만 이용 중", "이미 이용 중", "확인 못함"]
RENEW_OPTIONS = ["아직 신청 전", "갱신 진행 중", "갱신 완료", "확인 못함"]

LEDGER_FLOW = {
    "candidate": {"applying", "rejected", "on_hold", "ended"},
    "not_applied": {"candidate", "applying", "ended"},
    "applying": {"approved", "rejected", "on_hold", "ended"},
    "approved": {"receipt_check", "on_hold", "ended"},
    "receipt_check": {"visit_answered", "on_hold", "ended"},
    "visit_answered": {"staff_confirmed", "receipt_check", "ended"},
    "staff_confirmed": {"providing", "ended"},
    "providing": {"providing", "on_hold", "ended"},
    "on_hold": {"candidate", "applying", "approved", "providing", "ended"},
    "rejected": set(), "ended": set(),
}
LEDGER_LABEL = {"candidate": "검토 후보", "not_applied": "미신청", "applying": "신청 중", "approved": "승인", "receipt_check": "수령 확인 요청",
                "visit_answered": "방문 답변", "staff_confirmed": "담당자 확인", "providing": "제공 중", "rejected": "반려",
                "on_hold": "보류", "ended": "종료"}
TERMINAL_CASE = {"withdrawn", "cancelled", "rejected", "done"}
CASE_FILTER = {"pending": {"pending"}, "reviewing": {"reviewing"}, "recheck": {"recheck", "reconfirm_needed"},
               "in_progress": {"in_progress"}, "done": {"done"}, "withdrawn": {"withdrawn", "cancelled", "rejected"}}
RECEIPT_LABEL = "센터 접수 완료 · 기관 미제출"
# Server ↔ app status contract. Only ACCEPTED_STATUSES (with intact evidence for applications) count as a center receipt.
CASE_STATUSES = ("receiving", "pending", "reviewing", "in_progress", "recheck", "reconfirm_needed", "cancelled", "rejected", "withdrawn", "done")
ACCEPTED_STATUSES = {"pending", "reviewing", "in_progress", "recheck", "done"}
EVIDENCE_OK = {"held", "deleted", "none", "destroyed"}  # deleted = the elder asked to delete after the center received it
STATUS_VIEW = {
    # status: (label, next action, retryable)
    "receiving": ("자료 전송 중 · 아직 접수되지 않음", "남은 자료를 유효시간 안에 같은 전송 번호로 다시 보내세요.", True),
    "pending": (RECEIPT_LABEL, "센터 검토를 기다리세요. 회신은 다음 방문 시작 때 알려 드려요.", False),
    "reviewing": ("센터 검토 중 · 기관 미제출", "센터 회신을 기다리세요.", False),
    "in_progress": ("센터 신청 도움 진행 중 · 기관 미제출", "센터 회신을 기다리세요.", False),
    "recheck": ("센터 재확인 중 · 기관 미제출", "센터 회신을 기다리세요.", False),
    "reconfirm_needed": ("센터 재확인 필요 · 자료 소실 또는 만료", "센터가 어르신께 직접 다시 확인해요. 필요하면 설명·녹화를 처음부터 다시 진행하세요.", False),
    "cancelled": ("접수 취소 · 센터 검토 대상 아님", "필요하면 처음부터 다시 신청하세요.", False),
    "rejected": ("센터 반려", "반려 사유를 센터에 확인하세요.", False),
    "withdrawn": ("신청 진행 중단(철회)", "다시 원하시면 처음부터 신청하세요.", False),
    "done": ("센터 처리 완료 · 기관 미제출", "추가로 할 일이 없어요.", False),
}
EVIDENCE_NOTE = {"lost": "서버가 다시 시작되어 센터의 자료 사본이 지워졌어요.", "expired": "보관 시간(30분)이 지나 자료가 지워졌어요.",
                 "deleted": "본인 요청으로 자료를 지웠어요.", "receiving": "", "held": "", "none": "", "destroyed": ""}


def case_view(c: dict, received: list[str] | None = None, expected_parts: list[str] | None = None) -> dict:
    """Single source of truth for what the app may show. accepted=True only when the center really holds the bundle."""
    st, ev = c["status"], c.get("evidence_state") or "none"
    label, nxt, retry = STATUS_VIEW.get(st, ("상태 확인 필요", "센터에 문의하세요.", False))
    app_case = c.get("ctype") == "application"
    accepted = st in ACCEPTED_STATUSES and (not app_case or ev in EVIDENCE_OK or st == "done")
    if app_case and st in ACCEPTED_STATUSES and not accepted:
        label, nxt, retry = STATUS_VIEW["reconfirm_needed"]
    if st == "receiving" and ev == "lost":
        nxt = "서버가 다시 시작되어 받은 자료가 지워졌어요. 유효시간 안에 같은 전송 번호로 다시 보내면 돼요."
    out = {"case_id": c["id"], "status": st, "evidence_state": ev, "ctype": c.get("ctype"), "accepted": accepted,
           "status_label": label, "next_action": nxt, "retryable": retry, "evidence_note": EVIDENCE_NOTE.get(ev, ""),
           "receipt_label": RECEIPT_LABEL if accepted else None}
    if received is not None:
        out["received"] = received
        out["missing"] = [k for k in (expected_parts or []) if k not in received] if st == "receiving" else []
    return out


def _is_sha256(x) -> bool:
    return isinstance(x, str) and len(x) == 64 and all(ch in "0123456789abcdefABCDEF" for ch in x)


def nid(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:16]}"


def sha(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


class Jobs:
    def __init__(self, workers: int = 4):
        self.ex = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="kkd-job")
        self.futures: list[Future] = []
        self.lock = threading.Lock()

    def submit(self, fn, *a) -> Future:
        f = self.ex.submit(fn, *a)
        with self.lock:
            self.futures.append(f)
        return f

    def drain(self, timeout: float = 30) -> None:
        while True:
            with self.lock:
                pending = [f for f in self.futures if not f.done()]
                self.futures = pending
            if not pending:
                return
            for f in pending:
                f.result(timeout=timeout)


class Service:
    def __init__(self, db, clock, settings, ai, public, evidence):
        self.db, self.clock, self.settings, self.ai, self.public, self.evidence = db, clock, settings, ai, public, evidence
        self.jobs = Jobs()
        self.rec = Recommender(settings, ai, public, clock)
        self._rec_lock = threading.Lock()

    # ------------------------------------------------------------------ access
    def client_for_caregiver(self, user: dict, client_id: str) -> dict:
        c = self.db.one("SELECT c.* FROM clients c JOIN assignments a ON a.client_id=c.id WHERE a.caregiver_id=? AND c.id=?",
                        (user["id"], client_id))
        if not c:
            raise err(404, "not_found", "찾을 수 없습니다.")
        return c

    def visit_for_caregiver(self, user: dict, visit_id: str) -> dict:
        v = self.db.one("SELECT * FROM visits WHERE id=? AND caregiver_id=?", (visit_id, user["id"]))
        if not v:
            raise err(404, "not_found", "찾을 수 없습니다.")
        self.client_for_caregiver(user, v["client_id"])
        return v

    def client_for_center(self, user: dict, client_id: str) -> dict:
        c = self.db.one("SELECT * FROM clients WHERE id=? AND center_id=?", (client_id, user["center_id"]))
        if not c:
            raise err(404, "not_found", "찾을 수 없습니다.")
        return c

    def case_for_center(self, user: dict, case_id: str) -> dict:
        c = self.db.one("SELECT * FROM cases WHERE id=? AND center_id=? AND status!='receiving'", (case_id, user["center_id"]))
        if not c:
            raise err(404, "not_found", "찾을 수 없습니다.")
        return c

    # ------------------------------------------------------------------ today
    def today(self, user: dict) -> dict:
        t = self.clock.today()
        rows = self.db.all(
            "SELECT v.*, c.name, c.age, c.grade, c.sido, c.sigungu, c.client_no FROM visits v JOIN clients c ON c.id=v.client_id "
            "JOIN assignments a ON a.client_id=v.client_id AND a.caregiver_id=v.caregiver_id "
            "WHERE v.caregiver_id=? AND v.date=? AND v.seeded_history=0 ORDER BY v.sched_start", (user["id"], t))
        out = []
        for v in rows:
            pending_reply = self.db.one("SELECT COUNT(*) n FROM handover WHERE client_id=? AND kind='reply' AND delivered_visit_id IS NULL",
                                        (v["client_id"],))["n"]
            delivered_reply = self.db.one("SELECT COUNT(*) n FROM handover WHERE delivered_visit_id=? AND kind='reply'", (v["id"],))["n"]
            rq = self.db.one("SELECT COUNT(*) n FROM required_questions WHERE client_id=? AND status='active'", (v["client_id"],))["n"]
            out.append({
                "visit_id": v["id"], "status": v["status"], "sched_start": v["sched_start"], "sched_end": v["sched_end"],
                "client": {"id": v["client_id"], "client_no": v["client_no"], "name": v["name"], "age": v["age"], "grade": v["grade"],
                           "sido": v["sido"], "sigungu": v["sigungu"]},
                "support_count": self.support_count(v["client_id"]),
                "has_center_reply": bool(pending_reply or delivered_reply), "required_count": rq,
                "alerts": self.client_alerts(v["client_id"]),
            })
        return {"today_kst": t, "now_kst": self.clock.iso(), "demo_mode": self.settings.demo_mode, "visits": out}

    def support_count(self, client_id: str) -> int:
        n = self.db.one("SELECT COUNT(*) n FROM topic_state WHERE client_id=? AND status NOT IN ('resolved','unknown')", (client_id,))["n"]
        c = self.db.one("SELECT cert_expiry FROM clients WHERE id=?", (client_id,))
        d = self.cert_days(c["cert_expiry"]) if c else None
        if d is not None and 0 <= d <= 90:
            n += 1
        n += self.db.one("SELECT COUNT(*) n FROM deferrals WHERE client_id=? AND action='deferred'", (client_id,))["n"]
        return n

    def cert_days(self, expiry: str | None) -> int | None:
        if not expiry:
            return None
        return (date.fromisoformat(expiry) - self.clock.now().date()).days

    # ------------------------------------------------------------------ tags / start / end
    def register_tag(self, user: dict, uid: str, client_id: str) -> dict:
        if not self.settings.demo_mode:
            raise err(403, "forbidden", "테스트 태그 등록은 시연 모드에서만 할 수 있습니다.")
        self.client_for_caregiver(user, client_id)
        try:
            uid = normalize_uid(uid)
        except UidError as e:
            raise err(422, "tag_invalid", str(e))
        with self.db.tx():
            ex = self.db.one("SELECT * FROM tags WHERE uid=?", (uid,))
            if ex and ex["client_id"] != client_id:
                raise err(409, "tag_taken", "이미 다른 어르신에게 등록된 태그입니다.")
            if not ex:
                self.db.execute("INSERT INTO tags(uid,client_id,label,kind) VALUES(?,?,?,?)", (uid, client_id, NFC_LABEL, "nfc_test"))
        return {"uid": uid, "uid_display": pretty(uid), "client_id": client_id, "label": "테스트용 실물 태그(공단 인증 아님)"}

    # center admin: change the demo assignment explicitly (never silently)
    def center_tags(self, user: dict) -> list[dict]:
        rows = self.db.all("SELECT t.*, c.name, c.client_no FROM tags t JOIN clients c ON c.id=t.client_id WHERE c.center_id=? AND t.kind='nfc_test' "
                           "ORDER BY c.client_no", (user["center_id"],))
        return [{"uid": r["uid"], "uid_display": pretty(r["uid"]), "client_id": r["client_id"], "client_name": r["name"],
                 "client_no": r["client_no"], "label": r["label"]} for r in rows]

    def center_tag_assign(self, user: dict, uid: str, client_id: str, force: bool) -> dict:
        try:
            uid = normalize_uid(uid)
        except UidError as e:
            raise err(422, "tag_invalid", str(e))
        self.client_for_center(user, client_id)
        with self.db.tx():
            ex = self.db.one("SELECT t.*, c.center_id FROM tags t JOIN clients c ON c.id=t.client_id WHERE t.uid=?", (uid,))
            if ex and ex["center_id"] != user["center_id"]:
                raise err(409, "tag_taken", "다른 센터에 등록된 태그입니다.")
            if ex and ex["kind"] != "nfc_test":
                raise err(409, "tag_taken", "시연 버튼용 태그 번호와 겹칩니다.")
            if ex and ex["client_id"] != client_id and not force:
                raise err(409, "tag_taken", "이미 다른 어르신에게 배정된 태그입니다. 바꾸려면 배정 변경을 확인하세요.")
            if self.db.one("SELECT 1 AS x FROM visits WHERE start_tag=? AND status='in_progress'", (uid,)):
                raise err(409, "tag_in_use", "이 태그로 시작한 방문이 진행 중입니다. 방문을 마친 뒤 바꾸세요.")
            self.db.execute("INSERT OR REPLACE INTO tags(uid,client_id,label,kind) VALUES(?,?,?,?)", (uid, client_id, NFC_LABEL, "nfc_test"))
        return {"ok": True, "items": self.center_tags(user)}

    def center_tag_delete(self, user: dict, uid: str) -> dict:
        try:
            uid = normalize_uid(uid)
        except UidError as e:
            raise err(422, "tag_invalid", str(e))
        t = self.db.one("SELECT t.* FROM tags t JOIN clients c ON c.id=t.client_id WHERE t.uid=? AND c.center_id=? AND t.kind='nfc_test'",
                        (uid, user["center_id"]))
        if not t:
            raise err(404, "not_found", "찾을 수 없습니다.")
        self.db.execute("DELETE FROM tags WHERE uid=?", (uid,))
        return {"ok": True, "items": self.center_tags(user)}

    def _check_tag(self, v: dict, method: str, tag_uid: str | None) -> str:
        if method not in ("nfc", "demo"):
            raise err(422, "invalid", "태그 방식이 올바르지 않습니다.")
        if method == "demo" and not self.settings.demo_mode:
            raise err(403, "forbidden", "시연 태그는 시연 모드에서만 쓸 수 있습니다.")
        if method == "nfc":
            try:
                uid = normalize_uid(tag_uid)
            except UidError as e:
                raise err(422, "tag_invalid", f"태그를 읽지 못했습니다: {e} 다시 대 주세요.")
        else:
            uid = (tag_uid or "").strip().upper()
        t = self.db.one("SELECT * FROM tags WHERE uid=?", (uid,))
        if not t:
            raise err(409, "tag_unknown", "등록되지 않은 태그입니다. 센터 관리자에게 태그 배정을 요청하세요.")
        if t["client_id"] != v["client_id"]:
            raise err(409, "tag_other_client", "다른 어르신의 태그입니다. 이 어르신 댁의 태그를 대 주세요.")
        if method == "demo" and t["kind"] != "demo":
            raise err(409, "method_mismatch", "시연 태그 버튼에는 시연용 태그만 쓸 수 있습니다.")
        if method == "nfc" and t["kind"] != "nfc_test":
            raise err(409, "method_mismatch", "실물 NFC로 읽은 태그가 아닙니다.")
        return uid

    def start_visit(self, user: dict, visit_id: str, method: str, tag_uid: str | None) -> dict:
        with self.db.tx():
            v = self.visit_for_caregiver(user, visit_id)
            if v["status"] == "in_progress":
                raise err(409, "already_started", "이미 시작한 방문입니다.")
            if v["status"] in ("ended", "recorded"):
                raise err(409, "already_ended", "이미 종료한 방문입니다.")
            uid = self._check_tag(v, method, tag_uid)
            other = self.db.one("SELECT id FROM visits WHERE caregiver_id=? AND status='in_progress' AND id!=?", (user["id"], visit_id))
            if other:
                raise err(409, "another_visit_in_progress", "진행 중인 다른 방문을 먼저 종료하세요.")
            earlier = self.db.one("SELECT id FROM visits WHERE client_id=? AND date=? AND sched_start<? AND status IN ('scheduled','in_progress') AND seeded_history=0",
                                  (v["client_id"], v["date"], v["sched_start"]))
            if earlier:
                raise err(409, "wrong_order", "같은 어르신의 앞선 방문을 먼저 마치세요.")
            now = self.clock.iso()
            rqs = self.db.all("SELECT id, qtype, rq_version FROM required_questions WHERE client_id=? AND status='active'", (v["client_id"],))
            self.db.execute("UPDATE visits SET status='in_progress', start_method=?, started_at=?, start_tag=?, rq_snapshot=? WHERE id=?",
                            (method, now, uid, dumps(rqs), visit_id))
            # consume handover — only here (actual start event of the same client)
            self.db.execute("UPDATE handover SET delivered_visit_id=? WHERE client_id=? AND delivered_visit_id IS NULL", (visit_id, v["client_id"]))
        return {"visit": self.visit_detail(user, visit_id), "handover": self.handover(visit_id)}

    def handover(self, visit_id: str) -> dict:
        v = self.db.one("SELECT * FROM visits WHERE id=?", (visit_id,))
        items = self.db.all("SELECT * FROM handover WHERE delivered_visit_id=? ORDER BY created_at", (visit_id,))
        notes, replies, deferred = [], [], []
        for h in items:
            p = loads(h["payload_json"], {})
            if h["kind"] == "note":
                notes.append({"text": p.get("text"), "from_visit_date": p.get("date")})
            elif h["kind"] == "reply":
                r = self.db.one("SELECT * FROM replies WHERE id=?", (p.get("reply_id"),))
                if r and r["status"] == "saved":
                    replies.append({"reply_id": r["id"], "version": r["version"], "text": r["text"], "updated_at": r["updated_at"]})
            elif h["kind"] == "deferred":
                deferred.append({"target_key": p.get("target_key"), "label": p.get("label")})
        unresolved = [{"topic": t["topic"], "label": TOPIC_LABEL.get(t["topic"], t["topic"]), "status": t["status"],
                       "evidence": t["evidence"], "since": t["since"]}
                      for t in self.db.all("SELECT * FROM topic_state WHERE client_id=? AND status NOT IN ('resolved','unknown')", (v["client_id"],))]
        return {"previous_notes": notes, "unresolved": unresolved, "deferred": deferred, "center_replies": replies,
                "required_questions": self.visit_rqs(v)}

    def visit_rqs(self, v: dict) -> list[dict]:
        out = []
        for s in loads(v["rq_snapshot"], []):
            q = RQ_DEFS[s["qtype"]]
            out.append({"rq_id": s["id"], "rq_version": s["rq_version"], "qtype": s["qtype"], "text": q[0], "options": q[1]})
        return out

    def visit_detail(self, user: dict, visit_id: str) -> dict:
        v = self.visit_for_caregiver(user, visit_id)
        c = self.db.one("SELECT * FROM clients WHERE id=?", (v["client_id"],))
        m = self.latest_memo(visit_id)
        answers = [{"rq_id": a["rq_id"], "rq_version": a["rq_version"], "answer": a["answer"], "share_consent": bool(a["share_consent"]),
                    "stale": bool(a["stale"])} for a in self.db.all("SELECT * FROM rq_answers WHERE visit_id=?", (visit_id,))]
        return {"visit_id": v["id"], "status": v["status"], "date": v["date"], "sched_start": v["sched_start"], "sched_end": v["sched_end"],
                "client": {"id": c["id"], "client_no": c["client_no"], "name": c["name"], "age": c["age"], "grade": c["grade"],
                           "sido": c["sido"], "sigungu": c["sigungu"], "cert_expiry": c["cert_expiry"]},
                "started_at": v["started_at"], "ended_at": v["ended_at"], "start_method": v["start_method"],
                "handover": self.handover(visit_id) if v["status"] != "scheduled" else None,
                "required_questions": self.visit_rqs(v), "answers": answers,
                "memo": {"version": m["version"], "text": m["text"]} if m else None,
                "care_record_submitted": bool(self.db.one("SELECT 1 x FROM care_records WHERE visit_id=?", (visit_id,)))}

    def end_visit(self, user: dict, visit_id: str, method: str, tag_uid: str | None) -> dict:
        with self.db.tx():
            v = self.visit_for_caregiver(user, visit_id)
            if v["status"] in ("ended", "recorded"):
                raise err(409, "already_ended", "이미 종료한 방문입니다.")
            if v["status"] != "in_progress":
                raise err(409, "wrong_order", "시작하지 않은 방문은 종료할 수 없습니다.")
            if method != v["start_method"]:
                raise err(409, "method_mismatch", "시작할 때와 같은 방식으로 종료하세요.")
            uid = self._check_tag(v, method, tag_uid)
            if method == "nfc" and v["start_tag"] and uid != v["start_tag"]:
                raise err(409, "tag_mismatch", "시작할 때 찍은 태그와 다른 태그입니다. 같은 태그로 종료하세요.")
            answered = {a["rq_id"] for a in self.db.all("SELECT rq_id FROM rq_answers WHERE visit_id=?", (visit_id,))}
            missing = [q for q in self.visit_rqs(v) if q["rq_id"] not in answered]
            if missing:
                raise err(409, "missing_required", "꼭 확인할 일에 답하지 않은 질문이 있습니다.", missing=missing)
            now = self.clock.iso()
            self.db.execute("UPDATE visits SET status='ended', ended_at=?, end_method=? WHERE id=?", (now, method, visit_id))
        self.write_handover(visit_id)
        return {"visit": self.visit_detail(user, visit_id)}

    def write_handover(self, visit_id: str) -> None:
        v = self.db.one("SELECT * FROM visits WHERE id=?", (visit_id,))
        self.db.execute("DELETE FROM handover WHERE source_visit_id=? AND delivered_visit_id IS NULL AND kind IN ('note','deferred')", (visit_id,))
        a = self.analysis(visit_id)
        for n in a.get("next_visit_notes") or []:
            self.db.execute("INSERT INTO handover(id,client_id,kind,payload_json,source_visit_id,created_at) VALUES(?,?,?,?,?,?)",
                            (nid("ho"), v["client_id"], "note", dumps({"text": n, "date": v["date"]}), visit_id, self.clock.iso()))
        for d in self.db.all("SELECT * FROM deferrals WHERE client_id=? AND visit_id=? AND action='deferred'", (v["client_id"], visit_id)):
            self.db.execute("INSERT INTO handover(id,client_id,kind,payload_json,source_visit_id,created_at) VALUES(?,?,?,?,?,?)",
                            (nid("ho"), v["client_id"], "deferred", dumps({"target_key": d["target_key"], "label": self.target_label(d["target_key"])}),
                             visit_id, self.clock.iso()))

    def target_label(self, key: str) -> str:
        if key.startswith("need:"):
            t = key[5:]
            return f"{TOPIC_HELP.get(t, t)} ({TOPIC_LABEL.get(t, t)})"
        if key.startswith("program:"):
            parts = key.split(":", 3)
            return parts[3] if len(parts) > 3 else key
        if key.startswith("check:"):
            no = int(key.split(":")[1])
            return checklist41.ITEM_BY_NO[no][0]
        return key

    # ------------------------------------------------------------------ required answers
    def answer_rq(self, user: dict, visit_id: str, rq_id: str, rq_version: int, answer: str, share: bool) -> dict:
        v = self.visit_for_caregiver(user, visit_id)
        if v["status"] != "in_progress":
            raise err(409, "wrong_order", "진행 중인 방문에서만 답할 수 있습니다.")
        snap = {s["id"]: s for s in loads(v["rq_snapshot"], [])}
        if rq_id not in snap:
            raise err(404, "not_found", "이 방문의 질문이 아닙니다.")
        qtype = snap[rq_id]["qtype"]
        if answer not in RQ_DEFS[qtype][1]:
            raise err(422, "invalid", "보기에 없는 답입니다.")
        rq = self.db.one("SELECT * FROM required_questions WHERE id=?", (rq_id,))
        stale = (not rq) or rq["status"] == "released" or rq["rq_version"] != rq_version
        self.db.execute("INSERT OR REPLACE INTO rq_answers VALUES(?,?,?,?,?,?,?)",
                        (visit_id, rq_id, rq_version, answer, 1 if share else 0, 1 if stale else 0, self.clock.iso()))
        if not stale:
            new_status = "answered" if share and answer != UNSURE else "active"
            self.db.execute("UPDATE required_questions SET status=?, updated_at=? WHERE id=?", (new_status, self.clock.iso(), rq_id))
            key = f"followup:{visit_id}:{rq_id}"
            existing = self.db.one("SELECT * FROM cases WHERE idempotency_key=?", (key,))
            if share and answer in FOLLOWUP_ANSWERS:
                payload = {"items": [{"kind": "required_question", "name": RQ_DEFS[qtype][0]}], "answer": answer,
                           "reason": f"방문 답변: {RQ_DEFS[qtype][0]} → {answer}", "visit_time": v["started_at"]}
                if existing:
                    if existing["status"] not in TERMINAL_CASE:
                        self.db.execute("UPDATE cases SET payload_json=?, updated_at=? WHERE id=?", (dumps(payload), self.clock.iso(), existing["id"]))
                else:
                    self._new_case(v, user, "followup", key, payload, status="pending")
            elif existing and existing["status"] == "pending":
                self._set_case(existing["id"], "cancelled", "system", "방문 답변이 바뀌어 추가 확인 취소")
            if qtype == "lunchbox" and share and answer != UNSURE:
                for lg in self.db.all("SELECT * FROM ledger WHERE client_id=? AND category='meal' AND status='receipt_check'", (v["client_id"],)):
                    self.db.execute("UPDATE ledger SET status='visit_answered', note=?, updated_at=? WHERE id=?",
                                    (f"방문 답변: {answer}", self.clock.iso(), lg["id"]))
        return {"ok": True, "stale": stale}

    # ------------------------------------------------------------------ memo + analysis
    def latest_memo(self, visit_id: str) -> dict | None:
        return self.db.one("SELECT * FROM memos WHERE visit_id=? ORDER BY version DESC LIMIT 1", (visit_id,))

    def save_memo(self, user: dict, visit_id: str, base_version: int, text: str, followups: list[dict]) -> dict:
        v = self.visit_for_caregiver(user, visit_id)
        if v["status"] == "scheduled":
            raise err(409, "wrong_order", "방문을 시작한 뒤 기록할 수 있습니다.")
        text = (text or "")[:4000]
        fu = [{"question": str(f.get("question", ""))[:200], "answer": str(f.get("answer", ""))[:500]} for f in (followups or []) if f.get("answer")]
        h = sha(text + "\x00" + dumps(fu))
        with self.db.tx():
            cur = self.latest_memo(visit_id)
            if cur and cur["content_hash"] == h:
                ver = cur["version"]
                changed = False
            else:
                if cur and base_version != cur["version"]:
                    raise err(409, "version_conflict", "다른 기기에서 더 새 기록이 저장되었습니다.", server_version=cur["version"])
                ver = (cur["version"] + 1) if cur else 1
                self.db.execute("INSERT INTO memos(visit_id,version,text,followup_answers_json,content_hash,created_at) VALUES(?,?,?,?,?,?)",
                                (visit_id, ver, text, dumps(fu), h, self.clock.iso()))
                changed = True
        if changed or not self.db.one("SELECT 1 x FROM analyses WHERE visit_id=? AND memo_version=?", (visit_id, ver)):
            self._start_analysis(visit_id, ver)
        job = self.ensure_rec_job(visit_id)
        a = self.db.one("SELECT status, message FROM analyses WHERE visit_id=?", (visit_id,))
        return {"memo_version": ver, "saved": True, "analysis": {"status": a["status"] if a else "running", "message": a["message"] if a else ""},
                "recommend": {"job_id": job["id"], "status": job["status"]}}

    def _records(self, visit_id: str) -> tuple[list[dict], bool, dict]:
        """Today's memo as record 0 + up to 12 past visits (30 days) newest first, de-identified."""
        v = self.db.one("SELECT * FROM visits WHERE id=?", (visit_id,))
        c = self.db.one("SELECT * FROM clients WHERE id=?", (v["client_id"],))
        cg = self.db.one("SELECT display_name FROM users WHERE id=?", (v["caregiver_id"],))
        names = [c["name"]] + loads(c["family_names"], []) + ([cg["display_name"].split()[0]] if cg else [])
        m = self.latest_memo(visit_id)
        recs, ok_all = [], True
        mapping = {}
        today_text = m["text"] if m else ""
        if m:
            fu = loads(m["followup_answers_json"], [])
            if fu:
                today_text += "\n" + "\n".join(f"(추가 답변) {f['answer']}" for f in fu)
        t, ok = deidentify(today_text, names)
        ok_all &= ok
        recs.append({"record": 0, "date": v["date"], "text": t})
        mapping[0] = visit_id
        since = (date.fromisoformat(v["date"]) - timedelta(days=30)).isoformat()
        past = self.db.all(
            "SELECT v.id, v.date, v.started_at, v.sched_start, (SELECT text FROM memos m WHERE m.visit_id=v.id ORDER BY version DESC LIMIT 1) AS text "
            "FROM visits v WHERE v.client_id=? AND v.id!=? AND v.date>=? AND (v.date<? OR (v.date=? AND v.sched_start<?)) "
            "ORDER BY v.date DESC, v.sched_start DESC", (v["client_id"], visit_id, since, v["date"], v["date"], v["sched_start"]))
        i = 1
        for p in past:
            if not p["text"] or not p["text"].strip():
                continue
            t, ok = deidentify(p["text"], names)
            ok_all &= ok
            recs.append({"record": i, "date": p["date"], "text": t})
            mapping[i] = p["id"]
            i += 1
            if i > 12:
                break
        return recs, ok_all, mapping

    def _start_analysis(self, visit_id: str, ver: int) -> None:
        recs, ok, _ = self._records(visit_id)
        prior = {t["topic"]: t for t in self.db.all("SELECT * FROM topic_state t JOIN visits v ON v.client_id=t.client_id WHERE v.id=?", (visit_id,))}
        rule = memo_mod.local_topics([r for r in recs if r["record"] == 0], prior)
        res = {"topics": rule, **memo_mod.compose(rule, recs[0]["text"])}
        status = "running" if (self.settings.ai_enabled and self.ai.key_configured and ok) else ("blocked_pii" if not ok else "local_rules")
        msg = {"running": "AI 정리 중 · 로컬 규칙 정리를 먼저 보여 줍니다.",
               "blocked_pii": "식별 정보가 남아 외부 분석을 멈췄습니다. 로컬 규칙으로만 정리했습니다. 메모를 수동으로 확인하세요.",
               "local_rules": "AI 키가 없거나 꺼져 있어 로컬 규칙으로 정리했습니다."}[status]
        with self.db.tx():
            cur = self.db.one("SELECT * FROM analyses WHERE visit_id=?", (visit_id,))
            ov = cur["override_version"] if cur else 0
            self.db.execute("INSERT OR REPLACE INTO analyses(visit_id,memo_version,override_version,status,source,message,result_json,overrides_json,updated_at) "
                            "VALUES(?,?,?,?,?,?,?,?,?)", (visit_id, ver, ov, status, "local_rules", msg, dumps(res),
                                                          dumps({}), self.clock.iso()))
        if status != "running":
            self._update_topic_state(visit_id)
            return
        self.jobs.submit(self._ai_analysis_job, visit_id, ver, ov, recs, prior)

    def _ai_analysis_job(self, visit_id: str, ver: int, ov: int, recs: list[dict], prior: dict) -> None:
        known = [{"topic": t["topic"], "status": t["status"]} for t in prior.values() if t["status"] not in ("resolved",)]
        try:
            raw = memo_mod.ai_analyze(self.ai, self.settings.memo_model, recs, known)
            topics, rejected = memo_mod.validate_ai_topics(raw, recs)
            rule = memo_mod.local_topics([r for r in recs if r["record"] == 0], prior)
            today_topics = [t for t in topics if t["record"] == 0]
            merged = memo_mod.merge_topics(today_topics, rule)
            comp = memo_mod.compose(merged, recs[0]["text"])
            fq = [q for q in raw.get("followup_questions", []) if isinstance(q, str)][:2] or comp["followup_questions"]
            nn = [q for q in raw.get("next_visit_notes", []) if isinstance(q, str)][:3] or comp["next_visit_notes"]
            sn = raw.get("special_note") if isinstance(raw.get("special_note"), str) else ""
            res = {"topics": merged, "summary": (raw.get("summary") or comp["summary"])[:200] if isinstance(raw.get("summary"), str) else comp["summary"],
                   "followup_questions": [q[:120] for q in fq], "next_visit_notes": [q[:120] for q in nn],
                   "special_note_draft": (sn or comp["special_note_draft"])[:180], "ai_rejected": rejected}
            status, source, msg = "done", "ai", "AI 정리 완료(서버 재검증 통과 항목만 표시)."
        except AIError as e:
            res, status, source, msg = None, "local_rules", "local_rules", f"AI 정리 실패({e.code}): {e.message} 로컬 규칙 정리를 유지합니다."
        with self.db.tx():
            cur = self.db.one("SELECT * FROM analyses WHERE visit_id=?", (visit_id,))
            # late responses never override a newer memo version or the user's newer edits
            if not cur or cur["memo_version"] != ver or cur["override_version"] != ov:
                return
            if res is None:
                self.db.execute("UPDATE analyses SET status=?, message=?, updated_at=? WHERE visit_id=?", (status, msg, self.clock.iso(), visit_id))
            else:
                self.db.execute("UPDATE analyses SET status=?, source=?, message=?, result_json=?, updated_at=? WHERE visit_id=?",
                                (status, source, msg, dumps(res), self.clock.iso(), visit_id))
        self._update_topic_state(visit_id)

    def analysis(self, visit_id: str) -> dict:
        a = self.db.one("SELECT * FROM analyses WHERE visit_id=?", (visit_id,))
        if not a:
            return {"memo_version": 0, "override_version": 0, "status": "none", "source": None, "message": "아직 저장한 메모가 없습니다.",
                    "summary": "", "topics": [], "followup_questions": [], "next_visit_notes": [], "special_note_draft": "",
                    "external_scope_notice": self.scope_notice()}
        res = loads(a["result_json"], {})
        ov = loads(a["overrides_json"], {})
        topics = [dict(t) for t in res.get("topics", [])]
        have = {t["topic"] for t in topics}
        for t in topics:
            if t["topic"] in ov:
                t["status"], t["user_set"] = ov[t["topic"]], True
        for tp, st in ov.items():
            if tp not in have:
                topics.append({"topic": tp, "status": st, "record": 0, "evidence": "", "subject": "self", "factuality": "actual",
                               "source": "user", "user_set": True})
        for t in topics:
            t["label"] = TOPIC_LABEL.get(t["topic"], t["topic"])
            t["status_label"] = memo_mod.STATUS_LABEL.get(t["status"], t["status"])
        if ov:
            m = self.latest_memo(visit_id)
            comp = memo_mod.compose(topics, m["text"] if m else "")
            res = {**res, **comp}
        return {"memo_version": a["memo_version"], "override_version": a["override_version"], "status": a["status"],
                "source": "user" if ov else a["source"], "message": a["message"], "summary": res.get("summary", ""), "topics": topics,
                "followup_questions": res.get("followup_questions", [])[:2], "next_visit_notes": res.get("next_visit_notes", [])[:3],
                "special_note_draft": (res.get("special_note_draft") or "")[:180], "external_scope_notice": self.scope_notice()}

    def scope_notice(self) -> str:
        return (f"외부 AI({PROVIDER_LABEL.get(self.settings.ai_provider, self.settings.ai_provider)})에는 이름·연락처·주소·병원명 등을 지운 메모 문장, 연령대·지역·등급 같은 최소 정보만 보냅니다. "
                "녹음·영상·서명·신청서, 공유를 허락하지 않은 답변은 보내지 않습니다.")

    def set_topics(self, user: dict, visit_id: str, memo_version: int, override_version: int, topics: list[dict]) -> dict:
        self.visit_for_caregiver(user, visit_id)
        with self.db.tx():
            a = self.db.one("SELECT * FROM analyses WHERE visit_id=?", (visit_id,))
            if not a:
                raise err(409, "wrong_order", "먼저 메모를 저장하세요.")
            if a["memo_version"] != memo_version or a["override_version"] != override_version:
                raise err(409, "version_conflict", "더 새 정리 결과가 있습니다. 화면을 새로 고친 뒤 다시 수정하세요.",
                          memo_version=a["memo_version"], override_version=a["override_version"])
            ov = loads(a["overrides_json"], {})
            for t in topics:
                if t.get("topic") not in memo_mod.TOPIC_LABEL or t.get("status") not in memo_mod.STATUS_LABEL:
                    raise err(422, "invalid", "주제 또는 상태 값이 올바르지 않습니다.")
                ov[t["topic"]] = t["status"]
            self.db.execute("UPDATE analyses SET overrides_json=?, override_version=override_version+1, updated_at=? WHERE visit_id=?",
                            (dumps(ov), self.clock.iso(), visit_id))
        self._update_topic_state(visit_id)
        self.ensure_rec_job(visit_id)
        return self.analysis(visit_id)

    def _update_topic_state(self, visit_id: str) -> None:
        v = self.db.one("SELECT * FROM visits WHERE id=?", (visit_id,))
        a = self.analysis(visit_id)
        for t in a["topics"]:
            if t.get("record", 0) != 0 and not t.get("user_set"):
                continue
            if not t.get("user_set") and not (t.get("subject") == "self" and t.get("factuality") == "actual"):
                continue
            if t["status"] == "unknown" and not t.get("user_set"):
                continue
            cur = self.db.one("SELECT * FROM topic_state WHERE client_id=? AND topic=?", (v["client_id"], t["topic"]))
            since = cur["since"] if cur and cur["status"] != "resolved" else v["date"]
            self.db.execute("INSERT OR REPLACE INTO topic_state VALUES(?,?,?,?,?,?,?)",
                            (v["client_id"], t["topic"], t["status"], t.get("evidence"), visit_id, since, self.clock.iso()))

    # ------------------------------------------------------------------ recommendation jobs
    def rec_context(self, visit_id: str) -> tuple[dict, str]:
        v = self.db.one("SELECT * FROM visits WHERE id=?", (visit_id,))
        c = self.db.one("SELECT * FROM clients WHERE id=?", (v["client_id"],))
        recs, ok, _ = self._records(visit_id)
        ledger = self.ledger_rows(c["id"])
        a = self.db.one("SELECT * FROM analyses WHERE visit_id=?", (visit_id,))
        an = self.analysis(visit_id)
        states = {t["topic"]: t for t in self.db.all("SELECT * FROM topic_state WHERE client_id=?", (c["id"],))}
        rule_today = memo_mod.local_topics([r for r in recs if r["record"] == 0], states)
        # needs: today's rule topics + validated analysis topics (+ user statuses) + unresolved state from earlier visits
        topics = {t["topic"]: t for t in rule_today}
        for t in an["topics"]:
            topics[t["topic"]] = t
        needs = [{"topic": t["topic"], "record": t.get("record"), "evidence": t.get("evidence", "")}
                 for t in topics.values() if memo_mod.is_need({**t, "subject": t.get("subject", "self"), "factuality": t.get("factuality", "actual")})]
        for tp, st in states.items():
            if st["status"] not in ("resolved", "unknown") and tp not in {n["topic"] for n in needs} and tp not in topics:
                needs.append({"topic": tp, "record": None, "evidence": "", "from_previous_visit": True})
        resolved = {tp for tp, t in topics.items() if t["status"] == "resolved"}
        field = self.db.all("SELECT target_key, answer FROM field_status WHERE visit_id=?", (visit_id,))
        shared = self.db.all("SELECT rq_id, answer FROM rq_answers WHERE visit_id=? AND share_consent=1 AND stale=0", (visit_id,))
        rq_types = {r["id"]: r["qtype"] for r in self.db.all("SELECT id, qtype FROM required_questions WHERE client_id=?", (c["id"],))}
        field_answers = [{"item": self.target_label(f["target_key"]), "answer": f["answer"]} for f in field] + \
                        [{"item": RQ_DEFS[rq_types[s["rq_id"]]][0], "answer": s["answer"]} for s in shared if s["rq_id"] in rq_types]
        cd = self.cert_days(c["cert_expiry"])
        profile = {"age": c["age"], "sido": c["sido"], "sigungu": c["sigungu"], "income_class": c["income_class"],
                   "lives_alone": c["lives_alone"], "grade": c["grade"], "mobility": c["mobility"], "contract_first_visit": c["contract_first_visit"]}
        model_profile = {"age_band": f"{(c['age'] // 10) * 10}대" if c["age"] else "미확인", "age_65_or_more": (c["age"] or 0) >= 65,
                         "sido": c["sido"] or "미확인", "sigungu": c["sigungu"] or "미확인", "income_class": c["income_class"] or "미확인",
                         "lives_alone": c["lives_alone"] or "미확인", "ltc_grade": c["grade"] or "미확인",
                         "cert_expiry_days": cd if cd is not None else "미확인", "mobility": c["mobility"] or "미확인"}
        current = [{"name": lg["program_name"], "code": lg["program_code"] or "", "status": LEDGER_LABEL.get(lg["status"], lg["status"]),
                    "days": lg["days"]} for lg in ledger if lg["status"] in ACTIVE_LEDGER]
        ctx = {"client_id": c["id"], "profile": profile, "model_profile": model_profile, "records": recs, "records_ok": ok,
               "needs": needs, "resolved_topics": resolved, "ledger": ledger, "current_services": current, "field_answers": field_answers}
        m = self.latest_memo(visit_id)
        key = input_key({
            "client": c["id"], "scope": v["caregiver_id"], "visit": visit_id, "memo": m["version"] if m else 0,
            "override": a["override_version"] if a else 0,
            "records": sha(dumps([r["text"] for r in recs])), "ledger": sha(dumps(ledger)), "field": sha(dumps(field_answers)),
            "topics": sha(dumps(sorted((k, s["status"]) for k, s in states.items()))),
            "catalog_date": self.clock.today(), "model": self.settings.recommend_model,
            "ai": f"{self.settings.ai_provider}:{self.ai.key_configured}:{self.settings.ai_enabled}", "pd": self.public.key_configured,
        })
        return ctx, key

    def ensure_rec_job(self, visit_id: str) -> dict:
        ctx, key = self.rec_context(visit_id)
        with self._rec_lock:
            now_m = self.clock.monotonic()
            j = self.db.one("SELECT * FROM rec_jobs WHERE input_key=? ORDER BY created_mono DESC LIMIT 1", (key,))
            if j and j["status"] == "running":
                return j  # merge identical in-flight work
            if j and j["status"] == "done" and now_m - j["created_mono"] < self.settings.rec_cache_seconds:
                res = loads(j["result_json"], {})
                if res.get("status") in ("success", "no_match"):
                    return {**j, "status": "cached"}
            jid = nid("rj")
            self.db.execute("INSERT INTO rec_jobs(id,visit_id,client_id,input_key,status,created_at,created_mono) VALUES(?,?,?,?,?,?,?)",
                            (jid, visit_id, ctx["client_id"], key, "running", self.clock.iso(), now_m))
        self.jobs.submit(self._rec_job, jid, ctx)
        return {"id": jid, "status": "running", "input_key": key}

    def _rec_job(self, jid: str, ctx: dict) -> None:
        try:
            res, diag = self.rec.run(ctx)
        except Exception as e:  # never report a crash as a normal zero result
            res = {"status": "model_error", "message": f"비교 작업 오류: {type(e).__name__}", "candidates": [], "extra_check": [],
                   "mismatch": [], "statement_check": [], "detail_unverified": [], "requested_lookup": [], "seoul_meal_notice": None}
            diag = {"error": type(e).__name__}
        self.db.execute("UPDATE rec_jobs SET status='done', result_json=?, diagnostics_json=?, finished_at=? WHERE id=?",
                        (dumps(res), dumps(diag), self.clock.iso(), jid))

    def current_rec(self, visit_id: str, start_if_missing: bool = True) -> tuple[dict | None, dict | None, str]:
        _, key = self.rec_context(visit_id)
        j = self.db.one("SELECT * FROM rec_jobs WHERE input_key=? ORDER BY created_mono DESC LIMIT 1", (key,))
        if not j and start_if_missing:
            self.ensure_rec_job(visit_id)
            j = self.db.one("SELECT * FROM rec_jobs WHERE input_key=? ORDER BY created_mono DESC LIMIT 1", (key,))
        return j, (loads(j["result_json"]) if j and j["result_json"] else None), key

    # ------------------------------------------------------------------ welfare
    def ledger_rows(self, client_id: str) -> list[dict]:
        rows = self.db.all("SELECT * FROM ledger WHERE client_id=? ORDER BY updated_at", (client_id,))
        for r in rows:
            r["days"] = loads(r["days_json"], [])
            r["status_label"] = LEDGER_LABEL.get(r["status"], r["status"])
        return rows

    def welfare(self, user: dict, visit_id: str) -> dict:
        v = self.visit_for_caregiver(user, visit_id)
        c = self.db.one("SELECT * FROM clients WHERE id=?", (v["client_id"],))
        ctx, _ = self.rec_context(visit_id)
        j, res, key = self.current_rec(visit_id)
        defer = {d["target_key"]: d for d in self.db.all("SELECT * FROM deferrals WHERE client_id=?", (c["id"],))}
        field = {f["target_key"]: f["answer"] for f in self.db.all("SELECT * FROM field_status WHERE visit_id=?", (visit_id,))}
        ledger = ctx["ledger"]
        today = self.clock.now().date()
        needs_out = []
        ai_items = []
        if res:
            for k in ("candidates", "extra_check", "statement_check"):
                ai_items += [(k, x) for x in res.get(k, [])]
        from .recommend import program_topics
        for n in ctx["needs"]:
            key_n = f"need:{n['topic']}"
            d = defer.get(key_n)
            if d and d["action"] in ("resolved", "withdrawn"):
                continue
            if self._suppressed(d, today) or self._suppressed(defer.get(f"help:{TOPIC_HELP[n['topic']]}"), today):
                continue
            if d and d["action"] == "stop":
                d = None  # stop period is over → shown again
            help_item = TOPIC_HELP[n["topic"]]
            lg = next((x for x in ledger if x.get("category") == n["topic"] and x["status"] not in ("ended", "rejected")), None)
            fa = field.get(key_n)
            needs_out.append({
                "need_key": key_n, "topic": n["topic"], "help_item": help_item, "label": TOPIC_LABEL[n["topic"]],
                "reason": "이전 방문에서 이어진 미해결 항목" if n.get("from_previous_visit") else "오늘 기록에서 확인",
                "evidence": n.get("evidence", ""), "ledger": {"status": lg["status"], "label": lg["status_label"], "name": lg["program_name"],
                                                               "days": lg["days"]} if lg else None,
                "field_answer": fa, "field_options": FIELD_OPTIONS,
                "blocked": self._block_reason(lg, fa), "deferred": bool(d and d["action"] == "deferred" and d["visit_id"] == visit_id),
                "carried_from_deferral": bool(d and d["action"] == "deferred" and d["visit_id"] != visit_id),
                "linked_programs": [{"source": x["source"], "code": x["code"], "name": x["name"], "category": k}
                                    for k, x in ai_items if n["topic"] in program_topics(x)],
                "renew": None,
            })
        status_checks = []
        cd = self.cert_days(c["cert_expiry"])
        renew_lg = next((x for x in ledger if x.get("category") == "renew"), None)
        if cd is None:
            status_checks.append({"key": "renew:missing", "label": "장기요양 인정 만료일", "message": "등록된 인정 만료일이 없습니다. 센터에 만료일 등록을 요청하세요."})
        elif cd < 0:
            status_checks.append({"key": "renew:expired", "label": "장기요양 인정 만료일", "message": f"등록된 만료일({c['cert_expiry']})이 지났습니다. 상태를 확인하세요."})
        elif cd <= 90:
            d = defer.get("need:renew")
            if self._suppressed(d, today) or self._suppressed(defer.get("help:장기요양 인정 갱신"), today):
                d = None
                status_checks.append({"key": "renew:snoozed", "label": "장기요양 인정 갱신",
                                      "message": f"재안내 중지 중입니다(D-{cd}). 중지 기간이 끝나면 자동으로 다시 보여요."})
            else:
                fa = field.get("need:renew")
                needs_out.insert(0, {
                    "need_key": "need:renew", "topic": "renew", "help_item": "장기요양 인정 갱신", "label": "장기요양 인정 갱신",
                    "reason": f"등록한 인정 만료일까지 D-{cd}", "evidence": f"센터 등록 만료일 {c['cert_expiry']}",
                    "ledger": {"status": renew_lg["renew_status"] or renew_lg["status"], "label": {"not_started": "아직 신청 전", "in_progress": "갱신 진행 중", "done": "갱신 완료"}.get(renew_lg["renew_status"], renew_lg["status_label"]), "name": renew_lg["program_name"], "days": []} if renew_lg else None,
                    "field_answer": fa, "field_options": RENEW_OPTIONS, "blocked": self._renew_block(renew_lg, fa),
                    "deferred": bool(d and d["action"] == "deferred" and d["visit_id"] == visit_id),
                    "carried_from_deferral": bool(d and d["action"] == "deferred" and d["visit_id"] != visit_id),
                    "linked_programs": [], "renew": {"expiry": c["cert_expiry"], "d_day": cd}})
        # deferred items that are not needs (programs / checklist)
        for tk, d in defer.items():
            if d["action"] == "deferred" and not tk.startswith("need:"):
                needs_out.append({"need_key": tk, "topic": None, "help_item": None, "label": self.target_label(tk), "reason": "미뤄 둔 항목",
                                  "evidence": "", "ledger": None, "field_answer": field.get(tk), "field_options": FIELD_OPTIONS,
                                  "blocked": None, "deferred": d["visit_id"] == visit_id, "carried_from_deferral": d["visit_id"] != visit_id,
                                  "linked_programs": [], "renew": None})
        # AI section
        ai = {"status": "running", "message": "복지사업 비교 중", "job_id": j["id"] if j else None, "candidates": [], "extra_check": [],
              "mismatch": [], "statement_check": [], "detail_unverified": [], "requested_lookup": [], "seoul_meal_notice": None,
              "data_basis": None, "counts": {}}
        if j and j["status"] == "done" and res:
            ai.update(res)
            ai["job_id"] = j["id"]
            ai["status_label"] = AI_STATUS_LABEL.get(res["status"], res["status"])
            ai["completed_at"] = j["finished_at"]
        else:
            ai["status_label"] = AI_STATUS_LABEL["running"]
        # program-level deferrals / stop reminders hide AI items
        for k in ("candidates", "extra_check", "mismatch", "statement_check", "detail_unverified"):
            kept = []
            for x in ai.get(k, []):
                tk = f"program:{x['source']}:{x['code']}:{x['name']}"
                d = defer.get(tk)
                x["target_key"] = tk
                if d and d["action"] in ("resolved", "withdrawn"):
                    continue
                if self._suppressed(d, today):
                    continue
                if d and d["action"] == "deferred" and d["visit_id"] == visit_id:
                    x["deferred"] = True
                x["field_answer"] = field.get(tk)
                kept.append(x)
            ai[k] = kept
        # checklist
        recs = ctx["records"]
        first_logged = c["first_visit_logged"]
        states = {(s["item_no"], s["evidence_key"]): s["state"] for s in self.db.all("SELECT * FROM checklist_state WHERE client_id=?", (c["id"],))}
        cl = checklist41.build(recs, {**ctx["profile"]}, ledger, first_logged, states)
        topics_txt = "·".join(dict.fromkeys(TOPIC_LABEL[n["topic"]] for n in ctx["needs"] if n["topic"]))
        parts = []
        if topics_txt:
            parts.append(f"오늘·지난 기록({topics_txt})")
        if cd is not None and 0 <= cd <= 90:
            parts.append(f"인정 만료 D-{cd}")
        reason_line = (", ".join(parts) + "을(를) 바탕으로 확인할 지원을 모았어요.") if parts else "오늘 기록에서 새로 확인할 지원이 없어요. 기존 지원과 확인표는 그대로 볼 수 있어요."
        m = self.latest_memo(visit_id)
        return {"reason_line": reason_line, "memo_version": m["version"] if m else 0, "today_needs": needs_out,
                "status_checks": status_checks, "ai": ai, "checklist": cl, "help_items": HELP_ITEMS}

    @staticmethod
    def _suppressed(d: dict | None, today: date) -> bool:
        """Re-notice stop: 'until' is the last suppressed day (stop 7 days on day 0 → shown again on day 8).
        until=None means 'until the elder asks' (indefinite)."""
        if not d or d["action"] != "stop":
            return False
        return d["until"] is None or d["until"] >= today.isoformat()

    def _block_reason(self, lg: dict | None, fa: str | None) -> dict | None:
        if lg and lg["status"] in ACTIVE_LEDGER:
            if fa == "이용하지 않음":
                return {"code": "ledger_conflict", "message": f"센터 원장은 '{lg['status_label']}'인데 현장 답은 '이용하지 않음'입니다. 센터 확인 전까지 신청할 수 없습니다."}
            return {"code": "duplicate_active", "message": f"센터 원장에 '{lg['program_name']}'이(가) '{lg['status_label']}' 상태입니다. 상태를 정정하기 전까지 다시 신청할 수 없습니다."}
        if fa == "이미 이용 중" and not lg:
            return {"code": "ledger_conflict", "message": "현장 답은 '이미 이용 중'인데 센터 원장에 기록이 없습니다. 센터 확인 전까지 신청할 수 없습니다."}
        return None

    def _renew_block(self, lg: dict | None, fa: str | None) -> dict | None:
        rs = lg["renew_status"] if lg else None
        if rs in ("in_progress", "done"):
            return {"code": "duplicate_active", "message": "센터 원장에 갱신이 진행 중이거나 완료로 기록돼 있습니다."}
        if fa in ("갱신 진행 중", "갱신 완료"):
            return {"code": "ledger_conflict", "message": f"현장 답은 '{fa}'인데 센터 원장은 다릅니다. 센터 확인 전까지 신청할 수 없습니다."}
        return None

    def set_field_status(self, user: dict, visit_id: str, target_key: str, answer: str) -> dict:
        v = self.visit_for_caregiver(user, visit_id)
        if answer not in FIELD_OPTIONS + RENEW_OPTIONS:
            raise err(422, "invalid", "보기에 없는 답입니다.")
        self.db.execute("INSERT OR REPLACE INTO field_status VALUES(?,?,?,?)", (visit_id, target_key[:300], answer, self.clock.iso()))
        self.ensure_rec_job(v["id"])
        return {"ok": True, "note": "현장 답변만 이 방문에 저장했습니다. 센터 원장은 바뀌지 않습니다."}

    def deferral(self, user: dict, visit_id: str, target_key: str, action: str, stop_days: int | None) -> dict:
        v = self.visit_for_caregiver(user, visit_id)
        tk = (target_key or "")[:300]
        if action == "undo":
            self.db.execute("DELETE FROM deferrals WHERE client_id=? AND target_key=? AND visit_id=?", (v["client_id"], tk, visit_id))
            return {"ok": True}
        if action not in ("defer", "resolved", "withdrawn", "stop"):
            raise err(422, "invalid", "알 수 없는 동작입니다.")
        until = None
        if action == "stop":
            if stop_days not in (7, 30, None):
                raise err(422, "invalid", "재안내 중지는 7일, 30일, 본인 요청 시까지 중에서 고르세요.")
            until = (self.clock.now().date() + timedelta(days=stop_days)).isoformat() if stop_days else None
        self.db.execute("INSERT OR REPLACE INTO deferrals VALUES(?,?,?,?,?,?)",
                        (v["client_id"], tk, "deferred" if action == "defer" else action, until, visit_id, self.clock.iso()))
        if action in ("resolved", "withdrawn") and tk.startswith("need:") and tk[5:] in memo_mod.TOPIC_LABEL and tk[5:] != "renew":
            self.db.execute("UPDATE topic_state SET status='resolved', updated_at=? WHERE client_id=? AND topic=?",
                            (self.clock.iso(), v["client_id"], tk[5:]))
        return {"ok": True}

    def checklist_set(self, user: dict, visit_id: str, item_no: int, evidence_key: str, state: str) -> dict:
        v = self.visit_for_caregiver(user, visit_id)
        if item_no not in checklist41.ITEM_BY_NO or state not in ("done", "not_applicable", "review", "inquiry"):
            raise err(422, "invalid", "항목 또는 상태가 올바르지 않습니다.")
        if state == "review":
            self.db.execute("DELETE FROM checklist_state WHERE client_id=? AND item_no=? AND evidence_key=?", (v["client_id"], item_no, evidence_key))
        else:
            self.db.execute("INSERT OR REPLACE INTO checklist_state VALUES(?,?,?,?,?)", (v["client_id"], item_no, evidence_key[:64], state, self.clock.iso()))
        return {"ok": True}

    def search_programs(self, user: dict, visit_id: str, q: str) -> dict:
        v = self.visit_for_caregiver(user, visit_id)
        c = self.db.one("SELECT * FROM clients WHERE id=?", (v["client_id"],))
        if not self.public.key_configured:
            return {"items": [], "status": "no_key", "message": "공공 복지사업 자료 연결이 아직 설정되지 않아 직접 검색을 할 수 없어요(센터 관리자 설정 필요)."}
        cat = self.public.catalog(c["sido"])
        q = (q or "").strip()
        items = []
        for fr in (cat["central"], cat["local"]):
            for p in fr.programs:
                if q and q not in (p["name"] + " " + (p.get("summary") or "")):
                    continue
                if p["source"] == "local" and p.get("sigungu") and p["sigungu"] != c["sigungu"]:
                    continue
                items.append({"source": p["source"], "code": p["code"], "name": p["name"], "summary": p.get("summary", ""),
                              "link": p.get("link", ""), "region": " ".join(x for x in [p.get("sido"), p.get("sigungu")] if x)})
        return {"items": items[:100], "status": "ok", "total": len(items),
                "data_basis": {k: {"fetched_at": fr.fetched_at, "mode": fr.mode, "status": fr.status} for k, fr in cat.items()},
                "note": "직접 검색 결과는 AI 추천이 아닙니다."}

    # ------------------------------------------------------------------ documents guide / guardian notice
    def _guide_raw(self, client: dict, target_key: str) -> dict:
        tk = (target_key or "").strip()[:300]
        if tk in ("renew", "need:renew", "help:장기요양 인정 갱신"):
            return {**docs_mod.renew_guide(client["cert_expiry"], self.clock.now().date()), "target_key": "renew"}
        if tk.startswith("program:"):
            parts = tk.split(":", 3)
            if len(parts) < 4 or parts[1] not in ("central", "local") or not parts[2]:
                raise err(422, "invalid", "사업 식별값이 올바르지 않습니다.")
            item = {"source": parts[1], "code": parts[2], "name": parts[3]}
            det = self.public.get_detail(item["source"], item["code"])
            return {**docs_mod.program_guide(item, det), "target_key": tk}
        if tk.startswith("help:") and tk[5:] in HELP_ITEMS:
            return {**docs_mod.help_guide(tk[5:]), "target_key": tk}
        if tk.startswith("need:") and tk[5:] in TOPIC_HELP:
            return {**docs_mod.help_guide(TOPIC_HELP[tk[5:]]), "target_key": f"help:{TOPIC_HELP[tk[5:]]}"}
        raise err(422, "invalid", "안내 대상이 올바르지 않습니다.")

    def _guide(self, client: dict, target_key: str) -> dict:
        g = self._guide_raw(client, target_key)
        states = {r["doc_id"]: r for r in self.db.all("SELECT * FROM doc_checks WHERE client_id=? AND target_key=?", (client["id"], g["target_key"]))}
        return docs_mod.decorate(g, states)

    def guide(self, user: dict, visit_id: str, target_key: str) -> dict:
        v = self.visit_for_caregiver(user, visit_id)
        c = self.db.one("SELECT * FROM clients WHERE id=?", (v["client_id"],))
        g = self._guide(c, target_key)
        g["doc_states"] = [{"state": k, "label": docs_mod.DOC_STATE_LABEL[k]} for k in docs_mod.DOC_STATES]
        g["privacy_note"] = "주민등록번호·신분증 사진·서류 자체는 앱에서 받지 않아요. 준비 상태만 저장해요."
        return g

    def set_doc_state(self, user: dict, visit_id: str, body: dict) -> dict:
        v = self.visit_for_caregiver(user, visit_id)
        c = self.db.one("SELECT * FROM clients WHERE id=?", (v["client_id"],))
        state = body.get("state")
        if state not in docs_mod.DOC_STATES:
            raise err(422, "invalid", "서류 상태가 올바르지 않습니다.")
        g = self._guide_raw(c, str(body.get("target_key") or ""))
        doc_id = str(body.get("doc_id") or "")
        if doc_id not in {d["id"] for d in g["documents"]}:
            raise err(422, "invalid", "이 안내에 없는 서류입니다.")
        self.db.execute("INSERT OR REPLACE INTO doc_checks VALUES(?,?,?,?,?,?)", (c["id"], g["target_key"], doc_id, state, self.clock.iso(), user["id"]))
        return self.guide(user, visit_id, g["target_key"])

    def _notice_row(self, client_id: str, tk: str) -> dict:
        return self.db.one("SELECT * FROM guardian_notice WHERE client_id=? AND target_key=?", (client_id, tk)) or \
            {"share_allowed": 0, "relation": None, "scope": "basic", "consent_at": None, "delivered_at": None, "remind_on": None}

    def guardian_notice(self, user: dict, visit_id: str, target_key: str) -> dict:
        v = self.visit_for_caregiver(user, visit_id)
        c = self.db.one("SELECT * FROM clients WHERE id=?", (v["client_id"],))
        g = self._guide(c, target_key)
        row = self._notice_row(c["id"], g["target_key"])
        consent = {"share_allowed": bool(row["share_allowed"]), "relation": row["relation"], "scope": row["scope"], "consent_at": row["consent_at"]}
        reason = None
        if consent["scope"] == "health":
            a = self.analysis(visit_id)
            reason = (a.get("summary") or "")[:80] or None
        texts = docs_mod.guardian_texts(g, c, consent, reason)
        out = {"target_key": g["target_key"], "title": g["title"], "consent": consent, "relations": list(docs_mod.RELATIONS),
               "scopes": [{"key": "basic", "label": "기본(지원 이름·기한·방법만)"}, {"key": "docs", "label": "준비 서류 목록 포함"},
                          {"key": "health", "label": "건강 관련 사유까지 포함(본인이 허락한 경우만)"}],
               "delivered_at": row["delivered_at"], "remind_on": row["remind_on"], "internal": texts["internal"],
               "progress": g["progress"], "auto_send": False,
               "notice": "문자·카카오톡은 자동으로 보내지 않아요. 내용을 확인하고 직접 ‘공유’를 눌러야 보내져요."}
        if consent["share_allowed"]:
            out.update(read_aloud=texts["read_aloud"], message=texts["message"], detailed=texts["detailed"])
        else:
            out.update(read_aloud=None, message=None, detailed=None,
                       blocked="어르신이 보호자에게 알리는 것을 허락하셨는지 먼저 확인하세요. 허락 전에는 보호자용 안내문을 만들지 않아요.")
        return out

    def guardian_update(self, user: dict, visit_id: str, body: dict) -> dict:
        v = self.visit_for_caregiver(user, visit_id)
        c = self.db.one("SELECT * FROM clients WHERE id=?", (v["client_id"],))
        g = self._guide_raw(c, str(body.get("target_key") or ""))
        tk = g["target_key"]
        row = dict(self._notice_row(c["id"], tk))
        now = self.clock.iso()
        action = body.get("action")
        if action == "consent":
            allowed = body.get("share_allowed")
            if not isinstance(allowed, bool):
                raise err(422, "invalid", "보호자 공유 허락 여부를 고르세요.")
            rel, scope = body.get("relation"), body.get("scope") or "basic"
            if allowed and rel not in docs_mod.RELATIONS:
                raise err(422, "invalid", "보호자와의 관계를 고르세요.")
            if scope not in docs_mod.SCOPES:
                raise err(422, "invalid", "전달 범위가 올바르지 않습니다.")
            row.update(share_allowed=1 if allowed else 0, relation=rel if allowed else None, scope=scope if allowed else "basic",
                       consent_at=now if allowed else None)
        elif action == "delivered":
            if not row["share_allowed"]:
                raise err(409, "share_consent_required", "보호자 공유 허락을 먼저 기록하세요.")
            row["delivered_at"] = now
        elif action == "remind":
            days = body.get("days")
            if days not in (None, 1, 3, 7, 14, 30):
                raise err(422, "invalid", "재안내 날짜는 1·3·7·14·30일 뒤 중에서 고르세요.")
            row["remind_on"] = (self.clock.now().date() + timedelta(days=days)).isoformat() if days else None
        else:
            raise err(422, "invalid", "알 수 없는 동작입니다.")
        self.db.execute("INSERT OR REPLACE INTO guardian_notice(client_id,target_key,share_allowed,relation,scope,consent_at,consent_visit_id,"
                        "delivered_at,remind_on,updated_at,updated_by) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                        (c["id"], tk, row["share_allowed"], row["relation"], row["scope"], row["consent_at"], visit_id,
                         row["delivered_at"], row["remind_on"], now, user["id"]))
        return self.guardian_notice(user, visit_id, tk)

    def client_alerts(self, client_id: str) -> list[dict]:
        """Small in-app alerts on the today list (no AI, no external call)."""
        out = []
        c = self.db.one("SELECT * FROM clients WHERE id=?", (client_id,))
        today = self.clock.now().date()
        d = self.cert_days(c["cert_expiry"]) if c else None
        snooze = self.db.one("SELECT * FROM deferrals WHERE client_id=? AND target_key='need:renew'", (client_id,))
        if d is not None and d < 0:
            out.append({"kind": "renew", "level": "danger", "label": "인정 만료일 지남"})
        elif d is not None and d <= 90 and not self._suppressed(snooze, today):
            out.append({"kind": "renew", "level": "danger" if d <= 30 else "warn", "label": f"갱신 D-{d}"})
        pend = self.db.one("SELECT COUNT(*) n FROM doc_checks WHERE client_id=? AND state IN ('need','check')", (client_id,))["n"]
        if pend:
            out.append({"kind": "docs", "level": "warn", "label": f"서류 확인 {pend}건"})
        due = self.db.one("SELECT COUNT(*) n FROM guardian_notice WHERE client_id=? AND remind_on IS NOT NULL AND remind_on<=?",
                          (client_id, today.isoformat()))["n"]
        if due:
            out.append({"kind": "guardian", "level": "info", "label": "보호자 재안내 예정"})
        rq = self.db.one("SELECT COUNT(*) n FROM cases WHERE client_id=? AND status='reconfirm_needed'", (client_id,))["n"]
        if rq:
            out.append({"kind": "case", "level": "warn", "label": "센터 재확인 필요"})
        return out

    def center_client_docs(self, client_id: str) -> list[dict]:
        rows = self.db.all("SELECT target_key, doc_id, state, updated_at FROM doc_checks WHERE client_id=? ORDER BY target_key, doc_id", (client_id,))
        names: dict[str, tuple[str, dict[str, str]]] = {}

        def lookup(tk: str) -> tuple[str, dict[str, str]]:
            """Titles and document names for stored states — built-in guides and the local cache only (no external call)."""
            if tk not in names:
                if tk == "renew":
                    g = docs_mod.RENEW_GUIDE
                elif tk.startswith("program:"):
                    _, source, code, name = tk.split(":", 3)
                    hit = self.db.one("SELECT payload_json FROM public_cache WHERE cache_key=?", (f"detail:{source}:{code}",))
                    det = {"status": "ok", "detail": loads(hit["payload_json"], {})} if hit else {"status": "missing"}
                    g = docs_mod.program_guide({"source": source, "code": code, "name": name}, det)
                else:
                    g = docs_mod.help_guide(tk.removeprefix("help:"))
                base = {d["id"]: d["name"] for d in docs_mod.help_guide("")["documents"]}  # "담당 기관 확인" 항목
                names[tk] = (g["title"], {**base, **{d["id"]: d["name"] for d in g["documents"]}})
            return names[tk]

        out = []
        for r in rows:
            title, docs = lookup(r["target_key"])
            out.append({**r, "title": title, "doc_name": docs.get(r["doc_id"], "안내가 바뀌어 이름을 확인할 수 없는 서류"),
                        "state_label": docs_mod.DOC_STATE_LABEL.get(r["state"], r["state"])})
        return out

    # ------------------------------------------------------------------ cases
    def _new_case(self, v: dict, user: dict, ctype: str, key: str | None, payload: dict, status: str, content_hash: str | None = None) -> str:
        cid = nid("case")
        c = self.db.one("SELECT center_id FROM clients WHERE id=?", (v["client_id"],))
        now = self.clock.iso()
        self.db.execute("INSERT INTO cases(id,center_id,client_id,visit_id,caregiver_id,ctype,status,idempotency_key,content_hash,payload_json,created_at,updated_at) "
                        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", (cid, c["center_id"], v["client_id"], v["id"], user["id"], ctype, status, key,
                                                            content_hash, dumps(payload), now, now))
        self.db.execute("INSERT INTO case_events(case_id,at,actor,action,note) VALUES(?,?,?,?,?)", (cid, now, user["id"], "created", ctype))
        return cid

    def _set_case(self, case_id: str, status: str, actor: str, note: str = "") -> None:
        now = self.clock.iso()
        self.db.execute("UPDATE cases SET status=?, updated_at=? WHERE id=?", (status, now, case_id))
        self.db.execute("INSERT INTO case_events(case_id,at,actor,action,note) VALUES(?,?,?,?,?)", (case_id, now, actor, status, note))

    def _clean_items(self, items: list[dict]) -> list[dict]:
        out = []
        for it in items or []:
            kind = it.get("kind")
            if kind not in ("program", "checklist", "help", "renew"):
                raise err(422, "invalid", "문의 항목 종류가 올바르지 않습니다.")
            out.append({"kind": kind, "code": str(it.get("code") or "")[:80], "name": str(it.get("name") or "")[:200],
                        "source": str(it.get("source") or "")[:20]})
        if not out:
            raise err(422, "invalid", "문의할 항목을 하나 이상 고르세요.")
        return out

    def create_inquiry(self, user: dict, body: dict, ctype: str = "inquiry") -> dict:
        if body.get("share_consent") is not True:
            raise err(422, "share_consent_required", "센터 공유 허락을 받은 뒤 보낼 수 있습니다.")
        key = str(body.get("idempotency_key") or "")
        if len(key) < 8:
            raise err(422, "invalid", "멱등 키가 필요합니다.")
        v = self.visit_for_caregiver(user, body.get("visit_id", ""))
        if ctype == "recheck":
            items = [{"kind": "help", "code": str((body.get("program") or {}).get("code") or ""), "name": str(body.get("help_item") or (body.get("program") or {}).get("name") or "")[:200],
                      "source": str((body.get("program") or {}).get("source") or "")}]
        else:
            items = self._clean_items(body.get("items"))
        payload = {"items": items, "reason": str(body.get("reason") or "")[:600], "visit_time": v["started_at"] or v["date"],
                   "client_ref": self.db.one("SELECT client_no FROM clients WHERE id=?", (v["client_id"],))["client_no"],
                   "attachments": "none"}
        h = sha(dumps({"t": ctype, "p": payload}))
        with self.db.tx():
            ex = self.db.one("SELECT * FROM cases WHERE idempotency_key=?", (key,))
            if ex:
                if ex["content_hash"] != h or ex["caregiver_id"] != user["id"]:
                    raise err(409, "idempotency_conflict", "같은 전송 번호로 다른 내용이 이미 접수되었습니다.")
                return {**case_view(ex), "duplicate": True}
            cid = self._new_case(v, user, ctype, key, payload, "pending", h)
        return {**case_view(self.db.one("SELECT * FROM cases WHERE id=?", (cid,))), "duplicate": False}

    def by_key(self, user: dict, key: str) -> dict:
        c = self.db.one("SELECT * FROM cases WHERE idempotency_key=? AND caregiver_id=?", (key, user["id"]))
        if not c:
            raise err(404, "not_found", "접수 기록이 없습니다.")
        if c["ctype"] == "application":
            self.apps.refresh(c)
            c = self.db.one("SELECT * FROM cases WHERE id=?", (c["id"],))
            parts = list(loads(c["payload_json"], {}).get("parts", {}))
            out = case_view(c, self.evidence.kinds(c["id"]), parts)
        else:
            out = case_view(c)
        out["content_hash"] = c["content_hash"]
        return out

    def case_action_app(self, user: dict, case_id: str, action: str) -> dict:
        c = self.db.one("SELECT * FROM cases WHERE id=? AND caregiver_id=?", (case_id, user["id"]))
        if not c:
            raise err(404, "not_found", "찾을 수 없습니다.")
        v = self.db.one("SELECT * FROM visits WHERE id=?", (c["visit_id"],))
        if not v or v["status"] != "in_progress":
            raise err(409, "wrong_order", "진행 중인 방문에서만 동의를 관리할 수 있습니다.")
        if c["status"] in TERMINAL_CASE:
            raise err(409, "terminal_state", "이미 끝난 상담입니다.")
        p = loads(c["payload_json"], {})
        if action == "delete_evidence":
            self.evidence.drop(case_id)
            p.pop("form", None)
            p["evidence_deleted_by_request"] = True
            self.db.execute("UPDATE cases SET evidence_state='deleted', payload_json=?, updated_at=? WHERE id=?", (dumps(p), self.clock.iso(), case_id))
            self.db.execute("INSERT INTO case_events(case_id,at,actor,action,note) VALUES(?,?,?,?,?)",
                            (case_id, self.clock.iso(), user["id"], "evidence_deleted", "본인 요청: 녹음·영상·서명본·전자 신청 내역 삭제(상담은 유지)"))
        elif action in ("cancel", "stop"):
            self.evidence.drop(case_id)
            p = {"items": p.get("items", []), "reason": "(삭제됨)", "cancelled_by_request": action}
            self.db.execute("UPDATE cases SET evidence_state=CASE WHEN evidence_state='none' THEN 'none' ELSE 'deleted' END, payload_json=?, updated_at=? WHERE id=?",
                            (dumps(p), self.clock.iso(), case_id))
            self._set_case(case_id, "cancelled" if action == "cancel" else "withdrawn", user["id"],
                           "상담 요청 취소" if action == "cancel" else "신청 진행 중단 요청")
        else:
            raise err(422, "invalid", "알 수 없는 동작입니다.")
        c = self.db.one("SELECT * FROM cases WHERE id=?", (case_id,))
        return {"status": c["status"], "evidence_state": c["evidence_state"], "note": "외부 기관 처리와 무관합니다."}

    def visit_cases(self, user: dict, visit_id: str) -> list[dict]:
        self.visit_for_caregiver(user, visit_id)
        return [{**case_view(c), "items": loads(c["payload_json"], {}).get("items", []), "created_at": c["created_at"]}
                for c in self.db.all("SELECT * FROM cases WHERE visit_id=? AND caregiver_id=? AND status!='receiving' ORDER BY created_at", (visit_id, user["id"]))]

    # ------------------------------------------------------------------ care record
    def care_record(self, user: dict, visit_id: str, body: dict) -> dict:
        v = self.visit_for_caregiver(user, visit_id)
        key = str(body.get("idempotency_key") or "")
        if len(key) < 8:
            raise err(422, "invalid", "멱등 키가 필요합니다.")
        mins = body.get("minutes") or {}
        cats = ["physical", "cognitive_activity", "cognitive_mgmt", "emotional", "household"]
        if not isinstance(mins, dict) or set(mins) - set(cats):
            raise err(422, "invalid", "활동 시간 항목이 올바르지 않습니다.")
        vals = {}
        for k in cats:
            x = mins.get(k, 0)
            if isinstance(x, bool) or not isinstance(x, int):
                raise err(422, "minutes_not_integer", "활동 시간은 정수 분 단위로만 입력하세요.")
            vals[k] = x
        if any(x < 0 for x in vals.values()):
            raise err(422, "invalid", "시간은 0분 이상이어야 합니다.")
        sts = body.get("statuses") or {}
        allowed = {"미확인", "유지", "호전", "악화"}
        if set(sts) != {"body", "meal", "cognition", "excretion"} or any(x not in allowed for x in sts.values()):
            raise err(422, "invalid", "신체·식사·인지·배변 상태를 모두 고르세요.")
        note = str(body.get("special_note") or "")
        if len(note) > 180:
            raise err(422, "invalid", "특이사항은 180자 이내로 적어 주세요.")
        cg_sig = body.get("caregiver_signature_sha256")
        if not _is_sha256(cg_sig):
            raise err(422, "signature_required", "요양보호사 서명이 필요합니다(서명 해시 형식 오류).")
        cg_sig = cg_sig.lower()
        rc_sig = body.get("recipient_signature_sha256")
        skipped = body.get("recipient_sign_skipped", False)
        if not isinstance(skipped, bool):
            raise err(422, "invalid", "서명 생략 값이 올바르지 않습니다.")
        if rc_sig is not None and rc_sig != "":
            if not _is_sha256(rc_sig):
                raise err(422, "invalid", "수급자·보호자 서명 해시 형식이 올바르지 않습니다.")
            rc_sig = rc_sig.lower()
        else:
            rc_sig = None
        if rc_sig and skipped:
            raise err(422, "invalid", "서명과 ‘서명 생략’을 함께 보낼 수 없습니다.")
        if not rc_sig and not skipped:
            raise err(422, "invalid", "수급자·보호자 확인 서명을 받거나 ‘생략’을 고르세요.")
        if rc_sig and rc_sig == cg_sig:
            raise err(422, "invalid", "두 서명은 서로 다른 서명이어야 합니다.")
        if body.get("demo_auto_allocated") and not self.settings.demo_mode:
            raise err(403, "forbidden", "시간 자동 배분은 시연 모드에서만 쓸 수 있습니다.")
        content = dumps({"m": vals, "s": sts, "n": note, "c": cg_sig, "r": rc_sig, "k": skipped})
        h = sha(content)
        with self.db.tx():
            ex = self.db.one("SELECT * FROM care_records WHERE visit_id=?", (visit_id,))
            if ex:
                if ex["idempotency_key"] == key and ex["content_hash"] == h:
                    return {"ok": True, "duplicate": True}
                raise err(409, "idempotency_conflict", "이 방문의 돌봄 기록은 이미 다른 내용으로 반영되었습니다.")
            v = self.db.one("SELECT * FROM visits WHERE id=?", (visit_id,))
            if v["status"] != "ended":
                raise err(409, "wrong_order", "종료 태그를 먼저 찍으세요.")
            total = int((parse_iso(v["ended_at"]) - parse_iso(v["started_at"])).total_seconds() // 60)
            diff = total - sum(vals.values())
            if diff != 0:
                msg = f"{diff}분 더 입력하세요." if diff > 0 else f"{-diff}분 초과했습니다. 줄여 주세요."
                raise err(422, "minutes_mismatch", msg, diff=diff, total=total)
            self.db.execute("INSERT INTO care_records VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                            (visit_id, key, h, dumps(vals), dumps(sts), note, cg_sig, rc_sig, 1 if skipped else 0,
                             1 if body.get("demo_auto_allocated") else 0, self.clock.iso()))
            self.db.execute("UPDATE visits SET status='recorded' WHERE id=?", (visit_id,))
        self.write_handover(visit_id)
        return {"ok": True, "duplicate": False, "total_minutes": total}

    # ------------------------------------------------------------------ center
    def center_cases(self, user: dict, flt: str | None) -> list[dict]:
        rows = self.db.all("SELECT c.*, cl.name, cl.client_no FROM cases c JOIN clients cl ON cl.id=c.client_id "
                           "WHERE c.center_id=? AND c.status!='receiving' ORDER BY c.created_at DESC", (user["center_id"],))
        if flt:
            st = CASE_FILTER.get(flt)
            if st is None:
                raise err(422, "invalid", "필터 값이 올바르지 않습니다.")
            rows = [r for r in rows if r["status"] in st]
        out = []
        for r in rows:
            self._refresh_evidence_state(r)
            p = loads(r["payload_json"], {})
            out.append({"case_id": r["id"], "ctype": r["ctype"], "status": r["status"], "client_name": r["name"], "client_no": r["client_no"],
                        "items": p.get("items", []), "created_at": r["created_at"], "evidence_state": r["evidence_state"],
                        "weak_signal": bool((p.get("recording") or {}).get("weak_signal"))})
        return out

    def _refresh_evidence_state(self, c: dict) -> None:
        if c["evidence_state"] in ("held",) and not self.evidence.has(c["id"]):
            self.db.execute("UPDATE cases SET evidence_state='expired', updated_at=? WHERE id=?", (self.clock.iso(), c["id"]))
            c["evidence_state"] = "expired"
            if c["status"] in ("pending", "reviewing"):
                self._set_case(c["id"], "reconfirm_needed", "system", "증빙 보관 시간(30분) 만료")
                c["status"] = "reconfirm_needed"

    def center_case_detail(self, user: dict, case_id: str) -> dict:
        c = self.case_for_center(user, case_id)
        self._refresh_evidence_state(c)
        c = self.case_for_center(user, case_id)
        p = loads(c["payload_json"], {})
        cl = self.db.one("SELECT * FROM clients WHERE id=?", (c["client_id"],))
        programs = []
        for it in p.get("items", []):
            if it.get("code") and it.get("source") in ("central", "local"):
                row = self.db.one("SELECT * FROM public_cache WHERE cache_key=? ORDER BY fetched_at DESC", (f"detail:{it['source']}:{it['code']}",))
                d = loads(row["payload_json"], {}) if row else {}
                conds = self._conditions_for(c["client_id"], it["code"])
                programs.append({"source": it["source"], "code": it["code"], "name": it["name"], "target": d.get("target") or "확인 필요",
                                 "apply_method": d.get("apply_method") or "확인 필요", "link": d.get("link") or "확인 필요",
                                 "detail_fetched_at": row["fetched_at"] if row else None, "conditions": conds.get("conditions", []),
                                 "questions": conds.get("questions", [])})
        att = []
        if c["ctype"] == "application":
            for k in self.evidence.kinds(case_id):
                att.append({"kind": k, "label": PART_LABEL.get(k, k)})
        shared_answers = []
        if c["visit_id"]:
            for a in self.db.all("SELECT a.*, q.qtype FROM rq_answers a JOIN required_questions q ON q.id=a.rq_id WHERE a.visit_id=? AND a.share_consent=1 AND a.stale=0", (c["visit_id"],)):
                shared_answers.append({"question": RQ_DEFS[a["qtype"]][0], "answer": a["answer"]})
        events = self.db.all("SELECT at, action, note FROM case_events WHERE case_id=? ORDER BY id", (case_id,))
        return {"case_id": c["id"], "ctype": c["ctype"], "status": c["status"], "client": {"id": cl["id"], "client_no": cl["client_no"], "name": cl["name"]},
                "reason": p.get("reason"), "items": p.get("items", []), "programs": programs, "visit_time": p.get("visit_time"),
                "help_item": p.get("help_item"), "form": self._form(case_id),
                "consents": p.get("consents"), "recording": p.get("recording"), "evidence_state": c["evidence_state"],
                "attachments": att, "remaining_seconds": self.evidence.remaining_seconds(case_id) if att else 0,
                "weak_signal": bool((p.get("recording") or {}).get("weak_signal")), "shared_answers": shared_answers,
                "review_confirmed_at": c["review_confirmed_at"], "direct_reconfirm_note": c["direct_reconfirm_note"],
                "external_note": c["external_note"], "events": events, "answer": p.get("answer"),
                "hashes": p.get("parts"), "content_version": p.get("content_version")}

    def _form(self, case_id: str) -> dict | None:
        got = self.evidence.get(case_id, "form")
        if not got:
            return None
        import json as _json
        try:
            return _json.loads(got[0].decode("utf-8"))
        except Exception:
            return None

    def _conditions_for(self, client_id: str, code: str) -> dict:
        for j in self.db.all("SELECT result_json FROM rec_jobs WHERE client_id=? AND status='done' ORDER BY created_mono DESC LIMIT 10", (client_id,)):
            res = loads(j["result_json"], {})
            for k in ("candidates", "extra_check", "mismatch", "statement_check"):
                for x in res.get(k, []):
                    if x["code"] == code:
                        return {"conditions": x.get("conditions", []), "questions": x.get("questions", [])}
        return {}

    def center_review(self, user: dict, case_id: str, action: str, note: str) -> dict:
        c = self.case_for_center(user, case_id)
        self._refresh_evidence_state(c)
        c = self.case_for_center(user, case_id)
        st = c["status"]
        if st in TERMINAL_CASE:
            raise err(409, "terminal_state", "끝난 상담(완료·철회·반려)은 다시 진행할 수 없습니다.")
        p = loads(c["payload_json"], {})
        now = self.clock.iso()
        is_app = c["ctype"] == "application"
        if action == "start_review":
            if st not in ("pending", "recheck", "reconfirm_needed"):
                raise err(409, "invalid_transition", "대기·재확인 상태에서만 검토를 시작합니다.")
            if st in ("recheck", "reconfirm_needed") and is_app and c["evidence_state"] != "held" and not c["direct_reconfirm_note"]:
                raise err(409, "hold_required", "자료가 없거나 만료되었습니다. 본인에게 직접 다시 확인한 사실을 먼저 기록하세요.")
            self._set_case(case_id, "reviewing", user["id"], note)
        elif action == "confirm":
            if st != "reviewing":
                raise err(409, "invalid_transition", "검토 중인 상담만 확인할 수 있습니다.")
            if is_app:
                if p.get("consents", {}).get("intent") != "agree":
                    raise err(409, "hold_required", "본인 신청 의사가 확인되지 않았습니다.")
                if (p.get("recording") or {}).get("weak_signal"):
                    raise err(409, "hold_required", "약한 신호 경고가 있어 처리를 보류합니다.")
                if c["evidence_state"] != "held" and not c["direct_reconfirm_note"]:
                    raise err(409, "hold_required", "증빙이 소실·만료·삭제되었습니다. 본인 재확인 기록 없이는 확인할 수 없습니다.")
            self.db.execute("UPDATE cases SET review_confirmed_at=?, updated_at=? WHERE id=?", (now, now, case_id))
            self.db.execute("INSERT INTO case_events(case_id,at,actor,action,note) VALUES(?,?,?,?,?)", (case_id, now, user["id"], "review_confirmed", note))
        elif action == "request_reexplain":
            if st not in ("pending", "reviewing"):
                raise err(409, "invalid_transition", "대기·검토 중에만 재설명을 요청할 수 있습니다.")
            self.evidence.drop(case_id)
            if c["evidence_state"] == "held":
                self.db.execute("UPDATE cases SET evidence_state='deleted' WHERE id=?", (case_id,))
            self._set_case(case_id, "recheck", user["id"], note or "재설명 요청")
        elif action == "hold":
            self._set_case(case_id, "recheck", user["id"], note or "보류")
        elif action == "record_direct_reconfirm":
            if not note or len(note.strip()) < 5:
                raise err(422, "invalid", "본인에게 직접 확인한 내용을 적어 주세요.")
            if st not in ("recheck", "reconfirm_needed", "reviewing", "pending"):
                raise err(409, "invalid_transition", "이 상태에서는 기록할 수 없습니다.")
            self.db.execute("UPDATE cases SET direct_reconfirm_note=?, updated_at=? WHERE id=?", (note[:500], now, case_id))
            self.db.execute("INSERT INTO case_events(case_id,at,actor,action,note) VALUES(?,?,?,?,?)", (case_id, now, user["id"], "direct_reconfirm", note[:500]))
        elif action == "external_progress":
            if st not in ("reviewing", "in_progress") or not c["review_confirmed_at"]:
                raise err(409, "invalid_transition", "내부 검토 확인 뒤에만 신청·승인 진행을 기록할 수 있습니다.")
            if not note:
                raise err(422, "invalid", "외부 진행 사실을 적어 주세요(수기 기록).")
            self.db.execute("UPDATE cases SET external_note=?, updated_at=? WHERE id=?", (note[:500], now, case_id))
            self._set_case(case_id, "in_progress", user["id"], "외부 진행 수기 기록: " + note[:200])
        elif action == "complete":
            if st not in ("reviewing", "in_progress"):
                raise err(409, "invalid_transition", "검토 중 또는 진행 중인 상담만 완료할 수 있습니다.")
            if is_app and not c["review_confirmed_at"]:
                raise err(409, "hold_required", "신청 도움 요청은 검토 확인 뒤 완료할 수 있습니다.")
            self._discard(case_id)
            self._set_case(case_id, "done", user["id"], note)
        elif action == "reject":
            self._discard(case_id)
            self._set_case(case_id, "rejected", user["id"], note)
        else:
            raise err(422, "invalid", "알 수 없는 동작입니다.")
        return self.center_case_detail(user, case_id)

    def _discard(self, case_id: str) -> None:
        self.evidence.drop(case_id)
        c = self.db.one("SELECT * FROM cases WHERE id=?", (case_id,))
        if c["evidence_state"] in ("held", "receiving"):
            p = loads(c["payload_json"], {})
            p.pop("form", None)
            self.db.execute("UPDATE cases SET evidence_state='deleted', payload_json=? WHERE id=?", (dumps(p), case_id))

    def center_delete_attachments(self, user: dict, case_id: str) -> dict:
        self.case_for_center(user, case_id)
        self._discard(case_id)
        self.db.execute("INSERT INTO case_events(case_id,at,actor,action,note) VALUES(?,?,?,?,?)",
                        (case_id, self.clock.iso(), user["id"], "evidence_deleted", "담당자 수동 삭제"))
        return self.center_case_detail(user, case_id)

    def center_ai_draft(self, user: dict, case_id: str) -> dict:
        d = self.center_case_detail(user, case_id)
        payload = {"shared_reason": d.get("reason") or "", "items": [{"name": i["name"], "code": i.get("code")} for i in d["items"]],
                   "programs": [{"name": p["name"], "target": p["target"][:600], "apply_method": p["apply_method"][:400]} for p in d["programs"]],
                   "shared_answers": d["shared_answers"]}
        c = self.db.one("SELECT * FROM clients WHERE id=?", (d["client"]["id"],))
        names = [c["name"]] + loads(c["family_names"], [])
        txt, ok = deidentify(dumps(payload), names)
        if not ok:
            return {"status": "blocked_pii", "message": "식별 정보가 남아 AI 초안을 만들지 않았습니다.", "checklist": [], "easy_notice": "", "reply_draft": ""}
        import json as _json
        try:
            out = self.ai.chat_json(purpose="center_draft", model=self.settings.memo_model,
                                    system="재가센터 담당자를 돕습니다. 공유 허락된 사유와 연결 사업 정보만 보고 담당자 확인 체크리스트(최대 3개), 어르신께 드릴 쉬운 안내문, 요양보호사에게 보낼 180자 이내 회신 초안을 쓰세요. 자격·승인을 단정하지 말고 실제 기관에 제출하지 않았음을 지키세요.",
                                    payload=_json.loads(txt), schema_name="center_draft", schema=CENTER_DRAFT_SCHEMA)
        except AIError as e:
            return {"status": e.code, "message": e.message, "checklist": [], "easy_notice": "", "reply_draft": ""}
        cl = [str(x)[:120] for x in out.get("checklist", []) if isinstance(x, str)][:3]
        return {"status": "ok", "message": "AI 초안입니다. 검토·수정한 뒤 저장하세요.", "checklist": cl,
                "easy_notice": str(out.get("easy_notice", ""))[:400], "reply_draft": str(out.get("reply_draft", ""))[:180]}

    def center_clients(self, user: dict) -> list[dict]:
        return [{"id": c["id"], "client_no": c["client_no"], "name": c["name"], "age": c["age"], "grade": c["grade"],
                 "region": f"{c['sido']} {c['sigungu']}", "cert_expiry": c["cert_expiry"]}
                for c in self.db.all("SELECT * FROM clients WHERE center_id=? ORDER BY client_no", (user["center_id"],))]

    def center_client(self, user: dict, client_id: str) -> dict:
        c = self.client_for_center(user, client_id)
        reply = self.db.one("SELECT * FROM replies WHERE client_id=? ORDER BY version DESC LIMIT 1", (client_id,))
        rqs = self.db.all("SELECT * FROM required_questions WHERE client_id=? ORDER BY updated_at", (client_id,))
        answers = self.db.all("SELECT a.*, q.qtype, v.date FROM rq_answers a JOIN required_questions q ON q.id=a.rq_id JOIN visits v ON v.id=a.visit_id "
                              "WHERE q.client_id=? AND a.share_consent=1 ORDER BY a.answered_at DESC LIMIT 20", (client_id,))
        return {"client": {k: c[k] for k in ("id", "client_no", "name", "age", "grade", "sido", "sigungu", "income_class", "lives_alone", "cert_expiry")},
                "ledger": self.ledger_rows(client_id), "ledger_labels": LEDGER_LABEL, "ledger_flow": {k: sorted(v) for k, v in LEDGER_FLOW.items()},
                "reply": reply, "required_questions": [{"id": r["id"], "qtype": r["qtype"], "text": RQ_DEFS[r["qtype"]][0], "status": r["status"], "rq_version": r["rq_version"]} for r in rqs],
                "rq_types": {k: v[0] for k, v in RQ_DEFS.items()},
                "shared_answers": [{"date": a["date"], "question": RQ_DEFS[a["qtype"]][0], "answer": a["answer"], "stale": bool(a["stale"])} for a in answers],
                "documents": self.center_client_docs(client_id), "alerts": self.client_alerts(client_id)}

    def save_reply(self, user: dict, client_id: str, body: dict) -> dict:
        self.client_for_center(user, client_id)
        text = str(body.get("text") or "").strip()
        if len(text) > 180:
            raise err(422, "invalid", "회신은 180자 이내로 적어 주세요.")
        status = body.get("status")
        if status not in ("draft", "saved"):
            raise err(422, "invalid", "임시저장 또는 저장을 고르세요.")
        if status == "saved" and not text:
            raise err(422, "invalid", "회신 내용을 적어 주세요.")
        base = int(body.get("base_version") or 0)
        with self.db.tx():
            cur = self.db.one("SELECT * FROM replies WHERE client_id=? ORDER BY version DESC LIMIT 1", (client_id,))
            curv = cur["version"] if cur else 0
            if base != curv:
                raise err(409, "version_conflict", "다른 담당자가 먼저 회신을 바꿨습니다. 새 내용을 확인하세요.", current=cur)
            rid = nid("rp")
            now = self.clock.iso()
            self.db.execute("INSERT INTO replies(id,client_id,version,text,status,case_id,updated_by,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                            (rid, client_id, curv + 1, text, status, body.get("case_id"), user["id"], now))
            if status == "saved":
                # replace any undelivered older reply (old versions never overwrite the new one)
                self.db.execute("DELETE FROM handover WHERE client_id=? AND kind='reply' AND delivered_visit_id IS NULL", (client_id,))
                self.db.execute("INSERT INTO handover(id,client_id,kind,payload_json,created_at) VALUES(?,?,?,?,?)",
                                (nid("ho"), client_id, "reply", dumps({"reply_id": rid, "version": curv + 1}), now))
        if body.get("required_questions") is not None:
            self.set_required_questions(user, client_id, body["required_questions"], rid)
        return self.center_client(user, client_id)

    def set_required_questions(self, user: dict, client_id: str, qtypes: list[str], reply_id: str | None = None) -> dict:
        self.client_for_center(user, client_id)
        want = set(qtypes or [])
        if not want <= set(RQ_DEFS):
            raise err(422, "invalid", "알 수 없는 질문 종류입니다.")
        now = self.clock.iso()
        with self.db.tx():
            rows = {r["qtype"]: r for r in self.db.all("SELECT * FROM required_questions WHERE client_id=?", (client_id,))}
            for qt, r in rows.items():
                if qt not in want and r["status"] != "released":
                    self.db.execute("UPDATE required_questions SET status='released', rq_version=rq_version+1, updated_at=? WHERE id=?", (now, r["id"]))
                elif qt in want and r["status"] != "active":
                    self.db.execute("UPDATE required_questions SET status='active', rq_version=rq_version+1, set_by_reply_id=?, updated_at=? WHERE id=?",
                                    (reply_id, now, r["id"]))
            for qt in want - set(rows):
                self.db.execute("INSERT INTO required_questions VALUES(?,?,?,?,?,?,?)", (nid("rq"), client_id, qt, "active", 1, reply_id, now))
        return {"ok": True}

    def ledger_add(self, user: dict, client_id: str, body: dict) -> dict:
        self.client_for_center(user, client_id)
        name = str(body.get("program_name") or "").strip()
        if not name:
            raise err(422, "invalid", "사업명을 적어 주세요.")
        code = str(body.get("program_code") or "").strip() or None
        st = body.get("status") or "candidate"
        if st not in LEDGER_FLOW:
            raise err(422, "invalid", "상태 값이 올바르지 않습니다.")
        days = body.get("days") or []
        if st == "providing" and body.get("category") == "meal" and not days:
            raise err(422, "invalid", "제공 중인 식사 지원은 담당자가 확인한 요일이 필요합니다.")
        dup = self.db.one("SELECT * FROM ledger WHERE client_id=? AND status NOT IN ('ended','rejected') AND ((program_code IS NOT NULL AND program_code=?) OR program_name=?)",
                          (client_id, code, name))
        if dup:
            raise err(409, "duplicate", "같은 사업이 이미 원장에 있습니다.")
        lid = nid("lg")
        self.db.execute("INSERT INTO ledger(id,client_id,program_code,program_name,source,category,status,days_json,start_date,end_date,note,renew_status,origin,updated_at) "
                        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (lid, client_id, code, name, body.get("source"), body.get("category"), st, dumps(days),
                                                                  body.get("start_date"), body.get("end_date"), body.get("note"), body.get("renew_status"),
                                                                  "manual", self.clock.iso()))
        return {"id": lid}

    def ledger_patch(self, user: dict, entry_id: str, body: dict) -> dict:
        lg = self.db.one("SELECT l.* FROM ledger l JOIN clients c ON c.id=l.client_id WHERE l.id=? AND c.center_id=?", (entry_id, user["center_id"]))
        if not lg:
            raise err(404, "not_found", "찾을 수 없습니다.")
        st = body.get("status", lg["status"])
        if st != lg["status"] and st not in LEDGER_FLOW.get(lg["status"], set()):
            raise err(409, "invalid_transition", f"'{LEDGER_LABEL.get(lg['status'])}'에서 '{LEDGER_LABEL.get(st, st)}'(으)로 바꿀 수 없습니다.")
        days = body.get("days", loads(lg["days_json"], []))
        if any(d not in ("mon", "tue", "wed", "thu", "fri", "sat", "sun") for d in days):
            raise err(422, "invalid", "요일 값이 올바르지 않습니다.")
        if st == "providing" and lg["category"] == "meal" and not days:
            raise err(422, "invalid", "제공 요일을 확인해 입력하세요(한 번 수령한 사실만으로 요일을 정하지 않습니다).")
        if st == "ended" and not (body.get("end_date") or lg["end_date"]):
            raise err(422, "invalid", "종료일을 입력하세요.")
        rs = body.get("renew_status", lg["renew_status"])
        if rs not in (None, "not_started", "in_progress", "done"):
            raise err(422, "invalid", "갱신 상태 값이 올바르지 않습니다.")
        self.db.execute("UPDATE ledger SET status=?, days_json=?, end_date=?, note=?, renew_status=?, updated_at=? WHERE id=?",
                        (st, dumps(days), body.get("end_date", lg["end_date"]), body.get("note", lg["note"]), rs, self.clock.iso(), entry_id))
        if st == "receipt_check" and lg["category"] == "meal":
            rq = self.db.one("SELECT * FROM required_questions WHERE client_id=? AND qtype='lunchbox'", (lg["client_id"],))
            if not rq or rq["status"] != "active":
                self.set_required_questions(user, lg["client_id"],
                                            [r["qtype"] for r in self.db.all("SELECT qtype FROM required_questions WHERE client_id=? AND status='active'", (lg["client_id"],))] + ["lunchbox"])
        return {"ok": True}


AI_STATUS_LABEL = {
    "no_key": "AI 키 없음", "disabled": "AI 꺼짐", "running": "복지사업 비교 중", "success": "AI 사업 비교 완료",
    "no_match": "적합한 근거 없음(정상 0건)", "partial": "일부 자료만 조회·비교", "model_error": "모델 오류", "timeout": "시간 초과",
    "verification_hold": "결과 검증 보류", "model_unavailable": "모델 사용 불가(설정 확인)", "public_data_error": "공공자료 조회 실패",
}
PART_LABEL = {"explanation_audio": "설명 녹음", "consent_video": "동의·서명 연속 영상", "form": "전자 신청 내역", "signature": "신청서 본인 서명"}
