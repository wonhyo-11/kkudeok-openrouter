"""Application (신청 도움 요청) bundle intake: idempotent init + raw-body part uploads into the encrypted memory store."""
from __future__ import annotations

import hashlib
import json
import threading

from .auth import err
from .clock import parse_iso
from .db import dumps, loads
from .recommend import ACTIVE_LEDGER
from .services import HELP_CATEGORY, HELP_ITEMS, TERMINAL_CASE, case_view, sha

CLOCK_SKEW_SECONDS = 120  # device clocks may run slightly ahead; anything further in the future is rejected
FORM_FIELDS = ("applicant_client_no", "applicant_name", "applicant_age", "visit_date", "help_item", "program_code", "program_name",
               "reason", "content_version", "signed_at")
REASON_MAX = 600


def content_hash_of(help_item: str, program: dict | None, reason: str, content_version: int) -> str:
    """Same formula as the app (ApplicationLogic.contentHash): binds item·program·reason·version together."""
    p = program or {}
    return sha(f"{help_item}|{p.get('code') or ''}|{p.get('name') or ''}|{reason}|{content_version}")

PART_LIMITS = {"explanation_audio": 8 * 1024 * 1024, "consent_video": 60 * 1024 * 1024, "signature": 2 * 1024 * 1024, "form": 256 * 1024}
PART_MIME = {"explanation_audio": {"audio/mp4", "audio/m4a", "audio/aac", "audio/3gpp", "audio/wav", "audio/x-wav", "audio/ogg"},
             "consent_video": {"video/mp4"}, "signature": {"image/png"}, "form": {"application/json"}}
ORDER = ["record_elder_at", "record_caregiver_at", "video_elder_at", "video_caregiver_at", "rec_started", "intent_at", "signed_at",
         "rec_ended", "share_consent_at"]


def _is_sha256(x) -> bool:
    return isinstance(x, str) and len(x) == 64 and all(ch in "0123456789abcdef" for ch in x.lower())


def _magic_ok(kind: str, data: bytes) -> bool:
    if kind == "consent_video":
        return len(data) > 12 and data[4:8] == b"ftyp"
    if kind == "signature":
        return data[:8] == b"\x89PNG\r\n\x1a\n"
    if kind == "form":
        try:
            json.loads(data.decode("utf-8"))
            return True
        except Exception:
            return False
    if kind == "explanation_audio":
        return (len(data) > 12 and data[4:8] == b"ftyp") or data[:4] in (b"RIFF", b"OggS", b"#!AM") or data[:2] == b"\xff\xf1"
    return False


