export function renderConversationList(container, conversations, activeId, handlers) {
  container.innerHTML = "";
  for (const c of conversations) {
    const item = document.createElement("div");
    item.className = `conv-item ${c.id === activeId ? "active" : ""}`;

    const title = document.createElement("span");
    title.className = "conv-title";
    title.textContent = `${c.is_pinned ? "📌 " : ""}${c.title}`;
    title.onclick = () => handlers.onSelect(c.id);

    const actions = document.createElement("div");
    actions.className = "conv-actions";

    const pinBtn = document.createElement("button");
    pinBtn.className = "small";
    pinBtn.textContent = "📌";
    pinBtn.title = "고정 토글";
    pinBtn.onclick = (e) => {
      e.stopPropagation();
      handlers.onTogglePin(c.id, !c.is_pinned);
    };

    const delBtn = document.createElement("button");
    delBtn.className = "small";
    delBtn.textContent = "✕";
    delBtn.title = "삭제";
    delBtn.onclick = (e) => {
      e.stopPropagation();
      handlers.onDelete(c.id);
    };

    actions.appendChild(pinBtn);
    actions.appendChild(delBtn);
    item.appendChild(title);
    item.appendChild(actions);
    container.appendChild(item);
  }
}
