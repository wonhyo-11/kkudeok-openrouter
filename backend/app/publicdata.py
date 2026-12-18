"""Public welfare program data (data.go.kr B554287). Reads ALL pages of the central list and the whole
province's local list — never narrowed by memo keywords. Keys and full URLs are never logged.
"""
from __future__ import annotations

import logging
import math
import threading
import time
import urllib.parse
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

import httpx

from .db import dumps, loads

log = logging.getLogger("kkudeok.public")

CENTRAL_LIST = "https://apis.data.go.kr/B554287/NationalWelfareInformationsV001/NationalWelfarelistV001"
CENTRAL_DETAIL = "https://apis.data.go.kr/B554287/NationalWelfareInformationsV001/NationalWelfaredetailedV001"
LOCAL_LIST = "https://apis.data.go.kr/B554287/LocalGovernmentWelfareInformations/LcgvWelfarelist"
LOCAL_DETAIL = "https://apis.data.go.kr/B554287/LocalGovernmentWelfareInformations/LcgvWelfaredetailed"

PAGE_SIZE = 500
MAX_PAGES = 200
AUTH_CODES = {"20", "30", "31", "32", "33"}
QUOTA_CODES = {"22"}


class PublicDataError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


@dataclass
class FetchResult:
    source: str
    status: str  # ok | zero | partial | auth_error | quota | error | no_key
    programs: list[dict] = field(default_factory=list)
    total_count: int = 0
    pages_ok: int = 0
    pages_failed: list[int] = field(default_factory=list)
    duplicate_pages: list[int] = field(default_factory=list)
    message: str = ""
    fetched_at: str = ""
    mode: str = "live"  # live | stored


def normalize_key(key: str) -> str:
    """Accept both the 'Encoding' and 'Decoding' key forms; return the decoded key (httpx encodes once)."""
    k = key.strip()
    if "%" in k:
        k = urllib.parse.unquote(k)
    return k


def _text(el: ET.Element | None) -> str:
    if el is None:
        return ""
    return " ".join(t.strip() for t in el.itertext() if t and t.strip())


def _child(el: ET.Element, *names: str) -> str:
    for n in names:
        c = el.find(n)
        if c is not None:
            t = _text(c)
            if t:
                return t
    return ""


def _parse_xml(content: bytes) -> ET.Element:
    try:
        return ET.fromstring(content)
    except ET.ParseError:
        txt = content[:200].decode("utf-8", "ignore")
        if "Unauthorized" in txt or "SERVICE_KEY" in txt:
            raise PublicDataError("auth_error", "공공데이터 서비스키 인증에 실패했습니다.")
        if "LIMITED" in txt or "exceed" in txt.lower():
            raise PublicDataError("quota", "공공데이터 일일 호출 한도를 넘었습니다.")
        raise PublicDataError("error", "공공데이터 응답을 해석하지 못했습니다.")


def _check_header(root: ET.Element) -> None:
    reason = _text(root.find(".//returnReasonCode"))
    if reason:
        if reason in AUTH_CODES:
            raise PublicDataError("auth_error", "공공데이터 서비스키 인증 문제입니다(등록·승인 여부 확인).")
        if reason in QUOTA_CODES:
            raise PublicDataError("quota", "공공데이터 일일 호출 한도를 넘었습니다.")
        if reason not in ("0", "00"):
            raise PublicDataError("error", f"공공데이터 오류 코드 {reason}.")
    rc = _text(root.find(".//resultCode"))
    if rc and rc not in ("0", "00"):
        msg = _text(root.find(".//resultMessage"))
        if rc in AUTH_CODES:
            raise PublicDataError("auth_error", "공공데이터 서비스키 인증 문제입니다.")
        if rc in QUOTA_CODES:
            raise PublicDataError("quota", "공공데이터 일일 호출 한도를 넘었습니다.")
        raise PublicDataError("error", f"공공데이터 오류 {rc} {msg}".strip())


def _norm_program(el: ET.Element, source: str) -> dict:
    code = _child(el, "servId")
    p = {
        "source": source,
        "code": code,
        "name": _child(el, "servNm"),
        "summary": _child(el, "servDgst"),
        "dept": _child(el, "bizChrDeptNm", "jurOrgNm"),
        "org": _child(el, "jurMnofNm"),
        "sido": _child(el, "ctpvNm"),
        "sigungu": _child(el, "sggNm"),
        "life": _child(el, "lifeArray", "lifeNmArray"),
        "targets": _child(el, "trgterIndvdlArray", "trgterIndvdlNmArray"),
        "themes": _child(el, "intrsThemaArray", "intrsThemaNmArray"),
        "cycle": _child(el, "sprtCycNm"),
        "provision": _child(el, "srvPvsnNm"),
        "apply_method": _child(el, "aplyMtdNm"),
        "link": _child(el, "servDtlLink"),
        "start": _child(el, "enfcBgngYmd"),
        "end": _child(el, "enfcEndYmd"),
        "updated": _child(el, "lastModYmd", "svcfrstRegTs"),
    }
    return p


