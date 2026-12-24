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
  lastUsageByConv: {},
  activePlan: null,
  activeChanges: [],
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
  if (attCount === 0 && resCount === 0) {
    bar.style.display = "none";
    bar.innerHTML = "";
    chip.style.display = "none";
    return;
  }

  chip.style.display = "inline-block";
  const parts = [];
  if (attCount) parts.push(`첨부 ${attCount}개`);
  if (resCount) parts.push(`리소스 ${resCount}개`);
  chip.textContent = parts.join(" · ");

  if (attCount === 0) {
    bar.style.display = "none";
    bar.innerHTML = "";
    return;
  }

  const hasImage = state.pendingAttachments.some((a) => a.content_base64 && String(a.mime_type || "").startsWith("image/"));
  bar.innerHTML =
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

  bar.querySelectorAll(".att-remove-btn").forEach((btn) => {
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
  };
  state.pendingAttachments = [];
  state.pendingResources = [];
  renderAttachmentPreviews();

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
  el("approvalModeSelect").onchange = async () => {
    if (state.activeConvId) {
      await apiRequest(`/conversations/${state.activeConvId}`, {
        method: "PATCH",
        body: JSON.stringify({ approval_mode: el("approvalModeSelect").value }),
      });
    }
  };
  el("openWorkspaceBtn").onclick = async () => {
    const ctx = await apiRequest("/workspace/context");
    openModal(
      "Workspace Context (Codex)",
      `
      <div style="display:flex;flex-direction:column;gap:10px;font-size:13px;">
        <div><strong>WORKSPACE_ROOT:</strong> <code>${escapeHtml(ctx.workspace_root || "")}</code></div>
        <div><strong>AGENTS.md:</strong> ${ctx.agents_md_path ? `<code>${escapeHtml(ctx.agents_md_path)}</code> 로드됨` : "없음 (프로젝트 루트에 AGENTS.md를 생성하면 자동 주입됩니다)"}</div>
        ${ctx.agents_md_content ? `<details open><summary><strong>AGENTS.md 내용</strong></summary><pre style="max-height:180px;overflow:auto;">${escapeHtml(ctx.agents_md_content)}</pre></details>` : ""}
        ${ctx.git_summary ? `<details open><summary><strong>Git Status</strong></summary><pre style="max-height:120px;overflow:auto;">${escapeHtml(ctx.git_summary)}</pre></details>` : ""}
        <details open><summary><strong>Directory Overview</strong></summary><pre style="max-height:220px;overflow:auto;">${escapeHtml(ctx.tree_preview || "")}</pre></details>
      </div>
      `
    );
  };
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

bindEvents();
refreshAll();
