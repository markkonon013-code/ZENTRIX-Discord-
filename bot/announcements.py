import logging

import discord
from discord import app_commands
from discord.ext import commands

from bot.audit import record_event
from bot.module_config import module_enabled

log = logging.getLogger("zentrix.announcements")


def can_manage_announcements(interaction: discord.Interaction) -> bool:
    if interaction.guild is None:
        return False
    permissions = interaction.user.guild_permissions
    return bool(permissions.administrator or permissions.manage_guild)


class AnnouncementModal(discord.ui.Modal, title="Новое объявление ZENTRIX"):
    def __init__(self, target_channel_id: int) -> None:
        super().__init__()
        self.target_channel_id = target_channel_id

    title_input = discord.ui.TextInput(
        label="Заголовок",
        placeholder="Например: Важное собрание руководства",
        min_length=3,
        max_length=256,
        required=True,
    )
    body_input = discord.ui.TextInput(
        label="Текст объявления",
        placeholder="Поддерживается разметка Discord: **жирный**, *курсив*, списки, ссылки...",
        style=discord.TextStyle.paragraph,
        min_length=1,
        max_length=4000,
        required=True,
    )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Объявления можно публиковать только на сервере.", ephemeral=True)
            return
        if not can_manage_announcements(interaction):
            await interaction.response.send_message(
                "Недостаточно прав. Требуется право «Управлять сервером» или «Администратор».",
                ephemeral=True,
            )
            return
        if not module_enabled(interaction.guild.id, "announcements"):
            await interaction.response.send_message("Модуль объявлений отключён администрацией.", ephemeral=True)
            return

        channel = interaction.guild.get_channel(self.target_channel_id)
        if not isinstance(channel, discord.TextChannel):
            await interaction.response.send_message(
                "Выбранный канал больше недоступен. Откройте панель и выберите другой канал.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        bot_member = interaction.guild.get_member(interaction.client.user.id)
        permissions = channel.permissions_for(bot_member) if bot_member else None
        if not permissions or not (permissions.view_channel and permissions.send_messages and permissions.embed_links):
            await interaction.followup.send(
                "У бота нет прав «Просмотр канала», «Отправка сообщений» и «Встраивание ссылок» в выбранном канале.",
                ephemeral=True,
            )
            return

        embed = discord.Embed(
            title=str(self.title_input),
            description=str(self.body_input),
            color=discord.Color.blurple(),
            timestamp=discord.utils.utcnow(),
        )
        embed.set_author(name=interaction.guild.name)
        embed.set_footer(text=f"Опубликовано: {interaction.user.display_name}")

        try:
            await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
        except discord.Forbidden:
            await interaction.followup.send(
                "Discord запретил публикацию в выбранном канале. Проверьте права бота.",
                ephemeral=True,
            )
            return
        except discord.HTTPException:
            log.exception("Discord rejected an announcement in guild %s", interaction.guild.id)
            await interaction.followup.send("Discord не смог опубликовать объявление. Попробуйте ещё раз.", ephemeral=True)
            return

        record_event(
            interaction.guild.id,
            interaction.user.id,
            None,
            "announcement_published",
            f"Канал {channel.id}; заголовок: {str(self.title_input)[:200]}",
        )
        await interaction.followup.send(f"Объявление опубликовано в {channel.mention}.", ephemeral=True)


class AnnouncementTargetView(discord.ui.View):
    def __init__(self) -> None:
        super().__init__(timeout=180)
        self.target_channel: discord.TextChannel | None = None

    @discord.ui.select(
        cls=discord.ui.ChannelSelect,
        channel_types=[discord.ChannelType.text],
        placeholder="Выберите канал для публикации",
        min_values=1,
        max_values=1,
    )
    async def choose_channel(
        self,
        interaction: discord.Interaction,
        select: discord.ui.ChannelSelect,
    ) -> None:
        channel = select.values[0]
        if not isinstance(channel, discord.TextChannel):
            await interaction.response.send_message("Выберите обычный текстовый канал.", ephemeral=True)
            return
        self.target_channel = channel
        self.continue_button.disabled = False
        await interaction.response.edit_message(
            content=f"Канал публикации: {channel.mention}. Нажмите «Продолжить».",
            view=self,
        )

    @discord.ui.button(label="Продолжить", style=discord.ButtonStyle.primary, emoji="➡️", disabled=True)
    async def continue_button(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        if self.target_channel is None:
            await interaction.response.send_message("Сначала выберите канал.", ephemeral=True)
            return
        await interaction.response.send_modal(AnnouncementModal(self.target_channel.id))


class AnnouncementPanelView(discord.ui.View):
    def __init__(self) -> None:
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Создать объявление",
        style=discord.ButtonStyle.primary,
        emoji="📢",
        custom_id="zentrix:announcements:create",
    )
    async def create_announcement(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        if interaction.guild is None:
            await interaction.response.send_message(
                "Эта панель работает только на сервере.",
                ephemeral=True,
            )
            return
        if not can_manage_announcements(interaction):
            await interaction.response.send_message(
                "Создавать объявления могут только администраторы и участники с правом «Управлять сервером».",
                ephemeral=True,
            )
            return
        if not module_enabled(interaction.guild.id, "announcements"):
            await interaction.response.send_message(
                "Модуль объявлений отключён администрацией.",
                ephemeral=True,
            )
            return
        await interaction.response.send_message(
            "Сначала выберите канал, в который нужно опубликовать объявление.",
            view=AnnouncementTargetView(),
            ephemeral=True,
        )


class Announcements(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @app_commands.command(
        name="announcement_panel",
        description="Установить панель создания объявлений в выбранном канале",
    )
    @app_commands.describe(channel="Канал, в котором будет панель и публикации")
    async def announcement_panel(
        self,
        interaction: discord.Interaction,
        channel: discord.TextChannel,
    ) -> None:
        if not can_manage_announcements(interaction):
            await interaction.response.send_message(
                "Команда доступна администраторам и участникам с правом «Управлять сервером».",
                ephemeral=True,
            )
            return
        if not module_enabled(interaction.guild_id, "announcements"):
            await interaction.response.send_message(
                "Сначала включите модуль «Объявления» через /modules.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        bot_member = interaction.guild.me
        permissions = channel.permissions_for(bot_member)
        if not (permissions.view_channel and permissions.send_messages and permissions.embed_links):
            await interaction.followup.send(
                "Боту нужны права «Просмотр канала», «Отправка сообщений» и «Встраивание ссылок» в выбранном канале.",
                ephemeral=True,
            )
            return

        embed = discord.Embed(
            title="📢 Центр объявлений ZENTRIX",
            description=(
                "Нажмите кнопку ниже, чтобы создать официальное объявление.\n\n"
                "**Доступно руководству и администрации.**\n"
                "После нажатия кнопки выберите канал публикации. "
                "В тексте поддерживается разметка Discord: **жирный**, *курсив*, "
                "__подчёркивание__, ~~зачёркивание~~, код, цитаты, списки и ссылки."
            ),
            color=discord.Color.blurple(),
        )
        embed.set_footer(text="ZENTRIX • Система объявлений")
        try:
            await channel.send(
                embed=embed,
                view=AnnouncementPanelView(),
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except discord.Forbidden:
            await interaction.followup.send(
                "Discord запретил отправить панель. Проверьте права бота в канале.",
                ephemeral=True,
            )
            return
        record_event(
            interaction.guild.id,
            interaction.user.id,
            None,
            "announcement_panel_created",
            f"Канал {channel.id}",
        )
        await interaction.followup.send(
            f"Панель объявлений установлена в {channel.mention}.",
            ephemeral=True,
        )


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Announcements(bot))
    bot.add_view(AnnouncementPanelView())
