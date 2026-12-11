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

mod maintenance;
mod service;
mod setup;

const KEYCHAIN_SERVICE: &str = "openellie";
const NVIDIA_ACCOUNT: &str = "nvidia_api_key";
const TELEGRAM_ACCOUNT: &str = "telegram_bot_token";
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
    /// Connect a Telegram bot: verify its token and store it in the Keychain
    Telegram,
    /// Approve a Telegram user ID. With no ID, list people who messaged the bot
    Allow {
        /// Telegram user ID to approve
        user_id: Option<i64>,
    },
    /// Remove a Telegram user ID
    Deny {
        /// Telegram user ID to remove
        user_id: i64,
    },
    /// List approved Telegram user IDs
    Allowed,
    /// Show recent events from the audit log (no message text is ever stored)
    Audit {
        /// How many events to show
        #[arg(short, long, default_value_t = 30)]
        limit: u32,
    },
    /// Check your setup for common security and configuration problems
    Doctor,
    /// Pair a phone: show a one-time QR code for the Ellie app to scan
    Pair {
        /// The brain's HTTPS address for the phone (default: public_url in config.toml)
        #[arg(long)]
        url: Option<String>,
        /// Swap the QR colours, if your terminal has a dark background and the phone
        /// cannot read the code
        #[arg(long)]
        invert: bool,
    },
    /// Make a backup now, or list backups with --list
    Backup {
        /// List existing backups instead of making one
        #[arg(long)]
        list: bool,
    },
    /// Replace Ellie's data with a backup (current data is moved aside, not deleted)
    Restore {
        /// The backup file (.tar.gz)
        file: PathBuf,
        /// Do not ask for confirmation
        #[arg(long)]
        yes: bool,
    },
    /// Delete all of Ellie's data, keys and background services from this Mac
    Wipe {
        /// Keep the NVIDIA key and Telegram token in the Keychain
        #[arg(long)]
        keep_keys: bool,
    },
    /// List paired phones, or remove one
    Devices {
        #[command(subcommand)]
        action: Option<DevicesCommand>,
    },
    /// Run the brain (and SearXNG) in the background, starting at login
    Service {
        #[command(subcommand)]
        action: ServiceCommand,
    },
}

#[derive(Subcommand)]
enum DevicesCommand {
    /// Remove a paired phone. Its token stops working at once
    Remove {
        /// Device ID, from `openellie devices`
        id: String,
    },
}

#[derive(Subcommand)]
enum ServiceCommand {
    /// Install and start the background services (replaces an earlier install)
    Install {
        /// The openellie folder (default: the one you are in)
        #[arg(long)]
        repo: Option<PathBuf>,
        /// Do not keep the Mac awake while it is on power
        #[arg(long)]
        no_keep_awake: bool,
    },
    /// Stop and remove the background services
    Uninstall,
    /// Show whether the services are running
    Status,
    /// Restart the running services, for example after changing config.toml
    Restart,
    /// Show the end of a service log
    Logs {
        /// Number of lines
        #[arg(short = 'n', long, default_value_t = 50)]
        lines: usize,
        /// Show the SearXNG log instead of the brain log
        #[arg(long)]
        searxng: bool,
    },
}

/// The brain's port from config.toml, or the default.
fn configured_brain_port(state: &std::path::Path) -> u16 {
    fs::read_to_string(state.join("config.toml"))
        .ok()
        .and_then(|text| {
            text.lines().find_map(|line| {
                let (k, v) = line.split_once('=')?;
                (k.trim() == "port").then(|| v.trim().parse().ok())?
            })
        })
        .unwrap_or(8787)
}

