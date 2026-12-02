import re

import discord
from discord import app_commands
from discord.ext import commands

from bot.audit import record_event
from bot.database import connect
from bot.module_config import module_enabled

COMMAND_NAME_RE = re.compile(r"^[a-z0-9_-]{1,32}$")


def init_custom_commands_db():
    with connect() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS custom_commands (
                guild_id INTEGER NOT NULL,
                command_name TEXT NOT NULL,
                response_text TEXT NOT NULL,
                created_by INTEGER NOT NULL,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (guild_id, command_name)
            )
        """)


class CustomCommands(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        init_custom_commands_db()

    def is_manager(self, interaction: discord.Interaction) -> bool:
        permissions = interaction.user.guild_permissions
        return bool(permissions.administrator or permissions.manage_guild)

    @app_commands.command(name="custom_command_add", description="Создать пользовательскую текстовую команду")
    @app_commands.describe(name="Имя команды без пробелов", response="Текст ответа (до 1500 символов)")
    async def custom_command_add(
        self,
        interaction: discord.Interaction,
        name: app_commands.Range[str, 1, 32],
        response: app_commands.Range[str, 1, 1500],
    ):
        guild = interaction.guild
        command_name = str(name).strip().lower()
        if guild is None or not self.is_manager(interaction):
            await interaction.response.send_message("Нужны права администратора или «Управлять сервером».", ephemeral=True)
            return
        if not module_enabled(guild.id, "custom_commands"):
            await interaction.response.send_message("Включите Custom Commands через /modules.", ephemeral=True)
            return
        if not COMMAND_NAME_RE.fullmatch(command_name):
            await interaction.response.send_message("Имя может содержать только латинские буквы, цифры, дефис и подчёркивание.", ephemeral=True)
            return
        with connect() as db:
            db.execute("""
                INSERT INTO custom_commands(guild_id, command_name, response_text, created_by)
                VALUES(?,?,?,?)
                ON CONFLICT(guild_id, command_name) DO UPDATE SET
                    response_text=excluded.response_text,
                    created_by=excluded.created_by,
                    updated_at=CURRENT_TIMESTAMP
            """, (guild.id, command_name, str(response), interaction.user.id))
        record_event(guild.id, interaction.user.id, None, "custom_command_saved", f"Команда !{command_name}")
        await interaction.response.send_message(f"Команда !{command_name} сохранена.", ephemeral=True)

    @app_commands.command(name="custom_command_remove", description="Удалить пользовательскую команду")
    async def custom_command_remove(self, interaction: discord.Interaction, name: app_commands.Range[str, 1, 32]):
        guild = interaction.guild
        command_name = str(name).strip().lower()
        if guild is None or not self.is_manager(interaction):
            await interaction.response.send_message("Нужны права администратора или «Управлять сервером».", ephemeral=True)
            return
        with connect() as db:
            cursor = db.execute(
                "DELETE FROM custom_commands WHERE guild_id=? AND command_name=?",
                (guild.id, command_name),
            )
        if cursor.rowcount:
            record_event(guild.id, interaction.user.id, None, "custom_command_removed", f"Команда !{command_name}")
            await interaction.response.send_message(f"Команда !{command_name} удалена.", ephemeral=True)
        else:
            await interaction.response.send_message("Такая команда не найдена.", ephemeral=True)

    @app_commands.command(name="custom_command_list", description="Показать пользовательские команды сервера")
    async def custom_command_list(self, interaction: discord.Interaction):
        guild = interaction.guild
        if guild is None:
            await interaction.response.send_message("Команда доступна только на сервере.", ephemeral=True)
            return
        if not module_enabled(guild.id, "custom_commands"):
            await interaction.response.send_message("Custom Commands отключён администрацией.", ephemeral=True)
            return
        with connect() as db:
            rows = db.execute(
                "SELECT command_name FROM custom_commands WHERE guild_id=? ORDER BY command_name LIMIT 50",
                (guild.id,),
            ).fetchall()
        names = [f"!{row['command_name']}" for row in rows]
        await interaction.response.send_message(
            "Пользовательские команды:\n" + ("\n".join(names) if names else "Пока нет команд."),
            ephemeral=True,
        )

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.guild is None or message.author.bot or not message.content:
            return
        if not module_enabled(message.guild.id, "custom_commands"):
            return
        parts = message.content.strip().split(maxsplit=1)
        if not parts or not parts[0].startswith("!"):
            return
        command_name = parts[0][1:].lower()
        if not COMMAND_NAME_RE.fullmatch(command_name):
            return
        with connect() as db:
            row = db.execute(
                "SELECT response_text FROM custom_commands WHERE guild_id=? AND command_name=?",
                (message.guild.id, command_name),
            ).fetchone()
        if row is None:
            return
        await message.channel.send(
            str(row["response_text"])[:1900],
            allowed_mentions=discord.AllowedMentions.none(),
            reference=message,
            mention_author=False,
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(CustomCommands(bot))