class Applications:
    def __init__(self, svc, settings):
        self.svc, self.db, self.clock, self.evidence = svc, svc.db, svc.clock, svc.evidence
        self.settings = settings
        self.sema = threading.BoundedSemaphore(settings.max_concurrent_uploads)
        svc.apps = self

    # ---------------------------------------------------------------- lifetime rules
    def _consent_at(self, c: dict):
        try:
            return parse_iso((loads(c["payload_json"], {}).get("consents") or {}).get("share_consent_at"))
        except Exception:
            return None

    def consent_valid(self, c: dict) -> bool:
        at = self._consent_at(c)
        return at is not None and (self.clock.now() - at).total_seconds() <= self.settings.evidence_ttl_seconds

    def _expire_receiving(self, c: dict, note: str, state: str = "expired") -> None:
        self.evidence.drop(c["id"])
        self.db.execute("UPDATE cases SET evidence_state=? WHERE id=?", (state, c["id"]))
        self.svc._set_case(c["id"], "cancelled", "system", note)

    def refresh(self, c: dict) -> None:
        """Lazy expiry: a bundle that is still receiving after the share-consent window can never become a receipt."""
        if c["status"] == "receiving" and not self.consent_valid(c):
            self._expire_receiving(c, "공유 허락 유효시간(30분) 안에 자료가 모두 도착하지 않아 접수 취소")
        elif c["status"] != "receiving":
            self.svc._refresh_evidence_state(c)

    def sweep(self) -> None:
        for c in self.db.all("SELECT * FROM cases WHERE ctype='application' AND status='receiving'"):
            self.refresh(c)

    def recover_after_restart(self) -> None:
        """Evidence lives only in memory. After a restart:
        - complete bundles (held) → reconfirm_needed / lost (the device copy was already deleted after the receipt)
        - partial bundles still inside the consent window → stay receiving / lost so the app can resend with the same key
        - partial bundles outside the window → cancelled / expired"""
        now = self.clock.iso()
        for c in self.db.all("SELECT * FROM cases WHERE evidence_state IN ('held','receiving')"):
            if c["status"] == "receiving":
                if self.consent_valid(c):
                    self.db.execute("UPDATE cases SET evidence_state='lost', updated_at=? WHERE id=?", (now, c["id"]))
                    self.db.execute("INSERT INTO case_events(case_id,at,actor,action,note) VALUES(?,?,?,?,?)",
                                    (c["id"], now, "system", "evidence_lost", "서버 재시작으로 전송 중 자료 소실 — 유효시간 안에 재전송 가능"))
                else:
                    self._expire_receiving(c, "서버 재시작 · 유효시간 경과로 접수 취소", "lost")
                continue
            self.db.execute("UPDATE cases SET evidence_state='lost' WHERE id=?", (c["id"],))
            if c["status"] not in TERMINAL_CASE:
                self.db.execute("UPDATE cases SET status='reconfirm_needed' WHERE id=?", (c["id"],))
                self.db.execute("INSERT INTO case_events(case_id,at,actor,action,note) VALUES(?,?,?,?,?)",
                                (c["id"], now, "system", "evidence_lost", "서버 재시작으로 메모리 증빙 소실 — 본인 재확인 필요"))

    def _same(self, cp: dict, help_item: str, program: dict | None) -> bool:
        if program:
            return (cp.get("program") or {}).get("code") == program["code"]
        return cp.get("help_item") == help_item and not cp.get("program")

    def _duplicate(self, client_id: str, help_item: str, program: dict | None, exclude: str | None, include_receiving: bool) -> dict | None:
        for c in self.db.all("SELECT * FROM cases WHERE client_id=? AND ctype='application' AND status NOT IN "
                             "('withdrawn','cancelled','rejected','done','reconfirm_needed') AND id!=?", (client_id, exclude or "")):
            if c["status"] == "receiving":
                if not include_receiving or not self.consent_valid(c):
                    continue
            if self._same(loads(c["payload_json"], {}), help_item, program):
                return c
        return None

    def init(self, user: dict, body: dict) -> dict:
        key = str(body.get("idempotency_key") or "")
        if len(key) < 8:
            raise err(422, "invalid", "멱등 키가 필요합니다.")
        v = self.svc.visit_for_caregiver(user, body.get("visit_id", ""))
        help_item = body.get("help_item")
        if help_item not in HELP_ITEMS:
            raise err(422, "invalid", "신청 도움 항목이 올바르지 않습니다. 연결이 불명확하면 센터 문의부터 진행하세요.")
        program = body.get("program") or None
        if program is not None:
            program = {"source": str(program.get("source") or ""), "code": str(program.get("code") or ""), "name": str(program.get("name") or "")}
            if program["source"] not in ("central", "local") or not program["code"] or not program["name"]:
                raise err(422, "invalid", "연결한 사업의 출처·코드·명칭이 모두 필요합니다.")
        consents = body.get("consents") or {}
        rec = body.get("recording") or {}
        parts = body.get("parts") or []
        reason = str(body.get("reason") or "")
        if len(reason) > REASON_MAX:
            raise err(422, "invalid", "신청 사유가 너무 깁니다.")
        try:
            content_version = int(body.get("content_version"))
        except (TypeError, ValueError):
            raise err(422, "invalid", "신청 내용 버전이 필요합니다.")
        if content_version < 1:
            raise err(422, "invalid", "신청 내용 버전이 올바르지 않습니다.")
        if str(body.get("content_hash") or "").lower() != content_hash_of(help_item, program, reason, content_version):
            raise err(422, "content_mismatch", "신청 내용과 내용 해시가 일치하지 않습니다. 설명부터 다시 진행하세요.")
        if consents.get("intent") != "agree":
            raise err(422, "intent_not_agree", "본인의 신청 의사(동의)가 확인되지 않아 보낼 수 없습니다.")
        if not consents.get("share_consent_at"):
            raise err(422, "share_consent_required", "센터 공유 허락이 없어 보낼 수 없습니다.")
        if rec.get("weak_signal"):
            raise err(422, "weak_signal", "신호가 약해 의사를 확실히 확인할 수 없으므로 서명본을 보낼 수 없습니다.")
        if rec.get("demo_mock"):
            raise err(422, "demo_mock", "시연용 모의 미리보기는 실제 증빙으로 보낼 수 없습니다.")
        times = {k: consents.get(k) for k in ("record_elder_at", "record_caregiver_at", "video_elder_at", "video_caregiver_at",
                                              "intent_at", "signed_at", "share_consent_at")}
        times["rec_started"], times["rec_ended"] = rec.get("started_at"), rec.get("ended_at")
        try:
            parsed = [parse_iso(times[k]) for k in ORDER]
        except Exception:
            raise err(422, "invalid", "시점 값이 올바르지 않습니다.")
        if any(x is None for x in parsed):
            raise err(422, "consent_order", "녹음·촬영 허락, 녹화, 의사, 서명, 공유 허락 시점이 모두 필요합니다.")
        for a, b, ka, kb in zip(parsed, parsed[1:], ORDER, ORDER[1:]):
            if b < a:
                raise err(422, "consent_order", f"순서가 맞지 않습니다: {ka} → {kb}")
        if (parsed[7] - parsed[4]).total_seconds() > 150:
            raise err(422, "recording_too_long", "녹화가 2분 30초를 넘어 불완전한 자료로 처리합니다.")
        now = self.clock.now()
        if any((x - now).total_seconds() > CLOCK_SKEW_SECONDS for x in parsed):
            raise err(422, "clock_skew", "기기 시각이 서버보다 앞서 있습니다. 휴대폰 시간을 자동으로 맞춘 뒤 다시 보내세요.")
        if (now - parsed[8]).total_seconds() > self.settings.evidence_ttl_seconds:
            raise err(422, "consent_expired", "공유 허락 후 유효 시간이 지났습니다. 다시 허락을 받으세요.")
        kinds = {p.get("kind") for p in parts}
        if kinds != set(PART_LIMITS):
            raise err(422, "invalid", "설명 녹음·연속 영상·전자 신청 내역·서명을 모두 한 접수로 묶어야 합니다.")
        scope = set(consents.get("share_scope") or [])
        if scope != set(PART_LIMITS):
            raise err(422, "invalid", "공유 범위에 모든 자료가 포함되어야 합니다.")
        pmap = {}
        for p in parts:
            k = p["kind"]
            if p.get("mime") not in PART_MIME[k]:
                raise err(415, "unsupported_type", f"{k} 형식이 올바르지 않습니다.")
            if not isinstance(p.get("size"), int) or not (0 < p["size"] <= PART_LIMITS[k]):
                raise err(413, "too_large", f"{k} 크기가 허용 범위를 넘었습니다.")
            if not isinstance(p.get("sha256"), str) or not _is_sha256(p["sha256"]):
                raise err(422, "invalid", "자료 해시가 필요합니다.")
            pmap[k] = {"sha256": p["sha256"].lower(), "size": p["size"], "mime": p["mime"]}
        payload = {"items": [{"kind": "program" if program else "help", "code": program["code"] if program else "",
                              "name": program["name"] if program else help_item, "source": program["source"] if program else ""}],
                   "help_item": help_item, "program": program, "reason": reason,
                   "content_version": content_version, "content_hash": str(body.get("content_hash") or "").lower(),
                   "consents": {k: consents.get(k) for k in ("record_elder_at", "record_caregiver_at", "video_elder_at", "video_caregiver_at",
                                                             "intent", "intent_at", "signed_at", "share_consent_at", "share_scope")},
                   "recording": {k: rec.get(k) for k in ("started_at", "ended_at", "weak_signal", "tts_mode", "camera_mode")},
                   "parts": pmap, "visit_time": v["started_at"],
                   "client_ref": self.db.one("SELECT client_no FROM clients WHERE id=?", (v["client_id"],))["client_no"]}
        cl = self.db.one("SELECT client_no, name, age FROM clients WHERE id=?", (v["client_id"],))
        # the confirmed application content the form part must match exactly (server-held originals, not the app's copy)
        payload["expected_form"] = {"applicant_client_no": cl["client_no"], "applicant_name": cl["name"], "applicant_age": cl["age"],
                                    "visit_date": v["date"], "help_item": help_item, "program_code": program["code"] if program else "",
                                    "program_name": program["name"] if program else "", "reason": reason,
                                    "content_version": content_version, "signed_at": consents.get("signed_at")}
        h = sha(dumps(payload))
        with self.db.tx():
            ex = self.db.one("SELECT * FROM cases WHERE idempotency_key=?", (key,))
            if ex:
                if ex["content_hash"] != h or ex["caregiver_id"] != user["id"]:
                    raise err(409, "idempotency_conflict", "같은 전송 번호로 다른 내용이 이미 접수되었습니다.")
                self.refresh(ex)
                ex = self.db.one("SELECT * FROM cases WHERE id=?", (ex["id"],))
                return {**case_view(ex, self.evidence.kinds(ex["id"]), list(PART_LIMITS)), "duplicate": True}
            # duplicate active & ledger conflicts
            ledger = self.svc.ledger_rows(v["client_id"])
            cat = HELP_CATEGORY[help_item]
            if help_item == "장기요양 인정 갱신":
                rl = next((x for x in ledger if x.get("category") == "renew"), None)
                if rl and rl["renew_status"] in ("in_progress", "done"):
                    raise err(409, "duplicate_active", "갱신이 이미 진행 중이거나 완료로 기록돼 있습니다.")
            for lg in ledger:
                if lg["status"] in ACTIVE_LEDGER and ((program and lg.get("program_code") == program["code"]) or (not program and lg.get("category") == cat)):
                    raise err(409, "duplicate_active", f"'{lg['program_name']}'이(가) 이미 '{lg['status_label']}' 상태입니다.")
            fa = self.db.one("SELECT answer FROM field_status WHERE visit_id=? AND target_key=?", (v["id"], f"need:{cat}"))
            if fa:
                blk = self.svc._renew_block(next((x for x in ledger if x.get("category") == "renew"), None), fa["answer"]) if cat == "renew" else \
                    self.svc._block_reason(next((x for x in ledger if x.get("category") == cat and x["status"] not in ("ended", "rejected")), None), fa["answer"])
                if blk:
                    raise err(409, blk["code"], blk["message"])
            dup = self._duplicate(v["client_id"], help_item, program, None, include_receiving=True)
            if dup:
                if dup["status"] == "receiving":
                    raise err(409, "duplicate_receiving", "같은 지원의 다른 신청 자료가 지금 전송 중입니다. 먼저 보낸 신청을 마치거나 취소하세요.")
                raise err(409, "duplicate_active", "같은 지원의 신청 도움 요청이 이미 센터에서 진행 중입니다.")
            cid = self.svc._new_case(v, user, "application", key, payload, "receiving", h)
            self.db.execute("UPDATE cases SET evidence_state='receiving' WHERE id=?", (cid,))
        c = self.db.one("SELECT * FROM cases WHERE id=?", (cid,))
        return {**case_view(c, [], list(PART_LIMITS)), "duplicate": False}

    async def put_part(self, user: dict, case_id: str, kind: str, request) -> dict:
        c = self.db.one("SELECT * FROM cases WHERE id=? AND caregiver_id=? AND ctype='application'", (case_id, user["id"]))
        if not c:
            raise err(404, "not_found", "찾을 수 없습니다.")
        if kind not in PART_LIMITS:
            raise err(422, "invalid", "알 수 없는 자료 종류입니다.")
        self.refresh(c)
        c = self.db.one("SELECT * FROM cases WHERE id=?", (case_id,))
        if c["status"] != "receiving":
            view = case_view(c, self.evidence.kinds(case_id), list(PART_LIMITS))
            if kind in view["received"]:
                return {**view, "duplicate": True}  # already here — never re-upload
            if c["status"] == "cancelled" and c["evidence_state"] in ("expired", "lost"):
                raise err(410, "expired", "유효시간이 지나 자료를 받을 수 없습니다. 본인 재확인이 필요합니다.", case=view)
            raise err(409, "terminal_state" if c["status"] in TERMINAL_CASE else "not_receiving",
                      "이 접수는 더 이상 자료를 받지 않습니다.", case=view)
        p = loads(c["payload_json"], {})
        spec = p["parts"][kind]
        ctype = (request.headers.get("content-type") or "").split(";")[0].strip().lower()
        if ctype != "application/octet-stream":
            raise err(415, "unsupported_type", "자료는 application/octet-stream 으로 보내세요.")
        declared = request.headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > PART_LIMITS[kind]:
            raise err(413, "too_large", "자료가 너무 큽니다.")
        if not self.sema.acquire(blocking=False):
            raise err(429, "too_many_uploads", "동시에 올리는 자료가 너무 많습니다. 잠시 뒤 다시 시도하세요.")
        try:
            buf = bytearray()
            async for chunk in request.stream():  # memory only — no multipart parser, no temp files
                buf += chunk
                if len(buf) > PART_LIMITS[kind]:
                    raise err(413, "too_large", "자료가 너무 큽니다.")
        finally:
            self.sema.release()
        data = bytes(buf)
        if hashlib.sha256(data).hexdigest() != spec["sha256"] or len(data) != spec["size"]:
            raise err(422, "hash_mismatch", "자료 해시 또는 크기가 접수 내용과 다릅니다.")
        if not _magic_ok(kind, data):
            raise err(415, "unsupported_type", "자료 형식이 올바르지 않습니다.")
        if kind == "form":
            bad = self._form_mismatch(json.loads(data.decode("utf-8")), p)
            if bad:
                raise err(422, "content_mismatch", "전자 신청 내역이 확정된 신청 내용과 다릅니다: " + ", ".join(bad), fields=bad)
        if not self.consent_valid(c):
            self._expire_receiving(c, "공유 허락 유효시간(30분) 경과 — 자료 수신 거부")
            raise err(410, "expired", "공유 허락 유효시간이 지나 자료를 받을 수 없습니다. 본인 재확인이 필요합니다.")
        try:
            self.evidence.put(case_id, kind, data, spec["mime"])
        except TimeoutError:
            raise err(410, "expired", "보관 시간이 지나 자료를 받을 수 없습니다. 본인 재확인이 필요합니다.")
        del buf, data
        now = self.clock.iso()
        dup_cancelled = False
        with self.db.tx():
            c = self.db.one("SELECT * FROM cases WHERE id=?", (case_id,))
            if c["evidence_first_received_at"] is None or c["evidence_state"] == "lost":
                self.db.execute("UPDATE cases SET evidence_first_received_at=?, evidence_state='receiving' WHERE id=?", (now, case_id))
            received = self.evidence.kinds(case_id)
            missing = [k for k in PART_LIMITS if k not in received]
            if not missing and c["status"] == "receiving":
                # last part: re-check duplicates inside the same transaction (two keys racing for the same support)
                dup = self._duplicate(c["client_id"], p.get("help_item"), p.get("program"), case_id, include_receiving=False)
                if dup:
                    self.evidence.drop(case_id)
                    self.db.execute("UPDATE cases SET evidence_state='deleted' WHERE id=?", (case_id,))
                    self.svc._set_case(case_id, "cancelled", "system", "같은 지원의 다른 신청이 먼저 접수되어 중복 취소")
                    dup_cancelled = True
                else:
                    self.db.execute("UPDATE cases SET status='pending', evidence_state='held', updated_at=? WHERE id=?", (now, case_id))
                    self.db.execute("INSERT INTO case_events(case_id,at,actor,action,note) VALUES(?,?,?,?,?)",
                                    (case_id, now, user["id"], "bundle_complete", "모든 자료 도착·해시·신청 내용 일치"))
        c = self.db.one("SELECT * FROM cases WHERE id=?", (case_id,))
        if dup_cancelled:
            raise err(409, "duplicate_active", "같은 지원의 신청 도움 요청이 이미 센터에 접수되어 이 전송은 취소했습니다.",
                      case=case_view(c, [], list(PART_LIMITS)))
        return {**case_view(c, self.evidence.kinds(case_id), list(PART_LIMITS)), "duplicate": False}

    def _form_mismatch(self, f: dict, p: dict) -> list[str]:
        exp = p.get("expected_form")
        if not isinstance(f, dict) or not exp:
            return ["form"]
        bad = []
        for k in FORM_FIELDS:
            a, b = f.get(k), exp.get(k)
            if k == "signed_at":
                try:
                    ok = abs((parse_iso(a) - parse_iso(b)).total_seconds()) <= 1
                except Exception:
                    ok = False
            elif k in ("applicant_age", "content_version"):
                ok = isinstance(a, int) and not isinstance(a, bool) and a == b
            else:
                ok = str(a if a is not None else "") == str(b if b is not None else "")
            if not ok:
                bad.append(k)
        return bad
