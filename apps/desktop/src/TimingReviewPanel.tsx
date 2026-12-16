import type { Line } from "./types";
import type { Candidate, ReviewItem } from "./timingReview";
import { clock } from "./timeline";

export function passName(signal: Candidate["signal"]) {
  if (signal === "separated_vocals") return "Separated vocals";
  if (signal === "vocal_stem") return "Vocal stem";
  return "Full mix";
}

export function TimingReview({ selected, linesInSelection, items, passes, reviewIndex, running, canPlay, focused, canAccept,
  wordRange, onReview, onAccept, onApply, onPlay, onFocus, onRealign, onMarkSection, onPreviewCopy, copied,
  onCopy, onDismiss }: {
  selected?: Line;
  linesInSelection: number;
  items: ReviewItem[];
  passes: Candidate[];
  reviewIndex: number;
  running: boolean;
  canPlay: boolean;
  focused: boolean;
  canAccept: boolean;
  wordRange: boolean;
  onReview: (direction: number) => void;
  onAccept: () => void;
  onApply: (id: string, selection: boolean) => void;
  onPlay: (candidate: Candidate) => void;
  onFocus: () => void;
  onRealign: (separated: boolean) => void;
  onMarkSection: () => void;
  onPreviewCopy: () => void;
  copied?: Line[];
  onCopy: () => void;
  onDismiss: () => void;
}) {
  const item = items.find((row) => row.lineId === selected?.id);
  return <section className="timing-review">
    <h2>Timing review</h2>
    <p>{items.length ? `${items.length} lines to review` : "No flagged lines"}</p>
    {item && <p>{item.reasons.join(" · ")}</p>}
    <div className="edit-tools">
      <button disabled={!items.length || running || !canPlay} title="Previous review item"
        onClick={() => onReview(-1)}>Previous</button>
      <button disabled={!items.length || running || !canPlay}
        onClick={() => onReview(reviewIndex < 0 ? 0 : 1)}>Next flag</button>
      <button disabled={!canAccept || running} title="Accept timing and advance (A)"
        onClick={onAccept}>Accept &amp; Next</button>
      <button disabled={!selected || !canPlay} aria-pressed={focused} onClick={onFocus}>Focus waveform</button>
    </div>
    {selected && passes.length > 0 && <section className="pass-list" aria-label="Alignment passes">
      {passes.map((pass) => {
        const line = pass.lines.find((row) => row.id === selected.id);
        return <div className="pass-row" key={pass.id}>
          <strong>{passName(pass.signal)}</strong>
          <span className="line-clock">{clock(line?.start_ms ?? null)} – {clock(line?.end_ms ?? null)}</span>
          <div className="edit-tools">
            <button disabled={!canPlay || line?.start_ms == null} onClick={() => onPlay(pass)}>Loop</button>
            <button disabled={running || line?.start_ms == null}
              onClick={() => onApply(pass.id, true)}>{linesInSelection > 1 ? "Apply section" : "Apply line"}</button>
            <button disabled={running} onClick={() => onApply(pass.id, false)}>Apply pass</button>
          </div>
        </div>;
      })}
    </section>}
    {selected && <>
      <div className="edit-tools">
        <button disabled={!canPlay || running} onClick={() => onRealign(false)}>
          {wordRange ? "Realign selected words" : linesInSelection > 1 ? "Realign section" : "Realign line"}
        </button>
        <button disabled={!canPlay || running} onClick={() => onRealign(true)}>Realign selection with vocals</button>
      </div>
      <details className="repeat-timing">
        <summary>Copy repeated section</summary>
        <p>Select the source lines, mark the source, then select the first repeated line and place the playhead at its start.</p>
        <div className="edit-tools">
          <button disabled={running || selected.start_ms === null} onClick={onMarkSection}>Mark source section</button>
          <button disabled={running || !canPlay} onClick={onPreviewCopy}>Preview timing copy</button>
        </div>
        {copied && <>
          <ol>{copied.map((line) => <li key={line.id}><span className="line-clock">{clock(line.start_ms)}</span> {line.text}</li>)}</ol>
          <div className="edit-tools">
            <button disabled={running} onClick={onCopy}>Apply copy</button>
            <button onClick={onDismiss}>Dismiss</button>
          </div>
        </>}
      </details>
    </>}
  </section>;
}
