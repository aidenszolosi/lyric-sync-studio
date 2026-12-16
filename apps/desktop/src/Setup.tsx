import { Channel, invoke } from "@tauri-apps/api/core";
import { useEffect, useRef, useState } from "react";

export type SetupStatus = { runtime: boolean; tools: boolean; model: boolean; separator: boolean };

export function Setup({ current, forVocalRetry, complete, close }: {
  current: SetupStatus | null;
  forVocalRetry: boolean;
  complete: (status: SetupStatus, installedVocals: boolean) => void;
  close: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [installing, setInstalling] = useState(false);
  const [progress, setProgress] = useState("");
  const [error, setError] = useState("");
  const ready = current?.runtime && current.tools;

  useEffect(() => { dialog.current?.showModal(); }, []);

  async function install(withModel: boolean, withVocals = false) {
    const channel = new Channel<string>();
    channel.onmessage = setProgress;
    setInstalling(true);
    setError("");
    setProgress("Starting setup…");
    try {
      const status = await invoke<SetupStatus>("install_components", { withModel, withVocals, progress: channel });
      setProgress(withVocals ? "Vocal separation is ready." : status.model ? "The alignment model is ready." : "Manual editing is ready.");
      complete(status, withVocals);
    } catch (cause) {
      setError(String(cause));
      setProgress("");
    } finally {
      setInstalling(false);
    }
  }

  return <dialog ref={dialog} className="export-preview setup-dialog" aria-labelledby="setup-title" onClose={close}
    onCancel={(event) => { if (installing) event.preventDefault(); }}>
    <h2 id="setup-title">{forVocalRetry ? "Set up vocal separation" : "Set up LyricSync Studio"}</h2>
    <p>{forVocalRetry
      ? "Install the 84 MB vocal separation model and its local audio packages, then retry alignment on the vocals."
      : "The English alignment model is 378 MB. Optional vocal separation adds an 84 MB model and local audio packages."}</p>
    <dl>
      <div><dt>Audio editing</dt><dd>{ready ? "Ready" : "Setup required"}</dd></div>
      <div><dt>Alignment model</dt><dd>{current?.model ? "Installed" : "Setup required"}</dd></div>
      <div><dt>Vocal separation</dt><dd>{current?.separator ? "Installed" : "Available to install"}</dd></div>
    </dl>
    {progress && <p role="status">{progress}</p>}
    {error && <pre role="alert" className="problem">{error}</pre>}
    <div className="button-row">
      {(!current?.separator || forVocalRetry) && <button className={forVocalRetry ? "accent" : undefined}
        disabled={installing} onClick={() => void install(forVocalRetry && !current?.model, true)}>
        {forVocalRetry ? "Install and retry" : "Install vocal separation"}
      </button>}
      {!forVocalRetry && <>
        <button className="accent" disabled={installing} onClick={() => void install(true)}>
          {current?.model ? (current.runtime ? "Verify or repair setup" : "Update local engine") : "Install and download model"}
        </button>
        {!ready && <button disabled={installing} onClick={() => void install(false)}>Set up manual editing</button>}
      </>}
      <button disabled={installing} onClick={() => dialog.current?.close()}>{ready ? "Close" : "Later"}</button>
    </div>
  </dialog>;
}
