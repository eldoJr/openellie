# Study list

Topics to learn or verify while building. Add notes under each as we go, and tick the box when the answer is in the code or the README.

## Open questions from the README

- [ ] Do NVIDIA's API Trial Terms cover personal, always-on use?
- [ ] What is the real per-model rate limit on our account? (Top-right of build.nvidia.com.)
- [ ] Which hosted speech provider: NVIDIA speech models, OpenAI, Deepgram or ElevenLabs? Compare price, latency, retention, training use.
- [ ] Phone app technology: Swift plus Kotlin, Flutter or React Native.
- [ ] Is the paid Apple Developer account worth it for an iPhone app?
- [ ] Telegram library (`aiogram`) or direct Bot API calls with `httpx`.

## Findings so far

- `GET /v1/models` on NVIDIA answers 200 for **any** key (even a fake one), so it cannot validate a key. `POST /v1/chat/completions` with a fake key returns 403. The CLI checks the key with a 1-token chat request.
- `nvidia/nemotron-3.5-super-vl-120b-a12b` and `nvidia/nemotron-3.5-lightning-30b-a3b` both appear in the live model list.

## Speed baseline (MacBook, `nemotron-3.5-lightning-30b-a3b`, Telegram)

| Date | Time to first token | Turn total |
| --- | --- | --- |
| 2026-12-11 | 2.33 s | 2.88 s |
| 2026-12-11 | 1.59 s | 2.08 s |

Target in the README is under 1.5 s to first token. Short replies finish about 0.5 s after the first token, so the wait is mostly before the first token.

## Topics to study

**Telegram**
- [ ] Bot API: `getUpdates` long polling, `offset`, timeouts, allowed updates.
- [ ] Streaming replies by editing a message (`editMessageText`) and Telegram's edit rate limits.
- [ ] Voice notes (OGG/Opus) and file download limits.
- [ ] Group chats: privacy mode, mentions.

**LLM and agents**
- [ ] Tool calling format on NIM, and how to confirm tool calls with the user.
- [ ] Prompt injection defenses: data labelling, taint tracking between untrusted reads and side-effect tools.
- [ ] Memory: conversation window vs long-term notes, SQLite FTS5, embeddings (NVIDIA embed models exist in the catalog).
- [ ] Reasoning mode on Nemotron (`enable_thinking`) and its effect on latency.

**Security**
- [ ] macOS Keychain access prompts and code signing for the Rust binary.
- [ ] Sandboxing options on macOS for code execution (containers, `sandbox-exec` is deprecated, VMs).
- [ ] Local web UI hardening: CSRF, CORS, CSP, token storage in the browser.
- [ ] Tailscale: ACLs, binding to the Tailscale interface.

**Platform**
- [ ] `launchd` agents: `KeepAlive`, logs, running at login vs at boot.
- [ ] Preventing sleep on a MacBook (`caffeinate`, `pmset`, clamshell mode).

**Speed**
- [ ] Measure time to first token per model, from this MacBook.
- [ ] HTTP/2 and connection reuse to NVIDIA.
