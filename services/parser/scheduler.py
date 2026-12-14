from __future__ import annotations

import asyncio
import logging
from datetime import datetime, time, timedelta
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

from aiohttp import ClientSession

if TYPE_CHECKING:
    from asyncpg import Pool

from .config import ParserConfig
from .providers import HabrProvider, HHProvider
from .search import collect_once

logger = logging.getLogger(__name__)


def next_run(now: datetime, config: ParserConfig) -> datetime:
    zone = ZoneInfo(config.timezone)
    local_now = now.astimezone(zone)
    start = time(config.working_hour_start)
    end = time(config.working_hour_end)
    if local_now.timetz().replace(tzinfo=None) < start:
        target_date = local_now.date()
        target_time = start
    elif local_now.timetz().replace(tzinfo=None) >= end:
        target_date = local_now.date() + timedelta(days=1)
        target_time = start
    else:
        minute_of_day = local_now.hour * 60 + local_now.minute
        next_minute = (
            (minute_of_day // config.interval_minutes) + 1
        ) * config.interval_minutes
        if next_minute >= config.working_hour_end * 60:
            target_date = local_now.date() + timedelta(days=1)
            target_time = start
        else:
            target_date = local_now.date()
            target_time = time(next_minute // 60, next_minute % 60)
    return datetime.combine(target_date, target_time, tzinfo=zone)


async def scheduler_loop(
    pool: Pool, session: ClientSession, config: ParserConfig
) -> None:
    hh = HHProvider(
        session,
        base_url=config.hh_api_url,
        user_agent=config.hh_user_agent,
        fetch_details=config.fetch_details,
    )
    habr = HabrProvider(
        session,
        base_url=config.habr_url,
        fetch_details=config.fetch_details,
    )

    # Bootstrap the seven-day lookback once; routine scans stay in the work window.
    async with pool.acquire() as connection:
        has_checkpoints = await connection.fetchval(
            "SELECT EXISTS (SELECT 1 FROM parser_checkpoints)"
        )
    zone = ZoneInfo(config.timezone)
    local_now = datetime.now(zone)
    start = time(config.working_hour_start)
    end = time(config.working_hour_end)
    in_work_window = start <= local_now.timetz().replace(tzinfo=None) < end
    if not has_checkpoints or in_work_window:
        try:
            await collect_once(pool, hh, habr, config)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Initial vacancy collection cycle failed")

    while True:
        due = next_run(datetime.now(ZoneInfo("UTC")), config)
        delay = max(0.0, (due - datetime.now(due.tzinfo)).total_seconds())
        logger.info("Next vacancy scan at %s", due.isoformat())
        await asyncio.sleep(delay)
        try:
            await collect_once(pool, hh, habr, config)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Vacancy collection cycle failed")
            await asyncio.sleep(30)
