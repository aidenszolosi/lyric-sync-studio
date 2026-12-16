import { Channel, convertFileSrc, invoke } from "@tauri-apps/api/core";
import { useState } from "react";
import { clock } from "./timeline";
import type { Line, Project } from "./types";

const palettes = [
  { id: "midnight", label: "Midnight", background: "#111827", highlight: "#A7F3D0" },
  { id: "ink", label: "Ink", background: "#171717", highlight: "#FFD689" },
  { id: "violet", label: "Violet", background: "#241532", highlight: "#F5BEF0" },
] as const;

export function MusicVideo({ project, title, selected, mediaReady, engineReady, busy, setBusy, save, onBack, onSetup }: {
  project: Project;
  title: string;
  selected?: Line;
  mediaReady: boolean;
  engineReady: boolean;
  busy: boolean;
  setBusy: (busy: boolean) => void;
  save: () => Promise<boolean>;
  onBack: () => void;
  onSetup: () => void;
}) {
  const lyricLines = project.lines.filter((line) => line.text.trim());
  let nextStart = project.audio.duration_ms;
  const timed = lyricLines.slice().reverse().filter((line) => {
    if (line.start_ms === null) return false;
    const end = line.end_ms ?? Math.min(nextStart, line.start_ms + 6000);
    nextStart = line.start_ms;
    return Math.floor((end + 5) / 10) > Math.floor((line.start_ms + 5) / 10);
  }).reverse();
  const omitted = lyricLines.length - timed.length;
  const [lineId, setLineId] = useState(timed.find((line) => line.id === selected?.id)?.id ?? timed[0]?.id ?? "");
  const [layout, setLayout] = useState<"landscape" | "portrait">("landscape");
  const [palette, setPalette] = useState<(typeof palettes)[number]["id"]>("midnight");
  const [karaoke, setKaraoke] = useState(true);
  const [showVisualizer, setShowVisualizer] = useState(true);
  const [useArtwork, setUseArtwork] = useState(true);
  const [showTrackDetails, setShowTrackDetails] = useState(true);
  const [longPauseMs, setLongPauseMs] = useState(6000);
  const [allowPartial, setAllowPartial] = useState(false);
  const [preview, setPreview] = useState<{ path: string; key: string }>();
  const [action, setAction] = useState<"preview" | "export">();
  const [fraction, setFraction] = useState<number>();
  const [cancelling, setCancelling] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const line = timed.find((item) => item.id === lineId) ?? timed[0];
  const lineIndex = line ? timed.indexOf(line) : -1;
  const previous = lineIndex > 0 ? timed[lineIndex - 1] : undefined;
  const next = lineIndex >= 0 ? timed[lineIndex + 1] : undefined;
  const start = Math.max(0, (line?.start_ms ?? 0) - 750);
  const key = JSON.stringify([project.revision, start, layout, palette, karaoke, showVisualizer, useArtwork, showTrackDetails, longPauseMs]);
  const currentPreview = preview?.key === key ? preview.path : undefined;
  const swatch = palettes.find((item) => item.id === palette)!;
  const canRender = !!line && mediaReady && engineReady && !busy;

  async function render(previewOnly: boolean) {
    setError("");
    setNotice("");
    setBusy(true);
    setFraction(undefined);
    try {
      if (!await save()) {
        setError("Save your lyric edits before rendering.");
        return;
      }
      setAction(previewOnly ? "preview" : "export");
      const progress = new Channel<number>();
      progress.onmessage = setFraction;
      const path = await invoke<string | null>("render_music_video", {
        id: project.project_id,
        options: {
          layout, palette, karaoke, allowPartial, previewAtMs: previewOnly ? start : null,
          showVisualizer, useArtwork, showTrackDetails, longPauseMs,
        },
        progress,
      });
      if (path && previewOnly) setPreview({ path: convertFileSrc(path), key });
      else if (path) setNotice("MP4 saved.");
    } catch (cause) {
      const message = String(cause);
      if (message === "Video render cancelled.") setNotice(message);
      else setError(message);
    } finally {
      setAction(undefined);
      setCancelling(false);
      setBusy(false);
    }
  }

  return <section className="video-workspace" aria-label="Music video">
    <div className="video-heading">
      <div><h1>Music video</h1><p>{title}{project.metadata.artist && " · " + project.metadata.artist}</p></div>
      <button disabled={busy} onClick={onBack}>Back to timings</button>
    </div>
    <div className="video-editor">
      <div className="video-stage">
        <div className={"video-frame " + layout} style={{ backgroundColor: swatch.background, color: swatch.highlight }}>
          {currentPreview ? <video key={currentPreview} src={currentPreview} controls preload="metadata"
            aria-label="Rendered lyric video preview" onError={() => setError("Could not play the rendered MP4 in this WebView.")} />
            : <div className="video-lyric-stack">
              {previous && <p>{previous.text}</p>}
              <strong>{line?.text || "Time a lyric line to preview it here."}</strong>
              {next && <p>{next.text}</p>}
            </div>}
        </div>
      </div>
      <div className="video-settings">
        <fieldset className="video-fields" disabled={busy}>
          <label>Format<select value={layout} onChange={(event) => setLayout(event.target.value as typeof layout)}>
            <option value="landscape">Landscape · 1920 × 1080</option>
            <option value="portrait">Portrait · 1080 × 1920</option>
          </select></label>
          <div role="group" aria-label="Color palette" className="video-palettes">
            {palettes.map((item) => <button key={item.id} aria-pressed={palette === item.id} onClick={() => setPalette(item.id)}>
              <span aria-hidden="true" style={{ backgroundColor: item.background, borderColor: item.highlight }} />{item.label}
            </button>)}
          </div>
          <label className="video-check"><input type="checkbox" checked={karaoke} onChange={(event) => setKaraoke(event.target.checked)} /> Highlight timed words</label>
          <label className="video-check"><input type="checkbox" checked={showVisualizer}
            onChange={(event) => setShowVisualizer(event.target.checked)} /> Show audio spectrum</label>
          <label className="video-check"><input type="checkbox" checked={useArtwork}
            onChange={(event) => setUseArtwork(event.target.checked)} /> Use embedded cover art</label>
          <label className="video-check"><input type="checkbox" checked={showTrackDetails}
            onChange={(event) => setShowTrackDetails(event.target.checked)} /> Show title, artist and album</label>
          <label>Hide lyrics during pauses longer than
            <select value={longPauseMs} onChange={(event) => setLongPauseMs(Number(event.target.value))}>
              <option value={4000}>4 seconds</option>
              <option value={6000}>6 seconds</option>
              <option value={10000}>10 seconds</option>
            </select>
          </label>
          <label>Preview near<select value={line?.id ?? ""} disabled={!line} onChange={(event) => setLineId(event.target.value)}>
            {!line && <option value="">No timed lines</option>}
            {timed.map((item) => <option key={item.id} value={item.id}>{clock(item.start_ms)} · {item.text}</option>)}
          </select></label>
          {!!omitted && <label className="video-check"><input type="checkbox" checked={allowPartial}
            onChange={(event) => setAllowPartial(event.target.checked)} /> Omit {omitted} untimed {omitted === 1 ? "line" : "lines"} from the MP4</label>}
        </fieldset>
        {!mediaReady && <p>Link the original audio from the timing editor.</p>}
        {!engineReady && <button disabled={busy} onClick={onSetup}>Set up the local engine</button>}
        <div className="video-actions">
          <button className={!currentPreview ? "accent" : undefined} disabled={!canRender} onClick={() => void render(true)}>Render 12-second preview</button>
          <button className={currentPreview ? "accent" : undefined} disabled={!canRender || !currentPreview || (!!omitted && !allowPartial)}
            onClick={() => void render(false)}>Export full MP4</button>
        </div>
        {action && <div className="video-progress" role="status">
          <span>{cancelling ? "Cancelling…" : action === "preview" ? "Rendering preview…" : "Rendering full video…"}</span>
          <progress aria-label="Render progress" max={1} value={fraction} />
          <button disabled={cancelling} onClick={() => {
            setCancelling(true);
            void invoke("cancel_music_video").catch((cause) => { setCancelling(false); setError(String(cause)); });
          }}>Cancel render</button>
        </div>}
        {error && <p className="video-error" role="alert">{error}</p>}
        {notice && <p role="status">{notice}</p>}
      </div>
    </div>
  </section>;
}
