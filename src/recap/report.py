"""The same facts drive both the native Telegram blocks and plain-text fallback."""

from collections import Counter
from dataclasses import dataclass, replace
from datetime import date

import emoji
from pyrogram import enums, raw
from pyrogram.types import InputRichMessage, MessageEntity

from .metrics import Recap

MONTHS = [
    "января",
    "февраля",
    "марта",
    "апреля",
    "мая",
    "июня",
    "июля",
    "августа",
    "сентября",
    "октября",
    "ноября",
    "декабря",
]
MONTH_NAMES = [
    "Январь",
    "Февраль",
    "Март",
    "Апрель",
    "Май",
    "Июнь",
    "Июль",
    "Август",
    "Сентябрь",
    "Октябрь",
    "Ноябрь",
    "Декабрь",
]
SHORT_MONTHS = tuple(name[:3] for name in MONTH_NAMES)


def number(n: int) -> str:
    return f"{n:,}".replace(",", " ")


def count(n: int, forms: str) -> str:
    one, few, many = forms.split()
    unit = many
    if n % 100 not in range(11, 15):
        if n % 10 == 1:
            unit = one
        elif n % 10 in (2, 3, 4):
            unit = few
    return f"{number(n)} {unit}"


def messages(n: int) -> str:
    return count(n, "сообщение сообщения сообщений")


def day_label(day: date) -> str:
    return f"{day.day} {MONTHS[day.month - 1]} {day.year}"


def date_span(start: date, end: date) -> str:
    return f"{start:%d.%m.%Y} – {end:%d.%m.%Y}"


def name(value: str | None, fallback: str) -> str:
    return " ".join((value or "").split())[:18] or fallback


def distinguish(names: tuple[str, str]) -> tuple[str, str]:
    left, right = names
    if left.casefold() == right.casefold():
        return left + " (1)", right + " (2)"
    return names


