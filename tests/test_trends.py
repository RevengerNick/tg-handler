import unittest
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from pyrogram import enums, raw, types
from pyrogram.errors import BadRequest

from src.handlers.tools import trends_handler
from src.recap.metrics import Recap
from src.recap.period import DAY, Period
from src.recap.report import build_report
from src.recap.telegram import LOCAL, deliver, is_recap, scan
from src.recap.timeline import Timeline
from src.recap.trends import build_trends


class PeriodTest(unittest.TestCase):
    def test_inclusive_periods(self):
        today = date(2026, 1, 2)
        for args, start, end in [
            ([], date(2026, 1, 1), today),
            (["2026"], date(2026, 1, 1), today),
            (["2024"], date(2024, 1, 1), date(2024, 12, 31)),
            (["всё"], None, today),
            (["ВСЕ"], None, today),
            (["1д"], today, today),
            (["180д"], today - 179 * DAY, today),
            (["29.02.2024", "02.01.2026"], date(2024, 2, 29), today),
        ]:
            with self.subTest(args=args):
                self.assertEqual(Period.parse(args, today), Period(start, end))

    def test_invalid_periods(self):
        for args in (
            ["0д"],
            ["2027"],
            ["9999999д"],
            ["01.01.2025"],
            ["29.02.2025", "01.03.2025"],
            ["01.01.2025", "31.12.2024"],
            ["01.01.2026", "03.01.2026"],
        ):
            with self.subTest(args=args), self.assertRaises(ValueError):
                Period.parse(args, date(2026, 1, 2))


def msg(text, **kw):
    return types.Message(id=1, text=text, **kw)


