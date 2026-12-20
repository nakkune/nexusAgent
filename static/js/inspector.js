import { apiRequest } from "/static/js/api_client.js";

export function renderMCPServers(container, servers, onChanged, onShowLogs) {
  container.innerHTML = "";
  for (const s of servers) {
    const row = document.createElement("div");
    row.style.cssText = "display:flex;justify-content:space-between;align-items:center;gap:6px;font-size:12px;";
    const dot = s.health_status === "connected" ? "🟢" : s.is_enabled ? "🟡" : "⚪";
    const left = document.createElement("span");
    left.textContent = `${dot} ${s.display_name} (${s.tool_count})`;
    left.style.overflow = "hidden";
    left.style.textOverflow = "ellipsis";

    const right = document.createElement("div");
    right.style.display = "flex";
    right.style.gap = "4px";

    const toggleBtn = document.createElement("button");
    toggleBtn.className = "small";
    toggleBtn.textContent = s.is_enabled ? "끄기" : "켜기";
    toggleBtn.title = s.is_enabled ? "현재 켜짐 — 클릭하여 비활성화" : "현재 꺼짐 — 클릭하여 활성화";
    toggleBtn.onclick = async () => {
      await apiRequest(`/mcp/servers/${s.id}`, {
        method: "PATCH",
        body: JSON.stringify({ is_enabled: !s.is_enabled }),
      });
      await onChanged();
    };

    const logBtn = document.createElement("button");
    logBtn.className = "small";
    logBtn.textContent = "로그";
    logBtn.onclick = () => onShowLogs(s.id);

    right.appendChild(toggleBtn);
    right.appendChild(logBtn);
    row.appendChild(left);
    row.appendChild(right);
    container.appendChild(row);
  }
}
