"use strict";
// 끄덕 센터 웹 — DOM is built with textContent only (no innerHTML of server data).
const S = { csrf: null, filter: "pending", caseId: null, clientId: null, blobs: [], timer: null, imp: null };
const STATUS = { receiving: "전송 중(미접수)", pending: "대기", reviewing: "검토 중", recheck: "재확인·보완 요청", reconfirm_needed: "본인 재확인 필요",
  in_progress: "신청·승인 진행", done: "완료", withdrawn: "철회됨", cancelled: "취소됨(철회)", rejected: "반려(철회)" };
const CTYPE = { inquiry: "신청 없이 문의", application: "신청 도움 요청", recheck: "첨부 없이 재확인 요청", followup: "방문 답변 추가 확인" };
const EV = { none: "첨부 없음", receiving: "수신 중", held: "보관 중(암호화·메모리)", deleted: "삭제됨", expired: "만료·폐기", lost: "서버 재시작으로 소실", destroyed: "파기됨" };
const FILTERS = [["pending", "대기"], ["reviewing", "검토 중"], ["recheck", "재확인·보완 요청"], ["in_progress", "신청·승인 진행"], ["done", "완료"], ["withdrawn", "철회됨"]];
const DAYS = [["mon", "월"], ["tue", "화"], ["wed", "수"], ["thu", "목"], ["fri", "금"], ["sat", "토"], ["sun", "일"]];

function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (k === "class") el.className = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (v === true) el.setAttribute(k, "");
    else if (v !== false && v != null) el.setAttribute(k, v);
  }
  for (const c of kids.flat()) { if (c == null || c === false) continue; el.append(c instanceof Node ? c : document.createTextNode(String(c))); }
  return el;
}
const $ = (id) => document.getElementById(id);
const clear = (el) => { while (el.firstChild) el.removeChild(el.firstChild); return el; };

async function api(method, path, body, raw) {
  const opt = { method, credentials: "same-origin", headers: {} };
  if (method !== "GET") opt.headers["X-CSRF-Token"] = S.csrf || "";
  if (raw) { opt.body = raw; opt.headers["Content-Type"] = "application/octet-stream"; }
  else if (body !== undefined) { opt.body = JSON.stringify(body); opt.headers["Content-Type"] = "application/json"; }
  const r = await fetch(path, opt);
  if (r.status === 401) { showLogin(); throw new Error("로그인이 필요합니다."); }
  const ct = r.headers.get("content-type") || "";
  const data = ct.includes("json") ? await r.json() : await r.blob();
  if (!r.ok) { const e = new Error((data && data.message) || ("HTTP " + r.status)); e.data = data; e.status = r.status; throw e; }
  return data;
}

function showLogin() { $("login").classList.remove("hidden"); $("app").classList.add("hidden"); clear($("who")); }
async function boot() {
  try {
    const s = await api("GET", "/api/center/session");
    S.csrf = s.csrf; enter(s);
  } catch (e) { showLogin(); }
}
function enter(s) {
  $("login").classList.add("hidden"); $("app").classList.remove("hidden");
  clear($("who")).append(h("span", {}, s.display_name), h("button", { class: "ghost", onclick: logout }, "로그아웃"));
  S.isAdmin = !!s.is_admin; $("adminTab").classList.toggle("hidden", !S.isAdmin);
  renderFilters(); loadCases();
}
async function logout() { await api("POST", "/api/center/logout").catch(() => {}); S.csrf = null; showLogin(); }

document.addEventListener("DOMContentLoaded", () => {
  $("loginForm").addEventListener("submit", async (ev) => {
    ev.preventDefault(); $("loginErr").textContent = "";
    try {
      const r = await api("POST", "/api/center/login", { username: $("lu").value, password: $("lp").value });
      S.csrf = r.csrf; $("lp").value = ""; enter(r);
    } catch (e) { $("loginErr").textContent = e.message; }
  });
  document.querySelectorAll(".tab").forEach((b) => b.addEventListener("click", () => {
    document.querySelectorAll(".tab").forEach((x) => x.classList.toggle("active", x === b));
    ["cases", "clients", "import", "admin"].forEach((t) => $("tab-" + t).classList.toggle("hidden", t !== b.dataset.tab));
    if (b.dataset.tab === "clients") loadClients(); if (b.dataset.tab === "cases") loadCases(); if (b.dataset.tab === "admin") loadAdmin();
  }));
  $("impPreview").addEventListener("click", importPreview);
  boot();
});

function renderFilters() {
  const f = clear($("filters"));
  FILTERS.forEach(([k, l]) => f.append(h("button", { class: S.filter === k ? "active" : "", onclick: () => { S.filter = k; renderFilters(); loadCases(); } }, l)));
}
async function loadCases() {
  const list = clear($("caseList"));
  try {
    const d = await api("GET", "/api/center/cases?filter=" + S.filter);
    if (!d.items.length) list.append(h("p", { class: "hint" }, "이 상태의 상담이 없습니다."));
    d.items.forEach((c) => list.append(h("div", { class: "item" + (c.case_id === S.caseId ? " sel" : ""), onclick: () => openCase(c.case_id) },
      h("div", {}, h("span", { class: "badge blue" }, STATUS[c.status] || c.status), h("span", { class: "badge" }, CTYPE[c.ctype] || c.ctype),
        c.weak_signal ? h("span", { class: "badge red" }, "약한 신호") : null),
      h("div", {}, h("b", {}, c.client_name), " · ", c.client_no),
      h("div", { class: "hint" }, c.items.map((i) => i.name + (i.code ? ` (${i.code})` : "")).join(", ")),
      h("div", { class: "hint" }, new Date(c.created_at).toLocaleString("ko-KR"), " · ", EV[c.evidence_state] || c.evidence_state))));
  } catch (e) { list.append(h("p", { class: "err" }, e.message)); }
}

