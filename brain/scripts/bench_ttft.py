"""Measure time to first token against NVIDIA NIM. Prints timings only, never the key.

Usage: .venv/bin/python scripts/bench_ttft.py [runs]
"""

from __future__ import annotations

import asyncio
import json
import statistics
import sys
import time

import httpx

from openellie.config import DEFAULT_BASE_URL
from openellie.secrets import get_nvidia_api_key

MODELS = ["nvidia/nemotron-3.5-lightning-30b-a3b"]
PROMPT = "Say hello in one short sentence."
VARIANTS = {
    "default": {},
    "thinking off": {"chat_template_kwargs": {"enable_thinking": False}},
}


async def one(http: httpx.AsyncClient, model: str, extra: dict) -> tuple[float, float, float, str]:
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": PROMPT}],
        "max_tokens": 1024,
        "stream": True,
        **extra,
    }
    t0 = time.monotonic()
    first_any = first_text = None
    async with http.stream("POST", "/chat/completions", json=payload) as resp:
        if resp.status_code != 200:
            return -1, -1, -1, f"status {resp.status_code}"
        async for line in resp.aiter_lines():
            if not line.startswith("data:") or line.strip() == "data: [DONE]":
                continue
            try:
                delta = json.loads(line[5:])["choices"][0]["delta"]
            except (ValueError, KeyError, IndexError):
                continue
            now = time.monotonic() - t0
            if first_any is None and (delta.get("content") or delta.get("reasoning_content")):
                first_any = now
            if first_text is None and delta.get("content"):
                first_text = now
    total = time.monotonic() - t0
    return first_any or -1, first_text or -1, total, "ok"


async def main(runs: int) -> None:
    key = get_nvidia_api_key()
    if not key:
        raise SystemExit("no NVIDIA key found")
    async with httpx.AsyncClient(
        base_url=DEFAULT_BASE_URL,
        headers={"Authorization": f"Bearer {key}"},
        timeout=60,
    ) as http:
        for model in MODELS:
            await one(http, model, {})  # warm the connection, discard
            results: dict[str, list] = {name: [] for name in VARIANTS}
            for _ in range(runs):
                for name, extra in VARIANTS.items():  # interleave to share network conditions
                    results[name].append(await one(http, model, extra))
                    await asyncio.sleep(1.5)  # stay well under the rate limit
            print(f"\n{model}")
            for name, rows in results.items():
                good = [r for r in rows if r[3] == "ok" and r[1] > 0]
                bad = len(rows) - len(good)
                anyt = [r[0] for r in rows if r[0] > 0]
                if anyt:
                    print(
                        f"  {name:<13} first token of any kind: median {statistics.median(anyt):.2f}s"
                    )
                if not good:
                    print(f"  {name:<13} no runs produced answer text ({[r[3] for r in rows][:3]})")
                    continue
                ft = [r[1] for r in good]
                tot = [r[2] for r in good]
                print(
                    f"  {name:<13} first text: median {statistics.median(ft):.2f}s "
                    f"(min {min(ft):.2f}, max {max(ft):.2f})  total median "
                    f"{statistics.median(tot):.2f}s  failed {bad}/{len(rows)}"
                )


if __name__ == "__main__":
    asyncio.run(main(int(sys.argv[1]) if len(sys.argv) > 1 else 8))
