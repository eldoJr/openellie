# App

The SwiftUI app target. Screens only: no networking or business logic here, that belongs in `EllieKit`.

| Folder | Purpose |
| --- | --- |
| `Ellie/Features/Onboarding` | Pair with the brain (scan the QR code from `openellie pair`) |
| `Ellie/Features/Chat` | Conversation view with streamed replies |
| `Ellie/Features/Voice` | Push-to-talk button and spoken replies |
| `Ellie/Features/Approvals` | Approve or cancel actions Ellie wants to take |
| `Ellie/Features/Settings` | Server address, paired-device info, forget this device |
| `Ellie/Resources` | Assets, localisation, privacy manifest |
| `EllieTests`, `EllieUITests` | Unit and UI tests |