function revokeBlobs() { S.blobs.forEach((u) => URL.revokeObjectURL(u)); S.blobs = []; if (S.timer) clearInterval(S.timer); S.timer = null; }

async function media(caseId, kind, el) {
  try {
    const b = await api("GET", `/api/center/cases/${caseId}/attachments/${kind}`);
    const u = URL.createObjectURL(b); S.blobs.push(u); el.src = u;
  } catch (e) { el.replaceWith(h("p", { class: "err" }, e.message)); }
}

async function openCase(id) {
  S.caseId = id; revokeBlobs();
  const box = clear($("caseDetail"));
  let d;
  try { d = await api("GET", "/api/center/cases/" + id); } catch (e) { box.append(h("p", { class: "err" }, e.message)); return; }
  loadCases();
  box.append(h("h2", {}, `${d.client.name} (${d.client.client_no}) · ${CTYPE[d.ctype] || d.ctype}`),
    h("div", {}, h("span", { class: "badge blue" }, STATUS[d.status] || d.status), h("span", { class: "badge" }, EV[d.evidence_state] || d.evidence_state),
      d.review_confirmed_at ? h("span", { class: "badge" }, "내부 검토 확인됨") : null),
    h("p", { class: "hint" }, "센터 접수 완료 · 기관 미제출. 담당자의 내부 검토와 외부 기관 승인 기록은 별개입니다."));
  if (d.weak_signal) box.append(h("div", { class: "warnbox" }, "⚠ 약한 신호 경고가 있는 자료입니다. 의사를 확실히 확인할 수 없으면 처리를 보류하세요."));
  if (d.evidence_state === "lost" || d.evidence_state === "expired") box.append(h("div", { class: "warnbox" }, "자료가 소실·만료되었습니다. 본인에게 직접 다시 확인한 사실을 기록하기 전에는 처리를 보류합니다."));
  box.append(h("h3", {}, "허락받은 사유"), h("div", { class: "box" }, d.reason || "(사유 없음)"));
  box.append(h("h3", {}, "요청 항목"), h("div", { class: "box" }, d.items.map((i) => h("div", {}, `• ${i.name}`, i.code ? ` — 사업코드 ${i.code} (${i.source === "central" ? "중앙" : i.source === "local" ? "지자체" : i.source})` : ""))));
  if (d.answer) box.append(h("div", { class: "box" }, "방문 답변: ", d.answer));
  if (d.shared_answers.length) box.append(h("h3", {}, "공유 허락된 방문 답변"), h("div", { class: "box" }, d.shared_answers.map((a) => h("div", {}, `${a.question} → ${a.answer}`))));
  d.programs.forEach((p) => box.append(h("details", { open: true }, h("summary", {}, `연결 사업: ${p.name} (${p.code})`),
    h("div", { class: "box" }, h("div", {}, h("b", {}, "지원 대상: "), p.target), h("div", {}, h("b", {}, "신청 방법: "), p.apply_method),
      h("div", {}, h("b", {}, "원문: "), p.link), h("div", { class: "hint" }, "상세 조회 시각: ", p.detail_fetched_at || "확인 필요"),
      p.conditions.length ? h("table", {}, h("tr", {}, h("th", {}, "구분"), h("th", {}, "조건"), h("th", {}, "판정")),
        p.conditions.map((c) => h("tr", {}, h("td", {}, { required: "필수", any_of: "선택 묶음", exclusion: "제외", exception: "예외" }[c.kind]), h("td", {}, c.text),
          h("td", {}, { met: "충족", unmet: "불충족", unknown: "미확인" }[c.verdict])))) : h("div", { class: "hint" }, "확인할 조건: 확인 필요"),
      p.questions.length ? h("ul", {}, p.questions.map((q) => h("li", {}, q))) : null))));
  if (d.ctype === "application") {
    box.append(h("h3", {}, "증빙 (최초 수신 후 30분만 메모리에 암호화 보관)"));
    if (d.attachments.length) {
      const rem = h("span", { class: "badge warn" }, "");
      let left = d.remaining_seconds;
      const tick = () => { rem.textContent = `남은 시간 ${Math.floor(left / 60)}분 ${left % 60}초`; if (left-- <= 0) { clearInterval(S.timer); openCase(id); } };
      tick(); S.timer = setInterval(tick, 1000);
      box.append(h("div", { class: "row" }, rem, h("button", { class: "danger", onclick: async () => { if (confirm("녹음·영상·서명본을 지금 폐기할까요?")) { await api("POST", `/api/center/cases/${id}/attachments/delete`); openCase(id); } } }, "녹음·영상·서명본 삭제")));
      if (d.attachments.some((a) => a.kind === "explanation_audio")) { const a = h("audio", { controls: true, preload: "metadata" }); box.append(h("div", {}, h("b", {}, "설명 녹음"), a)); media(id, "explanation_audio", a); }
      if (d.attachments.some((a) => a.kind === "consent_video")) { const v = h("video", { controls: true, preload: "metadata", playsinline: true }); box.append(h("div", {}, h("b", {}, "동의 발언·서명 연속 영상"), v)); media(id, "consent_video", v); }
      if (d.form) box.append(h("div", { class: "box" }, h("b", {}, "전자 신청 내역"), h("table", {}, Object.entries(d.form).map(([k, v]) => h("tr", {}, h("td", {}, k), h("td", {}, typeof v === "object" ? JSON.stringify(v) : String(v)))))));
      if (d.attachments.some((a) => a.kind === "signature")) { const im = h("img", { class: "sig", alt: "신청서 본인 서명" }); box.append(h("div", {}, h("b", {}, "신청서 본인 서명"), h("br"), im)); media(id, "signature", im); }
    } else box.append(h("p", { class: "hint" }, "보관 중인 첨부가 없습니다(", EV[d.evidence_state] || d.evidence_state, ")."));
    if (d.consents) box.append(h("details", {}, h("summary", {}, "허락·의사·서명 시점과 자료 해시"), h("pre", { class: "box" }, JSON.stringify({ consents: d.consents, recording: d.recording, content_version: d.content_version, hashes: d.hashes }, null, 2))));
  }
  if (d.direct_reconfirm_note) box.append(h("div", { class: "box" }, "본인 직접 재확인 기록: ", d.direct_reconfirm_note));
  if (d.external_note) box.append(h("div", { class: "box" }, "외부 진행 수기 기록: ", d.external_note));
  const note = h("textarea", { placeholder: "메모(재확인 내용·외부 진행 사실 등)" });
  const msg = h("p", {});
  const act = (a) => async () => { msg.className = ""; msg.textContent = ""; try { await api("POST", `/api/center/cases/${id}/review`, { action: a, note: note.value }); openCase(id); } catch (e) { msg.className = "err"; msg.textContent = e.message; } };
  const terminal = ["done", "withdrawn", "cancelled", "rejected"].includes(d.status);
  box.append(h("h3", {}, "처리"), note, h("div", { class: "row" },
    h("button", { class: "primary", disabled: terminal, onclick: act("start_review") }, "검토 시작"),
    h("button", { class: "primary", disabled: terminal, onclick: act("confirm") }, "검토 확인(설명·범위·의사·서명 대조)"),
    h("button", { class: "ghost", disabled: terminal, onclick: act("request_reexplain") }, "재설명 요청"),
    h("button", { class: "ghost", disabled: terminal, onclick: act("hold") }, "보류"),
    h("button", { class: "ghost", disabled: terminal, onclick: act("record_direct_reconfirm") }, "본인 직접 재확인 기록"),
    h("button", { class: "ghost", disabled: terminal, onclick: act("external_progress") }, "외부 신청·승인 진행 수기 기록"),
    h("button", { class: "secondary", disabled: terminal, onclick: act("complete") }, "상담 완료"),
    h("button", { class: "danger", disabled: terminal, onclick: act("reject") }, "반려")), msg);
  if (terminal) box.append(h("p", { class: "hint" }, "완료·철회·반려된 상담은 재확인으로 되살릴 수 없습니다."));
  // AI draft + reply
  const draftBox = h("div", {});
  box.append(h("h3", {}, "✨ 회신 초안 (공유 허락된 사유만 사용)"), h("button", { class: "ghost", onclick: async () => {
    clear(draftBox).append(h("p", { class: "hint" }, "초안 작성 중…"));
    try {
      const r = await api("POST", `/api/center/cases/${id}/ai-draft`);
      clear(draftBox);
      if (r.status !== "ok") { draftBox.append(h("p", { class: "err" }, r.message)); return; }
      draftBox.append(h("div", { class: "box" }, h("b", {}, "담당자 확인 체크리스트"), h("ul", {}, r.checklist.map((c) => h("li", {}, c))),
        h("b", {}, "쉬운 안내문"), h("p", {}, r.easy_notice), h("b", {}, "회신 초안"), h("p", {}, r.reply_draft),
        h("button", { class: "primary", onclick: () => { S.draft = { text: r.reply_draft, caseId: id }; openClient(d.client.id, true); } }, "이 초안으로 회신 편집")));
    } catch (e) { clear(draftBox).append(h("p", { class: "err" }, e.message)); }
  } }, "AI 초안 만들기"), draftBox,
  h("button", { class: "ghost", onclick: () => { S.draft = { text: "", caseId: id }; openClient(d.client.id, true); } }, "직접 회신 쓰기 / 다음 방문 질문 지정"));
  box.append(h("details", {}, h("summary", {}, "처리 기록"), h("table", {}, d.events.map((e) => h("tr", {}, h("td", {}, new Date(e.at).toLocaleString("ko-KR")), h("td", {}, e.action), h("td", {}, e.note || ""))))));
}

