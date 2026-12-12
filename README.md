<p align="center">
  <img src="assets/logo/logo-rounded.png" width="96" height="96" alt="Ellie logo">
</p>

<h1 align="center">Ellie</h1>

<p align="center">
  <strong>A private AI assistant that runs on your Mac and actually does things.</strong><br>
  Chat on Telegram, in your browser or on your iPhone. Ellie searches the web, works with files,<br>
  runs code in a sandbox and remembers what you told her. She asks before she acts.
</p>

<p align="center">
  <a href="https://github.com/eldoJr/openellie/actions/workflows/ci.yml"><img src="https://github.com/eldoJr/openellie/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="MIT license"></a>
  <img src="https://img.shields.io/badge/platform-macOS%20%C2%B7%20iOS%2018-lightgrey.svg" alt="macOS and iOS 18">
  <img src="https://img.shields.io/badge/models-NVIDIA%20NIM-76b900.svg" alt="NVIDIA NIM">
</p>

<p align="center">
  <a href="#features">Features</a> ·
  <a href="#quick-start">Quick start</a> ·
  <a href="#security">Security</a> ·
  <a href="docs/GUIDE.md">Guide</a> ·
  <a href="docs/ARCHITECTURE.md">Architecture</a> ·
  <a href="ios/README.md">iPhone app</a>
</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/chat-approval-dark.png">
    <img src="docs/images/chat-approval.png" width="880" alt="Ellie's web chat: a web search answer, then a request to save a file, shown as an approval card with the full file content and a warning that outside content was involved">
  </picture>
</p>

## Why Ellie

- **Your Mac, your data.** Conversations, memory, files and keys stay on your Mac. Only the prompt for each reply goes to the model provider, NVIDIA.
- **Does real things.** Web search, reading pages, files in a private workspace, reminders, notes and Python in a sandbox, from any of your devices.
- **Asks first.** Anything that writes, saves or runs is shown to you exactly, and waits for your OK. After Ellie reads outside content, even searching again or opening another page needs your OK, so a hostile web page cannot act through her quietly.
- **Small and auditable.** Written from scratch with security as the main constraint. No plugin marketplace, no telemetry, nothing listening on your network.

## Features

