"""Entry point: `openellie-brain`."""

from __future__ import annotations

import logging
import sys

import uvicorn

from .api import create_app
from .config import ConfigError, ensure_state_dir, load_settings, state_dir
from .nim import NimClient
from .secrets import get_nvidia_api_key, load_or_create_api_token

log = logging.getLogger("openellie.main")


def build_app():
    settings = load_settings()
    state = ensure_state_dir(state_dir())
    token = load_or_create_api_token(state)
    key = get_nvidia_api_key()
    if key:
        log.info("NVIDIA API key loaded (model: %s)", settings.model)
    else:
        log.warning(
            "No NVIDIA API key found in NVIDIA_API_KEY or the macOS Keychain. "
            "Run `openellie onboard`, then restart the brain."
        )
    nim = (
        NimClient(
            key,
            settings.base_url,
            settings.model,
            timeout_s=settings.request_timeout_s,
            max_retries=settings.max_retries,
        )
        if key
        else None
    )
    return settings, create_app(settings, token, nim)


def run() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    try:
        settings, app = build_app()
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        raise SystemExit(2) from None
    uvicorn.run(app, host=settings.host, port=settings.port, log_level="info")


if __name__ == "__main__":
    run()
