import { describe, expect, it, vi } from "vitest";
import { createClient, route } from "./client";

function fakeFetch(status: number, body: unknown) {
  return vi.fn(async () => new Response(JSON.stringify(body), { status }));
}

describe("notes client", () => {
  it("lists notes with GET /notes", async () => {
    const f = fakeFetch(200, [{ id: 1, text: "a" }]);
    const notes = await createClient("http://x", f).list();
    expect(notes).toEqual([{ id: 1, text: "a" }]);
    expect(f).toHaveBeenCalledWith("http://x/notes", undefined);
  });

  it("adds a note with POST /notes and a JSON body", async () => {
    const f = fakeFetch(201, { id: 2, text: "hi" });
    const note = await createClient("http://x", f).add("hi");
    expect(note).toEqual({ id: 2, text: "hi" });
    const [url, init] = f.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("http://x/notes");
    expect(init.method).toBe("POST");
    expect(init.body).toBe('{"text":"hi"}');
  });

  it("encodes the word in find", async () => {
    const f = fakeFetch(200, []);
    await createClient("http://x", f).find("a b&c");
    expect(f).toHaveBeenCalledWith("http://x/notes/find?word=a%20b%26c", undefined);
  });

  it("throws on a route missing from routes.json", () => {
    expect(() => route("GET /missing")).toThrow("no route GET /missing");
  });

  it("throws on non-2xx", async () => {
    const client = createClient("http://x", fakeFetch(400, { error: "empty" }));
    await expect(client.add("")).rejects.toThrow("HTTP 400");
  });
});
