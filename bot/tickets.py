import io
import logging
import re

import discord
from discord import app_commands
from discord.ext import commands, tasks

from bot.audit import record_event
from bot.database import connect
from bot.module_config import set_module_enabled

log = logging.getLogger("zentrix.tickets")


def init_tickets():
    with connect() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS ticket_config (
                guild_id INTEGER PRIMARY KEY,
                category_id INTEGER,
                staff_role_id INTEGER,
                panel_channel_id INTEGER,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS tickets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                channel_id INTEGER NOT NULL UNIQUE,
                opener_id INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'open',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                closed_at TEXT,
                closed_by INTEGER
            )
        """)
        db.execute("CREATE INDEX IF NOT EXISTS idx_tickets_guild_opener ON tickets(guild_id, opener_id, id DESC)")
        db.execute("""
            CREATE TABLE IF NOT EXISTS ticket_claims (
                ticket_id INTEGER PRIMARY KEY,
                claimed_by INTEGER NOT NULL,
                claimed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS ticket_pro_config (
                guild_id INTEGER PRIMARY KEY,
                transcript_channel_id INTEGER,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)

        db.execute("""
            CREATE TABLE IF NOT EXISTS ticket_actions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                ticket_id INTEGER NOT NULL,
                action TEXT NOT NULL,
                actor_id INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                processed_at TEXT,
                error TEXT
            )
        """)



def queue_ticket_action(guild_id: int, ticket_id: int, action: str, actor_id: int) -> int:
    if action not in {"claim", "close"}:
        raise ValueError("Unsupported ticket action")
    init_tickets()
    with connect() as db:
        cursor = db.execute(
            "INSERT INTO ticket_actions(guild_id,ticket_id,action,actor_id) VALUES(?,?,?,?) RETURNING id",
            (guild_id, ticket_id, action, actor_id),
        )
        return int(cursor.fetchone()["id"])


def get_config(guild_id: int):
    with connect() as db:
        return db.execute(
            "SELECT category_id, staff_role_id FROM ticket_config WHERE guild_id=?",
            (guild_id,),
        ).fetchone()


def get_open_ticket(guild_id: int, opener_id: int):
    with connect() as db:
        return db.execute(
            "SELECT id, channel_id FROM tickets WHERE guild_id=? AND opener_id=? AND status='open' ORDER BY id DESC LIMIT 1",
            (guild_id, opener_id),
        ).fetchone()


def get_ticket_pro_config(guild_id: int):
    with connect() as db:
        return db.execute(
            "SELECT transcript_channel_id FROM ticket_pro_config WHERE guild_id=?",
            (guild_id,),
        ).fetchone()


async def send_ticket_transcript(channel: discord.TextChannel, ticket_id: int, transcript_channel_id: int | None):
    if not transcript_channel_id:
        return
    target = channel.guild.get_channel(int(transcript_channel_id))
    if not isinstance(target, discord.TextChannel):
        return
    lines = [
        f"ZENTRIX ticket #{ticket_id}",
        f"Server: {channel.guild.name} ({channel.guild.id})",
        f"Channel: {channel.name} ({channel.id})",
        "Transcript includes at most the latest 100 messages.",
        "",
    ]
    async for message in channel.history(limit=100, oldest_first=True):
        stamp = message.created_at.strftime("%Y-%m-%d %H:%M:%S UTC")
        body = (message.content or "").replace("\n", " ")[:1200]
        attachments = " ".join(attachment.url for attachment in message.attachments)
        lines.append(f"[{stamp}] {message.author} ({message.author.id}): {body}")
        if attachments:
            lines.append(f"  Attachments: {attachments}")
        if message.embeds:
            lines.append(f"  Embeds: {len(message.embeds)}")
    payload = "\n".join(lines).encode("utf-8", errors="replace")
    file = discord.File(io.BytesIO(payload), filename=f"ticket-{ticket_id}-transcript.txt")
    await target.send(
        content=f"Транскрипт обращения #{ticket_id} из {channel.mention}.",
        file=file,
        allowed_mentions=discord.AllowedMentions.none(),
    )


def get_ticket_by_channel(channel_id: int):
    with connect() as db:
        return db.execute(
            "SELECT id, guild_id, opener_id, status FROM tickets WHERE channel_id=?",
            (channel_id,),
        ).fetchone()


class TicketPanelView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Создать обращение", style=discord.ButtonStyle.primary, emoji="🎫", custom_id="zentrix:tickets:create")
    async def create_ticket(self, interaction: discord.Interaction, button: discord.ui.Button):
        guild = interaction.guild
        if guild is None:
            await interaction.response.send_message("Тикеты доступны только на сервере.", ephemeral=True)
            return
        from bot.module_config import module_enabled
        if not module_enabled(guild.id, "tickets"):
            await interaction.response.send_message("Система тикетов отключена администрацией.", ephemeral=True)
            return
        existing = get_open_ticket(guild.id, interaction.user.id)
        if existing:
            channel = guild.get_channel(int(existing["channel_id"]))
            if channel:
                await interaction.response.send_message(f"У вас уже есть открытое обращение: {channel.mention}", ephemeral=True)
                return
        config = get_config(guild.id)
        if config is None:
            await interaction.response.send_message("Тикеты ещё не настроены. Попросите администратора выполнить /ticket_setup.", ephemeral=True)
            return
        category = guild.get_channel(int(config["category_id"])) if config["category_id"] else None
        if category is not None and not isinstance(category, discord.CategoryChannel):
            category = None
        staff_role = guild.get_role(int(config["staff_role_id"])) if config["staff_role_id"] else None
        bot_member = guild.me or guild.get_member(interaction.client.user.id)
        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            interaction.user: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True, attach_files=True),
        }
        if bot_member is not None:
            overwrites[bot_member] = discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True, manage_channels=True, manage_messages=True)
        if staff_role is not None:
            overwrites[staff_role] = discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True, manage_messages=True)
        slug = re.sub(r"[^a-z0-9-]+", "-", interaction.user.name.lower()).strip("-")[:24] or "member"
        await interaction.response.defer(ephemeral=True, thinking=True)
        channel = None
        try:
            channel = await guild.create_text_channel(
                name=f"ticket-{slug}-{str(interaction.user.id)[-4:]}",
                category=category,
                overwrites=overwrites,
                topic=f"ZENTRIX ticket | opener_id={interaction.user.id}",
                reason=f"Ticket opened by {interaction.user} ({interaction.user.id})",
            )
            with connect() as db:
                cursor = db.execute(
                    "INSERT INTO tickets(guild_id,channel_id,opener_id,status) VALUES(?,?,?,'open') RETURNING id",
                    (guild.id, channel.id, interaction.user.id),
                )
                ticket_id = int(cursor.fetchone()["id"])
        except Exception:
            log.exception("Could not create ticket for user %s in guild %s", interaction.user.id, guild.id)
            if channel is not None:
                try:
                    await channel.delete(reason="Ticket record could not be saved")
                except discord.HTTPException:
                    log.exception("Could not clean up an unrecorded ticket channel")
            await interaction.followup.send("Не удалось создать обращение. Проверьте права бота и попробуйте позже.", ephemeral=True)
            return
        record_event(guild.id, interaction.user.id, interaction.user.id, "ticket_opened", f"Тикет #{ticket_id}; канал {channel.id}")
        embed = discord.Embed(
            title=f"Обращение #{ticket_id}",
            description=f"Автор: {interaction.user.mention}\nОпишите вопрос. Сотрудник команды ответит здесь.\n\nЧтобы завершить обращение, нажмите кнопку ниже.",
            color=discord.Color.blurple(),
        )
        embed.set_footer(text="ZENTRIX • Система обращений")
        await channel.send(
            content=f"{interaction.user.mention}" + (f" • {staff_role.mention}" if staff_role else ""),
            embed=embed,
            view=TicketChannelView(),
            allowed_mentions=discord.AllowedMentions(users=True, roles=bool(staff_role), everyone=False),
        )
        await interaction.followup.send(f"Обращение создано: {channel.mention}", ephemeral=True)


