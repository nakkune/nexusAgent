import { apiRequest, streamSSE } from "/static/js/api_client.js";
import { createLiveAssistantRow, renderConversationMessages, renderDiffHtml, renderEmptyState } from "/static/js/chat_view.js";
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
  pendingSkills: [],
  skills: [],
  lastUsageByConv: {},
  activePlan: null,
  activeChanges: [],
  workspace: null,
  abortController: null,
};

function escapeHtml(text) {
  return String(text ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function renderPlanPanel(plan) {
  state.activePlan = plan || null;
  const panel = el("planPanel");
  const summary = el("planPanelSummary");
  const list = el("planStepsList");
  const steps = (plan && plan.steps) || [];
  if (!steps.length) {
    panel.style.display = "none";
    list.innerHTML = "";
    return;
  }
  const doneCount = steps.filter((s) => s.status === "completed").length;
  summary.textContent = `📋 Task Plan: ${plan.goal || "진행 중"} (${doneCount}/${steps.length} 완료)`;
  list.innerHTML = steps
    .map(
      (s) => `
      <div class="plan-step">
        <span class="step-status-badge step-status-${escapeHtml(s.status)}">${escapeHtml(s.status)}</span>
        <span>${escapeHtml(s.title)}</span>
      </div>`
    )
    .join("");
  panel.style.display = "block";
}

function renderChangesPanel(changes) {
  state.activeChanges = changes || [];
  const badge = el("changesCountBadge");
  const list = el("changesList");
  badge.textContent = String(state.activeChanges.length);
  if (!state.activeChanges.length) {
    list.innerHTML = `<div style="color:var(--text-secondary);font-size:12px;">아직 변경된 파일이 없습니다.</div>`;
    return;
  }
  list.innerHTML = state.activeChanges
    .map(
      (c) => `
      <div class="change-item" data-snap-id="${escapeHtml(c.id || c.snapshot_id)}">
        <div class="change-item-head">
          <span class="change-path" title="${escapeHtml(c.rel_path)}">${escapeHtml(c.rel_path)}</span>
          <span class="diff-stat-add">+${Number(c.additions || 0)}</span>
          <span class="diff-stat-del">-${Number(c.deletions || 0)}</span>
          ${
            c.is_rolled_back
              ? `<span class="badge">복원됨</span>`
              : `<button class="small rollback-btn" data-snap-id="${escapeHtml(c.id || c.snapshot_id)}">Rollback</button>`
          }
        </div>
        <details style="margin-top:4px;">
          <summary style="cursor:pointer;color:var(--text-secondary);">${escapeHtml(c.operation || "edit")} diff 보기</summary>
          ${renderDiffHtml(c.unified_diff || "")}
        </details>
      </div>`
    )
    .join("");

  list.querySelectorAll(".rollback-btn").forEach((btn) => {
    btn.onclick = async () => {
      if (!state.activeConvId) return;
      const snapId = btn.dataset.snapId;
      if (!confirm("이 변경 사항을 수정 이전 상태로 복원할까요?")) return;
      await apiRequest(`/conversations/${state.activeConvId}/changes/${snapId}/rollback`, { method: "POST" });
      await loadActiveConversation();
    };
  });
}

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
  const [convs, presets, providers, servers, tools, metrics, wsState, skillsRes] = await Promise.all([
    apiRequest(`/conversations?q=${encodeURIComponent(el("convSearchInput").value || "")}`),
    apiRequest("/presets"),
    apiRequest("/providers"),
    apiRequest("/mcp/servers"),
    apiRequest("/mcp/tools"),
    apiRequest("/metrics?range=7d"),
    apiRequest("/workspace").catch(() => null),
    apiRequest("/skills").catch(() => ({ skills: [] })),
  ]);
  state.conversations = convs;
  state.presets = presets;
  state.providers = providers;
  state.mcpServers = servers;
  state.tools = tools;
  state.skills = (skillsRes && skillsRes.skills) || [];
  const skillsBtn = el("openSkillsBtn");
  if (skillsBtn) {
    const enabledCount = state.skills.filter((s) => s.enabled).length;
    skillsBtn.textContent = `🧩 Skills (${enabledCount})`;
    skillsBtn.title = `Skills (SKILL.md) 관리 — 활성 ${enabledCount}개 / 전체 ${state.skills.length}개`;
  }
  if (wsState) {
    state.workspace = wsState;
    const wsBtn = el("openWorkspaceBtn");
    if (wsBtn) {
      const sbxMode = (wsState.sandbox && wsState.sandbox.mode) || "local";
      const icon = sbxMode === "local" ? "📁" : "🐳";
      wsBtn.textContent = `${icon} ${wsState.name || "Workspace"}`;
      wsBtn.title = `현재 작업공간: ${wsState.workspace_root || ""} | 샌드박스: ${sbxMode} (클릭하여 변경)`;
    }
  }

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
    renderPlanPanel(null);
    renderChangesPanel([]);
    renderEmptyState(el("messagesArea"), state.presets, (sample) => {
      el("chatInput").value = sample;
      sendMessage();
    });
    return;
  }
  const conv = await apiRequest(`/conversations/${state.activeConvId}`);
  el("activeConvTitle").textContent = conv.title;
  if (el("approvalModeSelect")) {
    el("approvalModeSelect").value = conv.approval_mode || "suggest";
  }
  renderPlanPanel(conv.plan || null);
  renderChangesPanel(conv.file_snapshots || []);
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
      approval_mode: el("approvalModeSelect") ? el("approvalModeSelect").value : "suggest",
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
        } else if (evName === "plan_update") {
          renderPlanPanel(data);
        } else if (evName === "file_diff") {
          live.addFileDiff(data);
          renderChangesPanel([...state.activeChanges, { ...data, id: data.snapshot_id }]);
        } else if (evName === "subagent_start") {
          live.addSubagentStart(data);
        } else if (evName === "subagent_result") {
          live.updateSubagentResult(data);
        } else if (evName === "skill_loaded") {
          live.addSkillLoaded(data);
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

function renderAttachmentPreviews() {
  const bar = el("attachmentPreviewBar");
  const chip = el("attachedChips");
  if (!bar) return;

  const attCount = state.pendingAttachments.length;
  const resCount = state.pendingResources.length;
  const skillCount = state.pendingSkills.length;
  if (attCount === 0 && resCount === 0 && skillCount === 0) {
    bar.style.display = "none";
    bar.innerHTML = "";
    chip.style.display = "none";
    return;
  }

  chip.style.display = "inline-block";
  const parts = [];
  if (attCount) parts.push(`첨부 ${attCount}개`);
  if (resCount) parts.push(`리소스 ${resCount}개`);
  if (skillCount) parts.push(`Skill ${skillCount}개`);
  chip.textContent = parts.join(" · ");

  if (attCount === 0 && skillCount === 0) {
    bar.style.display = "none";
    bar.innerHTML = "";
    return;
  }

  const hasImage = state.pendingAttachments.some((a) => a.content_base64 && String(a.mime_type || "").startsWith("image/"));
  const skillChipsHtml = state.pendingSkills
    .map(
      (sname, idx) =>
        `<div class="skill-chip"><span>🧩 ${escapeHtml(sname)}</span><button class="att-remove-btn skill-remove-btn" data-skill-idx="${idx}" title="Skill 해제">×</button></div>`
    )
    .join("");
  bar.innerHTML =
    skillChipsHtml +
    state.pendingAttachments
      .map((att, idx) => {
        const isImg = att.content_base64 && String(att.mime_type || "").startsWith("image/");
        const thumb = isImg
          ? `<img class="att-preview-thumb" src="data:${escapeHtml(att.mime_type)};base64,${att.content_base64}" alt="${escapeHtml(att.filename)}" />`
          : `<span>📄</span>`;
        return `<div class="att-preview-item">${thumb}<span>${escapeHtml(att.filename || "file")}</span><button class="att-remove-btn" data-att-idx="${idx}" title="제거">×</button></div>`;
      })
      .join("") +
    (hasImage ? `<button id="quickExplainImgBtn" class="primary small">✨ 바로 설명 요청</button>` : "");
  bar.style.display = "flex";

  bar.querySelectorAll(".skill-remove-btn").forEach((btn) => {
    btn.onclick = () => {
      state.pendingSkills.splice(Number(btn.dataset.skillIdx), 1);
      renderAttachmentPreviews();
    };
  });
  bar.querySelectorAll(".att-remove-btn[data-att-idx]").forEach((btn) => {
    btn.onclick = () => {
      state.pendingAttachments.splice(Number(btn.dataset.attIdx), 1);
      renderAttachmentPreviews();
    };
  });
  const quickBtn = el("quickExplainImgBtn");
  if (quickBtn) {
    quickBtn.onclick = () => {
      if (!el("chatInput").value.trim()) {
        el("chatInput").value = "이 캡쳐 화면이 어떤 이미지인지 주요 UI 요소와 내용을 자세히 설명해줘";
      }
      sendMessage();
    };
  }
}

async function captureScreenToAttachment() {
  let captured = false;
  if (navigator.mediaDevices && navigator.mediaDevices.getDisplayMedia) {
    let stream = null;
    try {
      stream = await navigator.mediaDevices.getDisplayMedia({
        video: { cursor: "always" },
        audio: false,
      });
      const video = document.createElement("video");
      video.srcObject = stream;
      video.muted = true;
      await new Promise((resolve, reject) => {
        video.onloadedmetadata = () => resolve();
        video.onerror = reject;
      });
      await video.play();
      const maxW = 1600;
      const scale = video.videoWidth > maxW ? maxW / video.videoWidth : 1;
      const canvas = document.createElement("canvas");
      canvas.width = Math.max(1, Math.round(video.videoWidth * scale));
      canvas.height = Math.max(1, Math.round(video.videoHeight * scale));
      const ctx = canvas.getContext("2d");
      ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
      const dataUrl = canvas.toDataURL("image/png");
      const b64 = dataUrl.split(",")[1];
      const ts = new Date().toISOString().replace(/[:.]/g, "-").slice(0, 19);
      state.pendingAttachments.push({
        filename: `capture_${ts}.png`,
        mime_type: "image/png",
        content_base64: b64,
      });
      captured = true;
    } catch (err) {
      if (err && (err.name === "NotAllowedError" || err.name === "AbortError")) {
        return;
      }
      console.warn("[NexusAgent] 브라우저 화면 공유 캡쳐 실패, 서버 캡쳐로 폴백:", err);
    } finally {
      if (stream) {
        for (const track of stream.getTracks()) {
          track.stop();
        }
      }
    }
  }

  if (!captured) {
    el("sidebarStatus").textContent = "서버 화면 캡쳐 중...";
    const res = await apiRequest("/workspace/screenshots/capture", {
      method: "POST",
      body: JSON.stringify({ fallback_url: window.location.origin }),
    });
    if (res && res.content_base64) {
      state.pendingAttachments.push({
        filename: res.filename || "screen_capture.png",
        mime_type: res.mime_type || "image/png",
        content_base64: res.content_base64,
      });
      captured = true;
    }
    el("sidebarStatus").textContent = "준비됨";
  }

  if (captured) {
    renderAttachmentPreviews();
    if (!el("chatInput").value.trim()) {
      el("chatInput").value = "이 캡쳐 화면이 어떤 이미지인지 주요 요소와 내용을 상세히 설명해줘";
    }
    el("chatInput").focus();
  }
}

async function blobToBase64(blob) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(",")[1]);
    reader.onerror = reject;
    reader.readAsDataURL(blob);
  });
}

