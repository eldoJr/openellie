//! `openellie service`: run the brain (and SearXNG, if installed) as macOS LaunchAgents,
//! so they start at login and come back after a crash.
//!
//! What this touches, and nothing else:
//! - `~/Library/LaunchAgents/ai.openellie.brain.plist`, `ai.openellie.searxng.plist` and
//!   `ai.openellie.awake.plist` (keeps the Mac from sleeping while it is on power)
//! - log files in `~/.openellie/logs`
//!
//! Secrets are not put in the plist files. The brain reads its keys from the Keychain.

use std::fs;
use std::io::{Read, Seek, SeekFrom, Write};
use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::time::Duration;

const LAUNCHCTL: &str = "/bin/launchctl";
const DEFAULT_PREFIX: &str = "ai.openellie";
const SERVICE_PATH: &str = "/usr/bin:/bin:/usr/sbin:/sbin";
const ROTATE_BYTES: u64 = 10_000_000;
const SERVICES: [&str; 3] = ["brain", "searxng", "awake"];
/// Written by the brain when config.toml stops it from starting (see brain/main.py).
const ERROR_NOTE: &str = "brain-error.txt";

pub enum Action {
    Install {
        repo: Option<PathBuf>,
        keep_awake: bool,
    },
    Uninstall,
    Status,
    Restart,
    Logs {
        lines: usize,
        searxng: bool,
    },
}

/// One LaunchAgent definition.
#[derive(Debug, PartialEq)]
pub struct Agent {
    pub label: String,
    pub program: Vec<String>,
    pub working_dir: PathBuf,
    pub env: Vec<(String, String)>,
    pub log: PathBuf,
}

// ---------- plist ----------

fn xml_escape(text: &str) -> String {
    text.replace('&', "&amp;")
        .replace('<', "&lt;")
        .replace('>', "&gt;")
        .replace('"', "&quot;")
        .replace('\'', "&apos;")
}

fn string(text: &str) -> String {
    format!("<string>{}</string>", xml_escape(text))
}

pub fn plist(agent: &Agent) -> String {
    let args: String = agent
        .program
        .iter()
        .map(|a| format!("\n    {}", string(a)))
        .collect();
    let env: String = agent
        .env
        .iter()
        .map(|(k, v)| format!("\n    <key>{}</key>{}", xml_escape(k), string(v)))
        .collect();
    let log = agent.log.to_string_lossy();
    format!(
        r#"<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>{label}
  <key>ProgramArguments</key>
  <array>{args}
  </array>
  <key>WorkingDirectory</key>{wd}
  <key>EnvironmentVariables</key>
  <dict>{env}
  </dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key>
  <dict>
    <key>SuccessfulExit</key><false/>
  </dict>
  <key>ThrottleInterval</key><integer>30</integer>
  <key>Umask</key><integer>63</integer>
  <key>StandardOutPath</key>{log}
  <key>StandardErrorPath</key>{log}
</dict>
</plist>
"#,
        label = string(&agent.label),
        wd = string(&agent.working_dir.to_string_lossy()),
        log = string(&log),
    )
}

// ---------- locations ----------

fn label_prefix() -> Result<String, String> {
    // Overridable only so tests can use separate labels that never clash with the real ones.
    let prefix =
        std::env::var("OPENELLIE_SERVICE_PREFIX").unwrap_or_else(|_| DEFAULT_PREFIX.into());
    if prefix.is_empty()
        || !prefix
            .chars()
            .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '.' || c == '-')
    {
        return Err(format!("invalid service label prefix: {prefix:?}"));
    }
    Ok(prefix)
}

fn agents_dir() -> Result<PathBuf, String> {
    if let Ok(dir) = std::env::var("OPENELLIE_LAUNCH_AGENTS") {
        return Ok(PathBuf::from(dir));
    }
    let home = std::env::var("HOME").map_err(|_| "HOME is not set".to_string())?;
    Ok(PathBuf::from(home).join("Library/LaunchAgents"))
}

