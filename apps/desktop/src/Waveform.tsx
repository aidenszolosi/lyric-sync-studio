import { useEffect, useRef, useState, type RefObject } from "react";
import { convertFileSrc, invoke } from "@tauri-apps/api/core";
import WaveSurfer from "wavesurfer.js";
import Regions from "wavesurfer.js/dist/plugins/regions.esm.js";
import type { Timing, VocalRange } from "./types";
import { playbackAtBoundary, type PlaybackLimit, type PlaybackWindow } from "./timingReview";

export type Transport = {
  toggle: () => void;
  play: (ms: number) => void;
  pause: () => void;
  seek: (ms: number) => void;
  time: () => number;
  rate: (speed: number) => void;
};

type Props = {
  projectId: string;
  media: string | null;
  duration: number;
  selected: Timing | undefined;
  vocalRange: VocalRange | undefined;
  speed: number;
  playbackLimit?: PlaybackLimit;
  focusWindow?: PlaybackWindow;
  comparison?: { label: string; line: Timing; color: string }[];
  zoom: number;
  controls: RefObject<Transport | null>;
  onTime: (ms: number) => void;
  onPlayback: (playing: boolean) => void;
  onSampleEnd: () => void;
  onRegion: (id: string, start: number, end: number) => void;
};

export function Waveform(props: Props) {
  const { projectId, media, duration, controls, selected, vocalRange, zoom, speed, focusWindow, comparison } = props;
  const container = useRef<HTMLDivElement>(null);
  const player = useRef<WaveSurfer | null>(null);
  const regions = useRef<ReturnType<typeof Regions.create> | null>(null);
  const current = useRef(props);
  current.current = props;
  const [problem, setProblem] = useState("");
  const [ready, setReady] = useState(false);

  useEffect(() => {
    if (!media || !container.current) return;
    let cancelled = false;
    setProblem("");
    setReady(false);
    const plugin = Regions.create();
    const wave = WaveSurfer.create({
      container: container.current, height: 134, waveColor: "#719782", progressColor: "#d9ed87",
      cursorColor: "#eaf0db", cursorWidth: 1, barWidth: 2, barGap: 2,
      plugins: [plugin],
    });
    player.current = wave;
    regions.current = plugin;
    controls.current = {
      toggle: () => { void wave.playPause().catch((error) => setProblem(String(error))); },
      play: (ms) => { void wave.play(ms / 1000).catch((error) => setProblem(String(error))); },
      pause: () => wave.pause(),
      seek: (ms) => wave.setTime(Math.max(0, Math.min(ms / 1000, wave.getDuration()))),
      time: () => Math.round(wave.getCurrentTime() * 1000),
      rate: (value) => wave.setPlaybackRate(value),
    };
    function tick(seconds: number) {
      const position = seconds * 1000;
      const limit = current.current.playbackLimit;
      const action = playbackAtBoundary(limit, wave.isPlaying(), position);
      if (action === "repeat" && limit) {
        wave.setTime(limit.start / 1000);
        return;
      }
      if (action === "pause") {
        wave.pause();
        current.current.onSampleEnd();
      }
      current.current.onTime(Math.round(position));
    }
    wave.on("timeupdate", tick);
    wave.on("play", () => current.current.onPlayback(true));
    wave.on("pause", () => current.current.onPlayback(false));
    wave.on("finish", () => {
      const limit = current.current.playbackLimit;
      if (limit?.mode === "repeat") {
        void wave.play(limit.start / 1000).catch((error) => setProblem(String(error)));
        return;
      }
      current.current.onPlayback(false);
      if (limit?.mode === "sample") current.current.onSampleEnd();
    });
    wave.on("error", (error) => { if (!cancelled) setProblem(error.message); });
    plugin.on("region-updated", (region) => current.current.onRegion(region.id, Math.round(region.start * 1000), Math.round(region.end * 1000)));
    void invoke<number[]>("get_waveform", { id: projectId }).then((peaks) => {
      if (!cancelled) return wave.load(convertFileSrc(media), [peaks], duration / 1000);
    }).then(() => {
      if (!cancelled) setReady(true);
    }).catch((error) => {
      if (!cancelled) setProblem(String(error));
    });
    return () => {
      cancelled = true;
      controls.current = null;
      player.current = null;
      regions.current = null;
      wave.destroy();
    };
  }, [projectId, media, duration, controls]);

  useEffect(() => {
    const wave = player.current;
    if (!ready || !wave) return;
    if (focusWindow) {
      const seconds = Math.max(1, (focusWindow.end - focusWindow.start) / 1000);
      wave.zoom(Math.min(800, wave.getWidth() / seconds));
      wave.setScrollTime(focusWindow.start / 1000);
    } else wave.zoom(zoom);
  }, [ready, zoom, focusWindow]);

  useEffect(() => {
    if (ready) player.current?.setPlaybackRate(speed);
  }, [ready, speed]);

  useEffect(() => {
    const plugin = regions.current;
    if (!plugin || !ready) return;
    plugin.clearRegions();
    for (const [id, at, label] of [
      ["vocal-start", vocalRange?.start_ms, "Search starts"],
      ["vocal-end", vocalRange?.end_ms, "Search ends"],
    ] as const) {
      if (at !== null && at !== undefined) {
        plugin.addRegion({ id, start: at / 1000, content: label, color: "#d9ed87", drag: false, resize: false });
      }
    }
    if (selected && selected.start_ms !== null) {
      plugin.addRegion({
        id: selected.id, start: selected.start_ms / 1000, end: (selected.end_ms ?? selected.start_ms) / 1000,
        color: selected.end_ms === null ? "#a8ceff" : "#b9d87336",
        drag: !selected.locked, resize: !selected.locked && selected.end_ms !== null,
      });
    }
    for (const { label, line, color } of comparison ?? []) {
      if (line.start_ms !== null) {
        plugin.addRegion({ id: label, start: line.start_ms / 1000, content: label,
          color, drag: false, resize: false });
      }
    }
  }, [ready, selected, vocalRange, comparison]);

  return <div className="wave-panel">
    <div ref={container} className="waveform" aria-label="Audio waveform" />
    {!media && <p className="wave-message">Link the original audio to start playback.</p>}
    {media && !ready && !problem && <p className="wave-message">Reading the waveform…</p>}
    {problem && <p className="wave-message problem" role="alert">{problem}</p>}
  </div>;
}
