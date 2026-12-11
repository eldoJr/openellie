# EllieKit

Swift package holding all non-UI logic for the iPhone app, so it can be built and tested with
`swift test` on the Mac, with no simulator. The app target stays thin.

| Folder | Purpose |
| --- | --- |
| `API/` | `BrainClient` (URLSession), SSE parser, request and response models for the brain's local API |
| `Auth/` | Pairing with the brain, device token, Keychain storage |
| `Chat/` | Conversation state, streaming replies, tool-approval requests |
| `Voice/` | Speech recognition, speech synthesis, audio session, push-to-talk state machine |
| `Settings/` | Server address, preferences (spoken replies on or off) |
| `Support/` | Logging with secret redaction, small helpers |
