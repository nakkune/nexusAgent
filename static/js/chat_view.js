import { apiRequest } from "/static/js/api_client.js";
import { renderMarkdownSafe } from "/static/js/markdown_renderer.js";

function escapeHtml(text) {
  return String(text ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

export function renderDiffHtml(unifiedDiff) {
  if (!unifiedDiff) return "";
  const lines = String(unifiedDiff).split(/\r?\n/);
  const rendered = lines
    .map((line) => {
      const esc = escapeHtml(line);
      if (line.startsWith("+++") || line.startsWith("---")) {
        return `<span class="diff-line diff-meta">${esc}</span>`;
      }
      if (line.startsWith("@@")) {
        return `<span class="diff-line diff-hunk">${esc}</span>`;
      }
      if (line.startsWith("+")) {
        return `<span class="diff-line diff-add">${esc}</span>`;
      }
      if (line.startsWith("-")) {
        return `<span class="diff-line diff-del">${esc}</span>`;
      }
      return `<span class="diff-line">${esc}</span>`;
    })
    .join("");
  return `<div class="diff-viewer">${rendered}</div>`;
}

export function renderEmptyState(area, presets, onSamplePrompt) {
  area.innerHTML = `
    <div class="empty-state">
      <h2>⚡ NexusAgent에 오신 것을 환영합니다</h2>
      <p style="color:var(--text-secondary);">로컬 LLM(Ollama/LM Studio)과 클라우드 LLM, FastMCP 도구를 한 화면에서 실행하세요.</p>
      <div class="prompt-chips">
        <button class="chip-btn">workspace 안에 어떤 파일이 있는지 목록을 보고 README.md를 요약해줘</button>
        <button class="chip-btn">notes/todo.md 파일을 만들어서 FastMCP 테스트 체크리스트를 작성해줘</button>
        <button class="chip-btn">현재 서울 시간과 workspace/README.md의 sha256 해시를 알려줘</button>
      </div>
    </div>
  `;
  area.querySelectorAll(".chip-btn").forEach((btn) => {
    btn.addEventListener("click", () => onSamplePrompt(btn.textContent));
  });
}

export function formatUsageLine(u) {
  if (!u) return "";
  const p = Number(u.prompt_tokens || 0);
  const c = Number(u.completion_tokens || 0);
  const total = p + c;
  const cost = Number(u.estimated_cost_usd || 0).toFixed(4);
  const sec = u.latency_ms ? ` · ${(Number(u.latency_ms) / 1000).toFixed(1)}s` : "";
  return `🪙 입력 ${p.toLocaleString()} · 출력 ${c.toLocaleString()} · 합계 ${total.toLocaleString()} tok${sec} · $${cost}`;
}

export function renderConversationMessages(area, convData, onEditMessage, lastTurnUsage = null) {
  area.innerHTML = "";
  const msgs = convData.messages || [];
  if (!msgs.length) {
    return false;
  }
  const toolExecs = convData.tool_executions || [];
  const toolsByMsg = new Map();
  for (const te of toolExecs) {
    const list = toolsByMsg.get(te.message_id) || [];
    list.push(te);
    toolsByMsg.set(te.message_id, list);
  }

  for (const m of msgs) {
    if (m.role === "tool" || m.role === "system") continue;
    const row = document.createElement("div");
    row.className = `msg-row ${m.role}`;

    const meta = document.createElement("div");
    meta.className = "msg-meta";
    meta.innerHTML = `<span>${m.role === "user" ? "👤 User" : "🤖 Assistant"} ${m.status === "stopped" ? "(중단됨)" : ""}</span>`;
    if (m.role === "user") {
      const editBtn = document.createElement("button");
      editBtn.className = "small";
      editBtn.textContent = "수정";
      editBtn.onclick = () => onEditMessage(m.id, m.content);
      meta.appendChild(editBtn);
    }
    row.appendChild(meta);

    if (m.thinking_content) {
      const det = document.createElement("details");
      det.className = "thinking-card";
      det.innerHTML = `<summary>💭 Thinking Process</summary><div class="thinking-body"></div>`;
      det.querySelector(".thinking-body").textContent = m.thinking_content;
      row.appendChild(det);
    }

    const attachedTools = toolsByMsg.get(m.id) || [];
    for (const te of attachedTools) {
      row.appendChild(buildToolCardElement(te));
    }

    const bubble = document.createElement("div");
    bubble.className = "msg-bubble";
    bubble.innerHTML = renderMarkdownSafe(m.content || "");
    if (m.role === "user" && Array.isArray(m.attachments) && m.attachments.length) {
      const attWrap = document.createElement("div");
      attWrap.className = "chat-img-wrap";
      for (const att of m.attachments) {
        if (att && att.content_base64 && String(att.mime_type || "").startsWith("image/")) {
          const img = document.createElement("img");
          img.className = "chat-screenshot-img";
          img.src = `data:${att.mime_type};base64,${att.content_base64}`;
          img.alt = att.filename || "attached image";
          img.loading = "lazy";
          attWrap.appendChild(img);
        }
      }
      if (attWrap.children.length) {
        bubble.appendChild(attWrap);
      }
    }
    row.appendChild(bubble);
    area.appendChild(row);
  }
  if (lastTurnUsage) {
    const assistantRows = area.querySelectorAll(".msg-row.assistant");
    if (assistantRows.length) {
      const usageEl = document.createElement("div");
      usageEl.className = "msg-usage-bar";
      usageEl.textContent = formatUsageLine(lastTurnUsage);
      assistantRows[assistantRows.length - 1].appendChild(usageEl);
    }
  }
  area.scrollTop = area.scrollHeight;
  return true;
}

export function buildToolCardElement(te) {
  const card = document.createElement("div");
  card.className = "tool-card";
  card.dataset.toolExecId = te.id || te.tool_execution_id || "";
  const status = te.status || "running";
  const preview = te.result_payload || te.preview || "";
  const previewStr = typeof preview === "string" ? preview : JSON.stringify(preview);
  const imgMatch = previewStr.match(/\/api\/v1\/workspace\/screenshots\/[A-Za-z0-9._-]+/);
  const inlineImgHtml = imgMatch
    ? `<div class="chat-img-wrap"><a href="${escapeHtml(imgMatch[0])}" target="_blank" rel="noopener noreferrer"><img src="${escapeHtml(imgMatch[0])}" alt="screenshot" class="chat-screenshot-img" loading="lazy" /></a></div><div class="tool-img-actions"><button class="small explain-screenshot-btn" data-img-url="${escapeHtml(imgMatch[0])}">🔍 이 화면 설명해줘</button></div>`
    : "";
  card.innerHTML = `
    <div class="tool-card-header">
      <span>🔧 ${escapeHtml(te.namespaced_tool)}</span>
      <span class="status-pill status-${escapeHtml(status)}">${escapeHtml(status)} ${te.duration_ms ? `· ${te.duration_ms}ms` : ""}</span>
    </div>
    ${inlineImgHtml}
    <details style="margin-top:6px;">
      <summary style="cursor:pointer;color:var(--text-secondary);">인자 & 결과</summary>
      <pre>${escapeHtml(JSON.stringify(te.arguments || {}, null, 2))}</pre>
      ${previewStr ? `<pre>${escapeHtml(previewStr.slice(0, 1500))}</pre>` : ""}
    </details>
  `;
  return card;
}

export function createLiveAssistantRow(area) {
  const row = document.createElement("div");
  row.className = "msg-row assistant";
  row.innerHTML = `<div class="msg-meta"><span>🤖 Assistant</span></div>`;

  const thinkingEl = document.createElement("details");
  thinkingEl.className = "thinking-card";
  thinkingEl.style.display = "none";
  thinkingEl.innerHTML = `<summary>💭 Thinking...</summary><div class="thinking-body"></div>`;

  const toolsContainer = document.createElement("div");
  const bubble = document.createElement("div");
  bubble.className = "msg-bubble";
  const usageEl = document.createElement("div");
  usageEl.className = "msg-usage-bar";
  usageEl.style.display = "none";

  row.appendChild(thinkingEl);
  row.appendChild(toolsContainer);
  row.appendChild(bubble);
  row.appendChild(usageEl);
  area.appendChild(row);

  let thinkingText = "";
  let bodyText = "";

  return {
    appendThinking(delta) {
      thinkingEl.style.display = "block";
      thinkingText += delta;
      thinkingEl.querySelector(".thinking-body").textContent = thinkingText;
      area.scrollTop = area.scrollHeight;
    },
    appendText(delta) {
      bodyText += delta;
      bubble.innerHTML = renderMarkdownSafe(bodyText);
      area.scrollTop = area.scrollHeight;
    },
    setUsage(data) {
      usageEl.style.display = "flex";
      usageEl.textContent = formatUsageLine(data);
      area.scrollTop = area.scrollHeight;
    },
    addToolStart(data) {
      toolsContainer.appendChild(
        buildToolCardElement({
          id: data.tool_execution_id,
          namespaced_tool: data.namespaced_tool,
          arguments: data.arguments,
          status: "running",
        })
      );
      area.scrollTop = area.scrollHeight;
    },
    updateToolResult(data) {
      const card = toolsContainer.querySelector(`[data-tool-exec-id="${data.tool_execution_id}"]`);
      if (card) {
        const updated = buildToolCardElement({
          id: data.tool_execution_id,
          namespaced_tool: data.namespaced_tool,
          arguments: {},
          status: data.status,
          duration_ms: data.duration_ms,
          preview: data.preview,
        });
        card.replaceWith(updated);
      }
      area.scrollTop = area.scrollHeight;
    },
    showApprovalCard(data) {
      const card = document.createElement("div");
      card.className = "approval-card";
      card.id = `apr-${data.approval_id}`;
      const diffHtml = data.diff_preview
        ? `<div class="approval-diff-preview">${renderDiffHtml(data.diff_preview)}</div>`
        : "";
      const cmdHtml =
        data.namespaced_tool === "code_exec__run_command" && data.arguments && data.arguments.command
          ? `<div class="approval-cmd-preview">$ ${escapeHtml(data.arguments.command)}</div>`
          : "";
      card.innerHTML = `
        <strong>⚠ 승인 필요: ${escapeHtml(data.namespaced_tool)}</strong>
        ${cmdHtml}
        ${diffHtml}
        <textarea>${JSON.stringify(data.arguments || {}, null, 2)}</textarea>
        <div class="approval-actions">
          <button class="primary small" data-dec="approved_once">1회 승인</button>
          <button class="small" data-dec="approved_session">세션 허용</button>
          <button class="small" data-dec="edited">인자 수정 승인</button>
          <button class="danger small" data-dec="rejected">거부</button>
        </div>
      `;
      const textarea = card.querySelector("textarea");
      card.querySelectorAll("button").forEach((btn) => {
        btn.onclick = async () => {
          const decision = btn.dataset.dec;
          let modified = null;
          let reason = null;
          if (decision === "edited") {
            try {
              modified = JSON.parse(textarea.value);
            } catch (e) {
              alert("유효한 JSON 형식이 아닙니다.");
              return;
            }
          } else if (decision === "rejected") {
            reason = prompt("거부 사유를 입력하세요 (에이전트에 전달됩니다):", "안전상 실행을 거부합니다.");
          }
          await apiRequest(`/approvals/${data.approval_id}/decision`, {
            method: "POST",
            body: JSON.stringify({ decision, modified_arguments: modified, reason }),
          });
          card.innerHTML = `<span>✔ 승인 결정 전달됨: <b>${decision}</b></span>`;
        };
      });
      toolsContainer.appendChild(card);
      area.scrollTop = area.scrollHeight;
    },
    addFileDiff(data) {
      const box = document.createElement("details");
      box.className = "tool-card";
      box.open = true;
      box.innerHTML = `
        <summary class="tool-card-header" style="cursor:pointer;">
          <span>📄 ${escapeHtml(data.operation)}: <code>${escapeHtml(data.rel_path)}</code></span>
          <span><span class="diff-stat-add">+${Number(data.additions || 0)}</span> <span class="diff-stat-del">-${Number(data.deletions || 0)}</span></span>
        </summary>
        ${renderDiffHtml(data.unified_diff || "")}
      `;
      toolsContainer.appendChild(box);
      area.scrollTop = area.scrollHeight;
    },
    addSubagentStart(data) {
      const card = document.createElement("div");
      card.className = "subagent-card";
      card.dataset.subagentId = data.subagent_id || "";
      card.innerHTML = `<strong>🧭 Subagent (${escapeHtml(data.focus || "explore")}) 실행 중...</strong><div style="margin-top:4px;color:var(--text-secondary);">${escapeHtml(data.task || "")}</div>`;
      toolsContainer.appendChild(card);
      area.scrollTop = area.scrollHeight;
    },
    updateSubagentResult(data) {
      const card = toolsContainer.querySelector(`[data-subagent-id="${data.subagent_id}"]`);
      if (card) {
        const badge = data.is_error ? "❌ 오류" : `✔ 완료 (${data.iterations || 0}턴)`;
        card.innerHTML = `<strong>🧭 Subagent ${badge}</strong><pre style="margin:6px 0 0;max-height:140px;overflow:auto;">${escapeHtml(String(data.summary || "").slice(0, 1500))}</pre>`;
      }
      area.scrollTop = area.scrollHeight;
    },
    addSkillLoaded(data) {
      const card = document.createElement("div");
      card.className = "skill-loaded-card";
      const scope = escapeHtml(data.scope || "global");
      const sourceLabel = data.source === "user" ? "직접 선택" : "자동 로드";
      const chars = Number(data.char_count || 0).toLocaleString();
      const desc = data.description ? `<div class="skill-loaded-desc">${escapeHtml(data.description)}</div>` : "";
      card.innerHTML = `
        <div class="skill-loaded-head">
          <span>🧩 Skill 로드됨: <code>${escapeHtml(data.skill_name || "")}</code></span>
          <span style="display:flex;gap:4px;align-items:center;">
            <span class="skill-badge ${scope}">${scope}</span>
            <span class="skill-badge source">${sourceLabel}</span>
            <span class="skill-badge">${chars}자</span>
          </span>
        </div>
        ${desc}
      `;
      toolsContainer.appendChild(card);
      area.scrollTop = area.scrollHeight;
    },
  };
}
