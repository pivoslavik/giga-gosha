import asyncio


async def create_xvfb_process() -> asyncio.subprocess.Process:
    return await asyncio.create_subprocess_exec(
        "Xvfb",
        "-displayfd",
        "1",
        "-screen",
        "0",
        "1280x800x24",
        # Preserve the configured keymap after xkbcomp disconnects.
        "-noreset",
        "-nolisten",
        "tcp",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