fn plist_path(label: &str) -> Result<PathBuf, String> {
    Ok(agents_dir()?.join(format!("{label}.plist")))
}

/// The repository folder: the one holding `brain/.venv/bin/openellie-brain`.
fn find_repo(explicit: Option<PathBuf>) -> Result<PathBuf, String> {
    let is_repo = |p: &Path| p.join("brain/.venv/bin/openellie-brain").is_file();
    if let Some(path) = explicit {
        let path = path
            .canonicalize()
            .map_err(|_| format!("no such folder: {}", path.display()))?;
        return if is_repo(&path) {
            Ok(path)
        } else {
            Err(format!(
                "{} has no brain/.venv. Set up the brain first (see README, Development).",
                path.display()
            ))
        };
    }
    let mut dir = std::env::current_dir().map_err(|e| format!("current folder: {e}"))?;
    loop {
        if is_repo(&dir) {
            return Ok(dir);
        }
        if !dir.pop() {
            return Err(
                "could not find the openellie folder. Run this inside it, or pass --repo <path>."
                    .into(),
            );
        }
    }
}

fn configured_port(state: &Path) -> u16 {
    let text = fs::read_to_string(state.join("config.toml")).unwrap_or_default();
    text.lines()
        .find_map(|l| {
            let (k, v) = l.split_once('=')?;
            (k.trim() == "port").then(|| v.trim().parse().ok())?
        })
        .unwrap_or(8787)
}

fn configured_search_url(state: &Path) -> Option<String> {
    let text = fs::read_to_string(state.join("config.toml")).ok()?;
    text.lines().find_map(|l| {
        let (k, v) = l.split_once('=')?;
        (k.trim() == "search_url").then(|| v.trim().trim_matches('"').to_string())
    })
}

// ---------- agent definitions ----------

pub fn brain_agent(prefix: &str, repo: &Path, state: &Path) -> Agent {
    let mut env = vec![
        ("PATH".to_string(), SERVICE_PATH.to_string()),
        // The brain writes and rotates this log itself, so it cannot grow without limit.
        (
            "OPENELLIE_LOG_FILE".to_string(),
            state.join("logs/brain.log").to_string_lossy().into(),
        ),
        // Tells the brain it runs under launchd: on a bad config.toml it stops once instead
        // of failing, so launchd does not restart it every 30 seconds.
        ("OPENELLIE_SERVICE".to_string(), "1".to_string()),
    ];
    if let Ok(home) = std::env::var("OPENELLIE_HOME") {
        env.push(("OPENELLIE_HOME".into(), home));
    }
    Agent {
        label: format!("{prefix}.brain"),
        program: vec![
            repo.join("brain/.venv/bin/openellie-brain")
                .to_string_lossy()
                .into(),
        ],
        working_dir: repo.join("brain"),
        env,
        // launchd's own capture: only start-up errors and crashes land here.
        log: state.join("logs/brain.stdout.log"),
    }
}

pub fn searxng_agent(prefix: &str, state: &Path) -> Option<Agent> {
    let dir = state.join("searxng");
    let python = dir.join("venv/bin/python");
    if !python.is_file() || !dir.join("settings.yml").is_file() {
        return None;
    }
    let src = dir.join("src");
    Some(Agent {
        label: format!("{prefix}.searxng"),
        program: vec![
            python.to_string_lossy().into(),
            "-m".into(),
            "searx.webapp".into(),
        ],
        working_dir: src.clone(),
        env: vec![
            ("PATH".into(), SERVICE_PATH.into()),
            (
                "SEARXNG_SETTINGS_PATH".into(),
                dir.join("settings.yml").to_string_lossy().into(),
            ),
            ("PYTHONPATH".into(), src.to_string_lossy().into()),
        ],
        log: state.join("logs/searxng.log"),
    })
}

