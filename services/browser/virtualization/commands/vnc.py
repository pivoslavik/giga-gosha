import asyncio


async def create_x11vnc_process(display: str) -> asyncio.subprocess.Process:
    return await asyncio.create_subprocess_exec(
        "x11vnc",
        "-norc",
        "-display",
        display,
        "-localhost",
        "-no6",
        "-autoport",
        "5900",
        "-nopw",
        "-forever",
        "-shared",
        "-noxdamage",
        "-nomodtweak",
        "-nolookup",
        "-input",
        "KMB",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