async function loadClients() {
  const list = clear($("clientList"));
  const d = await api("GET", "/api/center/clients");
  d.items.forEach((c) => list.append(h("div", { class: "item" + (c.id === S.clientId ? " sel" : ""), onclick: () => openClient(c.id) },
    h("b", {}, c.name), ` · ${c.client_no}`, h("div", { class: "hint" }, `${c.age}세 · ${c.grade} · ${c.region} · 인정 만료 ${c.cert_expiry || "미등록"}`))));
}

async function openClient(id, fromCase) {
  if (fromCase) { document.querySelector('.tab[data-tab="clients"]').click(); }
  S.clientId = id;
  const box = clear($("clientDetail"));
  const d = await api("GET", "/api/center/clients/" + id);
  loadClients();
  const c = d.client;
  box.append(h("h2", {}, `${c.name} (${c.client_no})`), h("p", { class: "hint" }, `${c.age}세 · ${c.grade} · ${c.sido} ${c.sigungu} · 소득 ${c.income_class} · 독거 ${c.lives_alone} · 인정 만료 ${c.cert_expiry || "미등록"}`));
  if ((d.alerts || []).length) box.append(h("div", { class: "row" }, d.alerts.map((a) => h("span", { class: "badge " + (a.level === "danger" ? "red" : a.level === "warn" ? "warn" : "blue") }, a.label))));
  box.append(h("h3", {}, "준비 서류 상태 (요양보호사가 확인한 기록)"), (d.documents || []).length
    ? h("table", {}, h("tr", {}, ["안내", "서류·확인 사항", "상태", "확인 시각"].map((t) => h("th", {}, t))),
      d.documents.map((x) => h("tr", {}, h("td", {}, x.title), h("td", {}, x.doc_name), h("td", {}, x.state_label), h("td", {}, new Date(x.updated_at).toLocaleString("ko-KR")))))
    : h("p", { class: "hint" }, "아직 저장된 서류 상태가 없습니다."));
  // reply editor
  const cur = d.reply;
  const ta = h("textarea", { maxlength: "180" }); ta.value = (S.draft && S.draft.text) || (cur ? cur.text : "");
  const cnt = h("div", { class: "counter" }); const upd = () => cnt.textContent = `${ta.value.length}/180`; ta.addEventListener("input", upd); upd();
  const active = new Set(d.required_questions.filter((q) => q.status === "active").map((q) => q.qtype));
  const checks = Object.entries(d.rq_types).map(([k, t]) => { const cb = h("input", { type: "checkbox", value: k }); cb.checked = active.has(k); return h("label", { class: "row" }, cb, t); });
  const msg = h("p", {});
  const save = (status) => async () => {
    msg.textContent = ""; msg.className = "";
    try {
      const qs = checks.map((l) => l.querySelector("input")).filter((i) => i.checked).map((i) => i.value);
      await api("PUT", `/api/center/clients/${id}/reply`, { base_version: cur ? cur.version : 0, text: ta.value, status, case_id: S.draft && S.draft.caseId, required_questions: qs });
      S.draft = null; msg.className = "ok"; msg.textContent = status === "saved" ? "저장했습니다. 이 어르신의 다음 시작 태그에서 요양보호사가 확인합니다." : "임시저장했습니다(요양보호사에게 보이지 않음).";
      setTimeout(() => openClient(id), 900);
    } catch (e) { msg.className = "err"; msg.textContent = e.status === 409 ? "버전 충돌: 다른 담당자가 먼저 회신을 바꿨습니다. 새로 고친 뒤 다시 작성하세요." : e.message; }
  };
  box.append(h("h3", {}, "회신과 다음 방문 필수 질문"), h("p", { class: "hint" }, cur ? `현재 버전 ${cur.version} (${cur.status === "saved" ? "저장됨" : "임시저장"}) · ${new Date(cur.updated_at).toLocaleString("ko-KR")}` : "아직 회신이 없습니다."),
    ta, cnt, h("div", { class: "box" }, h("b", {}, "다음 방문 ‘오늘 꼭 확인할 일’ (지정·변경·해제)"), checks),
    h("div", { class: "row" }, h("button", { class: "ghost", onclick: save("draft") }, "임시저장"), h("button", { class: "primary", onclick: save("saved") }, "회신 저장")), msg);
  if (d.shared_answers.length) box.append(h("details", {}, h("summary", {}, "공유 허락된 방문 답변"), h("table", {}, d.shared_answers.map((a) => h("tr", {}, h("td", {}, a.date), h("td", {}, a.question), h("td", {}, a.answer + (a.stale ? " (옛 질문의 답)" : "")))))));
  // ledger
  box.append(h("h3", {}, "지원 원장 (센터 기록 · 자동 실수급 조회 아님)"));
  const tbl = h("table", {}, h("tr", {}, h("th", {}, "사업"), h("th", {}, "상태"), h("th", {}, "요일"), h("th", {}, "종료일"), h("th", {}, "")));
  d.ledger.forEach((lg) => {
    const sel = h("select", {}, h("option", { value: lg.status }, d.ledger_labels[lg.status] || lg.status), (d.ledger_flow[lg.status] || []).filter((s) => s !== lg.status).map((s) => h("option", { value: s }, "→ " + d.ledger_labels[s])));
    const dayBoxes = DAYS.map(([k, l]) => { const cb = h("input", { type: "checkbox", value: k }); cb.checked = (lg.days || []).includes(k); return h("label", { class: "row" }, cb, l); });
    const end = h("input", { type: "date", value: lg.end_date || "" });
    const rs = lg.category === "renew" ? h("select", {}, ["not_started", "in_progress", "done"].map((s) => { const o = h("option", { value: s }, { not_started: "아직 신청 전", in_progress: "갱신 진행 중", done: "갱신 완료" }[s]); if (lg.renew_status === s) o.selected = true; return o; })) : null;
    const m = h("span", {});
    tbl.append(h("tr", {}, h("td", {}, lg.program_name, lg.program_code ? h("div", { class: "hint" }, lg.program_code) : null, lg.note ? h("div", { class: "hint" }, lg.note) : null),
      h("td", {}, sel, rs), h("td", {}, h("div", { class: "row" }, dayBoxes)), h("td", {}, end),
      h("td", {}, h("button", { class: "ghost", onclick: async () => {
        try {
          const b = { status: sel.value, days: dayBoxes.map((l) => l.querySelector("input")).filter((i) => i.checked).map((i) => i.value), end_date: end.value || null };
          if (rs) b.renew_status = rs.value;
          await api("PATCH", "/api/center/ledger/" + lg.id, b); openClient(id);
        } catch (e) { m.className = "err"; m.textContent = e.message; }
      } }, "반영"), m)));
  });
  box.append(tbl, h("p", { class: "hint" }, "요일은 담당자가 실제 제공을 확인한 뒤 입력합니다. 요일이 바뀌면 다음 비교에서 식사 공백을 다시 계산합니다."));
  const nn = h("input", { placeholder: "사업명" }), nc = h("input", { placeholder: "사업코드(있으면)" });
  const ncat = h("select", {}, [["", "분류"], ["meal", "식사"], ["fall", "낙상·손잡이"], ["walk", "이동"], ["home", "주거·난방"], ["cost", "생활비"], ["medical", "의료"], ["mood", "정서"], ["care", "돌봄"], ["renew", "인정 갱신"], ["dementia_treatment", "치매치료비"]].map(([v, l]) => h("option", { value: v }, l)));
  const am = h("span", {});
  box.append(h("details", {}, h("summary", {}, "직접 등록"), nn, nc, ncat, h("button", { class: "primary", onclick: async () => {
    try { await api("POST", `/api/center/clients/${id}/ledger`, { program_name: nn.value, program_code: nc.value, category: ncat.value || null, status: "candidate" }); openClient(id); }
    catch (e) { am.className = "err"; am.textContent = e.message; }
  } }, "검토 후보로 등록"), am));
}

