// RYO Desktop — UI mínima (sem bundler): conversa via SSE com o backend Python,
// e aprovação de ferramentas via diálogo nativo do Rust (Tauri invoke).

const tauri = window.__TAURI__ || null;
const invoke = tauri?.core?.invoke;

const state = {
  baseUrl: "",
  token: "",
  username: "",
  mode: "chat",
  conversationId: null,
  busy: false,
  controller: null,
  messages: [], // { role: 'user'|'assistant'|'system'|'error', content: string }
};

const els = {
  status: document.getElementById("status"),
  messages: document.getElementById("messages"),
  empty: document.getElementById("empty-state"),
  input: document.getElementById("input"),
  send: document.getElementById("send"),
  modeChat: document.getElementById("mode-chat"),
  modeAgent: document.getElementById("mode-agent"),
};

function setStatus(text, kind = "") {
  els.status.textContent = text;
  els.status.className = `status${kind ? ` status--${kind}` : ""}`;
}

function authHeaders(extra = {}) {
  return { Authorization: `Bearer ${state.token}`, ...extra };
}

function render() {
  for (const node of els.messages.querySelectorAll(".msg")) node.remove();
  els.empty.hidden = state.messages.length > 0;

  state.messages.forEach((msg, index) => {
    const div = document.createElement("div");
    div.className = `msg msg--${msg.role === "error" ? "error" : msg.role}`;
    if (msg.role === "assistant" || msg.role === "user") {
      const label = document.createElement("div");
      label.className = "msg__label";
      label.textContent = msg.role === "assistant" ? "RYO" : state.username || "Você";
      div.appendChild(label);
    }
    const body = document.createElement("div");
    body.textContent = msg.content;
    div.appendChild(body);
    els.messages.appendChild(div);

    if (index === state.messages.length - 1) {
      els.messages.scrollTop = els.messages.scrollHeight;
    }
  });
}

function setBusy(busy) {
  state.busy = busy;
  els.send.textContent = busy ? "Parar" : "Enviar";
}

