import logging
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import discord\nfrom bot.database import connect
from discord import app_commands
from discord.ext import commands

log = logging.getLogger("zentrix.audit")


mport logging
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import discord\nfrom bot.database import connect
from discord import app_commands
from discord.ext import commands

log = logging.getLogger("zentrix.audit")


def connect():
    path = Path(os.getenv("DATABASE_PATH", "./data/zentrix.sqlite3"))
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    return db


def init_audit_table():
    with connect() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS audit_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                actor_id INTEGER NOT NULL,
                subject_id INTEGER,
                event_type TEXT NOT NULL,
                details TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        db.execute("CREATE INDEX IF NOT EXISTS idx_audit_guild_created ON audit_events(guild_id, id DESC)")
        db.execute("CREATE INDEX IF NOT EXISTS idx_audit_subject ON audit_events(guild_id, subject_id, id DESC)")


def record_event(guild_id: int, actor_id: int, subject_id: int | None, event_type: str, details: str = ""):
    try:
        init_audit_table()
        with connect() as db:
            db.execute(
                "INSERT INTO audit_events(guild_id,actor_id,subject_id,event_type,details) VALUES(?,?,?,?,?)",
                (guild_id, actor_id, subject_id, event_type[:80], details[:500]),
            )
    except Exception:
        log.exception("Failed to write audit event: %s", event_type)


def is_staff(interaction: discord.Interaction) -> bool:
    permissions = interaction.user.guild_permissions
    return bool(permissions.administrator or permissions.manage_guild)


class Audit(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        init_audit_table()

    @app_commands.command(name="audit_log", description="Показать последние действия по заявкам и тестам")
    @app_commands.describe(limit="Количество записей от 1 до 15")
    async def audit_log(self, interaction: discord.Interaction, limit: app_commands.Range[int, 1, 15] = 10):
        if interaction.guild_id is None or not is_staff(interaction):
            await interaction.response.send_message("Команда доступна только администрации сервера.", ephemeral=True)
            return
        with connect() as db:
            rows = db.execute(
                "SELECT actor_id, subject_id, event_type, details, created_at "
                "FROM audit_events WHERE guild_id=? ORDER BY id DESC LIMIT ?",
                (interaction.guild_id, limit),
            ).fetchall()
        if not rows:
            await interaction.response.send_message("Записей пока нет.", ephemeral=True)
            return
        lines = []
        for row in rows:
            subject = f" → <@{row['subject_id']}>" if row["subject_id"] else ""
            detail = f" — {row['details'][:140]}" if row["details"] else ""
            created = datetime.strptime(row["created_at"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
            lines.append(
                f"**{row['event_type']}** • <@{row['actor_id']}>{subject}{detail}\n"
                f"<t:{int(created.timestamp())}:R>"
            )
        embed = discord.Embed(title="Журнал действий ZENTRIX", description="\n\n".join(lines), color=discord.Color.dark_teal())
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="candidate_history", description="Показать историю заявок и тестов кандидата")
    async def candidate_history(self, interaction: discord.Interaction, candidate: discord.Member):
        if interaction.guild_id is None or not is_staff(interaction):
            await interaction.response.send_message("Команда доступна только администрации сервера.", ephemeral=True)
            return
        with connect() as db:
            applications = db.execute(
                "SELECT id, position, status, created_at FROM applications "
                "WHERE guild_id=? AND user_id=? ORDER BY id DESC LIMIT 8",
                (interaction.guild_id, candidate.id),
            ).fetchall()
            tests = db.execute(
                "SELECT id, position, status, score, total, started_at FROM test_attempts "
                "WHERE guild_id=? AND user_id=? ORDER BY id DESC LIMIT 8",
                (interaction.guild_id, candidate.id),
            ).fetchall()
        embed = discord.Embed(
            title=f"История кандидата: {candidate}",
            color=discord.Color.blurple(),
        )
        app_lines = [
            f"#{row['id']} • {row['position']} • **{row['status']}** • {row['created_at']}"
            for row in applications
        ]
        test_lines = [
            f"#{row['id']} • {row['position']} • **{row['status']}** • "
            f"{row['score'] if row['score'] is not None else '—'}/{row['total']} • {row['started_at']}"
            for row in tests
        ]
        embed.add_field(name="Заявки", value=("\n".join(app_lines) or "Нет заявок")[:1000], inline=False)
        embed.add_field(name="Тесты", value=("\n".join(test_lines) or "Нет тестов")[:1000], inline=False)
        await interaction.response.send_message(embed=embed, ephemeral=True)


async def setup(bot):
    await bot.add_cog(Audit(bot))
