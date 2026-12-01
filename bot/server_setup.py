import logging

import discord
from discord import app_commands
from discord.ext import commands

from bot.audit import record_event
from bot.database import connect
from bot.module_config import set_module_enabled
from bot.tickets import TicketPanelView, init_tickets
from bot.role_catalog import DEPARTMENT_CHANNELS, LEADERSHIP_GROUPS, ROLE_GROUPS, ROLE_SPECS, category_name_for_group

log = logging.getLogger("zentrix.setup")

CATEGORY_SPECS = {
    "ИНФОРМАЦИЯ": [
        ("правила", "Правила и важная информация сервера"),
        ("объявления", "Официальные объявления"),
        ("новости", "Новости проекта"),
    ],
    "ОБЩЕНИЕ": [
        ("общий-чат", "Общение участников"),
        ("медиа", "Изображения и другие материалы"),
        ("команды-бота", "Команды и функции ZENTRIX"),
    ],
    "КОМАНДА": [
        ("чат-команды", "Закрытый чат команды"),
        ("заявки-на-рассмотрение", "Заявки кандидатов на вступление"),
        ("модерация-лог", "Журнал модерации"),
        ("аудит-лог", "Журнал действий ZENTRIX"),
    ],
    "ПОДДЕРЖКА": [
        ("создать-обращение", "Нажмите кнопку в сообщении, чтобы создать приватный тикет"),
        ("вопросы", "Общие вопросы участников"),
    ],
}


def find_role(guild: discord.Guild, name: str):
    return discord.utils.get(guild.roles, name=name)


def find_category(guild: discord.Guild, name: str):
    return discord.utils.get(guild.categories, name=name)


def find_text_channel(category: discord.CategoryChannel, name: str):
    return discord.utils.get(category.text_channels, name=name)


def init_setup_config():
    with connect() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS guild_setup_config (
                guild_id INTEGER PRIMARY KEY,
                applications_channel_id INTEGER,
                support_category_id INTEGER,
                ticket_panel_channel_id INTEGER,
                staff_role_id INTEGER,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)




