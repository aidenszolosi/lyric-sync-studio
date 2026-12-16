use crate::{err, managed_python, quiet_command, setup_root, AppResult};
use serde::{Deserialize, Serialize};
use std::fs::{self, OpenOptions};
use std::io::{BufRead, BufReader};
use std::path::Path;
use std::process::{Command, Stdio};
use tauri::{ipc::Channel, AppHandle, Manager};

#[derive(Default, Deserialize, Serialize)]
pub struct SetupStatus {
    #[serde(default, skip_serializing)]
    version: String,
    #[serde(default)]
    runtime: bool,
    tools: bool,
    model: bool,
    #[serde(default)]
    separator: bool,
    #[serde(default, skip_serializing)]
    separator_runtime: bool,
}

fn inspect() -> SetupStatus {
    let Ok(mut command) = managed_python() else {
        return SetupStatus::default();
    };
    let Ok(output) = command
        .args(["-m", "lyric_sync.desktop_setup", "status"])
        .output()
    else {
        return SetupStatus::default();
    };
    if !output.status.success() {
        return SetupStatus::default();
    }
    let Ok(mut status) = serde_json::from_slice::<SetupStatus>(&output.stdout) else {
        return SetupStatus::default();
    };
    status.runtime = status.version == env!("CARGO_PKG_VERSION");
    status.separator &= status.separator_runtime;
    status
}

#[tauri::command]
pub async fn setup_status() -> Result<SetupStatus, String> {
    tauri::async_runtime::spawn_blocking(inspect)
        .await
        .map_err(err)
}

#[tauri::command]
pub async fn install_components(
    app: AppHandle,
    with_model: bool,
    with_vocals: Option<bool>,
    progress: Channel<String>,
) -> AppResult<SetupStatus> {
    tauri::async_runtime::spawn_blocking(move || {
        let resources = app.path().resource_dir().map_err(err)?;
        install(
            &resources,
            with_model,
            with_vocals.unwrap_or_default(),
            |message| {
                let _ = progress.send(message);
            },
        )
    })
    .await
    .map_err(err)?
}

fn install(
    resources: &Path,
    with_model: bool,
    with_vocals: bool,
    report: impl Fn(String),
) -> AppResult<SetupStatus> {
    let root = setup_root()?;
    fs::create_dir_all(root).map_err(err)?;
    let lock = OpenOptions::new()
        .create(true)
        .truncate(false)
        .read(true)
        .write(true)
        .open(root.join("setup.lock"))
        .map_err(err)?;
    lock.try_lock()
        .map_err(|error| format!("Could not start setup. Another setup may be running. {error}"))?;

    let current = inspect();
    if !current.runtime || (with_vocals && !current.separator_runtime) {
        if std::env::var_os("LYRICSYNC_PYTHON").is_some() {
            return Err("Update the configured development interpreter with uv sync. Use --extra vocals for vocal separation.".into());
        }
        let uv = resources.join("setup-tools").join("uv.exe");
        let source = resources.join("runtime-source");
        if !uv.is_file() || !source.join("uv.lock").is_file() {
            return Err("This build has no bundled setup resources. Use the Windows installer or run the source bootstrap.".into());
        }
        let stage = tempfile::tempdir_in(root).map_err(err)?;
        copy_sources(&source, stage.path()).map_err(err)?;
        report("Installing the local Python runtime and audio engine…".into());
        let mut command = quiet_command(&uv);
        command
            .current_dir(stage.path())
            .env("UV_PROJECT_ENVIRONMENT", root.join(".venv"))
            .env("UV_PYTHON_INSTALL_DIR", root.join("python"))
            .env("UV_PYTHON_PREFERENCE", "only-managed")
            .args([
                "sync",
                "--locked",
                "--no-dev",
                "--inexact",
                "--no-editable",
                "--no-progress",
                "--reinstall-package",
                "lyricsync-studio",
            ]);
        if with_vocals || current.separator_runtime {
            command.args(["--extra", "vocals"]);
        }
        run(command, &report, "Python runtime installation", false)?;
    }

    report("Checking audio tools…".into());
    let mut command = managed_python()?;
    command
        .args(["-m", "lyric_sync.desktop_setup", "install", "--tools-dir"])
        .arg(root.join("audio-tools"));
    if with_model {
        command.arg("--with-model");
    }
    if with_vocals {
        command.arg("--with-vocals");
    }
    run(command, &report, "Audio and model setup", true)?;
    let status = inspect();
    if !status.runtime
        || !status.tools
        || (with_model && !status.model)
        || (with_vocals && !status.separator)
    {
        return Err("Setup finished without all required components. Try setup again.".into());
    }
    Ok(status)
}