class PublicData:
    def __init__(self, settings, db, clock, transport: httpx.BaseTransport | None = None, usage=None):
        self.settings, self.db, self.clock = settings, db, clock
        self.transport = transport
        self.usage = usage  # runtime.UsageLog: per-request daily count (shared by all caregivers), no URLs/keys
        self._short: dict[str, tuple[float, object]] = {}
        self._locks: dict[str, threading.Lock] = {}
        self._glock = threading.Lock()
        self.http_calls = 0  # test/diagnostic counter (no URLs)

    @property
    def key_configured(self) -> bool:
        return bool(self.settings.public_data_key)

    def _lock_for(self, k: str) -> threading.Lock:
        with self._glock:
            return self._locks.setdefault(k, threading.Lock())

    def _account(self, provider: str, purpose: str, ok: bool, code: str | None = None, status: int | None = None, msg: str = ""):
        if self.usage is not None:
            self.usage.record(provider=provider, purpose=purpose, ok=ok, code=code, http_status=status, message=msg)

    def _get(self, url: str, params: dict, purpose: str | None = None) -> ET.Element:
        provider = "public_central" if "NationalWelfare" in url else "public_local"
        purpose = purpose or ("detail" if "detailed" in url else "list")
        params = {"serviceKey": normalize_key(self.settings.public_data_key), **params}
        last: Exception | None = None
        for attempt in range(3):  # bounded retry; never on auth/quota
            if self.usage is not None and self.usage.count_today(provider) >= self.settings.public_daily_limit:
                raise PublicDataError("quota", f"오늘 호출 수가 서버에 설정한 일일 한도({self.settings.public_daily_limit}회)에 도달해 조회하지 않았습니다.")
            status = None
            try:
                self.http_calls += 1
                with httpx.Client(transport=self.transport, timeout=30) as c:
                    r = c.get(url, params=params)
                status = r.status_code
                if r.status_code in (401, 403):
                    raise PublicDataError("auth_error", "공공데이터 서비스키 인증에 실패했습니다.")
                if r.status_code == 429:
                    raise PublicDataError("quota", "공공데이터 호출 한도를 넘었습니다.")
                if r.status_code >= 500:
                    raise PublicDataError("error", f"공공데이터 서버 오류(HTTP {r.status_code}).")
                if r.status_code != 200:
                    raise PublicDataError("error", f"공공데이터 요청 실패(HTTP {r.status_code}).")
                root = _parse_xml(r.content)
                _check_header(root)
                self._account(provider, purpose, True, None, status)
                return root
            except PublicDataError as e:
                self._account(provider, purpose, False, e.code, status, e.message)
                if e.code in ("auth_error", "quota"):
                    raise
                last = e
            except httpx.TimeoutException:
                last = PublicDataError("timeout", "공공데이터 응답 시간이 초과되었습니다.")
                self._account(provider, purpose, False, "timeout", None, last.message)
            except httpx.HTTPError:
                last = PublicDataError("error", "공공데이터 서버에 연결하지 못했습니다.")
                self._account(provider, purpose, False, "network", None, last.message)
            time.sleep(0.2 * (attempt + 1) if self.transport is None else 0)
        raise last  # type: ignore[misc]

    # ---------------- lists ----------------
    def _fetch_list(self, source: str, sido: str) -> FetchResult:
        url = CENTRAL_LIST if source == "central" else LOCAL_LIST
        base = {"callTp": "L", "srchKeyCode": "003"} if source == "central" else {"ctpvNm": sido}
        res = FetchResult(source=source, status="ok", fetched_at=self.clock.iso())
        seen: dict[str, dict] = {}
        page_sigs: set[tuple] = set()
        total = None
        page = 1
        while page <= MAX_PAGES:
            try:
                root = self._get(url, {**base, "pageNo": str(page), "numOfRows": str(PAGE_SIZE)})
            except PublicDataError as e:
                if e.code in ("auth_error", "quota"):
                    res.status, res.message = e.code, e.message
                    if seen:
                        res.status = "partial" if e.code == "quota" else e.code
                    res.programs = list(seen.values())
                    res.total_count = total or 0
                    return res
                res.pages_failed.append(page)
                if total is None:
                    res.status, res.message = "error", e.message
                    return res
                page += 1
                if page > math.ceil(total / PAGE_SIZE):
                    break
                continue
            tc = _text(root.find(".//totalCount"))
            if total is None:
                total = int(tc) if tc.isdigit() else 0
            items = root.findall(".//servList")
            sig = tuple(_child(i, "servId") for i in items)
            if items and sig in page_sigs:
                res.duplicate_pages.append(page)
            page_sigs.add(sig)
            for it in items:
                p = _norm_program(it, source)
                if source == "local" and not p["sido"]:
                    p["sido"] = sido
                if p["code"] and p["code"] not in seen:
                    seen[p["code"]] = p
            res.pages_ok += 1
            last_page = max(1, math.ceil((total or 0) / PAGE_SIZE))
            if page >= last_page or not items:
                break
            page += 1
        res.total_count = total or 0
        res.programs = list(seen.values())
        if res.pages_failed or res.duplicate_pages or (total and len(seen) < total and len(seen) < total * 0.98):
            res.status = "partial"
            res.message = f"일부 페이지 실패 {res.pages_failed} / 중복 {res.duplicate_pages}, 수집 {len(seen)}/{total}"
        elif (total or 0) == 0:
            res.status = "zero"
        return res

    def get_list(self, source: str, sido: str = "") -> FetchResult:
        if not self.key_configured:
            return FetchResult(source=source, status="no_key", message="PUBLIC_DATA_API_KEY가 설정되지 않았습니다.")
        today = self.clock.today()
        ck = f"list:{source}:{sido if source == 'local' else ''}"
        with self._lock_for(ck):  # request merging: concurrent callers wait for one fetch
            hit = self._short.get(ck)
            if hit and self.clock.monotonic() - hit[0] < self.settings.public_cache_seconds and hit[1].fetched_at[:10] == today:
                r = hit[1]
                return FetchResult(**{**r.__dict__, "mode": "stored"})
            row = self.db.one("SELECT * FROM public_cache WHERE cache_key=? AND kst_date=? AND status IN ('ok','zero')", (ck, today))
            if row:
                d = loads(row["payload_json"])
                r = FetchResult(source=source, status=row["status"], programs=d["programs"], total_count=d["total"],
                                pages_ok=d["pages_ok"], fetched_at=row["fetched_at"], mode="stored")
                self._short[ck] = (self.clock.monotonic(), r)
                return r
            r = self._fetch_list(source, sido)
            self._store(ck, source, sido, r, today)
            return r

    def _store(self, ck: str, source: str, sido: str, r: FetchResult, today: str) -> None:
        if r.status not in ("ok", "zero"):  # failures are never cached as normal results
            return
        self.db.execute("INSERT OR REPLACE INTO public_cache VALUES(?,?,?,?,?)",
                        (ck, r.fetched_at, today, r.status,
                         dumps({"programs": r.programs, "total": r.total_count, "pages_ok": r.pages_ok})))
        self._short[ck] = (self.clock.monotonic(), r)
        self.db.execute("INSERT OR REPLACE INTO meta(k,v) VALUES(?,?)",
                        (f"public_last_ok:{source}", dumps({"at": r.fetched_at, "count": len(r.programs), "sido": sido if source == "local" else ""})))

    # ---------------- detail ----------------
    def get_detail(self, source: str, code: str) -> dict:
        """Return {'status': ok|missing|error|auth_error|quota|no_key, 'detail': {...}}."""
        if not self.key_configured:
            return {"status": "no_key"}
        today = self.clock.today()
        ck = f"detail:{source}:{code}"
        with self._lock_for(ck):
            row = self.db.one("SELECT * FROM public_cache WHERE cache_key=? AND kst_date=? AND status='ok'", (ck, today))
            if row:
                return {"status": "ok", "detail": loads(row["payload_json"]), "mode": "stored", "fetched_at": row["fetched_at"]}
            url = CENTRAL_DETAIL if source == "central" else LOCAL_DETAIL
            params = {"callTp": "D", "servId": code} if source == "central" else {"servId": code}
            try:
                root = self._get(url, params)
            except PublicDataError as e:
                return {"status": e.code, "message": e.message}
            node = root.find(".//wantedDtl")
            if node is None:
                node = root
            got = _child(node, "servId")
            if not got:
                return {"status": "missing", "message": "상세 자료가 없습니다."}
            d = {
                "source": source, "code": got, "name": _child(node, "servNm"),
                "dept": _child(node, "bizChrDeptNm", "jurOrgNm"), "org": _child(node, "jurMnofNm"),
                "sido": _child(node, "ctpvNm"), "sigungu": _child(node, "sggNm"),
                "summary": _child(node, "servDgst", "wlfareInfoOutlCn"),
                "target": _child(node, "tgtrDtlCn", "sprtTrgtCn"),
                "criteria": _child(node, "slctCritCn"),
                "benefit": _child(node, "alwServCn"),
                "apply_method": _child(node, "aplyMtdCn", "applmetList", "aplyMtdNm"),
                "contact": _child(node, "inqplCtadrList"),
                "link": _child(node, "servDtlLink") or (_text(node.find(".//inqplHmpgReldList")) or ""),
                "start": _child(node, "enfcBgngYmd"), "end": _child(node, "enfcEndYmd"),
                "cycle": _child(node, "sprtCycNm"),
                # official forms/attachments list (서식·자료) — names only, used by the document guide
                "forms": [t for t in (_text(x) for x in node.findall(".//basfrmList")) if t][:10],
                "apply_list": [t for t in (_text(x) for x in node.findall(".//applmetList")) if t][:10],
            }
            fetched = self.clock.iso()
            self.db.execute("INSERT OR REPLACE INTO public_cache VALUES(?,?,?,?,?)", (ck, fetched, today, "ok", dumps(d)))
            return {"status": "ok", "detail": d, "mode": "live", "fetched_at": fetched}

    # ---------------- admin ----------------
    def test_connection(self, source: str, sido: str = "서울특별시") -> dict:
        """One list request (1 row). No charge, but it counts toward the portal's daily quota."""
        if not self.key_configured:
            return {"source": source, "ok": False, "code": "no_key", "message": "공공데이터포털 인증키가 등록되지 않았습니다."}
        url = CENTRAL_LIST if source == "central" else LOCAL_LIST
        base = {"callTp": "L", "srchKeyCode": "003"} if source == "central" else {"ctpvNm": sido}
        try:
            root = self._get(url, {**base, "pageNo": "1", "numOfRows": "1"}, purpose="connection_test")
        except PublicDataError as e:
            return {"source": source, "ok": False, "code": e.code, "message": e.message}
        tc = _text(root.find(".//totalCount"))
        return {"source": source, "ok": True, "code": "ok", "total_count": int(tc) if tc.isdigit() else None,
                "message": "정상 응답" + (f" · 전체 {tc}건" if tc.isdigit() else "")}

    def last_ok(self, source: str) -> dict | None:
        r = self.db.one("SELECT v FROM meta WHERE k=?", (f"public_last_ok:{source}",))
        return loads(r["v"]) if r else None

    def cache_status(self) -> dict:
        today = self.clock.today()
        lists = []
        for row in self.db.all("SELECT cache_key, fetched_at, kst_date, status, payload_json FROM public_cache WHERE cache_key LIKE 'list:%' ORDER BY cache_key"):
            d = loads(row["payload_json"], {})
            _, source, sido = row["cache_key"].split(":", 2)
            lists.append({"source": source, "sido": sido, "fetched_at": row["fetched_at"], "status": row["status"],
                          "programs": len(d.get("programs", [])), "valid": row["kst_date"] == today})
        det = self.db.one("SELECT COUNT(*) AS n FROM public_cache WHERE cache_key LIKE 'detail:%' AND kst_date=?", (today,))
        return {"lists": lists, "details_today": det["n"] if det else 0, "policy": "공공자료 목록·상세는 서버에서 하루(KST) 단위로 캐시해 모든 요양보호사가 함께 씁니다. 실패한 조회는 캐시하지 않습니다."}

    def refresh(self) -> dict:
        """Re-read every cached list (all pages) now. A list's cache is replaced only when the new read succeeds,
        so a failed refresh never throws away valid data. Detail caches are kept (re-read lazily on a new day)."""
        if not self.key_configured:
            return {"results": [], "message": "공공데이터포털 인증키가 등록되지 않았습니다."}
        targets = {("central", "")}
        for r in self.db.all("SELECT cache_key FROM public_cache WHERE cache_key LIKE 'list:local:%'"):
            targets.add(("local", r["cache_key"].split(":", 2)[2]))
        for r in self.db.all("SELECT DISTINCT sido FROM clients WHERE sido IS NOT NULL AND sido<>''"):
            targets.add(("local", r["sido"]))
        today, out = self.clock.today(), []
        for source, sido in sorted(targets):
            ck = f"list:{source}:{sido}"
            with self._lock_for(ck):
                r = self._fetch_list(source, sido)
                self._store(ck, source, sido, r, today)
            out.append({"source": source, "sido": sido, "status": r.status, "programs": len(r.programs), "message": r.message,
                        "kept_previous": r.status not in ("ok", "zero")})
            if r.status in ("auth_error", "quota"):
                break
        return {"results": out}

    def catalog(self, sido: str) -> dict:
        central = self.get_list("central")
        local = self.get_list("local", sido)
        return {"central": central, "local": local}
