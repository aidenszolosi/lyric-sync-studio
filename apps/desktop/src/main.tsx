import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import { getCurrentWindow } from "@tauri-apps/api/window";
import { useEffect, useMemo, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { Waveform, type Transport } from "./Waveform";
import { Lookup, type ImportedLyrics } from "./Lookup";
import { Setup, type SetupStatus } from "./Setup";
import { StemControls } from "./StemControls";
import { MusicVideo } from "./MusicVideo";
import { TimingReview, audioName } from "./TimingReviewPanel";
import { copySectionTiming, outstandingWords, reviewItems, timingInputKey, type Candidate, type PlaybackLimit } from "./timingReview";
import { atOrBefore, clearVocalRange, clock, editWord, markLine, markLineAt, mergeWithNext, moveLine,
  offsetLines, releaseTiming, setVocalBoundary, splitLine, useEditor } from "./timeline";
import type { LibraryProject, Line, Opened, Project, Word } from "./types";
import "./studio.css";

type AlignmentSelection = {
  first_line_id: string; last_line_id: string; first_word_id?: string; last_word_id?: string;
};
type TimingSource = Candidate["signal"];
const NO_SUGGESTIONS: Candidate[] = [];
const searchStages: Record<string, string> = {
  decoding_master: "Reading the original song",
  preparing_vocal_separator: "Preparing vocal isolation",
  decoding_for_vocal_separation: "Reading audio for vocal isolation",
  separating_vocals: "Isolating vocals",
  decoding_vocal_stem: "Reading the linked vocal file",
  inference: "Listening for words",
  alignment: "Matching words to the audio",
};

function nameOf(project: Project) {
  return project.metadata.title || project.audio.path.split(/[\\/]/).at(-1)?.replace(/\.[^.]+$/, "") || "Untitled";
}

function timingScope(project: Project, selection: AlignmentSelection) {
  const first = project.lines.findIndex((line) => line.id === selection.first_line_id) + 1;
  const last = project.lines.findIndex((line) => line.id === selection.last_line_id) + 1;
  if (selection.first_word_id) {
    return (selection.first_word_id === selection.last_word_id ? "the selected word" : "the selected words")
      + " on line " + first;
  }
  return first === last ? "line " + first : "lines " + first + "–" + last;
}

function Boundaries({ line, word, onSave, readPlayhead, seek, canMark }: {
  line: Line; word?: Word; onSave: (start: number | null, end: number | null) => void;
  readPlayhead: () => number; seek: (time: number) => void; canMark: boolean;
}) {
  const target = word || line;
  const [start, setStart] = useState(target.start_ms?.toString() || "");
  const [end, setEnd] = useState(target.end_ms?.toString() || "");
  const locked = line.locked || !!word?.locked;
  function markStart() {
    const time = readPlayhead();
    setStart(String(time));
    setEnd("");
  }
  return <form onSubmit={(event) => {
    event.preventDefault();
    onSave(start === "" ? null : Number(start), end === "" ? null : Number(end));
  }}>
    {word && <div className="edit-tools">
      <button type="button" disabled={!canMark || locked} onClick={markStart}>Word start here</button>
      <button type="button" disabled={!canMark || locked || start === ""} onClick={() => {
        const time = readPlayhead();
        setEnd(String(time));
        onSave(Number(start), time);
      }}>Word end here</button>
    </div>}
    {word && <p className="timing-hint">Set both times to keep this word fixed when finding new timings.</p>}
    <div className="fields">
      <label>Start (ms)<input type="number" min="0" inputMode="numeric" value={start} disabled={locked} onChange={(event) => setStart(event.target.value)} required /></label>
      <label>End (ms)<input type="number" min="1" inputMode="numeric" value={end} disabled={locked} onChange={(event) => setEnd(event.target.value)} required={!!word} /></label>
    </div>
    <div className="edit-tools">
      <button disabled={locked} type="submit">Save timing</button>
      <button disabled={!canMark || target.start_ms === null} type="button" onClick={() => {
        if (target.start_ms !== null) seek(target.start_ms);
      }}>Go to start</button>
    </div>
  </form>;
}

function Studio() {
  const { snapshot, previous, next, open, apply, undo, redo } = useEditor();
  const [library, setLibrary] = useState<LibraryProject[]>([]);
  const [media, setMedia] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string>();
  const [wordId, setWordId] = useState<string>();
  const [playhead, setPlayhead] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState(1);
  const [playbackLimit, setPlaybackLimit] = useState<PlaybackLimit>();
  const [zoom, setZoom] = useState(0);
  const [step, setStep] = useState(50);
  const [latency, setLatency] = useState(0);
  const [offset, setOffset] = useState(0);
  const [theme, setTheme] = useState(() => localStorage.getItem("lyricsync-theme") || "dark");
  const [busy, setBusy] = useState(false);
  const [screen, setScreen] = useState<"start" | "new" | "edit" | "project" | "video">("start");
  const [lyrics, setLyrics] = useState("");
  const [lyricsImport, setLyricsImport] = useState<(ImportedLyrics & { original: string }) | null>(null);
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");
  const [format, setFormat] = useState("lrc");
  const [partial, setPartial] = useState(false);
  const [aligning, setAligning] = useState<string | null>(null);
  const [candidate, setCandidate] = useState<{ base: Project; id: string; scope: string } | null>(null);
  const [timingSource, setTimingSource] = useState<TimingSource>("mix");
  const [results, setResults] = useState<{ key: string; suggestions: Candidate[] }>();
  const [rangeStart, setRangeStart] = useState<string>();
  const [wordRangeStart, setWordRangeStart] = useState<string>();
  const [reviewTarget, setReviewTarget] = useState<string>();
  const [focused, setFocused] = useState(false);
  const [sourceSection, setSourceSection] = useState<{ first: string; last: string }>();
  const [copyPreview, setCopyPreview] = useState<ReturnType<typeof copySectionTiming> & { base: Project }>();
  const [reviewOpen, setReviewOpen] = useState(false);
  const [stage, setStage] = useState("");
  const [preview, setPreview] = useState<string | null>(null);
  const [lookupOpen, setLookupOpen] = useState<"project" | "search" | null>(null);
  const [setupOpen, setSetupOpen] = useState<"engine" | "vocals" | null>(null);
  const [setupStatus, setSetupStatus] = useState<SetupStatus | null>(null);
  const [audioSetupRevision, setAudioSetupRevision] = useState(0);
  const previewDialog = useRef<HTMLDialogElement>(null);
  const mediaControls = useRef<Transport | null>(null);
  const saved = useRef<{ draft: Project; revision: number } | null>(null);
  const saving = useRef<Promise<boolean> | null>(null);
  const journalSequence = useRef(0);
  const pendingVocals = useRef<{ project: string; selection?: AlignmentSelection } | undefined>(undefined);
  const suggestionRequest = useRef(0);
  const [savedDraft, setSavedDraft] = useState<Project | null>(null);

  function refreshLibrary() {
    return invoke<LibraryProject[]>("list_projects").then(setLibrary).catch((cause) => setError(String(cause)));
  }

  useEffect(() => { void refreshLibrary(); }, []);
  useEffect(() => {
    void invoke<SetupStatus>("setup_status").then((result) => {
      setSetupStatus(result);
      if (!result.runtime || !result.tools || !result.model) setSetupOpen("engine");
    }).catch((cause) => setError(String(cause)));
  }, []);
  useEffect(() => {
    const window = getCurrentWindow();
    const listener = window.onCloseRequested(async (event) => {
      if (useEditor.getState().snapshot === saved.current?.draft || !useEditor.getState().snapshot) return;
      event.preventDefault();
      if (await save()) await window.destroy();
    });
    void listener.catch((cause) => setError(String(cause)));
    return () => { void listener.then((unlisten) => unlisten(), () => {}); };
  }, []);
  useEffect(() => {
    const listener = listen<{ project: string; stage: string; fraction: number | null }>("align-progress", ({ payload }) => {
      if (payload.project === useEditor.getState().snapshot?.project_id) {
        const fraction = payload.fraction === null ? "" : ` ${Math.round(payload.fraction * 100)}%`;
        setStage((searchStages[payload.stage] ?? payload.stage.replaceAll("_", " ")) + fraction);
      }
    });
    void listener.catch((cause) => setError(String(cause)));
    return () => { void listener.then((unlisten) => unlisten(), () => {}); };
  }, []);
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem("lyricsync-theme", theme);
  }, [theme]);
  useEffect(() => {
    if (preview !== null && !previewDialog.current?.open) previewDialog.current?.showModal();
  }, [preview]);

  const selected = snapshot?.lines.find((line) => line.id === selectedId);
  const word = selected?.words.find((item) => item.id === wordId);
  const focusedTiming = useMemo(() => word && selected?.locked ? { ...word, locked: true } : word ?? selected,
    [word, selected]);
  const vocalRange = snapshot?.vocal_range;
  const inputKey = useMemo(() => snapshot ? timingInputKey(snapshot) : undefined, [snapshot]);
  const savedInputKey = useMemo(() => savedDraft ? timingInputKey(savedDraft) : undefined, [savedDraft]);
  const suggestions = results?.key === inputKey ? results?.suggestions ?? NO_SUGGESTIONS : NO_SUGGESTIONS;
  const source = timingSource === "vocal_stem" && !snapshot?.stem ? "mix" : timingSource;
  const selectedSuggestion = candidate?.base === snapshot ? candidate : null;
  const mostRelevant = suggestions.find((suggestion) => suggestion.signal === source) ?? suggestions[0];
  const missing = useMemo(() => snapshot && mostRelevant ? outstandingWords(snapshot, mostRelevant).untimed : 0,
    [snapshot, mostRelevant]);
  const canSuggestIsolation = missing >= 3 && mostRelevant?.signal === "mix" &&
    !suggestions.some((suggestion) => suggestion.signal === "separated_vocals");
  const readPlayhead = () => mediaControls.current?.time() ?? playhead;
  const seek = (time: number) => {
    if (playbackLimit && (time < playbackLimit.start || time >= playbackLimit.end)) setPlaybackLimit(undefined);
    mediaControls.current?.seek(time);
  };
  const timed = useMemo(() => snapshot?.lines.filter((line) => line.start_ms !== null) || [], [snapshot]);
  const active = atOrBefore(timed, playhead);
  const activeWords = active?.words.filter((line) => line.start_ms !== null) || [];
  const activeWord = atOrBefore(activeWords, playhead);
  const duration = snapshot?.audio.duration_ms ?? 0;
  const totalWords = snapshot?.lines.reduce((count, line) => count + line.words.length, 0) ?? 0;
  const matchedWords = snapshot?.lines.reduce((count, line) => count + line.words.filter((item) => item.start_ms !== null).length, 0) ?? 0;
  const dirty = !!snapshot && snapshot !== savedDraft;
  const review = useMemo(() => snapshot ? reviewItems(snapshot, suggestions) : [], [snapshot, suggestions]);
  const reviewIndex = review.findIndex((item) => item.lineId === selectedId);
  const canAcceptReview = !!selected && selected.start_ms !== null && !selected.locked &&
    (reviewIndex >= 0 || reviewTarget === selected.id);
  const selectionLines = useMemo(() => {
    if (!snapshot || !selected) return [];
    const at = snapshot.lines.indexOf(selected);
    const anchor = rangeStart ? snapshot.lines.findIndex((line) => line.id === rangeStart) : at;
    return snapshot.lines.slice(Math.min(at, anchor < 0 ? at : anchor), Math.max(at, anchor) + 1);
  }, [snapshot, selected, rangeStart]);
  const selectedScope = selectionLines.length > 1 ? "these lines" : word ?
    (wordRangeStart && wordRangeStart !== word.id ? "these words" : "this word") : "this line";
  const canFindTimings = !busy && !!media && !!totalWords && !aligning && setupStatus !== null;
  const focusWindow = useMemo(() => {
    if (!focused || !selected) return;
    const item = review.find((entry) => entry.lineId === selected.id);
    if (item) return item.playback;
    const start = selected.start_ms ?? 0;
    return { start: Math.max(0, start - 650), end: Math.min(duration, (selected.end_ms ?? start + 3_000) + 650) };
  }, [focused, selected, review, duration]);
  const comparison = useMemo(() => selected && reviewOpen ? suggestions.flatMap((pass) => {
    const line = pass.lines.find((row) => row.id === selected.id);
    return line ? [{ label: audioName(pass.signal), line, color: pass.signal === "mix" ? "#a8ceff" : "#ebad88" }] : [];
  }) : undefined, [suggestions, reviewOpen, selected]);

  function refreshSuggestions(project: Project) {
    const key = timingInputKey(project);
    const request = ++suggestionRequest.current;
    const stillCurrent = () => {
      const draft = useEditor.getState().snapshot;
      return suggestionRequest.current === request && draft && saved.current &&
        timingInputKey(draft) === key && timingInputKey(saved.current.draft) === key;
    };
    return invoke<Candidate[]>("list_alignment_passes", { id: project.project_id }).then((next) => {
      if (stillCurrent()) setResults({ key, suggestions: next });
    }).catch((cause) => { if (stillCurrent()) setError(String(cause)); });
  }

  useEffect(() => {
    if (snapshot && inputKey === savedInputKey) void refreshSuggestions(snapshot);
  }, [inputKey, savedInputKey]);

  function load(data: Opened, remember = false) {
    const project = data.snapshot;
    const keepSelection = remember && useEditor.getState().snapshot?.project_id === project.project_id;
    saved.current = { draft: project, revision: project.revision };
    setSavedDraft(project);
    setMedia(data.media);
    if (keepSelection) {
      apply(project);
      if (!project.lines.some((line) => line.id === selectedId)) {
        setSelectedId(project.lines.find((line) => line.words.length)?.id);
        setWordId(undefined);
      }
    } else {
      setPlaying(false);
      setPlayhead(0);
      setPlaybackLimit(undefined);
      setTimingSource("mix");
      setCandidate(null);
      setReviewTarget(undefined);
      setRangeStart(undefined);
      setWordRangeStart(undefined);
      setSourceSection(undefined);
      setCopyPreview(undefined);
      setSelectedId(project.lines.find((line) => line.words.length)?.id);
      setWordId(undefined);
      open(project);
      void invoke<Project | null>("recover_draft", { id: project.project_id }).then((recovered) => {
        if (recovered && useEditor.getState().snapshot === project) {
          apply(recovered);
          setStatus("Recovered edits from an interrupted save.");
        }
      }).catch((cause) => setError(String(cause)));
    }
    setScreen("project");
  }

  async function save(): Promise<boolean> {
    if (saving.current && !await saving.current) return false;
    const draft = useEditor.getState().snapshot;
    if (!draft || draft === saved.current?.draft) return true;
    const previousSave = saved.current;
    if (!previousSave || draft.project_id !== previousSave.draft.project_id) return false;
    const revision = previousSave.revision + 1;
    const promise = invoke("save_revision", { snapshot: { ...draft, revision }, expected: previousSave.revision })
      .then(() => {
        saved.current = { draft, revision };
        setSavedDraft(draft);
        setError("");
        return true;
      })
      .catch((cause) => { setError(String(cause)); return false; })
      .finally(() => { saving.current = null; });
    saving.current = promise;
    return promise;
  }

  useEffect(() => {
    if (!dirty || busy) return;
    const revision = saved.current?.revision;
    if (snapshot && revision !== undefined) {
      journalSequence.current = Math.max(journalSequence.current + 1, Date.now() * 1_000);
      void invoke("journal_draft", { snapshot, expected: revision, sequence: journalSequence.current })
        .catch((cause) => setError(String(cause)));
    }
    const timeout = window.setTimeout(() => { void save(); }, 650);
    return () => window.clearTimeout(timeout);
  }, [snapshot, savedDraft, dirty, busy]);

  async function projectAction(action: () => Promise<Opened | null>, remember = false) {
    setBusy(true);
    setError("");
    setStatus("");
    try {
      if (!await save()) return;
      const result = await action();
      if (result) {
        load(result, remember);
        await refreshLibrary();
        return true;
      }
    } catch (cause) {
      setError(String(cause));
    } finally {
      setBusy(false);
    }
  }

  function openLyricsEditor(text: string, imported?: ImportedLyrics) {
    setLyrics(text);
    setLyricsImport(imported ? { ...imported, original: text } : null);
    setScreen("edit");
    setLookupOpen(null);
  }

  function newProject() {
    setLyrics("");
    setLyricsImport(null);
    setScreen("new");
  }

  function chooseAudio(findLyrics: boolean) {
    if (setupStatus && (!setupStatus.runtime || !setupStatus.tools)) {
      setSetupOpen("engine");
      return;
    }
    const reference = lyrics.trim() ? lyrics : "";
    void projectAction(() => invoke("create_project", { lyrics: reference, allowEmpty: findLyrics })).then((created) => {
      if (created && findLyrics) setLookupOpen("project");
    });
  }

  function act(fn: () => void) {
    if (busy) return;
    setError("");
    try { fn(); } catch (cause) { setError(String(cause)); }
  }

  function stopLimitedPlayback() {
    if (playbackLimit) mediaControls.current?.pause();
    setPlaybackLimit(undefined);
  }

  function choose(line: Line, extend = false) {
    stopLimitedPlayback();
    setRangeStart(extend ? rangeStart ?? selectedId ?? line.id : undefined);
    setSelectedId(line.id);
    setWordId(undefined);
    setWordRangeStart(undefined);
    setReviewTarget(undefined);
  }

  function reviewLine(index: number) {
    if (!snapshot || !review.length) return;
    const item = review[(index + review.length) % review.length];
    const line = snapshot.lines.find((row) => row.id === item.lineId);
    if (!line) return;
    choose(line);
    setReviewTarget(item.lineId);
    setFocused(true);
    seek(line.start_ms ?? item.playback.start);
    document.getElementById(`line-${line.id}`)?.scrollIntoView({ block: "nearest" });
  }

  function acceptReview() {
    if (!snapshot || !selected || !canAcceptReview) return;
    act(() => {
      apply({ ...snapshot, lines: snapshot.lines.map((line) => line.id === selected.id ? { ...line, locked: true } : line) });
      if (review.length > (reviewIndex >= 0 ? 1 : 0)) reviewLine(reviewIndex + 1);
      else {
        stopLimitedPlayback();
        setReviewTarget(undefined);
      }
    });
  }

  function playReviewSample() {
    const item = review.find((row) => row.lineId === selectedId);
    const starts = comparison?.flatMap(({ line }) => line.start_ms !== null ? [line.start_ms] : []) ?? [];
    const ends = comparison?.flatMap(({ line }) => line.end_ms !== null ? [line.end_ms] : []) ?? [];
    const at = selected?.start_ms ?? item?.playback.start;
    if (at === undefined) return;
    const start = Math.max(0, Math.min(at, ...starts) - 500);
    const end = Math.min(duration, start + 12_000,
      Math.max(selected?.end_ms ?? item?.playback.end ?? at + 2_000, ...ends) + 500);
    setPlaybackLimit({ start, end, mode: "sample" });
    mediaControls.current?.play(start);
  }

  function useSuggestedTimings(id: string, lines?: string[]) {
    if (!snapshot) return;
    stopLimitedPlayback();
    void projectAction(async () => {
      const updated = await invoke<Opened>("apply_candidate", { id: snapshot.project_id, candidate: id, selected: lines });
      setCandidate(null);
      setStatus("Suggested timings saved.");
      return updated;
    }, true);
  }

  function nudgeEdge(edge: "start" | "end", amount: number) {
    if (!snapshot || !selected) return;
    const target = word ?? selected;
    const value = edge === "start" ? target.start_ms : target.end_ms;
    if (value === null) return;
    act(() => {
      if (word && word.start_ms !== null && word.end_ms !== null) {
        apply(editWord(snapshot, selected.id, word.id, word.start_ms + (edge === "start" ? amount : 0),
          word.end_ms + (edge === "end" ? amount : 0)));
      } else apply(markLineAt(snapshot, selected, edge, value + amount));
    });
  }

  function selectedAlignment() {
    if (!selected || !selectionLines.length) return;
    const scope: AlignmentSelection = {
      first_line_id: selectionLines[0].id,
      last_line_id: selectionLines.at(-1)!.id,
    };
    if (word && selectionLines.length === 1) {
      const a = selected.words.findIndex((item) => item.id === (wordRangeStart ?? word.id));
      const b = selected.words.indexOf(word);
      if (a >= 0 && b >= 0) {
        scope.first_word_id = selected.words[Math.min(a, b)].id;
        scope.last_word_id = selected.words[Math.max(a, b)].id;
      }
    }
    return scope;
  }

  function changeLine(id: string, start: number | null, end: number | null) {
    act(() => { if (snapshot) apply(markLine(snapshot, id, start, end)); });
  }

  function markSelected(edge: "start" | "end") {
    act(() => {
      if (snapshot && selected?.words.length && media) apply(markLineAt(snapshot, selected, edge, readPlayhead()));
    });
  }

  function regionEdit(id: string, start: number, end: number) {
    act(() => {
      if (!snapshot) return;
      if (word?.id === id && selected) {
        apply(editWord(snapshot, selected.id, word.id, start, end));
        return;
      }
      const before = snapshot.lines.find((line) => line.id === id);
      if (!before || before.start_ms === null) return;
      if (before.end_ms === null || before.end_ms - before.start_ms === end - start) {
        apply(moveLine(snapshot, id, start - before.start_ms));
      } else {
        apply(markLine(snapshot, id, start, end));
      }
    });
  }

  function tap() {
    act(() => {
      if (!snapshot || !selected?.words.length || !media) return;
      const start = Math.max(0, Math.round(readPlayhead() - latency));
      apply(markLineAt(snapshot, selected, "start", start));
      const index = snapshot.lines.indexOf(selected);
      const following = snapshot.lines.slice(index + 1).find((line) => line.words.length && !line.locked);
      if (following) {
        choose(following);
        document.getElementById(`line-${following.id}`)?.scrollIntoView({ block: "nearest" });
      }
    });
  }

  useEffect(() => {
    function keyboard(event: KeyboardEvent) {
      const target = event.target instanceof HTMLElement ? event.target : null;
      if (target?.closest("input,textarea,select,[contenteditable],dialog")) return;
      if (busy || screen !== "project") return;
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "s") {
        event.preventDefault();
        void save();
      } else if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "z") {
        event.preventDefault();
        if (event.shiftKey) redo();
        else undo();
      } else if (event.code === "Space" && media && !target?.closest("button")) {
        event.preventDefault();
        mediaControls.current?.toggle();
      } else if (event.altKey && ["ArrowLeft", "ArrowRight"].includes(event.key)) {
        event.preventDefault();
        nudgeEdge(event.shiftKey ? "end" : "start", event.key === "ArrowLeft" ? -step : step);
      } else if (!event.repeat && reviewOpen && !event.ctrlKey && !event.altKey && !event.metaKey && event.key.toLowerCase() === "a") {
        event.preventDefault();
        acceptReview();
      } else if (!event.repeat && !event.ctrlKey && !event.altKey && !event.metaKey && event.key.toLowerCase() === "t" && media) {
        event.preventDefault();
        tap();
      } else if (!event.repeat && !event.ctrlKey && !event.altKey && !event.metaKey && media &&
        ["s", "e"].includes(event.key.toLowerCase())) {
        event.preventDefault();
        markSelected(event.key.toLowerCase() === "s" ? "start" : "end");
      }
    }
    window.addEventListener("keydown", keyboard);
    return () => window.removeEventListener("keydown", keyboard);
  });

  async function runExport(previewOnly = false) {
    if (!snapshot) return;
    setBusy(true);
    setStatus("");
    try {
      if (!await save()) return;
      if (previewOnly) {
        setPreview(await invoke<string>("preview_export", { id: snapshot.project_id, format, partial }));
      } else if (await invoke<boolean>("export_project", { id: snapshot.project_id, format, partial })) {
        setStatus("Export saved.");
        previewDialog.current?.close();
        setPreview(null);
      }
    } catch (cause) {
      setError(String(cause));
    } finally {
      setBusy(false);
    }
  }

  async function align(signal: TimingSource, components = setupStatus, selection?: AlignmentSelection) {
    if (!snapshot || aligning || !components) return;
    stopLimitedPlayback();
    const separateVocals = signal === "separated_vocals";
    const useStem = signal === "vocal_stem";
    if (!components.runtime || !components.tools || !components.model || (separateVocals && !components.separator)) {
      if (separateVocals) pendingVocals.current = { project: snapshot.project_id, selection };
      setSetupOpen(separateVocals ? "vocals" : "engine");
      return;
    }
    if (!await save()) return;
    const base = saved.current?.draft;
    if (!base || base.project_id !== snapshot.project_id) return;
    const id = base.project_id;
    setAligning(id);
    setCandidate(null);
    setError("");
    setStatus("");
    setStage("Starting timing search");
    try {
      const candidateId = await invoke<string>("start_job", { id, separateVocals, selection, useStem });
      const draft = useEditor.getState().snapshot;
      if (!draft || draft.project_id !== id) return;
      if (selection) {
        if (draft !== base) {
          setStatus("The timings changed during the search. Find new suggestions for the current selection.");
          return;
        }
        setCandidate({ base, id: candidateId, scope: timingScope(base, selection) });
      } else {
        await refreshSuggestions(base);
        if (timingInputKey(draft) !== timingInputKey(base)) return;
      }
      setReviewOpen(true);
      setStatus(audioName(signal) + " timing suggestions are ready to review.");
    } catch (cause) {
      const message = String(cause);
      if (message.includes("Open Setup and choose Update local engine")) {
        setSetupStatus((current) => current ? { ...current, runtime: false } : current);
        setSetupOpen("engine");
        setError(message);
      } else if (message.includes("Missing or corrupt model files")) {
        if (separateVocals) pendingVocals.current = { project: id, selection };
        setSetupStatus((current) => current ? { ...current, model: false } : current);
        setSetupOpen(separateVocals ? "vocals" : "engine");
      } else if (message.includes("Install or repair vocal separation")) {
        pendingVocals.current = { project: id, selection };
        setSetupStatus((current) => current ? { ...current, separator: false } : current);
        setSetupOpen("vocals");
      } else {
        setError(message);
      }
    } finally {
      setAligning(null);
      setStage("");
    }
  }

  return <div className="studio">
    <header className="top">
      <div className="identity"><span className="mark" aria-hidden="true"><i/><i/><i/><i/></span><strong>LyricSync Studio</strong></div>
      <div className="top-actions">
        <button onClick={() => setSetupOpen("engine")} disabled={!!aligning || busy}>Setup</button>
        <button onClick={() => setTheme(theme === "dark" ? "light" : "dark")}>{theme === "dark" ? "Light mode" : "Dark mode"}</button>
        <button disabled={busy || !dirty} onClick={() => void save()}>Save</button>
      </div>
    </header>
    <div className="desk">
      <aside className="library" aria-label="Projects">
        <div className="pane-title"><h2>Projects</h2><button disabled={busy} className="icon" title="New project" aria-label="New project" onClick={newProject}>+</button></div>
        <button className="open-button" disabled={busy} onClick={() => void projectAction(() => invoke("import_project"))}>Open project JSON</button>
        <ul className="project-list">
          {library.map((item) => <li key={item.id}><button aria-current={snapshot?.project_id === item.id ? "page" : undefined} disabled={busy} onClick={() => void projectAction(() => invoke("open_project", { id: item.id }))}>
            <span>{item.title}</span>{item.artist && <small>{item.artist}</small>}
          </button></li>)}
        </ul>
      </aside>
      {screen === "new" || screen === "edit" ? <section className="welcome">
        <h1>{screen === "new" ? "New project" : "Edit lyrics"}</h1>
        {screen === "edit" && lyricsImport && <p>Editing lyrics from LRCLIB record {lyricsImport.recordId}.</p>}
        <label htmlFor="reference">Reference lyrics</label>
        <textarea id="reference" placeholder="Paste or type the lyrics…" value={lyrics} onChange={(event) => setLyrics(event.target.value)} />
        <div className="button-row">
          {screen === "edit" && snapshot ?
            <button className="accent" disabled={busy || !lyrics.trim()} onClick={() => void projectAction(() => {
              const original = lyricsImport?.original ?? snapshot.raw_lyrics;
              const crlf = original.includes("\r\n") && !original.replaceAll("\r\n", "").includes("\n");
              const imported = lyricsImport ? {
                recordId: lyricsImport.recordId, publishBack: lyricsImport.publishBack, includeVersions: lyricsImport.includeVersions,
              } : undefined;
              return invoke("edit_lyrics", {
                id: snapshot.project_id, lyrics: crlf ? lyrics.replace(/\r?\n/g, "\r\n") : lyrics, imported,
              });
            }, true)}>Save lyrics</button> :
            <>
              <button className="accent" disabled={busy} onClick={() => setLookupOpen("search")}>Find recording on LRCLIB</button>
              <button disabled={busy} onClick={() => chooseAudio(true)}>Choose audio and find lyrics</button>
              <button disabled={busy || !lyrics.trim()} onClick={() => chooseAudio(false)}>Choose source audio</button>
            </>}
          {snapshot && <button disabled={busy} onClick={() => setScreen("project")}>Return to project</button>}
        </div>
      </section> : snapshot && screen === "video" ?
        <MusicVideo key={snapshot.project_id} project={snapshot} title={nameOf(snapshot)} selected={selected}
          mediaReady={!!media} engineReady={!!(setupStatus?.runtime && setupStatus.tools)}
          busy={busy} setBusy={setBusy} save={save} onBack={() => setScreen("project")} onSetup={() => setSetupOpen("engine")} />
      : snapshot ? <>
        <section className="workspace">
          <div className="track">
            <div><h1>{nameOf(snapshot)}</h1><p>{snapshot.metadata.artist || "Local project"} <span aria-hidden="true">·</span> {clock(duration)}</p></div>
            <div className="button-row track-actions">
              <button disabled={busy} onClick={() => { mediaControls.current?.pause(); setScreen("video"); }}>Music video</button>
              <button onClick={() => setLookupOpen("project")} disabled={busy}>LRCLIB lyrics</button>
              <button onClick={() => void projectAction(() => invoke("relink_audio", { id: snapshot.project_id }))} disabled={busy}>{media ? "Relink audio" : "Link audio"}</button>
            </div>
          </div>
          <section className="transport" aria-label="Audio transport">
            <button className="accent" onClick={() => {
              if (playbackLimit?.mode === "sample") setPlaybackLimit(undefined);
              mediaControls.current?.toggle();
            }} disabled={!media}>{playing ? "Pause" : "Play"}</button>
            <output className="clock" aria-label="Playhead">{clock(playhead)}</output>
            <input type="range" aria-label="Seek" min="0" max={duration || 1} value={Math.min(playhead, duration)} disabled={!media}
              onChange={(event) => seek(Number(event.target.value))}/>
            <label className="speed"><span className="sr-only">Playback speed</span><select value={speed} onChange={(event) => setSpeed(Number(event.target.value))}>
              {[0.5, 0.75, 1, 1.25, 1.5, 2].map((value) => <option key={value} value={value}>{value}×</option>)}
            </select></label>
            <button disabled={!media || (playbackLimit?.mode !== "repeat"
              && (focusedTiming?.start_ms == null || focusedTiming.end_ms === null))}
              aria-pressed={playbackLimit?.mode === "repeat"} onClick={() => {
              if (playbackLimit?.mode === "repeat") setPlaybackLimit(undefined);
              else if (focusedTiming?.start_ms != null && focusedTiming.end_ms !== null) {
                setPlaybackLimit({ mode: "repeat", start: focusedTiming.start_ms, end: focusedTiming.end_ms });
                mediaControls.current?.seek(focusedTiming.start_ms);
              }
            }}>Repeat selection</button>
          </section>
          <Waveform key={audioSetupRevision} projectId={snapshot.project_id} media={media} duration={duration} selected={focusedTiming} vocalRange={vocalRange}
            zoom={zoom} speed={speed} playbackLimit={playbackLimit} focusWindow={focusWindow}
            comparison={comparison} controls={mediaControls} onTime={setPlayhead}
            onPlayback={setPlaying} onSampleEnd={() => setPlaybackLimit(undefined)} onRegion={regionEdit} />
          <div>
            <div className="mark-tools" role="group" aria-label="Where to listen">
              <strong>Where to listen</strong>
              <div className="mark-pair">
                <button disabled={!media || busy} title="Set the start of the timing search at the playhead"
                  onClick={() => act(() => apply(setVocalBoundary(snapshot, "start_ms", readPlayhead())))}>Start listening here</button>
                {vocalRange?.start_ms != null && <button className="line-clock time-jump" disabled={!media}
                  aria-label="Go to search start" onClick={() => seek(vocalRange.start_ms!)}>{clock(vocalRange.start_ms)}</button>}
              </div>
              <div className="mark-pair">
                <button disabled={!media || busy} title="Set the end of the timing search at the playhead"
                  onClick={() => act(() => apply(setVocalBoundary(snapshot, "end_ms", readPlayhead())))}>Stop listening here</button>
                {vocalRange?.end_ms != null && <button className="line-clock time-jump" disabled={!media}
                  aria-label="Go to search end" onClick={() => seek(vocalRange.end_ms!)}>{clock(vocalRange.end_ms)}</button>}
              </div>
              {vocalRange && <button disabled={busy} onClick={() => act(() => apply(clearVocalRange(snapshot)))}>Listen to whole song</button>}
            </div>
            <div className="mark-tools line-mark-tools" role="group" aria-label="Selected line timing">
              <strong>Selected line</strong>
              <button disabled={!media || !selected?.words.length || selected.locked || busy}
                onClick={() => markSelected("start")} title="Set line start at the playhead (S)">Line start here</button>
              <button disabled={!media || !selected?.words.length || selected.locked || selected.start_ms === null || busy}
                onClick={() => markSelected("end")} title="Set line end at the playhead (E)">Line end here</button>
              <button disabled={!media || !selected?.words.length || selected.locked || busy}
                onClick={tap} title="Mark this line’s start and select the next line (T)">Tap next line</button>
            </div>
            <div className="timeline-tools">
              <span>{matchedWords} / {totalWords} words timed</span>
              <label>Zoom <input type="range" aria-label="Waveform zoom" min="0" max="240" value={zoom} onChange={(event) => setZoom(Number(event.target.value))} /></label>
              <button disabled={busy} onClick={() => openLyricsEditor(snapshot.raw_lyrics)}>{totalWords ? "Edit lyrics" : "Enter lyrics"}</button>
              <button aria-pressed={reviewOpen} onClick={() => setReviewOpen(!reviewOpen)} title="Shift-click lyrics to select multiple lines">Review timings</button>
              <button disabled={!previous.length || busy} onClick={undo}>Undo</button>
              <button disabled={!next.length || busy} onClick={redo}>Redo</button>
            </div>
          </div>
          <div className="cue" aria-label="Karaoke preview">
            {active?.words.length ? active.words.map((item) => <span key={item.id} className={item.id === activeWord?.id ? "cue-word" : ""}>{item.text} </span>)
              : "—"}
          </div>
          <div className="lyric-scroll" role="region" aria-label="Lyric lines">
            <ul className="lyric-lines">
              {snapshot.lines.map((line) => <li key={line.id} id={`line-${line.id}`} className={selectionLines.includes(line) ? "chosen" : ""}>
                <button className="line-time line-clock" disabled={!media || line.start_ms === null}
                  aria-label={`Go to start of ${line.text}`} onClick={() => { if (line.start_ms !== null) seek(line.start_ms); }}>{clock(line.start_ms)}</button>
                <button className="select-line" aria-current={line.id === active?.id ? "true" : undefined} aria-pressed={selectionLines.includes(line)}
                  onClick={(event) => choose(line, event.shiftKey)}>
                  <span className="line-text">{line.text || " "}</span>
                  {line.locked ? <small>Locked</small> : line.words.length > 0 && line.state !== "aligned" ? <small>{line.state === "uncertain" ? "Review" : "Untimed"}</small> : null}
                </button>
              </li>)}
            </ul>
          </div>
        </section>
        <aside className="inspector" aria-label="Timing inspector">
          <section className="timing-search">
            <h2>Find timings</h2>
            <label>Audio to listen to
              <select value={source} disabled={busy || !!aligning}
                onChange={(event) => setTimingSource(event.target.value as TimingSource)}>
                <option value="mix">Original song</option>
                <option value="separated_vocals">Isolated vocals</option>
                {snapshot.stem && <option value="vocal_stem">Linked vocal file</option>}
              </select>
            </label>
            <p>{vocalRange ? "Listen from " + clock(vocalRange.start_ms ?? 0) + " to " + clock(vocalRange.end_ms ?? duration)
              : "Listen through the whole song."}</p>
            {source === "separated_vocals" && <p>Reduces the instruments before looking for words.</p>}
            <div className="edit-tools">
              <button className="accent" disabled={!canFindTimings} onClick={() => void align(source)}>Find timings for all lyrics</button>
              <button disabled={!canFindTimings || !selected || selected.locked && selectionLines.length === 1}
                onClick={() => { const selection = selectedAlignment(); if (selection) void align(source, setupStatus, selection); }}>
                Find timings for {selectedScope}
              </button>
            </div>
          </section>
          {aligning === snapshot.project_id && <section className="job-status">
            <p role="status">{stage}</p>
            <button onClick={() => { void invoke("cancel_job", { id: snapshot.project_id }).catch((cause) => setError(String(cause))); setStage("Cancelling"); }}>Cancel search</button>
          </section>}
          {selectedSuggestion && <section className="job-status">
            <p>New timing suggestions for {selectedSuggestion.scope}.</p>
            <button className="accent" disabled={busy || !!aligning}
              onClick={() => useSuggestedTimings(selectedSuggestion.id)}>Use these timings</button>
          </section>}
          {reviewOpen && <TimingReview selected={selected} linesInSelection={selectionLines.length} items={review}
            suggestions={suggestions} running={busy || !!aligning} canPlay={!!media}
            focused={focused} canAccept={canAcceptReview} remaining={missing}
            onReview={(direction) => reviewLine(reviewIndex < 0 ? (direction < 0 ? review.length - 1 : 0) : reviewIndex + direction)}
            onAccept={acceptReview} onPlay={playReviewSample} onFocus={() => setFocused(!focused)}
            onTryIsolated={canFindTimings && canSuggestIsolation ?
              () => { setTimingSource("separated_vocals"); void align("separated_vocals"); } : undefined}
            onApply={(id, selection) => useSuggestedTimings(id, (selection ? selectionLines : snapshot.lines).map((line) => line.id))}
            onMarkSection={() => {
              if (selectionLines.length) setSourceSection({ first: selectionLines[0].id, last: selectionLines.at(-1)!.id });
              setCopyPreview(undefined);
              setStatus("Marked source section. Select the first repeated line, then place the playhead.");
            }} onPreviewCopy={() => act(() => {
              if (!sourceSection || !selected) throw new Error("Mark a source section and select the destination line.");
              setCopyPreview({ ...copySectionTiming(snapshot, sourceSection.first, sourceSection.last, selected.id, readPlayhead()), base: snapshot });
            })} copied={copyPreview?.base === snapshot ? copyPreview.replacement : undefined}
            onCopy={() => act(() => {
              if (!copyPreview || copyPreview.base !== snapshot) throw new Error("Preview the current project before copying timing.");
              apply(copyPreview.project);
              setCopyPreview(undefined);
            })} onDismiss={() => setCopyPreview(undefined)} />}
          <StemControls project={snapshot} disabled={busy || !!aligning} playing={playing} readPlayhead={readPlayhead}
            playMaster={(at) => { setPlaybackLimit(undefined); mediaControls.current?.play(at); }}
            pauseMaster={() => { mediaControls.current?.pause(); setPlaybackLimit(undefined); }}
            link={() => void projectAction(() => invoke("link_vocal_stem", { id: snapshot.project_id }), true)}
            unlink={() => void projectAction(() => invoke("unlink_vocal_stem", { id: snapshot.project_id }), true)}
            saveOffset={(offsetMs) => void projectAction(() => invoke("set_vocal_stem_offset", { id: snapshot.project_id, offsetMs }), true)} />
          <h2>Timing inspector</h2>
          {selected && <>
            <p className="selected-copy">{selected.text || "Blank line"}</p>
            {selected.words.length > 0 && <label className="word-select">Timing target
              <select value={wordId || ""} onChange={(event) => setWordId(event.target.value || undefined)}>
                <option value="">Whole line</option>
                {selected.words.map((item) => <option key={item.id} value={item.id}>{item.text}{item.source === "manual" ? " (set by hand)" : item.start_ms === null ? " (untimed)" : ""}</option>)}
              </select>
            </label>}
            {reviewOpen && word && <div className="edit-tools">
              <button onClick={() => setWordRangeStart(word.id)}>Start word selection here</button>
              {wordRangeStart && <button onClick={() => setWordRangeStart(undefined)}>Select just this word</button>}
            </div>}
            <Boundaries key={[selected.id, word?.id, (word || selected).start_ms, (word || selected).end_ms].join(":")}
              line={selected} word={word} readPlayhead={readPlayhead} seek={seek} canMark={!!media && !busy} onSave={(start, end) => {
                if (word) act(() => {
                  if (start === null || end === null) throw new Error("Set the word start and end.");
                  apply(editWord(snapshot, selected.id, word.id, start, end));
                });
                else changeLine(selected.id, start, end);
              }}/>
            <div className="nudge"><button disabled={focusedTiming?.locked || focusedTiming?.start_ms == null} aria-label={word ? "Move word earlier" : "Move line earlier"} onClick={() => {
              act(() => apply(word && word.start_ms !== null && word.end_ms !== null ?
                editWord(snapshot, selected.id, word.id, word.start_ms - step, word.end_ms - step) : moveLine(snapshot, selected.id, -step)));
            }}>−</button>
              <select aria-label="Nudge amount" value={step} onChange={(event) => setStep(Number(event.target.value))}>
                {[10, 50, 100].map((value) => <option key={value} value={value}>{value} ms</option>)}
              </select>
              <button disabled={focusedTiming?.locked || focusedTiming?.start_ms == null} aria-label={word ? "Move word later" : "Move line later"} onClick={() => {
                act(() => apply(word && word.start_ms !== null && word.end_ms !== null ?
                  editWord(snapshot, selected.id, word.id, word.start_ms + step, word.end_ms + step) : moveLine(snapshot, selected.id, step)));
              }}>+</button></div>
            <label className="check"><input type="checkbox" checked={selected.locked} onChange={(event) => {
              apply({ ...snapshot, lines: snapshot.lines.map((line) => line.id === selected.id ? { ...line, locked: event.target.checked } : line) });
            }}/> Lock line timing</label>
            {word && <label className="check"><input type="checkbox" checked={word.locked} disabled={busy || selected.locked} onChange={(event) => {
              apply({ ...snapshot, lines: snapshot.lines.map((line) => line.id === selected.id ? {
                ...line, words: line.words.map((item) => item.id === word.id ? { ...item, locked: event.target.checked } : item),
              } : line) });
            }}/> Lock word timing</label>}
            {word?.source === "manual" && <button disabled={busy || selected.locked || word.locked}
              onClick={() => act(() => apply(releaseTiming(snapshot, selected.id, word.id)))}>Clear manual word timing</button>}
            {!word && selected.source === "manual" && selected.start_ms !== null &&
              (selected.fixed_start !== false || (selected.fixed_end !== false && selected.end_ms !== null)) &&
              <button disabled={busy || selected.locked} onClick={() => act(() => apply(releaseTiming(snapshot, selected.id)))}>Let automatic timing move this line</button>}
            <div className="edit-tools">
              <button disabled={!word || busy || selected.locked || selected.words[0]?.id === word.id}
                onClick={() => act(() => { if (word) apply(splitLine(snapshot, selected.id, word.id)); })}>Split before word</button>
              <button disabled={busy || selected.locked || selected === snapshot.lines.at(-1)}
                onClick={() => act(() => apply(mergeWithNext(snapshot, selected.id)))}>Merge with next</button>
            </div>
          </>}
          <label className="latency">Tap offset (ms)<input type="number" value={latency} onChange={(event) => setLatency(Number(event.target.value) || 0)} /></label>
          <label className="latency">Timing offset (ms)<input type="number" value={offset} onChange={(event) => setOffset(Number(event.target.value) || 0)} /></label>
          <div className="edit-tools">
            <button disabled={busy || !offset || !selected || selected.start_ms === null} onClick={() => act(() => { if (selected) apply(moveLine(snapshot, selected.id, offset)); })}>Offset line</button>
            <button disabled={busy || !offset} onClick={() => act(() => apply(offsetLines(snapshot, offset)))}>Offset unlocked</button>
          </div>
          <section className="export">
            <h2>Export</h2>
            <label>Format <select value={format} onChange={(event) => setFormat(event.target.value)}>
              <option value="lrc">Standard LRC</option><option value="json">Project JSON</option><option value="txt">Lyrics TXT</option>
              <option value="srt">SubRip</option><option value="vtt">WebVTT</option><option value="ass">ASS Karaoke</option>
              <option value="enhanced-lrc">Enhanced LRC</option><option value="ttml">TTML</option>
            </select></label>
            {format === "lrc" && <label className="check"><input type="checkbox" checked={partial} onChange={(event) => setPartial(event.target.checked)}/> Mark untimed lines</label>}
            <button disabled={busy} onClick={() => void runExport(true)}>Preview export</button>
          </section>
        </aside>
      </> : <section className="welcome"><h1>Start a project</h1>
        <div className="button-row">
          <button className="accent" onClick={newProject}>New project</button>
          <button onClick={() => setLookupOpen("search")}>Find recording on LRCLIB</button>
        </div></section>}
    </div>
    <footer className="footer">
      {error ? <span role="alert" className="problem">{error}</span> : <span role="status">{busy ? "Working…" : status || (dirty ? "Saving edits…" : snapshot ? `Saved · revision ${saved.current?.revision ?? snapshot.revision}` : "Ready")}</span>}
      <span className="shortcuts">{reviewOpen ? "A lock and go to next · Shift-click select lines · Alt and arrow nudge start · add Shift for end"
        : "Space play · S line start · E line end · T start and advance"}</span>
    </footer>
    <dialog className="export-preview" ref={previewDialog} onClose={() => setPreview(null)}>
      <h2>{format.toUpperCase()} export preview</h2>
      <pre>{preview === null ? "" : preview.slice(0, 262144)}</pre>
      {preview && preview.length > 262144 && <p>Preview limited to the first 256 KiB of text.</p>}
      {error && <p role="alert" className="problem">{error}</p>}
      <div className="button-row">
        <button onClick={() => previewDialog.current?.close()}>Close preview</button>
        <button className="accent" disabled={busy} onClick={() => void runExport()}>Save export</button>
      </div>
    </dialog>
    {lookupOpen && <Lookup project={lookupOpen === "project" ? snapshot ?? undefined : undefined} error={error}
      update={(metadata) => { if (snapshot) apply({ ...snapshot, metadata }); }}
      editLyrics={openLyricsEditor} importTimings={async (imported) => {
        if (snapshot && await projectAction(() => invoke("lrclib_import_timings", { id: snapshot.project_id, imported }), true)) {
          setLookupOpen(null);
        }
      }} startProject={async (recordId, importTimings) => {
        if (await projectAction(() => invoke("create_project", { lyrics: "", recordId, importTimings }))) {
          setLookupOpen(null);
          const imported = useEditor.getState().snapshot;
          if (imported && !importTimings) openLyricsEditor(imported.raw_lyrics);
        }
      }} unlink={() => {
        if (!snapshot) return;
        const { lrclib_record_id, ...local } = snapshot;
        apply(local);
      }} lockReviewed={() => {
        if (snapshot) apply({
          ...snapshot, lines: snapshot.lines.map((line) => line.text.trim() ? { ...line, locked: true } : line),
        });
      }} save={save} close={() => setLookupOpen(null)} />}
    {setupOpen && <Setup current={setupStatus} forVocalRetry={setupOpen === "vocals"} close={() => { pendingVocals.current = undefined; setSetupOpen(null); }}
      complete={(result, installedVocals) => {
      if (!setupStatus?.runtime || !setupStatus.tools) setAudioSetupRevision((revision) => revision + 1);
      setSetupStatus(result);
      setError("");
      if (setupOpen === "vocals" && installedVocals) {
        setSetupOpen(null);
        const retry = pendingVocals.current;
        pendingVocals.current = undefined;
        if (retry && retry.project === useEditor.getState().snapshot?.project_id) {
          void align("separated_vocals", result, retry.selection);
        }
      }
    }} />}
  </div>;
}

createRoot(document.getElementById("root")!).render(<Studio />);
