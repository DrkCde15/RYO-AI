// Parser incremental de Server-Sent Events (SSE) usado pelos streams de
// chat/agente. O backend envia `event: <nome>\ndata: <json>\n\n`.

export interface ParsedSSEEvent {
  event: string;
  data: unknown;
}

export type SSEHandler = (data: unknown) => void | Promise<void>;
export type SSEHandlers = Record<string, SSEHandler | undefined>;

function parseBlock(raw: string): ParsedSSEEvent | null {
  let event = "message";
  const dataLines: string[] = [];

  for (const line of raw.split("\n")) {
    if (line.startsWith("event:")) {
      event = line.slice(6).trim();
    } else if (line.startsWith("data:")) {
      dataLines.push(line.slice(5).trim());
    }
  }

  if (dataLines.length === 0) return null;

  try {
    return { event, data: JSON.parse(dataLines.join("\n")) as unknown };
  } catch {
    // Evento malformado é ignorado, como na UI original.
    return null;
  }
}

export class SSEParser {
  private buffer = "";

  push(chunk: string): ParsedSSEEvent[] {
    // Normaliza CRLF preservando um `\r` final que pode ter sido dividido
    // entre dois chunks.
    this.buffer = (this.buffer + chunk).replace(/\r\n/g, "\n");
    const events: ParsedSSEEvent[] = [];

    let boundary = this.buffer.indexOf("\n\n");
    while (boundary !== -1) {
      const raw = this.buffer.slice(0, boundary);
      this.buffer = this.buffer.slice(boundary + 2);
      const parsed = parseBlock(raw);
      if (parsed) events.push(parsed);
      boundary = this.buffer.indexOf("\n\n");
    }

    return events;
  }

  flush(): ParsedSSEEvent[] {
    const raw = this.buffer.trim();
    this.buffer = "";
    if (!raw) return [];
    const parsed = parseBlock(raw);
    return parsed ? [parsed] : [];
  }
}

export async function consumeSSEStream(
  stream: ReadableStream<Uint8Array>,
  handlers: SSEHandlers,
): Promise<void> {
  const reader = stream.getReader();
  const decoder = new TextDecoder();
  const parser = new SSEParser();

  async function dispatch(events: ParsedSSEEvent[]): Promise<void> {
    for (const { event, data } of events) {
      const handler = handlers[event];
      if (handler) await handler(data);
    }
  }

  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      if (value) {
        await dispatch(parser.push(decoder.decode(value, { stream: true })));
      }
    }
    const tail = decoder.decode();
    await dispatch(parser.push(tail));
    await dispatch(parser.flush());
  } finally {
    reader.releaseLock();
  }
}
