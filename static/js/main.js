import { apiRequest, streamSSE } from "/static/js/api_client.js";
import { createLiveAssistantRow, renderConversationMessages, renderEmptyState } from "/static/js/chat_view.js";
import { renderMCPServers } from "/static/js/inspector.js";
import { renderConversationList } from "/static/js/sidebar.js";

const state = {
  conversations: [],
  activeConvId: null,
  presets: [],
  providers: [],
  mcpServers: [],
  tools: [],
  pendingAttachments: [],
  pendingResources: [],
  lastUsageByConv: {},
  abortController: null,
};

const el = (id) => document.getElementById(id);

function openModal(title, html) {
  el("modalTitle").textContent = title;
  el("modalBody").innerHTML = html;
  el("modalBackdrop").classList.add("open");
}

function closeModal() {
  el("modalBackdrop").classList.remove("open");
}

async function refreshAll(skipLoadConversation = false) {
  const [convs, presets, providers, servers, tools, metrics] = await Promise.all([
    apiRequest(`/conversations?q=${encodeURIComponent(el("convSearchInput").value || "")}`),
    apiRequest("/presets"),
    apiRequest("/providers"),
    apiRequest("/mcp/servers"),
    apiRequest("/mcp/tools"),
    apiRequest("/metrics?range=7d"),
  ]);
  state.conversations = convs;
  state.presets = presets;
  state.providers = providers;
  state.mcpServers = servers;
  state.tools = tools;

  const totalTok = Number(metrics.total_tokens || 0);
  const totalCost = Number(metrics.estimated_cost_usd || 0).toFixed(4);
  el("costBadge").textContent = `🪙 ${totalTok.toLocaleString()} tok · $${totalCost}`;
  if (!state.abortController) {
    el("sidebarStatus").textContent = `누적 ${totalTok.toLocaleString()} tok (${metrics.llm_calls || 0}회)`;
  }

  el("presetSelect").innerHTML = presets.map((p) => `<option value="${p.id}">${p.name}</option>`).join("");
  el("providerSelect").innerHTML = providers
    .filter((p) => p.is_enabled)
    .map((p) => `<option value="${p.id}">${p.name}${p.is_local ? " (Local)" : ""}</option>`)
    .join("");
  syncModelDropdown();

  el("playgroundToolSelect").innerHTML = tools
    .map((t) => `<option value="${t.namespaced_name}">${t.namespaced_name}</option>`)
    .join("");

  renderConversationList(el("convList"), state.conversations, state.activeConvId, {
    onSelect: selectConversation,
    onTogglePin: async (id, pinned) => {
      await apiRequest(`/conversations/${id}`, { method: "PATCH", body: JSON.stringify({ is_pinned: pinned }) });
      await refreshAll();
    },
    onDelete: async (id) => {
      await apiRequest(`/conversations/${id}`, { method: "DELETE" });
      if (state.activeConvId === id) state.activeConvId = null;
      await refreshAll();
      await loadActiveConversation();
    },
  });

  renderMCPServers(el("mcpServerList"), state.mcpServers, refreshAll, async (serverId) => {
    const res = await apiRequest(`/mcp/servers/${serverId}/logs`);
    openModal(`MCP Logs: ${serverId}`, `<pre>${(res.logs || []).join("\n") || "로그 없음"}</pre>`);
  });

  if (!state.activeConvId && state.conversations.length) {
    state.activeConvId = state.conversations[0].id;
  }
  if (!skipLoadConversation) {
    await loadActiveConversation();
  }
}

function syncModelDropdown() {
  const pid = el("providerSelect").value;
  const prov = state.providers.find((p) => p.id === pid);
  const models = (prov && prov.available_models) || [];
  el("modelSelect").innerHTML = models.map((m) => `<option value="${m}">${m}</option>`).join("");
}

