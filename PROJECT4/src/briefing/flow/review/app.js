// 기사 내용은 textContent로만 넣어 HTML로 해석되지 않는다. 토큰은 헤더로만 보내고 저장하지 않는다.
"use strict";
const $ = id => document.getElementById(id);
const panel = name => document.querySelector(`[data-panel="${name}"]`);

const SECTIONS = [["MACRO", "주요 경제뉴스"], ["REALESTATE", "부동산"], ["DEAL", "금융권 단건"],
                  ["LISTED", "상장사"], ["UNLISTED", "비상장사"]];
const STATUS = {
  RECEIVED: ["수집 중", ""], VALIDATED: ["검증됨", ""], PLANNED: ["계획됨", ""],
  WAITING_APPROVAL: ["승인 대기", "warn"], EXECUTING: ["게시 중", ""], SUCCEEDED: ["게시 완료", "good"],
  REJECTED: ["거절함", ""], FAILED: ["실패", "bad"], COMPENSATING: ["되돌리는 중", "warn"],
  COMPENSATED: ["되돌림 완료", "warn"], MANUAL_REQUIRED: ["사람 확인 필요", "bad"],
};
const STEPS = ["수집·분류", "승인", "게시", "결과 확인"];
let run = null, section = "ALL", busy = false;

// ---------- 화면 만들기 도우미 ----------
function el(parent, tag, text, cls) {
  const node = document.createElement(tag);
  if (text !== undefined && text !== null) node.textContent = text;
  if (cls) node.className = cls;
  parent.appendChild(node);
  return node;
}
function badge(parent, status) {
  const [label, tone] = STATUS[status] || [status, ""];
  return el(parent, "span", label, "badge " + tone);
}
function links(parent, urls) {
  const box = el(parent, "div", null, "links");
  (urls || []).forEach((url, i) => {
    let host = "";
    try { const u = new URL(url); if (u.protocol === "http:" || u.protocol === "https:") host = u.hostname; }
    catch (error) { /* 주소가 아니면 글자로만 보여 준다 */ }
    if (!host) { el(box, "span", url); return; }
    const a = el(box, "a", `[${i + 1}] ${host.replace(/^www\./, "")}`);
    a.href = url; a.title = url; a.target = "_blank"; a.rel = "noopener noreferrer";
  });
}
function notice(text, tone) {
  $("notice").textContent = text || "";
  $("notice").className = "notice " + (tone || "");
  $("notice").hidden = !text;
}