class ResetConfirmView(discord.ui.View):
    def __init__(self, cog, guild_id: int, requester_id: int):
        super().__init__(timeout=60)
        self.cog = cog
        self.guild_id = guild_id
        self.requester_id = requester_id

    @discord.ui.button(label="Подтвердить очистку ZENTRIX", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.requester_id or interaction.guild_id != self.guild_id:
            await interaction.response.send_message("Подтвердить очистку может только тот, кто запустил команду.", ephemeral=True)
            return
        if not interaction.user.guild_permissions.administrator:
            await interaction.response.send_message("Для очистки требуется право администратора.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        result = await self.cog._reset_zentrix_objects(interaction.guild, interaction.user)
        self.stop()
        await interaction.followup.send(result, ephemeral=True)

    @discord.ui.button(label="Отмена", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.requester_id:
            await interaction.response.send_message("Отменить может только инициатор команды.", ephemeral=True)
            return
        for child in self.children:
            child.disabled = True
        await interaction.response.edit_message(content="Очистка отменена.", view=self)
        self.stop()


class ServerSetup(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        init_setup_config()
        init_tickets()


    async def _reset_zentrix_objects(self, guild: discord.Guild, actor: discord.abc.User) -> str:
        bot_member = guild.me or guild.get_member(self.bot.user.id)
        if bot_member is None or not bot_member.guild_permissions.manage_channels or not bot_member.guild_permissions.manage_roles:
            return "Боту нужны права «Управлять каналами» и «Управлять ролями»."

        deleted_channels = 0
        kept_channels = 0
        deleted_categories = 0
        deleted_roles = 0
        kept_roles = 0
        category_names = set(CATEGORY_SPECS)
        category_names.update(category_name_for_group(group) for group in ROLE_GROUPS)
        managed_channel_names = {name for specs in CATEGORY_SPECS.values() for name, _ in specs}
        managed_channel_names.update(name for names in DEPARTMENT_CHANNELS.values() for name in names)

        # Remove only known ZENTRIX channels inside known ZENTRIX categories.
        for category_name in category_names:
            category = find_category(guild, category_name)
            if category is None:
                continue
            for channel in list(category.channels):
                if channel.name in managed_channel_names:
                    try:
                        await channel.delete(reason=f"ZENTRIX reset requested by {actor}")
                        deleted_channels += 1
                    except discord.Forbidden:
                        kept_channels += 1
                else:
                    kept_channels += 1
            # Never delete a category that contains an unrecognized channel.
            category = find_category(guild, category_name)
            if category is not None and not category.channels:
                try:
                    await category.delete(reason=f"ZENTRIX reset requested by {actor}")
                    deleted_categories += 1
                except discord.Forbidden:
                    pass

        # Delete only empty roles whose names are in the ZENTRIX role catalog.
        managed_role_names = {name for name, _ in ROLE_SPECS}
        for role in list(guild.roles):
            if role.name not in managed_role_names or role.is_default() or role.managed:
                continue
            if role >= bot_member.top_role or role.members:
                kept_roles += 1
                continue
            try:
                await role.delete(reason=f"ZENTRIX reset requested by {actor}")
                deleted_roles += 1
            except discord.Forbidden:
                kept_roles += 1

        with connect() as db:
            db.execute("DELETE FROM guild_setup_config WHERE guild_id = ?", (guild.id,))
            db.execute("DELETE FROM ticket_config WHERE guild_id = ?", (guild.id,))
        record_event(
            guild.id,
            actor.id,
            None,
            "server_setup_reset",
            f"Удалено каналов: {deleted_channels}; категорий: {deleted_categories}; пустых ролей: {deleted_roles}",
        )
        return (
            f"Очистка ZENTRIX завершена. Удалено каналов: {deleted_channels}; "
            f"категорий: {deleted_categories}; пустых ролей: {deleted_roles}. "
            f"Оставлено каналов: {kept_channels}; ролей с участниками или выше роли бота: {kept_roles}. "
            "Неизвестные каналы, сообщения вне управляемых каналов и роли с участниками не затрагивались."
        )

    @app_commands.command(name="reset_server", description="Удалить управляемую структуру ZENTRIX с подтверждением")
    async def reset_server(self, interaction: discord.Interaction):
        if interaction.guild is None:
            await interaction.response.send_message("Команда доступна только на сервере.", ephemeral=True)
            return
        if not interaction.user.guild_permissions.administrator:
            await interaction.response.send_message("Для этой операции требуется право администратора.", ephemeral=True)
            return
        embed = discord.Embed(
            title="Подтверждение очистки ZENTRIX",
            description=(
                "Будут удалены только известные ZENTRIX каналы и пустые роли из каталога. "
                "Категории удаляются только если после этого они пусты. "
                "Каналы неизвестного назначения, роли с участниками, @everyone и сообщения в других каналах сохраняются. "
                "Операцию нельзя отменить."
            ),
            color=discord.Color.red(),
        )
        await interaction.response.send_message(
            embed=embed,
            view=ResetConfirmView(self, interaction.guild.id, interaction.user.id),
            ephemeral=True,
        )

    @app_commands.command(name="setup", description="Автоматически создать структуру сервера ZENTRIX")
    async def setup_server(self, interaction: discord.Interaction):
        guild = interaction.guild
        if guild is None:
            await interaction.response.send_message("Команда доступна только на Discord-сервере.", ephemeral=True)
            return
        permissions = interaction.user.guild_permissions
        if not (permissions.administrator or permissions.manage_guild):
            await interaction.response.send_message("Для настройки нужны права администратора или «Управлять сервером».", ephemeral=True)
            return
        bot_member = guild.me or guild.get_member(self.bot.user.id)
        if bot_member is None or not bot_member.guild_permissions.manage_channels or not bot_member.guild_permissions.manage_roles:
            await interaction.response.send_message(
                "Боту нужны права «Управлять каналами» и «Управлять ролями». Проверьте также, что роль бота выше создаваемых ролей.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        created_roles = []
        created_categories = []
        created_channels = []
        reused_items = []
        try:
            roles = {}
            for name, colour in ROLE_SPECS:
                role = find_role(guild, name)
                if role is None:
                    role = await guild.create_role(
                        name=name,
                        colour=colour,
                        hoist=True,
                        mentionable=False,
                        permissions=discord.Permissions.none(),
                        reason=f"ZENTRIX automatic server setup by {interaction.user}",
                    )
                    created_roles.append(name)
                else:
                    reused_items.append(f"роль {name}")
                roles[name] = role

            everyone = guild.default_role
            staff_overwrites = {
                everyone: discord.PermissionOverwrite(view_channel=False),
                # The bot must retain access to private staff channels so it can configure them.
                bot_member: discord.PermissionOverwrite(
                    view_channel=True,
                    send_messages=True,
                    read_message_history=True,
                    manage_channels=True,
                ),
            }
            for role in roles.values():
                staff_overwrites[role] = discord.PermissionOverwrite(
                    view_channel=True,
                    send_messages=True,
                    read_message_history=True,
                )

            categories = {}
            for category_name in CATEGORY_SPECS:
                category = find_category(guild, category_name)
                if category is None:
                    overwrites = staff_overwrites if category_name == "КОМАНДА" else {
                        everyone: discord.PermissionOverwrite(view_channel=True),
                    }
                    category = await guild.create_category(
                        category_name,
                        overwrites=overwrites,
                        reason=f"ZENTRIX automatic server setup by {interaction.user}",
                    )
                    created_categories.append(category_name)
                else:
                    reused_items.append(f"категория {category_name}")
                    if category_name == "КОМАНДА":
                        current = category.overwrites
                        current[everyone] = discord.PermissionOverwrite(view_channel=False)
                        current[bot_member] = discord.PermissionOverwrite(
                            view_channel=True,
                            send_messages=True,
                            read_message_history=True,
                            manage_channels=True,
                        )
                        for role in roles.values():
                            current[role] = discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True)
                        await category.edit(overwrites=current)
                    else:
                        current = category.overwrites
                        current[everyone] = discord.PermissionOverwrite(view_channel=True)
                        await category.edit(overwrites=current)
                categories[category_name] = category

            # Department categories are private to their own role group and project leadership.
            # The Community category remains visible to all server members.
            for group_name, role_names in ROLE_GROUPS.items():
                department_category_name = category_name_for_group(group_name)
                department_category = find_category(guild, department_category_name)
                department_overwrites = {}
                if group_name == "Сообщество":
                    department_overwrites[everyone] = discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True)
                else:
                    department_overwrites[everyone] = discord.PermissionOverwrite(view_channel=False)
                allowed_role_names = list(role_names)
                for leadership_group in LEADERSHIP_GROUPS:
                    allowed_role_names.extend(ROLE_GROUPS[leadership_group])
                # Explicitly allow the bot into private department categories.
                department_overwrites[bot_member] = discord.PermissionOverwrite(
                    view_channel=True,
                    send_messages=True,
                    read_message_history=True,
                    manage_channels=True,
                )
                for role_name in dict.fromkeys(allowed_role_names):
                    department_role = roles.get(role_name)
                    if department_role is not None:
                        department_overwrites[department_role] = discord.PermissionOverwrite(
                            view_channel=True, send_messages=True, read_message_history=True
                        )
                if department_category is None:
                    department_category = await guild.create_category(
                        department_category_name,
                        overwrites=department_overwrites,
                        reason=f"ZENTRIX department setup by {interaction.user}",
                    )
                    created_categories.append(department_category_name)
                else:
                    reused_items.append(f"категория {department_category_name}")
                    await department_category.edit(overwrites=department_overwrites)
                categories[department_category_name] = department_category
                for department_channel_name in DEPARTMENT_CHANNELS[group_name]:
                    department_channel = find_text_channel(department_category, department_channel_name)
                    if department_channel is None:
                        await guild.create_text_channel(
                            department_channel_name,
                            category=department_category,
                            topic=f"Рабочий канал направления: {group_name}",
                            reason=f"ZENTRIX department setup by {interaction.user}",
                        )
                        created_channels.append(f"#{department_channel_name}")
                    else:
                        reused_items.append(f"#{department_channel_name}")

            channel_map = {}
            for category_name, channel_specs in CATEGORY_SPECS.items():
                category = categories[category_name]
                for channel_name, topic in channel_specs:
                    channel = find_text_channel(category, channel_name)
                    if channel is None:
                        channel = await guild.create_text_channel(
                            channel_name,
                            category=category,
                            topic=topic,
                            reason=f"ZENTRIX automatic server setup by {interaction.user}",
                        )
                        created_channels.append(f"#{channel_name}")
                    else:
                        reused_items.append(f"#{channel_name}")
                        if channel.topic is None:
                            await channel.edit(topic=topic)

                    if category_name == "КОМАНДА":
                        channel_overwrites = channel.overwrites
                        channel_overwrites[everyone] = discord.PermissionOverwrite(view_channel=False)
                        for role in roles.values():
                            channel_overwrites[role] = discord.PermissionOverwrite(
                                view_channel=True, send_messages=True, read_message_history=True
                            )
                        # A channel-level overwrite can override its category; keep bot access explicit.
                        channel_overwrites[bot_member] = discord.PermissionOverwrite(
                            view_channel=True,
                            send_messages=True,
                            read_message_history=True,
                            manage_channels=True,
                        )
                        await channel.edit(overwrites=channel_overwrites)
                    elif channel_name in ("правила", "объявления", "новости"):
                        channel_overwrites = channel.overwrites
                        channel_overwrites[everyone] = discord.PermissionOverwrite(
                            view_channel=True,
                            send_messages=False,
                            read_message_history=True,
                        )
                        await channel.edit(overwrites=channel_overwrites)
                    channel_map[channel_name] = channel

            applications_channel = channel_map["заявки-на-рассмотрение"]
            ticket_panel_channel = channel_map["создать-обращение"]
            support_category = categories["ПОДДЕРЖКА"]
            support_role = roles["Координатор поддержки"]

            with connect() as db:
                db.execute(
                    "INSERT INTO guild_setup_config(guild_id, applications_channel_id, support_category_id, ticket_panel_channel_id, staff_role_id) "
                    "VALUES(?,?,?,?,?) ON CONFLICT(guild_id) DO UPDATE SET "
                    "applications_channel_id=excluded.applications_channel_id, "
                    "support_category_id=excluded.support_category_id, "
                    "ticket_panel_channel_id=excluded.ticket_panel_channel_id, "
                    "staff_role_id=excluded.staff_role_id, updated_at=CURRENT_TIMESTAMP",
                    (guild.id, applications_channel.id, support_category.id, ticket_panel_channel.id, support_role.id),
                )
                db.execute(
                    "INSERT INTO ticket_config(guild_id,category_id,staff_role_id,panel_channel_id) "
                    "VALUES(?,?,?,?) ON CONFLICT(guild_id) DO UPDATE SET "
                    "category_id=excluded.category_id, staff_role_id=excluded.staff_role_id, "
                    "panel_channel_id=excluded.panel_channel_id, updated_at=CURRENT_TIMESTAMP",
                    (guild.id, support_category.id, support_role.id, ticket_panel_channel.id),
                )

            set_module_enabled(guild.id, "tickets", True, interaction.user.id)

            marker = "zentrix-ticket-panel"
            panel_exists = False
            async for message in ticket_panel_channel.history(limit=30):
                if message.author.id == self.bot.user.id and message.embeds:
                    footer = message.embeds[0].footer.text or ""
                    if marker in footer:
                        panel_exists = True
                        break
            if not panel_exists:
                panel_embed = discord.Embed(
                    title="Поддержка ZENTRIX",
                    description="Нажмите «Создать обращение», чтобы открыть приватный канал с сотрудниками поддержки. Обращение увидите только вы, команда поддержки и администрация.",
                    color=discord.Color.blurple(),
                )
                panel_embed.set_footer(text=f"ZENTRIX • {marker}")
                await ticket_panel_channel.send(embed=panel_embed, view=TicketPanelView())

            record_event(
                guild.id,
                interaction.user.id,
                None,
                "server_setup_completed",
                f"Создано ролей: {len(created_roles)}; категорий: {len(created_categories)}; каналов: {len(created_channels)}",
            )

            summary = discord.Embed(
                title="ZENTRIX • Настройка сервера завершена",
                description="Структура создана. Повторный запуск /setup не должен создавать дубликаты.",
                color=discord.Color.green(),
            )
            summary.add_field(name="Новые роли", value=", ".join(created_roles) or "Нет — использованы существующие", inline=False)
            summary.add_field(name="Новые категории", value=", ".join(created_categories) or "Нет — использованы существующие", inline=False)
            summary.add_field(name="Новые каналы", value=", ".join(created_channels) or "Нет — использованы существующие", inline=False)
            summary.add_field(name="Заявки", value=f"Канал рассмотрения: {applications_channel.mention}", inline=False)
            summary.add_field(name="Тикеты", value=f"Панель: {ticket_panel_channel.mention}\nКатегория: {support_category.name}\nРоль поддержки: {support_role.mention}", inline=False)
            summary.set_footer(text=f"Повторно использовано объектов: {len(reused_items)}. Роли созданы без дополнительных Discord-разрешений.")
            await interaction.followup.send(embed=summary, ephemeral=True)

        except discord.Forbidden:
            log.exception("Discord denied permissions during setup in guild %s", guild.id)
            await interaction.followup.send(
                "Discord отказал в одном из действий. Проверьте права «Управлять каналами» и «Управлять ролями», а также положение роли бота. Уже созданные объекты не удалялись.",
                ephemeral=True,
            )
        except Exception:
            log.exception("Automatic server setup failed in guild %s", guild.id)
            await interaction.followup.send(
                "Настройка остановилась из-за ошибки. Уже созданные объекты сохранены; после исправления причины можно безопасно повторить /setup.",
                ephemeral=True,
            )


async def setup(bot):
    await bot.add_cog(ServerSetup(bot))
