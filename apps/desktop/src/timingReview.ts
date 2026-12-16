import type { Line, Project, Timing } from "./types";

export type Candidate = {
  id: string;
  signal: "mix" | "separated_vocals" | "vocal_stem";
  lines: Line[];
  matched_words?: number;
  reference_words?: number;
  preserved_words?: number;
};

export type PlaybackWindow = { start: number; end: number };
export type PlaybackLimit = PlaybackWindow & { mode: "sample" | "repeat" };
export type ReviewItem = { lineId: string; reasons: string[]; playback: PlaybackWindow };

const GAP_MS = 6_000;
const DISAGREEMENT_MS = 250;

export function timingInputKey(project: Project) {
  return JSON.stringify([
    project.project_id, project.raw_lyrics, project.audio.sha256, project.metadata.language,
    project.vocal_range ? [project.vocal_range.start_ms, project.vocal_range.end_ms] : null, project.stem ?? null,
  ]);
}

export function outstandingWords(project: Project, result: Candidate) {
  const missing = new Set(result.lines.flatMap((line) => line.words
    .filter((word) => word.start_ms === null).map((word) => word.id)));
  let editable = 0;
  let untimed = 0;
  for (const line of project.lines) {
    if (line.locked) continue;
    for (const word of line.words) {
      if (word.locked) continue;
      editable++;
      if (word.start_ms === null && missing.has(word.id)) untimed++;
    }
  }
  return { untimed, editable };
}

export function playbackAtBoundary(limit: PlaybackLimit | undefined, playing: boolean, position: number) {
  if (!limit || !playing || position < limit.end) return;
  return limit.mode === "repeat" ? "repeat" : "pause";
}

export function reviewItems(project: Project, candidates: Candidate[]): ReviewItem[] {
  const mix = new Map(candidates.find((candidate) => candidate.signal === "mix")?.lines.map((line) => [line.id, line]));
  const vocals = new Map(candidates.find((candidate) => candidate.signal === "separated_vocals")?.lines.map((line) => [line.id, line]));
  const futureStart = new Map<string, number>();
  let upcoming = project.audio.duration_ms;
  for (const line of project.lines.toReversed()) {
    futureStart.set(line.id, upcoming);
    if (line.start_ms !== null) upcoming = line.start_ms;
  }
  let lastEnd: number | null = null;
  const result: ReviewItem[] = [];
  for (const line of project.lines) {
    const previous = lastEnd;
    if (line.start_ms !== null) lastEnd = line.end_ms ?? line.start_ms;
    if (line.locked || !line.words.length) continue;
    const reasons = [];
    if (line.start_ms === null) reasons.push("Untimed line");
    else if (line.state === "uncertain") reasons.push("Partially matched");
    if (line.start_ms !== null && previous !== null && line.start_ms - previous >= GAP_MS) {
      reasons.push("Long gap before line");
    }
    const raw = mix.get(line.id);
    const stem = vocals.get(line.id);
    if (raw && stem && (different(raw.start_ms, stem.start_ms) || different(raw.end_ms, stem.end_ms)
      || raw.words.some((word, index) => {
        const alternate = stem.words[index];
        return alternate && alternate.id === word.id &&
          (different(word.start_ms, alternate.start_ms) || different(word.end_ms, alternate.end_ms));
      }))) {
      reasons.push("The suggested timings differ");
    }
    if (!reasons.length) continue;
    const next = futureStart.get(line.id) ?? project.audio.duration_ms;
    const first = line.start_ms ?? previous ?? Math.max(0, next - 4_000);
    const start = Math.max(0, Math.min(first - 500, project.audio.duration_ms - 1));
    const estimatedEnd = line.end_ms ?? Math.min(next, first + 4_000);
    const end = Math.min(project.audio.duration_ms, Math.max(first + 1_500, estimatedEnd + 500));
    result.push({ lineId: line.id, reasons, playback: { start, end } });
  }
  return result;
}

function different(first: number | null, second: number | null) {
  if (first === null || second === null) return first !== second;
  return Math.abs(first - second) >= DISAGREEMENT_MS;
}

function copyTiming<T extends Timing>(source: T, target: T, shift: number): T {
  return {
    ...target,
    start_ms: source.start_ms === null ? null : source.start_ms + shift,
    end_ms: source.end_ms === null ? null : source.end_ms + shift,
    source: source.start_ms === null ? null : "manual",
    state: source.state,
    confidence: null,
    reason: source.reason,
  };
}

function sameText(first: string, second: string) {
  return first.normalize("NFKC").trim().toLowerCase() === second.normalize("NFKC").trim().toLowerCase();
}

export function copySectionTiming(project: Project, firstId: string, lastId: string, destinationId: string, at: number) {
  const first = project.lines.findIndex((line) => line.id === firstId);
  const last = project.lines.findIndex((line) => line.id === lastId);
  const destination = project.lines.findIndex((line) => line.id === destinationId);
  if (first < 0 || last < first || destination <= last) {
    throw new Error("Choose a source section and a later repetition.");
  }
  const source = project.lines.slice(first, last + 1);
  const firstStart = source[0].start_ms;
  if (firstStart === null) throw new Error("Time the first line of the source section before copying.");
  const target = project.lines.slice(destination, destination + source.length);
  if (source.length !== target.length || source.some((line, index) =>
    !sameText(line.text, target[index].text) || line.words.length !== target[index].words.length ||
    line.words.some((word, wordIndex) => !sameText(word.text, target[index].words[wordIndex].text)))) {
    throw new Error("The destination must repeat the same lyrics in the same order.");
  }
  if (target.some((line) => line.locked || line.words.some((word) => word.locked || word.source === "manual"))) {
    throw new Error("The destination contains locked timing or manual word anchors.");
  }
  const shift = at - firstStart;
  const replacement = source.map((line, index) => ({
    ...copyTiming(line, target[index], shift),
    fixed_start: line.start_ms !== null,
    fixed_end: line.end_ms !== null,
    words: line.words.map((word, wordIndex) => copyTiming(word, target[index].words[wordIndex], shift)),
  }));
  const lines = project.lines.toSpliced(destination, source.length, ...replacement);
  let previous = 0;
  for (const line of lines) {
    if (line.start_ms === null) continue;
    if (!Number.isInteger(line.start_ms) || line.start_ms < previous ||
      line.start_ms >= project.audio.duration_ms || (line.end_ms ?? 0) > project.audio.duration_ms) {
      throw new Error("The copied section would overlap another line or extend past the audio.");
    }
    previous = line.end_ms ?? line.start_ms;
  }
  return { project: { ...project, lines }, replacement };
}
