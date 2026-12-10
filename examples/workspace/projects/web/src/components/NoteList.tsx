import type { Note } from "../api/client";

export function NoteList({ notes }: { notes: Note[] }) {
  if (notes.length === 0) return <p>No notes yet.</p>;
  return (
    <ul>
      {notes.map((n) => (
        <li key={n.id}>{n.text}</li>
      ))}
    </ul>
  );
}
