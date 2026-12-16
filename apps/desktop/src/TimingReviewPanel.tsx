import type { Line } from "./types";
import type { Candidate, ReviewItem } from "./timingReview";
import { clock } from "./timeline";

export function audioName(signal: Candidate["signal"]) {
  if (signal === "separated_vocals") return "Isolated vocals";
  if (signal === "vocal_stem") return "Linked vocal file";
  return "Original song";
}

export function TimingReview({ selected, linesInSelection, items, suggestions, running, canPlay, focused, canAccept,
  remaining, onReview, onAccept, onApply, onPlay, onFocus, onTryIsolated, onMarkSection, onPreviewCopy, copied,
  onCopy, onDismiss }: {
  selected?: Line;
  linesInSelection: number;
  items: ReviewItem[];
  suggestions: Candidate[];
  running: boolean;
  canPlay: boolean;
  focused: boolean;
  canAccept: boolean;
  remaining: number;
  onReview: (direction: number) => void;
  onAccept: () => void;
  onApply: (id: string, selection: boolean) => void;
  onPlay: () => void;
  onFocus: () => void;
  onTryIsolated?: () => void;
  onMarkSection: () => void;
  onPreviewCopy: () => void;
  copied?: Line[];
  onCopy: () => void;
  onDismiss: () => void;
}) {
  const item = items.find((row) => row.lineId === selected?.id);
  return <section className="timing-review">
    <h2>Review timings</h2>
    <p>{items.length ? `${items.length} lines to review` : "No flagged lines"}</p>
    {item && <p>{item.reasons.join(" · ")}</p>}
    <div className="edit-tools">
      <button disabled={!items.length || running}
        onClick={() => onReview(-1)}>Previous</button>
      <button disabled={!items.length || running} onClick={() => onReview(1)}>Next issue</button>
      <button disabled={!canAccept || running} title="Lock this line’s timing and go to the next issue (A)"
        onClick={onAccept}>Lock &amp; next</button>
      <button disabled={!canPlay || !(item || selected?.start_ms != null)} onClick={onPlay}>Play sample</button>
      <button disabled={!selected || !canPlay} aria-pressed={focused} onClick={onFocus}>Focus waveform</button>
    </div>
    {suggestions.length > 0 && <section className="pass-list" aria-label="Suggested timings">
      <h2>Suggested timings</h2>
      {suggestions.map((suggestion) => {
        const line = suggestion.lines.find((row) => row.id === selected?.id);
        const words = suggestion.lines.flatMap((row) => row.words);
        const timed = words.filter((word) => word.start_ms !== null).length;
        const source = audioName(suggestion.signal);
        return <div className="pass-row" key={suggestion.id}>
          <strong>{source}</strong>
          <p>{timed} of {words.length} words timed</p>
          {selected && <span className="line-clock">{line?.start_ms == null ? "Selected line has no suggestion"
            : [clock(line.start_ms), line.end_ms === null ? null : clock(line.end_ms)].filter(Boolean).join(" – ")}</span>}
          <div className="edit-tools">
            <button disabled={running || !linesInSelection ||
              (linesInSelection === 1 && (selected?.locked || line?.start_ms == null))}
              aria-label={"Use " + source + " timings for the selection"}
              onClick={() => onApply(suggestion.id, true)}>{linesInSelection > 1 ? "Use for these lines" : "Use for this line"}</button>
            <button disabled={running || !suggestion.lines.some((row) => row.start_ms !== null)}
              aria-label={"Use " + source + " timings for all lyrics"}
              onClick={() => onApply(suggestion.id, false)}>Use for all lyrics</button>
          </div>
        </div>;
      })}
      {remaining > 0 && <p>{remaining} {remaining === 1 ? "word still needs" : "words still need"} timing.
        Select a few lines to search them again.</p>}
      {onTryIsolated && <div className="edit-tools">
        <button disabled={running} onClick={onTryIsolated}>Try with instruments reduced</button>
      </div>}
    </section>}
    {selected && <>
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
            <button disabled={running} onClick={onCopy}>Use copied timings</button>
            <button onClick={onDismiss}>Dismiss</button>
          </div>
        </>}
      </details>
    </>}
  </section>;
}
