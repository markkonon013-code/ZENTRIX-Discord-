import json
import logging
import os
import sqlite3
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands

from bot.audit import record_event\nfrom bot.database import connect

log = logging.getLogger("zentrix.tests")
TIME_LIMIT_SECONDS = 15 * 60
PASS_PERCENT = 70

# Starter question bank. Replace or extend these questions for the team's actual rules.
QUESTION_BANK = {
    "Помощник": [
        ("Участник обратился с обычным вопросом. Что сделать сначала?",
         ["Проигнорировать", "Уточнить проблему и спокойно помочь", "Сразу выдать наказание", "Удалить сообщение"], 1),
        ("Вы не знаете точный ответ. Как поступить?",
         ["Придумать ответ", "Попросить пароль пользователя", "Передать вопрос ответственному сотруднику", "Закрыть обращение"], 2),
        ("Как следует общаться с участниками?",
         ["Вежливо и нейтрально", "Грубо, если участник ошибся", "Только приказами", "Не отвечать новичкам"], 0),
        ("Участник прислал личные данные в общий чат. Что делать?",
         ["Распространить их", "Не обращать внимания", "Попросить прислать ещё", "Скрыть сообщение по правилам и сообщить ответственным"], 3),
        ("Когда нужно передать ситуацию старшему составу?",
         ["Никогда", "Если вопрос выходит за ваши полномочия", "При каждом приветствии", "Только после спора"], 1),
    ],
    "Модератор": [
        ("Как правильно реагировать на нарушение правил?",
         ["Оценить контекст и применить предусмотренную правилами меру", "Наказать без проверки", "Спорить с участником", "Удалить все сообщения канала"], 0),
        ("Участник оспаривает наказание. Что делать?",
         ["Усилить наказание за спор", "Публично высмеять", "Спокойно объяснить причину и направить к процедуре апелляции", "Игнорировать всегда"], 2),
        ("Как поступить при сомнении в нарушении?",
         ["Выдать максимальное наказание", "Проверить контекст или обратиться к старшему модератору", "Удалить аккаунт", "Обвинить участника"], 1),
        ("Можно ли использовать полномочия для личного конфликта?",
         ["Да, если конфликт серьёзный", "Только ночью", "Если никто не видит", "Нет, решения должны быть беспристрастными"], 3),
        ("Что важно фиксировать после серьёзного действия модерации?",
         ["Основание и необходимые доказательства в служебном журнале", "Личные догадки", "Пароли участников", "Ничего"], 0),
    ],
    "Администратор": [
        ("Что делать перед изменением важных настроек сервера?",
         ["Менять всё сразу", "Проверить необходимость, последствия и согласование", "Удалить резервные копии", "Выдать всем права администратора"], 1),
        ("Сотрудник пожаловался на другого сотрудника. Как действовать?",
         ["Автоматически поддержать знакомого", "Опубликовать жалобу в общем чате", "Проверить факты объективно и сохранить конфиденциальность", "Игнорировать"], 2),
        ("Как выдавать роли и права?",
         ["По принципу минимально необходимых полномочий", "Всем одинаковые права администратора", "По просьбе любого участника", "Без проверки"], 0),
        ("Обнаружена утечка секретного токена бота. Что делать?",
         ["Оставить как есть", "Опубликовать токен повторно", "Попросить участников проверить его", "Немедленно отозвать/перевыпустить секрет и проверить доступы"], 3),
        ("Как проводить спорное кадровое решение?",
         ["Без объяснений", "По установленной процедуре, с фиксацией решения", "По личной симпатии", "Голосованием случайных участников"], 1),
    ],
}


mport json
import logging
import os
import sqlite3
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands

from bot.audit import record_event\nfrom bot.database import connect

log = logging.getLogger("zentrix.tests")
TIME_LIMIT_SECONDS = 15 * 60
PASS_PERCENT = 70

