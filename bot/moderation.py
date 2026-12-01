from datetime import timedelta

import discord
from discord import app_commands
from discord.ext import commands

from bot.audit import record_event
from bot.database import connect
from bot.module_config import module_enabled

MAX_TIMEOUT_MINUTES = 28 * 24 * 60


def init_moderation_db():
    with connect() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS moderation_warnings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                moderator_id INTEGER NOT NULL,
                reason TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        db.execute(
            "CREATE INDEX IF NOT EXISTS idx_mod_warnings_user "
            "ON moderation_warnings(guild_id, user_id, id DESC)"
        )


def is_moderator(interaction: discord.Interaction) -> bool:
    permissions = interaction.user.guild_permissions
    return bool(
        permissions.administrator
        or permissions.manage_guild
        or permissions.moderate_members
        or permissions.kick_members
        or permissions.ban_members
    )


def can_act_on(interaction: discord.Interaction, member: discord.Member) -> bool:
    if interaction.guild is None or not isinstance(interaction.user, discord.Member):
        return False
    if member.id == interaction.user.id or member.id == interaction.client.user.id:
        return False
    if member == interaction.guild.owner:
        return False
    if interaction.user.id != interaction.guild.owner_id:
        if member.top_role >= interaction.user.top_role:
            return False
    bot_member = interaction.guild.me
    if bot_member is None or member.top_role >= bot_member.top_role:
        return False
    return True


