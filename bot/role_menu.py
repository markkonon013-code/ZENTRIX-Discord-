import discord
from discord import app_commands
from discord.ext import commands

from bot.audit import record_event
from bot.database import connect
from bot.module_config import module_enabled


def init_role_menu_db():
    with connect() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS role_menu_entries (
                guild_id INTEGER NOT NULL,
                role_id INTEGER NOT NULL,
                label TEXT NOT NULL,
                PRIMARY KEY (guild_id, role_id)
            )
        """)


def list_role_entries(guild_id: int):
    init_role_menu_db()
    with connect() as db:
        return db.execute(
            "SELECT role_id, label FROM role_menu_entries WHERE guild_id=? ORDER BY label LIMIT 25",
            (guild_id,),
        ).fetchall()


def safe_self_assign_role(role: discord.Role, bot_member: discord.Member, guild: discord.Guild) -> bool:
    blocked = {
        "administrator", "manage_guild", "manage_roles", "manage_channels",
        "manage_webhooks", "manage_messages", "kick_members", "ban_members",
        "moderate_members", "mention_everyone", "view_audit_log",
        "manage_nicknames", "manage_events", "manage_threads",
        "manage_expressions", "manage_emojis", "manage_emojis_and_stickers",
    }
    if role.is_default() or role.managed or role >= bot_member.top_role:
        return False
    # Self-service roles are cosmetic only: no server-level permissions and
    # no channel/category overwrites that grant access to restricted areas.
    if role.permissions.value != 0:
        return False
    for channel in guild.channels:
        overwrite = channel.overwrites_for(role)
        if overwrite.view_channel is True or overwrite.send_messages is True or overwrite.connect is True:
            return False
    return True


class RoleToggleButton(discord.ui.Button):
    def __init__(self, guild_id: int, role_id: int, label: str):
        super().__init__(
            label=label[:80],
            style=discord.ButtonStyle.secondary,
            custom_id=f"zentrix:role-menu:{guild_id}:{role_id}",
        )
        self.guild_id = guild_id
        self.role_id = role_id

    async def callback(self, interaction: discord.Interaction):
        guild = interaction.guild
        if guild is None or guild.id != self.guild_id or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message("Эта кнопка относится к другому серверу.", ephemeral=True)
            return
        if not module_enabled(guild.id, "role_menu"):
            await interaction.response.send_message("Меню ролей отключено администрацией.", ephemeral=True)
            return
        entries = list_role_entries(guild.id)
        if not any(int(row["role_id"]) == self.role_id for row in entries):
            await interaction.response.send_message("Эта роль больше не доступна для самостоятельного выбора.", ephemeral=True)
            return
        role = guild.get_role(self.role_id)
        bot_member = guild.me or guild.get_member(interaction.client.user.id)
        if role is None or bot_member is None or not safe_self_assign_role(role, bot_member, guild):
            await interaction.response.send_message("Эту роль нельзя выдать через меню. Обратитесь к администрации.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            if role in interaction.user.roles:
                await interaction.user.remove_roles(role, reason="ZENTRIX self-service role menu")
                action = "role_menu_removed"
                message = f"Роль **{role.name}** снята."
            else:
                await interaction.user.add_roles(role, reason="ZENTRIX self-service role menu")
                action = "role_menu_added"
                message = f"Роль **{role.name}** выдана."
        except discord.Forbidden:
            await interaction.followup.send("Боту не хватает прав или его роль находится ниже выбранной.", ephemeral=True)
            return
        except discord.HTTPException:
            await interaction.followup.send("Discord не смог изменить роль. Попробуйте позже.", ephemeral=True)
            return
        record_event(guild.id, interaction.user.id, interaction.user.id, action, f"Роль: {role.id}")
        await interaction.followup.send(message, ephemeral=True)


class RoleMenuView(discord.ui.View):
    def __init__(self, guild_id: int, entries=None):
        super().__init__(timeout=None)
        for row in entries if entries is not None else list_role_entries(guild_id):
            self.add_item(RoleToggleButton(guild_id, int(row["role_id"]), str(row["label"])))


class RoleMenu(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        init_role_menu_db()
        with connect() as db:
            guild_ids = db.execute(
                "SELECT DISTINCT guild_id FROM role_menu_entries"
            ).fetchall()
        for row in guild_ids:
            entries = list_role_entries(int(row["guild_id"]))
            if entries:
                bot.add_view(RoleMenuView(int(row["guild_id"]), entries))

    def manager(self, interaction: discord.Interaction) -> bool:
        permissions = interaction.user.guild_permissions
        return bool(permissions.administrator or permissions.manage_roles)

    @app_commands.command(name="role_menu_add", description="Добавить безопасную роль в меню самостоятельного выбора")
    @app_commands.describe(role="Роль без административных прав", label="Название кнопки")
    async def role_menu_add(self, interaction: discord.Interaction, role: discord.Role, label: app_commands.Range[str, 1, 80]):
        guild = interaction.guild
        if guild is None or not self.manager(interaction):
            await interaction.response.send_message("Нужны права администратора или «Управлять ролями».", ephemeral=True)
            return
        if not module_enabled(guild.id, "role_menu"):
            await interaction.response.send_message("Сначала включите Role Menu через /modules.", ephemeral=True)
            return
        bot_member = guild.me or guild.get_member(self.bot.user.id)
        actor_member = interaction.user if isinstance(interaction.user, discord.Member) else None
        actor_can_manage = bool(
            actor_member and (
                actor_member.id == guild.owner_id or role < actor_member.top_role
            )
        )
        if bot_member is None or not actor_can_manage or not safe_self_assign_role(role, bot_member):
            await interaction.response.send_message(
                "Эта роль не подходит для самостоятельной выдачи: она управляемая, выше роли бота или содержит опасные права.",
                ephemeral=True,
            )
            return
        entries = list_role_entries(guild.id)
        if not any(int(row["role_id"]) == role.id for row in entries) and len(entries) >= 25:
            await interaction.response.send_message("В меню уже 25 ролей. Удалите одну перед добавлением.", ephemeral=True)
            return
        with connect() as db:
            db.execute("""
                INSERT INTO role_menu_entries(guild_id, role_id, label) VALUES(?,?,?)
                ON CONFLICT(guild_id, role_id) DO UPDATE SET label=excluded.label
            """, (guild.id, role.id, str(label)))
        record_event(guild.id, interaction.user.id, role.id, "role_menu_configured", f"Добавлена роль {role.name}")
        await interaction.response.send_message(
            f"Роль **{role.name}** добавлена. Опубликуйте обновлённое меню командой /role_menu_publish.",
            ephemeral=True,
        )

    @app_commands.command(name="role_menu_remove", description="Убрать роль из меню самостоятельного выбора")
    async def role_menu_remove(self, interaction: discord.Interaction, role: discord.Role):
        guild = interaction.guild
        if guild is None or not self.manager(interaction):
            await interaction.response.send_message("Нужны права администратора или «Управлять ролями».", ephemeral=True)
            return
        with connect() as db:
            cursor = db.execute(
                "DELETE FROM role_menu_entries WHERE guild_id=? AND role_id=?",
                (guild.id, role.id),
            )
        if cursor.rowcount:
            record_event(guild.id, interaction.user.id, role.id, "role_menu_configured", f"Удалена роль {role.name}")
            await interaction.response.send_message(f"Роль **{role.name}** удалена из меню. Старые кнопки для неё больше не сработают.", ephemeral=True)
        else:
            await interaction.response.send_message("Эта роль не найдена в меню.", ephemeral=True)

    @app_commands.command(name="role_menu_publish", description="Опубликовать меню самостоятельного выбора ролей")
    async def role_menu_publish(self, interaction: discord.Interaction, channel: discord.TextChannel):
        guild = interaction.guild
        if guild is None or not self.manager(interaction):
            await interaction.response.send_message("Нужны права администратора или «Управлять ролями».", ephemeral=True)
            return
        if not module_enabled(guild.id, "role_menu"):
            await interaction.response.send_message("Сначала включите Role Menu через /modules.", ephemeral=True)
            return
        entries = list_role_entries(guild.id)
        if not entries:
            await interaction.response.send_message("Сначала добавьте роли командой /role_menu_add.", ephemeral=True)
            return
        bot_member = guild.me or guild.get_member(self.bot.user.id)
        if bot_member is None:
            await interaction.response.send_message("Не удалось определить участника бота на сервере.", ephemeral=True)
            return
        if not channel.permissions_for(bot_member).send_messages or not channel.permissions_for(bot_member).embed_links:
            await interaction.response.send_message("Боту нужны права отправки сообщений и встраивания ссылок в выбранный канал.", ephemeral=True)
            return
        embed = discord.Embed(
            title="ZENTRIX • Выбор ролей",
            description="Нажмите кнопку, чтобы получить роль. Повторное нажатие снимет её.",
            color=discord.Color.blurple(),
        )
        view = RoleMenuView(guild.id, entries)
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            await channel.send(embed=embed, view=view)
        except discord.HTTPException:
            await interaction.followup.send("Не удалось опубликовать меню. Проверьте права бота.", ephemeral=True)
            return
        self.bot.add_view(view)
        record_event(guild.id, interaction.user.id, None, "role_menu_published", f"Канал: {channel.id}; ролей: {len(entries)}")
        await interaction.followup.send(f"Меню ролей опубликовано в {channel.mention}.", ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(RoleMenu(bot))