# Starter question bank. Replace or extend these questions for the team's actual rules.
QUESTION_BANK = {
    "Помощник": [
        ("Участник обратился с обычным вопросом. Что сделать сначала?",
         ["Проигнорировать", "Уточнить проблему и спокойно помочь", "Сразу выдать наказание", "Удалить сообщение"], 1),
        ("Вы не знаете точный ответ. Как поступить?",
         ["Придумать ответ", "Попросить пароль пользователя", "Передать вопрос ответственному сотруднику", "Закрыть обращение"], 2),
        ("Как следует общаться с участниками?",
         ["Вежливо и нейтрально", "Грубо, если участник ошибся", "Только приказами", "Не отвечать новичкам"], 0),
        ("Участник прислал личные данные в общий чат. Что делать?",
         ["Распространить их", "Не обращать внимания", "Попросить прислать ещё", "Скрыть сообщение по правилам и сообщить ответственным"], 3),
        ("Когда нужно передать ситуацию старшему составу?",
         ["Никогда", "Если вопрос выходит за ваши полномочия", "При каждом приветствии", "Только после спора"], 1),
    ],
    "Модератор": [
        ("Как правильно реагировать на нарушение правил?",
         ["Оценить контекст и применить предусмотренную правилами меру", "Наказать без проверки", "Спорить с участником", "Удалить все сообщения канала"], 0),
        ("Участник оспаривает наказание. Что делать?",
         ["Усилить наказание за спор", "Публично высмеять", "Спокойно объяснить причину и направить к процедуре апелляции", "Игнорировать всегда"], 2),
        ("Как поступить при сомнении в нарушении?",
         ["Выдать максимальное наказание", "Проверить контекст или обратиться к старшему модератору", "Удалить аккаунт", "Обвинить участника"], 1),
        ("Можно ли использовать полномочия для личного конфликта?",
         ["Да, если конфликт серьёзный", "Только ночью", "Если никто не видит", "Нет, решения должны быть беспристрастными"], 3),
        ("Что важно фиксировать после серьёзного действия модерации?",
         ["Основание и необходимые доказательства в служебном журнале", "Личные догадки", "Пароли участников", "Ничего"], 0),
    ],
    "Администратор": [
        ("Что делать перед изменением важных настроек сервера?",
         ["Менять всё сразу", "Проверить необходимость, последствия и согласование", "Удалить резервные копии", "Выдать всем права администратора"], 1),
        ("Сотрудник пожаловался на другого сотрудника. Как действовать?",
         ["Автоматически поддержать знакомого", "Опубликовать жалобу в общем чате", "Проверить факты объективно и сохранить конфиденциальность", "Игнорировать"], 2),
        ("Как выдавать роли и права?",
         ["По принципу минимально необходимых полномочий", "Всем одинаковые права администратора", "По просьбе любого участника", "Без проверки"], 0),
        ("Обнаружена утечка секретного токена бота. Что делать?",
         ["Оставить как есть", "Опубликовать токен повторно", "Попросить участников проверить его", "Немедленно отозвать/перевыпустить секрет и проверить доступы"], 3),
        ("Как проводить спорное кадровое решение?",
         ["Без объяснений", "По установленной процедуре, с фиксацией решения", "По личной симпатии", "Голосованием случайных участников"], 1),
    ],
}


def connect():
    path = Path(os.getenv("DATABASE_PATH", "./data/zentrix.sqlite3"))
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    return db


