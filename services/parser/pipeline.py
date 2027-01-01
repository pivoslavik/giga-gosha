from __future__ import annotations

import asyncio
import logging
from contextlib import aclosing
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING

from packages.platforms import PlatformSource
from .config import ParserConfig
from .parsers.base import Listing, SourceAccessError, VacancyParser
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

    vacancies = parser.iter_vacancies(
        published_from=published_from,
        page_size=config.page_size,
        max_pages=config.max_pages,
        select_details=select_details,
    )
    async with aclosing(vacancies):
        async for vacancy in vacancies:
            if vacancy.source is not source:
                raise ValueError(
                    "Parser registry mismatch: "
                    f"{source.value} yielded {vacancy.source.value}"
                )
            scanned += 1
            if await repository.upsert_vacancy(vacancy, checked_at=started_at):
                changed += 1

    # This point is reached only after the iterator finishes normally.
    # A CAPTCHA leaves earlier commits intact and the checkpoint unchanged.
    await repository.save_checkpoint(source, started_at)
    logger.info(
        "Platform pass completed: source=%s scanned=%s changed=%s",
        source.value,
        scanned,
        changed,
    )
    return {"source": source.value, "scanned": scanned, "changed": changed}


async def run_source(
    repository: "ParserRepository",
    parser: VacancyParser,
    config: ParserConfig,
) -> dict[str, int | str] | Exception:
    """Keep failures local to one source, without swallowing cancellation."""
    source = parser.source
    try:
        return await run_platform_pass(source, parser, repository, config)
    except SourceAccessError as error:
        logger.warning(
            "Stopped %s pass without advancing checkpoint: %s", source.value, error
        )
        return error
    except Exception as error:
        logger.exception("Platform pass failed: source=%s", source.value)
        return error


async def run_pipeline(
    repository: "ParserRepository",
    registry: ParserRegistry,
    config: ParserConfig,
) -> list[dict[str, int | str] | Exception]:
    """Run each registered platform independently and concurrently."""
    return await asyncio.gather(
        *(run_source(repository, parser, config) for parser in registry.values())
    )
