import asyncio
import logging
import re
import time
from collections import defaultdict, deque

import discord
from discord import app_commands
from discord.ext import commands

from bot.audit import record_event
from bot.database import connect
from bot.module_config import module_enabled

log = logging.getLogger("zentrix.security")
INVITE_RE = re.compile(r"(?:discord\.gg/|discord(?:app)?\.com/invite/)[\w-]+", re.IGNORECASE)
JOIN_WINDOW_SECONDS = 20
ALERT_COOLDOWN_SECONDS = 60


def init_security_db():
    with connect() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS security_config (
                guild_id INTEGER PRIMARY KEY,
                log_channel_id INTEGER,
                mention_limit INTEGER NOT NULL DEFAULT 5,
                block_invites INTEGER NOT NULL DEFAULT 1,
                raid_join_threshold INTEGER NOT NULL DEFAULT 8,
                updated_by INTEGER,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)


def get_security_config(guild_id: int):
    init_security_db()
    with connect() as db:
        row = db.execute(
            "SELECT log_channel_id, mention_limit, block_invites, raid_join_threshold "
            "FROM security_config WHERE guild_id=?",
            (guild_id,),
        ).fetchone()
    if row is None:
        return {
            "log_channel_id": None,
            "mention_limit": 5,
            "block_invites": 1,
            "raid_join_threshold": 8,
        }
    return row


def save_security_config(
    guild_id: int,
    actor_id: int,
    log_channel_id: int | None,
    mention_limit: int,
    block_invites: bool,
    raid_join_threshold: int,
):
    init_security_db()
    with connect() as db:
        db.execute("""
            INSERT INTO security_config(
                guild_id, log_channel_id, mention_limit, block_invites,
                raid_join_threshold, updated_by
            ) VALUES(?,?,?,?,?,?)
            ON CONFLICT(guild_id) DO UPDATE SET
                log_channel_id=excluded.log_channel_id,
                mention_limit=excluded.mention_limit,
                block_invites=excluded.block_invites,
                raid_join_threshold=excluded.raid_join_threshold,
                updated_by=excluded.updated_by,
                updated_at=CURRENT_TIMESTAMP
        """, (
            guild_id, log_channel_id, mention_limit, int(block_invites),
            raid_join_threshold, actor_id,
        ))


async def send_security_notice(guild: discord.Guild, title: str, description: str, color=None):
    if not module_enabled(guild.id, "notification_center"):
        return
    config = get_security_config(guild.id)
    channel_id = config["log_channel_id"]
    channel = guild.get_channel(int(channel_id)) if channel_id else None
    if not isinstance(channel, discord.TextChannel):
        return
    embed = discord.Embed(
        title=title[:250],
        description=description[:4000],
        color=color or discord.Color.orange(),
        timestamp=discord.utils.utcnow(),
    )
    embed.set_footer(text="ZENTRIX • Центр уведомлений")
    try:
        await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
    except (discord.Forbidden, discord.HTTPException):
        log.exception("Could not send security notification to guild %s", guild.id)


