import { describe, expect, it, vi } from "vitest";
import { consumeSSEStream, SSEParser } from "./sse";
import { streamFromStrings } from "../test/http";

describe("SSEParser", () => {
  it("interpreta evento nomeado com payload JSON", () => {
    const parser = new SSEParser();
    const events = parser.push('event: token\ndata: {"text":"Olá"}\n\n');
    expect(events).toEqual([{ event: "token", data: { text: "Olá" } }]);
  });

  it("acumula chunks divididos no meio do evento e entrega múltiplos eventos", () => {
    const stream =
      'event: start\ndata: {"conversation_id":"c1","provider":"p","model":"m"}\n\n' +
      'event: token\ndata: {"text":"A"}\n\n' +
      'event: done\ndata: {"content":"A","conversation_id":"c1"}\n\n';

    // Divisão em pedaços fixos de 7 caracteres, incluindo cortes no meio do JSON.
    const fixedParser = new SSEParser();
    const fixedCollected: Array<{ event: string; data: unknown }> = [];
    for (let i = 0; i < stream.length; i += 7) {
      fixedCollected.push(...fixedParser.push(stream.slice(i, i + 7)));
    }
    expect(fixedCollected.map((e) => e.event)).toEqual(["start", "token", "done"]);
    expect(fixedCollected[1].data).toEqual({ text: "A" });

    // Segundo parser com divisão caractere a caractere
    const charParser = new SSEParser();
    const charCollected: string[] = [];
    for (const ch of stream) {
      for (const event of charParser.push(ch)) charCollected.push(event.event);
    }
    expect(charCollected).toEqual(["start", "token", "done"]);
  });

  it("normaliza CRLF e aceita data multi-linha", () => {
    const parser = new SSEParser();
    const events = parser.push(
      'event: done\r\ndata: {"content":"linha1",\r\ndata: "conversation_id":"c1"}\r\n\r\n',
    );
    expect(events).toHaveLength(1);
    expect(events[0].data).toEqual({ content: "linha1", conversation_id: "c1" });
  });

  it("ignora JSON inválido e eventos sem data", () => {
    const parser = new SSEParser();
    const events = parser.push(
      'event: token\ndata: {quebrado}\n\n: comentário\n\nevent: done\ndata: {"content":"ok","conversation_id":"c"}\n\n',
    );
    expect(events).toEqual([
      { event: "done", data: { content: "ok", conversation_id: "c" } },
    ]);
  });

  it("flush entrega evento final sem linha em branco", () => {
    const parser = new SSEParser();
    expect(parser.push('event: done\ndata: {"content":"fim"}')).toEqual([]);
    expect(parser.flush()).toEqual([
      { event: "done", data: { content: "fim" } },
    ]);
    expect(parser.flush()).toEqual([]);
  });
});

describe("consumeSSEStream", () => {
  it("despacha handlers em ordem aguardando handlers assíncronos", async () => {
    const order: string[] = [];
    const body = streamFromStrings([
      'event: start\ndata: {"a":1}\n\nevent: token\ndata: {"text":"x"}',
      '\n\nevent: done\ndata: {"content":"x"}\n\n',
    ]);

    await consumeSSEStream(body, {
      start: async () => {
        await new Promise((resolve) => setTimeout(resolve, 5));
        order.push("start");
      },
      token: () => {
        order.push("token");
      },
      done: () => {
        order.push("done");
      },
    });

    expect(order).toEqual(["start", "token", "done"]);
  });

  it("ignora eventos sem handler", async () => {
    const handler = vi.fn();
    const body = streamFromStrings(['event: desconhecido\ndata: {}\n\n']);
    await consumeSSEStream(body, { token: handler });
    expect(handler).not.toHaveBeenCalled();
  });
});