async function importPreview() {
  const f = $("impFile").files[0]; const out = clear($("impResult"));
  if (!f) { out.append(h("p", { class: "err" }, "파일을 고르세요.")); return; }
  const buf = await f.arrayBuffer();
  try {
    const q = new URLSearchParams({ filename: f.name, header_row: $("impHeader").value, encoding: $("impEnc").value });
    if (S.imp && S.imp.sheetSel) q.set("sheet", S.imp.sheetSel);
    const d = await api("POST", "/api/center/ledger/import/preview?" + q.toString(), undefined, buf);
    S.imp = { ...d, sheetSel: d.sheet };
    const sheetSel = h("select", { onchange: (e) => { S.imp.sheetSel = e.target.value; importPreview(); } }, d.sheets.map((s) => { const o = h("option", { value: s }, s); if (s === d.sheet) o.selected = true; return o; }));
    const fields = [["client_no", "대상자 번호*"], ["program_name", "사업명*"], ["program_code", "사업코드"], ["source", "출처"], ["status", "상태"], ["days", "요일"], ["start_date", "시작일"], ["end_date", "종료일"], ["category", "분류"]];
    const maps = {};
    const mapRow = h("div", { class: "row" }, fields.map(([k, l]) => { const s = h("select", {}, h("option", { value: "" }, "(없음)"), d.headers.map((hd, i) => { const o = h("option", { value: String(i) }, hd || `열${i + 1}`); if (d.mapping_suggest[k] === i) o.selected = true; return o; })); maps[k] = s; return h("label", {}, l, s); }));
    const rowsTbl = h("table", {});
    const checks = [];
    d.rows.slice(0, 200).forEach((r, i) => { const cb = h("input", { type: "checkbox" }); checks.push(cb); rowsTbl.append(h("tr", {}, h("td", {}, cb), r.map((c) => h("td", {}, c)))); });
    const m = h("p", {});
    out.append(h("p", { class: "hint" }, d.note, ` · 총 ${d.row_count}행`), h("label", {}, "시트 ", sheetSel), mapRow,
      h("p", { class: "hint" }, "가져올 행마다 대상자 번호와 사업을 직접 확인하고 체크하세요(이름으로는 연결하지 않습니다)."), rowsTbl,
      h("button", { class: "primary", onclick: async () => {
        const col = (k) => maps[k].value === "" ? null : Number(maps[k].value);
        const rows = d.rows.slice(0, 200).map((r, i) => { const o = { confirmed: checks[i].checked }; fields.forEach(([k]) => { const c = col(k); o[k] = c == null ? null : r[c]; }); return o; }).filter((o) => o.confirmed);
        try { const res = await api("POST", "/api/center/ledger/import/commit", { rows }); m.className = "ok"; m.textContent = `추가 ${res.added}건 · 건너뜀 ${res.skipped.length}건 · 오류 ${res.errors.length}건. ${res.note}`; if (res.errors.length) m.textContent += " " + res.errors.map((e) => e.reason).join(" / "); }
        catch (e) { m.className = "err"; m.textContent = e.message; }
      } }, "확인한 행 가져오기"), m);
  } catch (e) { out.append(h("p", { class: "err" }, e.message)); }
}