def init_db():
    with connect() as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS test_attempts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                position TEXT NOT NULL,
                questions_json TEXT NOT NULL,
                answers_json TEXT NOT NULL DEFAULT '[]',
                current_index INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'in_progress',
                score INTEGER,
                total INTEGER NOT NULL,
                started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                finished_at TEXT
            )
        """)
        db.execute("""
            CREATE INDEX IF NOT EXISTS idx_test_user_status
            ON test_attempts(user_id, status)
        """)


def create_attempt(guild_id: int, user_id: int, position: str) -> int:
    questions = QUESTION_BANK[position]
    with connect() as db:
        cursor = db.execute(
            "INSERT INTO test_attempts(guild_id,user_id,position,questions_json,total) VALUES(?,?,?,?,?)",
            (guild_id, user_id, position, json.dumps(questions, ensure_ascii=False), len(questions)),
        )
        return int(cursor.lastrowid)


def active_attempt(user_id: int) -> bool:
    with connect() as db:
        return db.execute(
            "SELECT 1 FROM test_attempts WHERE user_id=? AND status='in_progress'",
            (user_id,),
        ).fetchone() is not None


def load_attempt(attempt_id: int):
    with connect() as db:
        return db.execute("SELECT * FROM test_attempts WHERE id=?", (attempt_id,)).fetchone()


def record_answer(attempt_id: int, user_id: int, question_index: int, answer: int):
    with connect() as db:
        row = db.execute(
            "SELECT * FROM test_attempts WHERE id=? AND user_id=? AND status='in_progress'",
            (attempt_id, user_id),
        ).fetchone()
        if row is None or int(row["current_index"]) != question_index:
            return None
        answers = json.loads(row["answers_json"])
        answers.append(answer)
        next_index = question_index + 1
        db.execute(
            "UPDATE test_attempts SET answers_json=?, current_index=? WHERE id=?",
            (json.dumps(answers), next_index, attempt_id),
        )
        return answers, next_index, json.loads(row["questions_json"])


def finish_attempt(attempt_id: int, status: str):
    with connect() as db:
        row = db.execute("SELECT * FROM test_attempts WHERE id=?", (attempt_id,)).fetchone()
        if row is None or row["status"] != "in_progress":
            return None
        questions = json.loads(row["questions_json"])
        answers = json.loads(row["answers_json"])
        score = sum(1 for q, a in zip(questions, answers) if q[2] == a)
        percent = round(score / len(questions) * 100) if questions else 0
        final_status = "passed" if status == "completed" and percent >= PASS_PERCENT else status
        if status == "completed" and percent < PASS_PERCENT:
            final_status = "failed"
        db.execute(
            "UPDATE test_attempts SET status=?, score=?, finished_at=CURRENT_TIMESTAMP WHERE id=? AND status='in_progress'",
            (final_status, score, attempt_id),
        )
        return final_status, score, len(questions), percent, int(row["user_id"]), row["position"], int(row["guild_id"])


class QuestionView(discord.ui.View):
    def __init__(self, attempt_id: int, user_id: int, question_index: int, question):
        super().__init__(timeout=TIME_LIMIT_SECONDS)
        self.attempt_id = attempt_id
        self.user_id = user_id
        self.question_index = question_index
        self.question = question
        for index, option in enumerate(question[1]):
            button = discord.ui.Button(
                label=f"{chr(65 + index)}. {option[:65]}",
                style=discord.ButtonStyle.primary,
                custom_id=f"zentrix:test:{attempt_id}:{question_index}:{index}",
            )
            button.callback = self.make_callback(index)
            self.add_item(button)

    def make_callback(self, answer_index: int):
        async def callback(interaction: discord.Interaction):
            if interaction.user.id != self.user_id:
                await interaction.response.send_message("Этот тест назначен другому участнику.", ephemeral=True)
                return
            result = record_answer(self.attempt_id, self.user_id, self.question_index, answer_index)
            if result is None:
                await interaction.response.send_message("Ответ уже принят или тест завершён.", ephemeral=True)
                return
            answers, next_index, questions = result
            if next_index >= len(questions):
                outcome = finish_attempt(self.attempt_id, "completed")
                if outcome is None:
                    await interaction.response.send_message("Тест уже завершён.", ephemeral=True)
                    return
                status, score, total, percent, _, position, guild_id = outcome
                passed = status == "passed"
                embed = discord.Embed(
                    title="Результат тестирования",
                    description=(
                        f"Должность: **{position}**\n"
                        f"Результат: **{score}/{total} ({percent}%)**\n"
                        f"Статус: **{'Пройден' if passed else 'Не пройден'}**\n"
                        f"Проходной балл: **{PASS_PERCENT}%**"
                    ),
                    color=discord.Color.green() if passed else discord.Color.red(),
                )
                record_event(guild_id, self.user_id, self.user_id, f"test_{status}", f"Попытка #{self.attempt_id}; должность: {position}; результат: {score}/{total} ({percent}%)")
                await interaction.response.edit_message(embed=embed, view=None)
                return
            await interaction.response.edit_message(
                embed=question_embed(questions[next_index], next_index, len(questions)),
                view=QuestionView(self.attempt_id, self.user_id, next_index, questions[next_index]),
            )
        return callback

    async def on_timeout(self):
        outcome = finish_attempt(self.attempt_id, "timed_out")
        if outcome is None:
            return
        _, score, total, _, user_id, position, guild_id = outcome
        record_event(guild_id, user_id, user_id, "test_timed_out", f"Попытка #{self.attempt_id}; должность: {position}; ответов: {score}/{total}")
        try:
            channel = self.message.channel if self.message else None
            if channel:
                await channel.send(
                    f"<@{self.user_id}> Время тестирования истекло. Попытка не засчитана.",
                    allowed_mentions=discord.AllowedMentions(users=True),
                )
        except (discord.HTTPException, AttributeError):
            log.exception("Could not notify about timed out test %s", self.attempt_id)


def question_embed(question, index: int, total: int):
    embed = discord.Embed(
        title=f"Тестирование • Вопрос {index + 1}/{total}",
        description=question[0],
        color=discord.Color.blurple(),
    )
    embed.set_footer(text=f"На весь тест отведено {TIME_LIMIT_SECONDS // 60} минут")
    return embed


class Tests(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        init_db()

    @app_commands.command(name="test_send", description="Отправить кандидату тест в личные сообщения")
    @app_commands.describe(candidate="Кандидат", position="Должность для тестирования")
    @app_commands.choices(position=[
        app_commands.Choice(name="Помощник", value="Помощник"),
        app_commands.Choice(name="Модератор", value="Модератор"),
        app_commands.Choice(name="Администратор", value="Администратор"),
    ])
    async def test_send(
        self,
        interaction: discord.Interaction,
        candidate: discord.Member,
        position: app_commands.Choice[str],
    ):
        permissions = interaction.user.guild_permissions
        if not (permissions.administrator or permissions.manage_guild):
            await interaction.response.send_message("Команда доступна только администрации.", ephemeral=True)
            return
        if active_attempt(candidate.id):
            await interaction.response.send_message("У кандидата уже есть активный тест.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        attempt_id = create_attempt(interaction.guild_id, candidate.id, position.value)
        questions = QUESTION_BANK[position.value]
        try:
            message = await candidate.send(
                embed=question_embed(questions[0], 0, len(questions)),
                view=QuestionView(attempt_id, candidate.id, 0, questions[0]),
            )
        except discord.Forbidden:
            finish_attempt(attempt_id, "delivery_failed")
            record_event(interaction.guild_id or 0, interaction.user.id, candidate.id, "test_delivery_failed", f"Попытка #{attempt_id}; должность: {position.value}")
            await interaction.followup.send(
                "Не удалось отправить тест: у кандидата закрыты личные сообщения.", ephemeral=True
            )
            return
        await interaction.followup.send(
            f"Тест по должности «{position.value}» отправлен пользователю {candidate.mention}.",
            ephemeral=True,
        )
        record_event(interaction.guild_id or 0, interaction.user.id, candidate.id, "test_sent", f"Попытка #{attempt_id}; должность: {position.value}")
        log.info("Test %s sent to user %s for %s", attempt_id, candidate.id, position.value)

    @app_commands.command(name="test_result", description="Посмотреть результаты тестирования участника")
    async def test_result(self, interaction: discord.Interaction, candidate: discord.Member):
        permissions = interaction.user.guild_permissions
        if not (permissions.administrator or permissions.manage_guild):
            await interaction.response.send_message("Команда доступна только администрации.", ephemeral=True)
            return
        with connect() as db:
            row = db.execute(
                "SELECT position,status,score,total,finished_at FROM test_attempts "
                "WHERE guild_id=? AND user_id=? ORDER BY id DESC LIMIT 1",
                (interaction.guild_id, candidate.id),
            ).fetchone()
        if row is None:
            await interaction.response.send_message("У этого участника пока нет результатов.", ephemeral=True)
            return
        score = "—" if row["score"] is None else f"{row['score']}/{row['total']}"
        await interaction.response.send_message(
            f"**Последний тест:** {row['position']}\n**Результат:** {score}\n**Статус:** {row['status']}",
            ephemeral=True,
        )


async def setup(bot):
    await bot.add_cog(Tests(bot))
