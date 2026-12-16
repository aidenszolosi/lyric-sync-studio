use lyricsync_host::{handshake, request};
use serde_json::json;
use std::error::Error;
use std::io::BufReader;
use std::process::{Command, Stdio};

fn main() -> Result<(), Box<dyn Error>> {
    let python = std::env::args_os()
        .nth(1)
        .ok_or("Pass the managed Python executable path")?;
    let mut child = Command::new(python)
        .args(["-m", "lyric_sync.worker"])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()?;
    let result = (|| {
        let mut input = child.stdin.take().ok_or("Missing stdin")?;
        let mut output = BufReader::new(child.stdout.take().ok_or("Missing stdout")?);
        let hello = handshake(&mut input, &mut output)?;
        let heartbeat = request(&mut input, &mut output, "ping-1", "ping", json!({}))?;
        if heartbeat["alive"].as_bool() != Some(true) {
            return Err("Invalid heartbeat response".into());
        }
        println!("{}", serde_json::to_string_pretty(&hello)?);
        Ok(())
    })();
    if result.is_err() {
        let _ = child.kill();
    }
    let exit = child.wait()?;
    if result.is_ok() && !exit.success() {
        return Err(format!("Worker exited with {exit}").into());
    }
    result
}