// ---------------- 시스템 설정 (관리자 전용; 키 값은 서버가 절대 돌려주지 않음) ----------------
const PROV = { openai: "OpenAI", openrouter: "OpenRouter" };
const KEYNAME = { openai: "OpenAI API 키", openrouter: "OpenRouter API 키", public_data: "공공데이터포털 인증키" };
const STATE = { ok: ["정상", "ok"], error: ["오류", "red"], no_key: ["키 없음", "warn"], disabled: ["꺼짐", "warn"], unknown: ["확인 전", ""] };
const SRC = { admin: "관리자 화면에서 등록", env: ".env 설정값 사용 중", none: "등록 안 됨" };
const fmt = (t) => (t ? String(t).replace("T", " ").slice(0, 19) : "—");
const stBadge = (k) => { const [l, c] = STATE[k] || [k, ""]; return h("span", { class: "badge " + c }, l); };
const note = (el, ok, text) => { el.className = ok ? "ok" : "err"; el.textContent = text; };

async function loadAdmin() {
  const root = clear($("adminRoot"));
  try { renderAdmin(await api("GET", "/api/admin/settings")); }
  catch (e) { root.append(h("p", { class: "err" }, e.message)); }
}

function keyRow(name, k, onChange) {
  const inp = h("input", { type: "password", autocomplete: "off", placeholder: k.registered ? "새 키로 바꾸려면 입력" : "키 입력", spellcheck: "false" });
  const msg = h("p", { class: "hint" });
  return h("div", { class: "box" },
    h("div", {}, h("b", {}, KEYNAME[name]), " ", k.registered ? h("span", { class: "badge ok" }, "등록됨") : h("span", { class: "badge warn" }, "미등록")),
    h("div", { class: "hint" }, SRC[k.source], k.masked ? " · " + k.masked : "", k.updated_at ? " · 변경 " + fmt(k.updated_at) : ""),
    h("div", { class: "row" }, inp,
      h("button", { class: "primary", onclick: async () => {
        if (!inp.value.trim()) return note(msg, false, "키를 입력하세요.");
        try { await api("PUT", "/api/admin/keys/" + name, { value: inp.value.trim() }); inp.value = ""; note(msg, true, "암호화해 저장했습니다."); onChange(); }
        catch (e) { note(msg, false, e.message); } } }, k.registered ? "변경" : "등록"),
      k.source === "admin" ? h("button", { class: "danger", onclick: async () => {
        if (!confirm(KEYNAME[name] + "를 삭제할까요?")) return;
        try { await api("DELETE", "/api/admin/keys/" + name); onChange(); } catch (e) { note(msg, false, e.message); } } }, "삭제") : null),
    msg);
}

