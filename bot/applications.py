import logging
import os
import sqlite3
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands

from bot.audit import record_event
from bot.database import connect
from bot.module_config import module_enabled

log = logging.getLogger("zentrix.applications")


def init_db():
    with connect() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS applications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                position TEXT NOT NULL,
                experience TEXT NOT NULL,
                motivation TEXT NOT NULL,
                availability TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                message_id INTEGER,
                reviewed_by INTEGER,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        db.execute("CREATE INDEX IF NOT EXISTS idx_applicant_status ON applications(user_id, status)")


def get_review_channel_id(guild_id: int) -> int:
    try:
        with connect() as db:
            row = db.execute(
                "SELECT applications_channel_id FROM guild_setup_config WHERE guild_id=?",
                (guild_id,),
            ).fetchone()
        if row and row["applications_channel_id"]:
            return int(row["applications_channel_id"])
    except Exception:
        log.debug("Per-server application channel is not configured yet.", exc_info=True)
    return int(os.getenv("APPLICATION_REVIEW_CHANNEL_ID", "0"))


def pending_exists(user_id: int, guild_id: int) -> bool:
    with connect() as db:
        return db.execute(
            "SELECT 1 FROM applications WHERE user_id=? AND guild_id=? AND status='pending'",
            (user_id, guild_id),
        ).fetchone() is not None


def save_application(guild_id, user_id, position, experience, motivation, availability):
    with connect() as db:
        cursor = db.execute(
            "INSERT INTO applications(guild_id,user_id,position,experience,motivation,availability) VALUES(?,?,?,?,?,?) RETURNING id",
            (guild_id, user_id, position, experience, motivation, availability),
        )
        return int(cursor.fetchone()["id"])


def set_message_id(application_id: int, message_id: int):
    with connect() as db:
        db.execute("UPDATE applications SET message_id=? WHERE id=?", (message_id, application_id))


def delete_application(application_id: int):
    """Remove a submission that could not be delivered to the review channel."""
    with connect() as db:
        db.execute("DELETE FROM applications WHERE id=? AND status='pending'", (application_id,))


def pending_applications():
    with connect() as db:
        rows = db.execute(
            "SELECT id,message_id FROM applications WHERE status='pending' AND message_id IS NOT NULL"
        ).fetchall()
        return [(int(row["id"]), int(row["message_id"])) for row in rows]


def get_application(application_id: int):
    with connect() as db:
        return db.execute("SELECT * FROM applications WHERE id=?", (application_id,)).fetchone()


def finish_application(application_id: int, status: str, reviewer_id: int) -> bool:
    with connect() as db:
        cursor = db.execute(
            "UPDATE applications SET status=?, reviewed_by=? WHERE id=? AND status='pending'",
            (status, reviewer_id, application_id),
        )
        return cursor.rowcount == 1


class ApplicationModal(discord.ui.Modal, title="Заявка в команду ZENTRIX"):
    position = discord.ui.TextInput(label="Желаемая должность", max_length=80)
    experience = discord.ui.TextInput(
        label="Опыт", style=discord.TextStyle.paragraph,
        placeholder="Можно написать «Нет опыта»", max_length=700,
    )
    motivation = discord.ui.TextInput(
        label="Почему хотите вступить?", style=discord.TextStyle.paragraph, max_length=700,
    )
    availability = discord.ui.TextInput(
        label="Когда обычно доступны?", max_length=150,
    )

    def __init__(self, cog):
        super().__init__()
        self.cog = cog

    async def on_submit(self, interaction: discord.Interaction):
        if interaction.guild is None:
            await interaction.response.send_message("Подать заявку можно только на сервере.", ephemeral=True)
            return
        channel_id = get_review_channel_id(interaction.guild.id)
        channel = interaction.guild.get_channel(channel_id) if channel_id else None
        if channel is None and channel_id:
            try:
                channel = await self.cog.bot.fetch_channel(channel_id)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                log.exception(
                    "Cannot resolve application review channel %s in guild %s",
                    channel_id, interaction.guild.id,
                )
        if not isinstance(channel, discord.TextChannel) or channel.guild.id != interaction.guild.id:
            await interaction.response.send_message(
                "Канал рассмотрения заявок не найден или относится к другому серверу. "
                "Попросите администратора повторно выполнить /setup и проверить канал «заявки-на-рассмотрение».",
                ephemeral=True,
            )
            return

        bot_member = interaction.guild.me or interaction.guild.get_member(self.cog.bot.user.id)
        if bot_member is None:
            await interaction.response.send_message(
                "Не удалось определить участника-бота на сервере. Проверьте его подключение.",
                ephemeral=True,
            )
            return
        channel_permissions = channel.permissions_for(bot_member)
        if not (channel_permissions.view_channel and channel_permissions.send_messages and channel_permissions.embed_links):
            await interaction.response.send_message(
                "У бота нет необходимых прав в канале рассмотрения заявок. "
                "Включите для роли ZENTRIX права «Просматривать канал», «Отправлять сообщения» "
                "и «Встраивать ссылки», затем повторите подачу.",
                ephemeral=True,
            )
            log.error(
                "Application channel permissions missing: guild=%s channel=%s "
                "view=%s send=%s embed=%s",
                interaction.guild.id, channel.id, channel_permissions.view_channel,
                channel_permissions.send_messages, channel_permissions.embed_links,
            )
            return
        if pending_exists(interaction.user.id, interaction.guild.id):
            await interaction.response.send_message("У вас уже есть заявка на рассмотрении.", ephemeral=True)
            return

        app_id = save_application(
            interaction.guild.id, interaction.user.id, str(self.position),
            str(self.experience), str(self.motivation), str(self.availability),
        )
        embed = discord.Embed(title=f"Заявка #{app_id}", color=discord.Color.blurple())
        embed.add_field(name="Кандидат", value=f"{interaction.user.mention} ({interaction.user.id})", inline=False)
        embed.add_field(name="Должность", value=str(self.position), inline=False)
        embed.add_field(name="Опыт", value=str(self.experience), inline=False)
        embed.add_field(name="Мотивация", value=str(self.motivation), inline=False)
        embed.add_field(name="Доступность", value=str(self.availability), inline=False)
        embed.set_footer(text="Ожидает рассмотрения")

        try:
            message = await channel.send(embed=embed, view=ReviewView(self.cog, app_id))
        except discord.Forbidden:
            delete_application(app_id)
            log.exception(
                "Discord denied posting application %s to channel %s in guild %s",
                app_id, channel.id, interaction.guild.id,
            )
            await interaction.response.send_message(
                "Discord запретил отправку в канал заявок. Проверьте права бота и настройки доступа "
                "канала «заявки-на-рассмотрение». Незавершённая запись удалена — после исправления "
                "прав можно подать заявку повторно.",
                ephemeral=True,
            )
            return
        except discord.HTTPException:
            delete_application(app_id)
            log.exception("Failed to post application %s to channel %s", app_id, channel.id)
            await interaction.response.send_message(
                "Discord временно не принял заявку. Незавершённая запись удалена — попробуйте позже.",
                ephemeral=True,
            )
            return
        set_message_id(app_id, message.id)
        record_event(interaction.guild.id, interaction.user.id, interaction.user.id, "application_submitted", f"Заявка #{app_id}; должность: {str(self.position)}")
        self.cog.bot.add_view(ReviewView(self.cog, app_id), message_id=message.id)
        await interaction.response.send_message(f"Заявка #{app_id} отправлена администрации.", ephemeral=True)


