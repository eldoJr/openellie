# Architecture

How Ellie is put together, the decisions behind it, and the roadmap.

## Decisions so far

| Topic | Decision |
| --- | --- |
| Chat app | Telegram only |
| Model | NVIDIA NIM (hosted), no local models by default |
| Brain (service) | Python with FastAPI |
| Terminal (CLI and setup wizard) | Rust |
| Web UI | Angular |
| Privacy trade-off | Accepted: prompts and attachments go to NVIDIA, chats pass through Telegram |
| Host device | Your MacBook |
| Phone | Native iPhone app (Swift). Dictation runs on the phone |
| Build approach | From scratch, no OpenClaw code |


## Scope

| In scope now | Out of scope for now |
| --- | --- |
| Telegram (bot) | WhatsApp, Discord, Slack (can be added later as channel adapters) |
| NVIDIA NIM hosted API for the LLM | Running local models as the main model |
| Rust terminal app with guided setup | Third-party skill or plugin marketplace |
| Angular web UI on localhost | Other chat apps |
| Voice: Telegram voice notes and the native iPhone app (built). Android: not planned | |
| Butler personality (ELLIE) | |

## Goals

| Goal | What it means |
| --- | --- |
| **Secure by default** | Nothing is reachable from outside, nothing runs without permission, and a new install does nothing dangerous. See [Security](SECURITY.md#security-design). |
| **You own the data** | Conversations, memory, config and secrets are stored on your machine. This project runs no hosted service. |
| **Fast** | A long-running process with the chat connection kept open, and replies streamed from the NIM API. |
| **Always on** | Runs as a background service that starts at login or boot and reconnects on its own. |
| **Small and readable** | A small codebase one person can audit. Fewer features, fewer places for bugs. |
| **Character** | ELLIE, a polite, dryly witty digital butler and counterbalance (see [Personality](GUIDE.md#6-personality)). |

## Architecture

```
 Telegram          Angular web UI        Rust CLI        Phone app
    |  (outbound     (localhost,         (openellie)     (iPhone)     
    |   polling)      login required)        |                |
    |                      |                 |          Tailscale
    |                      |                 |          (WireGuard)
    +----------+-----------+-----------------+----------------+
               |
      ┌────────▼──────────────┐
      │  Python brain         │   FastAPI, async, one process
      │  127.0.0.1 only       │
      │                       │
      │  allow-list           │
      │  policy engine        │
      │  session + memory     │
      │  tool registry        │──► sandbox (run_python)
      └───┬───────────────┬───┘
          │               │
   Model client       Local state
   (OpenAI-compat)    (SQLite + files in ~/.openellie)
     │        │
 NVIDIA NIM   Fallback
 (hosted)     (optional)
```

| Component | Language | Role |
| --- | --- | --- |
| Brain | Python, FastAPI, asyncio | Telegram adapter, policy engine, memory, tools, model client, local HTTP and WebSocket API |
| Terminal app | Rust | Install, `onboard` wizard, `status`, `allow`, `audit`, `doctor`, `wipe`, service control |
| Web UI | Angular | Chat, status, audit log, approvals and settings in the browser on your Mac |
| iPhone app | Swift, SwiftUI | Chat, approvals with Face ID, on-device dictation, over Tailscale |

- **Brain API:** the CLI, web UI and phone app are all clients of the same local API. Authentication is required on every client. Telegram stays a separate, outbound-only connection.
- **Policy engine:** every message and tool call passes through one place that checks identity, permissions, confirmations and limits.
- **Tool registry:** typed tools with declared permissions. No dynamic loading from the internet.
- **Model client:** OpenAI-compatible, with retry, timeout and fallback.
- **State:** SQLite and plain files under one directory, with `0700` permissions.

### Speed

"Very fast" mostly depends on the model call, not the language. Most of a reply's time is network and NVIDIA inference, which Python handles fine.

- Stream tokens to Telegram and the web UI as they arrive (Telegram message edits, WebSocket in the browser).
- Use `asyncio` with a single reused HTTP connection pool to NVIDIA, so there is no connection setup per message.
- Use the Fast model for short chat, and run memory lookups in parallel with the model call where possible.
- Keep the Brain running all the time. No cold starts.
- Measure from the start: log time to first token and total time per turn, and set a target (for example first token under 1.5 s).

Use the web UI for what it is built for. Streamlit was mentioned as an option, but the decision is Angular, which is better suited to a real-time chat UI with auth.

## Tech stack

| Part | Choice | Notes |
| --- | --- | --- |
| Brain | Python 3.12+, FastAPI, `asyncio`, `httpx` | pip-tools lockfiles with SHA-256 hashes. Keep the dependency list short. |
| Telegram | Direct Bot API calls with `httpx` | No Telegram library: fewer dependencies. |
| Storage | SQLite | One file, easy to back up and wipe. |
| Terminal app | Rust (`clap`, `ratatui` or `dialoguer`, `reqwest`) | Single binary, fast startup, good fit for the wizard and Keychain access. |
| Web UI | Angular, spartan/ui (shadcn for Angular), Tailwind CSS, served from the Brain on localhost | Strict CSP, no third-party scripts, login required. |
| Packaging | `launchd` agent on macOS | Signed releases and checksums. |
| iPhone app | Swift 6, SwiftUI, `EllieKit` package | See [ios/README.md](../ios/README.md). |

Security notes for this stack:

- Python and Angular both have large dependency trees. Pin versions, run `pip-audit` and `npm audit` in CI, and avoid packages you do not need.
- The Angular UI is a browser app talking to a local server, so it needs authentication, CSRF and origin checks, and must not be reachable from other devices by default. Any local web page could otherwise try to call the Brain.
- Keep the Rust binary free of unneeded crates for the same reason.

## Roadmap

1. **Foundation (built):** repo layout (Python brain, Rust CLI, Angular UI), config, Keychain secrets, NIM client with streaming, Rust `onboard` that verifies the API key.
2. **Telegram (built):** long-polling bot with a terminal-managed allow-list, streamed replies, short in-memory history, a daily request limit and latency logging.
3. **Policy engine and audit log (built):** approval, size, per-minute and daily limits in one `Policy`; SQLite audit log without message text; `audit` and `doctor` commands. The confirmation flow for side-effect tools comes with the first tools.
4. **Memory (built):** conversation history and user-saved notes in SQLite (`/remember`, `/notes`, `/forget`, `/reset` in Telegram). Retention: history 30 days, set with `memory_retention_days`. Notes are added only by you, or by the `remember` tool after you approve. Older conversations are searchable (FTS5), with automatic recall of matching facts.
5. **Web UI (built):** Angular app served by the brain on localhost, styled with spartan/ui (the shadcn design system for Angular) and Tailwind CSS, with bundled fonts so no request leaves the Mac. Sign in by pasting the local API token (kept in tab memory only). Pages: chat with streaming, tool activity and inline approvals; approvals (actions waiting, Telegram access); activity log; status. Hardened with CSP, host and origin checks, and no HTML injection of model output.
6. **Images and documents (built; images blocked by NVIDIA):** Telegram photos, JPEG/PNG/WebP files, PDFs and plain text files go to the Heavy model, labelled as untrusted data. Type is decided from the bytes, size is capped (4 MB), and memory stores only a placeholder. PDFs are read with pypdf in a separate short-lived process (empty environment, CPU limit, 20-second timeout, first 50 pages, text capped); password-protected and scanned PDFs get a clear refusal. Images: NVIDIA's content-safety screening has answered 503 for every image model on this account since the first test, so photos get a plain explanation instead of an error.
7. **Model routing and fallback (built):** fast model for chat, heavy model for photos, files and `/deep <question>`. If a model fails before its first token, the router retries once and then tries the other model. A circuit breaker pauses a model after repeated failures. Photos never fall back to the text-only model. Fallback to a different provider (LiteLLM) is not built, because no second provider is configured.
8. **Voice and the iPhone app (built):** Telegram voice notes (NVIDIA transcription, macOS speech for replies). The iPhone app (`ios/`) pairs over Tailscale with a one-time QR code, chats, shows tool steps, approves actions with Face ID, and dictates on the phone.
9. **Tools (built):** reminders, web search (SearXNG), web fetch, workspace files, notes, calculator and sandboxed Python, with approval buttons and the taint rule. Tools also work in the web UI and the iPhone app (except reminders). SearXNG runs as a background service. Still to do: a stronger container sandbox.
10. **Personality and polish:** persona file (built), docs (built). Not yet: signed releases and a one-line installer.
11. **Backups, restore and wipe (built):** a private `.tar.gz` in `~/.openellie/backups` once a day (newest 7 kept, `auto_backup`, `backup_keep`), or on demand with `openellie backup`. It holds memory, the audit log, reminders, config, persona, Telegram allow-list, paired phones and the workspace, with SHA-256 sums. No keys or tokens. `openellie restore <file>` queues it; the brain checks every entry (known names only, no links, no `..`, sums match) and applies it at start-up before opening any database, moving the current data to `before-restore-<time>/`. `openellie wipe` removes the data folder, the Keychain entries and the services after you type `wipe everything`.

## Sources

Product and API docs:

- NVIDIA NIM LLM APIs: <https://docs.api.nvidia.com/nim/reference/llm-apis>
- Nemotron 3.5 Super VL: <https://build.nvidia.com/nvidia/nemotron-3.5-super-vl-120b-a12b>
- NVIDIA live model list: <https://integrate.api.nvidia.com/v1/models>
- NVIDIA API keys: <https://build.nvidia.com/settings/api-keys>
- LiteLLM: <https://github.com/BerriAI/litellm>
- FastAPI: <https://fastapi.tiangolo.com>
- Angular: <https://angular.dev>
- Tailscale: <https://tailscale.com>
