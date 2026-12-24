"""Standalone job worker: `python -m app.worker`. Run as many as you need."""

import asyncio
import logging
import signal

from .agents import background  # noqa: F401  registers job handlers
from .config import get_settings
from .services import vectors
from .services.jobs import run_worker


async def main():
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:  # Windows
            signal.signal(sig, lambda *_: loop.call_soon_threadsafe(stop.set))
    await run_worker(stop, get_settings().worker_concurrency)
    await vectors.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    asyncio.run(main())
