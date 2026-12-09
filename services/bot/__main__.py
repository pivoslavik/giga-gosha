import asyncio

from packages.runtime.health import serve_health
from .config import BotConfig

if __name__ == "__main__":
    config = BotConfig()
    if config.token.get_secret_value():
        from .runtime import run

        asyncio.run(run(config))
    else:
        serve_health("bot")
