import { renderToString } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { NoteList } from "./NoteList";

describe("NoteList", () => {
  it("renders each note", () => {
    const html = renderToString(
      <NoteList notes={[{ id: 1, text: "first" }, { id: 2, text: "second" }]} />,
    );
    expect(html).toContain("first");
    expect(html).toContain("second");
  });

  it("renders an empty state", () => {
    expect(renderToString(<NoteList notes={[]} />)).toContain("No notes yet.");
  });
});