function renderAdmin(d) {
  const st = d.settings, s = d.status, root = clear($("adminRoot"));
  const reload = () => loadAdmin();
  let prov = st.ai_provider;
  // ---- AI 설정
  const segBtns = Object.keys(PROV).map((p) => h("button", { class: p === prov ? "active" : "", onclick: () => { prov = p; segBtns.forEach((b, i) => b.classList.toggle("active", Object.keys(PROV)[i] === p)); showModels(); } }, PROV[p]));
  const modelBox = h("div");
  const mi = {};
  for (const f of Object.keys(st.models)) mi[f] = h("input", { value: st.models[f], spellcheck: "false" });
  const showModels = () => {
    clear(modelBox).append(
      h("label", {}, "메모 분석·회신 초안 모델", mi[prov + "_memo_model"]),
      h("label", {}, "복지사업 추천·조건 검증 모델", mi[prov + "_recommend_model"]),
      h("p", { class: "hint" }, "모델명은 그대로 사용합니다. 쓸 수 없는 모델이면 다른 모델로 바꾸지 않고 ‘모델 사용 불가’로 알려 드립니다. 연결 테스트로 확인하세요."));
  };
  showModels();
  const enabled = h("input", { type: "checkbox", class: "auto" }); enabled.checked = st.ai_enabled;
  const aiMsg = h("p");
  const testOut = h("div");
  const runTest = async (billed) => {
    if (billed && !confirm("실제 생성 요청 1회를 보냅니다. 소량의 토큰 요금이 청구됩니다. 계속할까요?")) return;
    clear(testOut).append(h("p", { class: "hint" }, "확인 중…"));
    try {
      const r = await api("POST", "/api/admin/test/ai", { provider: prov, billed });
      clear(testOut).append(h("p", { class: r.ok ? "ok" : "err" }, `${PROV[r.provider]} ${r.ok ? "연결 정상" : "연결 실패"}${r.message ? " · " + r.message : ""}`),
        h("p", { class: "hint" }, (r.billed ? "💳 과금됨: " : "무과금: ") + r.billing_note),
        ...(r.checks || []).map((c) => h("div", { class: "hint" }, `${c.ok ? "✔" : "✖"} ${c.role} · ${c.model}${c.message ? " — " + c.message : ""}`)));
    } catch (e) { clear(testOut).append(h("p", { class: "err" }, e.message)); }
  };
  const aiLast = s.ai.last;
  const aiCard = h("section", { class: "card admin-card" },
    h("h2", {}, "AI 설정", stBadge(s.ai.state)),
    h("div", { class: "row" }, h("span", {}, "AI 공급자"), h("div", { class: "seg" }, ...segBtns)),
    h("p", { class: "hint" }, "현재 사용 중: ", PROV[st.ai_provider], " · ", st.active.memo_model, " / ", st.active.recommend_model),
    modelBox,
    h("label", { class: "row" }, enabled, "AI 기능 사용 (끄면 로컬 규칙만 사용)"),
    h("div", { class: "row" },
      h("button", { class: "primary", onclick: async () => {
        const body = { ai_provider: prov, ai_enabled: enabled.checked };
        for (const f of Object.keys(mi)) body[f] = mi[f].value.trim();
        try { renderAdmin(await api("PUT", "/api/admin/settings", body)); } catch (e) { note(aiMsg, false, e.message); }
      } }, "AI 설정 저장"),
      h("button", { class: "ghost", onclick: () => runTest(false) }, "연결 테스트 (무과금)"),
      h("button", { class: "ghost", onclick: () => runTest(true) }, "실제 응답 테스트 (소액 과금)")),
    h("p", { class: "hint" }, "테스트는 위에서 고른 공급자의 ‘저장된’ 키와 모델로 합니다. 모델을 바꿨다면 먼저 저장하세요."),
    aiMsg, testOut,
    keyRow("openai", st.keys.openai, reload), keyRow("openrouter", st.keys.openrouter, reload),
    h("dl", { class: "kv" }, h("dt", {}, "최근 성공"), h("dd", {}, fmt(s.ai.last_ok_at)),
      h("dt", {}, "최근 호출"), h("dd", {}, aiLast ? `${fmt(aiLast.at)} · ${aiLast.ok ? "성공" : "실패"} · ${aiLast.purpose}${aiLast.code ? " · " + aiLast.code : ""}${aiLast.message ? " — " + aiLast.message : ""}` : "—")));
  // ---- 공공데이터 설정
  const pdOut = h("div");
  const limit = h("input", { type: "number", min: "1", class: "small", value: String(st.public_daily_limit) });
  const pdTest = async (src) => {
    clear(pdOut).append(h("p", { class: "hint" }, "확인 중…"));
    try { const r = await api("POST", "/api/admin/test/public/" + src);
      clear(pdOut).append(h("p", { class: r.ok ? "ok" : "err" }, `${src === "central" ? "중앙부처" : "지자체"} ${r.ok ? "연결 정상" : "연결 실패"} · ${r.message}`), h("p", { class: "hint" }, r.billing_note + " 호출 수·상태는 ‘새로 고침’으로 갱신됩니다."));
    } catch (e) { clear(pdOut).append(h("p", { class: "err" }, e.message)); }
  };
  const pdRow = (src, label) => {
    const p = s.public_data[src], ls = p.last_success, last = p.last;
    const hintQ = last && !last.ok && last.code === "quota" ? "호출 한도를 넘었습니다. 내일(KST 0시) 다시 조회되며, 그 사이에는 캐시된 자료만 씁니다." :
      last && !last.ok && last.code === "auth_error" ? "인증키 오류입니다. 공공데이터포털에서 해당 API 활용신청 승인 여부와 키를 확인하세요." : "";
    return h("div", { class: "box" }, h("div", {}, h("b", {}, label), " ", stBadge(p.state)),
      h("dl", { class: "kv" },
        h("dt", {}, "오늘 호출"), h("dd", {}, `${p.today_requests} / ${p.daily_limit}회`),
        h("dt", {}, "마지막 정상 조회"), h("dd", {}, ls ? `${fmt(ls.at)} · ${ls.count}개 사업${ls.sido ? " · " + ls.sido : ""}` : "—"),
        h("dt", {}, "최근 결과"), h("dd", {}, last ? `${fmt(last.at)} · ${last.ok ? "성공" : (last.code || "실패")}${last.message ? " — " + last.message : ""}` : "—")),
      hintQ ? h("div", { class: "warnbox" }, hintQ) : null,
      h("button", { class: "ghost", onclick: () => pdTest(src) }, label + " 연결 테스트"));
  };
  const cache = s.cache;
  const pdCard = h("section", { class: "card admin-card" },
    h("h2", {}, "공공데이터 설정"),
    keyRow("public_data", st.keys.public_data, reload),
    pdRow("central", "중앙부처 복지서비스"), pdRow("local", "지자체 복지서비스"),
    pdOut,
    h("h3", {}, "캐시"), h("p", { class: "hint" }, cache.policy),
    cache.lists.length ? h("table", {}, h("tr", {}, h("th", {}, "구분"), h("th", {}, "지역"), h("th", {}, "조회 시각"), h("th", {}, "사업 수"), h("th", {}, "상태")),
      ...cache.lists.map((c) => h("tr", {}, h("td", {}, c.source === "central" ? "중앙" : "지자체"), h("td", {}, c.sido || "전국"), h("td", {}, fmt(c.fetched_at)),
        h("td", {}, String(c.programs)), h("td", {}, c.valid ? "오늘 유효" : "지난 자료(다음 조회 때 갱신)")))) : h("p", { class: "hint" }, "캐시된 목록이 없습니다."),
    h("p", { class: "hint" }, `오늘 캐시된 상세 자료 ${cache.details_today}건`),
    h("div", { class: "row" },
      h("button", { class: "secondary", onclick: async (ev) => {
        if (!confirm("모든 목록을 지금 다시 조회합니다(전체 페이지, 일일 호출 수에 포함). 실패하면 기존 캐시를 그대로 둡니다. 계속할까요?")) return;
        ev.target.disabled = true;
        try { const r = await api("POST", "/api/admin/public/refresh"); renderAdmin({ settings: st, status: r.status });
          alert(r.results.length ? r.results.map((x) => `${x.source === "central" ? "중앙" : "지자체 " + x.sido}: ${x.status} ${x.programs}개${x.kept_previous ? " (기존 캐시 유지)" : ""}`).join("\n") : (r.message || "갱신할 항목이 없습니다."));
        } catch (e) { alert(e.message); ev.target.disabled = false; } } }, "캐시 갱신"),
      h("label", { class: "row" }, "API별 일일 호출 한도", limit,
        h("button", { class: "ghost", onclick: async () => { try { renderAdmin(await api("PUT", "/api/admin/settings", { public_daily_limit: parseInt(limit.value, 10) })); } catch (e) { alert(e.message); } } }, "저장"))));
  // ---- 서버 상태
  const statusCard = h("section", { class: "card admin-card" },
    h("h2", {}, "서버 상태", h("button", { class: "ghost", onclick: reload }, "새로 고침")),
    h("dl", { class: "kv" },
      h("dt", {}, "서버"), h("dd", {}, s.server.ok ? stBadge("ok") : stBadge("error"), " ", fmt(s.server.now_kst), " · ", s.server.mode === "live" ? "실제 연동 모드" : "로컬 시연 모드"),
      h("dt", {}, "AI 연결"), h("dd", {}, stBadge(s.ai.state), " ", s.ai.provider_label),
      h("dt", {}, "공공데이터 연결"), h("dd", {}, "중앙 ", stBadge(s.public_data.central.state), " 지자체 ", stBadge(s.public_data.local.state))),
    h("h3", {}, "공급자별 사용량 (서버가 실제로 보낸 요청 기준)"),
    s.usage.length ? h("table", {}, h("tr", {}, ...["공급자", "오늘", "전체", "성공", "과금 요청", "입력 토큰", "출력 토큰", "비용"].map((t) => h("th", {}, t))),
      ...s.usage.map((u) => h("tr", {}, h("td", {}, PROV[u.provider] || ({ public_central: "공공(중앙)", public_local: "공공(지자체)" })[u.provider] || u.provider),
        h("td", {}, String(u.today_requests)), h("td", {}, String(u.total_requests)), h("td", {}, String(u.ok_requests)), h("td", {}, String(u.billed_requests)),
        h("td", {}, String(u.input_tokens)), h("td", {}, String(u.output_tokens)),
        h("td", {}, u.cost_reported != null ? `$${u.cost_reported.toFixed(4)} (실제)` : u.cost_estimated != null ? `≈$${u.cost_estimated.toFixed(4)} (추정)` : (u.provider.startsWith("public") ? "무료" : "확인 불가"))))) : h("p", { class: "hint" }, "아직 외부 요청이 없습니다."),
    h("p", { class: "hint" }, s.cost_note),
    h("h3", {}, "최근 오류"),
    s.recent_errors.length ? h("table", {}, h("tr", {}, ...["시각", "대상", "용도", "코드", "내용"].map((t) => h("th", {}, t))),
      ...s.recent_errors.map((e) => h("tr", {}, h("td", {}, fmt(e.at)), h("td", {}, e.provider), h("td", {}, e.purpose), h("td", {}, (e.code || "") + (e.http_status ? ` (${e.http_status})` : "")), h("td", {}, e.message || "")))) : h("p", { class: "hint" }, "최근 오류가 없습니다."));
  const tagCard = h("section", { class: "card admin-card" });
  root.append(h("div", { class: "grid2" }, aiCard, pdCard), h("div", { class: "gap16" }), tagCard, h("div", { class: "gap16" }), statusCard);
  loadTags(tagCard);
}

