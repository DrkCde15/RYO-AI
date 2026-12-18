export interface FakeResponse {
  ok: boolean;
  status: number;
  statusText: string;
  body: ReadableStream<Uint8Array> | null;
  json(): Promise<unknown>;
}

export function jsonResponse(
  body: unknown,
  status = 200,
  statusText = status === 200 ? "OK" : "Error",
): FakeResponse {
  return {
    ok: status >= 200 && status < 300,
    status,
    statusText,
    body: null,
    json: async () => body,
  };
}

export function streamFromStrings(chunks: string[]): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder();
  return new ReadableStream<Uint8Array>({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(encoder.encode(chunk));
      controller.close();
    },
  });
}

export function formatSSE(events: Array<[string, unknown]>): string {
  return events
    .map(([event, data]) => `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`)
    .join("");
}

export function sseResponse(events: Array<[string, unknown]>): FakeResponse {
  return {
    ok: true,
    status: 200,
    statusText: "OK",
    body: streamFromStrings([formatSSE(events)]),
    json: async () => ({}),
  };
}

function abortError(): Error {
  if (typeof DOMException !== "undefined") {
    return new DOMException("The user aborted a request.", "AbortError");
  }
  return Object.assign(new Error("The user aborted a request."), {
    name: "AbortError",
  });
}

/** Stream que envia os eventos iniciais e só termina (com AbortError) no abort. */
export function hangingSseResponse(
  events: Array<[string, unknown]>,
  signal?: AbortSignal | null,
): FakeResponse {
  const encoder = new TextEncoder();
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      controller.enqueue(encoder.encode(formatSSE(events)));
      const onAbort = () => {
        try {
          controller.error(abortError());
        } catch {
          // stream já fechado
        }
      };
      if (signal) {
        if (signal.aborted) onAbort();
        else signal.addEventListener("abort", onAbort, { once: true });
      }
    },
  });

  return {
    ok: true,
    status: 200,
    statusText: "OK",
    body,
    json: async () => ({}),
  };
}