/// `caffeinate -s` holds a "prevent system sleep" assertion for as long as it runs. macOS
/// honours it only on mains power, so on battery the Mac sleeps as usual. Closing the lid
/// still sleeps the Mac unless an external display is connected (clamshell mode).
pub fn awake_agent(prefix: &str, state: &Path) -> Agent {
    Agent {
        label: format!("{prefix}.awake"),
        program: vec!["/usr/bin/caffeinate".into(), "-s".into()],
        working_dir: PathBuf::from("/"),
        env: vec![("PATH".into(), SERVICE_PATH.into())],
        log: state.join("logs/awake.log"),
    }
}

/// Run `openellie-brain --check-config`. Err holds the reason, ready to show.
fn check_config(brain_program: &str, state: &Path) -> Result<(), String> {
    let out = Command::new(brain_program)
        .arg("--check-config")
        .output()
        .map_err(|e| format!("could not run {brain_program}: {e}"))?;
    if out.status.success() {
        return Ok(());
    }
    let reason = String::from_utf8_lossy(&out.stderr);
    let reason = reason.lines().last().unwrap_or("unknown problem").trim();
    Err(format!(
        "{reason}\nNothing was started or restarted. Fix {} and run this again.",
        state.join("config.toml").display()
    ))
}

/// The brain program recorded in an installed plist, if any.
fn installed_program(label: &str) -> Result<Option<String>, String> {
    let path = plist_path(label)?;
    if !path.exists() {
        return Ok(None);
    }
    let out = Command::new("/usr/bin/plutil")
        .args(["-extract", "ProgramArguments.0", "raw", "-o", "-"])
        .arg(&path)
        .output()
        .map_err(|e| format!("plutil: {e}"))?;
    Ok(out
        .status
        .success()
        .then(|| String::from_utf8_lossy(&out.stdout).trim().to_string()))
}

fn error_note(state: &Path) -> Option<String> {
    let text = fs::read_to_string(state.join(ERROR_NOTE)).ok()?;
    let line: String = text
        .trim()
        .chars()
        .filter(|c| !c.is_control())
        .take(300)
        .collect();
    (!line.is_empty()).then_some(line)
}

// ---------- launchctl ----------

fn domain() -> Result<String, String> {
    let out = Command::new("/usr/bin/id")
        .arg("-u")
        .output()
        .map_err(|e| format!("id -u: {e}"))?;
    let uid = String::from_utf8_lossy(&out.stdout).trim().to_string();
    if uid.is_empty() || !uid.chars().all(|c| c.is_ascii_digit()) {
        return Err("could not find your user id".into());
    }
    Ok(format!("gui/{uid}"))
}

fn launchctl(args: &[&str]) -> Result<(bool, String), String> {
    let out = Command::new(LAUNCHCTL)
        .args(args)
        .output()
        .map_err(|e| format!("launchctl: {e}"))?;
    let mut text = String::from_utf8_lossy(&out.stdout).to_string();
    text.push_str(&String::from_utf8_lossy(&out.stderr));
    Ok((out.status.success(), text))
}

#[derive(Debug, Default, PartialEq)]
pub struct Loaded {
    pub state: String,
    pub pid: Option<u32>,
    pub last_exit: Option<String>,
}

/// Read the few fields we need from `launchctl print` output.
pub fn parse_print(text: &str) -> Loaded {
    let mut info = Loaded::default();
    for line in text.lines() {
        let line = line.trim();
        if let Some(v) = line.strip_prefix("state = ") {
            if info.state.is_empty() {
                info.state = v.to_string();
            }
        } else if let Some(v) = line.strip_prefix("pid = ") {
            info.pid = info.pid.or(v.parse().ok());
        } else if let Some(v) = line.strip_prefix("last exit code = ") {
            info.last_exit = info.last_exit.clone().or(Some(v.to_string()));
        }
    }
    info
}

