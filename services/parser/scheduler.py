from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

from .config import ParserConfig
from .pipeline import run_pipeline
from .registry import ParserRegistry

if TYPE_CHECKING:
    from .infrastructure.postgres import ParserRepository

logger = logging.getLogger(__name__)


async def scheduler_loop(
    repository: "ParserRepository",
    registry: ParserRegistry,
    config: ParserConfig,
) -> None:
    """Run a full collection pass immediately and then every configured interval."""
    while True:
        cycle_started = asyncio.get_running_loop().time()
        try:
            await run_pipeline(repository, registry, config)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Vacancy collection cycle failed")

        elapsed = asyncio.get_running_loop().time() - cycle_started
        delay = max(0.0, config.interval_seconds - elapsed)
        await asyncio.sleep(delay)