class TrendsTest(unittest.TestCase):
    def setUp(self):
        self.t = datetime(2024, 12, 31, 23, 59, 59, tzinfo=LOCAL)
        self.data = Recap(
            date(2025, 3, 1), since=date(2024, 12, 1), timeline=Timeline()
        )
        self.timeline = self.data.timeline

    def test_hearts_and_reactions_are_grouped_by_reactor_in_both_reports(self):
        def reaction(icon, count=1, order=None):
            return raw.types.ReactionCount(
                reaction=raw.types.ReactionEmoji(emoticon=icon),
                count=count,
                chosen_order=order,
            )

        reactions = types.MessageReactions._parse(
            None,
            raw.types.MessageReactions(
                results=[
                    reaction("❤️‍🔥", 2, 0),
                    reaction("❤", order=1),
                    reaction("😂"),
                    raw.types.ReactionCount(
                        reaction=raw.types.ReactionCustomEmoji(document_id=42), count=1
                    ),
                    raw.types.ReactionCount(
                        reaction=raw.types.ReactionPaid(), count=10
                    ),
                    reaction("💜", 0),
                ]
            ),
        )
        for data, build in (
            (self.data, build_trends),
            (Recap(self.data.until, self.data.since), build_report),
        ):
            with self.subTest(build=build.__name__):
                data.add(0, self.t + DAY, msg(None, caption="❤️‍🔥❤‍🔥❤️‍🩹❣️💙😂"))
                data.add(1, self.t, msg("привет", reactions=reactions))
                report = build(data, ("А", "Б"))
                rows = report.sections[0].rows
                self.assertIn(("Сердца", "7", "1"), rows)
                self.assertIn(("Реакции", "2", "3"), rows)
                self.assertFalse(any("🔥" in label for label, *_ in rows))
                self.assertEqual(data.total, 2)
                self.assertEqual([p.warmth for p in data.people], [1, 0])
        a, b = self.data.totals
        self.assertEqual(a.counts["Эмодзи"], 6)
        self.assertEqual(a.emojis["❤‍🔥"], 2)
        self.assertEqual(b.counts["Нежность"], 0)
        self.assertEqual(b.counts["Эмодзи"], 0)
        december = self.timeline.combine(self.t.date(), self.t.date())
        self.assertEqual([x.counts["Сердца"] for x in december], [2, 1])
        sections = {s.heading: s for s in build_trends(self.data, ("А", "Б")).sections}
        self.assertIn("❤️‍🔥×2", sections["По авторам"].rows[3][1])
        self.assertEqual(
            sections["Эмодзи и реакции за 2024 год"].rows[0][:3], ("Дек", "0", "5")
        )
        self.assertIn(
            ("Реакции на 1 000", "2500,00", "н/д"),
            sections["Две половины периода"].rows,
        )

    def test_reaction_on_own_message_is_not_assigned_to_peer(self):
        self.data.add(
            0,
            self.t,
            msg(
                "текст",
                reactions=[
                    types.Reaction(emoji="❤️‍🔥", count=1, chosen_order=0),
                    types.Reaction(emoji="👍", count=1),
                ],
            ),
        )
        left, right = self.data.totals
        self.assertEqual([x.counts["Сердца"] for x in (left, right)], [1, 0])
        self.assertEqual([x.counts["Реакции"] for x in (left, right)], [1, 1])
        self.assertEqual(left.counts["С сердцем"], 0)

    def test_signals_and_cross_midnight_replies(self):
        self.data.add(
            1, self.t + timedelta(seconds=5), msg("❤️❤️ спасибо ))) люблю тебя")
        )
        self.data.add(0, self.t, msg("❤ люблю тебя ))) 🇺🇿 👨‍👩‍👧‍👦"))
        self.data.add(1, self.t - timedelta(seconds=15), msg("Спасибо"))
        left, right = self.timeline.combine(self.data.since, self.data.until)
        self.assertEqual(left.counts["Эмодзи"], 3)
        self.assertEqual(right.counts["Сердца"], 2)
        self.assertEqual(right.counts["Нежность"], 1)
        self.assertEqual(right.counts["Спасибо"], 2)
        self.assertEqual(right.counts["Повтор эмодзи"], 1)
        self.assertEqual(right.counts["Сердце в ответ"], 1)
        self.assertEqual(right.counts["Скобки в ответ"], 1)
        self.assertEqual(self.timeline.firsts["«Люблю тебя» в ответ"], date(2025, 1, 1))
        self.assertEqual((left.response, right.response), (15, 5))
        self.assertEqual(
            len(list(self.timeline.months(self.data.since, self.data.until))), 4
        )

    def test_report_keeps_calendar_years_and_empty_months(self):
        self.data.add(0, self.t + DAY, msg("я рядом"))
        self.data.add(1, self.t, msg("привет"))
        r = build_trends(self.data, ("A", "B"))
        self.assertIn("Сообщения за 2024", r.plain())
        self.assertIn("Сообщения за 2025", r.plain())
        self.assertIn("Фев / 0 / н/д / н/д / 0", r.plain())
        self.assertNotIn("Сравнение по 30 дней", r.plain())
        self.assertIn("01.01.2025", r.plain())
        self.assertIn("01.12.2024", build_report(self.data, r.names).plain())

    def test_pauses_and_same_author_exclusion(self):
        self.data.add(0, self.t, msg("Извини, ты как?"))
        self.data.add(1, self.t - 2 * DAY, msg("я спать"))
        self.data.add(1, self.t - 2 * DAY - timedelta(seconds=30), msg("я спать"))
        a, b = self.timeline.combine(self.data.since, self.data.until)
        self.assertEqual([a.counts[f"После {n} ч"] for n in (12, 24, 48)], [1, 1, 1])
        self.assertEqual(a.counts["Извинения после паузы"], 1)
        self.assertEqual(a.counts["Забота после паузы"], 1)
        self.assertIsNone(b.response)

    def test_change_is_normalized_and_checks_each_half(self):
        start = date(2025, 6, 1)
        end = start + 59 * DAY
        for i in range(60):
            day = start + i * DAY
            when = datetime.combine(day, datetime.min.time(), tzinfo=LOCAL)
            for j in range(10 if i < 30 else 20):
                self.timeline.add(
                    when,
                    j % 2,
                    "❤️" if j % 10 == 0 else "ок",
                    msg(""),
                    care=False,
                    laugh=False,
                )
        self.assertIsNone(self.timeline.change(start, end))
        for i in range(30, 45):
            self.timeline.days[start + i * DAY][1].counts["Нежность"] += 2
        self.assertIsNone(self.timeline.change(start, end))
        for i in range(45, 60):
            self.timeline.days[start + i * DAY][1].counts["Нежность"] += 2
        self.assertEqual(self.timeline.change(start, end), (date(2025, 7, 1), 0.1, 0.2))

    def test_single_day_and_sparse_dates(self):
        self.data.since = self.data.until = self.t.date()
        self.data.add(0, self.t, msg("до завтра"))
        self.data.add(1, self.t, msg("Спокойной ночи"))
        self.assertNotIn("Две половины", build_trends(self.data, ("А", "Б")).plain())
        self.assertIsNone(self.timeline.change(self.t.date() - 60 * DAY, self.t.date()))

    def test_full_year_split_and_per_person_denominators(self):
        self.data.since = date(2025, 1, 1)
        self.data.until = date(2025, 12, 31)
        boundary = datetime(2025, 7, 1, tzinfo=LOCAL)
        for offset, who, text in [
            (30, 1, "🩷"),
            (20, 0, "приятно"),
            (10, 0, "люблю тебя"),
            (0, 1, "люблю тебя ❤️"),
            (-1, 0, "спасибо"),
        ]:
            self.data.add(who, boundary + timedelta(seconds=offset), msg(text))
        report = build_trends(self.data, ("Аня", "Аня"))
        sections = {section.heading: section for section in report.sections}
        halves = sections["Две половины периода"]
        self.assertIn("30.06.2025", halves.fact)
        self.assertIn(("Нежность", "0,00%", "75,00%"), halves.rows)
        authors = sections["Нежность по авторам, 2025"]
        self.assertEqual(authors.columns[1:3], report.names)
        self.assertEqual(authors.rows[6][1:3], ("50,00%", "100,00%"))
        self.assertIn("«Люблю тебя» в ответ: 01.07.2025", report.plain())
        self.assertNotIn("Премия", build_report(self.data, report.names).plain())