fn loaded(domain: &str, label: &str) -> Result<Option<Loaded>, String> {
    let (ok, text) = launchctl(&["print", &format!("{domain}/{label}")])?;
    Ok(ok.then(|| parse_print(&text)))
}

fn stop(domain: &str, label: &str) -> Result<bool, String> {
    if loaded(domain, label)?.is_none() {
        return Ok(false);
    }
    let (ok, text) = launchctl(&["bootout", &format!("{domain}/{label}")])?;
    if !ok {
        return Err(format!("could not stop {label}: {}", text.trim()));
    }
    for _ in 0..50 {
        if loaded(domain, label)?.is_none() {
            break;
        }
        std::thread::sleep(Duration::from_millis(100));
    }
    Ok(true)
}

// ---------- files ----------

fn write_private_log(path: &Path) -> Result<(), String> {
    let dir = path.parent().ok_or("bad log path")?;
    fs::create_dir_all(dir).map_err(|e| format!("cannot create {}: {e}", dir.display()))?;
    fs::set_permissions(dir, fs::Permissions::from_mode(0o700)).map_err(|e| e.to_string())?;
    if let Ok(meta) = fs::metadata(path)
        && meta.len() > ROTATE_BYTES
    {
        let _ = fs::rename(path, path.with_extension("log.1"));
    }
    let file = fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(path)
        .map_err(|e| format!("cannot open {}: {e}", path.display()))?;
    file.set_permissions(fs::Permissions::from_mode(0o600))
        .map_err(|e| e.to_string())
}

fn write_plist(path: &Path, content: &str) -> Result<(), String> {
    let dir = path.parent().ok_or("bad plist path")?;
    fs::create_dir_all(dir).map_err(|e| format!("cannot create {}: {e}", dir.display()))?;
    let tmp = path.with_extension("plist.tmp");
    {
        let mut f =
            fs::File::create(&tmp).map_err(|e| format!("cannot write {}: {e}", tmp.display()))?;
        f.write_all(content.as_bytes()).map_err(|e| e.to_string())?;
    }
    // launchd refuses agent files that others can write.
    fs::set_permissions(&tmp, fs::Permissions::from_mode(0o644)).map_err(|e| e.to_string())?;
    let lint = Command::new("/usr/bin/plutil")
        .arg("-lint")
        .arg(&tmp)
        .output();
    if let Ok(out) = lint
        && !out.status.success()
    {
        let _ = fs::remove_file(&tmp);
        return Err(format!(
            "generated plist is invalid: {}",
            String::from_utf8_lossy(&out.stdout).trim()
        ));
    }
    fs::rename(&tmp, path).map_err(|e| format!("cannot write {}: {e}", path.display()))
}

fn port_in_use(port: u16) -> bool {
    std::net::TcpListener::bind(("127.0.0.1", port)).is_err()
}

fn tail(path: &Path, lines: usize) -> Result<String, String> {
    let mut file = fs::File::open(path).map_err(|_| format!("no log yet at {}", path.display()))?;
    let len = file.metadata().map(|m| m.len()).unwrap_or(0);
    let start = len.saturating_sub(256 * 1024);
    file.seek(SeekFrom::Start(start))
        .map_err(|e| e.to_string())?;
    let mut buf = Vec::new();
    file.read_to_end(&mut buf).map_err(|e| e.to_string())?;
    let text = String::from_utf8_lossy(&buf);
    let all: Vec<&str> = text.lines().collect();
    let from = all.len().saturating_sub(lines);
    Ok(all[from..].join("\n"))
}

// ---------- actions ----------

pub fn run(action: Action) -> Result<(), String> {
    if !cfg!(target_os = "macos") {
        return Err("`openellie service` uses launchd and works on macOS only.".into());
    }
    let prefix = label_prefix()?;
    let state = super::ensure_state_dir()?;
    match action {
        Action::Install { repo, keep_awake } => install(&prefix, &state, repo, keep_awake),
        Action::Uninstall => uninstall(&prefix, &state),
        Action::Status => status(&prefix, &state),
        Action::Restart => restart(&prefix, &state),
        Action::Logs { lines, searxng } => {
            let name = if searxng { "searxng" } else { "brain" };
            println!("{}", tail(&state.join(format!("logs/{name}.log")), lines)?);
            Ok(())
        }
    }
}

