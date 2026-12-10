import routes from "./routes.json";

export interface Note {
  id: number;
  text: string;
}

type FetchFn = typeof fetch;

export interface NotesClient {
  list(): Promise<Note[]>;
  add(text: string): Promise<Note>;
  find(word: string): Promise<Note[]>;
}

const paths = Object.fromEntries(
  routes.routes.map((r) => [`${r.method} ${r.path}`, r.path]),
);

export function route(key: string): string {
  const path = paths[key];
  if (path === undefined) throw new Error(`no route ${key} in routes.json`);
  return path;
}

export function createClient(
  baseUrl: string,
  fetchFn: FetchFn = (...args) => fetch(...args),
): NotesClient {
  async function request<T>(url: string, init?: RequestInit): Promise<T> {
    const res = await fetchFn(baseUrl + url, init);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    return (await res.json()) as T;
  }

  return {
    list: () => request<Note[]>(route("GET /notes")),
    add: (text) =>
      request<Note>(route("POST /notes"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text }),
      }),
    find: (word) =>
      request<Note[]>(`${route("GET /notes/find")}?word=${encodeURIComponent(word)}`),
  };
}
