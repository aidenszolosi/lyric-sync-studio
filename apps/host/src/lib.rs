use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::error::Error;
use std::io::{BufRead, Write};

pub mod project;

pub const VERSION: u32 = 1;

#[derive(Serialize)]
pub struct Request<'a> {
    v: u32,
    id: &'a str,
    method: &'a str,
    params: Value,
}

#[derive(Debug, Deserialize)]
pub struct Response {
    pub v: u32,
    pub id: String,
    pub result: Option<Value>,
    pub error: Option<WorkerError>,
}

#[derive(Debug, Deserialize)]
pub struct WorkerError {
    pub code: String,
    pub message: String,
}

pub fn request(
    input: &mut impl Write,
    output: &mut impl BufRead,
    id: &str,
    method: &str,
    params: Value,
) -> Result<Value, Box<dyn Error>> {
    serde_json::to_writer(
        &mut *input,
        &Request {
            v: VERSION,
            id,
            method,
            params,
        },
    )?;
    writeln!(input)?;
    input.flush()?;
    let mut line = String::new();
    if output.read_line(&mut line)? == 0 {
        return Err("Worker closed the protocol stream".into());
    }
    let response: Response = serde_json::from_str(&line)?;
    if response.v != VERSION || response.id != id {
        return Err("Worker response did not match the request version and ID".into());
    }
    match (response.result, response.error) {
        (Some(result), None) => Ok(result),
        (None, Some(error)) => Err(format!("{}: {}", error.code, error.message).into()),
        _ => Err("Worker response must include exactly one of result or error".into()),
    }
}

pub fn handshake(
    input: &mut impl Write,
    output: &mut impl BufRead,
) -> Result<Value, Box<dyn Error>> {
    let result = request(input, output, "hello-1", "hello", json!({}))?;
    if result["protocol"].as_u64() != Some(VERSION.into()) || !result["capabilities"].is_array() {
        return Err("Worker handshake did not describe a compatible protocol".into());
    }
    Ok(result)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rejects_a_response_with_a_different_id() {
        let mut requests = Vec::new();
        let mut response = br#"{"v":1,"id":"wrong-id","result":{}}"#.as_slice();
        assert!(handshake(&mut requests, &mut response).is_err());
        let sent: Value = serde_json::from_slice(&requests).unwrap();
        assert_eq!(sent["method"], "hello");
    }

    #[test]
    fn checks_worker_capabilities() {
        let mut requests = Vec::new();
        let mut response =
            br#"{"v":1,"id":"hello-1","result":{"protocol":1,"capabilities":[]}}"#.as_slice();
        assert!(handshake(&mut requests, &mut response).is_ok());
    }
}
