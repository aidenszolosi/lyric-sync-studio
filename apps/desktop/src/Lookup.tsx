import { invoke } from "@tauri-apps/api/core";
import { useEffect, useRef, useState } from "react";
import { clock } from "./timeline";
import type { Project } from "./types";

type Record = {
  id: number;
  title: string;
  artist: string;
  album: string;
  duration_seconds: number;
  instrumental: boolean;
  plain: string | null;
  synced: string | null;
  has_word_sync: boolean;
};

type LookupResult = {
  data: { state: "exact" | "candidates" | "empty"; records: Record[] };
  cached: boolean;
  stale: boolean;
  warning?: string;
};

type Prepared = { confirmation_hash: string; revision: number; payload: string; existing: Record | null };
type Receipt = { state: "verified" | "accepted" | "unknown"; record_id: number | null };
export type ImportedLyrics = { recordId: number; publishBack: boolean; includeVersions: boolean };

export function Lookup({ project, update, editLyrics, unlink, lockReviewed, save, close }: {
  project: Project;
  update: (metadata: Project["metadata"]) => void;
  editLyrics: (lyrics: string, imported: ImportedLyrics) => void;
  unlink: () => void;
  lockReviewed: () => void;
  save: () => Promise<boolean>;
  close: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [response, setResponse] = useState<LookupResult | null>(null);
  const [selected, setSelected] = useState<Record | null>(null);
  const [versions, setVersions] = useState(false);
  const [untimedOnly, setUntimedOnly] = useState(false);
  const [publishBack, setPublishBack] = useState(false);
  const [importing, setImporting] = useState(false);
  const [looking, setLooking] = useState(false);
  const [issue, setIssue] = useState("");
  const [rights, setRights] = useState(false);
  const [prepared, setPrepared] = useState<Prepared | null>(null);
  const [existingAccepted, setExistingAccepted] = useState(false);
  const [publishing, setPublishing] = useState<"preparing" | "confirming" | null>(null);
  const [receipt, setReceipt] = useState<Receipt | null>(null);
  const outgoing = prepared ? JSON.parse(prepared.payload) as {
    trackName: string; artistName: string; albumName: string; duration: number;
    plainLyrics: string; syncedLyrics: string;
  } : null;
  const hasUntimedLyrics = (record: Record) => !!record.plain?.trim() && !record.synced?.trim() && !record.instrumental;
  const shownRecords = response?.data.records.filter((record) => !untimedOnly || hasUntimedLyrics(record)) ?? [];
  const lines = project.lines.filter((line) => line.text.trim());
  const missing = lines.filter((line) => line.start_ms === null).length;
  const reviewable = lines.length > 0 && missing === 0;
  const reviewed = reviewable && lines.every((line) => line.locked);
  const working = looking || importing || !!publishing;
  const closeEnough = (record: Record) =>
    Math.abs(record.duration_seconds - project.audio.duration_ms / 1000) <= 2;
  useEffect(() => { dialog.current?.showModal(); }, []);

  function selectRecord(record: Record | null) {
    setSelected(record);
    setPublishBack(!!record && closeEnough(record));
  }

  async function lookup(refresh: boolean, includeVersions: boolean) {
    setLooking(true);
    setIssue("");
    try {
      if (!await save()) {
        setIssue("Save the project metadata before searching.");
        return;
      }
      const result = await invoke<LookupResult>("lrclib_lookup", { id: project.project_id, refresh, includeVersions });
      setVersions(includeVersions);
      setResponse(result);
      const exact = result.data.state === "exact" ? result.data.records[0] : undefined;
      selectRecord(exact && (!untimedOnly || hasUntimedLyrics(exact)) ? exact : null);
    } catch (error) {
      setIssue(String(error));
    } finally {
      setLooking(false);
    }
  }

  async function importReference() {
    if (!selected) return;
    setImporting(true);
    setIssue("");
    try {
      const lyrics = await invoke<string>("lrclib_reference", {
        id: project.project_id, recordId: selected.id, includeVersions: versions,
      });
      editLyrics(lyrics, { recordId: selected.id, publishBack, includeVersions: versions });
    } catch (error) {
      setIssue(String(error));
    } finally {
      setImporting(false);
    }
  }

  async function preparePublication() {
    setIssue("");
    setPrepared(null);
    setExistingAccepted(false);
    setReceipt(null);
    setPublishing("preparing");
    try {
      if (!await save()) throw new Error("Save the current revision before preparing publication.");
      setPrepared(await invoke<Prepared>("prepare_publish", { id: project.project_id, rightsAttested: rights }));
    } catch (error) {
      setIssue(String(error));
    } finally {
      setPublishing(null);
    }
  }

  async function confirmPublication() {
    if (!prepared || !rights) return;
    setIssue("");
    setPublishing("confirming");
    try {
      if (!await save()) throw new Error("Save the current revision before publishing.");
      const sent = await invoke<Receipt | null>("confirm_publish", {
        id: project.project_id, hash: prepared.confirmation_hash, acknowledgeExisting: existingAccepted,
      });
      if (sent) {
        setReceipt(sent);
        setPrepared(null);
      }
    } catch (error) {
      setIssue(String(error));
    } finally {
      setPublishing(null);
    }
  }

  return <dialog ref={dialog} className="export-preview lookup" onClose={close}
    onCancel={(event) => { if (working) event.preventDefault(); }}>
    <h2>Track details and LRCLIB</h2>
    <div className="lookup-fields">
      {(["title", "artist", "album"] as const).map((field) =>
        <label key={field}>{field[0].toUpperCase() + field.slice(1)}
          <input value={project.metadata[field]} maxLength={300} disabled={working} onChange={(event) => {
            update({ ...project.metadata, [field]: event.target.value });
            selectRecord(null);
            setResponse(null);
            setPrepared(null);
          }}/>
        </label>
      )}
    </div>
    <p>Lookup sends the track title, artist, album and duration to LRCLIB.</p>
    <div className="button-row">
      <button className="accent" disabled={working} onClick={() => void lookup(false, false)}>Look up lyrics</button>
      <button disabled={working} onClick={() => void lookup(false, true)}>Search all versions</button>
      {response && <button disabled={working} onClick={() => void lookup(true, versions)}>Refresh</button>}
      <button disabled={working} onClick={() => dialog.current?.close()}>Close</button>
    </div>
    {looking && <p role="status">Looking up track…</p>}
    {issue && <p className="problem" role="alert">{issue}</p>}
    {response && <>
      <label className="check"><input type="checkbox" checked={untimedOnly} disabled={working} onChange={(event) => {
        setUntimedOnly(event.target.checked);
        if (event.target.checked && selected && !hasUntimedLyrics(selected)) selectRecord(null);
      }} /> Show only untimed lyrics</label>
      {response.stale && <p role="status">Showing an older cached result. {response.warning}</p>}
      {response.cached && !response.stale && <p role="status">Cached result</p>}
      {response.data.state === "empty" && <p>LRCLIB returned no matching recordings.</p>}
      {response.data.state === "candidates" && <p>Choose a recording to preview. Versions can differ in length and lyrics.</p>}
      {response.data.records.length > 0 && !shownRecords.length && <p>No untimed lyrics in these results. Search all versions to look for more recordings.</p>}
      {shownRecords.length > 0 && <ul className="lookup-results" aria-label="LRCLIB recordings">
        {shownRecords.map((record) => <li key={record.id}>
          <button aria-pressed={selected?.id === record.id} disabled={working} onClick={() => selectRecord(record)}>
            {record.title} · {record.artist}{record.album ? ` · ${record.album}` : ""} · {record.duration_seconds.toFixed(1)} s
            {" · "}{record.instrumental ? "Instrumental" : record.synced?.trim() ? "Synced" : hasUntimedLyrics(record) ? "Untimed" : "No text"}
          </button>
        </li>)}
      </ul>}
    </>}
    {selected && <section aria-label="LRCLIB lyrics preview">
      {selected.instrumental ? <p>Instrumental</p>
        : <pre>{(selected.plain?.trim() ? selected.plain : selected.synced?.trim() ? selected.synced : "This record has no lyrics.").slice(0, 262144)}</pre>}
      {!selected.instrumental && (selected.synced?.trim() || selected.plain?.trim()) && <>
        {closeEnough(selected) ? <label className="check">
          <input type="checkbox" checked={publishBack} disabled={working} onChange={(event) => setPublishBack(event.target.checked)} />
          Use this recording’s track details when publishing back
        </label> : <p>The durations differ by more than two seconds. You can use the lyrics as text for your recording.</p>}
        <button className="accent" disabled={working} onClick={() => void importReference()}>Edit these lyrics</button>
      </>}
    </section>}
    <section className="publish-tools" aria-label="Public lyric publication">
      <h2>Publish to LRCLIB</h2>
      {project.lrclib_record_id !== undefined && <div className="button-row">
        <span>Linked to LRCLIB record {project.lrclib_record_id}</span>
        <button disabled={working} onClick={() => { unlink(); setPrepared(null); }}>Unlink record</button>
      </div>}
      <p>Published lyrics are public and may be cached.</p>
      {lines.length > 0 && <details className="publish-review">
        <summary>Review line starts{missing ? ` · ${missing} untimed` : reviewed ? " · Locked" : ""}</summary>
        <ol>
          {lines.map((line) => <li key={line.id}><span className="line-clock">{clock(line.start_ms)}</span> {line.text}</li>)}
        </ol>
        <button disabled={working || !reviewable || reviewed} onClick={lockReviewed}>Lock these reviewed timings</button>
      </details>}
      <label className="check"><input type="checkbox" checked={rights} disabled={!!publishing} onChange={(event) => {
        setRights(event.target.checked);
        if (!event.target.checked) setPrepared(null);
      }} /> I have permission to publish these lyrics.</label>
      <button disabled={!rights || working || !reviewed} onClick={() => void preparePublication()}>Prepare publication</button>
      {publishing === "preparing" && <p role="status">Checking the current revision and existing records…</p>}
      {prepared && outgoing && <>
        <h3>Outgoing lyrics for revision {prepared.revision}</h3>
        <p>{outgoing.trackName} · {outgoing.artistName}{outgoing.albumName ? ` · ${outgoing.albumName}` : ""} · {outgoing.duration} s</p>
        <pre aria-label="Outgoing plain lyrics">{outgoing.plainLyrics}</pre>
        <pre aria-label="Outgoing synced lyrics">{outgoing.syncedLyrics}</pre>
        {prepared.existing && <>
          <h3>Existing LRCLIB record</h3>
          <pre>{prepared.existing.synced || prepared.existing.plain || "Instrumental"}</pre>
          <label className="check"><input type="checkbox" checked={existingAccepted} disabled={!!publishing}
            onChange={(event) => setExistingAccepted(event.target.checked)} /> I reviewed the existing record and want to add another version.</label>
        </>}
        <button disabled={working || (prepared.existing !== null && !existingAccepted)}
          onClick={() => void confirmPublication()}>Review public confirmation</button>
      </>}
      {publishing === "confirming" && <div className="button-row">
        <p role="status">Waiting for confirmation or the LRCLIB response…</p>
        <button onClick={() => void invoke("cancel_publish", { id: project.project_id }).catch((error) => setIssue(String(error)))}>Request cancellation</button>
      </div>}
      {receipt && <p role="status">{receipt.state === "verified" ? `Published and verified in LRCLIB${receipt.record_id ? ` as record ${receipt.record_id}` : ""}.`
        : receipt.state === "accepted" ? "Published. Verification is pending in LRCLIB."
          : "Publication outcome is unknown. Prepare again to check LRCLIB before considering another attempt."}</p>}
    </section>
  </dialog>;
}