| | |
| --- | --- |
| **Chat anywhere** | A Telegram bot, a desktop launcher on ⌥ Space, a web UI on your Mac, and a native iPhone app over Tailscale. The launcher, web UI and phone share one conversation. |
| **Tools** | Web search with your own [SearXNG](https://github.com/searxng/searxng), reading web pages, a private workspace folder, reminders, notes, exact arithmetic, and Python in a macOS sandbox with no network and no access to your files. |
| **Mac control** | Open, quit and arrange apps and windows; find, read, move, copy and trash files in Desktop, Documents and Downloads; volume, dark mode, screen lock and status. Every change to files asks first; there is no shell. |
| **Calendar, contacts, email and notes** | Your Google calendar, contacts and Gmail, and Apple Notes, through macOS: today's schedule, adding or removing events, an address, your inbox, sending email, finding and writing notes. Every change and every email asks first. Ellie never holds your Google password |
| **Approvals** | The exact action, in full, with Approve and Cancel: buttons in Telegram, cards in the web UI, Face ID on the iPhone. Requests expire after two minutes. |
| **Memory** | Recent history, notes you save, and full-text search over older conversations, so "am I allergic to anything?" finds what you said last week. All local, in SQLite. |
| **Files and voice** | PDFs and text files, Telegram voice notes (transcribed by NVIDIA) with spoken replies from your Mac, and on-device dictation in the iPhone app. |
| **Models** | NVIDIA NIM: a fast Nemotron model for chat and a large one for files and `/deep` questions, with retries, fallback and a circuit breaker. |
| **Honest replies** | If Ellie claims she did something but no tool ran, the reply is dropped and she is asked again. |
| **Runs itself** | A background service that starts at login, keeps the Mac awake on power, backs itself up daily, and has `restore` and `wipe` commands. |

## Screenshots

<table>
  <tr>
    <td width="50%"><img src="docs/images/approvals.png" alt="Approvals page with a waiting action and Telegram access"></td>
    <td width="50%"><img src="docs/images/status.png" alt="Status page: brain, models, Telegram, web search, sandbox and tools"></td>
  </tr>
  <tr>
    <td align="center"><sub>Approvals: actions waiting and Telegram access</sub></td>
    <td align="center"><sub>Status: models, channels and tools</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/images/activity.png" alt="Activity log listing tool calls and approvals without any message text"></td>
    <td width="50%"><img src="docs/images/login.png" alt="Sign-in page asking for the local API token"></td>
  </tr>
  <tr>
    <td align="center"><sub>Activity: what happened, never what was said</sub></td>
    <td align="center"><sub>Sign in with the local token, kept in the tab only</sub></td>
  </tr>
</table>

## How it works

```mermaid
flowchart LR
    TG["Telegram"] -- "long polling (outbound)" --> BRAIN
    WEB["Web UI<br/>localhost"] --> BRAIN
    IOS["iPhone app"] -- "Tailscale HTTPS<br/>device token" --> BRAIN
    CLI["openellie CLI"] --> BRAIN
    BRAIN["Brain<br/>Python · FastAPI<br/>127.0.0.1 only"] --> POLICY["Policy, approvals,<br/>limits, audit"]
    BRAIN --> DATA[("SQLite: memory,<br/>audit, reminders")]
    BRAIN --> TOOLS["Tools"]
    TOOLS --> SEARX["SearXNG<br/>on this Mac"]
    TOOLS --> SANDBOX["Seatbelt sandbox"]
    BRAIN -- "prompts" --> NIM["NVIDIA NIM"]
```

One Python service, the **brain**, holds all logic and data and listens on `127.0.0.1` only. Telegram is reached by outbound polling, so there is no inbound port. The iPhone reaches the brain through `tailscale serve`, inside your private tailnet. The terminal app (Rust), the web UI (Angular) and the iPhone app (Swift) are all clients of the same local API.

| Stays on your Mac | Leaves your Mac |
| --- | --- |
| History, memory, notes, files, settings, keys, the audit log, backups | The prompt for each reply, files you send and voice notes, to NVIDIA |
| | Telegram messages, through Telegram (not end-to-end encrypted) |
| | Search words, through SearXNG to the search engines it uses |

More in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Quick start

**You need:** a Mac, Python 3.12 or newer, Rust, Node 22 or newer, and an [NVIDIA API key](https://build.nvidia.com/settings/api-keys) (free trial). Optional: a Telegram bot token from [@BotFather](https://t.me/BotFather), and Tailscale plus Xcode for the iPhone app.

```bash
git clone https://github.com/eldoJr/openellie.git && cd openellie

# Brain (Python): exact, hash-checked dependencies
python3 -m venv brain/.venv
brain/.venv/bin/pip install --require-hashes -r brain/requirements-dev.lock
brain/.venv/bin/pip install --no-deps --no-build-isolation -e brain

# Web UI (Angular)
(cd web && npm ci && npm run build)

# Terminal app (Rust)
cargo install --path cli --locked

# Guided setup: NVIDIA key, Telegram, web search, background service, iPhone
openellie onboard
```

Then open **http://127.0.0.1:8787** and sign in with the local token (`pbcopy < ~/.openellie/api_token` copies it without showing it). For web search, run `scripts/searxng.sh install` once. For calendar and contacts, add your Google account (with Mail) in System Settings > Internet Accounts and run `scripts/build-helper.sh` once. For the desktop launcher (⌥ Space), run `scripts/build-launcher.sh`. For the iPhone app, follow [ios/README.md](ios/README.md).

## Commands

| Command | What it does |
| --- | --- |
| `openellie onboard` | Guided setup. Asks before changing anything |
| `openellie status` · `doctor` | Health check · security and configuration self-check |
| `openellie chat "…"` | Send one message from the terminal |
| `openellie telegram` · `allow` · `deny` · `allowed` | Connect the bot, and manage who may use it |
| `openellie service install` · `status` · `restart` · `logs` | Run in the background, starting at login |
| `openellie pair` · `devices` | Pair an iPhone with a one-time QR code · list or remove phones |
| `openellie backup` · `restore <file>` | Back up now (one is made daily) · restore one, keeping the current data aside |
| `openellie audit` | Recent events. Never message text |
| `openellie wipe` | Delete all data, keys and services, after you type `wipe everything` |

In Telegram: `/remember`, `/notes`, `/forget`, `/reset`, `/deep <question>`, `/cancel`. Full details in [docs/GUIDE.md](docs/GUIDE.md).

## Security

| Area | How |
| --- | --- |
| **Network** | Listens on `127.0.0.1` only, checks Host and Origin, no public port. Phones come in through Tailscale with their own revocable tokens |
| **Who can talk to Ellie** | Telegram allow-list managed from the terminal. Strangers get no answer |
| **Actions** | Deny by default. Side effects need your approval, shown in full. Reading outside content makes every later action in that request ask first |
| **Code** | Python runs under a deny-all macOS Seatbelt profile: no network, no files outside a scratch folder, no other programs, time and memory limits. A self-test with real attacks runs at start-up |
| **Prompt injection** | Hidden Unicode text is stripped from outside content, instruction-like text is flagged on the approval, each approval names what was read before it, and API keys or tokens are never sent to the internet, even with your OK |
| **Untrusted files** | PDFs and audio are parsed in separate short-lived processes with no secrets and CPU limits. Their content is labelled as data, never instructions |
| **Secrets** | NVIDIA key and bot token in the macOS Keychain. Never logged; the audit log has no message text |
| **Supply chain** | Lockfiles with hashes for Python, Rust and npm. CI runs lint, tests and `pip-audit`, `npm audit` and `cargo audit` on every push and weekly. Actions pinned to commits |

Prompt injection is reduced, not solved: approvals limit what a hostile page can make Ellie do, but cannot make the model's answers trustworthy. Read [docs/SECURITY.md](docs/SECURITY.md) for the threat model, the controls and the risks, and [the security review](docs/reviews/2026-12-11-security-review.md).

## Project layout

| Path | What |
| --- | --- |
| [`brain/`](brain) | Python service: model client, Telegram, web chat, tools, policy, memory, backups, local API |
| [`cli/`](cli) | Rust terminal app: setup, service control, pairing, backups |
| [`web/`](web) | Angular web UI: chat, approvals, activity, status |
| [`ios/`](ios) | iPhone app: the `EllieKit` Swift package and the SwiftUI app |
| [`mac/`](mac) | Desktop launcher (⌥ Space) and Ellie Helper (calendar, contacts, mail, notes) |
| [`scripts/`](scripts) | SearXNG setup |
| [`docs/`](docs) | Guide, security, architecture, development and study notes |

## Development

```bash
brain/.venv/bin/pytest -q            # brain tests (includes the real sandbox)
(cd cli && cargo test --locked)      # terminal app
(cd web && npx ng test --watch=false)
(cd ios/EllieKit && swift test)      # iPhone app logic, on the Mac
```

CI runs the brain and terminal-app jobs on macOS, because the sandbox, Keychain and launchd exist only there. Setup, lockfiles, live development and CI details: [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md).

## Status

Ellie is a personal project, running on one Mac and one iPhone. Known limits:

- **Photos:** NVIDIA's content-safety screening has refused every image on the trial account, so Ellie cannot look at photos for now. Text files, PDFs and voice work.
- **iPhone:** built with a free Apple developer account, so installs expire after 7 days (run again from Xcode) and there are no push notifications.
- **Platform:** macOS only. No signed releases or one-line installer yet. Android is not planned.

The roadmap and open questions are in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#roadmap) and [docs/STUDY.md](docs/STUDY.md).

## Documentation

| | |
| --- | --- |
| [Guide](docs/GUIDE.md) | Every feature in detail, running on a MacBook, remote access |
| [iPhone app](ios/README.md) | Setup, pairing, troubleshooting |
| [Security](docs/SECURITY.md) | Threat model, controls, risks |
| [Architecture](docs/ARCHITECTURE.md) | Design, decisions, stack, roadmap |
| [Development](docs/DEVELOPMENT.md) | Building, testing, CI |
| [Study notes](docs/STUDY.md) | Measurements, live checks, open questions |

## License

[MIT](LICENSE) © 2026 Eldo Macuácua. Inspired by [OpenClaw](https://github.com/openclaw/openclaw); no code is reused.