async function imageBlobToAttachment(blob, filenamePrefix = "pasted") {
  const rawName = blob.name || "";
  const ts = new Date().toISOString().replace(/[:.]/g, "-").slice(0, 19);
  const ext = blob.type === "image/jpeg" ? "jpg" : blob.type === "image/webp" ? "webp" : "png";
  const filename = rawName && rawName !== "image.png" ? rawName : `${filenamePrefix}_${ts}.${ext}`;
  const maxW = 1600;

  try {
    if (typeof createImageBitmap === "function") {
      const bmp = await createImageBitmap(blob);
      if (bmp.width > maxW) {
        const scale = maxW / bmp.width;
        const canvas = document.createElement("canvas");
        canvas.width = maxW;
        canvas.height = Math.max(1, Math.round(bmp.height * scale));
        const ctx = canvas.getContext("2d");
        ctx.drawImage(bmp, 0, 0, canvas.width, canvas.height);
        bmp.close?.();
        const b64 = canvas.toDataURL("image/png").split(",")[1];
        return { filename: filename.replace(/\.\w+$/, ".png"), mime_type: "image/png", content_base64: b64 };
      }
      bmp.close?.();
    }
  } catch (err) {
    console.warn("[NexusAgent] 이미지 리사이즈 건너뜀:", err);
  }

  const b64 = await blobToBase64(blob);
  return { filename, mime_type: blob.type || "image/png", content_base64: b64 };
}

