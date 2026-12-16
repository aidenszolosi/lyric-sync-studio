import { create } from "zustand";
import type { Line, Project, Timing, Word } from "./types";

type Editor = {
  snapshot: Project | null;
  previous: Project[];
  next: Project[];
  open: (snapshot: Project) => void;
  apply: (snapshot: Project) => void;
  undo: () => void;
  redo: () => void;
};

export const useEditor = create<Editor>((set) => ({
  snapshot: null,
  previous: [],
  next: [],
  open: (snapshot) => set({ snapshot, previous: [], next: [] }),
  apply: (snapshot) => set((state) => ({
    snapshot,
    previous: state.snapshot ? [...state.previous.slice(-59), state.snapshot] : [],
    next: [],
  })),
  undo: () => set((state) => {
    const previous = state.previous.at(-1);
    if (!previous || !state.snapshot) return state;
    return { snapshot: previous, previous: state.previous.slice(0, -1), next: [state.snapshot, ...state.next] };
  }),
  redo: () => set((state) => {
    const next = state.next[0];
    if (!next || !state.snapshot) return state;
    return { snapshot: next, previous: [...state.previous, state.snapshot], next: state.next.slice(1) };
  }),
}));

export function clock(milliseconds: number | null) {
  if (milliseconds === null) return "—";
  const seconds = Math.floor(milliseconds / 1000);
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}.${String(milliseconds % 1000).padStart(3, "0")}`;
}

export function atOrBefore<T extends Timing>(items: T[], milliseconds: number): T | undefined {
  let first = 0;
  let after = items.length;
  while (first < after) {
    const middle = first + Math.floor((after - first) / 2);
    if ((items[middle].start_ms ?? Infinity) <= milliseconds) first = middle + 1;
    else after = middle;
  }
  const found = items[first - 1];
  return found && (found.end_ms === null || milliseconds < found.end_ms) ? found : undefined;
}

export function setVocalBoundary(project: Project, edge: "start_ms" | "end_ms", time: number) {
  const range = { start_ms: null, end_ms: null, ...project.vocal_range, [edge]: time };
  const start = range.start_ms ?? 0;
  const end = range.end_ms ?? project.audio.duration_ms;
  if (!Number.isInteger(time) || start < 0 || start >= end || end > project.audio.duration_ms) {
    throw new Error("Set the vocal start before the vocal end, within the recording.");
  }
  return { ...project, vocal_range: range };
}

export function clearVocalRange(project: Project) {
  const { vocal_range, ...rest } = project;
  return rest;
}

function clearTiming<T extends Timing>(timing: T): T {
  return {
    ...timing, start_ms: null, end_ms: null, state: "unmatched", source: null, confidence: null,
    reason: "not_aligned",
  };
}

function modelGuess(timing: Timing) {
  return timing.source === "model" && !timing.locked;
}

function makeRoom(project: Project, id: string, start: number, end: number | null) {
  const index = project.lines.findIndex((line) => line.id === id);
  const lines = project.lines.map((row, neighbor) => {
    if (row.start_ms === null || neighbor === index) return row;
    const overlap = neighbor < index ? (row.end_ms ?? row.start_ms) > start : row.start_ms < (end ?? start + 1);
    if (!overlap || !modelGuess(row) || row.words.some((word) => word.locked || word.source === "manual")) return row;
    return { ...clearTiming(row), words: row.words.map(clearTiming) };
  });
  return { ...project, lines };
}

export function markLine(project: Project, id: string, start: number | null, end: number | null, fixEnd = end !== null) {
  const line = project.lines.find((row) => row.id === id);
  if (!line || start === null) throw new Error("Set the line start first.");
  const words = line.words.map((word) => {
    if (!modelGuess(word) || word.start_ms === null) return word;
    return word.start_ms < start || end === null || word.end_ms! > end ? clearTiming(word) : word;
  });
  const prepared = makeRoom(project, id, start, end);
  return editLine({ ...prepared, lines: prepared.lines.map((row) => row.id === id ? { ...row, words } : row) },
    id, start, end, fixEnd);
}

export function markLineAt(project: Project, line: Line, edge: "start" | "end", time: number) {
  if (edge === "end") return markLine(project, line.id, line.start_ms, time);
  const fixedEnd = line.source === "manual" && line.fixed_end !== false && line.end_ms !== null;
  const end = !fixedEnd && line.end_ms !== null && line.end_ms <= time ? null : line.end_ms;
  return markLine(project, line.id, time, end, fixedEnd);
}

export function editLine(project: Project, id: string, start: number | null, end: number | null, fixEnd = end !== null) {
  const index = project.lines.findIndex((line) => line.id === id);
  const line = project.lines[index];
  if (!line || line.locked) throw new Error("Unlock the line before changing its timing.");
  const prior = project.lines.slice(0, index).findLast((value) => value.start_ms !== null);
  const next = project.lines.slice(index + 1).find((value) => value.start_ms !== null);
  const minimum = prior?.end_ms ?? prior?.start_ms ?? 0;
  const maximum = next?.start_ms ?? project.audio.duration_ms;
  if (start === null || !Number.isInteger(start) || start < minimum || start >= maximum ||
      (end !== null && (!Number.isInteger(end) || end <= start || end > maximum))) {
    throw new Error("Choose a positive span between the neighboring lines.");
  }
  const words = line.words.filter((word) => word.start_ms !== null);
  if (words.some((word) => word.start_ms! < start || end === null || word.end_ms! > end)) {
    throw new Error("This span would exclude timed words. Adjust those words first.");
  }
  const edited: Line = { ...line, start_ms: start, end_ms: end, fixed_start: true, fixed_end: fixEnd,
    source: "manual", state: "aligned", reason: null, confidence: null };
  return { ...project, lines: project.lines.map((value) => value.id === id ? edited : value) };
}

export function editWord(project: Project, lineId: string, wordId: string, start: number, end: number) {
  const line = project.lines.find((value) => value.id === lineId);
  const index = line?.words.findIndex((value) => value.id === wordId) ?? -1;
  if (!line || index < 0 || line.locked || line.words[index].locked) throw new Error("Unlock the line and word before editing.");
  if (!Number.isInteger(start) || !Number.isInteger(end) || start < 0 || start >= end || end > project.audio.duration_ms) {
    throw new Error("Set the word start before its end, within the recording.");
  }
  const words = line.words.map((word, position) => {
    if (position === index) return { ...word, start_ms: start, end_ms: end,
      source: "manual" as const, state: "aligned" as const, reason: null, confidence: null };
    if (word.start_ms === null || (position < index ? word.end_ms! <= start : word.start_ms >= end)) return word;
    if (modelGuess(word)) return clearTiming(word);
    throw new Error("This overlaps another word. Adjust that word first.");
  });
  const fixedStart = line.start_ms !== null && line.source === "manual" && line.fixed_start !== false;
  const fixedEnd = line.end_ms !== null && line.source === "manual" && line.fixed_end !== false;
  if ((fixedStart && start < line.start_ms!) || (fixedEnd && end > line.end_ms!)) {
    throw new Error("This crosses a manual line boundary. Adjust the line first.");
  }
  const lineStart = Math.min(start, line.start_ms ?? start);
  const lineEnd = Math.max(end, line.end_ms ?? end);
  const prepared = makeRoom(project, lineId, lineStart, lineEnd);
  const edited = editLine({ ...prepared, lines: prepared.lines.map((row) => row.id === lineId ? { ...line, words } : row) },
    lineId, lineStart, lineEnd, fixedEnd);
  return { ...edited, lines: edited.lines.map((row) => row.id === lineId ? { ...row, fixed_start: fixedStart } : row) };
}

export function releaseTiming(project: Project, lineId: string, wordId?: string) {
  return {
    ...project,
    lines: project.lines.map((line) => {
      if (line.id !== lineId || line.locked) return line;
      if (!wordId) return { ...line, fixed_start: false, fixed_end: false };
      return { ...line, words: line.words.map((word) => word.id === wordId && !word.locked ? clearTiming(word) : word) };
    }),
  };
}

export function moveLine(project: Project, id: string, delta: number) {
  const line = project.lines.find((row) => row.id === id);
  if (!line || line.start_ms === null) throw new Error("Set the line start before moving it.");
  if (line.words.some((word) => word.locked && word.start_ms !== null)) throw new Error("Unlock the timed words before moving the line.");
  const words = line.words.map((word) => shiftTiming(word, delta));
  return editLine(
    { ...project, lines: project.lines.map((row) => row.id === id ? { ...line, words } : row) },
    id, line.start_ms + delta, line.end_ms === null ? null : line.end_ms + delta,
  );
}

export function offsetLines(project: Project, delta: number) {
  if (!Number.isInteger(delta)) throw new Error("Enter a whole number of milliseconds.");
  if (delta === 0) return project;
  const lines = project.lines.map((line) => {
    if (line.start_ms === null || line.locked || line.words.some((word) => word.locked)) return line;
    const words = line.words.map((word) => shiftTiming(word, delta));
    return { ...shiftTiming(line, delta), words };
  });
  let lastEnd = 0;
  for (const line of lines) {
    if (line.start_ms === null) continue;
    if (line.start_ms < lastEnd || line.start_ms >= project.audio.duration_ms ||
        (line.end_ms !== null && line.end_ms > project.audio.duration_ms)) {
      throw new Error("The offset would overlap a locked range or leave the recording.");
    }
    lastEnd = line.end_ms ?? line.start_ms;
  }
  return { ...project, lines };
}

function shiftTiming<T extends Timing>(timing: T, delta: number): T {
  if (timing.start_ms === null) return timing;
  return {
    ...timing, start_ms: timing.start_ms + delta, end_ms: timing.end_ms === null ? null : timing.end_ms + delta,
    confidence: null,
  };
}

function textEdit(project: Project, index: number, remove: number, replacement: Line[]) {
  const segments = project.raw_lyrics.split(/(\r\n|\n|\r)/g);
  const separator = segments[2 * index + 1] ?? segments[1] ?? "\n";
  segments.splice(2 * index, 2 * remove - 1, replacement.map((line) => line.text).join(separator));
  const lines = project.lines.toSpliced(index, remove, ...replacement);
  return { ...project, raw_lyrics: segments.join(""), lines, candidate: null };
}

function reshape(line: Line, text: string, words: Word[], start: number | null, end: number | null): Line {
  const timed = words.filter((word) => word.start_ms !== null);
  return {
    ...line, text, words, start_ms: start ?? timed[0]?.start_ms ?? null,
    end_ms: end ?? timed.at(-1)?.end_ms ?? null,
    fixed_start: start !== null && line.source === "manual" && line.fixed_start !== false,
    fixed_end: end !== null && line.source === "manual" && line.fixed_end !== false,
    confidence: null, state: start !== null || timed.length ? "uncertain" : "unmatched",
    source: start !== null || timed.length ? "manual" : null, reason: "structure_changed",
  };
}

function ensureReshapable(line: Line | undefined) {
  if (!line || line.locked || line.words.some((word) => word.locked)) {
    throw new Error("Select unlocked lines and words before changing their structure.");
  }
  return line;
}

export function splitLine(project: Project, id: string, beforeWord: string) {
  const index = project.lines.findIndex((line) => line.id === id);
  const line = ensureReshapable(project.lines[index]);
  const split = line.words.findIndex((word) => word.id === beforeWord);
  if (split < 1) throw new Error("Choose a word after the first word.");
  const boundary = line.words[split].char_start;
  const chars = Array.from(line.text);
  const leftWords = line.words.slice(0, split);
  const rightWords = line.words.slice(split).map((word) => ({
    ...word, char_start: word.char_start - boundary, char_end: word.char_end - boundary,
  }));
  const leftStart = line.source === "manual" || leftWords.some((word) => word.start_ms !== null) ? line.start_ms : null;
  const left = reshape(line, chars.slice(0, boundary).join(""), leftWords, leftStart, null);
  const rightEnd = rightWords.some((word) => word.start_ms !== null) ? line.end_ms : null;
  const right = reshape({ ...line, id: crypto.randomUUID() }, chars.slice(boundary).join(""), rightWords, null, rightEnd);
  return textEdit(project, index, 1, [left, right]);
}

export function mergeWithNext(project: Project, id: string) {
  const index = project.lines.findIndex((line) => line.id === id);
  const left = ensureReshapable(project.lines[index]);
  const right = ensureReshapable(project.lines[index + 1]);
  const prefix = left.text + (/\s$/.test(left.text) || /^\s/.test(right.text) ? "" : " ");
  const offset = Array.from(prefix).length;
  const words = [...left.words, ...right.words.map((word) => ({
    ...word, char_start: word.char_start + offset, char_end: word.char_end + offset,
  }))];
  return textEdit(project, index, 2, [reshape(left, prefix + right.text, words, left.start_ms ?? right.start_ms, right.end_ms ?? left.end_ms)]);
}
