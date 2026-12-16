import { convertFileSrc, invoke } from "@tauri-apps/api/core";
import { useEffect, useRef, useState } from "react";
import type { Project } from "./types";

export function StemControls({ project, disabled, playing, readPlayhead, playMaster, pauseMaster,
  link, unlink, saveOffset, align }: {
  project: Project; disabled: boolean; playing: boolean;
  readPlayhead: () => number; playMaster: (time: number) => void; pauseMaster: () => void;
  link: () => void; unlink: () => void; saveOffset: (time: number) => void; align: () => void;
}) {
  const stem = project.stem;
  const [offset, setOffset] = useState(String(stem?.offset_ms ?? 0));
  const [active, setActive] = useState(false);
  const [loading, setLoading] = useState(false);
  const [problem, setProblem] = useState("");
  const audio = useRef<HTMLAudioElement | null>(null);
  const timer = useRef<number | undefined>(undefined);
  const auditionPosition = useRef<number | undefined>(undefined);
  const request = useRef(0);

  function stop() {
    request.current++;
    window.clearTimeout(timer.current);
    audio.current?.pause();
    audio.current = null;
    setActive(false);
    setLoading(false);
  }

  useEffect(() => {
    setOffset(String(stem?.offset_ms ?? 0));
    auditionPosition.current = undefined;
    stop();
  }, [stem]);
  useEffect(() => { if (playing) stop(); }, [playing]);
  useEffect(() => () => {
    request.current++;
    window.clearTimeout(timer.current);
    audio.current?.pause();
  }, []);

  async function playStem() {
    if (!stem) return;
    stop();
    pauseMaster();
    setProblem("");
    const at = readPlayhead();
    const local = at - stem.offset_ms;
    if (local < 0 || local >= stem.duration_ms) {
      setProblem("Move the master playhead inside the stem’s current time range.");
      return;
    }
    auditionPosition.current = at;
    const started = request.current;
    setLoading(true);
    try {
      const path = await invoke<string>("vocal_stem_preview", { id: project.project_id });
      if (request.current !== started) return;
      const media = new Audio(convertFileSrc(path));
      audio.current = media;
      media.currentTime = local / 1000;
      await media.play();
      if (request.current !== started) {
        media.pause();
        return;
      }
      setLoading(false);
      setActive(true);
      timer.current = window.setTimeout(stop, 5_000);
      media.onended = stop;
    } catch (error) {
      if (request.current !== started) return;
      stop();
      setProblem(String(error));
    }
  }

  return <details className="stem-tools">
    <summary>Vocal stem{stem ? " · Linked" : ""}</summary>
    <button disabled={disabled} onClick={link}>{stem ? "Relink stem" : "Choose vocal stem"}</button>
    {stem && <>
      <p>{stem.path.replaceAll("\\", "/").split("/").at(-1)}</p>
      <label>Stem offset (ms)
        <input type="number" step="1" value={offset} disabled={disabled} onChange={(event) => setOffset(event.target.value)} />
      </label>
      <p>Positive values start the stem later on the master timeline.</p>
      <div className="edit-tools">
        <button disabled={disabled || offset.trim() === "" || !Number.isInteger(Number(offset)) || Number(offset) === stem.offset_ms}
          onClick={() => saveOffset(Number(offset))}>Save offset</button>
        <button disabled={disabled} onClick={unlink}>Unlink</button>
      </div>
      <div className="edit-tools">
        <button disabled={disabled} onClick={() => { stop(); playMaster(auditionPosition.current ?? readPlayhead()); }}>Hear master</button>
        <button disabled={disabled} onClick={() => active || loading ? stop() : void playStem()}>
          {active ? "Stop stem" : loading ? "Cancel preview" : "Hear stem at playhead"}
        </button>
        <button disabled={disabled} onClick={align}>Align with stem</button>
      </div>
    </>}
    {problem && <p className="problem" role="alert">{problem}</p>}
  </details>;
}