fn main() -> ExitCode {
    // Rust ignores SIGPIPE, so `openellie service status | head` used to panic with
    // "Broken pipe" once `head` closed the pipe. The default action ends the program
    // quietly instead, like other command-line tools.
    // SAFETY: called once at start-up, before any threads exist.
    unsafe {
        libc::signal(libc::SIGPIPE, libc::SIG_DFL);
    }
    let cli = Cli::parse();
    let result = match cli.command {
        Command::Onboard => onboard(),
        Command::Status => status(),
        Command::Chat { message } => chat(&message.join(" ")),
        Command::Telegram => telegram_setup(false),
        Command::Allow { user_id } => allow(user_id),
        Command::Deny { user_id } => deny(user_id),
        Command::Allowed => allowed(),
        Command::Audit { limit } => audit(limit),
        Command::Doctor => doctor(),
        Command::Pair { url, invert } => pair(url, invert),
        Command::Backup { list } => maintenance::backup(list),
        Command::Restore { file, yes } => maintenance::restore(&file, yes),
        Command::Wipe { keep_keys } => maintenance::wipe(keep_keys),
        Command::Devices { action } => match action {
            None => devices(),
            Some(DevicesCommand::Remove { id }) => remove_device(&id),
        },
        Command::Service { action } => service::run(match action {
            ServiceCommand::Install {
                repo,
                no_keep_awake,
            } => service::Action::Install {
                repo,
                keep_awake: !no_keep_awake,
            },
            ServiceCommand::Uninstall => service::Action::Uninstall,
            ServiceCommand::Status => service::Action::Status,
            ServiceCommand::Restart => service::Action::Restart,
            ServiceCommand::Logs { lines, searxng } => service::Action::Logs { lines, searxng },
        }),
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

/// Client for the local brain only. It never uses a proxy: the request carries the local API
/// token, and a proxy from HTTP_PROXY or ALL_PROXY would receive it in cleartext.
fn brain_http(timeout: Duration) -> Result<reqwest::blocking::Client, String> {
    reqwest::blocking::Client::builder()
        .timeout(timeout)
        .no_proxy()
        .build()
        .map_err(|e| format!("http client: {e}"))
}

fn keychain_entry(account: &str) -> Result<keyring_core::Entry, String> {
    // Idempotent for our purposes: set the store once per process.
    let store = apple_native_keyring_store::keychain::Store::new()
        .map_err(|e| format!("keychain unavailable: {e}"))?;
    keyring_core::set_default_store(store);
    keyring_core::Entry::new(KEYCHAIN_SERVICE, account).map_err(|e| format!("keychain entry: {e}"))
}

// ---------- onboard ----------

fn onboard() -> Result<(), String> {
    println!("🦞 openellie setup\n");
    println!("Step 1/5: NVIDIA API key");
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
    keychain_entry(NVIDIA_ACCOUNT)?
        .set_password(&key)
        .map_err(|e| format!("could not save to Keychain: {e}"))?;
    println!("\nSaved the key to your macOS Keychain (service '{KEYCHAIN_SERVICE}').");
    println!("State directory: {} (owner-only)", dir.display());

    println!("\nStep 2/5: Telegram (optional)");
    telegram_setup(true)?;

    println!("\nStep 3/5: web search (optional)");
    setup::search_step(&dir);

    println!("\nStep 4/5: run in the background");
    setup::service_step();

    println!("\nStep 5/5: iPhone app (optional)");
    setup::phone_step(&dir, configured_brain_port(&dir));

    println!("\nDone. Try: openellie status, then openellie chat \"hello!\"");
    println!("Without the service, start the brain by hand: cd brain && .venv/bin/openellie-brain");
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

// ---------- telegram ----------

/// Bot tokens look like 123456789:AAH... (digits, a colon, then 30+ URL-safe characters).
fn looks_like_bot_token(token: &str) -> bool {
    match token.split_once(':') {
        Some((id, secret)) => {
            !id.is_empty()
                && id.chars().all(|c| c.is_ascii_digit())
                && secret.len() >= 30
                && secret
                    .chars()
                    .all(|c| c.is_ascii_alphanumeric() || c == '-' || c == '_')
        }
        None => false,
    }
}

fn telegram_setup(optional: bool) -> Result<(), String> {
    if !optional {
        println!("🦞 Telegram setup");
    }
    println!("1. In Telegram, open @BotFather and send /newbot.");
    println!("2. Pick a name and a username, then copy the token it gives you.\n");

    let token = match std::env::var("TELEGRAM_BOT_TOKEN") {
        Ok(t) if !t.trim().is_empty() => {
            println!("Using TELEGRAM_BOT_TOKEN from the environment.");
            t.trim().to_string()
        }
        _ => {
            let prompt = if optional {
                "Paste the bot token (input hidden), or press Enter to skip: "
            } else {
                "Paste the bot token (input hidden): "
            };
            rpassword::prompt_password(prompt)
                .map_err(|e| format!("could not read token: {e}"))?
                .trim()
                .to_string()
        }
    };
    if token.is_empty() && optional {
        println!("Skipped. Run `openellie telegram` any time to set it up.");
        return Ok(());
    }
    if !looks_like_bot_token(&token) {
        return Err("that does not look like a bot token (expected 123456789:AA...)".into());
    }

    println!("Checking the token with Telegram...");
    let username = verify_bot_token(&token)?;
    ensure_state_dir()?;
    keychain_entry(TELEGRAM_ACCOUNT)?
        .set_password(&token)
        .map_err(|e| format!("could not save to Keychain: {e}"))?;
    println!("Connected to @{username}. Token saved to your macOS Keychain.");

    println!("\nNext:");
    println!("  1. (Re)start the brain so it picks up the bot.");
    println!("  2. Send any message to @{username} in Telegram. It will not answer yet.");
    println!(
        "  3. Run `openellie allow` to see who messaged, then `openellie allow <id>` to approve yourself."
    );
    Ok(())
}

fn verify_bot_token(token: &str) -> Result<String, String> {
    // The token is part of the URL. Never print the URL or the raw reqwest error.
    let resp = http(Duration::from_secs(20))?
        .get(format!("https://api.telegram.org/bot{token}/getMe"))
        .send()
        .map_err(|e| format!("could not reach Telegram ({})", short_net_error(&e)))?;
    let status = resp.status().as_u16();
    let body: serde_json::Value = resp.json().unwrap_or_default();
    if status == 401 || status == 404 {
        return Err("Telegram rejected the token. Copy it again from @BotFather.".into());
    }
    if body["ok"] != true {
        return Err(format!("Telegram returned status {status}"));
    }
    Ok(body["result"]["username"]
        .as_str()
        .unwrap_or("your_bot")
        .to_string())
}

/// Authenticated request to the local brain. Returns the JSON body.
fn brain_request(
    method: reqwest::Method,
    path: &str,
    body: Option<serde_json::Value>,
) -> Result<serde_json::Value, String> {
    let url = brain_url()?;
    let token = fs::read_to_string(state_dir()?.join("api_token"))
        .map_err(|_| "no API token yet. Start the brain once to create it.".to_string())?;
    let mut req = brain_http(Duration::from_secs(10))?
        .request(method, format!("{url}{path}"))
        .bearer_auth(token.trim());
    if let Some(b) = body {
        req = req.json(&b);
    }
    let resp = req
        .send()
        .map_err(|_| format!("brain is not reachable at {url}"))?;
    if !resp.status().is_success() {
        return Err(format!("brain returned {}", resp.status()));
    }
    resp.json()
        .map_err(|_| "unexpected response from brain".to_string())
}

/// Names come from strangers on Telegram. Drop control characters before printing.
fn printable(text: &str) -> String {
    text.chars().filter(|c| !c.is_control()).take(64).collect()
}

fn allow(user_id: Option<i64>) -> Result<(), String> {
    match user_id {
        Some(id) => {
            if id <= 0 {
                return Err("user ID must be a positive number".into());
            }
            brain_request(
                reqwest::Method::POST,
                "/v1/telegram/allow",
                Some(serde_json::json!({ "user_id": id })),
            )?;
            println!("Approved Telegram user {id}. Send the bot a message to try it.");
        }
        None => {
            let body = brain_request(reqwest::Method::GET, "/v1/telegram/pending", None)?;
            let list = body["pending"].as_array().cloned().unwrap_or_default();
            if list.is_empty() {
                println!(
                    "Nobody is waiting. Send a message to your bot in Telegram first, then run this again."
                );
                return Ok(());
            }
            println!("People who messaged the bot (not yet approved):\n");
            for p in &list {
                println!(
                    "  {:<12} {} {}",
                    p["user_id"],
                    printable(p["first_name"].as_str().unwrap_or("")),
                    p["username"]
                        .as_str()
                        .filter(|u| !u.is_empty())
                        .map(|u| format!("(@{})", printable(u)))
                        .unwrap_or_default()
                );
            }
            println!("\nApprove only yourself: openellie allow <id>");
        }
    }
    Ok(())
}

fn deny(user_id: i64) -> Result<(), String> {
    let body = brain_request(
        reqwest::Method::DELETE,
        &format!("/v1/telegram/allow/{user_id}"),
        None,
    )?;
    if body["removed"] == true {
        println!("Removed Telegram user {user_id}.");
    } else {
        println!("User {user_id} was not on the list.");
    }
    Ok(())
}

fn allowed() -> Result<(), String> {
    let body = brain_request(reqwest::Method::GET, "/v1/telegram/allowed", None)?;
    let ids: Vec<String> = body["allowed"]
        .as_array()
        .map(|a| a.iter().map(|v| v.to_string()).collect())
        .unwrap_or_default();
    if ids.is_empty() {
        println!("No approved Telegram users.");
    } else {
        println!("Approved Telegram users: {}", ids.join(", "));
    }
    Ok(())
}

// ---------- paired phones ----------

/// Percent-encode a value for the pairing link (RFC 3986 unreserved characters pass).
fn url_encode(value: &str) -> String {
    value
        .bytes()
        .map(|b| match b {
            b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'-' | b'.' | b'_' | b'~' => {
                (b as char).to_string()
            }
            _ => format!("%{b:02X}"),
        })
        .collect()
}

/// The link inside the QR code. The app reads the brain address and the one-time code.
fn pairing_link(url: &str, code: &str) -> String {
    format!(
        "openellie://pair?url={}&code={}",
        url_encode(url),
        url_encode(code)
    )
}

fn check_phone_url(url: &str) -> Result<String, String> {
    let url = url.trim().trim_end_matches('/');
    let host = url.strip_prefix("https://").unwrap_or("");
    if host.is_empty() || host.contains('/') || host.contains('@') {
        return Err(format!(
            "{url} is not a plain https:// address. The phone needs HTTPS, for example \
             https://your-mac.tail1234.ts.net from `tailscale serve`."
        ));
    }
    Ok(url.to_string())
}

/// Drawn with block characters. Normally dark modules are the terminal's text colour,
/// which is right on a light background; `invert` suits a dark background.
fn render_qr(text: &str, invert: bool) -> Result<String, String> {
    use qrcode::render::unicode::Dense1x2;
    let code = qrcode::QrCode::new(text.as_bytes()).map_err(|e| format!("QR code: {e}"))?;
    let (dark, light) = if invert {
        (Dense1x2::Light, Dense1x2::Dark)
    } else {
        (Dense1x2::Dark, Dense1x2::Light)
    };
    Ok(code
        .render::<Dense1x2>()
        .dark_color(dark)
        .light_color(light)
        .quiet_zone(true)
        .build())
}

fn pair(url_flag: Option<String>, invert: bool) -> Result<(), String> {
    let before = device_ids()?;
    let start = brain_request(reqwest::Method::POST, "/v1/pair/start", None)?;
    let code = start["code"]
        .as_str()
        .ok_or("unexpected response from brain")?;
    let ttl = start["expires_in"].as_u64().unwrap_or(300);
    let url = match url_flag.or_else(|| start["url"].as_str().map(str::to_string)) {
        Some(u) => check_phone_url(&u)?,
        None => {
            return Err(
                "the phone needs the brain's HTTPS address. Set public_url in \
                 ~/.openellie/config.toml (for example the https://...ts.net address \
                 from `tailscale serve`), restart the brain, or pass --url."
                    .to_string(),
            );
        }
    };
    println!("{}", render_qr(&pairing_link(&url, code), invert)?);
    println!("Scan this with the Ellie app on your phone.");
    println!("Brain address: {url}");
    println!("Code (if you type it instead): {code}");
    println!(
        "The code works once and expires in {} minutes. Waiting for the phone...",
        ttl / 60
    );
    let deadline = std::time::Instant::now() + Duration::from_secs(ttl);
    while std::time::Instant::now() < deadline {
        std::thread::sleep(Duration::from_secs(2));
        let body = brain_request(reqwest::Method::GET, "/v1/devices", None)?;
        let added = body["devices"]
            .as_array()
            .into_iter()
            .flatten()
            .find(|d| !before.contains(&d["id"].as_str().unwrap_or("").to_string()));
        if let Some(d) = added {
            println!(
                "Paired: {} (device {}). Remove it any time with: openellie devices remove {}",
                printable(d["name"].as_str().unwrap_or("phone")),
                printable(d["id"].as_str().unwrap_or("?")),
                printable(d["id"].as_str().unwrap_or("?")),
            );
            return Ok(());
        }
    }
    Err("the code expired before a phone used it. Run openellie pair again.".to_string())
}

fn device_ids() -> Result<Vec<String>, String> {
    let body = brain_request(reqwest::Method::GET, "/v1/devices", None)?;
    Ok(body["devices"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(|d| d["id"].as_str().map(str::to_string))
        .collect())
}

fn devices() -> Result<(), String> {
    let body = brain_request(reqwest::Method::GET, "/v1/devices", None)?;
    let list = body["devices"].as_array().cloned().unwrap_or_default();
    if list.is_empty() {
        println!("No paired phones. Pair one with: openellie pair");
        return Ok(());
    }
    for d in list {
        println!(
            "{:<10} {:<24} paired {}  last seen {}",
            printable(d["id"].as_str().unwrap_or("?")),
            printable(d["name"].as_str().unwrap_or("?")),
            format_time(d["created"].as_f64().unwrap_or(0.0) as i64),
            format_time(d["last_seen"].as_f64().unwrap_or(0.0) as i64),
        );
    }
    Ok(())
}

fn remove_device(id: &str) -> Result<(), String> {
    if id.is_empty() || !id.chars().all(|c| c.is_ascii_hexdigit()) {
        return Err(format!("{} is not a device ID", printable(id)));
    }
    let body = brain_request(reqwest::Method::DELETE, &format!("/v1/devices/{id}"), None)?;
    if body["removed"].as_bool() == Some(true) {
        println!("Removed device {id}. Its token no longer works.");
    } else {
        println!("No device {id}.");
    }
    Ok(())
}

// ---------- audit ----------

fn audit(limit: u32) -> Result<(), String> {
    let body = brain_request(
        reqwest::Method::GET,
        &format!("/v1/audit?limit={}", limit.clamp(1, 200)),
        None,
    )?;
    let events = body["events"].as_array().cloned().unwrap_or_default();
    if events.is_empty() {
        println!("No events yet.");
        return Ok(());
    }
    for e in events.iter().rev() {
        let ts = e["ts"].as_f64().unwrap_or(0.0) as i64;
        let detail = e["detail"]
            .as_object()
            .map(|o| {
                o.iter()
                    .map(|(k, v)| format!("{k}={}", printable(&v.to_string().replace('"', ""))))
                    .collect::<Vec<_>>()
                    .join(" ")
            })
            .unwrap_or_default();
        println!(
            "{}  {:<20} {}",
            format_time(ts),
            printable(e["kind"].as_str().unwrap_or("?")),
            detail
        );
    }
    Ok(())
}

/// UTC timestamp as YYYY-MM-DD HH:MM:SS, without pulling in a date library.
fn format_time(secs: i64) -> String {
    let days = secs.div_euclid(86_400);
    let rem = secs.rem_euclid(86_400);
    // Civil-from-days (Howard Hinnant's algorithm).
    let z = days + 719_468;
    let era = z.div_euclid(146_097);
    let doe = z.rem_euclid(146_097);
    let yoe = (doe - doe / 1_460 + doe / 36_524 - doe / 146_096) / 365;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    let y = yoe + era * 400 + i64::from(m <= 2);
    format!(
        "{y:04}-{m:02}-{d:02} {:02}:{:02}:{:02}",
        rem / 3600,
        rem % 3600 / 60,
        rem % 60
    )
}

// ---------- doctor ----------

enum Check {
    Ok(String),
    Warn(String),
    Fail(String),
}

fn file_mode(path: &std::path::Path) -> Option<u32> {
    fs::metadata(path)
        .ok()
        .map(|m| m.permissions().mode() & 0o777)
}

fn check_private(path: &std::path::Path, want: u32, label: &str) -> Option<Check> {
    let mode = file_mode(path)?;
    Some(if mode & 0o077 == 0 {
        Check::Ok(format!("{label} is owner-only ({mode:o})"))
    } else {
        Check::Fail(format!(
            "{label} is readable by others ({mode:o}). Fix: chmod {want:o} {}",
            path.display()
        ))
    })
}

/// Read `host = "..."` from config.toml without a TOML dependency.
fn configured_host(dir: &std::path::Path) -> Option<String> {
    let text = fs::read_to_string(dir.join("config.toml")).ok()?;
    text.lines().find_map(|l| {
        let (k, v) = l.split_once('=')?;
        (k.trim() == "host").then(|| v.trim().trim_matches('"').to_string())
    })
}

fn doctor() -> Result<(), String> {
    let dir = state_dir()?;
    let mut checks: Vec<Check> = Vec::new();

    if dir.exists() {
        checks.extend(check_private(&dir, 0o700, "state directory"));
    } else {
        checks.push(Check::Warn(
            "state directory does not exist yet. Run: openellie onboard".into(),
        ));
    }
    for (file, label) in [
        ("api_token", "API token file"),
        ("telegram_allowlist.json", "Telegram allow-list"),
        ("audit.sqlite", "audit log"),
        ("memory.sqlite", "memory database"),
        ("persona.md", "persona file"),
        ("telegram_offset", "Telegram offset file"),
    ] {
        checks.extend(check_private(&dir.join(file), 0o600, label));
    }

    match configured_host(&dir) {
        Some(h) if !["127.0.0.1", "localhost", "::1"].contains(&h.as_str()) => {
            checks.push(Check::Fail(format!(
                "config.toml binds the brain to '{h}'. Use 127.0.0.1."
            )))
        }
        _ => checks.push(Check::Ok("brain is configured for loopback only".into())),
    }
    if std::env::var("OPENELLIE_ALLOW_PUBLIC_BIND").as_deref() == Ok("1") {
        checks.push(Check::Fail(
            "OPENELLIE_ALLOW_PUBLIC_BIND=1 is set. Unset it.".into(),
        ));
    }

    for (account, label, hint) in [
        (NVIDIA_ACCOUNT, "NVIDIA key", "openellie onboard"),
        (TELEGRAM_ACCOUNT, "Telegram bot token", "openellie telegram"),
    ] {
        let found = keychain_entry(account)
            .and_then(|e| e.get_password().map_err(|e| e.to_string()))
            .is_ok();
        checks.push(if found {
            Check::Ok(format!("{label} is stored in the Keychain"))
        } else if std::env::var(if account == NVIDIA_ACCOUNT {
            "NVIDIA_API_KEY"
        } else {
            "TELEGRAM_BOT_TOKEN"
        })
        .is_ok()
        {
            Check::Warn(format!(
                "{label} comes from an environment variable. Prefer the Keychain: {hint}"
            ))
        } else {
            Check::Warn(format!("{label} not found. Run: {hint}"))
        });
    }

    match brain_url().and_then(|u| {
        brain_http(Duration::from_secs(3))?
            .get(format!("{u}/health"))
            .send()
            .map_err(|_| "unreachable".to_string())?
            .json::<serde_json::Value>()
            .map_err(|_| "bad response".to_string())
    }) {
        Ok(h) => {
            checks.push(Check::Ok("brain is running".into()));
            if h["telegram_configured"] != true {
                checks.push(Check::Warn("brain is running without Telegram".into()));
            }
        }
        Err(_) => checks.push(Check::Warn(
            "brain is not running (start: cd brain && .venv/bin/openellie-brain)".into(),
        )),
    }
    if let Ok(body) = brain_request(reqwest::Method::GET, "/v1/telegram/allowed", None) {
        let n = body["allowed"].as_array().map_or(0, Vec::len);
        checks.push(if n == 0 {
            Check::Warn("no Telegram users approved yet".into())
        } else {
            Check::Ok(format!(
                "{n} Telegram user(s) approved. Review with: openellie allowed"
            ))
        });
    }

    let mut failed = 0;
    for c in &checks {
        match c {
            Check::Ok(m) => println!("  ok    {m}"),
            Check::Warn(m) => println!("  warn  {m}"),
            Check::Fail(m) => {
                failed += 1;
                println!("  FAIL  {m}")
            }
        }
    }
    if failed > 0 {
        Err(format!("{failed} problem(s) found"))
    } else {
        println!("\nNo blocking problems found.");
        Ok(())
    }
}

// ---------- status and chat ----------

fn status() -> Result<(), String> {
    let url = brain_url()?;
    let resp = brain_http(Duration::from_secs(3))?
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
    println!(
        "telegram: {}",
        if body["telegram_configured"] == true {
            "bot connected"
        } else {
            "off. Run: openellie telegram"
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

    let resp = brain_http(Duration::from_secs(120))?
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
mod pairing_tests {
    use super::*;

    #[test]
    fn the_pairing_link_encodes_both_values() {
        assert_eq!(
            pairing_link("https://mac.tail1.ts.net", "a_b-C~9"),
            "openellie://pair?url=https%3A%2F%2Fmac.tail1.ts.net&code=a_b-C~9"
        );
        assert_eq!(url_encode("a&b=c d"), "a%26b%3Dc%20d");
    }

    #[test]
    fn the_phone_address_must_be_plain_https() {
        assert_eq!(
            check_phone_url("https://mac.tail1.ts.net/").unwrap(),
            "https://mac.tail1.ts.net"
        );
        for bad in [
            "http://mac.ts.net",
            "https://",
            "https://mac.ts.net/x",
            "https://u@mac.ts.net",
        ] {
            assert!(check_phone_url(bad).is_err(), "{bad}");
        }
    }

    #[test]
    fn the_qr_code_renders_for_a_real_link() {
        let link = pairing_link("https://mac.tail1234.ts.net", &"x".repeat(24));
        let drawn = render_qr(&link, false).unwrap();
        assert!(drawn.lines().count() > 20);
        assert_ne!(drawn, render_qr(&link, true).unwrap());
    }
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
    fn bot_token_format() {
        assert!(looks_like_bot_token(
            "123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw"
        ));
        assert!(!looks_like_bot_token("nvapi-abcdefghijklmnop12345"));
        assert!(!looks_like_bot_token(
            "abc:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw"
        ));
        assert!(!looks_like_bot_token("123456789:short"));
        assert!(!looks_like_bot_token(":AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw"));
    }

    #[test]
    fn printable_strips_control_chars() {
        assert_eq!(printable("Sam\x1b[31m\x07"), "Sam[31m");
        assert_eq!(printable(&"x".repeat(200)).len(), 64);
    }

    #[test]
    fn time_formatting() {
        assert_eq!(format_time(0), "1970-01-01 00:00:00");
        assert_eq!(format_time(1_700_000_000), "2023-11-14 22:13:20");
        assert_eq!(format_time(1_798_000_000), "2026-12-23 04:26:40");
    }

    #[test]
    fn private_file_check() {
        let dir = std::env::temp_dir().join(format!("oe-doctor-{}", std::process::id()));
        fs::create_dir_all(&dir).unwrap();
        let f = dir.join("t");
        fs::write(&f, "x").unwrap();
        fs::set_permissions(&f, fs::Permissions::from_mode(0o644)).unwrap();
        assert!(matches!(
            check_private(&f, 0o600, "t"),
            Some(Check::Fail(_))
        ));
        fs::set_permissions(&f, fs::Permissions::from_mode(0o600)).unwrap();
        assert!(matches!(check_private(&f, 0o600, "t"), Some(Check::Ok(_))));
        assert!(check_private(&dir.join("missing"), 0o600, "m").is_none());
        fs::remove_dir_all(&dir).ok();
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
