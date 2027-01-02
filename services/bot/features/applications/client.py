from typing import TypeVar
from uuid import UUID

from aiohttp import ClientError, ClientSession, ClientTimeout
from pydantic import BaseModel

from packages.applications.models import (
    ApplicationState,
    CreateApplicationRequest,
    CreateApplicationResponse,
    DispatchRequest,
    DispatchResponse,
)

from services.bot.backend.applications.dispatch import DispatchRejected

ResponseModel = TypeVar("ResponseModel", bound=BaseModel)


class ApplicationsUnavailable(RuntimeError):
    pass


class ApplicationNotFound(DispatchRejected):
    pass


class DispatchConflict(DispatchRejected):
    pass


class ApplicationsClient:
    def __init__(self, session: ClientSession, url: str, token: str):
        self.session = session
        self.url = url.rstrip("/")
        self.token = token

    async def _request(
        self,
        method: str,
        path: str,
        response_model: type[ResponseModel],
        *,
        payload: BaseModel | None = None,
        params: dict[str, str] | None = None,
    ) -> ResponseModel:
        try:
            async with self.session.request(
                method,
                self.url + path,
                headers={"Authorization": f"Bearer {self.token}"},
                json=payload.model_dump(mode="json") if payload is not None else None,
                params=params,
                timeout=ClientTimeout(total=5),
                allow_redirects=False,
            ) as response:
                if response.status == 404:
                    raise ApplicationNotFound("Отклик не найден")
                if response.status == 409:
                    raise DispatchConflict(
                        "Сейчас этот отклик нельзя поставить в очередь"
                    )
                if not 200 <= response.status < 300:
                    raise ApplicationsUnavailable("Сервис откликов недоступен")
                return response_model.model_validate(await response.json())
        except (ClientError, TimeoutError, ValueError) as error:
            raise ApplicationsUnavailable("Сервис откликов недоступен") from error

    async def create(
        self,
        request: CreateApplicationRequest,
    ) -> CreateApplicationResponse:
        return await self._request(
            "POST",
            "/applications",
            CreateApplicationResponse,
            payload=request,
        )

    async def dispatch(
        self,
        application_id: UUID,
        request: DispatchRequest,
    ) -> DispatchResponse:
        return await self._request(
            "POST",
            f"/applications/{application_id}/dispatch",
            DispatchResponse,
            payload=request,
        )

    async def state(
        self,
        application_id: UUID,
        telegram_id: int,
    ) -> ApplicationState:
        return await self._request(
            "GET",
            f"/applications/{application_id}",
            ApplicationState,
            params={"telegram_id": str(telegram_id)},
        )

    async def check(self, application_id: UUID, telegram_id: int) -> ApplicationState:
        return await self._request(
            "POST",
            f"/applications/{application_id}/check",
            ApplicationState,
            params={"telegram_id": str(telegram_id)},
        )
