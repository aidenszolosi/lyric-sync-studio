import { describe, expect, it } from "vitest";
import { atOrBefore, editWord, markLineAt, mergeWithNext, moveLine, offsetLines, releaseTiming, setVocalBoundary,
  splitLine, useEditor } from "../src/timeline";
import type { Line, Project, Timing } from "../src/types";

const timing = (id: string, text: string, start: number, end: number): Timing => ({
  id, text, start_ms: start, end_ms: end, state: "aligned", source: "model", reason: null, locked: false, confidence: null,
});

function fixture(): Project {
  const lines: Line[] = [
    {
      ...timing("first", "🎵 Sky blue", 100, 800),
      words: [
        { ...timing("sky", "Sky", 100, 340), char_start: 2, char_end: 5 },
        { ...timing("blue", "blue", 430, 800), char_start: 6, char_end: 10 },
      ],
    },
    {
      ...timing("second", "After", 1000, 1500), locked: true,
      words: [{ ...timing("after", "After", 1100, 1500), char_start: 0, char_end: 5 }],
    },
  ];
  return {
    schema_version: 1, project_id: "project", revision: 1, created_at: "2026-12-15T00:00:00Z",
    audio: { path: "sample.wav", sha256: "sample", duration_ms: 2000, sample_rate: 48000, channels: 2 },
    raw_lyrics: "🎵 Sky blue\r\nAfter", lines,
    metadata: { title: "", artist: "", album: "", language: "en" }, candidate: null,
  };
}

describe("timeline edits", () => {
  it("uses start-inclusive and end-exclusive playback spans", () => {
    const project = fixture();
    expect(atOrBefore(project.lines, 100)?.id).toBe("first");
    expect(atOrBefore(project.lines, 799)?.id).toBe("first");
    expect(atOrBefore(project.lines, 800)).toBeUndefined();
    expect(atOrBefore(project.lines, 1000)?.id).toBe("second");
  });

  it("moves timed words with their line and keeps neighboring locks", () => {
    const project = fixture();
    const moved = moveLine(project, "first", 50);
    expect(moved.lines[0].words[1].start_ms).toBe(480);
    expect(moved.lines[0].words[1].source).toBe("model");
    expect(moved.lines[1]).toBe(project.lines[1]);
    expect(() => moveLine(project, "first", 300)).toThrow("neighboring");
    expect(() => offsetLines(project, -200)).toThrow("recording");
    expect(offsetLines(project, 50).lines[1]).toBe(project.lines[1]);
  });

  it("preserves Unicode offsets and neighboring CRLF through split and merge", () => {
    const project = fixture();
    const split = splitLine(project, "first", "blue");
    expect(split.raw_lyrics).toBe("🎵 Sky \r\nblue\r\nAfter");
    expect(split.lines[1].words[0].char_start).toBe(0);
    const merged = mergeWithNext(split, "first");
    expect(merged.raw_lyrics).toBe(project.raw_lyrics);
    expect(merged.lines[0].words[1].char_start).toBe(6);
    expect(merged.lines[1]).toBe(project.lines[1]);
    expect(() => mergeWithNext(project, "first")).toThrow("unlocked");
  });

  it("restores the draft through undo and redo", () => {
    const project = fixture();
    const moved = moveLine(project, "first", 50);
    useEditor.getState().open(project);
    useEditor.getState().apply(moved);
    useEditor.getState().undo();
    expect(useEditor.getState().snapshot).toBe(project);
    useEditor.getState().redo();
    expect(useEditor.getState().snapshot).toBe(moved);
  });

  it("marks a vocal window without moving edited lyrics", () => {
    const project = fixture();
    const start = setVocalBoundary(project, "start_ms", 90);
    const both = setVocalBoundary(start, "end_ms", 1700);
    expect(both.vocal_range).toEqual({ start_ms: 90, end_ms: 1700 });
    expect(both.lines).toBe(project.lines);
    expect(() => setVocalBoundary(both, "end_ms", 40)).toThrow("before");
  });

  it("marks a line start and discards only conflicting estimates", () => {
    const project = fixture();
    const marked = markLineAt(project, project.lines[0], "start", 400);
    expect(marked.lines[0]).toMatchObject({ start_ms: 400, end_ms: 800, fixed_start: true, fixed_end: false });
    expect(marked.lines[0].words[0].start_ms).toBeNull();
    expect(marked.lines[0].words[1]).toBe(project.lines[0].words[1]);
    expect(markLineAt(marked, marked.lines[0], "end", 850).lines[0].fixed_end).toBe(true);
    project.lines[0].words[0].source = "manual";
    expect(() => markLineAt(project, project.lines[0], "start", 400)).toThrow("timed words");
  });

  it("anchors a word on an untimed line without freezing the line boundaries", () => {
    const project = fixture();
    const empty = <T extends Timing>(timing: T): T => ({
      ...timing, start_ms: null, end_ms: null, state: "unmatched", source: null,
    });
    project.lines[0] = { ...empty(project.lines[0]), words: project.lines[0].words.map(empty) };
    const marked = editWord(project, "first", "blue", 410, 760);
    expect(marked.lines[0]).toMatchObject({ start_ms: 410, end_ms: 760, fixed_start: false, fixed_end: false });
    expect(marked.lines[0].words[1]).toMatchObject({ start_ms: 410, end_ms: 760, source: "manual" });
    expect(releaseTiming(marked, "first", "blue").lines[0].words[1].start_ms).toBeNull();
  });
});
