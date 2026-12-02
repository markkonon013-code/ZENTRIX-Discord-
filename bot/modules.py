import discord
from discord import app_commands
from discord.ext import commands

from bot.module_config import MODULES, get_module_states, init_module_config, set_module_enabled


def is_manager(interaction: discord.Interaction) -> bool:
    permissions = interaction.user.guild_permissions
    return bool(permissions.administrator or permissions.manage_guild)


class ModuleToggleButton(discord.ui.Button):
    def __init__(self, module_key: str, label: str, enabled: bool):
        super().__init__(
            label=f"{label}: {'ВКЛ' if enabled else 'ВЫКЛ'}",
            style=discord.ButtonStyle.success if enabled else discord.ButtonStyle.secondary,
            custom_id=f"zentrix:module:{module_key}",
        )
        self.module_key = module_key

    async def callback(self, interaction: discord.Interaction):
        if interaction.guild_id is None or not is_manager(interaction):
            await interaction.response.send_message("Недостаточно прав.", ephemeral=True)
            return
        await interaction.response.defer()
        states = get_module_states(interaction.guild_id)
        set_module_enabled(interaction.guild_id, self.module_key, not states[self.module_key], interaction.user.id)
        states = get_module_states(interaction.guild_id)
        await interaction.edit_original_response(
            embed=build_embed(states),
            view=ModulePanel(states),
        )


def build_embed(states: dict[str, bool]) -> discord.Embed:
    embed = discord.Embed(
        title="ZENTRIX • Управление модулями",
        description="Включайте и отключайте функции сервера кнопками ниже. Новые модули по умолчанию выключены или включены согласно их настройке.",
        color=discord.Color.blurple(),
    )
    for key, (label, description) in MODULES.items():
        state = "🟢 Включён" if states.get(key, False) else "⚪ Выключен"
        embed.add_field(name=f"{label} • {state}", value=description, inline=True)
    embed.set_footer(text="Изменения сохраняются в базе данных сервера")
    return embed


class ModulePanel(discord.ui.View):
    def __init__(self, states: dict[str, bool]):
        super().__init__(timeout=300)
        for key, (label, _) in MODULES.items():
            self.add_item(ModuleToggleButton(key, label, states.get(key, False)))


class Modules(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        init_module_config()

    @app_commands.command(name="modules", description="Открыть панель управления модулями ZENTRIX")
    async def modules(self, interaction: discord.Interaction):
        if interaction.guild_id is None or not is_manager(interaction):
            await interaction.response.send_message(
                "Панель доступна администраторам сервера и участникам с правом Manage Server.",
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        states = get_module_states(interaction.guild_id)
        await interaction.edit_original_response(
            embed=build_embed(states),
            view=ModulePanel(states),
        )


async def setup(bot):
    await bot.add_cog(Modules(bot))
