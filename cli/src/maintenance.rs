//! `openellie backup`, `openellie restore` and `openellie wipe`.

use std::fs;
use std::io::{self, BufRead, Write};
use std::os::unix::fs::OpenOptionsExt;
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};

use super::{
    NVIDIA_ACCOUNT, TELEGRAM_ACCOUNT, brain_request, format_time, keychain_entry, printable,
    service, state_dir,
};

const PENDING: &str = "restore-pending.tar.gz";
const RESULT: &str = "restore-result.json";
const MAX_BACKUP_BYTES: u64 = 2_000_000_000;
const WIPE_PHRASE: &str = "wipe everything";

/// Read one line from the terminal after showing `prompt`.
pub fn ask(prompt: &str) -> Result<String, String> {
    print!("{prompt}");
    io::stdout().flush().ok();
    let mut line = String::new();
    io::stdin()
        .lock()
        .read_line(&mut line)
        .map_err(|e| format!("could not read your answer: {e}"))?;
    Ok(line.trim().to_string())
}

pub fn yes(prompt: &str) -> Result<bool, String> {
    Ok(matches!(
        ask(&format!("{prompt} [y/N] "))?.to_lowercase().as_str(),
        "y" | "yes"
    ))
}

fn kb(bytes: u64) -> String {
    if bytes >= 1_000_000 {
        format!("{:.1} MB", bytes as f64 / 1_000_000.0)
    } else {
        format!("{} KB", bytes.div_ceil(1000))
    }
}

// ---------- backup ----------

pub fn backup(list: bool) -> Result<(), String> {
    if list {
        let body = brain_request(reqwest::Method::GET, "/v1/backups", None)?;
        let items = body["backups"].as_array().cloned().unwrap_or_default();
        if items.is_empty() {
            println!("No backups yet. Make one with: openellie backup");
        }
        for b in items {
            println!(
                "{}  {:>9}  {}",
                format_time(b["created"].as_f64().unwrap_or(0.0) as i64),
                kb(b["bytes"].as_u64().unwrap_or(0)),
                printable_path(b["path"].as_str().unwrap_or("?")),
            );
        }
        return Ok(());
    }
    let body = brain_request(reqwest::Method::POST, "/v1/backup", None)?;
    println!(
        "Backup written: {} ({}).",
        printable_path(body["path"].as_str().unwrap_or("?")),
        kb(body["bytes"].as_u64().unwrap_or(0))
    );
    println!(
        "It holds memory, the audit log, reminders, settings, the persona, the Telegram \
         allow-list, paired phones and the workspace. No keys: they stay in the Keychain."
    );
    println!("Ellie also makes one a day by herself and keeps the newest 7 (backup_keep).");
    Ok(())
}

fn printable_path(text: &str) -> String {
    text.chars().filter(|c| !c.is_control()).collect()
}

// ---------- restore ----------

pub fn restore(file: &Path, assume_yes: bool) -> Result<(), String> {
    let path = file
        .canonicalize()
        .map_err(|_| format!("no such file: {}", file.display()))?;
    let meta = fs::metadata(&path).map_err(|e| format!("{}: {e}", path.display()))?;
    if !meta.is_file() {
        return Err(format!("{} is not a file", path.display()));
    }
    if meta.len() > MAX_BACKUP_BYTES {
        return Err("that file is too large to be an Ellie backup".into());
    }
    let state = state_dir()?;
    println!("Restore {}", path.display());
    println!(
        "This replaces Ellie's memory, audit log, reminders, settings, persona, Telegram \
         allow-list, paired phones and workspace with the backup."
    );
    println!(
        "Your current data is not deleted: it moves to {}/before-restore-<time>/.",
        state.display()
    );
    if !assume_yes && ask("Type restore to continue: ")? != "restore" {
        return Err("nothing was changed".into());
    }
    let pending = state.join(PENDING);
    let _ = fs::remove_file(state.join(RESULT));
    copy_private(&path, &pending)?;
    // The brain checks and applies the backup when it starts, before it opens any data.
    if let Err(e) = service::run(service::Action::Restart) {
        println!("{e}");
        println!("The backup is queued. Start the brain and it will be restored first.");
        return Ok(());
    }
    print!("Waiting for the brain to restore it");
    io::stdout().flush().ok();
    let deadline = Instant::now() + Duration::from_secs(60);
    while Instant::now() < deadline {
        std::thread::sleep(Duration::from_millis(500));
        print!(".");
        io::stdout().flush().ok();
        if let Ok(text) = fs::read_to_string(state.join(RESULT)) {
            println!();
            let result: serde_json::Value =
                serde_json::from_str(&text).map_err(|_| "unreadable restore result".to_string())?;
            if result["ok"].as_bool() == Some(true) {
                println!(
                    "Restored the backup from {} ({} files). Previous data: {}",
                    printable(result["restored"].as_str().unwrap_or("?")),
                    result["files"],
                    printable_path(result["previous_data"].as_str().unwrap_or("?")),
                );
                return Ok(());
            }
            return Err(format!(
                "the brain refused the backup: {}. Nothing was changed.",
                printable(result["error"].as_str().unwrap_or("unknown reason"))
            ));
        }
    }
    println!();
    Err("the brain did not report back in time. Check: openellie service logs".into())
}

