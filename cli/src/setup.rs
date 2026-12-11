//! The later steps of `openellie onboard`: web search, background service, phone.
//! Each step explains what it found and asks before changing anything.

use std::fs;
use std::io::Write;
use std::os::unix::fs::OpenOptionsExt;
use std::path::Path;
use std::process::Command;
use std::time::Duration;

use super::maintenance::yes;
use super::{http, service};

const TAILSCALE_PATHS: [&str; 3] = [
    "/Applications/Tailscale.app/Contents/MacOS/Tailscale",
    "/opt/homebrew/bin/tailscale",
    "/usr/local/bin/tailscale",
];

/// The value of a top-level `key = "value"` line in config.toml, if any.
pub fn config_value(config: &str, key: &str) -> Option<String> {
    config.lines().find_map(|line| {
        let (k, v) = line.split_once('=')?;
        if k.trim() != key {
            return None;
        }
        let v = v.trim();
        v.strip_prefix('"')?.strip_suffix('"').map(str::to_string)
    })
}

/// Add `key = "value"` to config.toml (created owner-only if missing). Never overwrites.
pub fn add_config_line(state: &Path, comment: &str, key: &str, value: &str) -> Result<(), String> {
    let path = state.join("config.toml");
    let current = fs::read_to_string(&path).unwrap_or_default();
    if config_value(&current, key).is_some() {
        return Ok(());
    }
    if value.contains(['"', '\\', '\n']) {
        return Err(format!("refusing an odd value for {key}"));
    }
    let mut file = fs::OpenOptions::new()
        .append(true)
        .create(true)
        .mode(0o600)
        .open(&path)
        .map_err(|e| format!("{}: {e}", path.display()))?;
    let lead = if current.is_empty() || current.ends_with('\n') {
        ""
    } else {
        "\n"
    };
    writeln!(file, "{lead}# {comment}\n{key} = \"{value}\"")
        .map_err(|e| format!("{}: {e}", path.display()))?;
    println!("  Added {key} to {}", path.display());
    Ok(())
}

fn reachable(url: &str) -> bool {
    http(Duration::from_secs(3))
        .ok()
        .and_then(|c| c.get(url).send().ok())
        .is_some_and(|r| r.status().is_success())
}

// ---------- web search ----------

pub fn search_step(state: &Path) {
    let config = fs::read_to_string(state.join("config.toml")).unwrap_or_default();
    let installed = state.join("searxng").is_dir();
    match config_value(&config, "search_url") {
        Some(url) if reachable(&format!("{url}/healthz")) => {
            println!("  Web search is set up and SearXNG answers at {url}.");
        }
        Some(url) => {
            println!("  search_url is {url}, but SearXNG does not answer there.");
            println!(
                "  Start it with: scripts/searxng.sh start (or install the service, next step)."
            );
        }
        None if installed => {
            println!("  SearXNG is installed but the brain does not use it yet.");
            if yes("  Turn on web search (adds search_url to config.toml)?").unwrap_or(false)
                && let Err(e) = add_config_line(
                    state,
                    "SearXNG on this Mac, for the web_search tool.",
                    "search_url",
                    "http://127.0.0.1:8888",
                )
            {
                println!("  {e}");
            }
        }
        None => {
            println!(
                "  Web search needs SearXNG, an open-source search engine that runs on this Mac."
            );
            println!("  Install it once from the repository folder: scripts/searxng.sh install");
            println!("  Then run onboard again, or add search_url = \"http://127.0.0.1:8888\".");
        }
    }
}

// ---------- background service ----------

pub fn service_step() {
    let home = std::env::var("HOME").unwrap_or_default();
    let plist = Path::new(&home).join("Library/LaunchAgents/ai.openellie.brain.plist");
    if plist.exists() {
        println!("  The background service is installed. Check it with: openellie service status");
        return;
    }
    println!("  The service starts the brain (and SearXNG) at login, restarts it if it stops,");
    println!("  and keeps the Mac awake while it is on power, so the phone can reach it.");
    if !yes("  Install it now?").unwrap_or(false) {
        println!("  Later: openellie service install (inside the repository folder)");
        return;
    }
    if let Err(e) = service::run(service::Action::Install {
        repo: None,
        keep_awake: true,
    }) {
        println!("  {e}");
        println!("  Run it from the repository folder: openellie service install");
    }
}

// ---------- phone ----------

fn tailscale() -> Option<&'static str> {
    TAILSCALE_PATHS.into_iter().find(|p| Path::new(p).is_file())
}

fn run_json(program: &str, args: &[&str]) -> Option<serde_json::Value> {
    let out = Command::new(program).args(args).output().ok()?;
    serde_json::from_slice(&out.stdout).ok()
}

/// What `tailscale status --json` says about this Mac: (signed in, DNS name).
pub fn tailscale_self(status: &serde_json::Value) -> (bool, Option<String>) {
    let running = status["BackendState"].as_str() == Some("Running");
    let name = status["Self"]["DNSName"]
        .as_str()
        .map(|n| n.trim_end_matches('.').to_string())
        .filter(|n| !n.is_empty());
    (running, name)
}