async function handleImageFiles(files, source = "paste") {
  if (!files || !files.length) return;
  for (const file of files) {
    const att = await imageBlobToAttachment(file, source === "drop" ? "dropped" : "pasted");
    state.pendingAttachments.push(att);
  }
  renderAttachmentPreviews();

  const autoExplain = el("autoExplainPasteChk") ? el("autoExplainPasteChk").checked : true;
  const isEmptyInput = !el("chatInput").value.trim();
  if (source === "paste" && autoExplain && isEmptyInput && !state.abortController) {
    el("chatInput").value = "붙여넣은 캡쳐 화면이 어떤 이미지인지 주요 UI 요소, 텍스트, 내용을 한국어로 상세히 설명해줘";
    await sendMessage();
    return;
  }
  if (isEmptyInput) {
    el("chatInput").focus();
  }
}

async function sendMessage() {
  let text = el("chatInput").value.trim();
  const hasImage = state.pendingAttachments.some((a) => a.content_base64 && String(a.mime_type || "").startsWith("image/"));
  if (!text && hasImage) {
    text = "이 캡쳐 화면이 어떤 이미지인지 주요 UI 요소, 텍스트, 내용을 한국어로 상세히 설명해줘";
  }
  if (!text) return;
  if (!state.activeConvId) {
    await createNewChat();
  }
  el("chatInput").value = "";

  const pendingAttsCopy = [...state.pendingAttachments];
  const userDiv = document.createElement("div");
  userDiv.className = "msg-row user";
  userDiv.innerHTML = `<div class="msg-meta"><span>👤 User</span></div><div class="msg-bubble"></div>`;
  const bubble = userDiv.querySelector(".msg-bubble");
  bubble.textContent = text;
  if (pendingAttsCopy.length) {
    const attWrap = document.createElement("div");
    attWrap.className = "chat-img-wrap";
    for (const att of pendingAttsCopy) {
      if (att.content_base64 && String(att.mime_type || "").startsWith("image/")) {
        const img = document.createElement("img");
        img.className = "chat-screenshot-img";
        img.src = `data:${att.mime_type};base64,${att.content_base64}`;
        img.alt = att.filename || "attached image";
        attWrap.appendChild(img);
      }
    }
    if (attWrap.children.length) bubble.appendChild(attWrap);
  }
  const empty = el("messagesArea").querySelector(".empty-state");
  if (empty) el("messagesArea").innerHTML = "";
  el("messagesArea").appendChild(userDiv);

  const payload = {
    content: text,
    approval_mode: el("approvalModeSelect") ? el("approvalModeSelect").value : "suggest",
    model_override: {
      provider_id: el("providerSelect").value || null,
      model_name: el("modelSelect").value || null,
      temperature: Number(el("tempSlider").value),
      max_tokens: Number(el("maxTokensInput").value),
    },
    attached_resources: state.pendingResources,
    attachments: pendingAttsCopy,
    selected_skills: [...state.pendingSkills],
  };
  state.pendingAttachments = [];
  state.pendingResources = [];
  state.pendingSkills = [];
  renderAttachmentPreviews();

  await runStream(`/conversations/${state.activeConvId}/messages`, payload);
}

async function selectConversation(id) {
  state.activeConvId = id;
  await refreshAll();
}

function applyPanelLayout(leftCollapsed, rightCollapsed) {
  const grid = el("workspaceGrid");
  const leftBtn = el("toggleSidebarBtn");
  const rightBtn = el("toggleInspectorBtn");
  if (!grid) return;

  grid.classList.toggle("left-collapsed", Boolean(leftCollapsed));
  grid.classList.toggle("right-collapsed", Boolean(rightCollapsed));

  if (leftBtn) {
    leftBtn.textContent = leftCollapsed ? "▶ 목록" : "◀ 목록";
    leftBtn.classList.toggle("is-collapsed", Boolean(leftCollapsed));
    leftBtn.setAttribute("aria-expanded", String(!leftCollapsed));
  }
  if (rightBtn) {
    rightBtn.textContent = rightCollapsed ? "◀ 패널" : "패널 ▶";
    rightBtn.classList.toggle("is-collapsed", Boolean(rightCollapsed));
    rightBtn.setAttribute("aria-expanded", String(!rightCollapsed));
  }
  try {
    localStorage.setItem("nexus_left_collapsed", leftCollapsed ? "1" : "0");
    localStorage.setItem("nexus_right_collapsed", rightCollapsed ? "1" : "0");
  } catch (_) {}
}