// ---------- 서버 호출 ----------
async function api(path, body) {
  const options = {headers: {"X-Approver-Token": $("token").value}};
  if (body) {
    options.method = "POST";
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  let res, data;
  try { res = await fetch(path, options); data = await res.json(); }
  catch (error) { throw new Error("요청 결과를 확인하지 못했습니다. 다시 누르기 전에 목록에서 상태를 확인하세요."); }
  if (!res.ok) throw new Error(`${res.status} · ${typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail)}`);
  return data;
}

/** 버튼 중복 실행을 막고, 오래 걸리는 작업은 지난 시간을 보여 준다. */
async function work(message, job) {
  if (busy) return;
  busy = true; lock();
  const started = Date.now();
  const tick = () => notice(`${message} (${Math.round((Date.now() - started) / 1000)}초)`);
  tick();
  const timer = setInterval(tick, 1000);
  try { await job(); notice(""); }
  catch (error) { notice(error.message, "bad"); }
  finally { clearInterval(timer); busy = false; lock(); }
}
function lock() {
  ["start", "approve", "reject"].forEach(id => { $(id).disabled = busy || !$("token").value; });
}

async function loadRuns() {
  const rows = await api("/v1/runs");
  const list = $("runs");
  list.replaceChildren();
  rows.forEach(row => {
    const button = el(el(list, "li"), "button", null, run && run.run_id === row.run_id ? "on" : "");
    button.type = "button"; button.dataset.id = row.run_id;
    badge(button, row.status);
    el(button, "div", row.event_key.replace("briefing:", ""));
    el(button, "div", row.created_at.slice(11, 16) + " 생성", "muted");
    button.onclick = () => work("불러오는 중", () => open(row.run_id));
  });
  if (!rows.length) el(list, "li", "아직 실행이 없습니다.", "muted");
  return rows;
}
async function open(runId) {
  show(await api("/v1/runs/" + encodeURIComponent(runId)));
  document.querySelectorAll("#runs button").forEach(b => b.classList.toggle("on", b.dataset.id === runId));
}

// ---------- 그리기 ----------
function show(data) {
  run = data; section = "ALL"; $("search").value = ""; $("single").checked = false;
  const briefing = run.briefing || {};
  $("detail").hidden = false;
  $("title").textContent = `${briefing.date || run.event_key.replace("briefing:", "")} 브리핑`;
  $("meta").textContent = `${run.run_id} · ${run.event_key}`;
  const [label, tone] = STATUS[run.status] || [run.status, ""];
  $("status").textContent = label;
  $("status").className = "badge " + tone;
  drawSteps(); drawAlerts(); drawStats(briefing); drawChips(briefing); drawArticles();
  drawInsight(briefing.insight); drawMarket(briefing); drawPublish();
  $("raw").textContent = JSON.stringify(run, null, 2);
  $("decision").hidden = run.status !== "WAITING_APPROVAL";
  $("comment").value = "";
}

function drawSteps() {
  const at = {RECEIVED: 0, VALIDATED: 0, PLANNED: 0, WAITING_APPROVAL: 1, REJECTED: 1,
              EXECUTING: 2, COMPENSATING: 2, COMPENSATED: 2, SUCCEEDED: 4}[run.status];
  const failedAt = run.status === "FAILED" ? (run.approval ? 2 : 0)
    : run.status === "MANUAL_REQUIRED" ? 2 : ["REJECTED", "COMPENSATED"].includes(run.status) ? at : -1;
  const now = failedAt >= 0 ? failedAt : at;
  $("steps").replaceChildren();
  STEPS.forEach((name, i) => el($("steps"), "li", name,
    i < now ? "done" : i === now ? (failedAt >= 0 ? "fail" : "now") : ""));
}

function drawAlerts() {
  const box = $("alerts");
  box.replaceChildren();
  const add = (title, lines, tone) => {
    if (!lines || !lines.length) return;
    const alert = el(box, "div", null, "alert " + (tone || ""));
    el(alert, "b", title);
    const list = el(alert, "ul");
    lines.forEach(line => el(list, "li", typeof line === "string" ? line : JSON.stringify(line)));
  };
  if (run.manual) {
    add("사람이 직접 확인해야 합니다", [run.manual.reason, ...(run.manual.leftovers || []).map(
      item => item.guide || JSON.stringify(item))].filter(Boolean), "bad");
  }
  add("오류", run.errors, "bad");
  if (run.status === "WAITING_APPROVAL") add("승인 전에 확인하세요", run.risks);
  add("수집·생성 중 실패한 곳", (run.briefing || {}).source_errors);
}

function drawStats(briefing) {
  const items = briefing.items || [];
  const box = $("stats");
  box.replaceChildren();
  const stat = (value, label) => { const s = el(box, "div", null, "stat"); el(s, "b", value); el(s, "span", label); };
  stat(items.length, "게시할 기사");
  SECTIONS.forEach(([key, name]) => stat(items.filter(i => i.category === key).length, name));
  stat(briefing.collected || 0, "수집한 기사");
}

function drawChips(briefing) {
  const items = briefing.items || [];
  const box = $("chips");
  box.replaceChildren();
  [["ALL", "전체"], ...SECTIONS].forEach(([key, name]) => {
    const count = key === "ALL" ? items.length : items.filter(i => i.category === key).length;
    const chip = el(box, "button", `${name} ${count}`, key === section ? "on" : "");
    chip.type = "button";
    chip.onclick = () => { section = key; drawChips(briefing); drawArticles(); };
  });
}

function drawArticles() {
  const box = $("articles");
  box.replaceChildren();
  const word = $("search").value.trim().toLowerCase();
  const items = ((run.briefing || {}).items || []).filter(item =>
    (section === "ALL" || item.category === section)
    && (!word || (item.headline + " " + item.summary).toLowerCase().includes(word))
    && (!$("single").checked || item.sources.length === 1));
  if (!items.length) { el(box, "p", "보여 줄 기사가 없습니다.", "muted"); return; }
  SECTIONS.forEach(([key, name]) => {
    const group = items.filter(item => item.category === key);
    if (!group.length) return;
    el(box, "h3", `${name} (${group.length})`);
    group.forEach(item => {
      const card = el(box, "article", null, "card");
      const tags = el(card, "div", null, "tags");
      if (item.sector) el(tags, "span", item.sector, "badge");
      const [proof, tone] = {OFFICIAL: ["공식 발표", "good"], MULTI: ["복수 매체", "good"],
                             SINGLE: ["단일 매체", "warn"]}[item.evidence] || [item.evidence, ""];
      el(tags, "span", proof, "badge " + tone);
      (item.watch_hits || []).forEach(hit => el(tags, "span", "#" + hit, "badge"));
      el(card, "h4", item.headline);
      el(card, "p", item.summary);
      links(card, item.sources);
      if (item.reason || item.market_note) {
        const more = el(card, "details");
        el(more, "summary", `선별 근거 · 점수 ${item.score}`);
        if (item.reason) el(more, "p", "채택 이유: " + item.reason);
        if (item.market_note) el(more, "p", "시장 영향(교육용): " + item.market_note);
      }
    });
  });
}

function drawInsight(insight) {
  const box = panel("insight");
  box.replaceChildren();
  if (!insight) { el(box, "p", "이 실행에는 인사이트가 없습니다.", "muted"); return; }
  const claims = (title, list) => {
    if (!list || !list.length) return;
    el(box, "h3", title);
    list.forEach(claim => {
      const card = el(box, "div", null, "card");
      el(card, "span", "확신도 " + claim.confidence, "badge");
      el(card, "p", claim.text);
      links(card, claim.sources);
    });
  };
  claims("오늘의 핵심 테제", [insight.thesis]);
  claims("돈의 흐름", insight.money_flow);
  if ((insight.sectors || []).length) el(box, "h3", "섹터별 관점");
  (insight.sectors || []).forEach(view => {
    const card = el(box, "div", null, "card");
    el(card, "h4", `${view.sector} · 확신도 ${view.confidence}`);
    el(card, "p", "늘려 볼 재료: " + view.for_more);
    el(card, "p", "반대 근거: " + view.for_less);
    el(card, "p", "그래서 뭐가 달라지나: " + view.so_what);
    links(card, view.sources);
  });
  claims("비상장 시그널", insight.unlisted);
  claims("리스크와 반전 조건", insight.risks);
  claims("오늘 확인할 것", insight.checklist);
  el(box, "p", "교육용 시나리오이며 투자 권유가 아닙니다.", "muted");
}

function drawMarket(briefing) {
  const box = panel("market");
  box.replaceChildren();
  el(box, "h3", "시장 수치");
  (briefing.market || []).forEach(line => el(box, "div", line, "card"));
  if (!(briefing.market || []).length) el(box, "p", "수치가 없습니다.", "muted");
  el(box, "h3", "앞으로의 일정");
  (briefing.events || []).forEach(event => {
    const card = el(box, "div", null, "card");
    el(card, "b", `${event.date}  ${event.title}`);
    links(card, event.sources);
  });
  if (!(briefing.events || []).length) el(box, "p", "일정이 없습니다.", "muted");
  el(box, "h3", "제외한 기사");
  const table = el(box, "table");
  Object.entries(briefing.dropped || {}).sort((a, b) => b[1] - a[1]).forEach(([reason, count]) => {
    const row = el(table, "tr"); el(row, "td", reason); el(row, "td", count);
  });
}

function drawPublish() {
  const box = panel("publish");
  box.replaceChildren();
  el(box, "h3", "승인하면 쓰는 곳 (위에서부터 순서대로)");
  (run.plan || []).forEach((step, i) => {
    const card = el(box, "div", null, "card");
    const done = (run.completed || []).includes(step.tool);
    el(card, "b", `${i + 1}. ${step.tool}  `);
    if (done) el(card, "span", "완료", "badge good");
    el(card, "p", `${step.target}: ${step.action}`);
    const ref = (run.refs || {})[step.tool];
    if (ref && ref.url) links(card, [ref.url]);
  });
  if (run.approval) {
    el(box, "h3", "결정 기록");
    el(box, "div", `${run.approval.action} · ${run.approval.approver_id}`
      + (run.approval.comment ? ` · ${run.approval.comment}` : ""), "card");
  }
  if ((run.compensation || []).length) {
    el(box, "h3", "되돌리기 결과");
    el(box, "pre", JSON.stringify(run.compensation, null, 2));
  }
}

// ---------- 동작 ----------
async function decide(action) {
  const question = action === "APPROVE"
    ? `${(run.briefing.items || []).length}건을 Sheets, Notion, Slack에 게시합니다. 승인할까요?\n(Slack 글은 지워도 이미 읽은 사람에게는 되돌릴 수 없습니다)`
    : "이 브리핑을 거절합니다. 외부에는 아무것도 쓰지 않습니다. 거절할까요?";
  if (!window.confirm(question)) return;
  await work(action === "APPROVE" ? "게시하는 중" : "거절하는 중", async () => {
    const id = run.run_id;
    try {
      show(await api(`/v1/runs/${encodeURIComponent(id)}/approval`, {action, comment: $("comment").value}));
    } finally { await loadRuns(); }
  });
}

$("auth").onsubmit = event => {
  event.preventDefault();
  work("연결하는 중", async () => {
    const rows = await loadRuns();
    const next = rows.find(row => row.status === "WAITING_APPROVAL") || rows[0];
    if (next) await open(next.run_id);
  });
};
$("start").onclick = () => work("기사를 모으고 분석하는 중입니다. 3~4분 걸립니다", async () => {
  show(await api("/v1/runs", {}));
  await loadRuns();
});
$("approve").onclick = () => decide("APPROVE");
$("reject").onclick = () => decide("REJECT");
$("search").oninput = () => run && drawArticles();
$("single").onchange = () => run && drawArticles();
$("token").oninput = lock;
document.querySelectorAll("#tabs button").forEach(tab => {
  tab.onclick = () => document.querySelectorAll("#tabs button").forEach(other => {
    other.classList.toggle("on", other === tab);
    panel(other.dataset.tab).hidden = other !== tab;
  });
});
