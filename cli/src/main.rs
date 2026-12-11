//! openellie terminal app: guided setup and helper commands.
//!
//! Secrets rule: the NVIDIA key is read from a hidden prompt or the NVIDIA_API_KEY
//! environment variable, goes straight to the macOS Keychain, and is never printed.

use std::fs;
use std::io::{BufRead, BufReader, Write};
use std::os::unix::fs::PermissionsExt;
use std::path::PathBuf;
use std::process::ExitCode;
use std::time::Duration;

use clap::{Parser, Subcommand};

const KEYCHAIN_SERVICE: &str = "openellie";
const KEYCHAIN_ACCOUNT: &str = "nvidia_api_key";
const NIM_BASE_URL: &str = "https://integrate.api.nvidia.com/v1";
const DEFAULT_BRAIN_URL: &str = "http://127.0.0.1:8787";
const RECOMMENDED_MODELS: [(&str, &str); 2] = [
    ("nvidia/nemotron-3.5-lightning-30b-a3b", "fast chat"),
    (
        "nvidia/nemotron-3.5-super-vl-120b-a12b",
        "heavy reasoning, images",
    ),
];

#[derive(Parser)]
#[command(
    name = "openellie",
    version,
    about = "Your private lobster assistant 🦞"
)]
struct Cli {
    #[command(subcommand)]
    command: Command,
}

#[derive(Subcommand)]
enum Command {
    /// Guided setup: verify your NVIDIA API key and store it in the Keychain
    Onboard,
    /// Check that the brain service is running
    Status,
    /// Send one message to the brain and stream the reply
    Chat {
        /// The message to send
        message: Vec<String>,
    },
}

fn main() -> ExitCode {
    let cli = Cli::parse();
    let result = match cli.command {
        Command::Onboard => onboard(),
        Command::Status => status(),
        Command::Chat { message } => chat(&message.join(" ")),
    };
    match result {
        Ok(()) => ExitCode::SUCCESS,
        Err(msg) => {
            eprintln!("error: {msg}");
            ExitCode::FAILURE
        }
    }
}

// ---------- paths and small helpers ----------

fn state_dir() -> Result<PathBuf, String> {
    if let Ok(p) = std::env::var("OPENELLIE_HOME") {
        return Ok(PathBuf::from(p));
    }
    let home = std::env::var("HOME").map_err(|_| "HOME is not set".to_string())?;
    Ok(PathBuf::from(home).join(".openellie"))
}

fn ensure_state_dir() -> Result<PathBuf, String> {
    let dir = state_dir()?;
    fs::create_dir_all(&dir).map_err(|e| format!("cannot create {}: {e}", dir.display()))?;
    fs::set_permissions(&dir, fs::Permissions::from_mode(0o700))
        .map_err(|e| format!("cannot restrict {}: {e}", dir.display()))?;
    Ok(dir)
}

fn looks_like_nvidia_key(key: &str) -> bool {
    key.starts_with("nvapi-")
        && key.len() >= 20
        && key
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || c == '-' || c == '_')
}

/// The API token is sent to the brain, so only loopback addresses are allowed.
fn is_loopback_url(url: &str) -> bool {
    ["http://127.0.0.1:", "http://localhost:", "http://[::1]:"]
        .iter()
        .any(|p| url.starts_with(p))
}

fn brain_url() -> Result<String, String> {
    let url = std::env::var("OPENELLIE_URL").unwrap_or_else(|_| DEFAULT_BRAIN_URL.to_string());
    let url = url.trim_end_matches('/').to_string();
    if !is_loopback_url(&url) {
        return Err(format!("refusing non-loopback brain URL: {url}"));
    }
    Ok(url)
}

fn http(timeout: Duration) -> Result<reqwest::blocking::Client, String> {
    reqwest::blocking::Client::builder()
        .timeout(timeout)
        .build()
        .map_err(|e| format!("http client: {e}"))
}

fn keychain_entry() -> Result<keyring_core::Entry, String> {
    // Idempotent for our purposes: set the store once per process.
    let store = apple_native_keyring_store::keychain::Store::new()
        .map_err(|e| format!("keychain unavailable: {e}"))?;
    keyring_core::set_default_store(store);
    keyring_core::Entry::new(KEYCHAIN_SERVICE, KEYCHAIN_ACCOUNT)
        .map_err(|e| format!("keychain entry: {e}"))
}

// ---------- onboard ----------

fn onboard() -> Result<(), String> {
    println!("🦞 openellie setup\n");
    println!("Step 1/2: NVIDIA API key");
    println!("Create one at https://build.nvidia.com/settings/api-keys (starts with nvapi-).\n");

    let key = match std::env::var("NVIDIA_API_KEY") {
        Ok(k) if !k.trim().is_empty() => {
            println!("Using NVIDIA_API_KEY from the environment.");
            k.trim().to_string()
        }
        _ => rpassword::prompt_password("Paste your key (input hidden): ")
            .map_err(|e| format!("could not read key: {e}"))?
            .trim()
            .to_string(),
    };
    if !looks_like_nvidia_key(&key) {
        return Err("that does not look like an NVIDIA key (expected nvapi-...)".into());
    }

    println!("Checking the key with NVIDIA...");
    let models = verify_key(&key)?;
    println!(
        "Key accepted. {} models visible to your account.",
        models.len()
    );
    for (id, role) in RECOMMENDED_MODELS {
        let mark = if models.iter().any(|m| m == id) {
            "available"
        } else {
            "NOT listed"
        };
        println!("  {id:<42} {role:<26} {mark}");
    }

    let dir = ensure_state_dir()?;
    keychain_entry()?
        .set_password(&key)
        .map_err(|e| format!("could not save to Keychain: {e}"))?;
    println!("\nSaved the key to your macOS Keychain (service '{KEYCHAIN_SERVICE}').");
    println!("State directory: {} (owner-only)", dir.display());

    println!("\nStep 2/2: start the brain");
    println!("  cd brain && .venv/bin/openellie-brain");
    println!("Then, in another terminal:");
    println!("  openellie status");
    println!("  openellie chat \"hello!\"");
    println!("\nTelegram setup comes in the next milestone.");
    Ok(())
}