class Moderation(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        init_moderation_db()

    async def guard(self, interaction: discord.Interaction, permission: str) -> bool:
        if interaction.guild_id is None or interaction.guild is None:
            await interaction.response.send_message(
                "Эта команда доступна только на сервере.", ephemeral=True
            )
            return False
        if not module_enabled(interaction.guild_id, "moderation"):
            await interaction.response.send_message(
                "Модуль модерации отключён. Администратор может включить его через /modules.",
                ephemeral=True,
            )
            return False
        if not getattr(interaction.user.guild_permissions, permission, False):
            await interaction.response.send_message(
                "Недостаточно прав для этой команды.", ephemeral=True
            )
            return False
        return True

    @app_commands.command(name="warn", description="Выдать участнику предупреждение")
    @app_commands.describe(member="Участник", reason="Причина предупреждения")
    async def warn(
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        reason: app_commands.Range[str, 1, 400],
    ):
        if not await self.guard(interaction, "manage_messages"):
            return
        if not can_act_on(interaction, member):
            await interaction.response.send_message(
                "Нельзя выдать предупреждение этому участнику из-за иерархии ролей или выбора цели.",
                ephemeral=True,
            )
            return
        with connect() as db:
            cursor = db.execute(
                "INSERT INTO moderation_warnings(guild_id,user_id,moderator_id,reason) "
                "VALUES(?,?,?,?) RETURNING id",
                (interaction.guild_id, member.id, interaction.user.id, reason),
            )
            warning_id = int(cursor.fetchone()["id"])
        record_event(
            interaction.guild_id, interaction.user.id, member.id,
            "moderation_warn", f"Предупреждение #{warning_id}: {reason}",
        )
        try:
            await member.send(
                f"На сервере **{interaction.guild.name}** вам выдано предупреждение.\nПричина: {reason}"
            )
        except discord.Forbidden:
            pass
        await interaction.response.send_message(
            f"Предупреждение **#{warning_id}** выдано {member.mention}. Причина: {reason}",
            ephemeral=True,
        )

    @app_commands.command(name="warnings", description="Показать предупреждения участника")
    async def warnings(self, interaction: discord.Interaction, member: discord.Member):
        if not await self.guard(interaction, "manage_messages"):
            return
        with connect() as db:
            rows = db.execute(
                "SELECT id, moderator_id, reason, created_at FROM moderation_warnings "
                "WHERE guild_id=? AND user_id=? ORDER BY id DESC LIMIT 10",
                (interaction.guild_id, member.id),
            ).fetchall()
        if not rows:
            await interaction.response.send_message(
                f"У {member.mention} нет сохранённых предупреждений.", ephemeral=True
            )
            return
        lines = [
            f"**#{row['id']}** • <@{row['moderator_id']}> • {row['created_at']}\n{row['reason']}"
            for row in rows
        ]
        embed = discord.Embed(
            title=f"Предупреждения: {member}",
            description="\n\n".join(lines)[:4000],
            color=discord.Color.orange(),
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="timeout", description="Временно ограничить участнику отправку сообщений")
    @app_commands.describe(member="Участник", minutes="Длительность от 1 до 40320 минут", reason="Причина")
    async def timeout(
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        minutes: app_commands.Range[int, 1, MAX_TIMEOUT_MINUTES],
        reason: app_commands.Range[str, 1, 400],
    ):
        if not await self.guard(interaction, "moderate_members"):
            return
        if not can_act_on(interaction, member):
            await interaction.response.send_message(
                "Нельзя применить тайм-аут к этому участнику из-за иерархии ролей или выбора цели.",
                ephemeral=True,
            )
            return
        try:
            await member.timeout(
                discord.utils.utcnow() + timedelta(minutes=minutes),
                reason=f"{interaction.user}: {reason}",
            )
        except discord.Forbidden:
            await interaction.response.send_message(
                "Discord не разрешил действие. Проверьте право Moderate Members и иерархию ролей.",
                ephemeral=True,
            )
            return
        record_event(
            interaction.guild_id, interaction.user.id, member.id,
            "moderation_timeout", f"{minutes} мин.; {reason}",
        )
        await interaction.response.send_message(
            f"Тайм-аут для {member.mention} установлен на {minutes} мин. Причина: {reason}",
            ephemeral=True,
        )

    @app_commands.command(name="untimeout", description="Снять тайм-аут с участника")
    async def untimeout(
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        reason: app_commands.Range[str, 1, 400] = "Не указана",
    ):
        if not await self.guard(interaction, "moderate_members"):
            return
        if not can_act_on(interaction, member):
            await interaction.response.send_message(
                "Нельзя снять тайм-аут с этого участника из-за иерархии ролей.",
                ephemeral=True,
            )
            return
        try:
            await member.timeout(None, reason=f"{interaction.user}: {reason}")
        except discord.Forbidden:
            await interaction.response.send_message("Discord запретил выполнить действие.", ephemeral=True)
            return
        record_event(
            interaction.guild_id, interaction.user.id, member.id,
            "moderation_untimeout", reason,
        )
        await interaction.response.send_message(
            f"Тайм-аут снят с {member.mention}.", ephemeral=True
        )

    @app_commands.command(name="kick", description="Удалить участника с сервера")
    async def kick(
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        reason: app_commands.Range[str, 1, 400],
    ):
        if not await self.guard(interaction, "kick_members"):
            return
        if not can_act_on(interaction, member):
            await interaction.response.send_message(
                "Нельзя исключить этого участника из-за иерархии ролей или выбора цели.",
                ephemeral=True,
            )
            return
        try:
            await member.kick(reason=f"{interaction.user}: {reason}")
        except discord.Forbidden:
            await interaction.response.send_message(
                "Discord запретил действие. Проверьте право Kick Members и иерархию ролей.",
                ephemeral=True,
            )
            return
        record_event(
            interaction.guild_id, interaction.user.id, member.id,
            "moderation_kick", reason,
        )
        await interaction.response.send_message(
            f"{member} исключён с сервера. Причина: {reason}", ephemeral=True
        )

    @app_commands.command(name="ban", description="Заблокировать участника на сервере")
    async def ban(
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        reason: app_commands.Range[str, 1, 400],
    ):
        if not await self.guard(interaction, "ban_members"):
            return
        if not can_act_on(interaction, member):
            await interaction.response.send_message(
                "Нельзя заблокировать этого участника из-за иерархии ролей или выбора цели.",
                ephemeral=True,
            )
            return
        try:
            await interaction.guild.ban(member, reason=f"{interaction.user}: {reason}", delete_message_seconds=0)
        except discord.Forbidden:
            await interaction.response.send_message(
                "Discord запретил действие. Проверьте право Ban Members и иерархию ролей.",
                ephemeral=True,
            )
            return
        record_event(
            interaction.guild_id, interaction.user.id, member.id,
            "moderation_ban", reason,
        )
        await interaction.response.send_message(
            f"{member} заблокирован на сервере. Причина: {reason}", ephemeral=True
        )


async def setup(bot):
    await bot.add_cog(Moderation(bot))
