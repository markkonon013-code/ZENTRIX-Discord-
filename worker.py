from __future__ import annotations

import asyncio
import logging
import os

from vk_bot.longpoll import create_vk_bot_from_env


logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("zentrix.worker")


async def main() -> None:
    bot = create_vk_bot_from_env()
    if bot is None:
        raise RuntimeError(
            "VK Worker is not configured. Set VK_GROUP_TOKEN and VK_GROUP_ID."
        )

    logger.info("Starting dedicated ZENTRIX VK Long Poll Worker.")
    await bot.run()


if __name__ == "__main__":
    asyncio.run(main())
