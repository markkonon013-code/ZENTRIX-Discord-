import logging
from datetime import date, datetime, timezone

import discord
from discord import app_commands
from discord.ext import commands

from bot.audit import record_event
from bot.database import connect
from bot.module_config import module_enabled

log = logging.getLogger("zentrix.personnel")


def is_manager(interaction: discord.Interaction) -> bool:
    permissions = interaction.user.guild_permissions
    return bool(permissions.administrator or permissions.manage_guild)


def init_personnel_tables() -> None:
    with connect() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS staff_promotion_requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                requester_id INTEGER NOT NULL,
                target_id INTEGER NOT NULL,
                role_id INTEGER NOT NULL,
                reason TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                reviewed_by INTEGER,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                reviewed_at TEXT
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS staff_reprimands (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                actor_id INTEGER NOT NULL,
                target_id INTEGER NOT NULL,
                reason TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS staff_reports (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                report TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS staff_leave_requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                start_date TEXT NOT NULL,
                end_date TEXT NOT NULL,
                reason TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                reviewed_by INTEGER,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                reviewed_at TEXT
            )
        """)
        db.execute("""
            CREATE TABLE IF NOT EXISTS staff_complaints (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                author_id INTEGER NOT NULL,
                target_id INTEGER NOT NULL,
                details TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'new',
                reviewed_by INTEGER,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)


def require_module(interaction: discord.Interaction, key: str) -> bool:
    return interaction.guild_id is not None and module_enabled(interaction.guild_id, key)


def manager_required(interaction: discord.Interaction) -> bool:
    return interaction.guild_id is not None and is_manager(interaction)


class Personnel(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        init_personnel_tables()

    @app_commands.command(name="staff_promotion_request", description="Запросить назначение сотруднику новой роли")
    @app_commands.describe(member="Сотрудник", role="Роль, которую предлагается выдать", reason="Причина назначения")
    async def staff_promotion_request(
        self, interaction: discord.Interaction, member: discord.Member, role: discord.Role, reason: str
    ):
        if not manager_required(interaction) or not require_module(interaction, "promotions"):
            await interaction.response.send_message("Команда доступна администрации при включённом модуле повышений.", ephemeral=True)
            return
        if role.is_default() or role.managed or role >= interaction.guild.me.top_role or role >= interaction.user.top_role:
            await interaction.response.send_message("Эту роль нельзя выдать: проверьте тип и иерархию ролей бота.", ephemeral=True)
            return
        if member.bot or member.id == interaction.user.id:
            await interaction.response.send_message("Нельзя оформить такое назначение для бота или самого себя.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        with connect() as db:
            cursor = db.execute(
                "INSERT INTO staff_promotion_requests(guild_id,requester_id,target_id,role_id,reason) VALUES(?,?,?,?,?) RETURNING id",
                (interaction.guild.id, interaction.user.id, member.id, role.id, reason[:500]),
            )
            request_id = int(cursor.fetchone()["id"])
        record_event(interaction.guild.id, interaction.user.id, member.id, "staff_promotion_requested", f"Запрос #{request_id}; роль {role.name}")
        await interaction.followup.send(f"Запрос на назначение #{request_id} сохранён. Руководство может обработать его командой /staff_promotion_decide.", ephemeral=True)

    @app_commands.command(name="staff_promotion_decide", description="Одобрить или отклонить запрос на назначение")
    @app_commands.describe(request_id="Номер запроса", approve="Одобрить запрос", comment="Комментарий к решению")
    async def staff_promotion_decide(
        self, interaction: discord.Interaction, request_id: int, approve: bool, comment: str = ""
    ):
        if not manager_required(interaction) or not require_module(interaction, "promotions"):
            await interaction.response.send_message("Команда доступна администрации при включённом модуле повышений.", ephemeral=True)
            return
        permissions = interaction.user.guild_permissions
        if not (permissions.administrator or permissions.manage_roles):
            await interaction.response.send_message("Для назначения ролей требуется право «Управлять ролями».", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        with connect() as db:
            row = db.execute(
                "SELECT * FROM staff_promotion_requests WHERE id=? AND guild_id=? AND status='pending'",
                (request_id, interaction.guild.id),
            ).fetchone()
        if row is None:
            await interaction.followup.send("Открытый запрос с таким номером не найден.", ephemeral=True)
            return
        if approve:
            member = interaction.guild.get_member(int(row["target_id"]))
            role = interaction.guild.get_role(int(row["role_id"]))
            if member is None or role is None or role.is_default() or role.managed or role >= interaction.guild.me.top_role or role >= interaction.user.top_role:
                await interaction.followup.send("Не удалось выдать роль: участник или роль не найдены либо нарушена иерархия.", ephemeral=True)
                return
            try:
                await member.add_roles(role, reason=f"ZENTRIX promotion request #{request_id}; approved by {interaction.user}")
            except discord.Forbidden:
                await interaction.followup.send("Discord запретил выдачу роли. Проверьте право «Управлять ролями» и иерархию.", ephemeral=True)
                return
        status = "approved" if approve else "rejected"
        with connect() as db:
            cursor = db.execute(
                "UPDATE staff_promotion_requests SET status=?, reviewed_by=?, reviewed_at=CURRENT_TIMESTAMP WHERE id=? AND status='pending'",
                (status, interaction.user.id, request_id),
            )
        if cursor.rowcount != 1:
            await interaction.followup.send("Запрос уже обработан другим администратором.", ephemeral=True)
            return
        record_event(interaction.guild.id, interaction.user.id, int(row["target_id"]), f"staff_promotion_{status}", f"Запрос #{request_id}; {comment[:250]}")
        await interaction.followup.send(f"Запрос #{request_id}: {'одобрен, роль выдана' if approve else 'отклонён'}.", ephemeral=True)

    @app_commands.command(name="staff_requests", description="Показать ожидающие запросы на повышение и отпуск")
    async def staff_requests(self, interaction: discord.Interaction):
        if not manager_required(interaction):
            await interaction.response.send_message("Команда доступна только администрации сервера.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        with connect() as db:
            promotions = db.execute(
                "SELECT id,target_id,role_id,reason,created_at FROM staff_promotion_requests WHERE guild_id=? AND status='pending' ORDER BY id DESC LIMIT 10",
                (interaction.guild.id,),
            ).fetchall()
            leaves = db.execute(
                "SELECT id,user_id,start_date,end_date,reason,created_at FROM staff_leave_requests WHERE guild_id=? AND status='pending' ORDER BY id DESC LIMIT 10",
                (interaction.guild.id,),
            ).fetchall()
        promotion_lines = []
        for row in promotions:
            role = interaction.guild.get_role(int(row["role_id"]))
            role_name = role.name if role else f"роль {row['role_id']}"
            promotion_lines.append(f"**#{row['id']}** • <@{row['target_id']}> → **{role_name}** • {row['reason'][:100]}")
        leave_lines = [
            f"**#{row['id']}** • <@{row['user_id']}> • {row['start_date']} — {row['end_date']} • {row['reason'][:100]}"
            for row in leaves
        ]
        embed = discord.Embed(title="Ожидающие запросы ZENTRIX", color=discord.Color.blurple())
        embed.add_field(name="Назначения", value=("\n".join(promotion_lines) or "Нет ожидающих запросов")[:1024], inline=False)
        embed.add_field(name="Отпуска", value=("\n".join(leave_lines) or "Нет ожидающих заявок")[:1024], inline=False)
        await interaction.followup.send(embed=embed, ephemeral=True)

    @app_commands.command(name="staff_reprimand", description="Зафиксировать выговор сотруднику")
    async def staff_reprimand(self, interaction: discord.Interaction, member: discord.Member, reason: str):
        if not manager_required(interaction) or not require_module(interaction, "reprimands"):
            await interaction.response.send_message("Команда доступна администрации при включённом модуле выговоров.", ephemeral=True)
            return
        if member.bot or member.id == interaction.user.id:
            await interaction.response.send_message("Нельзя выдать выговор боту или самому себе.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        with connect() as db:
            cursor = db.execute(
                "INSERT INTO staff_reprimands(guild_id,actor_id,target_id,reason) VALUES(?,?,?,?) RETURNING id",
                (interaction.guild.id, interaction.user.id, member.id, reason[:500]),
            )
            reprimand_id = int(cursor.fetchone()["id"])
        record_event(interaction.guild.id, interaction.user.id, member.id, "staff_reprimand_issued", f"Выговор #{reprimand_id}: {reason[:250]}")
        await interaction.followup.send(f"Выговор #{reprimand_id} зафиксирован для {member.mention}.", ephemeral=True)

    @app_commands.command(name="staff_reprimands", description="Посмотреть выговоры сотрудника")
    async def staff_reprimands(self, interaction: discord.Interaction, member: discord.Member):
        if not manager_required(interaction) or not require_module(interaction, "reprimands"):
            await interaction.response.send_message("Команда доступна администрации при включённом модуле выговоров.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        with connect() as db:
            rows = db.execute(
                "SELECT id,actor_id,reason,created_at FROM staff_reprimands WHERE guild_id=? AND target_id=? ORDER BY id DESC LIMIT 10",
                (interaction.guild.id, member.id),
            ).fetchall()
        lines = [f"**#{r['id']}** • {r['reason'][:180]} • <t:{int(datetime.strptime(r['created_at'], '%Y-%m-%d %H:%M:%S').replace(tzinfo=timezone.utc).timestamp())}:R>" for r in rows]
        embed = discord.Embed(title=f"Выговоры: {member}", description="\n".join(lines) or "Выговоров нет.", color=discord.Color.orange())
        await interaction.followup.send(embed=embed, ephemeral=True)

    @app_commands.command(name="staff_report", description="Отправить отчёт о проделанной работе")
    async def staff_report(self, interaction: discord.Interaction, report: str):
        if not require_module(interaction, "staff_reports"):
            await interaction.response.send_message("Модуль отчётов отключён администрацией.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        with connect() as db:
            cursor = db.execute(
                "INSERT INTO staff_reports(guild_id,user_id,report) VALUES(?,?,?) RETURNING id",
                (interaction.guild_id, interaction.user.id, report[:1500]),
            )
            report_id = int(cursor.fetchone()["id"])
        record_event(interaction.guild_id, interaction.user.id, interaction.user.id, "staff_report_submitted", f"Отчёт #{report_id}")
        await interaction.followup.send(f"Отчёт #{report_id} сохранён.", ephemeral=True)

    @app_commands.command(name="staff_reports", description="Посмотреть последние отчёты сотрудников")
    async def staff_reports(self, interaction: discord.Interaction):
        if not manager_required(interaction) or not require_module(interaction, "staff_reports"):
            await interaction.response.send_message("Команда доступна администрации при включённом модуле отчётов.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        with connect() as db:
            rows = db.execute(
                "SELECT id,user_id,report,created_at FROM staff_reports WHERE guild_id=? ORDER BY id DESC LIMIT 10",
                (interaction.guild.id,),
            ).fetchall()
        lines = [f"**#{r['id']}** • <@{r['user_id']}> • {r['created_at']}\n{r['report'][:220]}" for r in rows]
        embed = discord.Embed(title="Последние отчёты сотрудников", description="\n\n".join(lines) or "Отчётов пока нет.", color=discord.Color.blurple())
        await interaction.followup.send(embed=embed, ephemeral=True)

    @app_commands.command(name="staff_leave", description="Подать заявку на отпуск или отсутствие")
    @app_commands.describe(start_date="Начало, YYYY-MM-DD", end_date="Окончание, YYYY-MM-DD", reason="Причина или комментарий")
    async def staff_leave(self, interaction: discord.Interaction, start_date: str, end_date: str, reason: str):
        if not require_module(interaction, "staff_leave"):
            await interaction.response.send_message("Модуль отпусков отключён администрацией.", ephemeral=True)
            return
        try:
            start = date.fromisoformat(start_date)
            end = date.fromisoformat(end_date)
        except ValueError:
            await interaction.response.send_message("Укажите даты в формате YYYY-MM-DD.", ephemeral=True)
            return
        if end < start or start < date.today():
            await interaction.response.send_message("Проверьте даты: окончание не раньше начала, начало — сегодня или позже.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        with connect() as db:
            cursor = db.execute(
                "INSERT INTO staff_leave_requests(guild_id,user_id,start_date,end_date,reason) VALUES(?,?,?,?,?) RETURNING id",
                (interaction.guild_id, interaction.user.id, start.isoformat(), end.isoformat(), reason[:500]),
            )
            request_id = int(cursor.fetchone()["id"])
        record_event(interaction.guild_id, interaction.user.id, interaction.user.id, "staff_leave_requested", f"Заявка #{request_id}; {start} — {end}")
        await interaction.followup.send(f"Заявка на отсутствие #{request_id} отправлена руководству.", ephemeral=True)

    @app_commands.command(name="staff_leave_decide", description="Рассмотреть заявку на отпуск")
    async def staff_leave_decide(self, interaction: discord.Interaction, request_id: int, approve: bool, comment: str = ""):
        if not manager_required(interaction) or not require_module(interaction, "staff_leave"):
            await interaction.response.send_message("Команда доступна администрации при включённом модуле отпусков.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        with connect() as db:
            cursor = db.execute(
                "UPDATE staff_leave_requests SET status=?, reviewed_by=?, reviewed_at=CURRENT_TIMESTAMP WHERE id=? AND guild_id=? AND status='pending'",
                ("approved" if approve else "rejected", interaction.user.id, request_id, interaction.guild.id),
            )
        if cursor.rowcount != 1:
            await interaction.followup.send("Открытая заявка с таким номером не найдена.", ephemeral=True)
            return
        record_event(interaction.guild.id, interaction.user.id, None, f"staff_leave_{'approved' if approve else 'rejected'}", f"Заявка #{request_id}; {comment[:250]}")
        await interaction.followup.send(f"Заявка #{request_id} {'одобрена' if approve else 'отклонена'}.", ephemeral=True)

    @app_commands.command(name="staff_complaint", description="Подать конфиденциальную жалобу на сотрудника")
    async def staff_complaint(self, interaction: discord.Interaction, member: discord.Member, details: str):
        if not require_module(interaction, "staff_complaints"):
            await interaction.response.send_message("Модуль жалоб отключён администрацией.", ephemeral=True)
            return
        if member.bot or member.id == interaction.user.id:
            await interaction.response.send_message("Выберите другого участника сервера.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        with connect() as db:
            cursor = db.execute(
                "INSERT INTO staff_complaints(guild_id,author_id,target_id,details) VALUES(?,?,?,?) RETURNING id",
                (interaction.guild_id, interaction.user.id, member.id, details[:1500]),
            )
            complaint_id = int(cursor.fetchone()["id"])
        record_event(interaction.guild_id, interaction.user.id, member.id, "staff_complaint_submitted", f"Жалоба #{complaint_id}")
        await interaction.followup.send(f"Жалоба #{complaint_id} сохранена конфиденциально. Её может просмотреть администрация.", ephemeral=True)

    @app_commands.command(name="staff_complaints", description="Просмотреть конфиденциальные жалобы")
    async def staff_complaints(self, interaction: discord.Interaction):
        if not manager_required(interaction) or not require_module(interaction, "staff_complaints"):
            await interaction.response.send_message("Команда доступна администрации при включённом модуле жалоб.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        with connect() as db:
            rows = db.execute(
                "SELECT id,author_id,target_id,details,created_at FROM staff_complaints WHERE guild_id=? AND status='new' ORDER BY id DESC LIMIT 10",
                (interaction.guild.id,),
            ).fetchall()
        lines = [f"**#{r['id']}** • от <@{r['author_id']}> на <@{r['target_id']}> • {r['created_at']}\n{r['details'][:220]}" for r in rows]
        embed = discord.Embed(title="Новые жалобы на сотрудников", description="\n\n".join(lines) or "Новых жалоб нет.", color=discord.Color.red())
        await interaction.followup.send(embed=embed, ephemeral=True)

    @app_commands.command(name="staff_complaint_close", description="Отметить жалобу как рассмотренную")
    async def staff_complaint_close(self, interaction: discord.Interaction, complaint_id: int, comment: str = ""):
        if not manager_required(interaction) or not require_module(interaction, "staff_complaints"):
            await interaction.response.send_message("Команда доступна администрации при включённом модуле жалоб.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        with connect() as db:
            cursor = db.execute(
                "UPDATE staff_complaints SET status='reviewed', reviewed_by=? WHERE id=? AND guild_id=? AND status='new'",
                (interaction.user.id, complaint_id, interaction.guild.id),
            )
        if cursor.rowcount != 1:
            await interaction.followup.send("Новая жалоба с таким номером не найдена.", ephemeral=True)
            return
        record_event(interaction.guild.id, interaction.user.id, None, "staff_complaint_reviewed", f"Жалоба #{complaint_id}; {comment[:250]}")
        await interaction.followup.send(f"Жалоба #{complaint_id} отмечена как рассмотренная.", ephemeral=True)

    @app_commands.command(name="announce", description="Опубликовать официальное объявление")
    @app_commands.describe(channel="Канал публикации", message="Текст объявления")
    async def announce(self, interaction: discord.Interaction, channel: discord.TextChannel, message: str):
        if not manager_required(interaction) or not require_module(interaction, "announcements"):
            await interaction.response.send_message("Команда доступна администрации при включённом модуле объявлений.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        embed = discord.Embed(title="Объявление ZENTRIX", description=message[:4000], color=discord.Color.blurple())
        embed.set_footer(text=f"Опубликовано: {interaction.user}")
        try:
            await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
        except discord.Forbidden:
            await interaction.followup.send("У бота нет прав отправлять сообщения в выбранный канал.", ephemeral=True)
            return
        record_event(interaction.guild.id, interaction.user.id, None, "staff_announcement_published", f"Канал {channel.id}")
        await interaction.followup.send(f"Объявление опубликовано в {channel.mention}.", ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(Personnel(bot))