fn install(
    prefix: &str,
    state: &Path,
    repo: Option<PathBuf>,
    keep_awake: bool,
) -> Result<(), String> {
    let repo = find_repo(repo)?;
    let domain = domain()?;
    let brain = brain_agent(prefix, &repo, state);
    // Before touching anything: a bad config.toml must not take down a working install.
    check_config(&brain.program[0], state)?;
    let mut agents = vec![brain];
    agents.extend(searxng_agent(prefix, state));
    if keep_awake {
        agents.push(awake_agent(prefix, state));
    } else {
        remove(&domain, &format!("{prefix}.awake"))?; // turn off an earlier keep-awake
    }

    // Replace any earlier install of ours first, so the port check below is meaningful.
    for agent in &agents {
        stop(&domain, &agent.label)?;
    }
    let port = configured_port(state);
    if port_in_use(port) {
        return Err(format!(
            "something is already using 127.0.0.1:{port}, most likely the brain running in a \
             terminal. Stop it (Ctrl+C) and run this again. Two brains would also fight over \
             the Telegram bot."
        ));
    }

    for agent in &agents {
        write_private_log(&agent.log)?;
        let path = plist_path(&agent.label)?;
        write_plist(&path, &plist(agent))?;
        let (ok, text) = launchctl(&["bootstrap", &domain, &path.to_string_lossy()])?;
        if !ok {
            return Err(format!("could not start {}: {}", agent.label, text.trim()));
        }
        println!("Installed and started {} ({})", agent.label, path.display());
    }
    if !agents.iter().any(|a| a.label.ends_with(".searxng")) {
        println!(
            "SearXNG is not installed, so web search is not set up. See: scripts/searxng.sh install"
        );
    } else if configured_search_url(state).is_none() {
        println!(
            "Tip: add search_url = \"http://127.0.0.1:8888\" to {} and run: openellie service restart",
            state.join("config.toml").display()
        );
    }
    println!("\nThey now start at login and restart if they crash.");
    if keep_awake {
        println!(
            "The Mac now stays awake while on power (not on battery, and not with the lid closed \
             unless an external display is connected). Turn this off with: \
             openellie service install --no-keep-awake"
        );
    }
    println!("Check:   openellie service status");
    println!("Logs:    openellie service logs");
    println!("Remove:  openellie service uninstall");
    Ok(())
}

/// Stop a service and delete its plist. True if there was anything to remove.
fn remove(domain: &str, label: &str) -> Result<bool, String> {
    let was_running = stop(domain, label)?;
    let path = plist_path(label)?;
    let existed = path.exists();
    if existed {
        fs::remove_file(&path).map_err(|e| format!("cannot remove {}: {e}", path.display()))?;
    }
    Ok(was_running || existed)
}

fn uninstall(prefix: &str, state: &Path) -> Result<(), String> {
    let domain = domain()?;
    let mut removed = 0;
    for name in SERVICES {
        let label = format!("{prefix}.{name}");
        if remove(&domain, &label)? {
            println!("Removed {label}");
            removed += 1;
        }
    }
    if removed == 0 {
        println!("No openellie services were installed.");
    } else {
        println!("Logs are kept in {}.", state.join("logs").display());
    }
    Ok(())
}

