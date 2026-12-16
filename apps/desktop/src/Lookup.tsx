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
type Receipt = {
  state: "verified" | "accepted" | "unknown" | "rejected" | "cancelled";
  record_id: number | null; message?: string; can_check?: boolean;
};
export type ImportedLyrics = { recordId: number; publishBack: boolean; includeVersions: boolean };

export function Lookup({ project, update, editLyrics, importTimings, startProject, unlink, lockReviewed, save, close, error }: {
  project?: Project;
  update: (metadata: Project["metadata"]) => void;
  editLyrics: (lyrics: string, imported: ImportedLyrics) => void;
  importTimings: (imported: ImportedLyrics) => Promise<void>;
  startProject: (id: number, timings: boolean) => Promise<void>;
  unlink: () => void;
  lockReviewed: () => void;
  save: () => Promise<boolean>;
  close: () => void;
  error?: string;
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
  const [fields, setFields] = useState({ title: "", artist: "", album: "", language: "en" });
  const [rights, setRights] = useState(false);
  const [prepared, setPrepared] = useState<Prepared | null>(null);
  const [existingAccepted, setExistingAccepted] = useState(false);
  const [publishing, setPublishing] = useState<"preparing" | "confirming" | "checking" | null>(null);
  const [receipt, setReceipt] = useState<Receipt | null>(null);
  const outgoing = prepared ? JSON.parse(prepared.payload) as {
    trackName: string; artistName: string; albumName: string; duration: number;
    plainLyrics: string; syncedLyrics: string;
  } : null;
  const hasUntimedLyrics = (record: Record) => !!record.plain?.trim() && !record.synced?.trim() && !record.instrumental;
  const shownRecords = response?.data.records.filter((record) => !untimedOnly || hasUntimedLyrics(record)) ?? [];
  const metadata = project?.metadata ?? fields;
  const lines = project?.lines.filter((line) => line.text.trim()) ?? [];
  const missing = lines.filter((line) => line.start_ms === null).length;
  const reviewable = lines.length > 0 && missing === 0;
  const reviewed = reviewable && lines.every((line) => line.locked);
  const working = looking || importing || !!publishing;
  const closeEnough = (record: Record) =>
    !project || Math.abs(record.duration_seconds - project.audio.duration_ms / 1000) <= 2;
  useEffect(() => { dialog.current?.showModal(); }, []);
  useEffect(() => {
    if (!project?.project_id) return;
    void invoke<Receipt | null>("publication_status", { id: project.project_id }).then(setReceipt)
      .catch((error) => setIssue(String(error)));
  }, [project?.project_id]);

  function selectRecord(record: Record | null) {
    setSelected(record);
    setPublishBack(!!record && closeEnough(record));
  }

  async function lookup(refresh: boolean, includeVersions: boolean) {
    setLooking(true);
    setIssue("");
    try {
      if (project && !await save()) {
        setIssue("Save the project metadata before searching.");
        return;
      }
      const result = project
        ? await invoke<LookupResult>("lrclib_lookup", { id: project.project_id, refresh, includeVersions })
        : await invoke<LookupResult>("lrclib_search", { title: fields.title, artist: fields.artist, album: fields.album });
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

  async function importReference(timings: boolean) {
    if (!selected) return;
    setImporting(true);
    setIssue("");
    try {
      if (!project) {
        await startProject(selected.id, timings);
        return;
      }
      const imported = { recordId: selected.id, publishBack, includeVersions: versions };
      if (timings) {
        await importTimings(imported);
        return;
      }
      const lyrics = await invoke<string>("lrclib_reference", {
        id: project.project_id, recordId: selected.id, includeVersions: versions,
      });
      editLyrics(lyrics, imported);
    } catch (error) {
      setIssue(String(error));
    } finally {
      setImporting(false);
    }
  }

  async function preparePublication() {
    if (!project) return;
    setIssue("");
    setPrepared(null);
    setExistingAccepted(false);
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
    if (!project || !prepared || !rights) return;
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

  async function checkPublication() {
    if (!project) return;
    setIssue("");
    setPublishing("checking");
    try {
      setReceipt(await invoke<Receipt>("check_publish", { id: project.project_id }));
    } catch (error) {
      setIssue(String(error));
    } finally {
      setPublishing(null);
    }
  }

  return <dialog ref={dialog} className="export-preview lookup" onClose={close}
    onCancel={(event) => { if (working) event.preventDefault(); }}>
    <h2>{project ? "Track details and LRCLIB" : "Find a recording on LRCLIB"}</h2>
    <div className="lookup-fields">
      {(["title", "artist", "album"] as const).map((field) =>
        <label key={field}>{field[0].toUpperCase() + field.slice(1)}
          <input value={metadata[field]} maxLength={300} disabled={working} onChange={(event) => {
            const next = { ...metadata, [field]: event.target.value };
            if (project) update(next);
            else setFields(next);
            selectRecord(null);
            setResponse(null);
            setPrepared(null);
          }}/>
        </label>
      )}
    </div>
    <p>{project ? "Exact lookup also uses your recording’s duration." : "Search by title, with artist and album to narrow the results."}</p>
    <div className="button-row">
      {project && <button className="accent" disabled={working} onClick={() => void lookup(false, false)}>Look up lyrics</button>}
      <button className={project ? undefined : "accent"} disabled={working} onClick={() => void lookup(false, true)}>Search versions</button>
      {response && <button disabled={working} onClick={() => void lookup(true, versions)}>Refresh</button>}
      <button disabled={working} onClick={() => dialog.current?.close()}>Close</button>
    </div>
    {looking && <p role="status">Looking up track…</p>}
    {(issue || error) && <p className="problem" role="alert">{issue || error}</p>}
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
            {" · "}{record.instrumental ? "Instrumental" : record.synced?.trim()
              ? record.plain?.trim() ? "Plain + synced" : "Synced"
              : hasUntimedLyrics(record) ? "Plain only" : "No text"}
          </button>
        </li>)}
      </ul>}
    </>}
    {selected && <section aria-label="LRCLIB lyrics preview">
      {selected.instrumental ? <p>Instrumental</p>
        : <pre>{(selected.plain?.trim() ? selected.plain : selected.synced?.trim() ? selected.synced : "This record has no lyrics.").slice(0, 262144)}</pre>}
      {!selected.instrumental && (selected.synced?.trim() || selected.plain?.trim()) && <>
        {project && (closeEnough(selected) ? <label className="check">
          <input type="checkbox" checked={publishBack} disabled={working} onChange={(event) => setPublishBack(event.target.checked)} />
          Use this recording’s track details when publishing back
        </label> : <p>The durations differ by more than two seconds. You can use the lyrics as text for your recording.</p>)}
        <div className="button-row">
          <button className="accent" disabled={working} onClick={() => void importReference(false)}>
            {project ? "Edit these lyrics" : "Choose audio and edit lyrics"}
          </button>
          {!!selected.synced?.trim() && closeEnough(selected) && <button disabled={working} onClick={() => void importReference(true)}>
            {project ? "Import existing timings" : "Choose audio and import timings"}
          </button>}
        </div>
      </>}
    </section>}
    {project && <section className="publish-tools" aria-label="Public lyric publication">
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
        <div className="publish-comparison">
          <section>
            <h3>Existing LRCLIB entry</h3>
            {prepared.existing ? <>
              <p>{prepared.existing.title} · {prepared.existing.artist} · {prepared.existing.album || "No album"} · {prepared.existing.duration_seconds} s</p>
              <pre aria-label="Existing plain lyrics">{prepared.existing.plain || "No plain lyrics"}</pre>
              <pre aria-label="Existing synced lyrics">{prepared.existing.synced || "No synced lyrics"}</pre>
            </> : <p>No exact recording found.</p>}
          </section>
          <section>
            <h3>Proposed lyrics for revision {prepared.revision}</h3>
            <p>{outgoing.trackName} · {outgoing.artistName} · {outgoing.albumName || "No album"} · {outgoing.duration} s</p>
            <pre aria-label="Outgoing plain lyrics">{outgoing.plainLyrics}</pre>
            <pre aria-label="Outgoing synced lyrics">{outgoing.syncedLyrics}</pre>
          </section>
        </div>
        {prepared.existing &&
          <label className="check"><input type="checkbox" checked={existingAccepted} disabled={!!publishing}
            onChange={(event) => setExistingAccepted(event.target.checked)} /> I reviewed the existing entry and want to publish a new revision.</label>}
        <button disabled={working || (prepared.existing !== null && !existingAccepted)}
          onClick={() => void confirmPublication()}>Review public confirmation</button>
      </>}
      {publishing === "confirming" && <div className="button-row">
        <p role="status">Waiting for confirmation or the LRCLIB response…</p>
        <button onClick={() => void invoke("cancel_publish", { id: project.project_id }).catch((error) => setIssue(String(error)))}>Request cancellation</button>
      </div>}
      {receipt && <p role="status">{receipt.state === "verified" ? `Published and verified in LRCLIB${receipt.record_id ? ` as record ${receipt.record_id}` : ""}.`
        : receipt.state === "accepted" ? "Published. Verification is pending in LRCLIB."
          : receipt.state === "rejected" ? receipt.message || "Submission rejected. The draft is saved."
            : receipt.state === "cancelled" ? "Publication cancelled. The draft is saved."
              : "Publication outcome still needs checking. The draft is saved."}</p>}
      {receipt && (receipt.state === "accepted" || receipt.state === "unknown") && receipt.can_check !== false &&
        <button disabled={working} onClick={() => void checkPublication()}>
          {publishing === "checking" ? "Checking LRCLIB…" : "Check publication"}
        </button>}
    </section>}
  </dialog>;
}
