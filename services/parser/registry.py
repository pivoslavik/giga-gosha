from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterator, Mapping

from aiohttp import ClientSession

from packages.platforms import PlatformSource
from .config import ParserConfig
from .parsers import HabrParser, HHParser, VacancyParser

ParserFactory = Callable[
    [ClientSession, ParserConfig, asyncio.Semaphore], VacancyParser
]


class ParserRegistry(Mapping[PlatformSource, VacancyParser]):
    """Registry of platform adapters, independent from the collection pipeline."""

    def __init__(self) -> None:
        self._parsers: dict[PlatformSource, VacancyParser] = {}

    def register(self, parser: VacancyParser) -> None:
        if parser.source in self._parsers:
            raise ValueError(
                f"Parser for {parser.source.value!r} is already registered"
            )
        self._parsers[parser.source] = parser

    def __getitem__(self, key: PlatformSource) -> VacancyParser:
        return self._parsers[key]

    def __iter__(self) -> Iterator[PlatformSource]:
        return iter(self._parsers)

    def __len__(self) -> int:
        return len(self._parsers)

    @classmethod
    def create(cls, session: ClientSession, config: ParserConfig) -> "ParserRegistry":
        registry = cls()
        request_semaphore = asyncio.Semaphore(config.max_concurrent_requests)
        factories: tuple[ParserFactory, ...] = (HHParser, HabrParser)
        for factory in factories:
            registry.register(factory(session, config, request_semaphore))
        return registry