fn status(prefix: &str, state: &Path) -> Result<(), String> {
    let domain = domain()?;
    for name in SERVICES {
        let label = format!("{prefix}.{name}");
        let installed = plist_path(&label)?.exists();
        let line = match loaded(&domain, &label)? {
            Some(info) => {
                let pid = info.pid.map(|p| format!(", pid {p}")).unwrap_or_default();
                let exit = info
                    .last_exit
                    .filter(|e| e != "(never exited)")
                    .map(|e| format!(", last exit {e}"))
                    .unwrap_or_default();
                format!("{}{pid}{exit}", info.state)
            }
            None if installed => "installed but not loaded. Try: openellie service install".into(),
            None => "not installed".into(),
        };
        let note = match name {
            "awake" if installed => "  (keeps the Mac awake while on power)",
            _ => "",
        };
        println!("{name:<8} {line}{note}");
    }
    if let Some(problem) = error_note(state) {
        println!(
            "\nThe brain stopped: {problem}\nFix {} and run: openellie service restart",
            state.join("config.toml").display()
        );
    }
    println!("logs     {}", state.join("logs").display());
    Ok(())
}

fn restart(prefix: &str, state: &Path) -> Result<(), String> {
    let domain = domain()?;
    if let Some(program) = installed_program(&format!("{prefix}.brain"))? {
        check_config(&program, state)?; // keep the running brain if the new config is broken
    }
    let mut any = false;
    for name in SERVICES {
        let label = format!("{prefix}.{name}");
        if loaded(&domain, &label)?.is_some() {
            let (ok, text) = launchctl(&["kickstart", "-k", &format!("{domain}/{label}")])?;
            if !ok {
                return Err(format!("could not restart {label}: {}", text.trim()));
            }
            println!("Restarted {label}");
            any = true;
        }
    }
    if !any {
        return Err(
            "no openellie services are running. Install them with: openellie service install"
                .into(),
        );
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn sample() -> Agent {
        Agent {
            label: "ai.openellie.brain".into(),
            program: vec!["/Users/me/my <repo> & co/brain/.venv/bin/openellie-brain".into()],
            working_dir: PathBuf::from("/Users/me/repo/brain"),
            env: vec![("PATH".into(), SERVICE_PATH.into())],
            log: PathBuf::from("/Users/me/.openellie/logs/brain.log"),
        }
    }

    #[test]
    fn plist_has_the_keys_launchd_needs_and_escapes_paths() {
        let text = plist(&sample());
        assert!(text.contains("<key>Label</key><string>ai.openellie.brain</string>"));
        assert!(text.contains("my &lt;repo&gt; &amp; co"));
        assert!(!text.contains("<repo>"));
        assert!(text.contains("<key>RunAtLoad</key><true/>"));
        assert!(text.contains("<key>SuccessfulExit</key><false/>"));
        assert!(text.contains("<key>ThrottleInterval</key><integer>30</integer>"));
        assert!(text.contains("<key>Umask</key><integer>63</integer>")); // 077: private files
        assert_eq!(
            text.matches("/Users/me/.openellie/logs/brain.log").count(),
            2
        );
        assert!(!text.to_lowercase().contains("nvapi") && !text.contains("TOKEN"));
    }

    #[test]
    fn generated_plist_passes_plutil() {
        let dir = std::env::temp_dir().join(format!("oe-plist-{}", std::process::id()));
        fs::create_dir_all(&dir).unwrap();
        let path = dir.join("x.plist");
        write_plist(&path, &plist(&sample())).unwrap();
        assert_eq!(
            fs::metadata(&path).unwrap().permissions().mode() & 0o777,
            0o644
        );
        fs::remove_dir_all(&dir).ok();
    }

    #[test]
    fn invalid_plist_is_rejected_and_not_left_behind() {
        let dir = std::env::temp_dir().join(format!("oe-plist-bad-{}", std::process::id()));
        fs::create_dir_all(&dir).unwrap();
        let path = dir.join("x.plist");
        assert!(write_plist(&path, "<plist><dict><key>broken").is_err());
        assert!(!path.exists() && !path.with_extension("plist.tmp").exists());
        fs::remove_dir_all(&dir).ok();
    }

    #[test]
    fn parses_launchctl_print() {
        let text = "gui/501/ai.openellie.brain = {\n\tactive count = 1\n\tstate = running\n\n\tprogram = /x\n\tpid = 4242\n\tlast exit code = (never exited)\n\tsubsystem = {\n\t\tstate = other\n\t}\n}";
        let info = parse_print(text);
        assert_eq!(info.state, "running");
        assert_eq!(info.pid, Some(4242));
        assert_eq!(info.last_exit.as_deref(), Some("(never exited)"));
        assert_eq!(parse_print(""), Loaded::default());
    }

    #[test]
    fn brain_agent_points_into_the_repo() {
        let agent = brain_agent("ai.openellie", Path::new("/r"), Path::new("/s"));
        assert_eq!(agent.label, "ai.openellie.brain");
        assert_eq!(
            agent.program,
            vec!["/r/brain/.venv/bin/openellie-brain".to_string()]
        );
        assert_eq!(agent.working_dir, PathBuf::from("/r/brain"));
        assert_eq!(agent.log, PathBuf::from("/s/logs/brain.stdout.log"));
        assert_eq!(agent.env[0], ("PATH".to_string(), SERVICE_PATH.to_string()));
        assert!(agent.env.contains(&(
            "OPENELLIE_LOG_FILE".to_string(),
            "/s/logs/brain.log".to_string()
        )));
    }

    #[test]
    fn searxng_agent_only_when_installed() {
        let dir = std::env::temp_dir().join(format!("oe-sx-{}", std::process::id()));
        assert!(searxng_agent("p", &dir).is_none());
        fs::create_dir_all(dir.join("searxng/venv/bin")).unwrap();
        fs::write(dir.join("searxng/venv/bin/python"), "").unwrap();
        assert!(searxng_agent("p", &dir).is_none()); // no settings yet
        fs::write(dir.join("searxng/settings.yml"), "").unwrap();
        let agent = searxng_agent("p", &dir).unwrap();
        assert_eq!(agent.label, "p.searxng");
        assert_eq!(
            agent.program[1..],
            ["-m".to_string(), "searx.webapp".to_string()]
        );
        assert!(agent.env.iter().any(|(k, _)| k == "SEARXNG_SETTINGS_PATH"));
        fs::remove_dir_all(&dir).ok();
    }

    #[test]
    fn reads_port_and_search_url_from_config() {
        let dir = std::env::temp_dir().join(format!("oe-cfg-{}", std::process::id()));
        fs::create_dir_all(&dir).unwrap();
        assert_eq!(configured_port(&dir), 8787);
        assert_eq!(configured_search_url(&dir), None);
        fs::write(
            dir.join("config.toml"),
            "port = 8799\nsearch_url = \"http://127.0.0.1:8888\"\n",
        )
        .unwrap();
        assert_eq!(configured_port(&dir), 8799);
        assert_eq!(
            configured_search_url(&dir).as_deref(),
            Some("http://127.0.0.1:8888")
        );
        fs::remove_dir_all(&dir).ok();
    }

    #[test]
    fn detects_a_busy_port() {
        let listener = std::net::TcpListener::bind(("127.0.0.1", 0)).unwrap();
        let port = listener.local_addr().unwrap().port();
        assert!(port_in_use(port));
        drop(listener);
        assert!(!port_in_use(port));
    }

    #[test]
    fn tail_returns_the_last_lines() {
        let dir = std::env::temp_dir().join(format!("oe-tail-{}", std::process::id()));
        fs::create_dir_all(&dir).unwrap();
        let path = dir.join("x.log");
        fs::write(
            &path,
            (1..=100).map(|i| format!("line {i}\n")).collect::<String>(),
        )
        .unwrap();
        assert_eq!(tail(&path, 2).unwrap(), "line 99\nline 100");
        assert!(tail(&dir.join("missing.log"), 5).is_err());
        fs::remove_dir_all(&dir).ok();
    }

    #[test]
    fn log_files_are_private_and_large_ones_are_rotated() {
        let dir = std::env::temp_dir().join(format!("oe-log-{}", std::process::id()));
        let path = dir.join("logs/brain.log");
        write_private_log(&path).unwrap();
        assert_eq!(
            fs::metadata(&path).unwrap().permissions().mode() & 0o777,
            0o600
        );
        assert_eq!(
            fs::metadata(path.parent().unwrap())
                .unwrap()
                .permissions()
                .mode()
                & 0o777,
            0o700
        );
        fs::write(&path, vec![b'x'; (ROTATE_BYTES + 1) as usize]).unwrap();
        write_private_log(&path).unwrap();
        assert!(path.with_extension("log.1").exists());
        assert_eq!(fs::metadata(&path).unwrap().len(), 0);
        fs::remove_dir_all(&dir).ok();
    }

    #[test]
    fn keep_awake_agent_runs_caffeinate_on_power_only() {
        let agent = awake_agent("ai.openellie", Path::new("/s"));
        assert_eq!(agent.label, "ai.openellie.awake");
        assert_eq!(
            agent.program,
            vec!["/usr/bin/caffeinate".to_string(), "-s".to_string()]
        );
        let text = plist(&agent);
        assert!(text.contains("<string>/usr/bin/caffeinate</string>"));
        assert!(text.contains("<string>-s</string>"));
        let dir = std::env::temp_dir().join(format!("oe-awake-{}", std::process::id()));
        fs::create_dir_all(&dir).unwrap();
        write_plist(&dir.join("a.plist"), &text).unwrap(); // passes plutil -lint
        fs::remove_dir_all(&dir).ok();
    }

    #[test]
    fn the_brain_is_told_it_runs_as_a_service() {
        let agent = brain_agent("p", Path::new("/r"), Path::new("/s"));
        assert!(
            agent
                .env
                .contains(&("OPENELLIE_SERVICE".to_string(), "1".to_string()))
        );
    }

    fn fake_brain(dir: &Path, exit: i32, stderr: &str) -> String {
        let path = dir.join(format!("brain-{exit}"));
        fs::write(
            &path,
            format!("#!/bin/sh\n[ \"$1\" = --check-config ] || exit 9\necho '{stderr}' >&2\nexit {exit}\n"),
        )
        .unwrap();
        fs::set_permissions(&path, fs::Permissions::from_mode(0o755)).unwrap();
        path.to_string_lossy().into()
    }

    #[test]
    fn config_check_passes_and_fails_with_the_reason() {
        let dir = std::env::temp_dir().join(format!("oe-check-{}", std::process::id()));
        fs::create_dir_all(&dir).unwrap();
        assert!(check_config(&fake_brain(&dir, 0, ""), &dir).is_ok());
        let err = check_config(
            &fake_brain(&dir, 2, "config error: Unknown config keys: ['portt']"),
            &dir,
        )
        .unwrap_err();
        assert!(err.starts_with("config error: Unknown config keys"));
        assert!(err.contains("Nothing was started or restarted"));
        assert!(check_config(&dir.join("missing").to_string_lossy(), &dir).is_err());
        fs::remove_dir_all(&dir).ok();
    }

    #[test]
    fn error_note_is_read_safely() {
        let dir = std::env::temp_dir().join(format!("oe-note-{}", std::process::id()));
        fs::create_dir_all(&dir).unwrap();
        assert_eq!(error_note(&dir), None);
        fs::write(dir.join(ERROR_NOTE), "config error: bad\x1b[31m value\n").unwrap();
        assert_eq!(
            error_note(&dir).as_deref(),
            Some("config error: bad[31m value")
        );
        fs::write(dir.join(ERROR_NOTE), "   \n").unwrap();
        assert_eq!(error_note(&dir), None);
        fs::remove_dir_all(&dir).ok();
    }
}
