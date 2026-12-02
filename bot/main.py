import asyncio
import logging
import os

import aiohttp
import discord
import uvicorn
from discord.ext import commands, tasks
from dotenv import load_dotenv
from fastapi import FastAPI

load_dotenv()

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger("zentrix.bot")
health_app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


class ZentrixBot(commands.Bot):
    def __init__(self) -> None:
        intents = discord.Intents.default()
        intents.guilds = True
        # Required by AutoMod message inspection and AntiRaid member-join events.
        # Both privileged intents must also be enabled in the Discord Developer Portal.
        intents.message_content = True
        intents.members = True
        super().__init__(command_prefix="!", intents=intents)

    async def setup_hook(self) -> None:
        await self.load_extension("bot.applications")
        await self.load_extension("bot.tests")
        await self.load_extension("bot.audit")
        await self.load_extension("bot.modules")
        await self.load_extension("bot.moderation")
        await self.load_extension("bot.tickets")
        await self.load_extension("bot.server_setup")
        await self.load_extension("bot.personnel")
        await self.load_extension("bot.security")
        await self.load_extension("bot.role_menu")
        await self.load_extension("bot.analytics")
        await self.load_extension("bot.custom_commands")
        await self.load_extension("bot.backups")
        await self.tree.sync()
        logger.info("ZENTRIX commands and module controls synchronized.")

    async def on_ready(self) -> None:
        if self.user:
            logger.info("Logged in as %s (ID: %s)", self.user, self.user.id)
        # Remove temporary guild-scoped copies; keep one global command set.
        # This prevents duplicate entries after the initial fast guild sync.
        for guild in self.guilds:
            try:
                self.tree.clear_commands(guild=guild)
                await self.tree.sync(guild=guild)
                logger.info("Cleared guild-specific command overrides for %s (%s).", guild.name, guild.id)
            except Exception:
                logger.exception("Could not clear guild commands for %s (%s).", guild.name, guild.id)
        if os.getenv("BETTER_UPTIME_HEARTBEAT_URL") and not heartbeat_task.is_running():
            heartbeat_task.start()


bot = ZentrixBot()


@health_app.get("/health")
async def health_check() -> dict[str, object]:
    return {"status": "ok", "bot_ready": bot.is_ready()}


@tasks.loop(seconds=60)
async def heartbeat_task() -> None:
    heartbeat_url = os.getenv("BETTER_UPTIME_HEARTBEAT_URL")
    if not heartbeat_url:
        return
    try:
        timeout = aiohttp.ClientTimeout(total=10)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(heartbeat_url) as response:
                response.raise_for_status()
    except Exception:
        logger.exception("Better Uptime heartbeat request failed.")


@heartbeat_task.before_loop
async def before_heartbeat() -> None:
    await bot.wait_until_ready()


@bot.tree.command(name="ping", description="Check whether the ZENTRIX bot is online.")
async def ping(interaction: discord.Interaction) -> None:
    latency_ms = round(bot.latency * 1000)
    await interaction.response.send_message(
        f"ZENTRIX is online. Latency: {latency_ms} ms.",
        ephemeral=True,
    )


async def run_services() -> None:
    token = os.getenv("DISCORD_TOKEN")
    if not token:
        raise RuntimeError("DISCORD_TOKEN is not set. Add it to the bot host environment.")

    config = uvicorn.Config(
        health_app,
        host="0.0.0.0",
        port=int(os.getenv("PORT", "10000")),
        log_level="warning",
    )
    server = uvicorn.Server(config)
    bot_task = asyncio.create_task(bot.start(token))
    web_task = asyncio.create_task(server.serve())

    try:
        await asyncio.gather(bot_task, web_task)
    finally:
        server.should_exit = True
        if not bot.is_closed():
            await bot.close()


def main() -> None:
    asyncio.run(run_services())


if __name__ == "__main__":
    main()
