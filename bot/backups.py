import io
import json
from datetime import datetime, timezone

import discord
from discord import app_commands
from discord.ext import commands

from bot.audit import record_event
from bot.database import connect
from bot.module_config import module_enabled


def init_backup_db():
    with connect() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS server_backups (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                created_by INTEGER NOT NULL,
                snapshot_json TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        db.execute("CREATE INDEX IF NOT EXISTS idx_server_backups_guild ON server_backups(guild_id, id DESC)")


def serialize_overwrites(overwrites):
    result = []
    for target, overwrite in overwrites.items():
        allow, deny = overwrite.pair()
        result.append({
            "target_type": "role" if isinstance(target, discord.Role) else "member",
            "target_id": target.id,
            "allow": allow.value,
            "deny": deny.value,
        })
    return result


def build_snapshot(guild: discord.Guild) -> dict:
    roles = []
    for role in guild.roles:
        if role.is_default() or role.managed:
            continue
        roles.append({
            "id": role.id,
            "name": role.name,
            "permissions": role.permissions.value,
            "color": role.color.value,
            "hoist": role.hoist,
            "mentionable": role.mentionable,
            "position": role.position,
        })

    channels = []
    for channel in guild.channels:
        item = {
            "id": channel.id,
            "name": channel.name,
            "type": channel.type.name,
            "position": channel.position,
            "category_id": channel.category_id,
            "overwrites": serialize_overwrites(channel.overwrites),
        }
        if isinstance(channel, (discord.TextChannel, discord.ForumChannel)):
            item.update({
                "topic": channel.topic,
                "nsfw": channel.nsfw,
                "slowmode_delay": channel.slowmode_delay,
            })
        if isinstance(channel, (discord.VoiceChannel, discord.StageChannel)):
            item.update({
                "bitrate": channel.bitrate,
                "user_limit": channel.user_limit,
            })
        channels.append(item)

    return {
        "format": "zentrix-server-backup",
        "version": 1,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "guild": {
            "id": guild.id,
            "name": guild.name,
            "description": guild.description,
            "verification_level": guild.verification_level.value,
            "explicit_content_filter": guild.explicit_content_filter.value,
            "default_notifications": guild.default_notifications.value,
        },
        "roles": roles,
        "channels": channels,
        "limitations": [
            "Messages, members, bans, integrations, and bot tokens are not included.",
            "Managed roles and @everyone are not recreated by this structural snapshot.",
            "Channel and role IDs are source-server identifiers and may change if recreated.",
            "This export is a reference snapshot; it does not automatically modify the server.",
        ],
    }


class BackupSystem(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        init_backup_db()

    def is_owner(self, interaction: discord.Interaction) -> bool:
        return bool(interaction.user.guild_permissions.administrator)

    async def get_backup(self, guild_id: int, backup_id: int):
        with connect() as db:
            return db.execute(
                "SELECT id, created_by, snapshot_json, created_at FROM server_backups WHERE guild_id=? AND id=?",
                (guild_id, backup_id),
            ).fetchone()

    @app_commands.command(name="backup_create", description="Создать резервную копию структуры сервера")
    async def backup_create(self, interaction: discord.Interaction):
        guild = interaction.guild
        if guild is None or not self.is_owner(interaction):
            await interaction.response.send_message("Создавать резервные копии может только администратор сервера.", ephemeral=True)
            return
        if not module_enabled(guild.id, "backup_system"):
            await interaction.response.send_message("Включите Backup System через /modules.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        snapshot = build_snapshot(guild)
        serialized = json.dumps(snapshot, ensure_ascii=False, separators=(",", ":"))
        with connect() as db:
            cursor = db.execute(
                "INSERT INTO server_backups(guild_id, created_by, snapshot_json) VALUES(?,?,?) RETURNING id",
                (guild.id, interaction.user.id, serialized),
            )
            backup_id = int(cursor.fetchone()["id"])
        record_event(guild.id, interaction.user.id, None, "server_backup_created", f"Резервная копия #{backup_id}")
        file = discord.File(
            io.BytesIO(json.dumps(snapshot, ensure_ascii=False, indent=2).encode("utf-8")),
            filename=f"zentrix-backup-{guild.id}-{backup_id}.json",
        )
        await interaction.followup.send(
            f"Резервная копия **#{backup_id}** создана и сохранена в базе данных. "
            "Скачайте JSON-файл и храните его отдельно.",
            file=file,
            ephemeral=True,
        )

    @app_commands.command(name="backup_list", description="Показать последние резервные копии сервера")
    async def backup_list(self, interaction: discord.Interaction):
        guild = interaction.guild
        if guild is None or not self.is_owner(interaction):
            await interaction.response.send_message("Просматривать резервные копии может только администратор сервера.", ephemeral=True)
            return
        if not module_enabled(guild.id, "backup_system"):
            await interaction.response.send_message("Backup System отключён администрацией.", ephemeral=True)
            return
        with connect() as db:
            rows = db.execute(
                "SELECT id, created_by, created_at FROM server_backups WHERE guild_id=? ORDER BY id DESC LIMIT 10",
                (guild.id,),
            ).fetchall()
        if not rows:
            await interaction.response.send_message("Резервных копий пока нет.", ephemeral=True)
            return
        lines = [
            f"**#{row['id']}** • {row['created_at']} • создал <@{row['created_by']}>"
            for row in rows
        ]
        embed = discord.Embed(
            title="ZENTRIX • Резервные копии",
            description="\n".join(lines),
            color=discord.Color.blurple(),
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="backup_export", description="Повторно скачать резервную копию по номеру")
    async def backup_export(self, interaction: discord.Interaction, backup_id: app_commands.Range[int, 1, 2147483647]):
        guild = interaction.guild
        if guild is None or not self.is_owner(interaction):
            await interaction.response.send_message("Экспортировать резервные копии может только администратор сервера.", ephemeral=True)
            return
        if not module_enabled(guild.id, "backup_system"):
            await interaction.response.send_message("Backup System отключён администрацией.", ephemeral=True)
            return
        row = await self.get_backup(guild.id, backup_id)
        if row is None:
            await interaction.response.send_message("Резервная копия не найдена.", ephemeral=True)
            return
        payload = json.loads(row["snapshot_json"])
        file = discord.File(
            io.BytesIO(json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")),
            filename=f"zentrix-backup-{guild.id}-{backup_id}.json",
        )
        await interaction.response.send_message(
            f"Экспорт резервной копии **#{backup_id}**.",
            file=file,
            ephemeral=True,
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(BackupSystem(bot))