fn copy_sources(source: &Path, destination: &Path) -> std::io::Result<()> {
    for item in fs::read_dir(source)? {
        let item = item?;
        let path = destination.join(item.file_name());
        let kind = item.file_type()?;
        if kind.is_dir() {
            fs::create_dir(&path)?;
            copy_sources(&item.path(), &path)?;
        } else if kind.is_file() {
            fs::copy(item.path(), path)?;
        }
    }
    Ok(())
}

fn run(
    mut command: Command,
    progress: &impl Fn(String),
    stage: &str,
    stream: bool,
) -> AppResult<()> {
    let mut child = command
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::piped())
        .spawn()
        .map_err(|error| format!("{stage} could not start. {error}"))?;
    let _group = match crate::supervisor::ProcessGroup::attach(&child) {
        Ok(group) => group,
        Err(error) => {
            let _ = child.kill();
            let _ = child.wait();
            return Err(error);
        }
    };
    let output = child.stderr.take().ok_or("Setup output is unavailable.")?;
    let mut tail = std::collections::VecDeque::new();
    for line in BufReader::new(output).split(b'\n') {
        let line = line.map_err(err)?;
        let line = String::from_utf8_lossy(&line).trim().to_owned();
        if line.is_empty() {
            continue;
        }
        if stream {
            progress(line.clone());
        }
        tail.push_back(line);
        if tail.len() > 6 {
            tail.pop_front();
        }
    }
    let result = child.wait().map_err(err)?;
    if !result.success() {
        return Err(format!(
            "{stage} failed ({result}). {}",
            tail.make_contiguous().join("\n")
        ));
    }
    Ok(())
}

#[cfg(all(test, windows))]
mod tests {
    use super::*;
    use std::path::PathBuf;

    #[test]
    #[ignore = "installs the optional runtime and downloads the local separator in a scratch environment"]
    fn packaged_vocal_install() {
        let path = |name| PathBuf::from(std::env::var_os(name).expect(name));
        let root = path("LYRICSYNC_RUNTIME_DIR");
        assert!(crate::SETUP_ROOT.set(root).is_ok());
        let before = inspect();
        assert!(before.runtime && before.model && !before.separator && !before.separator_runtime);
        let status = install(
            &path("LYRICSYNC_TEST_SETUP_RESOURCES"),
            false,
            true,
            |message| {
                println!("{message}");
            },
        )
        .unwrap();
        assert!(status.runtime && status.tools && status.model && status.separator);
    }

    #[test]
    #[ignore = "requires packaged resources and an isolated runtime from a previous release"]
    fn packaged_runtime_upgrade() {
        let path = |name| PathBuf::from(std::env::var_os(name).expect(name));
        let root = path("LYRICSYNC_RUNTIME_DIR");
        assert!(root.join(".venv").is_dir());
        assert!(crate::SETUP_ROOT.set(root).is_ok());
        let before = inspect();
        assert!(!before.runtime && before.tools && before.model);
        let status = install(
            &path("LYRICSYNC_TEST_SETUP_RESOURCES"),
            true,
            false,
            |message| {
                println!("{message}");
            },
        )
        .unwrap();
        assert!(status.runtime && status.tools && status.model);
    }

    #[test]
    #[ignore = "requires resources from a packaged build and downloads the local components"]
    fn packaged_first_run() {
        let path = |name| PathBuf::from(std::env::var_os(name).expect(name));
        let root = path("LYRICSYNC_RUNTIME_DIR");
        assert!(!root.join(".venv").exists());
        assert!(crate::SETUP_ROOT.set(root).is_ok());
        let resources = path("LYRICSYNC_TEST_SETUP_RESOURCES");
        let before = inspect();
        assert!(!before.runtime && !before.tools && !before.model);
        let report = |message| println!("{message}");
        let manual = install(&resources, false, false, report).unwrap();
        assert!(manual.runtime && manual.tools && !manual.model);
        let after = install(&resources, true, false, report).unwrap();
        assert!(after.runtime && after.tools && after.model);
        let destination = path("LYRICSYNC_TEST_SETUP_OUTPUT");
        let console = managed_python()
            .unwrap()
            .args(["-m", "lyric_sync.cli", "align", "--audio"])
            .arg(path("LYRICSYNC_TEST_SETUP_AUDIO"))
            .arg("--lyrics")
            .arg(path("LYRICSYNC_TEST_SETUP_LYRICS"))
            .arg("--out")
            .arg(&destination)
            .output()
            .unwrap();
        assert!(
            console.status.success(),
            "{}",
            String::from_utf8_lossy(&console.stderr)
        );
        let project = crate::read_project(destination.join("project.json")).unwrap();
        assert!(
            project["candidate"]["matched_words"]
                .as_u64()
                .unwrap_or_default()
                > 0
        );
        println!(
            "Real alignment after first-run setup matched {} words.",
            project["candidate"]["matched_words"]
        );
    }
}
