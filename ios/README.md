# Ellie for iPhone

**Status: version 1 built, not yet run on a phone.** Pairing (QR or typed), chat with streamed
replies and tool steps, approvals with Face ID, on-device dictation, replies read aloud, Face ID
lock, and "Forget this device". The logic is in `EllieKit` and tested on the Mac (`swift test`,
26 tests plus one live test). The app compiles for iPhone with no warnings. Nothing was run in
the Simulator, by choice: the first real run is on your iPhone.

## Run it on your iPhone

You need: Tailscale on the Mac and the iPhone, signed in to the same account, and Xcode with
your Apple ID added (Xcode > Settings > Accounts). A free Personal Team is enough.

1. **Expose the brain to your tailnet.** On the Mac: `tailscale serve --bg 8787`. Note the
   `https://<mac>.<tailnet>.ts.net` address it prints.
2. **Tell the brain its address.** Add `public_url = "https://<mac>.<tailnet>.ts.net"` to
   `~/.openellie/config.toml`, then `openellie service restart`. Check from the iPhone's
   Safari that `https://<mac>.<tailnet>.ts.net/health` answers `{"status":"ok",...}`.
3. **Open the project.** `open ios/App/Ellie.xcodeproj`. Select the **Ellie** target >
   Signing & Capabilities > Team: your Personal Team. If Xcode says the bundle ID is taken,
   change `dev.openellie.ellie` to something of your own, such as `com.yourname.ellie`.
4. **Run on the phone.** Plug in the iPhone (or use the same Wi-Fi after the first cable
   run), pick it as the run destination, press Run. The first time, the iPhone asks you to
   trust the developer: Settings > General > VPN & Device Management > your Apple ID > Trust.
   Developer Mode must be on (Settings > Privacy & Security > Developer Mode).
5. **Pair.** On the Mac run `openellie pair` (add `--invert` if the code does not scan on a
   dark terminal). In the app tap **Scan pairing code**, check that the Mac address shown is
   yours, and tap **Pair**. The terminal prints `Paired: ...`.

Free provisioning: the install stops opening after 7 days. Press Run in Xcode again; the
pairing stays in the Keychain.

**What to try first:** a plain question; "search the web for ..." (tool steps appear); "save
a file called test.txt with hello" (an approval card, Face ID, then the result); the mic button
for dictation; Settings > Read replies aloud. The Mac's web UI shows the same conversation.

**If something fails:** the dot at the top left of Chat is green when the Mac answers, orange
when it cannot be reached (Tailscale off, brain stopped, wrong `public_url`), red when this
phone was removed on the Mac. `openellie service logs` shows the brain side.

Problems found on the first real setup (2026-12-11):

| Symptom | Cause | Fix |
| --- | --- | --- |
| Tailscale on the Mac waits forever at "Sign in"; its log shows `fetch control key ... broken pipe` | Cloudflare WARP was connected and took over the Mac's routes | Turn WARP off (`warp-cli disconnect`), then sign in. Keep it off while using the phone app, or exclude `100.64.0.0/10` and `fd7a:115c:a1e0::/48` in WARP's split tunnel |
| `tailscale serve` says "Serve is not enabled on your tailnet" | Serve and HTTPS certificates are off for a new tailnet | Open the link it prints and enable them (once per tailnet) |
| App: "This phone cannot find your Mac's address" | The phone was not resolving names through Tailscale (no `*.ts.net` in public DNS) | In the Tailscale app turn on Use Tailscale DNS, remove other DNS/VPN profiles, reconnect. Test with `https://<mac>.<tailnet>.ts.net/health` in Safari |

## Layout

| Path | What |
| --- | --- |
| `EllieKit/Sources/EllieKit/API` | `BrainClient`, `URLSessionTransport`, SSE parser, models |
| `EllieKit/Sources/EllieKit/Auth` | `PairingLink` (QR parsing), Keychain credential store |
| `EllieKit/Sources/EllieKit/Chat` | `Conversation`, `PendingApprovals`, tool labels |
| `App/Ellie.xcodeproj` | Hand-written project using synchronized folders: new files in `App/Ellie` are picked up without editing it |
| `App/Ellie/Features` | Onboarding (VisionKit QR scanner), Chat, Approvals, Settings, Voice |
| `App/Ellie/Support` | Face ID lock, brand colour and mark |

