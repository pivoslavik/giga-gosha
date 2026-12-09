import asyncio
import logging
from collections.abc import Mapping

from packages.applications.models import AttemptStatus, ClaimedAttempt, PlatformResult
from packages.applications.repository import ApplicationsRepository
from packages.platforms import PlatformSource

from .platform import Platform, PreparationNeedsUser

logger = logging.getLogger(__name__)


class LeaseLost(Exception):
    pass


async def keep_lease(
    repository: ApplicationsRepository,
    attempt: ClaimedAttempt,
) -> None:
    while True:
        await asyncio.sleep(10)
        if not await repository.renew(attempt):
            raise LeaseLost("Attempt lease lost")


async def execute_attempt(
    repository: ApplicationsRepository,
    platform: Platform,
    attempt: ClaimedAttempt,
) -> None:
    try:
        async with asyncio.timeout(60):
            prepared = await platform.prepare(attempt.application)
    except PreparationNeedsUser as error:
        await repository.finish(
            attempt,
            PlatformResult(
                status=AttemptStatus.AWAITING_USER,
                reason=error.action.reason,
                action=error.action,
            ),
        )
        return
    except Exception:
        logger.exception(
            "Application preparation failed: dispatch_id=%s", attempt.dispatch_id
        )
        await repository.finish(
            attempt,
            PlatformResult(status=AttemptStatus.FAILED, reason="preparation_failed"),
        )
        return

    try:
        letter = getattr(prepared, "cover_letter", None)
        if letter is not None and not await repository.save_cover_letter(
            attempt, letter
        ):
            raise LeaseLost("Preparation can no longer be saved")
        if not await repository.mark_call_started(attempt):
            raise LeaseLost("Platform call is no longer allowed")
        try:
            async with asyncio.timeout(60):
                result = await prepared.send()
        except Exception:
            logger.exception(
                "Platform outcome is unknown: dispatch_id=%s", attempt.dispatch_id
            )
            result = PlatformResult(
                status=AttemptStatus.UNKNOWN,
                reason="platform_call_outcome_unknown",
            )

        if result.status == AttemptStatus.FAILED:
            result = PlatformResult(
                status=AttemptStatus.UNKNOWN,
                reason="platform_returned_failed_after_call_started",
            )

        if not await repository.finish(attempt, result):
            logger.warning(
                "Result not saved because claim expired: dispatch_id=%s",
                attempt.dispatch_id,
            )
    finally:
        try:
            async with asyncio.timeout(10):
                await prepared.close()
        except Exception:
            logger.exception(
                "Application resources cleanup failed: dispatch_id=%s",
                attempt.dispatch_id,
            )


async def run_claimed_attempt(
    repository: ApplicationsRepository,
    platform: Platform,
    attempt: ClaimedAttempt,
) -> None:
    execution = asyncio.create_task(execute_attempt(repository, platform, attempt))
    heartbeat = asyncio.create_task(keep_lease(repository, attempt))
    try:
        done, _ = await asyncio.wait(
            {execution, heartbeat}, return_when=asyncio.FIRST_COMPLETED
        )
        if heartbeat in done:
            await heartbeat
        await execution
    finally:
        execution.cancel()
        heartbeat.cancel()
        await asyncio.gather(execution, heartbeat, return_exceptions=True)


async def worker_loop(
    repository: ApplicationsRepository,
    platforms: Mapping[PlatformSource, Platform],
) -> None:
    while True:
        await repository.recover_expired()
        attempt = await repository.claim_next()
        if attempt is None:
            await asyncio.sleep(1)
            continue
        platform = platforms.get(attempt.application.source)
        if platform is None:
            await repository.finish(
                attempt,
                PlatformResult(
                    status=AttemptStatus.FAILED,
                    reason="platform_adapter_not_configured",
                ),
            )
            continue
        await run_claimed_attempt(repository, platform, attempt)