async function apiFetch(path, options = {}) {
  const response = await fetch(`${state.baseUrl}${path}`, {
    ...options,
    headers: authHeaders({ "Content-Type": "application/json", ...(options.headers || {}) }),
  });
  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`;
    try {
      const body = await response.json();
      if (body?.detail) detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
    } catch { /* corpo não-JSON */ }
    throw new Error(detail);
  }
  return response;
}

async function streamSSE(path, body, handlers, signal) {
  const response = await apiFetch(path, {
    method: "POST",
    body: JSON.stringify(body),
    signal,
  });

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    let boundary;
    while ((boundary = buffer.indexOf("\n\n")) !== -1) {
      const raw = buffer.slice(0, boundary);
      buffer = buffer.slice(boundary + 2);

      let event = "message";
      const dataLines = [];
      for (const line of raw.split("\n")) {
        if (line.startsWith("event:")) event = line.slice(6).trim();
        else if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
      }
      if (!dataLines.length) continue;
      let data;
      try {
        data = JSON.parse(dataLines.join("\n"));
      } catch {
        continue;
      }
      handlers[event]?.(data);
    }
  }
}

function lastAssistant() {
  for (let i = state.messages.length - 1; i >= 0; i -= 1) {
    if (state.messages[i].role === "assistant") return state.messages[i];
  }
  return null;
}

async function confirmTool(tool, args) {
  if (invoke) {
    try {
      return await invoke("confirm_tool", { tool, args });
    } catch (err) {
      console.error("Falha no diálogo nativo:", err);
    }
  }
  return window.confirm(`A ferramenta "${tool}" quer executar:\n\n${JSON.stringify(args, null, 2)}`);
}

async function resolveApproval(approvalId, approved) {
  await apiFetch(`/api/v1/agent/approvals/${approvalId}`, {
    method: "POST",
    body: JSON.stringify({ approved }),
  });
}

async function runChat(userText) {
  const assistant = { role: "assistant", content: "" };
  state.messages.push(assistant);
  render();

  const payload = {
    messages: state.messages
      .slice(0, -1)
      .filter((m) => m.role === "user" || m.role === "assistant")
      .map((m) => ({ role: m.role, content: m.content })),
    ...(state.conversationId ? { conversation_id: state.conversationId } : {}),
  };

  await streamSSE(
    "/api/v1/chat/stream",
    payload,
    {
      start: (data) => {
        if (data.conversation_id) state.conversationId = data.conversation_id;
        setStatus(`${data.provider} · ${data.model}`, "ok");
      },
      token: (data) => {
        assistant.content += data.text;
        render();
      },
      done: (data) => {
        if (data.content) assistant.content = data.content;
        render();
      },
      error: (data) => {
        assistant.content = `Erro: ${data.detail}`;
        assistant.role = "error";
        render();
      },
    },
    state.controller.signal,
  );
}

async function runAgent(objective) {
  const assistant = { role: "assistant", content: "" };
  state.messages.push(assistant);
  render();

  await streamSSE(
    "/api/v1/agent/stream",
    { objective, ...(state.conversationId ? { session_id: state.conversationId } : {}) },
    {
      start: () => {
        assistant.content = "Planejando…";
        render();
      },
      approval_request: async (data) => {
        assistant.content = `Aguardando aprovação para "${data.tool}"…`;
        render();
        let approved = false;
        try {
          approved = await confirmTool(data.tool, data.args);
        } catch (err) {
          console.error(err);
        }
        state.messages.push({
          role: "system",
          content: `${approved ? "Aprovado" : "Negado"}: ${data.tool}`,
        });
        render();
        try {
          await resolveApproval(data.approval_id, approved);
        } catch (err) {
          state.messages.push({ role: "error", content: `Falha ao responder aprovação: ${err.message}` });
          render();
        }
      },
      done: (data) => {
        assistant.content = data.content || "(sem resultado)";
        render();
      },
      error: (data) => {
        assistant.role = "error";
        assistant.content = `Erro: ${data.detail}`;
        render();
      },
    },
    state.controller.signal,
  );
}

async function send() {
  const text = els.input.value.trim();
  if (!text) return;

  if (state.busy) {
    state.controller?.abort();
    return;
  }

  els.input.value = "";
  state.messages.push({ role: "user", content: text });
  state.controller = new AbortController();
  setBusy(true);
  render();

  try {
    if (state.mode === "agent") {
      await runAgent(text);
    } else {
      await runChat(text);
    }
  } catch (err) {
    if (err.name === "AbortError") {
      const last = lastAssistant();
      if (last) {
        last.content = `${last.content}\n\n(cancelado)`.trim();
        render();
      }
    } else {
      state.messages.push({ role: "error", content: `Erro: ${err.message}` });
      setStatus("erro de conexão com o backend", "error");
      render();
    }
  } finally {
    setBusy(false);
    state.controller = null;
  }
}

function setMode(mode) {
  if (state.busy) return;
  state.mode = mode;
  els.modeChat.classList.toggle("active", mode === "chat");
  els.modeAgent.classList.toggle("active", mode === "agent");
  els.input.placeholder = mode === "agent"
    ? "Descreva a tarefa para o agente… (tools sensíveis pedem aprovação nativa)"
    : "Digite sua mensagem… (Enter envia, Shift+Enter quebra linha)";
}

async function init() {
  els.send.addEventListener("click", send);
  els.input.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      send();
    }
  });
  els.modeChat.addEventListener("click", () => setMode("chat"));
  els.modeAgent.addEventListener("click", () => setMode("agent"));

  try {
    if (!invoke) throw new Error("Execute dentro do app Tauri (window.__TAURI__ ausente)");
    const info = await invoke("backend_info");
    state.baseUrl = info.base_url;
    state.token = info.token;

    const response = await apiFetch("/api/v1/auth/me");
    const me = await response.json();
    state.username = me.username;
    setStatus(`conectado · ${me.username}`, "ok");
    els.input.focus();
  } catch (err) {
    setStatus(`offline: ${err.message}`, "error");
  }
}

init();
