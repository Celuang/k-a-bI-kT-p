import discord
from discord.ext import commands
from discord import app_commands
import asyncio
import os
from datetime import datetime

# ──────────────────────────────────────────
#  НАСТРОЙКИ — замени под свой сервер
# ──────────────────────────────────────────
BOT_TOKEN = os.environ["MTUxMDI1Njg5OTQ0OTI5MDk2NQ.GnGoWo.EPXPM4qjNJ4H2e528ZnaEwLEpERMKIiKT4UC6s"]    # токен берётся из переменной окружения Railway
MAX_SLOTS = 20                          # максимальное количество участников
# ──────────────────────────────────────────

intents = discord.Intents.default()
intents.message_content = True
intents.members = True

bot = commands.Bot(command_prefix="!", intents=intents)

# Хранилище активных войн: channel_id -> WarSession
active_wars: dict[int, "WarSession"] = {}


class WarSession:
    def __init__(self, title: str, organizer: discord.Member):
        self.title = title
        self.organizer = organizer
        self.participants: list[discord.Member] = []
        self.waitlist: list[discord.Member] = []
        self.started_at = datetime.now()
        self.message: discord.Message | None = None
        self.closed = False

    def add(self, member: discord.Member) -> str:
        """Добавить участника. Возвращает статус: 'added' / 'waitlist' / 'already'"""
        if member in self.participants or member in self.waitlist:
            return "already"
        if len(self.participants) < MAX_SLOTS:
            self.participants.append(member)
            return "added"
        else:
            self.waitlist.append(member)
            return "waitlist"

    def remove(self, member: discord.Member) -> str:
        """Убрать участника. Возвращает 'removed' / 'not_found'"""
        if member in self.participants:
            self.participants.remove(member)
            # Переместить первого из waitlist в основной состав
            if self.waitlist:
                promoted = self.waitlist.pop(0)
                self.participants.append(promoted)
                return f"removed_promoted:{promoted.id}"
            return "removed"
        if member in self.waitlist:
            self.waitlist.remove(member)
            return "removed_wait"
        return "not_found"

    @property
    def is_full(self):
        return len(self.participants) >= MAX_SLOTS

    def build_embed(self) -> discord.Embed:
        filled = len(self.participants)
        color = discord.Color.green() if not self.is_full else discord.Color.red()

        embed = discord.Embed(
            title=f"⚔️  {self.title}",
            description=(
                f"Нажми **Участвовать** чтобы записаться.\n"
                f"Нажми **Выйти** чтобы освободить место.\n\n"
                f"Слоты: **{filled}/{MAX_SLOTS}**"
                + (" 🔴 *НАБОР ЗАКРЫТ*" if self.is_full else " 🟢")
            ),
            color=color,
            timestamp=self.started_at,
        )

        # Основной состав
        if self.participants:
            roster = "\n".join(
                f"`{i+1:02d}.` {m.mention}" for i, m in enumerate(self.participants)
            )
        else:
            roster = "*пока никого нет*"
        embed.add_field(name=f"🎮 Состав ({filled}/{MAX_SLOTS})", value=roster, inline=False)

        # Лист ожидания
        if self.waitlist:
            wl = "\n".join(
                f"`{i+1}.` {m.mention}" for i, m in enumerate(self.waitlist)
            )
            embed.add_field(name=f"⏳ Лист ожидания ({len(self.waitlist)})", value=wl, inline=False)

        embed.set_footer(text=f"Организатор: {self.organizer.display_name}")
        return embed


class SignupView(discord.ui.View):
    def __init__(self, session: WarSession):
        super().__init__(timeout=None)  # не истекает само по себе
        self.session = session

    @discord.ui.button(label="✅  Участвовать", style=discord.ButtonStyle.success, custom_id="war_join")
    async def join(self, interaction: discord.Interaction, button: discord.ui.Button):
        session = self.session
        if session.closed:
            await interaction.response.send_message("❌ Запись уже закрыта.", ephemeral=True)
            return

        result = session.add(interaction.user)

        if result == "already":
            await interaction.response.send_message("⚠️ Ты уже в списке!", ephemeral=True)
            return

        await interaction.response.defer()

        if result == "waitlist":
            await interaction.followup.send(
                f"⏳ {interaction.user.mention}, основной состав заполнен — ты добавлен в **лист ожидания** (#{len(session.waitlist)}).",
                ephemeral=True,
            )
        else:
            await interaction.followup.send(
                f"✅ {interaction.user.mention}, ты записан! Место **#{len(session.participants)}**.",
                ephemeral=True,
            )

        await session.message.edit(embed=session.build_embed(), view=self)

        # Автозакрытие при заполнении
        if session.is_full and not session.closed:
            session.closed = True
            await _announce_full(interaction.channel, session)

    @discord.ui.button(label="❌  Выйти", style=discord.ButtonStyle.danger, custom_id="war_leave")
    async def leave(self, interaction: discord.Interaction, button: discord.ui.Button):
        session = self.session
        result = session.remove(interaction.user)

        if result == "not_found":
            await interaction.response.send_message("⚠️ Тебя нет в списке.", ephemeral=True)
            return

        await interaction.response.defer()

        if result.startswith("removed_promoted"):
            promoted_id = int(result.split(":")[1])
            promoted = interaction.guild.get_member(promoted_id)
            await interaction.followup.send(
                f"🔄 {interaction.user.mention} вышел. "
                + (f"{promoted.mention} перемещён из листа ожидания в состав!" if promoted else ""),
                ephemeral=False,
            )
        elif result == "removed_wait":
            await interaction.followup.send(
                f"✅ {interaction.user.mention}, ты убран из листа ожидания.", ephemeral=True
            )
        else:
            await interaction.followup.send(
                f"✅ {interaction.user.mention}, ты вышел из состава.", ephemeral=True
            )

        session.closed = False  # снова открываем запись если было закрыто
        await session.message.edit(embed=session.build_embed(), view=self)


