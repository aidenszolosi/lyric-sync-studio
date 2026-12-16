use lyricsync_host::project::ProjectStore;
use serde_json::Value;
use std::error::Error;
use std::ffi::OsString;
use std::path::Path;

fn text(value: OsString) -> Result<String, Box<dyn Error>> {
    value
        .into_string()
        .map_err(|_| "Expected a Unicode argument".into())
}

fn main() -> Result<(), Box<dyn Error>> {
    let args: Vec<_> = std::env::args_os().skip(1).collect();
    let usage = "Usage: project-store <db> save <project.json> <expected revision> | project-store <db> open <id>";
    match args.as_slice() {
        [db, command, snapshot, expected] if command == "save" => {
            let data: Value = serde_json::from_reader(std::fs::File::open(snapshot)?)?;
            let mut store = ProjectStore::open(Path::new(db))?;
            store.save_revision(&data, text(expected.clone())?.parse()?)?;
        }
        [db, command, id] if command == "open" => {
            let store = ProjectStore::open(Path::new(db))?;
            let data = store
                .open_current(&text(id.clone())?)?
                .ok_or("Project not found")?;
            println!("{}", serde_json::to_string(&data)?);
        }
        _ => return Err(usage.into()),
    }
    Ok(())
}
