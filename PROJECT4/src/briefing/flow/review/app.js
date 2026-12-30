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
const PROOF = {OFFICIAL: "공식 발표", MULTI: "복수 매체", SINGLE: "단일 매체"};
let run = null, only = "", picked = null, busy = false;
const seen = new Set();

// ---------- 화면 만들기 도우미 ----------
function el(parent, tag, text, cls) {
  const node = document.createElement(tag);
  if (text !== undefined && text !== null) node.textContent = text;
  if (cls) node.className = cls;
  parent.appendChild(node);
  return node;
}
function clear(node) { node.replaceChildren(); return node; }
function host(url) {
  try { const u = new URL(url); if (u.protocol === "http:" || u.protocol === "https:") return u.hostname.replace(/^www\./, ""); }
  catch (error) { /* 주소가 아니면 글자로만 보여 준다 */ }
  return "";
}
function links(parent, urls) {
  const box = el(parent, "div", null, "links");
  (urls || []).forEach((url, i) => {
    if (!host(url)) { el(box, "span", url); return; }
    const a = el(box, "a", `[${i + 1}] ${host(url)}`);
    a.href = url; a.title = url; a.target = "_blank"; a.rel = "noopener noreferrer";
  });
}
function notice(text, tone) {
  $("notice").textContent = text || "";
  $("notice").className = "notice " + (tone || "");
  $("notice").hidden = !text;
}
function tab(name) {
  document.querySelectorAll("#tabs button").forEach(b => {
    b.classList.toggle("on", b.dataset.tab === name);
    panel(b.dataset.tab).hidden = b.dataset.tab !== name;
  });
  document.querySelector(".panels").scrollTop = 0;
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
  const list = clear($("runs"));
  rows.forEach(row => {
    const [label] = STATUS[row.status] || [row.status];
    const option = el(list, "option",
      `${row.event_key.replace("briefing:", "")} · ${row.created_at.slice(11, 16)} · ${label}`);
    option.value = row.run_id;
  });
  if (!rows.length) el(list, "option", "실행이 없습니다");
  list.disabled = !rows.length;
  if (run) list.value = run.run_id;
  return rows;
}
async function open(runId) { show(await api("/v1/runs/" + encodeURIComponent(runId))); }

// ---------- 그리기 ----------
const items = () => (run.briefing || {}).items || [];

function show(data) {
  if (!run || run.run_id !== data.run_id) { only = ""; picked = null; seen.clear(); $("search").value = ""; $("single").checked = false; }
  run = data;
  $("detail").hidden = false;
  if ($("runs").querySelector(`option[value="${run.run_id}"]`)) $("runs").value = run.run_id;
  const [label, tone] = STATUS[run.status] || [run.status, ""];
  $("status").hidden = false;
  $("status").textContent = label;
  $("status").className = "badge " + tone;
  drawSteps(); drawStats(); drawMarket(); drawAlerts(); drawBoard(); drawItem(); drawInsight(); drawMore(); drawPublish();
  $("raw").textContent = JSON.stringify(run, null, 2);
  $("decision").hidden = run.status !== "WAITING_APPROVAL";
  $("summary").textContent = `${items().length}건 · Sheets → Notion → Slack`;
  $("comment").value = "";
  tab("insight");
}

function drawSteps() {
  const at = {RECEIVED: 0, VALIDATED: 0, PLANNED: 0, WAITING_APPROVAL: 1, REJECTED: 1,
              EXECUTING: 2, COMPENSATING: 2, COMPENSATED: 2, SUCCEEDED: 4}[run.status];
  const failedAt = run.status === "FAILED" ? (run.approval ? 2 : 0)
    : run.status === "MANUAL_REQUIRED" ? 2 : ["REJECTED", "COMPENSATED"].includes(run.status) ? at : -1;
  const now = failedAt >= 0 ? failedAt : at;
  clear($("steps"));
  ["수집", "승인", "게시", "확인"].forEach((name, i) => el($("steps"), "li", name,
    i < now ? "done" : i === now ? (failedAt >= 0 ? "fail" : "now") : ""));
}

