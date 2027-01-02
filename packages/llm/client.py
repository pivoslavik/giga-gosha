import asyncio
import json
from typing import TypeVar

from openai import AsyncOpenAI, DefaultAsyncHttpxClient, OpenAIError
from pydantic import BaseModel, ValidationError

Response = TypeVar("Response", bound=BaseModel)


class ModelUnavailable(RuntimeError):
    """The provider is unavailable or returned an unusable completion."""


class LLMClient:
    def __init__(self, *, base_url: str, model: str, api_key: str):
        self.model = model
        self._client = None
        if base_url and model and api_key:
            self._client = AsyncOpenAI(
                base_url=base_url,
                api_key=api_key,
                max_retries=0,
                http_client=DefaultAsyncHttpxClient(follow_redirects=False),
            )

    async def close(self) -> None:
        if self._client is not None:
            await self._client.close()

    async def generate_json(
        self,
        instructions: str,
        context: dict,
        response_type: type[Response],
        *,
        timeout: float
    ) -> Response:
        if self._client is None:
            raise ModelUnavailable("LLM credentials are not configured")
        try:
            async with asyncio.timeout(timeout):
                result = await self._client.chat.completions.create(
                    model=self.model,
                    response_format={"type": "json_object"},
                    messages=[
                        {"role": "system", "content": instructions},
                        {
                            "role": "user",
                            "content": json.dumps(context, ensure_ascii=False),
                        },
                    ],
                )
            if not result.choices or result.choices[0].finish_reason != "stop":
                raise ModelUnavailable("Incomplete completion")
            content = result.choices[0].message.content
            if not content or not content.strip():
                raise ModelUnavailable("Empty completion")
            return response_type.model_validate_json(content)
        except (OpenAIError, TimeoutError, ValidationError, AttributeError) as error:
            raise ModelUnavailable("Invalid or unavailable completion") from error
