# Development

Building, testing and changing Ellie.


Prerequisites: macOS, Python 3.15 (what CI uses; 3.12+ should work), Rust (stable), Node 26.

```bash
# Brain (Python)
cd brain
python3 -m venv .venv
.venv/bin/pip install --require-hashes -r requirements-dev.lock   # exact versions, hash-checked
.venv/bin/pip install --no-deps --no-build-isolation -e .
.venv/bin/pytest            # tests
.venv/bin/ruff check .      # lint
scripts/lock.sh             # after changing dependencies in pyproject.toml
scripts/lock.sh --upgrade   # move to the newest allowed versions (review the diff)

# Web UI (Angular)
cd web
npm install
npm test -- --watch=false   # unit tests
npm run build               # the brain serves web/dist/web/browser at http://127.0.0.1:8787/
# live development: `npm start` serves on :4200 and proxies the API. Add
# allowed_origins = ["http://localhost:4200"] to ~/.openellie/config.toml first.
cd ..

# Terminal app (Rust)
cd cli
cargo test
cargo build --release       # binary at cli/target/release/openellie

# Try it
cli/target/release/openellie onboard    # verify the NVIDIA key, save it to the Keychain
brain/.venv/bin/openellie-brain         # start the brain on 127.0.0.1:8787
cli/target/release/openellie status
cli/target/release/openellie chat "hello"

# Telegram
openellie telegram          # paste the BotFather token (verified, saved to the Keychain)
# restart the brain, then message your bot once. It stays silent until you approve yourself:
openellie allow             # lists who messaged the bot
openellie allow <id>        # approve your own Telegram user ID
openellie allowed           # list approved users
openellie deny <id>         # remove a user
openellie audit             # recent events (who, what kind, sizes; never message text)
openellie doctor            # check permissions, bind address, Keychain and service health
openellie service install   # start the brain (and SearXNG) at login, restart on crash
```

**Continuous integration** (`.github/workflows/ci.yml`) runs on every push to `main`, every pull request, weekly, and on demand. Jobs:

| Job | Runner | Checks |
| --- | --- | --- |
| Brain (Python) | macOS | hash-checked install, lockfiles current, ruff lint and format, all tests including the real code sandbox |
| Terminal app (Rust) | macOS | `cargo fmt`, `clippy` with warnings as errors, tests, all with the lockfile |
| Web UI (Angular) | Linux | `npm ci`, tests, production build |
| Dependency audit | Linux | `pip-audit`, `npm audit` (moderate and up), `cargo audit` |

The brain and terminal-app jobs run on macOS because the sandbox, Keychain and launchd only exist there. The repository is public, so macOS runners are free.

Layout:

```
brain/   Python FastAPI service (config, secrets, NIM client, Telegram, policy, audit, local API)
         brain/scripts/bench_ttft.py measures time to first token
web/     Angular web UI (login, chat, status, approvals, audit log)
scripts/ Helper scripts (searxng.sh sets up web search)
ios/     iPhone app: EllieKit Swift package and the SwiftUI app (see ios/README.md)
cli/     Rust terminal app (onboard, status, chat, allow, audit, doctor, service, pair, backup, wipe)
docs/    Guide, security, architecture, development, study notes, screenshots
```

Study topics and open questions live in [STUDY.md](STUDY.md).