class ReviewView(discord.ui.View):
    def __init__(self, cog, application_id: int):
        super().__init__(timeout=None)
        self.cog = cog
        self.application_id = application_id

    async def decide(self, interaction: discord.Interaction, approved: bool):
        permissions = interaction.user.guild_permissions
        if not (permissions.administrator or permissions.manage_guild):
            await interaction.response.send_message("Недостаточно прав для рассмотрения заявок.", ephemeral=True)
            return
        record = get_application(self.application_id)
        if record is None or record["status"] != "pending":
            await interaction.response.send_message("Заявка уже рассмотрена или не найдена.", ephemeral=True)
            return
        if interaction.guild is None:
            await interaction.response.send_message("Действие доступно только на сервере.", ephemeral=True)
            return

        member = interaction.guild.get_member(int(record["user_id"]))
        if approved and member is not None:
            role_id = int(os.getenv("APPROVED_ROLE_ID", "0"))
            if role_id:
                role = interaction.guild.get_role(role_id)
                if role is None:
                    await interaction.response.send_message("Роль APPROVED_ROLE_ID не найдена.", ephemeral=True)
                    return
                try:
                    await member.add_roles(role, reason=f"Application #{self.application_id} approved")
                except discord.Forbidden:
                    await interaction.response.send_message(
                        "Боту не хватает прав на выдачу роли. Проверьте иерархию ролей.", ephemeral=True
                    )
                    return

        status = "approved" if approved else "rejected"
        if not finish_application(self.application_id, status, interaction.user.id):
            await interaction.response.send_message("Заявку уже обработал другой администратор.", ephemeral=True)
            return
        record_event(interaction.guild.id, interaction.user.id, int(record["user_id"]), f"application_{status}", f"Заявка #{self.application_id}; должность: {record['position']}")
        if member is not None:
            try:
                result = "одобрена" if approved else "отклонена"
                await member.send(f"Ваша заявка #{self.application_id} {result}.")
            except discord.Forbidden:
                log.info("Could not DM applicant %s", member.id)

        for item in self.children:
            if isinstance(item, discord.ui.Button):
                item.disabled = True
        embed = interaction.message.embeds[0] if interaction.message and interaction.message.embeds else discord.Embed()
        embed.color = discord.Color.green() if approved else discord.Color.red()
        embed.set_footer(text=f"Статус: {status} • Рассмотрел: {interaction.user}")
        await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(label="Одобрить", style=discord.ButtonStyle.success, custom_id="zentrix:apply:approve")
    async def approve(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.decide(interaction, True)

    @discord.ui.button(label="Отклонить", style=discord.ButtonStyle.danger, custom_id="zentrix:apply:reject")
    async def reject(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.decide(interaction, False)


class Applications(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        init_db()

    @app_commands.command(name="apply", description="Подать заявку на вступление в команду ZENTRIX")
    async def apply(self, interaction: discord.Interaction):
        if not module_enabled(interaction.guild_id, "applications"):
            await interaction.response.send_message("Приём заявок временно отключён администрацией.", ephemeral=True)
            return
        await interaction.response.send_modal(ApplicationModal(self))

    async def restore_views(self):
        for app_id, message_id in pending_applications():
            self.bot.add_view(ReviewView(self, app_id), message_id=message_id)


async def setup(bot):
    cog = Applications(bot)
    await bot.add_cog(cog)
    await cog.restore_views()
