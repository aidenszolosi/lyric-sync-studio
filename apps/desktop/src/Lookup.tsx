import { invoke } from "@tauri-apps/api/core";
import { useEffect, useRef, useState } from "react";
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

export function Lookup({ project, update, save, close }: {
  project: Project;
  update: (metadata: Project["metadata"]) => void;
  save: () => Promise<boolean>;
  close: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [response, setResponse] = useState<LookupResult | null>(null);
  const [selected, setSelected] = useState<Record | null>(null);
  const [looking, setLooking] = useState(false);
  const [issue, setIssue] = useState("");
  const [rights, setRights] = useState(false);
  const [prepared, setPrepared] = useState<Prepared | null>(null);
  const [existingAccepted, setExistingAccepted] = useState(false);
  const [publishing, setPublishing] = useState<"preparing" | "confirming" | null>(null);
  const [receipt, setReceipt] = useState<Receipt | null>(null);
  const outgoing = prepared ? JSON.parse(prepared.payload) as { plainLyrics: string; syncedLyrics: string } : null;
  useEffect(() => { dialog.current?.showModal(); }, []);

  async function lookup(refresh: boolean) {
    setLooking(true);
    setIssue("");
    try {
      if (!await save()) {
        setIssue("Save the project metadata before searching.");
        return;
      }
      const result = await invoke<LookupResult>("lrclib_lookup", { id: project.project_id, refresh });
      setResponse(result);
      setSelected(result.data.state === "exact" ? result.data.records[0] ?? null : null);
    } catch (error) {
      setIssue(String(error));
    } finally {
      setLooking(false);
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
    if (!prepared || !rights || !await save()) return;
    setIssue("");
    setPublishing("confirming");
    try {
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
    onCancel={(event) => { if (publishing) event.preventDefault(); }}>
    <h2>Track details and LRCLIB</h2>
    <div className="lookup-fields">
      {(["title", "artist", "album"] as const).map((field) =>
        <label key={field}>{field[0].toUpperCase() + field.slice(1)}
          <input value={project.metadata[field]} maxLength={300} disabled={looking || !!publishing} onChange={(event) => {
            update({ ...project.metadata, [field]: event.target.value });
            setSelected(null);
            setResponse(null);
            setPrepared(null);
          }}/>
        </label>
      )}
    </div>
    <p>Lookup sends the track title, artist, album and duration to LRCLIB.</p>
    <div className="button-row">
      <button className="accent" disabled={looking || !!publishing} onClick={() => void lookup(false)}>Look up lyrics</button>
      {response && <button disabled={looking || !!publishing} onClick={() => void lookup(true)}>Refresh</button>}
      <button disabled={!!publishing} onClick={() => dialog.current?.close()}>Close</button>
    </div>
    {looking && <p role="status">Looking up track…</p>}
    {issue && <p className="problem" role="alert">{issue}</p>}
    {response && <>
      {response.stale && <p role="status">Showing an older cached result. {response.warning}</p>}
      {response.cached && !response.stale && <p role="status">Cached result</p>}
      {response.data.state === "empty" && <p>LRCLIB returned no matching recordings.</p>}
      {response.data.state === "candidates" && <p>Choose a recording to preview. Versions can differ in length and lyrics.</p>}
      {response.data.records.length > 0 && <ul className="lookup-results" aria-label="LRCLIB recordings">
        {response.data.records.map((record) => <li key={record.id}>
          <button aria-pressed={selected?.id === record.id} onClick={() => setSelected(record)}>
            {record.title} · {record.artist}{record.album ? ` · ${record.album}` : ""} · {record.duration_seconds.toFixed(1)} s
          </button>
        </li>)}
      </ul>}
    </>}
    {selected && <section aria-label="LRCLIB lyrics preview">
      {selected.instrumental ? <p>Instrumental</p>
        : <pre>{(selected.synced || selected.plain || "This record has no lyrics.").slice(0, 262144)}</pre>}
    </section>}
    <section className="publish-tools" aria-label="Public lyric publication">
      <h2>Publish to LRCLIB</h2>
      <p>Review and lock each timed line first. Published lyrics are public and may be cached.</p>
      <label className="check"><input type="checkbox" checked={rights} disabled={!!publishing} onChange={(event) => {
        setRights(event.target.checked);
        if (!event.target.checked) setPrepared(null);
      }} /> I have permission to publish these lyrics.</label>
      <button disabled={!rights || !!publishing || looking} onClick={() => void preparePublication()}>Prepare publication</button>
      {publishing === "preparing" && <p role="status">Checking the current revision and existing records…</p>}
      {prepared && outgoing && <>
        <h3>Outgoing lyrics for revision {prepared.revision}</h3>
        <pre aria-label="Outgoing plain lyrics">{outgoing.plainLyrics}</pre>
        <pre aria-label="Outgoing synced lyrics">{outgoing.syncedLyrics}</pre>
        {prepared.existing && <>
          <h3>Existing LRCLIB record</h3>
          <pre>{prepared.existing.synced || prepared.existing.plain || "Instrumental"}</pre>
          <label className="check"><input type="checkbox" checked={existingAccepted} disabled={!!publishing}
            onChange={(event) => setExistingAccepted(event.target.checked)} /> I reviewed the existing record and want to add another version.</label>
        </>}
        <button disabled={!!publishing || (prepared.existing !== null && !existingAccepted)}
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