function drawStats() {
  const box = clear($("stats"));
  [["", "전체"], ...SECTIONS].forEach(([key, name]) => {
    const button = el(box, "button", null, "stat" + (only === key ? " on" : ""));
    button.type = "button";
    if (key) button.style.setProperty("--c", `var(--${key})`);
    button.title = key ? `${name}만 크게 보기` : "모든 칸 보기";
    el(button, "b", items().filter(i => !key || i.category === key).length);
    el(button, "span", name);
    button.onclick = () => { only = only === key ? "" : key; drawStats(); drawBoard(); };
  });
}

function drawMarket() {
  const box = clear($("market"));
  ((run.briefing || {}).market || []).forEach(line => {
    const found = /^(.+?):\s*([\d,.]+%?)\s*\(([+-][^,)]*),?\s*([^)]*)\)/.exec(line);
    if (!found) return;  // '미연동' 안내 줄은 상세 탭에서 본다
    const [, name, value, change, date] = found;
    const quote = el(box, "div", null, "quote");
    quote.title = date;
    el(quote, "span", name, "muted");
    el(quote, "b", value);
    const sign = /^[+]0(bp|\.00%)?$/.test(change) ? "" : change[0] === "+" ? "up" : "down";
    el(quote, "span", change, sign);
  });
}

function drawAlerts() {
  const box = clear($("alerts"));
  const add = (title, lines, tone) => {
    if (!lines || !lines.length) return;
    const details = el(box, "details", null, tone || "");
    el(details, "summary", `${title} ${lines.length}`);
    const list = el(details, "ul");
    lines.forEach(line => el(list, "li", typeof line === "string" ? line : JSON.stringify(line)));
  };
  if (run.manual) add("직접 확인 필요", [run.manual.reason, ...(run.manual.leftovers || []).map(
    item => item.guide || JSON.stringify(item))].filter(Boolean), "bad");
  add("오류", run.errors, "bad");
  if (run.status === "WAITING_APPROVAL") {
    const test = run.event_key.split(":").length > 2
      ? [`시험용 실행(${run.event_key.split(":")[2]})입니다. 승인하면 실제로 게시됩니다.`] : [];
    add("승인 전 주의", [...test, ...(run.risks || [])]);
  }
  add("수집 실패", (run.briefing || {}).source_errors);
}

function visible(category) {
  const word = $("search").value.trim().toLowerCase();
  return items().filter(item => item.category === category
    && (!word || (item.headline + " " + item.summary).toLowerCase().includes(word))
    && (!$("single").checked || item.sources.length === 1));
}

function drawBoard() {
  const board = clear($("board"));
  SECTIONS.forEach(([key, name], index) => {
    if (only && only !== key) return;
    const list = visible(key);
    // 윗줄 3칸, 아랫줄 2칸
    const pane = el(board, "section", null, "pane" + (only ? " solo" : index > 2 ? " wide" : ""));
    pane.style.setProperty("--c", `var(--${key})`);
    el(pane, "h2", `${name} ${list.length}`);
    const ul = el(pane, "ul");
    if (!list.length) el(el(ul, "li"), "div", "특이 이슈 없음", "row muted");
    list.forEach(item => {
      const index = items().indexOf(item);
      const row = el(el(ul, "li"), "button", null,
        "row" + (picked === index ? " on" : "") + (seen.has(index) ? " seen" : ""));
      row.type = "button"; row.dataset.index = index;
      el(row, "span", item.headline, "title");
      const sub = el(row, "span", null, "sub");
      if (item.sector) el(sub, "span", item.sector);
      el(sub, "span", PROOF[item.evidence] || item.evidence, item.sources.length > 1 ? "multi" : "");
      el(sub, "span", host(item.sources[0]));
      row.onclick = () => pick(index);
    });
  });
}

