import { afterEach, describe, expect, it, vi } from "vitest";
import { stream } from "./api";

afterEach(() => vi.unstubAllGlobals());

describe("stream", () => {
  it("emits one event per line, even when a line is split across chunks", async () => {
    const chunks = ['{"type":"step","step":"ingest"', ',"state":"start"}\n{"type":"res', 'ult","report":{}}\n'];
    const body = new ReadableStream({ start(c) { chunks.forEach(x => c.enqueue(new TextEncoder().encode(x))); c.close(); } });
    vi.stubGlobal("fetch", vi.fn(async () => new Response(body, { status: 200 })));
    const events: { type: string }[] = [];
    await stream("/x", {}, e => events.push(e as { type: string }));
    expect(events.map(e => e.type)).toEqual(["step", "result"]);
  });

  it("turns an error status into an error with the server's message", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ detail: "Confirm sending" }), { status: 400 })));
    await expect(stream("/x", {}, () => {})).rejects.toThrow("Confirm sending");
  });
});