fn copy_private(from: &Path, to: &Path) -> Result<(), String> {
    let mut source = fs::File::open(from).map_err(|e| format!("{}: {e}", from.display()))?;
    let _ = fs::remove_file(to);
    let mut target = fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .mode(0o600)
        .custom_flags(libc::O_NOFOLLOW)
        .open(to)
        .map_err(|e| format!("{}: {e}", to.display()))?;
    io::copy(&mut source, &mut target).map_err(|e| format!("copy failed: {e}"))?;
    Ok(())
}

// ---------- wipe ----------

/// The state folder, but only if deleting it cannot hit anything else.
fn wipe_target() -> Result<PathBuf, String> {
    let state = state_dir()?;
    if !state.is_absolute() {
        return Err(format!(
            "refusing to wipe a relative path: {}",
            state.display()
        ));
    }
    let home = std::env::var("HOME").map(PathBuf::from).unwrap_or_default();
    if state.parent().is_none() || state == home || home.starts_with(&state) {
        return Err(format!("refusing to wipe {}", state.display()));
    }
    match fs::symlink_metadata(&state) {
        Ok(m) if m.file_type().is_symlink() => Err(format!(
            "{} is a symlink. Remove it yourself.",
            state.display()
        )),
        Ok(m) if !m.is_dir() => Err(format!("{} is not a folder", state.display())),
        Ok(_) | Err(_) => Ok(state),
    }
}

pub fn wipe(keep_keys: bool) -> Result<(), String> {
    let state = wipe_target()?;
    println!("This deletes Ellie's data from this Mac. It cannot be undone.\n");
    if state.exists() {
        println!("  {}/  everything in it:", state.display());
        let mut names: Vec<String> = fs::read_dir(&state)
            .map_err(|e| format!("{}: {e}", state.display()))?
            .filter_map(|e| e.ok())
            .map(|e| e.file_name().to_string_lossy().to_string())
            .collect();
        names.sort();
        for chunk in names.chunks(6) {
            println!("      {}", chunk.join("  "));
        }
        println!("      (memory, audit log, reminders, workspace, backups, logs, settings)");
    }
    println!("  the background services (brain, SearXNG, keep-awake)");
    if keep_keys {
        println!("  (keeping the NVIDIA key and Telegram token in the Keychain)");
    } else {
        println!("  the NVIDIA key and Telegram bot token in your Keychain");
    }
    println!(
        "\nNot touched: this repository, the openellie command, Tailscale and any backup you \
         copied elsewhere."
    );
    println!("To keep a copy first, run: openellie backup, then copy the file out of the folder.");
    if ask(&format!("\nType \"{WIPE_PHRASE}\" to continue: "))? != WIPE_PHRASE {
        return Err("nothing was deleted".into());
    }
    if let Err(e) = service::run(service::Action::Uninstall) {
        println!("Services: {e}");
    }
    if brain_still_running() {
        return Err(
            "a brain is still running (started by hand?). Stop it, then run openellie wipe again. \
             The background services were already removed (openellie service install brings them back). \
             Nothing was deleted."
                .into(),
        );
    }
    if !keep_keys {
        for account in [NVIDIA_ACCOUNT, TELEGRAM_ACCOUNT] {
            match keychain_entry(account).and_then(|e| {
                e.delete_credential()
                    .map_err(|err| format!("{account}: {err}"))
            }) {
                Ok(()) => println!("Removed {account} from the Keychain"),
                Err(e) if e.contains("No matching entry") || e.contains("not found") => {}
                Err(e) => println!("Keychain: {e}"),
            }
        }
    }
    if state.exists() {
        fs::remove_dir_all(&state)
            .map_err(|e| format!("could not delete {}: {e}", state.display()))?;
        println!("Deleted {}", state.display());
    }
    println!("Done. To start again: openellie onboard");
    Ok(())
}

fn brain_still_running() -> bool {
    super::brain_url()
        .ok()
        .and_then(|url| {
            super::brain_http(Duration::from_secs(2))
                .ok()?
                .get(format!("{url}/health"))
                .send()
                .ok()
        })
        .is_some_and(|r| r.status().is_success())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sizes_read_naturally() {
        assert_eq!(kb(512), "1 KB");
        assert_eq!(kb(48_200), "49 KB");
        assert_eq!(kb(3_400_000), "3.4 MB");
    }

    #[test]
    fn copy_private_makes_an_owner_only_file() {
        use std::os::unix::fs::PermissionsExt;
        let dir = std::env::temp_dir().join(format!("ellie-cli-test-{}", std::process::id()));
        fs::create_dir_all(&dir).unwrap();
        let from = dir.join("in.tar.gz");
        fs::write(&from, b"data").unwrap();
        let to = dir.join("out.tar.gz");
        copy_private(&from, &to).unwrap();
        assert_eq!(fs::read(&to).unwrap(), b"data");
        assert_eq!(
            fs::metadata(&to).unwrap().permissions().mode() & 0o777,
            0o600
        );
        fs::remove_dir_all(&dir).unwrap();
    }
}