function pick(index) {
  picked = index; seen.add(index);
  document.querySelectorAll(".row[data-index]").forEach(row => {
    const on = Number(row.dataset.index) === index;
    row.classList.toggle("on", on);
    if (on) { row.classList.add("seen"); row.scrollIntoView({block: "nearest"}); }
  });
  drawItem(); tab("item");
}

function drawItem() {
  const box = clear(panel("item"));
  const item = picked === null ? null : items()[picked];
  if (!item) { el(box, "p", "왼쪽에서 기사를 누르면 요약과 원문 링크가 여기에 나옵니다. ↑↓ 키로 넘길 수 있습니다.", "muted"); return; }
  const tags = el(box, "div", null, "tags");
  el(tags, "span", (SECTIONS.find(s => s[0] === item.category) || [])[1] || item.category, "badge");
  if (item.sector) el(tags, "span", item.sector, "badge");
  el(tags, "span", PROOF[item.evidence] || item.evidence, "badge " + (item.sources.length > 1 ? "good" : "warn"));
  (item.watch_hits || []).forEach(hit => el(tags, "span", "#" + hit, "badge"));
  el(box, "h4", item.headline);
  el(box, "p", item.summary);
  el(box, "h3", "원문");
  links(box, item.sources);
  if (item.market_note) { el(box, "h3", "시장 영향 (교육용)"); el(box, "p", item.market_note); }
  el(box, "h3", `선별 근거 · 점수 ${item.score}`);
  el(box, "p", item.reason || "기록 없음", "muted");
}

