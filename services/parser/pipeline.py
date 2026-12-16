from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING

from packages.platforms import PlatformSource
from .config import ParserConfig
from .parsers.base import VacancyParser
from .registry import ParserRegistry

if TYPE_CHECKING:
    from .infrastructure.postgres import ParserRepository

logger = logging.getLogger(__name__)


async def run_platform_pass(
    source: PlatformSource,
    parser: VacancyParser,
    repository: "ParserRepository",
    config: ParserConfig,
) -> dict[str, int | str]:
    """Refresh a rolling window and persist new or changed vacancy revisions."""
    started_at = datetime.now(timezone.utc)
    checkpoint = await repository.get_checkpoint(source)
    if checkpoint is None:
        logger.info("Starting the initial vacancy scan: source=%s", source.value)
    else:
        logger.debug(
            "Last successful vacancy scan: source=%s checked_at=%s",
            source.value,
            checkpoint.isoformat(),
        )

    # Keep a rolling lookback window on every run, not only on the first run.
    # This allows edits to an already stored vacancy to be detected. The
    # checkpoint records a successful scan; it is not used to filter known IDs.
    published_from = started_at - timedelta(days=config.initial_lookback_days)
    scanned = 0
    changed = 0

    async for vacancy in parser.iter_vacancies(
        published_from=published_from,
        page_size=config.page_size,
        max_pages=config.max_pages,
    ):
        if vacancy.source is not source:
            raise ValueError(
                "Parser registry mismatch: "
                f"{source.value} yielded {vacancy.source.value}"
            )
        scanned += 1
        if await repository.upsert_vacancy(vacancy):
            changed += 1

    # A failed page/detail listing raises out of the async iterator and does
    # not advance the checkpoint. Individual malformed detail cards are
    # skipped by the adapter and do not invalidate the completed source pass.
    await repository.save_checkpoint(source, datetime.now(timezone.utc))
    logger.info(
        "Platform pass completed: source=%s scanned=%s changed=%s",
        source.value,
        scanned,
        changed,
    )
    return {"source": source.value, "scanned": scanned, "changed": changed}


async def run_pipeline(
    repository: "ParserRepository",
    registry: ParserRegistry,
    config: ParserConfig,
) -> list[dict[str, int | str] | Exception]:
    """Run each registered platform independently and concurrently."""
    sources = list(registry.items())
    results = await asyncio.gather(
        *(
            run_platform_pass(source, parser, repository, config)
            for source, parser in sources
        ),
        return_exceptions=True,
    )
    for (source, _parser), result in zip(sources, results, strict=True):
        if isinstance(result, BaseException):
            if isinstance(result, asyncio.CancelledError):
                raise result
            logger.error(
                "Platform pass failed: source=%s error=%s",
                source.value,
                result,
                exc_info=(type(result), result, result.__traceback__),
            )
    return results
