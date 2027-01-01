from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from .config import ParserConfig
from .parsers.base import SourceAccessError, VacancyParser
from .pipeline import run_source
from .registry import ParserRegistry

if TYPE_CHECKING:
    from .infrastructure.postgres import ParserRepository


async def scheduler_loop(
    repository: "ParserRepository",
    registry: ParserRegistry,
    config: ParserConfig,
) -> None:
    """Keep the other sources on schedule during a long hh scan."""
    async with asyncio.TaskGroup() as tasks:
        for parser in registry.values():
            tasks.create_task(
                _source_loop(repository, parser, config),
                name=f"parser-{parser.source.value}",
            )


async def _source_loop(
    repository: "ParserRepository",
    parser: VacancyParser,
    config: ParserConfig,
) -> None:
    loop = asyncio.get_running_loop()
    while True:
        cycle_started = loop.time()
        result = await run_source(repository, parser, config)
        elapsed = loop.time() - cycle_started
        # A long pass must not restart immediately after a CAPTCHA.
        delay = config.interval_seconds
        if not isinstance(result, SourceAccessError):
            delay = max(0.0, delay - elapsed)
        await asyncio.sleep(delay)