function togglePanel(side) {
  const grid = el("workspaceGrid");
  if (!grid) return;
  const curLeft = grid.classList.contains("left-collapsed");
  const curRight = grid.classList.contains("right-collapsed");
  if (side === "left") {
    applyPanelLayout(!curLeft, curRight);
  } else {
    applyPanelLayout(curLeft, !curRight);
  }
}

async function openWorkspaceModal(statusText = "", statusIsError = false) {
  const [ws, sbx] = await Promise.all([
    apiRequest("/workspace"),
    apiRequest("/workspace/sandbox").catch(() => null),
  ]);
  state.workspace = ws;
  const ctx = ws.context || {};
  const recent = ws.recent_workspaces || [];
  const boundServers = (ws.workspace_servers || []).join(", ") || "없음";
  const sbxMode = (sbx && sbx.mode) || (ws.sandbox && ws.sandbox.mode) || "local";
  const dockerBadge = sbx
    ? sbx.docker_available
      ? `<span class="ws-tag agents">🟢 Docker v${escapeHtml(sbx.docker_version || "")}</span> ${sbx.image_present ? `<span class="ws-tag git">이미지 준비됨</span>` : `<span class="ws-tag">이미지 pull 필요</span>`}`
      : `<span class="ws-tag">⚪ Docker 미실행</span>`
    : "";

  const recentHtml = recent
    .map(
      (r) => `
      <button type="button" class="ws-dir-item ws-recent-btn" data-path="${escapeHtml(r)}">
        <span class="change-path" title="${escapeHtml(r)}">${r === ws.workspace_root ? "✅ " : "📂 "}${escapeHtml(r)}</span>
        ${r === ws.default_workspace ? `<span class="ws-tag">기본</span>` : ""}
      </button>`
    )
    .join("");

  openModal(
    "작업공간 (Workspace) 전환 & Docker 샌드박스",
    `
    <div style="display:flex;flex-direction:column;gap:10px;font-size:13px;">
      <div>
        <strong>현재 작업공간:</strong> <code>${escapeHtml(ws.workspace_root || "")}</code>
        <div style="font-size:11px;color:var(--text-secondary);margin-top:2px;">연동 MCP 서버: ${escapeHtml(boundServers)}</div>
      </div>

      <div class="ws-switch-row">
        <input id="wsPathInput" type="text" value="${escapeHtml(ws.workspace_root || "")}" placeholder="예: D:\\my_project" />
        <button id="wsApplyBtn" class="primary small">작업공간 변경</button>
        <button id="wsResetBtn" class="small" title="기본 workspace 폴더로 복원">기본 복원</button>
      </div>
      <div id="wsStatusMsg" class="ws-status-msg" style="${statusIsError ? "color:#f87171;" : ""}">${escapeHtml(statusText)}</div>

      <div class="ws-browser-box">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;flex-wrap:wrap;">
          <strong>🐳 code_exec 샌드박스 (Level 2 Docker 격리)</strong>
          <div style="display:flex;gap:4px;align-items:center;">${dockerBadge}</div>
        </div>
        <div style="font-size:11px;color:var(--text-secondary);font-family:var(--font-mono);">
          마운트: ${escapeHtml(ws.workspace_root || "")} → /workspace:rw
        </div>
        ${sbx && !sbx.docker_available && sbx.docker_error ? `<div style="font-size:11px;color:#fbbf24;">${escapeHtml(sbx.docker_error)}</div>` : ""}
        <div class="ws-sandbox-grid">
          <label>실행 모드
            <select id="sbxModeSelect">
              <option value="local" ${sbxMode === "local" ? "selected" : ""}>local (로컬 프로세스)</option>
              <option value="auto" ${sbxMode === "auto" ? "selected" : ""}>auto (Docker 우선 · 자동 폴백)</option>
              <option value="docker" ${sbxMode === "docker" ? "selected" : ""}>docker (강제 컨테이너 격리)</option>
            </select>
          </label>
          <label>Docker 이미지
            <input id="sbxImageInput" type="text" value="${escapeHtml((sbx && sbx.docker_image) || "python:3.12-slim")}" />
          </label>
          <label>네트워크
            <select id="sbxNetSelect">
              <option value="none" ${((sbx && sbx.docker_network) || "none") === "none" ? "selected" : ""}>none (완전 차단)</option>
              <option value="bridge" ${((sbx && sbx.docker_network) || "none") === "bridge" ? "selected" : ""}>bridge (허용)</option>
            </select>
          </label>
          <label>메모리 / CPU
            <div style="display:flex;gap:4px;">
              <input id="sbxMemInput" type="text" style="flex:1;" value="${escapeHtml((sbx && sbx.docker_memory) || "1024m")}" />
              <input id="sbxCpuInput" type="number" step="0.5" min="0.25" max="16" style="width:68px;" value="${escapeHtml(String((sbx && sbx.docker_cpus) ?? 2))}" />
            </div>
          </label>
        </div>
        <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;">
          <label style="font-size:12px;display:inline-flex;align-items:center;gap:4px;">
            <input id="sbxReadOnlyChk" type="checkbox" ${!sbx || sbx.docker_readonly_root !== false ? "checked" : ""} />
            루트 파일시스템 읽기 전용 (--read-only)
          </label>
          <button id="sbxSaveBtn" type="button" class="small primary">샌드박스 설정 적용</button>
        </div>
      </div>

      <div id="wsBrowserBox" class="ws-browser-box">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;">
          <strong>폴더 탐색기</strong>
          <div style="display:flex;gap:6px;">
            <button id="wsUpBtn" type="button" class="small">⬆ 상위 폴더</button>
            <button id="wsSelectCurrentBtn" type="button" class="primary small">✔ 이 폴더 선택</button>
          </div>
        </div>
        <div id="wsDriveChips" class="ws-drive-chips"></div>
        <div id="wsBrowsePath" style="font-family:var(--font-mono);font-size:11px;color:var(--text-secondary);word-break:break-all;"></div>
        <div id="wsDirList" class="ws-dir-list">불러오는 중...</div>
      </div>

      ${recent.length ? `<div><strong>최근 사용한 작업공간</strong><div class="ws-recent-list" style="margin-top:4px;">${recentHtml}</div></div>` : ""}

      <hr style="border-color:var(--border-color);width:100%;" />
      <div><strong>AGENTS.md:</strong> ${ctx.agents_md_path ? `<code>${escapeHtml(ctx.agents_md_path)}</code> 로드됨` : "없음 (작업공간 루트에 AGENTS.md를 두면 자동 주입됩니다)"}</div>
      ${ctx.agents_md_content ? `<details><summary><strong>AGENTS.md 내용</strong></summary><pre style="max-height:140px;overflow:auto;">${escapeHtml(ctx.agents_md_content)}</pre></details>` : ""}
      ${ctx.git_summary ? `<details open><summary><strong>Git Status</strong></summary><pre style="max-height:100px;overflow:auto;">${escapeHtml(ctx.git_summary)}</pre></details>` : ""}
      <details><summary><strong>Directory Overview</strong></summary><pre style="max-height:180px;overflow:auto;">${escapeHtml(ctx.tree_preview || "")}</pre></details>
    </div>
    `
  );

  let browsedPath = ws.workspace_root || "";
  let browsedParent = null;

  const setStatus = (msg, isErr = false) => {
    const sEl = el("wsStatusMsg");
    if (!sEl) return;
    sEl.textContent = msg;
    sEl.style.color = isErr ? "#f87171" : "var(--text-secondary)";
  };

  const performSwitch = async (targetPath) => {
    const cleaned = String(targetPath || "").trim();
    if (!cleaned) return setStatus("경로를 입력해 주세요.", true);
    setStatus("작업공간 전환 및 FastMCP 서버 재연결 중...");
    try {
      const res = await apiRequest("/workspace/switch", {
        method: "POST",
        body: JSON.stringify({
          path: cleaned,
          conversation_id: state.activeConvId || null,
        }),
      });
      await refreshAll(true);
      await openWorkspaceModal(
        `✔ 전환 완료: ${res.workspace_root} (재연결 MCP: ${(res.reconnected_servers || []).length}개)`,
        false
      );
    } catch (err) {
      setStatus(`전환 실패: ${err.message || err}`, true);
    }
  };

  const loadBrowse = async (targetPath) => {
    const listEl = el("wsDirList");
    if (listEl) listEl.textContent = "탐색 중...";
    try {
      const q = targetPath ? `?path=${encodeURIComponent(targetPath)}` : "";
      const data = await apiRequest(`/workspace/browse${q}`);
      browsedPath = data.current_path;
      browsedParent = data.parent_path;
      if (el("wsBrowsePath")) el("wsBrowsePath").textContent = browsedPath;
      if (el("wsUpBtn")) el("wsUpBtn").disabled = !browsedParent;

      const drives = data.drives || [];
      const driveBox = el("wsDriveChips");
      if (driveBox) {
        driveBox.innerHTML = drives
          .map((d) => `<button type="button" class="small ws-drive-btn" data-path="${escapeHtml(d)}">${escapeHtml(d)}</button>`)
          .join("");
        driveBox.querySelectorAll(".ws-drive-btn").forEach((b) => {
          b.onclick = () => loadBrowse(b.dataset.path);
        });
      }

      const dirs = data.directories || [];
      if (listEl) {
        if (!dirs.length) {
          listEl.innerHTML = `<div style="font-size:12px;color:var(--text-secondary);padding:6px;">하위 폴더가 없습니다.</div>`;
        } else {
          listEl.innerHTML = dirs
            .map(
              (d) => `
              <button type="button" class="ws-dir-item ws-subdir-btn" data-path="${escapeHtml(d.path)}">
                <span>📁 ${escapeHtml(d.name)}</span>
                <span style="display:flex;gap:4px;">
                  ${d.has_git ? `<span class="ws-tag git">git</span>` : ""}
                  ${d.has_agents_md ? `<span class="ws-tag agents">AGENTS</span>` : ""}
                </span>
              </button>`
            )
            .join("");
          listEl.querySelectorAll(".ws-subdir-btn").forEach((b) => {
            b.onclick = () => loadBrowse(b.dataset.path);
          });
        }
      }
    } catch (err) {
      if (listEl) listEl.innerHTML = `<div style="font-size:12px;color:#f87171;padding:6px;">${escapeHtml(err.message || err)}</div>`;
    }
  };

  if (el("wsApplyBtn")) el("wsApplyBtn").onclick = () => performSwitch(el("wsPathInput").value);
  if (el("sbxSaveBtn")) {
    el("sbxSaveBtn").onclick = async () => {
      setStatus("샌드박스 설정 저장 및 code_exec 재연결 중...");
      try {
        const updated = await apiRequest("/workspace/sandbox", {
          method: "POST",
          body: JSON.stringify({
            mode: el("sbxModeSelect").value,
            docker_image: el("sbxImageInput").value.trim(),
            docker_network: el("sbxNetSelect").value,
            docker_memory: el("sbxMemInput").value.trim(),
            docker_cpus: Number(el("sbxCpuInput").value),
            docker_readonly_root: el("sbxReadOnlyChk").checked,
          }),
        });
        await refreshAll(true);
        await openWorkspaceModal(
          `✔ 샌드박스 설정 적용됨: mode=${updated.mode} (실효 백엔드: ${updated.effective_backend})`,
          false
        );
      } catch (err) {
        setStatus(`샌드박스 설정 실패: ${err.message || err}`, true);
      }
    };
  }
  if (el("wsPathInput")) {
    el("wsPathInput").addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        performSwitch(el("wsPathInput").value);
      }
    });
  }
  if (el("wsResetBtn")) el("wsResetBtn").onclick = () => performSwitch(ws.default_workspace);
  if (el("wsUpBtn")) el("wsUpBtn").onclick = () => browsedParent && loadBrowse(browsedParent);
  if (el("wsSelectCurrentBtn")) el("wsSelectCurrentBtn").onclick = () => performSwitch(browsedPath);
  el("modalBody").querySelectorAll(".ws-recent-btn").forEach((btn) => {
    btn.onclick = () => performSwitch(btn.dataset.path);
  });

  await loadBrowse(ws.workspace_root);
}