async function loadActiveConversation() {
  if (!state.activeConvId) {
    el("activeConvTitle").textContent = "새 대화";
    renderEmptyState(el("messagesArea"), state.presets, (sample) => {
      el("chatInput").value = sample;
      sendMessage();
    });
    return;
  }
  const conv = await apiRequest(`/conversations/${state.activeConvId}`);
  el("activeConvTitle").textContent = conv.title;
  const hasMessages = renderConversationMessages(
    el("messagesArea"),
    conv,
    async (msgId, oldText) => {
      const updated = prompt("메시지를 수정하고 해당 지점부터 다시 실행합니다:", oldText);
      if (!updated) return;
      await runStream(`/conversations/${state.activeConvId}/messages/${msgId}`, { content: updated }, "PATCH");
    },
    state.lastUsageByConv[state.activeConvId] || null
  );
  if (!hasMessages) {
    renderEmptyState(el("messagesArea"), state.presets, (sample) => {
      el("chatInput").value = sample;
      sendMessage();
    });
  }
}

async function createNewChat() {
  const created = await apiRequest("/conversations", {
    method: "POST",
    body: JSON.stringify({
      preset_id: el("presetSelect").value || "general_assistant",
      provider_id: el("providerSelect").value || null,
      model_name: el("modelSelect").value || null,
    }),
  });
  state.activeConvId = created.id;
  await refreshAll();
}

async function runStream(path, payload, method = "POST") {
  el("sendBtn").style.display = "none";
  el("stopBtn").style.display = "inline-block";
  el("sidebarStatus").textContent = "에이전트 실행 중...";
  state.abortController = new AbortController();

  const live = createLiveAssistantRow(el("messagesArea"));
  let hadError = false;
  let receivedText = "";
  try {
    await streamSSE(
      path,
      payload,
      (evName, data) => {
        if (evName === "thinking_delta") {
          live.appendThinking(data.delta || "");
        } else if (evName === "text_delta") {
          receivedText += data.delta || "";
          live.appendText(data.delta || "");
        } else if (evName === "tool_call_start") {
          live.addToolStart(data);
        } else if (evName === "tool_call_result") {
          live.updateToolResult(data);
        } else if (evName === "approval_required") {
          live.showApprovalCard(data);
        } else if (evName === "usage") {
          state.lastUsageByConv[state.activeConvId] = data;
          live.setUsage(data);
        } else if (evName === "error") {
          hadError = true;
          console.error("[NexusAgent] 스트림 오류:", data);
          live.appendText(`\n\n**[오류]** ${data.message || JSON.stringify(data)}`);
        }
      },
      state.abortController.signal,
      method
    );
    console.log(`[NexusAgent] 턴 완료 (hadError=${hadError}, textLength=${receivedText.length})`);
  } catch (err) {
    if (err.name !== "AbortError") {
      hadError = true;
      console.error("[NexusAgent] 스트림 예외:", err);
      live.appendText(`\n\n**[연결 오류]** ${err.message}`);
    }
  } finally {
    el("sendBtn").style.display = "inline-block";
    el("stopBtn").style.display = "none";
    el("sidebarStatus").textContent = hadError ? "오류 발생 (콘솔 확인)" : "준비됨";
    state.abortController = null;
    // 오류 발생 시 화면의 에러 문구가 즉시 사라지지 않도록 대화 본문 재로드를 건너뜀
    await refreshAll(hadError);
  }
}

async function sendMessage() {
  const text = el("chatInput").value.trim();
  if (!text) return;
  if (!state.activeConvId) {
    await createNewChat();
  }
  el("chatInput").value = "";

  const userDiv = document.createElement("div");
  userDiv.className = "msg-row user";
  userDiv.innerHTML = `<div class="msg-meta"><span>👤 User</span></div><div class="msg-bubble"></div>`;
  userDiv.querySelector(".msg-bubble").textContent = text;
  const empty = el("messagesArea").querySelector(".empty-state");
  if (empty) el("messagesArea").innerHTML = "";
  el("messagesArea").appendChild(userDiv);

  const payload = {
    content: text,
    model_override: {
      provider_id: el("providerSelect").value || null,
      model_name: el("modelSelect").value || null,
      temperature: Number(el("tempSlider").value),
      max_tokens: Number(el("maxTokensInput").value),
    },
    attached_resources: state.pendingResources,
    attachments: state.pendingAttachments,
  };
  state.pendingAttachments = [];
  state.pendingResources = [];
  el("attachedChips").style.display = "none";

  await runStream(`/conversations/${state.activeConvId}/messages`, payload);
}