/// Whether `tailscale serve status --json` forwards something to the brain's port.
pub fn serves_port(serve: &serde_json::Value, port: u16) -> bool {
    let target = format!("127.0.0.1:{port}");
    let local = format!("localhost:{port}");
    serve.to_string().contains(&target) || serve.to_string().contains(&local)
}

pub fn phone_step(state: &Path, port: u16) {
    let Some(ts) = tailscale() else {
        println!("  The iPhone app reaches this Mac through Tailscale (free for personal use).");
        println!("  Install it on the Mac and the phone, sign in to the same account, then run");
        println!(
            "  onboard again. Details: ios/README.md. Turn off Cloudflare WARP while using it."
        );
        return;
    };
    let status = run_json(ts, &["status", "--json"]).unwrap_or_default();
    let (running, name) = tailscale_self(&status);
    let (true, Some(name)) = (running, name) else {
        println!(
            "  Tailscale is installed but not signed in. Open it and sign in, then run onboard again."
        );
        return;
    };
    let serve = run_json(ts, &["serve", "status", "--json"]).unwrap_or_default();
    if !serves_port(&serve, port) {
        println!("  Tailscale is on ({name}). To let the phone in, run:");
        println!("    tailscale serve --bg {port}");
        println!(
            "  (the first time it prints a link to enable HTTPS for your tailnet), then onboard again."
        );
        return;
    }
    let url = format!("https://{name}");
    let config = fs::read_to_string(state.join("config.toml")).unwrap_or_default();
    match config_value(&config, "public_url") {
        Some(current) if current == url => {
            println!("  The phone address is set: {url}");
        }
        Some(current) => {
            println!("  public_url is {current}, but Tailscale serves this Mac as {url}.");
            println!("  Edit config.toml if the phone should use {url}.");
        }
        None => {
            println!("  Tailscale serves this Mac at {url} (your tailnet only).");
            if yes("  Use it as the phone address (adds public_url to config.toml)?")
                .unwrap_or(false)
            {
                if let Err(e) = add_config_line(
                    state,
                    "The HTTPS address of this Mac on your tailnet, for the iPhone app.",
                    "public_url",
                    &url,
                ) {
                    println!("  {e}");
                }
                println!("  Restart the brain to use it: openellie service restart");
            }
        }
    }
    println!("  Then pair the phone: openellie pair");
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reads_simple_config_values() {
        let config = "# c\nsearch_url = \"http://127.0.0.1:8888\"\nport=8787\npublic_url=\"https://m.ts.net\"\n";
        assert_eq!(
            config_value(config, "search_url").as_deref(),
            Some("http://127.0.0.1:8888")
        );
        assert_eq!(
            config_value(config, "public_url").as_deref(),
            Some("https://m.ts.net")
        );
        assert_eq!(config_value(config, "port"), None); // not a string
        assert_eq!(config_value(config, "missing"), None);
    }

    #[test]
    fn adds_a_line_once_and_keeps_the_file_private() {
        use std::os::unix::fs::PermissionsExt;
        let dir = std::env::temp_dir().join(format!("ellie-setup-test-{}", std::process::id()));
        fs::create_dir_all(&dir).unwrap();
        fs::write(dir.join("config.toml"), "port = 8787").unwrap();
        add_config_line(&dir, "note", "public_url", "https://m.ts.net").unwrap();
        add_config_line(&dir, "note", "public_url", "https://other.ts.net").unwrap();
        let text = fs::read_to_string(dir.join("config.toml")).unwrap();
        assert_eq!(
            text,
            "port = 8787\n# note\npublic_url = \"https://m.ts.net\"\n"
        );
        assert!(add_config_line(&dir, "n", "x", "bad\"value").is_err());
        let fresh = dir.join("fresh");
        fs::create_dir_all(&fresh).unwrap();
        add_config_line(&fresh, "n", "search_url", "http://127.0.0.1:8888").unwrap();
        let mode = fs::metadata(fresh.join("config.toml"))
            .unwrap()
            .permissions()
            .mode();
        assert_eq!(mode & 0o777, 0o600);
        fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn reads_tailscale_status_and_serve_config() {
        let status = serde_json::json!({"BackendState": "Running", "Self": {"DNSName": "mac.tail1.ts.net."}});
        assert_eq!(
            tailscale_self(&status),
            (true, Some("mac.tail1.ts.net".into()))
        );
        let off = serde_json::json!({"BackendState": "NeedsLogin", "Self": {"DNSName": ""}});
        assert_eq!(tailscale_self(&off), (false, None));
        let serve = serde_json::json!({"Web": {"mac.tail1.ts.net:443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:8787"}}}}});
        assert!(serves_port(&serve, 8787));
        assert!(!serves_port(&serve, 9999));
    }
}
