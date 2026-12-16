export type Timing = {
  id: string;
  text: string;
  start_ms: number | null;
  end_ms: number | null;
  state: "aligned" | "unmatched" | "uncertain";
  source: "manual" | "model" | "imported" | null;
  locked: boolean;
  confidence: number | null;
  reason: string | null;
};

export type Word = Timing & { char_start: number; char_end: number };
export type Line = Timing & { words: Word[]; fixed_start?: boolean; fixed_end?: boolean };
export type VocalRange = { start_ms: number | null; end_ms: number | null };
export type AudioAsset = {
  path: string;
  sha256: string;
  duration_ms: number;
  sample_rate: number;
  channels: number;
};
export type Project = {
  schema_version: 1;
  project_id: string;
  revision: number;
  created_at: string;
  raw_lyrics: string;
  lrclib_record_id?: number;
  audio: AudioAsset;
  stem?: AudioAsset & { offset_ms: number };
  vocal_range?: VocalRange;
  metadata: { title: string; artist: string; album: string; language: string };
  candidate: Record<string, unknown> | null;
  lines: Line[];
};

export type Opened = { snapshot: Project; media: string | null };
export type LibraryProject = { id: string; revision: number; title: string; artist: string };
