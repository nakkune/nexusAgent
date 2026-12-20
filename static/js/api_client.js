export async function apiRequest(path, options = {}) {
  const resp = await fetch(`/api/v1${path}`, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  if (!resp.ok) {
    const errText = await resp.text();
    console.error(`[NexusAgent API] HTTP ${resp.status} ${path}:`, errText);
    throw new Error(`HTTP ${resp.status}: ${errText}`);
  }
  const ct = resp.headers.get("content-type") || "";
  if (ct.includes("application/json")) {
    return resp.json();
  }
  return resp.text();
}

export async function streamSSE(path, body, onEvent, signal, method = "POST") {
  console.log(`[NexusAgent SSE] 요청 시작: ${method} /api/v1${path}`, body);
  const resp = await fetch(`/api/v1${path}`, {
    method,
    headers: { "Content-Type": "application/json" },
    body: body ? JSON.stringify(body) : undefined,
    signal,
  });
  console.log(
    `[NexusAgent SSE] 응답 수신: HTTP ${resp.status} ${resp.statusText} (X-Trace-Id: ${resp.headers.get("x-trace-id") || "-"})`
  );
  if (!resp.ok) {
    const errBody = await resp.text();
    console.error(`[NexusAgent SSE] HTTP 오류 (${resp.status}):`, errBody);
    throw new Error(`SSE HTTP ${resp.status}: ${errBody}`);
  }

  const reader = resp.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";
  let eventCount = 0;

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    const blocks = buffer.split(/\r?\n\r?\n/);
    buffer = blocks.pop() || "";

    for (const block of blocks) {
      let eventName = "message";
      const dataLines = [];
      for (const line of block.split(/\r?\n/)) {
        if (line.startsWith("event:")) {
          eventName = line.slice(6).trim();
        } else if (line.startsWith("data:")) {
          dataLines.push(line.slice(5).trim());
        }
      }
      if (!dataLines.length) continue;
      const rawData = dataLines.join("\n");
      let parsed = rawData;
      try {
        parsed = JSON.parse(rawData);
      } catch (_) {}
      eventCount += 1;
      if (eventName === "error") {
        console.error(`[NexusAgent SSE] event: ${eventName}`, parsed);
      } else {
        console.log(`[NexusAgent SSE] event: ${eventName}`, parsed);
      }
      onEvent(eventName, parsed);
    }
  }
  console.log(`[NexusAgent SSE] 스트림 종료 (총 ${eventCount}개 이벤트)`);
}