async def _announce_full(channel: discord.TextChannel, session: WarSession):
    """Финальное объявление при заполнении 20/20"""
    roster_lines = "\n".join(
        f"`{i+1:02d}.` {m.mention}  —  {m.display_name}"
        for i, m in enumerate(session.participants)
    )

    embed = discord.Embed(
        title=f"🏁  СОСТАВ СФОРМИРОВАН — {session.title}",
        description=(
            f"Все **{MAX_SLOTS}** мест заняты. Список участников зафиксирован.\n\n"
            f"{roster_lines}"
        ),
        color=discord.Color.gold(),
        timestamp=datetime.now(),
    )
    embed.set_footer(text=f"Организатор: {session.organizer.display_name}")

    wl_mention = ""
    if session.waitlist:
        wl_mention = "  |  Лист ожидания: " + ", ".join(m.mention for m in session.waitlist)

    await channel.send(
        content=f"@everyone ⚔️ **{session.title}** — состав набран!{wl_mention}",
        embed=embed,
        allowed_mentions=discord.AllowedMentions(everyone=True),
    )


# ──────────────────────────────────────────
#  SLASH-КОМАНДЫ
# ──────────────────────────────────────────

@bot.tree.command(name="война", description="Открыть запись на войну семей")
@app_commands.describe(название="Название события, например: Война семей 20x20")
@app_commands.checks.has_permissions(manage_messages=True)
async def war_start(interaction: discord.Interaction, название: str = "Война семей 20x20"):
    channel_id = interaction.channel_id

    if channel_id in active_wars:
        await interaction.response.send_message(
            "⚠️ В этом канале уже идёт запись. Сначала закрой её командой `/закрыть`.",
            ephemeral=True,
        )
        return

    session = WarSession(title=название, organizer=interaction.user)
    view = SignupView(session)

    await interaction.response.send_message(
        embed=session.build_embed(), view=view
    )
    session.message = await interaction.original_response()
    active_wars[channel_id] = session


@bot.tree.command(name="закрыть", description="Принудительно закрыть запись и объявить состав")
@app_commands.checks.has_permissions(manage_messages=True)
async def war_close(interaction: discord.Interaction):
    channel_id = interaction.channel_id
    session = active_wars.get(channel_id)

    if not session:
        await interaction.response.send_message("⚠️ Нет активной записи в этом канале.", ephemeral=True)
        return

    session.closed = True
    del active_wars[channel_id]

    await interaction.response.send_message("✅ Запись закрыта, объявляю состав...", ephemeral=True)
    await _announce_full(interaction.channel, session)


@bot.tree.command(name="статус", description="Показать текущий список участников")
async def war_status(interaction: discord.Interaction):
    session = active_wars.get(interaction.channel_id)
    if not session:
        await interaction.response.send_message("Нет активной записи в этом канале.", ephemeral=True)
        return
    await interaction.response.send_message(embed=session.build_embed(), ephemeral=True)


@bot.tree.command(name="очистить", description="Полностью сбросить текущую запись")
@app_commands.checks.has_permissions(administrator=True)
async def war_reset(interaction: discord.Interaction):
    channel_id = interaction.channel_id
    if channel_id in active_wars:
        del active_wars[channel_id]
        await interaction.response.send_message("🗑️ Запись сброшена.", ephemeral=True)
    else:
        await interaction.response.send_message("Нет активной записи.", ephemeral=True)


# ──────────────────────────────────────────
#  ЗАПУСК
# ──────────────────────────────────────────

@bot.event
async def on_ready():
    await bot.tree.sync()
    print(f"✅ Бот запущен: {bot.user} (ID: {bot.user.id})")
    print(f"   Слэш-команды синхронизированы.")


bot.run(BOT_TOKEN)