class Security(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.recent_joins = defaultdict(deque)
        self.raid_alerted_at = {}
        self.recent_messages = {}
        self.last_nuke_alert = {}

    async def notify(self, guild, title, description, color=None):
        await send_security_notice(guild, title, description, color)

    @app_commands.command(name="security_config", description="Настроить канал уведомлений и пороги защиты ZENTRIX")
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.describe(
        log_channel="Канал для уведомлений безопасности",
        mention_limit="Сколько упоминаний считать спамом (от 3 до 20)",
        block_invites="Удалять приглашения на Discord-серверы",
        raid_join_threshold="Порог входов для предупреждения о рейде (от 4 до 30)",
    )
    async def security_config(
        self,
        interaction: discord.Interaction,
        log_channel: discord.TextChannel,
        mention_limit: app_commands.Range[int, 3, 20] = 5,
        block_invites: bool = True,
        raid_join_threshold: app_commands.Range[int, 4, 30] = 8,
    ):
        if interaction.guild is None or not (
            interaction.user.guild_permissions.administrator
            or interaction.user.guild_permissions.manage_guild
        ):
            await interaction.response.send_message("Нужны права администратора или «Управлять сервером».", ephemeral=True)
            return
        bot_member = interaction.guild.me or interaction.guild.get_member(self.bot.user.id)
        if bot_member is None or not log_channel.permissions_for(bot_member).send_messages or not log_channel.permissions_for(bot_member).embed_links:
            await interaction.response.send_message("Боту нужны права отправки сообщений и встраивания ссылок в выбранный канал.", ephemeral=True)
            return
        save_security_config(
            interaction.guild.id,
            interaction.user.id,
            log_channel.id,
            mention_limit,
            block_invites,
            raid_join_threshold,
        )
        record_event(
            interaction.guild.id, interaction.user.id, None,
            "security_config_updated",
            f"Канал уведомлений: {log_channel.id}; лимит упоминаний: {mention_limit}; "
            f"фильтр приглашений: {block_invites}; порог рейда: {raid_join_threshold}",
        )
        await interaction.response.send_message(
            f"Настройки сохранены. Канал уведомлений: {log_channel.mention}. "
            "Включите нужные модули через /modules.",
            ephemeral=True,
        )

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.guild is None or message.author.bot:
            return
        if not module_enabled(message.guild.id, "automod_pro"):
            return
        if not isinstance(message.author, discord.Member):
            return
        perms = message.author.guild_permissions
        if perms.administrator or perms.manage_messages:
            return

        config = get_security_config(message.guild.id)
        if not config["log_channel_id"]:
            return
        reason = None
        if config["block_invites"] and INVITE_RE.search(message.content or ""):
            reason = "приглашение на Discord-сервер"
        elif len(message.mentions) >= int(config["mention_limit"]):
            reason = f"массовые упоминания ({len(message.mentions)})"
        else:
            normalized = " ".join((message.content or "").casefold().split())
            if normalized and len(normalized) >= 8:
                key = (message.guild.id, message.author.id)
                previous = self.recent_messages.get(key)
                now = time.monotonic()
                if previous and previous[0] == normalized and now - previous[1] <= 10:
                    reason = "повторяющееся сообщение"
                self.recent_messages[key] = (normalized, now)
                if len(self.recent_messages) > 2000:
                    cutoff = now - 30
                    self.recent_messages = {
                        item_key: value for item_key, value in self.recent_messages.items()
                        if value[1] >= cutoff
                    }

        if reason is None:
            return
        try:
            await message.delete()
        except (discord.Forbidden, discord.NotFound, discord.HTTPException):
            log.exception("AutoMod could not delete message %s", message.id)
            return
        record_event(
            message.guild.id, self.bot.user.id if self.bot.user else 0,
            message.author.id, "automod_message_removed",
            f"Причина: {reason}; канал: {message.channel.id}",
        )
        await self.notify(
            message.guild,
            "AutoMod Pro • сообщение удалено",
            f"Участник: {message.author.mention}\nКанал: {message.channel.mention}\nПричина: {reason}",
        )

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        guild = member.guild
        if not module_enabled(guild.id, "antiraid"):
            return
        now = time.monotonic()
        joins = self.recent_joins[guild.id]
        joins.append(now)
        while joins and now - joins[0] > JOIN_WINDOW_SECONDS:
            joins.popleft()
        config = get_security_config(guild.id)
        if not config["log_channel_id"]:
            return
        threshold = int(config["raid_join_threshold"])
        last_alert = self.raid_alerted_at.get(guild.id, 0)
        if len(joins) < threshold or now - last_alert < ALERT_COOLDOWN_SECONDS:
            return
        self.raid_alerted_at[guild.id] = now
        record_event(
            guild.id, self.bot.user.id if self.bot.user else 0, member.id,
            "antiraid_join_burst",
            f"{len(joins)} входов за последние {JOIN_WINDOW_SECONDS} секунд",
        )
        await self.notify(
            guild,
            "AntiRaid • подозрительная волна входов",
            f"За {JOIN_WINDOW_SECONDS} секунд присоединились {len(joins)} участников. "
            "Проверьте список участников и журнал аудита. Автоматические баны не выполняются.",
            discord.Color.red(),
        )

    async def _audit_actor(self, guild: discord.Guild, action, target_id: int):
        try:
            async for entry in guild.audit_logs(limit=8, action=action):
                target = entry.target
                if getattr(target, "id", None) == target_id:
                    return entry.user
        except (discord.Forbidden, discord.HTTPException):
            log.exception("Cannot read audit log for guild %s", guild.id)
        return None

    async def _check_destructive_action(self, guild, action, target, label):
        if not module_enabled(guild.id, "antinuke"):
            return
        config = get_security_config(guild.id)
        if not config["log_channel_id"]:
            return
        await asyncio.sleep(1.0)
        actor = await self._audit_actor(guild, action, target.id)
        if actor is None or (self.bot.user and actor.id == self.bot.user.id):
            return
        now = time.monotonic()
        key = (guild.id, action, target.id)
        if now - self.last_nuke_alert.get(key, 0) < 10:
            return
        self.last_nuke_alert[key] = now
        record_event(
            guild.id, actor.id, target.id, "antinuke_destructive_change",
            f"{label}; действие обнаружено в журнале аудита",
        )
        await self.notify(
            guild,
            "AntiNuke • обнаружено изменение сервера",
            f"Действие: {label}\nИнициатор: {actor.mention} ({actor.id})\n"
            f"Объект: {target.name} ({target.id})\n"
            "ZENTRIX отправил уведомление, но не удалял роли и не восстанавливал объекты автоматически.",
            discord.Color.red(),
        )

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel):
        await self._check_destructive_action(
            channel.guild, discord.AuditLogAction.channel_delete, channel, "Удаление канала"
        )

    @commands.Cog.listener()
    async def on_guild_role_delete(self, role):
        await self._check_destructive_action(
            role.guild, discord.AuditLogAction.role_delete, role, "Удаление роли"
        )


async def setup(bot: commands.Bot):
    init_security_db()
    await bot.add_cog(Security(bot))
