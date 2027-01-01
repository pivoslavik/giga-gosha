from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING

from packages.platforms import PlatformSource
from .config import ParserConfig
from .parsers.base import Listing, VacancyParser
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
    # Revisit the listing window for edits, and cover a longer outage from
    # the last successful start. Only download new, changed or stale cards.
    published_from = started_at - timedelta(days=config.initial_lookback_days)
    if checkpoint is not None:
        published_from = min(published_from, checkpoint)
    refresh_before = started_at - timedelta(seconds=config.detail_refresh_seconds)

    async def select_details(items: list[Listing]) -> list[Listing]:
        checked = await repository.detail_checks(
            source, [i["external_id"] for i in items]
        )
        selected = []
        for item in items:
            last = checked.get(item["external_id"])
            changed_at = item.get("changed_at")
            published_at = item["published_at"]
            if (
                last is None
                or (changed_at and changed_at > last)
                or (published_at and published_at > last)
                or (not changed_at and last <= refresh_before)
            ):
                selected.append(item)
        return selected

    scanned = 0
    changed = 0

    async for vacancy in parser.iter_vacancies(
        published_from=published_from,
        page_size=config.page_size,
        max_pages=config.max_pages,
        select_details=select_details,
    ):
        if vacancy.source is not source:
            raise ValueError(
                "Parser registry mismatch: "
                f"{source.value} yielded {vacancy.source.value}"
            )
        scanned += 1
        if await repository.upsert_vacancy(vacancy, checked_at=started_at):
            changed += 1

    # A failed page/detail listing raises out of the async iterator and does
    # not advance the checkpoint. Individual malformed detail cards are
    # skipped by the adapter and do not invalidate the completed source pass.
    await repository.save_checkpoint(source, started_at)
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
