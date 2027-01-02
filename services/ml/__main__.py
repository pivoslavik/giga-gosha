import logging

from aiohttp import web

from .runtime import create_app

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    web.run_app(create_app(), port=8080, access_log=None)
