import { useEffect, useState } from "react";
import { createClient, type Note } from "../api/client";
import { NoteList } from "./NoteList";

const client = createClient(import.meta.env.VITE_API_URL ?? "");

export function App() {
  const [notes, setNotes] = useState<Note[]>([]);
  const [text, setText] = useState("");
  const [word, setWord] = useState("");
  const [error, setError] = useState("");
  const [version, setVersion] = useState(0);

  useEffect(() => {
    let stale = false;
    (word ? client.find(word) : client.list()).then(
      (found) => {
        if (stale) return;
        setNotes(found);
        setError("");
      },
      (err: Error) => {
        if (!stale) setError(`Could not load notes: ${err.message}`);
      },
    );
    return () => {
      stale = true;
    };
  }, [word, version]);

  async function add() {
    try {
      await client.add(text);
      setText("");
      setVersion((v) => v + 1);
    } catch (err) {
      setError(`Could not add the note: ${(err as Error).message}`);
    }
  }

  return (
    <main>
      <h1>Notes</h1>
      <input value={word} onChange={(e) => setWord(e.target.value)} placeholder="Find" />
      <input value={text} onChange={(e) => setText(e.target.value)} placeholder="New note" />
      <button onClick={add}>Add</button>
      {error && <p role="alert">{error}</p>}
      <NoteList notes={notes} />
    </main>
  );
}
