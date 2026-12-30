"""승인 화면. 기사 내용은 textContent로만 넣어 HTML로 해석되지 않는다. 토큰은 헤더로만 보낸다."""

PAGE = """<!doctype html>
<html lang="ko"><head><meta charset="utf-8"><title>브리핑 승인</title>
<style>body{font-family:sans-serif;max-width:860px;margin:24px auto;padding:0 12px}
input{margin:4px;padding:6px}button{margin:4px;padding:6px 14px}
section{border-top:1px solid #ccc;margin-top:14px;padding-top:6px}pre{white-space:pre-wrap}</style></head>
<body><h1>금융 브리핑 승인</h1>
<input id="token" type="password" placeholder="승인 토큰" autocomplete="off">
<input id="run" placeholder="run_id" size="26">
<button id="load">조회</button><button id="start">오늘 실행 시작/조회</button>
<div><input id="comment" placeholder="의견(선택)" size="40">
<button id="approve">승인</button><button id="reject">거절</button></div>
<div id="out"></div>
<script>
const $ = id => document.getElementById(id);
function add(parent, tag, text) {
  const el = document.createElement(tag); if (text !== undefined) el.textContent = text;
  parent.appendChild(el); return el;
}
function link(parent, url) {
  if (/^https?:\\/\\//i.test(url)) {
    const a = add(parent, "a", url); a.href = url; a.target = "_blank"; a.rel = "noopener noreferrer";
  } else add(parent, "span", url);
}
function show(run) {
  const out = $("out"); out.replaceChildren();
  add(out, "h2", "상태: " + run.status); add(out, "p", run.run_id + " / " + run.event_key);
  if (run.plan && run.plan.length) {
    add(out, "h3", "승인하면 쓰는 곳");
    const ol = add(out, "ol"); run.plan.forEach(p => add(ol, "li", p.tool + " → " + p.target + ": " + p.action));
    add(out, "h3", "위험"); const ul = add(out, "ul"); run.risks.forEach(r => add(ul, "li", r));
  }
  ((run.briefing || {}).items || []).forEach(item => {
    const s = add(out, "section");
    add(s, "h4", "[" + item.category + " / " + item.sector + "] " + item.headline);
    add(s, "p", item.summary);
    if (item.market_note) add(s, "p", "시장 참고: " + item.market_note);
    add(s, "small", "근거: " + item.evidence);
    item.sources.forEach(u => link(add(s, "div"), u));
  });
  const b = run.briefing || {};
  if (b.insight) {
    add(out, "h3", "인사이트(게시 전 확인)"); add(out, "pre", JSON.stringify(b.insight, null, 2));
  }
  if ((b.market || []).length) { add(out, "h3", "시장 수치"); add(out, "pre", b.market.join("\\n")); }
  if ((b.events || []).length) { add(out, "h3", "일정"); add(out, "pre", JSON.stringify(b.events, null, 2)); }
  const rest = {errors: run.errors, refs: run.refs, compensation: run.compensation, manual: run.manual};
  add(out, "h3", "결과"); add(out, "pre", JSON.stringify(rest, null, 2));
}
async function call(path, body) {
  $("out").textContent = "처리 중...";
  const options = {headers: {"X-Approver-Token": $("token").value}};
  if (body) { options.method = "POST"; options.headers["Content-Type"] = "application/json";
              options.body = JSON.stringify(body); }
  let res, data;
  try { res = await fetch(path, options); data = await res.json(); }
  catch (error) {
    $("out").textContent = "요청 결과를 확인하지 못했습니다. 다시 보내기 전에 조회로 상태를 확인하세요."; return;
  }
  if (!res.ok) { $("out").textContent = res.status + " " + JSON.stringify(data.detail); return; }
  $("run").value = data.run_id; show(data);
}
const path = () => "/v1/runs/" + encodeURIComponent($("run").value.trim());
const decide = action => call(path() + "/approval", {action, comment: $("comment").value});
$("load").onclick = () => call(path());
$("start").onclick = () => call("/v1/runs", {});
$("approve").onclick = () => decide("APPROVE");
$("reject").onclick = () => decide("REJECT");
</script></body></html>"""
