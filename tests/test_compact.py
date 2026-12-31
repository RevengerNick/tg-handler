import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from pyrogram import enums, raw, types
from pyrogram.errors import BadRequest

from src.recap.compact import build_compact
from src.recap.metrics import Recap
from src.recap.telegram import LOCAL, deliver, is_recap, send_recap
from src.recap.timeline import Timeline

START = datetime(2024, 1, 1, tzinfo=LOCAL)
NAMES = ("Маша", "Костя")


def sample(days, *, trends=True, start=START):
    end = start + timedelta(days=days - 1)
    data = Recap(end.date(), start.date(), Timeline() if trends else None)
    for i in reversed(range(days)):
        when = start + timedelta(days=i)
        data.add(1, when + timedelta(minutes=2), types.Message(id=2, text="приватно"))
        data.add(
            0,
            when,
            types.Message(
                id=1,
                text="❤️‍🔥" if i > days // 2 else "ок",
                reactions=types.MessageReactions(
                    reactions=[types.Reaction(emoji="❤️‍🔥", count=1)]
                ),
            ),
        )
    return data


class CompactTest(unittest.TestCase):
    def test_year_fits_two_short_tables_with_grouped_hearts(self):
        report = build_compact(sample(366), NAMES)
        people, calendar = report.sections
        self.assertIn(("Сердца", "182", "366"), people.rows)
        self.assertIn(("Реакции", "0", "366"), people.rows)
        self.assertEqual(calendar.columns, ("Месяц", "Сообщ.", "Сердца", "Нежность"))
        self.assertEqual(len(calendar.rows), 12)
        self.assertEqual(calendar.rows[0], ("Янв", "62", "31", "0%"))
        self.assertEqual(calendar.rows[-1], ("Дек", "62", "62", "50%"))
        self.assertLess(len(report.plain()), 900)
        self.assertEqual(len(report.rich().blocks), 4)
        self.assertNotIn("приватно", report.plain())
        self.assertNotIn("приватно".encode(), report.rich().write().write())
        self.assertEqual(list(report.pages(4000)), [report])

    def test_scale_uses_real_dates_and_does_not_repeat_single_date(self):
        start = datetime(2023, 12, 30, tzinfo=LOCAL)
        for days, header, count in [
            (7, "Дата", 7),
            (8, "Неделя с", 2),
            (31, "Неделя с", 5),
            (60, "Месяц", 3),
            (400, "Год", 3),
        ]:
            with self.subTest(days=days):
                report = build_compact(sample(days, start=start), NAMES)
                scale = report.sections[1]
                self.assertEqual(scale.columns[0], header)
                self.assertEqual(len(scale.rows), count)
                if days == 60:
                    self.assertEqual(
                        [row[0] for row in scale.rows], ["Дек 23", "Янв 24", "Фев 24"]
                    )
        self.assertEqual(len(build_compact(sample(1), NAMES).sections), 1)

    def test_no_empty_metrics_or_repeated_calendar(self):
        data = Recap(START.date(), START.date(), Timeline())
        for who in (0, 1):
            data.add(who, START, types.Message(id=who + 1, text="привет"))
        report = build_compact(data, ("Аня", "Аня"))
        self.assertNotEqual(*report.names)
        self.assertEqual(report.sections[0].rows, (("Сообщения", "1", "1"),))
        self.assertEqual(len(report.sections), 1)

    def test_recap_keeps_real_moments_and_limits_facts(self):
        data = Recap(START.replace(month=12, day=31).date(), START.date())
        for minute, who, text in [
            (1440, 1, "ответ"),
            (60, 0, "хаха"),
            (59, 1, "хаха"),
            (35, 1, "ок"),
            (34, 0, "секрет " * 31),
            (2, 0, "ты где"),
            (1, 0, "я спать"),
        ]:
            data.add(
                who,
                START + timedelta(minutes=minute),
                types.Message(id=minute, text=text),
            )
        report = build_compact(data, NAMES)
        self.assertEqual(len(report.sections[-1].fact.splitlines()), 3)
        self.assertIn("1 раз собирались спать", report.plain())
        self.assertIn("одним словом", report.plain())
        self.assertNotIn("секрет", report.plain())
        self.assertTrue(is_recap(types.Message(id=1, text=report.plain())))


class CompactCommandTest(unittest.IsolatedAsyncioTestCase):
    async def test_fallback_uses_real_utf16_offsets_and_keeps_names_literal(self):
        report = build_compact(sample(100), ("Маша 🌻", "<Костя>"))
        client = SimpleNamespace(send_rich_message=AsyncMock(side_effect=BadRequest()))
        command = SimpleNamespace(edit=AsyncMock(), chat=SimpleNamespace(id=7))
        await deliver(client, command, report)
        body = command.edit.await_args.args[0]
        entities = command.edit.await_args.kwargs["entities"]
        self.assertNotIn(" / ", body)
        self.assertIn("<Костя>", body)
        self.assertTrue(is_recap(types.Message(id=1, text=body)))
        self.assertEqual(len(entities), 3)
        for entity, section in zip(entities[1:], report.sections, strict=True):
            self.assertEqual(entity.type, enums.MessageEntityType.PRE)
            table = body.encode("utf-16-le")[
                entity.offset * 2 : (entity.offset + entity.length) * 2
            ]
            self.assertEqual(table.decode("utf-16-le"), section.fixed_width())

    async def test_details_are_opt_in_for_both_commands(self):
        async def history():
            for who in (1, 2):
                yield types.Message(
                    id=who, date=START, from_user=types.User(id=who), text="ок"
                )

        for trends in (False, True):
            for detailed in (False, True):
                me = types.User(id=1, first_name=NAMES[0])
                command = SimpleNamespace(
                    id=10,
                    chat=types.Chat(
                        id=2, type=enums.ChatType.PRIVATE, first_name=NAMES[1]
                    ),
                    from_user=me,
                    edit=AsyncMock(),
                    delete=AsyncMock(),
                )
                client = SimpleNamespace(
                    me=me,
                    get_chat_history=Mock(return_value=history()),
                    send_rich_message=AsyncMock(),
                )
                args = ["2024"] + (["Подробно"] if detailed else [])
                await send_recap(client, command, args, trends=trends)
                client.send_rich_message.assert_awaited_once()
                rich = client.send_rich_message.await_args.args[1]
                self.assertEqual(
                    any(
                        isinstance(block, raw.types.PageBlockHeading2)
                        for block in rich.blocks
                    ),
                    detailed,
                )
                self.assertTrue(rich.write().write())
