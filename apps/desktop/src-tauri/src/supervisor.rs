use crate::{err, managed_python, AppResult};
use serde_json::{json, Value};
use std::io::{BufRead, BufReader, Write};
use std::path::Path;
use std::process::{Child, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{self, RecvTimeoutError};
use std::time::{Duration, Instant};

pub fn align(
    root: &Path,
    id: &str,
    manifest: &Path,
    cancel: &AtomicBool,
    mut progress: impl FnMut(&Value),
) -> AppResult<()> {
    let mut command = managed_python()?;
    command
        .args(["-m", "lyric_sync.worker", "--job-root"])
        .arg(root)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::inherit());
    let mut child = command.spawn().map_err(err)?;
    let group = match ProcessGroup::attach(&child) {
        Ok(group) => group,
        Err(error) => {
            let _ = child.kill();
            let _ = child.wait();
            return Err(error);
        }
    };
    let result = (|| {
        let mut input = child.stdin.take().ok_or("Worker input is unavailable.")?;
        let output = child.stdout.take().ok_or("Worker output is unavailable.")?;
        let (messages, incoming) = mpsc::channel();
        let reader = std::thread::spawn(move || {
            for line in BufReader::new(output).lines() {
                if messages.send(line).is_err() {
                    break;
                }
            }
        });
        let request =
            |input: &mut std::process::ChildStdin, token, method, params| -> AppResult<()> {
                writeln!(
                    input,
                    "{}",
                    json!({"v":1,"id":token,"method":method,"params":params})
                )
                .map_err(err)?;
                input.flush().map_err(err)
            };
        let execution = (|| {
            request(&mut input, "handshake", "hello", json!({}))?;
            let hello = incoming
                .recv_timeout(Duration::from_secs(15))
                .map_err(err)?
                .map_err(err)?;
            let reply: Value = serde_json::from_str(&hello).map_err(err)?;
            if reply["id"] != "handshake" || reply["v"] != 1 || reply["result"]["protocol"] != 1 {
                return Err("Worker did not complete the v1 handshake.".into());
            }
            let actual = reply["result"]["engine_version"].as_str();
            let expected = env!("CARGO_PKG_VERSION");
            if actual != Some(expected) {
                return Err(format!(
                    "The local alignment engine version is {}. This app needs {}. Open Setup and choose Update local engine.",
                    actual.unwrap_or("unreported"),
                    expected,
                ));
            }
            request(
                &mut input,
                "alignment",
                "align",
                json!({"job_id": id, "manifest_path": manifest}),
            )?;
            let started = Instant::now();
            let mut cancel_at = None;
            let mut last_ping = started;
            let mut last_heartbeat = started;
            loop {
                if started.elapsed() > Duration::from_secs(1800) {
                    return Err("The alignment job exceeded 30 minutes.".into());
                }
                if cancel.load(Ordering::Relaxed) && cancel_at.is_none() {
                    request(&mut input, "cancel", "cancel", json!({"job_id":id}))?;
                    cancel_at = Some(Instant::now());
                }
                if cancel_at.is_some_and(|since| since.elapsed() > Duration::from_secs(15)) {
                    return Err("Alignment cancelled after the worker deadline.".into());
                }
                if last_ping.elapsed() >= Duration::from_secs(10) {
                    request(&mut input, "heartbeat", "ping", json!({}))?;
                    last_ping = Instant::now();
                }
                if last_heartbeat.elapsed() > Duration::from_secs(40) {
                    return Err("The worker heartbeat stopped.".into());
                }
                let line = match incoming.recv_timeout(Duration::from_millis(200)) {
                    Ok(line) => line.map_err(err)?,
                    Err(RecvTimeoutError::Timeout) => continue,
                    Err(RecvTimeoutError::Disconnected) => {
                        return Err("The alignment worker stopped early.".into())
                    }
                };
                let message: Value = serde_json::from_str(&line).map_err(err)?;
                if message["v"] != 1 {
                    return Err("Worker sent an unexpected protocol version.".into());
                }
                if message["id"] == "heartbeat" && message["result"]["alive"] == true {
                    last_heartbeat = Instant::now();
                    continue;
                }
                if message["id"] == "cancel" {
                    continue;
                }
                if message["id"] != "alignment" {
                    return Err("Worker returned an unexpected request ID.".into());
                }
                if let Some(reason) = message["error"]["message"].as_str() {
                    return Err(reason.into());
                }
                if let Some(kind) = message["event"].as_str() {
                    if message["job_id"] != id {
                        return Err("Worker event belongs to a different job.".into());
                    }
                    match kind {
                        "progress" => progress(&message),
                        "result" if message["artifact"] == "alignment.json" => return Ok(()),
                        "cancelled" => return Err("Alignment cancelled.".into()),
                        _ => return Err("Worker sent an unknown or invalid event.".into()),
                    }
                }
            }
        })();
        drop(input);
        if execution.is_err() {
            drop(group);
            let _ = child.kill();
        }
        let _ = child.wait();
        let _ = reader.join();
        execution
    })();
    if result.is_err() {
        let _ = child.kill();
        let _ = child.wait();
    }
    result
}

#[cfg(windows)]
pub(super) struct ProcessGroup(windows_sys::Win32::Foundation::HANDLE);

#[cfg(windows)]
impl ProcessGroup {
    pub(super) fn attach(child: &Child) -> AppResult<Self> {
        use std::os::windows::io::AsRawHandle;
        use std::ptr::null;
        use windows_sys::Win32::System::JobObjects::{
            AssignProcessToJobObject, CreateJobObjectW, JobObjectExtendedLimitInformation,
            SetInformationJobObject, JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
            JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
        };

        // The worker has not received stdin and cannot start decoding before assignment.
        unsafe {
            let handle = CreateJobObjectW(null(), null());
            if handle.is_null() {
                return Err(format!(
                    "Could not create a Windows Job Object: {}",
                    std::io::Error::last_os_error()
                ));
            }
            let group = Self(handle);
            let mut limits = std::mem::zeroed::<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>();
            limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
            if SetInformationJobObject(
                handle,
                JobObjectExtendedLimitInformation,
                &limits as *const _ as _,
                std::mem::size_of_val(&limits) as u32,
            ) == 0
                || AssignProcessToJobObject(handle, child.as_raw_handle() as _) == 0
            {
                return Err(format!(
                    "Could not supervise the Windows worker process: {}",
                    std::io::Error::last_os_error()
                ));
            }
            Ok(group)
        }
    }
}

#[cfg(windows)]
impl Drop for ProcessGroup {
    fn drop(&mut self) {
        unsafe {
            windows_sys::Win32::Foundation::CloseHandle(self.0);
        }
    }
}

#[cfg(not(windows))]
pub(super) struct ProcessGroup;

#[cfg(not(windows))]
impl ProcessGroup {
    pub(super) fn attach(_: &Child) -> AppResult<Self> {
        Ok(Self)
    }
}