async def messages(*events):
    for event in events:
        yield event


class TrendsCommandTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.command = SimpleNamespace(
            id=50,
            chat=types.Chat(id=2, type=enums.ChatType.PRIVATE, first_name="Маша"),
            text=".динамика всё",
            from_user=types.User(id=1, is_self=True),
            edit=AsyncMock(),
            delete=AsyncMock(),
        )
        self.client = SimpleNamespace(
            me=types.User(id=1, first_name="Костя"),
            get_chat_history=Mock(),
            send_message=AsyncMock(),
            send_rich_message=AsyncMock(),
        )
        self.when = datetime(2024, 1, 1, tzinfo=LOCAL)

    def event(self, idx, when):
        return types.Message(
            id=idx,
            from_user=types.User(id=idx % 2 + 1),
            date=when,
            text="приватная строка ❤️",
        )

    async def test_all_history_command_sends_one_native_report(self):
        self.client.get_chat_history.return_value = messages(
            self.event(2, self.when + DAY), self.event(1, self.when)
        )
        await trends_handler(self.client, self.command)
        self.client.get_chat_history.assert_called_once_with(2, offset_id=50)
        self.client.send_rich_message.assert_awaited_once()
        _, rich = self.client.send_rich_message.await_args.args
        serialized = rich.write().write()
        self.assertIn(b"01.01.2024", serialized)
        self.assertNotIn("приватная строка".encode(), serialized)
        self.assertTrue(
            any(isinstance(block, raw.types.PageBlockTable) for block in rich.blocks)
        )
        self.command.delete.assert_awaited_once()

    async def test_end_date_included_start_date_included(self):
        period = Period(self.when.date(), self.when.date() + DAY)
        self.client.get_chat_history.return_value = messages(
            self.event(4, self.when + 2 * DAY),
            self.event(3, self.when + 2 * DAY - timedelta(seconds=1)),
            self.event(2, self.when),
            self.event(1, self.when - timedelta(seconds=1)),
        )
        data = await scan(
            self.client, self.command, period, self.when + 5 * DAY, trends=True
        )
        self.client.get_chat_history.assert_called_once_with(
            2, offset_date=self.when + 2 * DAY
        )
        self.assertEqual(data.total, 2)

    async def test_fallback_splits_at_tables_and_skips_past_reports(self):
        data = Recap(date(2025, 12, 31), since=date(2014, 1, 1), timeline=Timeline())
        data.add(0, self.when, msg("я дома"))
        data.add(1, self.when, msg("ты дома?"))
        report = build_trends(data, ("Маша", "Костя"))
        pages = list(report.pages(30000))
        self.assertGreater(len(pages), 1)
        self.assertEqual(
            tuple(s for page in pages for s in page.sections), report.sections
        )
        for page in pages:
            blocks = page.rich().blocks
            rows = sum(
                len(b.rows) for b in blocks if isinstance(b, raw.types.PageBlockTable)
            )
            self.assertLessEqual(len(blocks) + rows, 500)
            self.assertIsInstance(blocks[0], raw.types.PageBlockHeading1)
        self.client.send_rich_message.side_effect = BadRequest()
        await deliver(self.client, self.command, report)
        self.assertGreater(self.client.send_message.await_count, 1)
        for call in self.client.send_message.await_args_list:
            body = call.args[1]
            self.assertTrue(is_recap(msg(body)))
            self.assertLessEqual(len(body.encode("utf-16-le")) // 2, 4000)
        self.assertEqual(
            sum(len(p.sections) for p in report.pages(4000)), len(report.sections)
        )

    async def test_incoming_and_group_commands_cannot_read_history(self):
        self.command.from_user = types.User(id=2)
        await trends_handler(self.client, self.command)
        self.command.from_user = self.client.me
        self.command.chat.type = enums.ChatType.SUPERGROUP
        await trends_handler(self.client, self.command)
        self.client.get_chat_history.assert_not_called()