Test the package: `cd ios/EllieKit && swift test`. Live check against a test brain:
`ELLIE_LIVE_URL=http://127.0.0.1:8799 ELLIE_LIVE_TOKEN=... swift test`.
Compile the app without signing: `xcodebuild -project ios/App/Ellie.xcodeproj -scheme Ellie
-destination 'generic/platform=iOS' CODE_SIGNING_ALLOWED=NO build`.

## Security choices in the app

- The device token is in the Keychain, `AfterFirstUnlockThisDeviceOnly`: not synced, not in
  backups to other devices, never in `UserDefaults` or logs.
- HTTPS only, no App Transport Security exceptions. The client refuses an `http://` address.
- The QR code must be `openellie://pair?url=https://...&code=...` with a plain host; the app
  shows that host and asks before sending the code. Typed values get the same checks.
- Approval cards show the brain's text as plain text. Approving needs Face ID (or the
  passcode); the answer carries only the request id.
- Model replies: inline Markdown only, links shown as text and not tappable.
- Dictation requires on-device recognition; if your language has none, the app says so and
  sends nothing to Apple.
- The app locks when it goes to the background (Face ID setting on by default).
- No analytics, no crash reporting, no third-party packages.

## Not in version 1

- Push notifications (need a paid Apple Developer membership). Approval alerts stay in Telegram;
  the app shows waiting requests when opened and polls every 4 seconds while in front.
- Images and files from the phone, conversation search, iPad layout, widgets.
- A separate conversation per device: the phone shares the web UI's conversation and limits.

---

The planning notes below are kept for reference.

## 1. What the app is

A thin, voice-first companion for the Ellie brain that runs on your Mac. It has no AI of its own
and holds no NVIDIA key. It is a client of the brain's local API.

Version 1 does four things:
1. Pair with your brain once (QR code).
2. Chat with streamed replies.
3. Push-to-talk: speak, see the transcript, hear the answer.
4. Approve or cancel actions Ellie wants to take (the confirmation flow for tools).

Out of scope for v1: Android, iPad layout, widgets, Watch, push notifications, Siri shortcuts,
running models on the phone.

## 2. Environment checked on this Mac

| Item | Result |
| --- | --- |
| Xcode | 27.2 (build 27B52) |
| Swift | 6.4.2 |
| Tailscale | not installed yet (needed before the first run) |
| Apple Developer Program | not checked. A paid membership is needed for TestFlight and long-lived installs on a device. Free provisioning installs expire after a short period (historically 7 days). The price could not be confirmed from Apple's site here, so check developer.apple.com/programs. ❓ |

## 3. Architecture

```
iPhone                                        Your Mac
┌────────────────────────┐   HTTPS over     ┌──────────────────────────┐
│ SwiftUI app            │   Tailscale      │ tailscale serve (HTTPS)  │
│  └ EllieKit (package)  │ ───────────────▶ │  └▶ 127.0.0.1:8787       │
│     BrainClient        │                  │     Ellie brain          │
│     Keychain device    │ ◀─── SSE ─────── │     (FastAPI, loopback)  │
│     token              │                  └──────────────────────────┘
│  Speech (on device)    │
└────────────────────────┘
```

Decisions and reasons:

