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
    enabled = os.getenv("ZENTRIX_WORKER_ENABLED", "false").strip().casefold()
    if enabled not in {"1", "true", "yes", "on"}:
        logger.warning(
            "ZENTRIX Worker is disabled. Set ZENTRIX_WORKER_ENABLED=true "
            "after configuring the Web Service to avoid duplicate VK Long Poll."
        )
        return

    bot = create_vk_bot_from_env()
    if bot is None:
        raise RuntimeError(
            "VK Worker is not configured. Set VK_GROUP_TOKEN and VK_GROUP_ID."
        )

    logger.info("Starting dedicated ZENTRIX VK Long Poll Worker.")
    await bot.run()


if __name__ == "__main__":
    asyncio.run(main())