class TicketChannelView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Взять в работу", style=discord.ButtonStyle.primary, emoji="🧑‍💼", custom_id="zentrix:tickets:claim")
    async def claim_ticket(self, interaction: discord.Interaction, button: discord.ui.Button):
        guild = interaction.guild
        channel = interaction.channel
        if guild is None or not isinstance(channel, discord.TextChannel):
            await interaction.response.send_message("Кнопка доступна только в канале обращения.", ephemeral=True)
            return
        from bot.module_config import module_enabled
        if not module_enabled(guild.id, "ticket_pro"):
            await interaction.response.send_message("Ticket Pro отключён администрацией.", ephemeral=True)
            return
        ticket = get_ticket_by_channel(channel.id)
        if ticket is None or ticket["status"] != "open":
            await interaction.response.send_message("Открытое обращение не найдено.", ephemeral=True)
            return
        config = get_config(guild.id)
        staff_role_id = int(config["staff_role_id"]) if config and config["staff_role_id"] else 0
        roles = getattr(interaction.user, "roles", [])
        permissions = interaction.user.guild_permissions
        is_staff = bool(permissions.administrator or permissions.manage_guild or
                        (staff_role_id and any(role.id == staff_role_id for role in roles)))
        if not is_staff:
            await interaction.response.send_message("Взять обращение может только сотрудник поддержки.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        with connect() as db:
            cursor = db.execute(
                "INSERT INTO ticket_claims(ticket_id, claimed_by) VALUES(?,?) "
                "ON CONFLICT(ticket_id) DO NOTHING",
                (int(ticket["id"]), interaction.user.id),
            )
            row = db.execute(
                "SELECT claimed_by FROM ticket_claims WHERE ticket_id=?",
                (int(ticket["id"]),),
            ).fetchone()
        if cursor.rowcount != 1:
            claimed_by = int(row["claimed_by"]) if row else 0
            await interaction.followup.send(
                f"Обращение уже взял сотрудник <@{claimed_by}>." if claimed_by else "Обращение уже назначено.",
                ephemeral=True,
                allowed_mentions=discord.AllowedMentions.none(),
            )
            return
        record_event(guild.id, interaction.user.id, int(ticket["opener_id"]), "ticket_claimed", f"Тикет #{ticket['id']}")
        await interaction.followup.send("Обращение назначено вам.", ephemeral=True)

    @discord.ui.button(label="Закрыть обращение", style=discord.ButtonStyle.danger, emoji="🔒", custom_id="zentrix:tickets:close")
    async def close_ticket(self, interaction: discord.Interaction, button: discord.ui.Button):
        guild = interaction.guild
        channel = interaction.channel
        if guild is None or not isinstance(channel, discord.TextChannel):
            await interaction.response.send_message("Эту кнопку можно использовать только в канале тикета.", ephemeral=True)
            return
        ticket = get_ticket_by_channel(channel.id)
        if ticket is None or ticket["status"] != "open":
            await interaction.response.send_message("Это обращение уже закрыто или не найдено.", ephemeral=True)
            return
        config = get_config(guild.id)
        staff_role_id = int(config["staff_role_id"]) if config and config["staff_role_id"] else 0
        user_roles = getattr(interaction.user, "roles", [])
        is_staff_role = bool(staff_role_id and any(role.id == staff_role_id for role in user_roles))
        permissions = interaction.user.guild_permissions
        is_staff = bool(permissions.administrator or permissions.manage_guild or is_staff_role)
        is_opener = interaction.user.id == int(ticket["opener_id"])
        if not (is_opener or is_staff):
            await interaction.response.send_message("Закрыть обращение может его автор или администрация.", ephemeral=True)
            return
        await interaction.response.defer()
        with connect() as db:
            cursor = db.execute(
                "UPDATE tickets SET status='closed', closed_at=CURRENT_TIMESTAMP, closed_by=? WHERE channel_id=? AND status='open'",
                (interaction.user.id, channel.id),
            )
            if cursor.rowcount != 1:
                await interaction.followup.send("Обращение уже закрыто.", ephemeral=True)
                return
        opener = guild.get_member(int(ticket["opener_id"]))
        if opener is not None:
            try:
                await channel.set_permissions(opener, view_channel=True, send_messages=False, read_message_history=True, reason=f"Ticket closed by {interaction.user}")
            except discord.Forbidden:
                log.warning("Could not lock ticket channel %s for opener %s", channel.id, opener.id)
        from bot.module_config import module_enabled
        if module_enabled(guild.id, "ticket_pro"):
            pro_config = get_ticket_pro_config(guild.id)
            transcript_id = int(pro_config["transcript_channel_id"]) if pro_config and pro_config["transcript_channel_id"] else None
            try:
                await send_ticket_transcript(channel, int(ticket["id"]), transcript_id)
            except (discord.Forbidden, discord.HTTPException):
                log.exception("Could not send transcript for ticket %s", ticket["id"])
        record_event(guild.id, interaction.user.id, int(ticket["opener_id"]), "ticket_closed", f"Тикет #{ticket['id']}; канал {channel.id}")
        embed = discord.Embed(
            title=f"Обращение #{ticket['id']} закрыто",
            description=f"Закрыл: {interaction.user.mention}\nИстория канала сохранена для администрации.",
            color=discord.Color.dark_grey(),
        )
        await interaction.edit_original_response(embed=embed, view=None)


class Tickets(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        init_tickets()

    async def cog_load(self):
        if not self.process_dashboard_actions.is_running():
            self.process_dashboard_actions.start()

    def cog_unload(self):
        self.process_dashboard_actions.cancel()

    @tasks.loop(seconds=5)
    async def process_dashboard_actions(self):
        with connect() as db:
            row = db.execute(
                "SELECT id,guild_id,ticket_id,action,actor_id FROM ticket_actions "
                "WHERE status='pending' ORDER BY id LIMIT 1"
            ).fetchone()
            if row is None:
                return
            action = dict(row)
            db.execute(
                "UPDATE ticket_actions SET status='processing' WHERE id=? AND status='pending'",
                (action["id"],),
            )
        try:
            guild = self.bot.get_guild(int(action["guild_id"]))
            if guild is None:
                guild = await self.bot.fetch_guild(int(action["guild_id"]))
            with connect() as db:
                ticket = db.execute(
                    "SELECT id,channel_id,opener_id,status FROM tickets WHERE guild_id=? AND id=?",
                    (action["guild_id"], action["ticket_id"]),
                ).fetchone()
            if ticket is None or ticket["status"] != "open":
                raise RuntimeError("Обращение уже закрыто или не найдено")
            channel = guild.get_channel(int(ticket["channel_id"]))
            if channel is None:
                channel = await self.bot.fetch_channel(int(ticket["channel_id"]))
            if not isinstance(channel, discord.TextChannel):
                raise RuntimeError("Канал обращения недоступен")
            actor_id = int(action["actor_id"])
            if action["action"] == "claim":
                with connect() as db:
                    db.execute(
                        "INSERT INTO ticket_claims(ticket_id,claimed_by) VALUES(?,?) "
                        "ON CONFLICT(ticket_id) DO UPDATE SET claimed_by=excluded.claimed_by, claimed_at=CURRENT_TIMESTAMP",
                        (int(ticket["id"]), actor_id),
                    )
                record_event(guild.id, actor_id, int(ticket["opener_id"]), "ticket_claimed_from_dashboard",
                             f"Тикет #{ticket['id']}")
                await channel.send(
                    f"Обращение взял в работу сотрудник <@{actor_id}>.",
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            elif action["action"] == "close":
                opener = guild.get_member(int(ticket["opener_id"]))
                if opener is None:
                    try:
                        opener = await guild.fetch_member(int(ticket["opener_id"]))
                    except discord.NotFound:
                        opener = None
                if opener is not None:
                    await channel.set_permissions(
                        opener, view_channel=True, send_messages=False, read_message_history=True,
                        reason="Ticket closed from ZENTRIX owner dashboard",
                    )
                with connect() as db:
                    cursor = db.execute(
                        "UPDATE tickets SET status='closed',closed_at=CURRENT_TIMESTAMP,closed_by=? "
                        "WHERE id=? AND guild_id=? AND status='open'",
                        (actor_id, int(ticket["id"]), guild.id),
                    )
                    if cursor.rowcount != 1:
                        raise RuntimeError("Обращение уже закрыто")
                from bot.module_config import module_enabled
                if module_enabled(guild.id, "ticket_pro"):
                    pro_config = get_ticket_pro_config(guild.id)
                    transcript_id = int(pro_config["transcript_channel_id"]) if pro_config and pro_config["transcript_channel_id"] else None
                    try:
                        await send_ticket_transcript(channel, int(ticket["id"]), transcript_id)
                    except (discord.Forbidden, discord.HTTPException):
                        log.exception("Could not send transcript for dashboard-closed ticket %s", ticket["id"])
                record_event(guild.id, actor_id, int(ticket["opener_id"]), "ticket_closed_from_dashboard",
                             f"Тикет #{ticket['id']}; канал {channel.id}")
                try:
                    await channel.send("Обращение закрыто владельцем через панель ZENTRIX.")
                except (discord.Forbidden, discord.HTTPException):
                    log.exception("Could not post close notice for ticket %s", ticket["id"])
            with connect() as db:
                db.execute(
                    "UPDATE ticket_actions SET status='done',processed_at=CURRENT_TIMESTAMP,error=NULL WHERE id=?",
                    (action["id"],),
                )
        except Exception as exc:
            log.exception("Dashboard ticket action %s failed", action["id"])
            with connect() as db:
                db.execute(
                    "UPDATE ticket_actions SET status='failed',processed_at=CURRENT_TIMESTAMP,error=? WHERE id=?",
                    (str(exc)[:500], action["id"]),
                )

    @process_dashboard_actions.before_loop
    async def before_process_dashboard_actions(self):
        await self.bot.wait_until_ready()

    @app_commands.command(name="ticket_setup", description="Создать панель обращений ZENTRIX")
    @app_commands.describe(staff_role="Роль сотрудников", category="Категория для тикетов", panel_channel="Канал для панели")
    async def ticket_setup(
        self,
        interaction: discord.Interaction,
        staff_role: discord.Role | None = None,
        category: discord.CategoryChannel | None = None,
        panel_channel: discord.TextChannel | None = None,
    ):
        if interaction.guild is None or not (interaction.user.guild_permissions.administrator or interaction.user.guild_permissions.manage_guild):
            await interaction.response.send_message("Команда доступна администрации сервера.", ephemeral=True)
            return
        target_channel = panel_channel or interaction.channel
        if not isinstance(target_channel, discord.TextChannel):
            await interaction.response.send_message("Выберите обычный текстовый канал для панели.", ephemeral=True)
            return
        if staff_role is not None and staff_role.is_default():
            await interaction.response.send_message("Нельзя назначить @everyone ролью сотрудников.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            if category is None:
                category = await interaction.guild.create_category("ОБРАЩЕНИЯ", reason=f"ZENTRIX setup by {interaction.user}")
            with connect() as db:
                db.execute(
                    "INSERT INTO ticket_config(guild_id,category_id,staff_role_id,panel_channel_id) VALUES(?,?,?,?) "
                    "ON CONFLICT(guild_id) DO UPDATE SET category_id=excluded.category_id, staff_role_id=excluded.staff_role_id, panel_channel_id=excluded.panel_channel_id, updated_at=CURRENT_TIMESTAMP",
                    (interaction.guild.id, category.id, staff_role.id if staff_role else None, target_channel.id),
                )
            embed = discord.Embed(
                title="Поддержка ZENTRIX",
                description="Нажмите кнопку «Создать обращение», чтобы открыть приватный канал с администрацией. Ваши обращения видны только вам, назначенным сотрудникам и администрации.",
                color=discord.Color.blurple(),
            )
            embed.set_footer(text="ZENTRIX • Support")
            await target_channel.send(embed=embed, view=TicketPanelView())
            set_module_enabled(interaction.guild.id, "tickets", True, interaction.user.id)
            record_event(interaction.guild.id, interaction.user.id, None, "ticket_panel_setup", f"Канал панели {target_channel.id}; категория {category.id}")
            await interaction.followup.send(f"Панель опубликована в {target_channel.mention}. Модуль тикетов включён.", ephemeral=True)
        except discord.Forbidden:
            await interaction.followup.send("Не хватает прав. Боту нужны «Управлять каналами», «Просмотр каналов» и «Отправка сообщений».", ephemeral=True)
        except Exception:
            log.exception("Ticket setup failed in guild %s", interaction.guild.id)
            await interaction.followup.send("Не удалось настроить тикеты. Проверьте логи бота.", ephemeral=True)

    @app_commands.command(name="ticket_pro_config", description="Настроить канал хранения транскриптов Ticket Pro")
    async def ticket_pro_config(self, interaction: discord.Interaction, transcript_channel: discord.TextChannel):
        guild = interaction.guild
        if guild is None or not (interaction.user.guild_permissions.administrator or interaction.user.guild_permissions.manage_guild):
            await interaction.response.send_message("Команда доступна администрации сервера.", ephemeral=True)
            return
        bot_member = guild.me or guild.get_member(self.bot.user.id)
        if transcript_channel.permissions_for(guild.default_role).view_channel:
            await interaction.response.send_message("Канал транскриптов должен быть закрыт от @everyone.", ephemeral=True)
            return
        if bot_member is None or not transcript_channel.permissions_for(bot_member).send_messages or not transcript_channel.permissions_for(bot_member).attach_files or not transcript_channel.permissions_for(bot_member).read_message_history:
            await interaction.response.send_message("Боту нужны права просмотра канала, чтения истории, отправки сообщений и прикрепления файлов.", ephemeral=True)
            return
        with connect() as db:
            db.execute(
                "INSERT INTO ticket_pro_config(guild_id, transcript_channel_id) VALUES(?,?) "
                "ON CONFLICT(guild_id) DO UPDATE SET transcript_channel_id=excluded.transcript_channel_id, updated_at=CURRENT_TIMESTAMP",
                (guild.id, transcript_channel.id),
            )
        set_module_enabled(guild.id, "ticket_pro", True, interaction.user.id)
        record_event(guild.id, interaction.user.id, None, "ticket_pro_configured", f"Канал транскриптов: {transcript_channel.id}")
        await interaction.response.send_message(
            f"Ticket Pro настроен. Транскрипты будут отправляться в {transcript_channel.mention}. Модуль включён.",
            ephemeral=True,
        )

    @app_commands.command(name="ticket_history", description="Показать историю обращений")
    @app_commands.describe(member="Участник (просмотр чужой истории доступен администрации)")
    async def ticket_history(self, interaction: discord.Interaction, member: discord.Member | None = None):
        if interaction.guild_id is None:
            await interaction.response.send_message("Команда доступна только на сервере.", ephemeral=True)
            return
        permissions = interaction.user.guild_permissions
        is_staff = bool(permissions.administrator or permissions.manage_guild)
        if member is not None and not is_staff:
            await interaction.response.send_message("Смотреть историю другого участника может только администрация.", ephemeral=True)
            return
        target = member or interaction.user
        with connect() as db:
            rows = db.execute(
                "SELECT id, channel_id, status, created_at, closed_at FROM tickets WHERE guild_id=? AND opener_id=? ORDER BY id DESC LIMIT 10",
                (interaction.guild_id, target.id),
            ).fetchall()
        if not rows:
            await interaction.response.send_message("Обращений пока нет.", ephemeral=True)
            return
        lines = []
        for row in rows:
            closed = f" • закрыто: {row['closed_at']}" if row["closed_at"] else ""
            lines.append(f"**#{row['id']}** • <#{row['channel_id']}> • {row['status']} • {row['created_at']}{closed}")
        embed = discord.Embed(title=f"История обращений: {target}", description="\n".join(lines)[:4000], color=discord.Color.blurple())
        await interaction.response.send_message(embed=embed, ephemeral=True)


async def setup(bot):
    init_tickets()
    bot.add_view(TicketPanelView())
    bot.add_view(TicketChannelView())
    await bot.add_cog(Tickets(bot))
