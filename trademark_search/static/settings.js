const msg = document.getElementById("settings-msg");
function say(text, bad = false) { msg.textContent = text; msg.className = bad ? "muted bad" : "muted ok"; }
async function load() {
  const res = await fetch("/settings/ai");
  const data = await res.json();
  document.querySelector('[name="base_url"]').value = data.base_url || "";
  document.querySelector('[name="model"]').value = data.model || "";
  const rows = [["当前 Key", data.key_masked || "未配置"], ["来源", data.source || "local"]];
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
  say(`已保存 · ${data.key_masked || "未配置 Key"}`);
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
  say(`Key 已清除 · ${data.key_masked || "未配置"}`);
});
load();