/// Check the key with NVIDIA, then list the models visible to it.
///
/// `GET /models` answers 200 for ANY key (checked against the live API), so it cannot
/// validate a key. A 1-token chat request is the cheapest authenticated call.
fn verify_key(key: &str) -> Result<Vec<String>, String> {
    let client = http(Duration::from_secs(30))?;
    let resp = client
        .post(format!("{NIM_BASE_URL}/chat/completions"))
        .bearer_auth(key)
        .json(&serde_json::json!({
            "model": RECOMMENDED_MODELS[0].0,
            "messages": [{ "role": "user", "content": "hi" }],
            "max_tokens": 1,
        }))
        .send()
        .map_err(|e| format!("could not reach NVIDIA ({})", short_net_error(&e)))?;
    match resp.status().as_u16() {
        200 => {}
        401 | 403 => return Err("NVIDIA rejected the key. Check it and try again.".into()),
        429 => println!("Key is valid, but NVIDIA says you are rate limited right now."),
        s => return Err(format!("NVIDIA returned status {s} while checking the key")),
    }

    let resp = client
        .get(format!("{NIM_BASE_URL}/models"))
        .bearer_auth(key)
        .send()
        .map_err(|e| format!("could not list models ({})", short_net_error(&e)))?;
    let body: serde_json::Value = resp
        .json()
        .map_err(|_| "unexpected response from NVIDIA".to_string())?;
    Ok(body["data"]
        .as_array()
        .map(|a| {
            a.iter()
                .filter_map(|m| m["id"].as_str().map(String::from))
                .collect()
        })
        .unwrap_or_default())
}

/// Error text for network failures. reqwest errors can embed the URL, never the key.
fn short_net_error(e: &reqwest::Error) -> &'static str {
    if e.is_timeout() {
        "timed out"
    } else if e.is_connect() {
        "connection failed"
    } else {
        "network error"
    }
}

// ---------- status and chat ----------

fn status() -> Result<(), String> {
    let url = brain_url()?;
    let resp = http(Duration::from_secs(3))?
        .get(format!("{url}/health"))
        .send()
        .map_err(|_| format!("brain is not reachable at {url}. Start it with: cd brain && .venv/bin/openellie-brain"))?;
    let body: serde_json::Value = resp.json().map_err(|_| "unexpected response".to_string())?;
    println!(
        "brain:  {}  (version {})",
        body["status"].as_str().unwrap_or("?"),
        body["version"].as_str().unwrap_or("?")
    );
    println!(
        "model:  {}",
        if body["model_configured"] == true {
            "configured"
        } else {
            "no API key. Run: openellie onboard"
        }
    );
    Ok(())
}

fn chat(message: &str) -> Result<(), String> {
    if message.trim().is_empty() {
        return Err("give me a message, e.g. openellie chat \"hello\"".into());
    }
    let url = brain_url()?;
    let token_path = state_dir()?.join("api_token");
    let token = fs::read_to_string(&token_path)
        .map_err(|_| "no API token yet. Start the brain once to create it.".to_string())?;

    let resp = http(Duration::from_secs(120))?
        .post(format!("{url}/v1/chat"))
        .bearer_auth(token.trim())
        .json(&serde_json::json!({ "message": message }))
        .send()
        .map_err(|_| format!("brain is not reachable at {url}"))?;
    if !resp.status().is_success() {
        let status = resp.status();
        let detail = resp.text().unwrap_or_default();
        return Err(format!("brain returned {status}: {detail}"));
    }

    let mut out = std::io::stdout();
    let mut is_error_event = false;
    for line in BufReader::new(resp).lines() {
        let line = line.map_err(|e| format!("stream interrupted: {e}"))?;
        if let Some(event) = line.strip_prefix("event:") {
            is_error_event = event.trim() == "error";
        } else if let Some(data) = line.strip_prefix("data:") {
            let data = data.trim();
            if data == "[DONE]" {
                break;
            }
            let v: serde_json::Value = serde_json::from_str(data).unwrap_or_default();
            if is_error_event {
                return Err(v["error"].as_str().unwrap_or("model error").to_string());
            }
            if let Some(d) = v["delta"].as_str() {
                write!(out, "{d}").ok();
                out.flush().ok();
            }
        }
    }
    println!();
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn key_format() {
        assert!(looks_like_nvidia_key("nvapi-abcdefghijklmnop12345"));
        assert!(!looks_like_nvidia_key("sk-abcdefghijklmnop12345"));
        assert!(!looks_like_nvidia_key("nvapi-short"));
        assert!(!looks_like_nvidia_key("nvapi-abc def ghijklmnopqrstu"));
    }

    #[test]
    fn only_loopback_urls() {
        assert!(is_loopback_url("http://127.0.0.1:8787"));
        assert!(is_loopback_url("http://localhost:8787"));
        assert!(!is_loopback_url("http://192.168.1.5:8787"));
        assert!(!is_loopback_url("http://127.0.0.1.evil.com:8787"));
        assert!(!is_loopback_url("https://example.com"));
    }
}