def duration(seconds: int) -> str:
    days, rem = divmod(seconds, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, seconds = divmod(rem, 60)
    parts = [(days, "д"), (hours, "ч"), (minutes, "мин"), (seconds, "с")]
    return " ".join([f"{n} {unit}" for n, unit in parts if n][:2]) or "0 с"


@dataclass(frozen=True)
class Section:
    heading: str = ""
    fact: str = ""
    aside: str = ""
    rows: tuple[tuple[str, ...], ...] = ()
    columns: tuple[str, ...] = ()

    def fixed_width(self) -> str:
        """Keep the fallback legible without interpreting names as markup."""
        rows = (self.columns, *self.rows)
        widths = [
            [len(emoji.replace_emoji(value, replace="xx")) for value in row]
            for row in rows
        ]
        maxima = [max(col) for col in zip(*widths, strict=True)]
        lines = []
        for row, sizes in zip(rows, widths, strict=True):
            cells = []
            for i, value in enumerate(row):
                pad = " " * (maxima[i] - sizes[i])
                cells.append(pad + value if i else value + pad)
            lines.append("  ".join(cells))
        return "\n".join(lines)


@dataclass(frozen=True)
class Report:
    title: str
    names: tuple[str, str]
    sections: tuple[Section, ...]
    subtitle: str = ""

    @property
    def byline(self) -> str:
        return self.subtitle or " + ".join(self.names)

    def pages(self, limit: int):
        """Keep tables intact. Telegram counts each table row as a nested block."""
        page = []
        blocks = 2  # Heading and author paragraph
        for section in self.sections:
            extra = bool(section.heading) + bool(section.fact) + bool(section.aside)
            if section.rows:
                extra += 2 + len(section.rows)  # Table, header and data rows
            candidate = replace(self, sections=(*page, section))
            if page and (
                blocks + extra > 500
                or len(candidate.plain().encode("utf-16-le")) // 2 > limit
            ):
                yield replace(self, sections=tuple(page))
                page = []
                blocks = 2
            page.append(section)
            blocks += extra
        if page:
            yield replace(self, sections=tuple(page))

    def plain(self) -> str:
        return self.fallback()[0]

    def fallback(self) -> tuple[str, list[MessageEntity]]:
        lines = [self.title, self.byline]
        entities = []

        def units(value: str) -> int:
            return len(value.encode("utf-16-le")) // 2

        if self.subtitle:
            entities.append(
                MessageEntity(
                    type=enums.MessageEntityType.BOLD,
                    offset=0,
                    length=units(self.title),
                )
            )
        for section in self.sections:
            lines.append("")
            if section.heading:
                lines.append(section.heading)
            if section.fact:
                lines.append(section.fact)
            if section.rows and self.subtitle:
                table = section.fixed_width()
                entities.append(
                    MessageEntity(
                        type=enums.MessageEntityType.PRE,
                        offset=units("\n".join(lines)) + 1,
                        length=units(table),
                    )
                )
                lines.append(table)
            elif section.rows:
                lines.append(" / ".join(section.columns or ("Показатель", *self.names)))
                lines.extend(" / ".join(row) for row in section.rows)
            if section.aside:
                lines.append(section.aside)
        return "\n".join(lines), entities

    def rich(self) -> InputRichMessage:
        t = raw.types
        plain = t.TextPlain
        blocks = [
            t.PageBlockHeading1(text=plain(text=self.title)),
            t.PageBlockParagraph(text=plain(text=self.byline)),
        ]
        for section in self.sections:
            if section.heading:
                blocks.append(t.PageBlockHeading2(text=plain(text=section.heading)))
            if section.fact:
                blocks.append(t.PageBlockParagraph(text=plain(text=section.fact)))
            if section.rows:
                rows = []
                headers = section.columns or ("Показатель", *self.names)
                for index, row in enumerate((headers, *section.rows)):
                    rows.append(
                        t.PageTableRow(
                            cells=[
                                t.PageTableCell(
                                    text=plain(text=value),
                                    header=index == 0,
                                    align_right=i > 0,
                                )
                                for i, value in enumerate(row)
                            ]
                        )
                    )
                blocks.append(
                    t.PageBlockTable(title=t.TextEmpty(), rows=rows, striped=True)
                )
            if section.aside:
                blocks.append(
                    t.PageBlockParagraph(
                        text=t.TextItalic(text=plain(text=section.aside))
                    )
                )
        return InputRichMessage(blocks=blocks, noautolink=True)


def build_report(data: Recap, names: tuple[str, str]) -> Report:
    names = distinguish(names)
    a, b = data.people
    left, right = data.totals
    start = data.since or date(data.until.year, 1, 1)
    days = (data.until - start).days + 1
    peak = max(data.daily, key=data.daily.get)
    months = Counter()
    for day, amount in data.daily.items():
        months[day.replace(day=1)] += amount
    month, volume = months.most_common(1)[0]
    hour = max(data.hours, key=data.hours.get)
    first = Counter(data.first.values())
    title = (
        f"Наш {start.year} в переписке"
        if start == date(data.until.year, 1, 1)
        else "Переписка за период"
    )
    phrase_counts = ", ".join(
        f"«{p}» ({number(n)})" for p, n in data.phrases.most_common(3)
    )

    def row(label: str, left: int, right: int) -> tuple[str, str, str]:
        return label, number(left), number(right)

    silence = f"Самая долгая пауза: {duration(int(data.pause.total_seconds()))}."
    if data.returned:
        silence += f" Первое сообщение после неё: {day_label(data.returned.when.date())}, {names[data.returned.who]}."

    return Report(
        title,
        names,
        (
            Section(
                "Сообщения по авторам",
                f"{date_span(start, data.until)}. Всего {messages(data.total)}. Дней с перепиской: {len(data.daily)} из {days}.",
                rows=(
                    row("Сообщений", a.messages, b.messages),
                    row("Слов", a.words, b.words),
                    row("Первых за день", first[0], first[1]),
                    row("Сердца", left.counts["Сердца"], right.counts["Сердца"]),
                    row("Реакции", left.counts["Реакции"], right.counts["Реакции"]),
                ),
                aside="Сердца считаются поштучно в тексте, подписях и реакциях.",
            ),
            Section(
                "Пики активности",
                f"{MONTH_NAMES[month.month - 1]} {month.year}: {messages(volume)}. Максимум за сутки: {messages(data.daily[peak])} ({day_label(peak)}).",
                f"Частые фразы из словаря: {phrase_counts}." if phrase_counts else "",
            ),
            Section(
                "Ночные сообщения",
                f"Больше всего сообщений с {hour:02d}:00 до {hour:02d}:59 по Ташкенту. С полуночи до шести утра: {number(a.nights + b.nights)}.",
            ),
            Section(
                "«Я спать»",
                f"Сообщений про отход ко сну: {number(a.goodnight + b.goodnight)}. В течение получаса тот же автор писал снова {count(a.encore + b.encore, 'раз раза раз')}.",
            ),
            Section(
                "Сообщения подряд",
                f"Максимум от одного автора с паузами до двух минут: {max(a.burst, b.burst)}. Самый длинный текст: {count(max(a.longest, b.longest), 'слово слова слов')}.",
            ),
            Section(
                "Короткие ответы",
                f"Ответов вроде «ок» или «угу» за пять минут после текста от 30 слов: {number(data.terse_reply)}.",
                rows=(
                    row("Со знаком «?»", a.questions, b.questions),
                    row("В духе «ок»", a.brief, b.brief),
                    row("Ответов за 10 с", a.fast, b.fast),
                ),
            ),
            Section(
                "Смех в переписке",
                f"Сообщений с «ахаха», «)))» или смеющимися эмодзи: {number(a.laughs + b.laughs)}. Пар подряд от разных авторов за пять минут: {number(data.double_laugh)}.",
            ),
            Section(
                "Голосовые и медиа",
                f"Длительность голосовых: {duration(a.seconds + b.seconds)}.",
                rows=(
                    row("Голосовых", a.voice, b.voice),
                    row("Кружков", a.circles, b.circles),
                    row("Фото", a.photos, b.photos),
                    row("Стикеров", a.stickers, b.stickers),
                ),
            ),
            Section(
                "Паузы и ответы",
                silence,
                f"Сообщений с «нет сил», «мне грустно», похожими фразами или эмодзи: {number(a.sad + b.sad)}. Из них с ответом из словаря заботы и благодарности за полчаса: {number(data.support)}.",
            ),
            Section(
                "Дни на связи",
                f"Дней, когда писали оба: {len(data.both)}. Самая длинная серия с сообщениями: {count(data.streak(), 'день дня дней')}. "
                f"Сообщений вроде «ты дома?» или «я рядом»: {number(a.care + b.care)}. С благодарностью, ласковыми словами или сердечками: {number(a.warmth + b.warmth)}.",
            ),
        ),
    )
