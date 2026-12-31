"""The same facts drive both the native Telegram blocks and plain-text fallback."""

from collections import Counter
from dataclasses import dataclass
from datetime import date

from pyrogram import raw
from pyrogram.types import InputRichMessage

from .metrics import RITUALS, Recap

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
    return f"{day.day} {MONTHS[day.month - 1]}"


def name(value: str | None, fallback: str) -> str:
    return " ".join((value or "").split())[:18] or fallback


def duration(seconds: int) -> str:
    days, rem = divmod(seconds, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, seconds = divmod(rem, 60)
    parts = [(days, "д"), (hours, "ч"), (minutes, "мин"), (seconds, "с")]
    return " ".join([f"{n} {unit}" for n, unit in parts if n][:2]) or "0 с"


@dataclass(frozen=True)
class Section:
    heading: str
    fact: str
    aside: str = ""
    rows: tuple[tuple[str, str, str], ...] = ()


@dataclass(frozen=True)
class Report:
    title: str
    names: tuple[str, str]
    sections: tuple[Section, ...]

    def plain(self) -> str:
        lines = [self.title, " + ".join(self.names)]
        for section in self.sections:
            lines.extend(("", section.heading, section.fact))
            for metric, left, right in section.rows:
                lines.append(
                    f"{metric}: {self.names[0]} {left}, {self.names[1]} {right}"
                )
            if section.aside:
                lines.append(section.aside)
        return "\n".join(lines)

    def rich(self) -> InputRichMessage:
        t = raw.types
        plain = t.TextPlain
        blocks = [
            t.PageBlockTitle(text=plain(text=self.title)),
            t.PageBlockSubtitle(text=plain(text=" + ".join(self.names))),
        ]
        for section in self.sections:
            blocks.append(t.PageBlockSubheader(text=plain(text=section.heading)))
            blocks.append(t.PageBlockParagraph(text=plain(text=section.fact)))
            if section.rows:
                rows = []
                for index, row in enumerate((("", *self.names), *section.rows)):
                    rows.append(
                        t.PageTableRow(
                            cells=[
                                t.PageTableCell(
                                    text=plain(text=value), header=index == 0
                                )
                                for value in row
                            ]
                        )
                    )
                blocks.append(
                    t.PageBlockTable(title=plain(text=""), rows=rows, striped=True)
                )
            if section.aside:
                blocks.append(
                    t.PageBlockParagraph(
                        text=t.TextItalic(text=plain(text=section.aside))
                    )
                )
        return InputRichMessage(blocks=blocks, noautolink=True)


def build_report(data: Recap, names: tuple[str, str]) -> Report:
    a, b = data.people
    if names[0].casefold() == names[1].casefold():
        names = (names[0] + " (1)", names[1] + " (2)")
    days = (data.until - date(data.until.year, 1, 1)).days + 1
    peak = max(data.daily, key=data.daily.get)
    months = Counter()
    for day, amount in data.daily.items():
        months[day.month] += amount
    month, volume = months.most_common(1)[0]
    hour = max(data.hours, key=data.hours.get)
    first = Counter(data.first.values())
    night = a.nights + b.nights
    encore = a.encore + b.encore
    sleep = a.goodnight + b.goodnight
    laughs = a.laughs + b.laughs
    warm = a.warmth + b.warmth
    care = a.care + b.care
    sad = a.sad + b.sad

    def row(label: str, left: int, right: int) -> tuple[str, str, str]:
        return label, number(left), number(right)

    def leader(left: int, right: int) -> str:
        return names[0] if left > right else names[1]

    ritual = ""
    if data.phrases:
        phrase, uses = data.phrases.most_common(1)[0]
        if uses >= 2:
            ritual = f"«{phrase}» встречается {count(uses, 'раз раза раз')}. {RITUALS[phrase]}."
    if data.returned:
        silence = (
            f"Дольше всего вы молчали {duration(int(data.pause.total_seconds()))}. "
            f"Первое сообщение после паузы: {day_label(data.returned.when.date())}, "
            f"{names[data.returned.who]}."
        )
    else:
        silence = "Пока мало сообщений, чтобы посчитать паузы."

    return Report(
        f"Наш {data.until.year} в переписке",
        names,
        (
            Section(
                "Чат почти без выходных"
                if len(data.daily) >= days * 0.9
                else "Сколько мы наговорили",
                f"С 1 января по {day_label(data.until)} вы отправили {messages(data.total)}. "
                f"Дней с перепиской: {len(data.daily)} из {days}.",
                rows=(
                    row("Сообщений", a.messages, b.messages),
                    row("Слов", a.words, b.words),
                    row("Первых сообщений за день", first[0], first[1]),
                ),
            ),
            Section(
                f"{MONTH_NAMES[month - 1]} в ударе",
                f"Самый разговорчивый месяц: {messages(volume)}. "
                f"Рекорд за сутки: {messages(data.daily[peak])} ({day_label(peak)}).",
                ritual or ("Планёрка затянулась." if data.daily[peak] >= 100 else ""),
            ),
            Section(
                "Кто тут не спит?",
                f"Самый шумный час по Ташкенту: с {hour:02d}:00 до {hour:02d}:59. "
                f"С полуночи до шести утра написали {messages(night)}.",
                f"За ночную смену отвечает {leader(a.nights, b.nights)}."
                if a.nights != b.nights
                else (
                    "Ночную смену поделили поровну." if night else "Подушки победили."
                ),
            ),
            Section(
                "Ладно, я спать",
                f"Вы прощались на ночь {count(sleep, 'раз раза раз')}. "
                f"Из них {count(encore, 'раз раза раз')} автор снова писал в течение получаса."
                if sleep
                else "Фраз «я спать» и «спокойной ночи» за этот период не нашлось.",
                f"Режиссёр сцен после титров: {leader(a.encore, b.encore)}."
                if a.encore != b.encore
                else ("У сна вышла сцена после титров." if encore else ""),
            ),
            Section(
                "Мысль по частям",
                (
                    f"Рекорд одного автора: {messages(max(a.burst, b.burst))} подряд с паузами до двух минут. "
                    if max(a.burst, b.burst) > 1
                    else "Никто не отправил даже два сообщения подряд за две минуты. "
                )
                + f"Самый длинный текст: {count(max(a.longest, b.longest), 'слово слова слов')}.",
                f"Премия «Можно было одним»: {leader(a.burst, b.burst)}."
                if max(a.burst, b.burst) >= 4 and a.burst != b.burst
                else "",
            ),
            Section(
                "Роман и рецензия",
                f"За пять минут после текста от 30 слов прилетало «ок», «угу» или что-то столь же ёмкое. Таких рецензий: {number(data.terse_reply)}."
                if data.terse_reply
                else "Ни одной рецензии в духе «ок» за пять минут после текста от 30 слов.",
                "Издательство благодарит за развёрнутую рецензию."
                if data.terse_reply
                else "",
                (
                    row("Со знаком «?»", a.questions, b.questions),
                    row("В духе «ок»", a.brief, b.brief),
                    row("Ответов за 10 с", a.fast, b.fast),
                ),
            ),
            Section(
                "Смех передаётся по сети",
                f"Сообщений с «ахаха», «)))» или смеющимися эмодзи: {number(laughs)}. "
                + (
                    f"За пять минут смех подхватывали {count(data.double_laugh, 'раз раза раз')}."
                    if data.double_laugh
                    else "Синхронного смеха в пределах пяти минут не нашлось."
                ),
                f"Главный поставщик «ахаха»: {leader(a.laughs, b.laughs)}."
                if a.laughs != b.laughs
                else ("Смех за кадром записали сами." if data.double_laugh else ""),
            ),
            Section(
                "Радио на двоих",
                f"Голосовые заняли {duration(a.seconds + b.seconds)}."
                if a.voice + b.voice
                else "За весь период вы обошлись без голосовых.",
                f"Дольше всех у микрофона: {leader(a.seconds, b.seconds)} ({duration(max(a.seconds, b.seconds))})."
                if a.seconds != b.seconds
                else "",
                (
                    row("Голосовых", a.voice, b.voice),
                    row("Кружков", a.circles, b.circles),
                    row("Фото", a.photos, b.photos),
                    row("Стикеров", a.stickers, b.stickers),
                ),
            ),
            Section(
                "Когда стало тихо",
                silence,
                f"После «нет сил», грустного эмодзи или похожей фразы тёплый ответ прилетал за полчаса {count(data.support, 'раз раза раз')}."
                if data.support
                else f"Сообщений с «нет сил», «мне грустно», похожими фразами или грустными эмодзи: {number(sad)}."
                if sad
                else "",
            ),
            Section(
                "Хорошо, что ты здесь",
                f"Дней, когда писали оба: {len(data.both)}. "
                f"Самая длинная серия: {count(data.streak(), 'день дня дней')} подряд. "
                f"Сообщений вроде «ты дома?» или «я рядом»: {number(care)}. "
                f"С благодарностью, нежными словами или сердечками: {number(warm)}.",
                "Иногда «ты поел?» звучит как «я тебя люблю»." if care else "",
            ),
        ),
    )