async function selectConversation(id) {
  state.activeConvId = id;
  await refreshAll();
}

function bindEvents() {
  el("modalCloseBtn").onclick = closeModal;
  el("newChatBtn").onclick = createNewChat;
  el("providerSelect").onchange = syncModelDropdown;
  el("tempSlider").oninput = () => (el("tempVal").textContent = el("tempSlider").value);
  el("convSearchInput").oninput = () => refreshAll();
  el("sendBtn").onclick = sendMessage;
  el("stopBtn").onclick = async () => {
    if (state.activeConvId) {
      await apiRequest(`/conversations/${state.activeConvId}/stop`, { method: "POST" });
    }
    if (state.abortController) state.abortController.abort();
  };
  el("regenerateBtn").onclick = async () => {
    if (state.activeConvId) {
      await runStream(`/conversations/${state.activeConvId}/regenerate`, null);
    }
  };
  el("exportMdBtn").onclick = () => {
    if (state.activeConvId) window.open(`/api/v1/conversations/${state.activeConvId}/export?format=md`, "_blank");
  };
  el("exportJsonBtn").onclick = () => {
    if (state.activeConvId) window.open(`/api/v1/conversations/${state.activeConvId}/export?format=json`, "_blank");
  };

  el("chatInput").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      sendMessage();
    }
  });
  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
      e.preventDefault();
      createNewChat();
    } else if (e.key === "Escape" && state.abortController) {
      el("stopBtn").click();
    }
  });

  el("themeToggleBtn").onclick = () => {
    const cur = document.documentElement.getAttribute("data-theme");
    document.documentElement.setAttribute("data-theme", cur === "light" ? "dark" : "light");
  };

  el("fileInput").onchange = async (e) => {
    for (const file of e.target.files) {
      if (file.type.startsWith("image/")) {
        const b64 = await new Promise((res) => {
          const reader = new FileReader();
          reader.onload = () => res(String(reader.result).split(",")[1]);
          reader.readAsDataURL(file);
        });
        state.pendingAttachments.push({ filename: file.name, mime_type: file.type, content_base64: b64 });
      } else {
        const text = await file.text();
        state.pendingAttachments.push({ filename: file.name, mime_type: file.type || "text/plain", extracted_text: text.slice(0, 20000) });
      }
    }
    el("attachedChips").style.display = "inline-block";
    el("attachedChips").textContent = `첨부 ${state.pendingAttachments.length}개`;
  };

  el("attachResourceBtn").onclick = async () => {
    const resources = await apiRequest("/mcp/resources");
    if (!resources.length) return alert("등록된 MCP Resource가 없습니다.");
    const listHtml = resources
      .map((r, i) => `<button class="res-pick" data-idx="${i}" style="text-align:left;width:100%;margin-bottom:6px;">[${r.server_id}] ${r.uri}</button>`)
      .join("");
    openModal("MCP Resource 첨부", listHtml);
    el("modalBody").querySelectorAll(".res-pick").forEach((btn) => {
      btn.onclick = () => {
        const r = resources[Number(btn.dataset.idx)];
        state.pendingResources.push({ server_id: r.server_id, uri: r.uri });
        el("attachedChips").style.display = "inline-block";
        el("attachedChips").textContent = `리소스 ${state.pendingResources.length}개`;
        closeModal();
      };
    });
  };

  el("insertPromptBtn").onclick = async () => {
    const prompts = await apiRequest("/mcp/prompts");
    if (!prompts.length) return alert("등록된 MCP Prompt가 없습니다.");
    const html = prompts
      .map((p, i) => `<button class="pmt-pick" data-idx="${i}" style="text-align:left;width:100%;margin-bottom:6px;">/${p.name} — ${p.description}</button>`)
      .join("");
    openModal("MCP Prompt 템플릿", html);
    el("modalBody").querySelectorAll(".pmt-pick").forEach((btn) => {
      btn.onclick = async () => {
        const p = prompts[Number(btn.dataset.idx)];
        const res = await apiRequest("/mcp/prompts/render", {
          method: "POST",
          body: JSON.stringify({ server_id: p.server_id, name: p.name, arguments: {} }),
        });
        el("chatInput").value = res.rendered;
        closeModal();
      };
    });
  };

  el("playgroundRunBtn").onclick = async () => {
    const tool = el("playgroundToolSelect").value;
    let args = {};
    try {
      args = JSON.parse(el("playgroundArgs").value || "{}");
    } catch {
      return alert("유효한 JSON 인자를 입력하세요.");
    }
    const res = await apiRequest("/mcp/tools/execute", {
      method: "POST",
      body: JSON.stringify({ namespaced_tool: tool, arguments: args }),
    });
    el("playgroundOutput").style.display = "block";
    el("playgroundOutput").textContent = JSON.stringify(res, null, 2);
  };

  el("openProvidersBtn").onclick = async () => {
    const disc = await apiRequest("/providers/local/discover");
    const discoveredHtml = (disc.discovered || []).length
      ? disc.discovered
          .map(
            (d) =>
              `<div class="section-card"><strong>${d.label}</strong> (${d.base_url})<br/><small>모델: ${(d.models || []).join(", ") || "없음"}</small><button class="small add-disc-btn" data-url="${d.base_url}" data-type="${d.provider_type}" data-label="${d.label}" data-models='${JSON.stringify(d.models || [])}'>이 로컬 런타임 추가</button></div>`
          )
          .join("")
      : `<p style="color:var(--text-secondary);">실행 중인 로컬 LLM(Ollama/LM Studio/vLLM)이 탐지되지 않았습니다.</p>`;

    openModal(
      "LLM 프로바이더 & 로컬 런타임 자동 탐지",
      `
      <div><strong>탐지된 로컬 LLM</strong>${discoveredHtml}</div>
      <hr/>
      <form id="addProvForm" style="display:flex;flex-direction:column;gap:8px;">
        <strong>새 프로바이더 직접 등록</strong>
        <input name="name" placeholder="표시 이름 (예: LM Studio)" required />
        <select name="provider_type">
          <option value="openai_compat">OpenAI 호환 (OpenAI / LM Studio / vLLM / llama.cpp)</option>
          <option value="ollama">Ollama</option>
          <option value="anthropic">Anthropic</option>
          <option value="gemini">Google Gemini</option>
        </select>
        <input name="base_url" placeholder="Base URL (예: http://localhost:1234/v1)" />
        <input name="api_key" type="password" placeholder="API Key (로컬 LLM은 비워두세요)" />
        <input name="models" placeholder="모델 ID 쉼표 구분 (예: qwen2.5:7b, gpt-4.1)" />
        <label><input type="checkbox" name="is_local" /> 로컬 LLM ($0.00 비용 처리)</label>
        <button type="submit" class="primary">저장</button>
      </form>
      `
    );

    el("modalBody").querySelectorAll(".add-disc-btn").forEach((btn) => {
      btn.onclick = async () => {
        await apiRequest("/providers", {
          method: "POST",
          body: JSON.stringify({
            name: btn.dataset.label,
            provider_type: btn.dataset.type,
            base_url: btn.dataset.url,
            is_local: true,
            available_models: JSON.parse(btn.dataset.models || "[]"),
          }),
        });
        closeModal();
        await refreshAll();
      };
    });

    el("addProvForm").onsubmit = async (ev) => {
      ev.preventDefault();
      const fd = new FormData(ev.target);
      await apiRequest("/providers", {
        method: "POST",
        body: JSON.stringify({
          name: fd.get("name"),
          provider_type: fd.get("provider_type"),
          base_url: fd.get("base_url") || null,
          api_key: fd.get("api_key") || null,
          is_local: Boolean(fd.get("is_local")),
          available_models: String(fd.get("models") || "")
            .split(",")
            .map((s) => s.trim())
            .filter(Boolean),
        }),
      });
      closeModal();
      await refreshAll();
    };
  };

  el("openMetricsBtn").onclick = async () => {
    const m = await apiRequest("/metrics?range=7d");
    const byModelRows = (m.by_model || [])
      .map(
        (r) =>
          `<tr><td>${r.model}</td><td>${Number(r.total_tokens || 0).toLocaleString()}</td><td>${r.calls}회</td><td>$${Number(r.cost_usd || 0).toFixed(4)}</td></tr>`
      )
      .join("");
    const toolRows = (m.tools || [])
      .map(
        (t) =>
          `<tr><td><code>${t.tool}</code></td><td>${t.status}</td><td>${t.count}회</td><td>${t.avg_duration_ms}ms</td></tr>`
      )
      .join("");

    openModal(
      `최근 ${m.range_days || 7}일 사용량 & 비용 대시보드`,
      `
      <div class="usage-summary-grid">
        <div class="usage-stat"><div class="usage-stat-label">총 토큰</div><div class="usage-stat-value">${Number(m.total_tokens || 0).toLocaleString()}</div></div>
        <div class="usage-stat"><div class="usage-stat-label">입력 토큰</div><div class="usage-stat-value">${Number(m.prompt_tokens || 0).toLocaleString()}</div></div>
        <div class="usage-stat"><div class="usage-stat-label">출력 토큰</div><div class="usage-stat-value">${Number(m.completion_tokens || 0).toLocaleString()}</div></div>
        <div class="usage-stat"><div class="usage-stat-label">LLM 호출</div><div class="usage-stat-value">${Number(m.llm_calls || 0).toLocaleString()}회</div></div>
        <div class="usage-stat"><div class="usage-stat-label">예상 비용</div><div class="usage-stat-value">$${Number(m.estimated_cost_usd || 0).toFixed(4)}</div></div>
      </div>
      <div style="font-weight:600;margin:8px 0 4px;">모델별 사용량</div>
      <div class="md-table-wrap">
        <table class="md-table">
          <thead><tr><th>모델</th><th>총 토큰</th><th>호출 수</th><th>비용</th></tr></thead>
          <tbody>${byModelRows || '<tr><td colspan="4">기록 없음</td></tr>'}</tbody>
        </table>
      </div>
      <div style="font-weight:600;margin:12px 0 4px;">MCP 도구 실행 통계</div>
      <div class="md-table-wrap">
        <table class="md-table">
          <thead><tr><th>도구명</th><th>상태</th><th>횟수</th><th>평균 시간</th></tr></thead>
          <tbody>${toolRows || '<tr><td colspan="4">기록 없음</td></tr>'}</tbody>
        </table>
      </div>
      `
    );
  };

  el("addMcpBtn").onclick = () => {
    openModal(
      "MCP 서버 추가",
      `
      <form id="addMcpForm" style="display:flex;flex-direction:column;gap:8px;">
        <input name="id" placeholder="서버 ID (예: custom_tools)" required />
        <input name="display_name" placeholder="표시 이름" required />
        <select name="transport">
          <option value="stdio">stdio (로컬 Python/커맨드)</option>
          <option value="streamable_http">streamable_http</option>
          <option value="sse">sse</option>
        </select>
        <input name="command" placeholder="command (stdio: python)" value="python" />
        <input name="args" placeholder="args 쉼표 구분 (예: mcp_servers/workspace_fs.py)" />
        <input name="url" placeholder="URL (HTTP/SSE용)" />
        <button type="submit" class="primary">등록 및 연결</button>
      </form>
      `
    );
    el("addMcpForm").onsubmit = async (ev) => {
      ev.preventDefault();
      const fd = new FormData(ev.target);
      await apiRequest("/mcp/servers", {
        method: "POST",
        body: JSON.stringify({
          id: fd.get("id"),
          display_name: fd.get("display_name"),
          transport: fd.get("transport"),
          command: fd.get("command") || null,
          args: String(fd.get("args") || "")
            .split(",")
            .map((s) => s.trim())
            .filter(Boolean),
          url: fd.get("url") || null,
        }),
      });
      closeModal();
      await refreshAll();
    };
  };
}

bindEvents();
refreshAll();