// ---------------- 실물 NFC 태그 배정 (시연용 · 관리자만 변경) ----------------
async function loadTags(card, saved) {
  let t, c;
  try { [t, c] = await Promise.all([api("GET", "/api/center/tags"), api("GET", "/api/center/clients")]); }
  catch (e) { clear(card).append(h("h2", {}, "NFC 태그 배정"), h("p", { class: "err" }, e.message)); return; }
  const msg = h("p", {});
  if (saved) note(msg, true, saved);
  const clientSelect = (cur) => h("select", {}, cur ? null : h("option", { value: "" }, "어르신 선택"), c.items.map((x) => { const o = h("option", { value: x.id }, `${x.name} (${x.client_no})`); if (x.id === cur) o.selected = true; return o; }));
  const assign = async (uid, clientId, force) => {
    msg.textContent = "";
    try { await api("PUT", "/api/center/tags/" + encodeURIComponent(uid), { client_id: clientId, force }); loadTags(card, "태그 배정을 저장했습니다."); }
    catch (e) {
      // only an already-assigned tag can be moved, and only after an explicit confirmation
      if (!force && e.data && e.data.error === "tag_taken" && confirm(e.message + "\n배정을 바꿀까요?")) return assign(uid, clientId, true);
      note(msg, false, e.message);
    }
  };
  const rows = t.items.map((x) => {
    const sel = clientSelect(x.client_id);
    return h("tr", {}, h("td", {}, x.uid_display), h("td", {}, sel), h("td", {},
      h("button", { class: "ghost", onclick: () => { if (sel.value !== x.client_id && confirm(`${x.uid_display} 태그의 배정을 바꿀까요?`)) assign(x.uid, sel.value, true); } }, "배정 변경"),
      h("button", { class: "danger", onclick: async () => {
        if (!confirm(`${x.uid_display} 태그 등록을 해제할까요?`)) return;
        try { await api("DELETE", "/api/center/tags/" + encodeURIComponent(x.uid)); loadTags(card, "태그 등록을 해제했습니다."); } catch (e) { note(msg, false, e.message); }
      } }, "해제")));
  });
  const uidInput = h("input", { placeholder: "태그 번호 (예: 25:5A:D7:00)", spellcheck: "false" });
  const newSel = clientSelect("");
  clear(card).append(h("h2", {}, "NFC 태그 배정"), h("p", { class: "hint" }, t.note),
    rows.length ? h("table", {}, h("tr", {}, ["태그 번호", "어르신", ""].map((x) => h("th", {}, x))), rows) : h("p", { class: "hint" }, "등록된 실물 태그가 없습니다."),
    h("div", { class: "row" }, uidInput, newSel, h("button", { class: "primary", onclick: () => { if (!uidInput.value.trim() || !newSel.value) return note(msg, false, "태그 번호와 어르신을 모두 고르세요."); assign(uidInput.value.trim(), newSel.value, false); } }, "태그 등록")),
    msg);
}
