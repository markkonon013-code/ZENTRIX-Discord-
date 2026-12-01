import logging
import os

import discord
from discord.ext import commands
from dotenv import load_dotenv

load_dotenv()

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger("zentrix.bot")


class ZentrixBot(commands.Bot):
    def __init__(self) -> None:
        intents = discord.Intents.default()
        intents.guilds = True
        super().__init__(command_prefix="!", intents=intents)

    async def setup_hook(self) -> None:
        await self.load_extension("bot.applications")
        await self.load_extension("bot.tests")
        await self.load_extension("bot.audit")
        await self.tree.sync()
        logger.info("Application, testing, and audit commands synchronized.")

    async def on_ready(self) -> None:
        if self.user:
            logger.info("Logged in as %s (ID: %s)", self.user, self.user.id)


bot = ZentrixBot()


@bot.tree.command(name="ping", description="Check whether the ZENTRIX bot is online.")
async def ping(interaction: discord.Interaction) -> None:
    latency_ms = round(bot.latency * 1000)
    await interaction.response.send_message(
        f"ZENTRIX is online. Latency: {latency_ms} ms.",
        ephemeral=True,
    )


def main() -> None:
    token = os.getenv("DISCORD_TOKEN")
    if not token:
        raise RuntimeError("DISCORD_TOKEN is not set. Add it to the worker environment.")
    bot.run(token, log_handler=None)


if __name__ == "__main__":
    main()
