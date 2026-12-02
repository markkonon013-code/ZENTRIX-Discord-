from datetime import datetime, timedelta, timezone

import discord
from discord import app_commands
from discord.ext import commands

from bot.database import connect
from bot.module_config import module_enabled


def init_analytics_db():
    with connect() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS daily_message_stats (
                guild_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                activity_date TEXT NOT NULL,
                message_count INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (guild_id, user_id, activity_date)
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS staff_analytics_roles (
                guild_id INTEGER NOT NULL,
                role_id INTEGER NOT NULL,
                PRIMARY KEY (guild_id, role_id)
            )
        """)


def configured_staff_roles(guild_id: int) -> set[int]:
    init_analytics_db()
    with connect() as db:
        rows = db.execute(
            "SELECT role_id FROM staff_analytics_roles WHERE guild_id=?",
            (guild_id,),
        ).fetchall()
    return {int(row["role_id"]) for row in rows}


def is_staff_member(member: discord.Member, role_ids: set[int]) -> bool:
    permissions = member.guild_permissions
    return bool(
        permissions.administrator
        or permissions.manage_guild
        or any(role.id in role_ids for role in member.roles)
    )


def record_message(guild_id: int, user_id: int, activity_date: str):
    with connect() as db:
        db.execute("""
            INSERT INTO daily_message_stats(guild_id, user_id, activity_date, message_count)
            VALUES(?,?,?,1)
            ON CONFLICT(guild_id, user_id, activity_date)
            DO UPDATE SET message_count=daily_message_stats.message_count + 1
        """, (guild_id, user_id, activity_date))


class Analytics(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        init_analytics_db()

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.guild is None or message.author.bot or not isinstance(message.author, discord.Member):
            return
        server_enabled = module_enabled(message.guild.id, "server_analytics")
        staff_enabled = module_enabled(message.guild.id, "staff_analytics")
        if not server_enabled and not staff_enabled:
            return
        if not server_enabled:
            role_ids = configured_staff_roles(message.guild.id)
            if not role_ids or not is_staff_member(message.author, role_ids):
                return
        day = datetime.now(timezone.utc).date().isoformat()
        record_message(message.guild.id, message.author.id, day)

    @app_commands.command(name="staff_analytics_config", description="Добавить роль персонала для статистики сотрудников")
    async def staff_analytics_config(self, interaction: discord.Interaction, role: discord.Role):
        guild = interaction.guild
        if guild is None or not (
            interaction.user.guild_permissions.administrator
            or interaction.user.guild_permissions.manage_guild
        ):
            await interaction.response.send_message("Нужны права администратора или «Управлять сервером».", ephemeral=True)
            return
        with connect() as db:
            db.execute(
                "INSERT INTO staff_analytics_roles(guild_id, role_id) VALUES(?,?) ON CONFLICT(guild_id, role_id) DO NOTHING",
                (guild.id, role.id),
            )
        await interaction.response.send_message(
            f"Роль {role.mention} добавлена в список персонала для аналитики.",
            ephemeral=True,
        )

    @app_commands.command(name="staff_analytics_role_remove", description="Убрать роль из списка персонала для аналитики")
    async def staff_analytics_role_remove(self, interaction: discord.Interaction, role: discord.Role):
        guild = interaction.guild
        if guild is None or not (
            interaction.user.guild_permissions.administrator
            or interaction.user.guild_permissions.manage_guild
        ):
            await interaction.response.send_message("Нужны права администратора или «Управлять сервером».", ephemeral=True)
            return
        with connect() as db:
            cursor = db.execute(
                "DELETE FROM staff_analytics_roles WHERE guild_id=? AND role_id=?",
                (guild.id, role.id),
            )
        await interaction.response.send_message(
            "Роль удалена из аналитики." if cursor.rowcount else "Эта роль не была настроена.",
            ephemeral=True,
        )

    @app_commands.command(name="staff_analytics", description="Показать активность персонала за 7 дней")
    async def staff_analytics(self, interaction: discord.Interaction):
        guild = interaction.guild
        if guild is None or not (
            interaction.user.guild_permissions.administrator
            or interaction.user.guild_permissions.manage_guild
        ):
            await interaction.response.send_message("Статистика персонала доступна администрации.", ephemeral=True)
            return
        if not module_enabled(guild.id, "staff_analytics"):
            await interaction.response.send_message("Включите Staff Analytics через /modules.", ephemeral=True)
            return
        role_ids = configured_staff_roles(guild.id)
        if not role_ids:
            await interaction.response.send_message("Сначала настройте роли командой /staff_analytics_config.", ephemeral=True)
            return
        since = (datetime.now(timezone.utc).date() - timedelta(days=6)).isoformat()
        with connect() as db:
            rows = db.execute(
                "SELECT user_id, SUM(message_count) AS total FROM daily_message_stats "
                "WHERE guild_id=? AND activity_date>=? GROUP BY user_id ORDER BY total DESC LIMIT 30",
                (guild.id, since),
            ).fetchall()
        lines = []
        for row in rows:
            member = guild.get_member(int(row["user_id"]))
            if member and is_staff_member(member, role_ids):
                lines.append(f"{member.mention} — **{int(row['total'])}** сообщений")
            if len(lines) >= 10:
                break
        embed = discord.Embed(
            title="ZENTRIX • Активность персонала",
            description="\n".join(lines) if lines else "За последние 7 дней статистики пока нет.",
            color=discord.Color.blurple(),
        )
        embed.set_footer(text="Учитываются сообщения; голосовая активность пока не включена.")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="server_analytics", description="Показать статистику Discord-сервера")
    async def server_analytics(self, interaction: discord.Interaction):
        guild = interaction.guild
        if guild is None or not (
            interaction.user.guild_permissions.administrator
            or interaction.user.guild_permissions.manage_guild
        ):
            await interaction.response.send_message("Статистика сервера доступна администрации.", ephemeral=True)
            return
        if not module_enabled(guild.id, "server_analytics"):
            await interaction.response.send_message("Включите Server Analytics через /modules.", ephemeral=True)
            return
        since = (datetime.now(timezone.utc).date() - timedelta(days=6)).isoformat()
        with connect() as db:
            row = db.execute(
                "SELECT COALESCE(SUM(message_count), 0) AS messages, "
                "COUNT(DISTINCT user_id) AS active_users FROM daily_message_stats "
                "WHERE guild_id=? AND activity_date>=?",
                (guild.id, since),
            ).fetchone()
        bots = sum(1 for member in guild.members if member.bot)
        embed = discord.Embed(title=f"ZENTRIX • Аналитика {guild.name}", color=discord.Color.blurple())
        embed.add_field(name="Участники", value=str(guild.member_count or len(guild.members)))
        embed.add_field(name="Боты", value=str(bots))
        embed.add_field(name="Каналы", value=str(len(guild.channels)))
        embed.add_field(name="Роли", value=str(max(0, len(guild.roles) - 1)))
        embed.add_field(name="Сообщения за 7 дней", value=str(int(row["messages"] or 0)), inline=True)
        embed.add_field(name="Активные участники", value=str(int(row["active_users"] or 0)), inline=True)
        embed.set_footer(text="Статистика сообщений накапливается после включения модуля.")
        await interaction.response.send_message(embed=embed, ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(Analytics(bot))
