import unittest
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from pyrogram import enums, raw, types
from pyrogram.errors import BadRequest, FloodWait

from src.handlers.tools import recap_handler, stats_handler
from src.recap.metrics import Recap
from src.recap.report import build_report, count
from src.recap.telegram import LOCAL, scan


def event(i, uid, when, text=None, **kwargs):
    return types.Message(
        id=i, from_user=types.User(id=uid), date=when, text=text, **kwargs
    )


async def history(items):
    for msg in items:
        yield msg


class MetricsTest(unittest.TestCase):
    def test_support_only_counts_next_message_from_other_person(self):
        data = Recap(date(2025, 1, 3))
        when = datetime(2025, 1, 3, tzinfo=LOCAL)
        for offset, (author, text) in enumerate(
            [(0, "я рядом"), (1, "мне грустно"), (0, "обнимаю"), (0, "нет сил")]
        ):
            data.add(
                author,
                when - timedelta(minutes=offset),
                types.Message(id=10 - offset, text=text),
            )
        self.assertEqual(data.support, 1)

    def test_reverse_history_and_real_pairs(self):
        data = Recap(date(2024, 12, 31))
        start = datetime(2024, 2, 28, 23, 59, tzinfo=LOCAL)
        items = [
            (0, 0, "Я спать"),
            (1, 60, "хахаха"),
            (0, 65, "😂😂"),
            (0, 75, "слово " * 30),
            (1, 85, "Ок!"),
            (0, 86462, "Ты дома? Люблю тебя ❤️"),
            (1, 900000, "я устала"),
        ]
        for who, seconds, text in reversed(items):
            data.add(
                who, start + timedelta(seconds=seconds), types.Message(id=1, text=text)
            )
        a, b = data.people
        self.assertEqual((a.encore, a.goodnight, a.burst), (1, 1, 2))
        self.assertEqual(
            (a.fast, b.fast, data.terse_reply, data.double_laugh), (1, 1, 1, 1)
        )
        self.assertEqual((a.care, a.warmth, b.sad), (1, 1, 1))
        self.assertEqual(data.first[date(2024, 2, 29)], 1)
        self.assertEqual((len(data.both), data.streak()), (1, 3))
        self.assertEqual(data.returned.who, 1)
        self.assertEqual(data.pause.total_seconds(), 900000 - 86462)

    def test_rich_and_plain_outputs(self):
        data = Recap(date(2024, 12, 31))
        when = datetime(2024, 1, 1, tzinfo=LOCAL)
        data.add(0, when, types.Message(id=4, caption="конфиденциально", photo=Mock()))
        data.add(1, when, types.Message(id=3, voice=SimpleNamespace(duration=61)))
        report = build_report(data, ("Аня | <b>", "Аня | <b>"))
        self.assertNotEqual(*report.names)
        rich = report.rich()
        self.assertEqual(
            sum(isinstance(b, raw.types.PageBlockHeading2) for b in rich.blocks), 10
        )
        self.assertEqual(
            sum(isinstance(b, raw.types.PageBlockTable) for b in rich.blocks), 3
        )
        self.assertNotIn("конфиденциально".encode(), rich.write().write())
        self.assertIsInstance(rich.blocks[0], raw.types.PageBlockHeading1)
        self.assertIsInstance(rich.blocks[1], raw.types.PageBlockParagraph)
        self.assertTrue(
            all(
                isinstance(
                    block,
                    (
                        raw.types.PageBlockHeading1,
                        raw.types.PageBlockHeading2,
                        raw.types.PageBlockParagraph,
                        raw.types.PageBlockTable,
                    ),
                )
                for block in rich.blocks
            )
        )
        plain = report.plain()
        self.assertIn("1 мин 1 с", plain)
        self.assertIn("из 366", plain)
        self.assertNotIn("конфиденциально", plain)
        self.assertLess(len(plain.encode("utf-16-le")) // 2, 4096)

    def test_declensions(self):
        self.assertEqual(
            [count(n, "день дня дней") for n in [1, 2, 11, 14, 21, 102]],
            ["1 день", "2 дня", "11 дней", "14 дней", "21 день", "102 дня"],
        )


class CommandTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.start = datetime(2024, 1, 1, tzinfo=LOCAL)
        self.now = datetime(2025, 2, 3, tzinfo=LOCAL)
        self.command = SimpleNamespace(
            id=10,
            from_user=types.User(id=1, is_self=True),
            outgoing=True,
            chat=types.Chat(id=2, type=enums.ChatType.PRIVATE, first_name="Костя"),
            text=".итоги 2024",
            edit=AsyncMock(),
            delete=AsyncMock(),
        )
        self.events = [
            event(5, 2, self.start + timedelta(days=366), "next year"),
            event(4, 1, self.start + timedelta(seconds=1), "Привет!"),
            event(3, 2, self.start.astimezone(timezone.utc), "Доброе утро"),
            event(2, 1, self.start - timedelta(seconds=1), "too early"),
        ]
        self.client = SimpleNamespace(
            me=types.User(id=1, first_name="Маша"),
            get_chat_history=Mock(side_effect=lambda *a, **kw: history(self.events)),
            send_rich_message=AsyncMock(),
        )

    async def test_calendar_and_owner_only(self):
        await recap_handler(self.client, self.command)
        self.client.get_chat_history.assert_called_once_with(
            2, offset_date=datetime(2025, 1, 1, tzinfo=LOCAL)
        )
        self.client.send_rich_message.assert_awaited_once()
        chat_id, rich = self.client.send_rich_message.await_args.args
        self.assertEqual(chat_id, 2)
        self.assertIn("2 сообщения".encode(), rich.write().write())
        self.command.delete.assert_awaited_once()

    async def test_unsupported_rich_edits_command_once(self):
        self.client.send_rich_message.side_effect = BadRequest()
        self.command.text = ".stat мем 2024"
        await stats_handler(self.client, self.command)
        self.assertIn("Наш 2024", self.command.edit.await_args.args[0])
        self.command.delete.assert_not_awaited()

    async def test_reports_are_not_counted_again(self):
        title = "Наш 2024 в переписке"
        block = SimpleNamespace(text=SimpleNamespace(plain_text=title))
        self.events[1:1] = [
            event(7, 1, self.start, title + "\nРадио на двоих"),
            event(6, 1, self.start, rich_message=SimpleNamespace(blocks=[block])),
        ]
        data = await scan(self.client, self.command, 2024, self.now)
        self.assertEqual(data.total, 2)

    async def test_invalid_scope_and_date(self):
        self.command.from_user = types.User(id=2)
        self.command.text = ".stat мем 2024"
        await stats_handler(self.client, self.command)
        self.command.edit.assert_not_awaited()
        self.command.from_user = self.client.me
        self.command.chat.type = enums.ChatType.GROUP
        await recap_handler(self.client, self.command)
        self.command.chat.type = enums.ChatType.PRIVATE
        self.command.text = ".итоги 9999"
        await recap_handler(self.client, self.command)
        self.client.get_chat_history.assert_not_called()
        self.client.send_rich_message.assert_not_awaited()

    async def test_current_year_resume_without_duplicates(self):
        async def interrupted():
            yield event(9, 1, self.now, "Привет")
            raise FloodWait(3)

        self.client.get_chat_history.side_effect = [
            interrupted(),
            history([event(8, 2, self.now, "Привет")]),
        ]
        with patch("src.recap.telegram.asyncio.sleep", new_callable=AsyncMock):
            data = await scan(self.client, self.command, 2025, self.now)
        self.assertEqual(data.total, 2)
        self.assertEqual(
            [
                c.kwargs["offset_id"]
                for c in self.client.get_chat_history.call_args_list
            ],
            [10, 9],
        )

    async def test_original_stats_period(self):
        self.command.text = ".stat год"
        with patch(
            "src.handlers.tools.analyze_chat_history", new_callable=AsyncMock
        ) as old:
            await stats_handler(self.client, self.command)
        old.assert_awaited_once_with(self.client, self.command, period_days=365)