const DEFAULT_SKILL_BODY_TEMPLATE = `# Skill Title

이 Skill이 언제 사용되어야 하는지 간단히 설명합니다.

## 절차
1. 먼저 관련 파일과 현재 상태를 확인합니다.
2. 규칙에 맞춰 최소 범위로 수정합니다.
3. 테스트와 정적 검사를 실행해 검증합니다.
`;

async function openSkillsModal(editTarget = null, statusText = "", statusIsError = false) {
  const res = await apiRequest("/skills").catch(() => ({ workspace_root: "", skills: [] }));
  state.skills = res.skills || [];
  const wsRoot = res.workspace_root || (state.workspace && state.workspace.workspace_root) || "";

  let editorSkill = null;
  if (editTarget && editTarget !== "__new__") {
    try {
      editorSkill = await apiRequest(
        `/skills/${encodeURIComponent(editTarget.name)}?scope=${encodeURIComponent(editTarget.scope)}`
      );
    } catch (err) {
      statusText = `Skill 로드 실패: ${err.message || err}`;
      statusIsError = true;
    }
  } else if (editTarget === "__new__") {
    editorSkill = {
      name: "",
      scope: "workspace",
      description: "",
      tags: [],
      enabled: true,
      body: DEFAULT_SKILL_BODY_TEMPLATE,
      isNew: true,
    };
  }

  const listHtml = state.skills.length
    ? state.skills
        .map((s) => {
          const tagsHtml = (s.tags || [])
            .map((t) => `<span class="skill-badge">${escapeHtml(t)}</span>`)
            .join("");
          const compCount = (s.companion_files || []).length;
          return `
          <div class="skill-card ${s.enabled ? "" : "is-disabled"}">
            <div class="skill-card-head">
              <div class="skill-card-title">
                <span>🧩 ${escapeHtml(s.name)}</span>
                <span class="skill-badge ${escapeHtml(s.scope)}">${escapeHtml(s.scope)}</span>
                ${s.overrides_global ? `<span class="skill-badge source">전역 재정의</span>` : ""}
                ${s.enabled ? "" : `<span class="skill-badge disabled">비활성</span>`}
              </div>
              <div class="skill-card-actions">
                ${
                  s.enabled
                    ? `<button type="button" class="small primary skill-apply-btn" data-name="${escapeHtml(s.name)}">채팅에 적용</button>`
                    : ""
                }
                <button type="button" class="small skill-edit-btn" data-name="${escapeHtml(s.name)}" data-scope="${escapeHtml(s.scope)}">편집</button>
                <button type="button" class="small danger skill-del-btn" data-name="${escapeHtml(s.name)}" data-scope="${escapeHtml(s.scope)}">삭제</button>
              </div>
            </div>
            <div style="font-size:12px;color:var(--text-secondary);">${escapeHtml(s.description || "(설명 없음)")}</div>
            <div class="skill-tags">
              ${tagsHtml}
              <span class="skill-badge">${Number(s.char_count || 0).toLocaleString()}자</span>
              ${compCount ? `<span class="skill-badge">참고파일 ${compCount}개</span>` : ""}
            </div>
          </div>`;
        })
        .join("")
    : `<div style="color:var(--text-secondary);font-size:12px;padding:8px;">등록된 Skill이 없습니다. "+ 새 Skill 만들기"로 추가하세요.</div>`;

  const editorHtml = editorSkill
    ? `
    <form id="skillEditorForm" class="skill-editor-form">
      <strong>${editorSkill.isNew ? "새 Skill 만들기" : `Skill 편집: ${escapeHtml(editorSkill.name)} (${escapeHtml(editorSkill.scope)})`}</strong>
      <div class="skill-editor-grid">
        <label>이름 (slug: 소문자/숫자/-/_)
          <input id="skNameInput" type="text" value="${escapeHtml(editorSkill.name)}" placeholder="예: deploy-checklist" ${editorSkill.isNew ? "" : "readonly"} required />
        </label>
        <label>저장 범위 (Scope)
          <select id="skScopeSelect" ${editorSkill.isNew ? "" : "disabled"}>
            <option value="workspace" ${editorSkill.scope === "workspace" ? "selected" : ""}>workspace (현재 작업공간 전용)</option>
            <option value="global" ${editorSkill.scope === "global" ? "selected" : ""}>global (전체 공통)</option>
          </select>
        </label>
      </div>
      <label>설명 (Progressive Disclosure 카탈로그에 노출되는 1줄 요약)
        <input id="skDescInput" type="text" value="${escapeHtml(editorSkill.description || "")}" placeholder="언제 이 Skill을 로드해야 하는지 설명" />
      </label>
      <div class="skill-editor-grid">
        <label>태그 (쉼표 구분)
          <input id="skTagsInput" type="text" value="${escapeHtml((editorSkill.tags || []).join(", "))}" placeholder="backend, review, qa" />
        </label>
        <label style="flex-direction:row;align-items:center;gap:6px;margin-top:18px;color:var(--text-primary);">
          <input id="skEnabledChk" type="checkbox" ${editorSkill.enabled !== false ? "checked" : ""} />
          활성화 (에이전트 카탈로그에 노출)
        </label>
      </div>
      <label>SKILL.md 본문 (Markdown — 필요 시에만 LLM 컨텍스트로 로드됨)
        <textarea id="skBodyInput">${escapeHtml(editorSkill.body || "")}</textarea>
      </label>
      <div style="display:flex;justify-content:flex-end;gap:6px;">
        <button id="skCancelEditBtn" type="button" class="small">취소</button>
        <button type="submit" class="small primary">저장</button>
      </div>
    </form>`
    : "";

  openModal(
    "Skills 관리 (Progressive Disclosure — SKILL.md)",
    `
    <div style="display:flex;flex-direction:column;gap:10px;font-size:13px;">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
        <div style="font-size:11px;color:var(--text-secondary);">
          탐색 경로: <code>${escapeHtml(wsRoot)}\\skills</code> · <code>.agents\\skills</code> · 전역 <code>skills</code>
        </div>
        <button id="skNewBtn" type="button" class="primary small">+ 새 Skill 만들기</button>
      </div>
      <div id="skStatusMsg" class="ws-status-msg" style="${statusIsError ? "color:#f87171;" : ""}">${escapeHtml(statusText)}</div>
      ${editorHtml}
      <div class="skill-list">${listHtml}</div>
    </div>
    `
  );

  const newBtn = el("skNewBtn");
  if (newBtn) newBtn.onclick = () => openSkillsModal("__new__");

  el("modalBody").querySelectorAll(".skill-apply-btn").forEach((btn) => {
    btn.onclick = () => {
      const sname = btn.dataset.name;
      if (sname && !state.pendingSkills.includes(sname)) {
        state.pendingSkills.push(sname);
        renderAttachmentPreviews();
      }
      closeModal();
      el("chatInput").focus();
    };
  });

  el("modalBody").querySelectorAll(".skill-edit-btn").forEach((btn) => {
    btn.onclick = () => openSkillsModal({ name: btn.dataset.name, scope: btn.dataset.scope });
  });

  el("modalBody").querySelectorAll(".skill-del-btn").forEach((btn) => {
    btn.onclick = async () => {
      const sname = btn.dataset.name;
      const sscope = btn.dataset.scope;
      if (!confirm(`Skill '${sname}' (${sscope})을(를) 삭제할까요?`)) return;
      try {
        await apiRequest(`/skills/${encodeURIComponent(sname)}?scope=${encodeURIComponent(sscope)}`, {
          method: "DELETE",
        });
        state.pendingSkills = state.pendingSkills.filter((x) => x !== sname);
        renderAttachmentPreviews();
        await refreshAll(true);
        await openSkillsModal(null, `✔ 삭제 완료: ${sname} (${sscope})`, false);
      } catch (err) {
        await openSkillsModal(null, `삭제 실패: ${err.message || err}`, true);
      }
    };
  });

  const form = el("skillEditorForm");
  if (form) {
    el("skCancelEditBtn").onclick = () => openSkillsModal();
    form.onsubmit = async (ev) => {
      ev.preventDefault();
      const nameVal = el("skNameInput").value.trim();
      const scopeVal = editorSkill.isNew ? el("skScopeSelect").value : editorSkill.scope;
      const descVal = el("skDescInput").value.trim();
      const tagsVal = el("skTagsInput")
        .value.split(",")
        .map((t) => t.trim())
        .filter(Boolean);
      const enabledVal = el("skEnabledChk").checked;
      const bodyVal = el("skBodyInput").value;
      try {
        await apiRequest("/skills", {
          method: "POST",
          body: JSON.stringify({
            name: nameVal,
            scope: scopeVal,
            description: descVal,
            tags: tagsVal,
            enabled: enabledVal,
            body: bodyVal,
          }),
        });
        await refreshAll(true);
        await openSkillsModal(null, `✔ 저장 완료: ${nameVal} (${scopeVal})`, false);
      } catch (err) {
        const sEl = el("skStatusMsg");
        if (sEl) {
          sEl.textContent = `저장 실패: ${err.message || err}`;
          sEl.style.color = "#f87171";
        }
      }
    };
  }
}