function drawInsight() {
  const box = clear(panel("insight"));
  const insight = (run.briefing || {}).insight;
  if (!insight) { el(box, "p", "이 실행에는 인사이트가 없습니다.", "muted"); return; }
  const block = (claim) => {
    const card = el(box, "div", null, "block");
    el(card, "span", "확신도 " + claim.confidence, "badge");
    el(card, "p", claim.text);
    links(card, claim.sources);
  };
  const claims = (title, list) => { if (list && list.length) { el(box, "h3", title); list.forEach(block); } };
  claims("오늘의 핵심 테제", [insight.thesis]);
  claims("돈의 흐름", insight.money_flow);
  if ((insight.sectors || []).length) el(box, "h3", "섹터별 관점");
  (insight.sectors || []).forEach(view => {
    const card = el(box, "div", null, "block");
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

function drawMore() {
  const box = clear(panel("more"));
  const briefing = run.briefing || {};
  el(box, "h3", `상장사 주요 공시 (DART) ${(briefing.filings || []).length}`);
  (briefing.filings || []).forEach(filing => {
    const card = el(box, "div", null, "block");
    el(card, "b", filing.title);
    el(card, "div", filing.date, "muted");
    links(card, filing.sources);
  });
  if (!(briefing.filings || []).length) el(box, "p", "공시가 없거나 DART 키가 없습니다.", "muted");
  el(box, "h3", "앞으로의 일정");
  (briefing.events || []).forEach(event => {
    const card = el(box, "div", null, "block");
    el(card, "b", `${event.date}  ${event.title}`);
    links(card, event.sources);
  });
  if (!(briefing.events || []).length) el(box, "p", "일정이 없습니다.", "muted");
  el(box, "h3", "시장 수치");
  (briefing.market || []).forEach(line => el(box, "div", line));
  el(box, "h3", `제외한 기사 (수집 ${briefing.collected || 0}건 중)`);
  const table = el(box, "table");
  Object.entries(briefing.dropped || {}).sort((a, b) => b[1] - a[1]).forEach(([reason, count]) => {
    const row = el(table, "tr"); el(row, "td", reason); el(row, "td", count);
  });
}

function drawPublish() {
  const box = clear(panel("publish"));
  el(box, "h3", "게시 대상 (위에서부터 순서대로)");
  (run.plan || []).forEach((step, i) => {
    const card = el(box, "div", null, "block");
    el(card, "b", `${i + 1}. ${step.tool} `);
    if ((run.completed || []).includes(step.tool)) el(card, "span", "완료", "badge good");
    el(card, "p", `${step.target}: ${step.action}`);
    const ref = (run.refs || {})[step.tool];
    if (ref && ref.url) links(card, [ref.url]);
  });
  if (run.approval) {
    el(box, "h3", "결정 기록");
    el(box, "div", `${run.approval.action} · ${run.approval.approver_id}`
      + (run.approval.comment ? ` · ${run.approval.comment}` : ""), "block");
  }
  if ((run.compensation || []).length) {
    el(box, "h3", "되돌리기 결과");
    el(box, "pre", JSON.stringify(run.compensation, null, 2));
  }
  el(box, "p", run.run_id, "muted");
}

// ---------- 승인·거절 ----------
async function send(action) {
  await work(action === "APPROVE" ? "게시하는 중" : "거절하는 중", async () => {
    const id = run.run_id;
    try { show(await api(`/v1/runs/${encodeURIComponent(id)}/approval`, {action, comment: $("comment").value})); }
    finally { await loadRuns(); }
  });
}
$("approve").onclick = () => {
  const box = clear($("confirm-body"));
  const parts = run.event_key.split(":");
  if (parts.length > 2) el(box, "p", `이 실행은 시험용(${parts[2]})입니다. 그래도 실제 Sheets·Notion·Slack에 게시됩니다.`, "callout");
  el(box, "p", `${parts[1]} 브리핑 ${items().length}건을 게시합니다.`);
  const list = el(box, "ul");
  (run.plan || []).forEach(step => el(list, "li", `${step.tool}: ${step.action}`));
  el(box, "p", "성공한 게시는 이 화면에서 되돌릴 수 없습니다. 읽힌 Slack 글은 지워도 되돌릴 수 없습니다.", "muted");
  $("agree").checked = false; $("publish").disabled = true;
  $("confirm").showModal();
};
$("agree").onchange = () => { $("publish").disabled = !$("agree").checked; };
$("cancel").onclick = () => $("confirm").close();
$("publish").onclick = () => { $("confirm").close(); send("APPROVE"); };
$("reject").onclick = () => {
  if (window.confirm("이 브리핑을 거절합니다. 외부에는 아무것도 쓰지 않습니다. 거절할까요?")) send("REJECT");
};

// ---------- 동작 ----------
$("auth").onsubmit = event => {
  event.preventDefault();
  work("연결하는 중", async () => {
    const rows = await loadRuns();
    const next = rows.find(row => row.status === "WAITING_APPROVAL") || rows[0];
    if (next) await open(next.run_id);
  });
};
$("start").onclick = () => work("기사를 모으고 분석하는 중입니다. 3~4분 걸립니다", async () => {
  const data = await api("/v1/runs", {});
  await loadRuns();
  show(data);
});
$("runs").onchange = () => work("불러오는 중", () => open($("runs").value));
$("search").oninput = () => run && drawBoard();
$("single").onchange = () => run && drawBoard();
$("token").oninput = lock;
document.querySelectorAll("#tabs button").forEach(b => { b.onclick = () => tab(b.dataset.tab); });
document.addEventListener("keydown", event => {
  if (!run || $("confirm").open || !["ArrowUp", "ArrowDown"].includes(event.key)) return;
  if (["INPUT", "SELECT"].includes(document.activeElement.tagName)) return;
  const order = [...document.querySelectorAll(".row[data-index]")].map(row => Number(row.dataset.index));
  if (!order.length) return;
  event.preventDefault();
  const at = order.indexOf(picked);
  const next = at < 0 ? 0 : Math.min(order.length - 1, Math.max(0, at + (event.key === "ArrowDown" ? 1 : -1)));
  pick(order[next]);
});
