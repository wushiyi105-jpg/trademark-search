let caseCache = null;
const kpis = document.getElementById("kpis");
const candidates = document.getElementById("candidates");
const out = document.getElementById("model-out");

function table(rows) {
  return `<table class="stack"><thead><tr><th>候选</th><th>商标</th><th>分类关系</th><th>综合分</th><th>分档</th><th>混淆区间</th><th>复核</th></tr></thead><tbody>${
    rows.map((r) => `<tr><td>${r.candidate_id}</td><td>${r.name}</td><td>${r.class_relation}</td><td>${r.scores.composite}</td><td>${r.band_label}</td><td>${r.level_min || "-"} → ${r.level_max || "-"}</td><td>${r.flagged ? "是" : "否"}</td></tr>`).join("")
  }</tbody></table>`;
}
async function loadSample() {
  const res = await fetch("/api/sample");
  caseCache = await res.json();
  const draft = await (await fetch("/api/intake", {method:"POST", headers:{"Content-Type":"application/json"}, body: JSON.stringify(caseCache)})).json();
  const s = draft.hard_fact_summary;
  kpis.innerHTML = `<div class="kpi"><b>${s.candidates_total}</b><span>候选</span></div><div class="kpi"><b>${s.flagged_total}</b><span>复核</span></div><div class="kpi"><b>${s.blocking_total}</b><span>阻断</span></div><div class="kpi"><b>${s.top_composite}</b><span>最高分</span></div>`;
  candidates.innerHTML = table(draft.hard_facts.candidates);
  return draft;
}
document.getElementById("load-sample")?.addEventListener("click", loadSample);
document.getElementById("run-agent")?.addEventListener("click", async () => {
  if (!caseCache) await loadSample();
  out.textContent = "调用中…";
  const res = await fetch("/api/agent", {method:"POST", headers:{"Content-Type":"application/json"}, body: JSON.stringify({case: caseCache})});
  const data = await res.json();
  if (!res.ok) { out.textContent = data.detail || `HTTP ${res.status}`; return; }
  const notes = data.model.confusion_notes.map((n) => `<article class="finding"><h3>${n.candidate_id} · ${n.level}</h3><p>${n.basis}</p><p class="muted">${n.goods_analysis}</p></article>`).join("");
  const recs = data.model.recommendations.map((r) => `<li><b>${r.candidate_id} · ${r.action}</b>：${r.rationale}</li>`).join("");
  out.innerHTML = `<p>${data.model.summary}</p>${notes}<h3>应对建议</h3><ul>${recs}</ul>`;
  document.getElementById("plan").classList.remove("hidden");
  document.getElementById("plan-pre").textContent = JSON.stringify(data.plan.summary, null, 2);
});

document.getElementById("run-compare")?.addEventListener("click", async () => {
  const status = document.getElementById("status");
  status.textContent = "调用中…";
  const res = await fetch("/api/agent", {method:"POST", headers:{"Content-Type":"application/json"}, body: JSON.stringify({})});
  const data = await res.json();
  if (!res.ok) { status.textContent = data.detail || `HTTP ${res.status}`; return; }
  document.getElementById("baseline").innerHTML = `<p>${data.hard_fact_summary.conclusion}</p><p class="muted">候选 ${data.hard_fact_summary.candidates_total} · 复核 ${data.hard_fact_summary.flagged_total} · 阻断 ${data.hard_fact_summary.blocking_total}</p>`;
  document.getElementById("agent").innerHTML = `<p>${data.model.summary}</p><p class="muted">${data.model.confusion_notes.length} 条混淆判断 / ${data.model.recommendations.length} 条建议 / ${data.plan.summary.tool_calls} 次工具</p>`;
  document.getElementById("trace-panel").classList.remove("hidden");
  document.getElementById("trace").textContent = JSON.stringify(data.plan.trace, null, 2);
  status.textContent = "完成";
});