async function openAttachSkillPicker() {
  const res = await apiRequest("/skills?include_disabled=false").catch(() => ({ skills: [] }));
  const enabledSkills = res.skills || [];
  if (!enabledSkills.length) {
    openModal(
      "Skill 적용",
      `<div style="display:flex;flex-direction:column;gap:8px;font-size:13px;">
        <p style="color:var(--text-secondary);">활성화된 Skill이 없습니다.</p>
        <button id="skOpenMgrFromPicker" class="primary small">🧩 Skills 관리 열기</button>
      </div>`
    );
    const mgrBtn = el("skOpenMgrFromPicker");
    if (mgrBtn) mgrBtn.onclick = () => openSkillsModal("__new__");
    return;
  }

  const listHtml = enabledSkills
    .map((s) => {
      const selected = state.pendingSkills.includes(s.name);
      return `
      <button type="button" class="ws-dir-item skill-pick-btn" data-name="${escapeHtml(s.name)}" style="width:100%;margin-bottom:6px;${selected ? "border-color:var(--accent-primary);" : ""}">
        <span style="display:flex;flex-direction:column;gap:2px;text-align:left;">
          <span><strong>${selected ? "✔ " : "🧩 "}${escapeHtml(s.name)}</strong> <span class="skill-badge ${escapeHtml(s.scope)}">${escapeHtml(s.scope)}</span></span>
          <span style="font-size:11px;color:var(--text-secondary);">${escapeHtml(s.description || "(설명 없음)")}</span>
        </span>
      </button>`;
    })
    .join("");

  openModal(
    "이번 메시지에 적용할 Skill 선택",
    `<div style="display:flex;flex-direction:column;gap:6px;">
      <div style="font-size:11px;color:var(--text-secondary);">선택한 Skill의 전체 지침이 다음 턴 시스템 프롬프트에 즉시 적용됩니다. (또는 <code>/skill 이름</code> 입력)</div>
      ${listHtml}
      <div style="display:flex;justify-content:flex-end;">
        <button id="skOpenMgrBtn" type="button" class="small">Skills 관리...</button>
      </div>
    </div>`
  );

  el("modalBody").querySelectorAll(".skill-pick-btn").forEach((btn) => {
    btn.onclick = () => {
      const sname = btn.dataset.name;
      const idx = state.pendingSkills.indexOf(sname);
      if (idx >= 0) {
        state.pendingSkills.splice(idx, 1);
      } else {
        state.pendingSkills.push(sname);
      }
      renderAttachmentPreviews();
      closeModal();
      el("chatInput").focus();
    };
  });
  const mgrBtn = el("skOpenMgrBtn");
  if (mgrBtn) mgrBtn.onclick = () => openSkillsModal();
}