| Topic | Choice | Why |
| --- | --- | --- |
| UI | SwiftUI, iOS 18 or later (your iPhone runs 18.7) | Current Apple stack, least code |
| Concurrency | Swift Concurrency (`async`/`await`, actors) | `URLSession.bytes(for:)` streams the brain's SSE replies directly |
| Structure | All logic in a Swift package (`EllieKit`), app target is screens only | `swift test` runs on the Mac without a simulator, so tests are fast |
| Dependencies | None to start (Foundation, Security, Speech, AVFoundation, SwiftUI) | Smaller supply-chain risk, matches the project's rule |
| Network path | Tailscale on both devices, brain stays on loopback, `tailscale serve` exposes it as HTTPS inside the tailnet | No open router ports. iOS requires HTTPS by default (App Transport Security), and `tailscale serve` provides a real certificate |
| Speech to text | On-device `SFSpeechRecognizer` with on-device recognition required, text then goes to the existing `/v1/chat` | Audio never leaves the phone, instant transcript, many languages (the brain's omni model is English only). No new brain endpoint |
| Text to speech | `AVSpeechSynthesizer` on the phone | Free, private, works offline |
| Auth | Per-device token from a one-time pairing code, stored in the Keychain | Revocable per phone. The brain's single API token is too broad to put on a phone |

### Speech: alternatives considered

| Option | Pros | Cons |
| --- | --- | --- |
| **On-device recognition (chosen)** | Private, fast, multilingual, no brain changes | Quality varies by language and device |
| Upload audio to brain, brain transcribes with NVIDIA | Same engine as Telegram voice notes | Audio leaves the phone, English only, needs a new endpoint, slower |
| Mac `say` voice streamed back | Same voice as Telegram | Needs audio streaming back, more brain work |

## 4. Folder structure

```
ios/
├── README.md                      this report
├── EllieKit/                      Swift package, all logic, testable on the Mac
│   ├── Sources/EllieKit/
│   │   ├── API/                   BrainClient, SSE parser, endpoint and model types
│   │   ├── Auth/                  pairing, device token, Keychain store
│   │   ├── Chat/                  conversation state, streaming, approval requests
│   │   ├── Voice/                 recognizer, synthesizer, audio session, push-to-talk
│   │   ├── Settings/              server address, preferences
│   │   └── Support/               redacting logger, helpers
│   └── Tests/EllieKitTests/
├── App/                           SwiftUI app target (screens only)
│   ├── Ellie/
│   │   ├── Features/{Onboarding,Chat,Voice,Approvals,Settings}/
│   │   └── Resources/             assets, localisation, privacy manifest
│   ├── EllieTests/
│   └── EllieUITests/
├── Config/                        xcconfig, entitlements, Info.plist notes
└── scripts/                       test, lint, build helpers
```

The Xcode project and `Package.swift` are not created yet. ❓ Create the Xcode project in the
Xcode app, or generate it with a tool such as XcodeGen. Suggestion: the Xcode app, to avoid an extra
tool, since the project file is small when logic lives in the package.

## 5. What the brain must add first

Today the brain accepts one API token and rejects any host other than localhost. The app needs:

| Change in the brain | Why |
| --- | --- |
| `allowed_hosts` setting (the `*.ts.net` name of the Mac) | The current Host check would reject the request that arrives through `tailscale serve`. Keep the check, extend its list |
| `openellie pair` command that prints a QR code with the server URL and a one-time code (expires in minutes, single use) | First-time trust without typing secrets on a phone |
| `POST /v1/pair` exchanges the code for a **device token** (stored hashed in the brain) | One token per phone |
| `GET /v1/devices`, `DELETE /v1/devices/{id}`, `openellie devices` | See and revoke phones |
| Per-device rate limit and audit events (`device_paired`, `device_revoked`) | Same controls as for Telegram users |
| Approval endpoints for tool confirmations (`GET /v1/approvals`, `POST /v1/approvals/{id}`) | So the phone can approve actions. Lands with the tools work |
| Accept the device token on `/v1/chat`, `/v1/chat/history` | The app's only data routes |

Not needed for v1: a new voice endpoint, push notifications.

### Built (milestone 1)

- `public_url` in `config.toml` (the `https://...ts.net` address); its host joins the Host check. `allowed_hosts` adds more names.
- `openellie pair` prints a QR code with `openellie://pair?url=...&code=...` and waits until the phone pairs. The code is 24 random characters, single use, valid 5 minutes, burned after 5 wrong guesses; `POST /v1/pair` also allows only 10 attempts a minute.
- Device tokens: 32 random bytes, only a SHA-256 hash is stored in `~/.openellie/devices.json` (0600), at most 10 devices.
- A device token can use ping, status, chat, chat history and approvals. It gets 403 on Telegram access, the audit log, pairing and device management. `DELETE /v1/devices/self` lets a phone forget itself.
- `openellie devices` lists phones, `openellie devices remove <id>` revokes one. Audit events: `pairing_started`, `pairing_failed`, `device_paired`, `device_revoked`.
- Not yet: a separate rate limit per device. Phones share the web chat's limits and conversation.

## 6. API contract the app will use

| Route | Use |
| --- | --- |
| `POST /v1/pair` | Body `{code, name}`, no token. Returns `{device: {id, name, ...}, token}` once |
| `DELETE /v1/devices/self` | Forget this device |
| `GET /v1/status` | Models, tools, pending approvals |
| `GET /v1/ping` | Check the token still works |
| `POST /v1/chat` (SSE) | Send text, receive `data: {"delta": "..."}` events, then `data: [DONE]`. An `event: error` carries a message |
| `GET /v1/chat/history`, `DELETE /v1/chat/history` | Restore and clear the conversation |
| `GET /v1/approvals`, `POST /v1/approvals/{id}` | Pending tool actions: approve or cancel |

## 7. Security checklist

- Device token in the Keychain with `kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly`. Never in `UserDefaults`, logs or the URL.
- Optional Face ID or passcode gate (`LocalAuthentication`) before the app shows the conversation. ❓
- HTTPS only. No App Transport Security exceptions.
- Redacting logger: no tokens, no message text in logs.
- Request on-device speech recognition only (`requiresOnDeviceRecognition = true`). If a language has no on-device model, say so instead of silently sending audio to Apple.
- Privacy manifest and usage strings (`NSMicrophoneUsageDescription`, `NSSpeechRecognitionUsageDescription`, `NSCameraUsageDescription` for the QR scan) written in plain language.
- "Forget this device" wipes the Keychain item and local history, and tells the brain to revoke the token.
- No analytics or crash-reporting SDKs.

## 8. Milestones

| # | Milestone | Needs |
| --- | --- | --- |
| 1 | Brain: `allowed_hosts`, pairing, device tokens, `openellie pair` (**done**) | Python and Rust work, Tailscale set up |
| 2 | `EllieKit`: `BrainClient`, SSE parser, Keychain store, tests (**done**) | Xcode |
| 3 | App: onboarding (QR), chat screen with streaming (**built, untested on device**) | Real iPhone |
| 4 | Voice: push-to-talk, on-device transcript, spoken replies (**built, untested on device**) | Real iPhone |
| 5 | Approvals screen (**built, untested on device**) | Tool confirmation work in the brain |
| 6 | Hardening: Face ID gate, device revocation, accessibility pass (VoiceOver, Dynamic Type) | |
| 7 | TestFlight | Paid Apple Developer membership |

## 9. Open decisions and unverified items

- Decided: iOS 18 minimum. Tested on your iPhone only, no Simulator.
- Decided: free provisioning (Xcode Personal Team). Installs expire after 7 days; reinstall from Xcode. No push notifications, so approval alerts stay in Telegram.
- ❓ Tailscale: install on the Mac and phone, then confirm that `tailscale serve` issues a certificate for the Mac's `*.ts.net` name. Not tested here.
- ❓ On-device speech quality for your language. Needs a real device test.
- ❓ Spoken replies: the iOS system voice, or the Mac's voice streamed back later.
- Decided: Face ID on, when the app opens and before approving an action.
- Android was in your first request. Swift covers iPhone only. An Android app would be a separate Kotlin project, or a rewrite in a cross-platform tool. Not planned yet.
- Not verified: APIs named here (`requiresOnDeviceRecognition`, `URLSession.bytes`) are from general knowledge of Apple's frameworks. Check them against Xcode 27's documentation when building.
