const msg = document.getElementById("settings-msg");
function say(text, bad = false) { msg.textContent = text; msg.className = bad ? "muted bad" : "muted ok"; }
async function load() {
  const res = await fetch("/settings/ai");
  const data = await res.json();
  document.querySelector('[name="base_url"]').value = data.saved_base_url || "";
  document.querySelector('[name="model"]').value = data.saved_model || "";
  const rows = [
    ["生效地址", data.effective_base_url || "未配置"],
    ["生效模型", data.effective_model || "未配置"],
    ["生效 Key", data.effective_key_masked || "未配置"],
    ["生效来源", data.effective_source || "none"],
    ["非空环境变量优先", (data.env_fields || []).join("、") || "无"],
    ["应用保存地址", data.saved_base_url || "未配置"],
    ["应用保存模型", data.saved_model || "未配置"],
    ["应用保存 Key", data.saved_key_masked || "未配置"],
    ["超时（秒）", data.effective_timeout || "60"],
  ];
  document.getElementById("settings-view").querySelector("tbody").innerHTML =
    rows.map(([k, v]) => `<tr><td>${k}</td><td class="mono">${v}</td></tr>`).join("");
}
document.getElementById("settings-form")?.addEventListener("submit", async (event) => {
  event.preventDefault();
  const body = {
    base_url: document.querySelector('[name="base_url"]').value.trim(),
    model: document.querySelector('[name="model"]').value.trim(),
    api_key: document.querySelector('[name="api_key"]').value.trim() || null,
  };
  const res = await fetch("/settings/ai", { method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body) });
  const data = await res.json();
  if (!res.ok) return say(data.detail || `HTTP ${res.status}`, true);
  say(`已保存 · 生效 Key ${data.effective_key_masked || "未配置"} · 来源 ${data.effective_source}`);
  load();
});
document.getElementById("probe")?.addEventListener("click", async () => {
  const res = await fetch("/settings/ai/probe", { method: "POST" });
  const data = await res.json();
  if (!res.ok) return say(data.detail || `HTTP ${res.status}`, true);
  say(`探测成功 · ${data.model} · ${data.elapsed_ms}ms`);
});
document.getElementById("clear")?.addEventListener("click", async () => {
  const res = await fetch("/settings/ai/key", { method: "DELETE" });
  const data = await res.json();
  say(`应用 Key 已清除 · 生效 ${data.effective_key_masked || "未配置"}（外部环境变量不删）`);
  load();
});
load();