function initPanelLayout() {
  let leftCollapsed = false;
  let rightCollapsed = false;
  try {
    leftCollapsed = localStorage.getItem("nexus_left_collapsed") === "1";
    rightCollapsed = localStorage.getItem("nexus_right_collapsed") === "1";
  } catch (_) {}
  applyPanelLayout(leftCollapsed, rightCollapsed);
}

function bindEvents() {
  el("modalCloseBtn").onclick = closeModal;
  if (el("toggleSidebarBtn")) el("toggleSidebarBtn").onclick = () => togglePanel("left");
  if (el("toggleInspectorBtn")) el("toggleInspectorBtn").onclick = () => togglePanel("right");
  el("newChatBtn").onclick = createNewChat;
  el("providerSelect").onchange = syncModelDropdown;
  el("approvalModeSelect").onchange = async () => {
    if (state.activeConvId) {
      await apiRequest(`/conversations/${state.activeConvId}`, {
        method: "PATCH",
        body: JSON.stringify({ approval_mode: el("approvalModeSelect").value }),
      });
    }
  };
  el("openWorkspaceBtn").onclick = async () => {
    await openWorkspaceModal();
  };
  if (el("openSkillsBtn")) {
    el("openSkillsBtn").onclick = async () => {
      await openSkillsModal();
    };
  }
  if (el("attachSkillBtn")) {
    el("attachSkillBtn").onclick = async () => {
      await openAttachSkillPicker();
    };
  }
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

  el("chatInput").addEventListener("paste", async (e) => {
    const cd = e.clipboardData;
    if (!cd) return;
    const imageFiles = [];
    if (cd.items) {
      for (const item of cd.items) {
        if (item.kind === "file" && item.type && item.type.startsWith("image/")) {
          const f = item.getAsFile();
          if (f) imageFiles.push(f);
        }
      }
    }
    if (!imageFiles.length && cd.files) {
      for (const f of cd.files) {
        if (f.type && f.type.startsWith("image/")) {
          imageFiles.push(f);
        }
      }
    }
    if (!imageFiles.length) return;
    const hasPlainText = Boolean(cd.getData("text/plain") && cd.getData("text/plain").trim());
    if (!hasPlainText) {
      e.preventDefault();
    }
    try {
      await handleImageFiles(imageFiles, "paste");
    } catch (err) {
      alert(`이미지 붙여넣기 실패: ${err.message || err}`);
    }
  });

  const composerInner = document.querySelector(".composer-inner");
  if (composerInner) {
    composerInner.addEventListener("dragover", (e) => {
      e.preventDefault();
      composerInner.classList.add("drag-over");
    });
    composerInner.addEventListener("dragleave", (e) => {
      if (!composerInner.contains(e.relatedTarget)) {
        composerInner.classList.remove("drag-over");
      }
    });
    composerInner.addEventListener("drop", async (e) => {
      e.preventDefault();
      composerInner.classList.remove("drag-over");
      const files = Array.from(e.dataTransfer?.files || []);
      if (!files.length) return;
      const imgFiles = files.filter((f) => f.type && f.type.startsWith("image/"));
      const otherFiles = files.filter((f) => !f.type || !f.type.startsWith("image/"));
      for (const file of otherFiles) {
        const txt = await file.text();
        state.pendingAttachments.push({
          filename: file.name,
          mime_type: file.type || "text/plain",
          extracted_text: txt.slice(0, 20000),
        });
      }
      if (imgFiles.length) {
        await handleImageFiles(imgFiles, "drop");
      } else {
        renderAttachmentPreviews();
      }
    });
  }
  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
      e.preventDefault();
      createNewChat();
    } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "b") {
      e.preventDefault();
      togglePanel("left");
    } else if ((e.ctrlKey || e.metaKey) && e.key === "]") {
      e.preventDefault();
      togglePanel("right");
    } else if (e.key === "Escape" && state.abortController) {
      el("stopBtn").click();
    }
  });

  el("themeToggleBtn").onclick = () => {
    const cur = document.documentElement.getAttribute("data-theme");
    document.documentElement.setAttribute("data-theme", cur === "light" ? "dark" : "light");
  };

  el("captureScreenBtn").onclick = async () => {
    try {
      await captureScreenToAttachment();
    } catch (err) {
      el("sidebarStatus").textContent = "준비됨";
      alert(`화면 캡쳐 실패: ${err.message || err}`);
    }
  };

  el("messagesArea").addEventListener("click", async (e) => {
    const btn = e.target.closest(".explain-screenshot-btn");
    if (!btn) return;
    const url = btn.dataset.imgUrl;
    if (!url) return;
    try {
      const resp = await fetch(url);
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const blob = await resp.blob();
      const b64 = await new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result).split(",")[1]);
        reader.onerror = reject;
        reader.readAsDataURL(blob);
      });
      const fname = url.split("/").pop() || "screenshot.png";
      state.pendingAttachments.push({
        filename: fname,
        mime_type: blob.type || "image/png",
        content_base64: b64,
      });
      el("chatInput").value = "방금 캡쳐한 이 화면이 어떤 이미지인지 주요 요소와 내용을 자세히 설명해줘";
      await sendMessage();
    } catch (err) {
      alert(`이미지 설명 요청 실패: ${err.message || err}`);
    }
  });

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
    e.target.value = "";
    renderAttachmentPreviews();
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

initPanelLayout();
bindEvents();
refreshAll();
