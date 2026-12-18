"""Ledger import from .xlsx / .csv (UTF-8 or CP949). Parsed in memory; the uploaded file is never stored.
Rows are linked ONLY by 대상자 번호 (client_no) after explicit manual confirmation — never by name."""
from __future__ import annotations

import csv
import io

from .auth import err
from .db import dumps
from .services import LEDGER_FLOW, nid

SUGGEST = {
    "client_no": ["대상자번호", "대상자 번호", "수급자번호", "client_no"],
    "program_code": ["사업코드", "서비스ID", "servId", "코드"],
    "program_name": ["사업명", "서비스명", "지원명"],
    "source": ["출처", "구분"],
    "status": ["상태", "진행상태"],
    "days": ["요일", "제공요일"],
    "start_date": ["시작일", "개시일"],
    "end_date": ["종료일"],
    "category": ["분류", "유형"],
}
STATUS_KO = {"검토 후보": "candidate", "미신청": "not_applied", "신청 중": "applying", "승인": "approved", "수령 확인 요청": "receipt_check",
             "방문 답변": "visit_answered", "담당자 확인": "staff_confirmed", "제공 중": "providing", "반려": "rejected", "보류": "on_hold", "종료": "ended"}
DAY_KO = {"월": "mon", "화": "tue", "수": "wed", "목": "thu", "금": "fri", "토": "sat", "일": "sun"}


def parse_upload(data: bytes, filename: str, sheet: str | None, header_row: int, encoding: str) -> dict:
    name = (filename or "").lower()
    if not data:
        raise err(422, "invalid", "빈 파일입니다.")
    sheets: list[str] = []
    rows: list[list[str]] = []
    if name.endswith(".xlsx") or data[:2] == b"PK":
        from openpyxl import load_workbook
        try:
            wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        except Exception:
            raise err(415, "unsupported_type", "엑셀 파일을 열 수 없습니다.")
        sheets = wb.sheetnames
        ws = wb[sheet] if sheet in sheets else wb[sheets[0]]
        for r in ws.iter_rows(values_only=True):
            rows.append(["" if v is None else str(v).strip() for v in r])
            if len(rows) > 5000:
                break
        wb.close()
        used = ws.title
    elif name.endswith(".csv") or True:
        text = None
        encs = ["utf-8-sig", "cp949"] if encoding == "auto" else [encoding]
        for e in encs:
            try:
                text = data.decode(e)
                break
            except (UnicodeDecodeError, LookupError):
                continue
        if text is None:
            raise err(415, "unsupported_type", "UTF-8 또는 CP949 CSV만 읽을 수 있습니다.")
        rows = [[c.strip() for c in r] for r in csv.reader(io.StringIO(text))][:5001]
        sheets, used = ["CSV"], "CSV"
    if header_row < 1 or header_row > len(rows):
        raise err(422, "invalid", "제목 행 번호가 올바르지 않습니다.")
    headers = rows[header_row - 1]
    body = [r for r in rows[header_row:] if any(c for c in r)]
    mapping = {}
    for field, cands in SUGGEST.items():
        for i, h in enumerate(headers):
            if h.replace(" ", "") in [c.replace(" ", "") for c in cands]:
                mapping[field] = i
                break
    del data
    return {"sheets": sheets, "sheet": used, "header_row": header_row, "headers": headers, "rows": body[:2000],
            "row_count": len(body), "mapping_suggest": mapping, "note": "원본 파일은 보관하지 않았습니다. 대상자 번호로만 연결합니다."}


def _days(v) -> list[str]:
    if isinstance(v, list):
        return [d for d in v if d in DAY_KO.values()]
    return [DAY_KO[ch] for ch in str(v or "") if ch in DAY_KO]


def commit_rows(svc, user: dict, rows: list[dict]) -> dict:
    db = svc.db
    added, skipped, errors = 0, [], []
    for i, r in enumerate(rows[:2000]):
        if r.get("confirmed") is not True:
            skipped.append({"row": i, "reason": "담당자 확인 안 함"})
            continue
        no = str(r.get("client_no") or "").strip()
        c = db.one("SELECT * FROM clients WHERE client_no=? AND center_id=?", (no, user["center_id"]))
        if not c:
            errors.append({"row": i, "reason": f"대상자 번호 '{no}'를 찾을 수 없습니다(이름으로는 연결하지 않음)."})
            continue
        name = str(r.get("program_name") or "").strip()
        if not name:
            errors.append({"row": i, "reason": "사업명 없음"})
            continue
        code = str(r.get("program_code") or "").strip() or None
        st = r.get("status") or "candidate"
        st = STATUS_KO.get(st, st)
        if st not in LEDGER_FLOW:
            errors.append({"row": i, "reason": f"상태 '{st}'를 알 수 없음"})
            continue
        days = _days(r.get("days"))
        start = str(r.get("start_date") or "") or None
        dup = db.one("SELECT id FROM ledger WHERE client_id=? AND ((program_code IS NOT NULL AND program_code=?) OR program_name=?) AND IFNULL(start_date,'')=IFNULL(?,'')",
                     (c["id"], code, name, start))
        if dup:
            skipped.append({"row": i, "reason": "이미 같은 기록이 있음"})
            continue
        db.execute("INSERT INTO ledger(id,client_id,program_code,program_name,source,category,status,days_json,start_date,end_date,note,origin,updated_at) "
                   "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   (nid("lg"), c["id"], code, name, r.get("source"), r.get("category"), st, dumps(days), start, r.get("end_date") or None,
                    "가져오기(수동 확인)", "import", svc.clock.iso()))
        added += 1
    return {"added": added, "skipped": skipped, "errors": errors,
            "note": "가져온 기록은 센터 원장입니다. 자동 실수급 조회나 지속 동기화가 아닙니다."}
