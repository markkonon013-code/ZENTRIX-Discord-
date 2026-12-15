from __future__ import annotations

import asyncio
import logging
import os

from vk_bot.longpoll import create_vk_bot_from_env


def configure_logging() -> None:
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )


async def main() -> None:
    configure_logging()
    logger = logging.getLogger("zentrix.worker")

    bot = create_vk_bot_from_env()
    if bot is None:
        raise RuntimeError(
            "VK Worker is not configured. Set VK_GROUP_TOKEN and VK_GROUP_ID."
        )

    logger.info("Starting ZENTRIX VK Long Poll worker (community_id=%s).", bot.group_id)
    await bot.run()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logging.getLogger("zentrix.worker").info("ZENTRIX worker stopped.")
