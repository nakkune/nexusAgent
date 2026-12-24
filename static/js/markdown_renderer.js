function escapeHtml(str) {
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function formatInline(escapedLine) {
  let out = escapedLine;
  out = out.replace(
    /!\[([^\]]*)\]\((\/api\/v1\/workspace\/screenshots\/[A-Za-z0-9._-]+)\)/g,
    '<div class="chat-img-wrap"><a href="$2" target="_blank" rel="noopener noreferrer"><img src="$2" alt="$1" class="chat-screenshot-img" loading="lazy" /></a></div>'
  );
  out = out.replace(/`([^`]+)`/g, "<code>$1</code>");
  out = out.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  out = out.replace(/\*([^*]+)\*/g, "<em>$1</em>");
  out = out.replace(
    /\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g,
    '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>'
  );
  return out;
}

function isTableSeparatorRow(line) {
  const trimmed = line.trim();
  if (!trimmed.includes("|") || !trimmed.includes("-")) return false;
  const cells = trimmed.replace(/^\|/, "").replace(/\|$/, "").split("|");
  return cells.length > 0 && cells.every((c) => /^\s*:?-{3,}:?\s*$/.test(c));
}

function parseTableRow(line) {
  return line
    .trim()
    .replace(/^\|/, "")
    .replace(/\|$/, "")
    .split("|")
    .map((c) => c.trim());
}

function convertMarkdownTables(escapedText) {
  const lines = escapedText.split(/\r?\n/);
  const out = [];
  let i = 0;

  while (i < lines.length) {
    if (
      i + 1 < lines.length &&
      lines[i].includes("|") &&
      isTableSeparatorRow(lines[i + 1])
    ) {
      const headers = parseTableRow(lines[i]);
      i += 2;
      const rows = [];
      while (i < lines.length && lines[i].trim() !== "" && lines[i].includes("|")) {
        rows.push(parseTableRow(lines[i]));
        i += 1;
      }

      const thead = `<thead><tr>${headers.map((h) => `<th>${formatInline(h)}</th>`).join("")}</tr></thead>`;
      const tbody = rows.length
        ? `<tbody>${rows
            .map((r) => `<tr>${headers.map((_, colIdx) => `<td>${formatInline(r[colIdx] ?? "")}</td>`).join("")}</tr>`)
            .join("")}</tbody>`
        : "";
      out.push(`<div class="md-table-wrap"><table class="md-table">${thead}${tbody}</table></div>`);
      continue;
    }
    out.push(lines[i]);
    i += 1;
  }
  return out.join("\n");
}

export function renderMarkdownSafe(mdText) {
  const src = String(mdText || "");
  const codeBlocks = [];
  let text = src.replace(/```(\w*)\n([\s\S]*?)```/g, (_, lang, code) => {
    const idx = codeBlocks.length;
    codeBlocks.push(
      `<pre><button class="code-copy-btn" onclick="navigator.clipboard.writeText(this.nextElementSibling.innerText)">복사</button><code class="lang-${escapeHtml(lang)}">${escapeHtml(code)}</code></pre>`
    );
    return `@@CODE_BLOCK_${idx}@@`;
  });

  text = escapeHtml(text);

  const tableBlocks = [];
  text = convertMarkdownTables(text).replace(
    /<div class="md-table-wrap"><table class="md-table">[\s\S]*?<\/table><\/div>/g,
    (tableHtml) => {
      const idx = tableBlocks.length;
      tableBlocks.push(tableHtml);
      return `@@TABLE_BLOCK_${idx}@@`;
    }
  );

  text = text.replace(/^### (.+)$/gm, "<h3>$1</h3>");
  text = text.replace(/^## (.+)$/gm, "<h2>$1</h2>");
  text = text.replace(/^# (.+)$/gm, "<h1>$1</h1>");
  text = text.replace(/^- (.+)$/gm, "<li>$1</li>");
  text = formatInline(text);
  text = text.replace(/\n/g, "<br/>");

  for (let i = 0; i < tableBlocks.length; i++) {
    text = text.replace(`@@TABLE_BLOCK_${i}@@`, tableBlocks[i]);
  }
  for (let i = 0; i < codeBlocks.length; i++) {
    text = text.replace(`@@CODE_BLOCK_${i}@@`, codeBlocks[i]);
  }
  return text;
}
