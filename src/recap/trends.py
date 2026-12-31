"""Factual comparisons of visible signals, with no interpretation of relationships."""

from collections import Counter
from datetime import date
from itertools import groupby

import emoji

from .metrics import Recap
from .period import DAY
from .report import Report, Section, date_span, distinguish, duration, number
from .timeline import MILESTONES, Bucket, Timeline


def rate(n: float, total: int, scale: int = 100) -> str:
    if not total:
        return "н/д"
    return f"{n * scale / total:.2f}".replace(".", ",") + ("%" if scale == 100 else "")


def latency(seconds: float | None) -> str:
    if seconds is None:
        return "н/д"
    if seconds < 60:
        return f"{seconds:g} с".replace(".", ",")
    return duration(round(seconds))


def popular(icons: Counter[str], limit: int = 3) -> str:
    # Restore emoji presentation selectors after merging Unicode variants.
    return (
        " ".join(
            f"{emoji.emojize(emoji.demojize(icon))}×{number(hits)}"
            for icon, hits in icons.most_common(limit)
        )
        or "нет"
    )


def together(pair: tuple[Bucket, Bucket]) -> Bucket:
    both = Bucket()
    for bucket in pair:
        both.merge(bucket)
    return both


def monthly(timeline: Timeline, start: date, end: date, names: tuple[str, str]):
    for year, items in groupby(
        timeline.months(start, end), key=lambda item: item[0].year
    ):
        signals, authors, icons, time = [], [], [], []
        for month, pair in items:
            label = (
                "Янв",
                "Фев",
                "Мар",
                "Апр",
                "Май",
                "Июн",
                "Июл",
                "Авг",
                "Сен",
                "Окт",
                "Ноя",
                "Дек",
            )[month.month - 1]
            both = together(pair)
            c = both.counts
            total = both.total
            authors.append(
                (
                    label,
                    *(rate(bucket.counts["Нежность"], bucket.total) for bucket in pair),
                    rate(c["Обращения"], total),
                    rate(c["Сердца"], total, 1000),
                )
            )
            signals.append(
                (
                    label,
                    number(total),
                    rate(c["Нежность"], total),
                    rate(c["Забота"], total),
                    number(c["Сердца"]),
                )
            )
            icons.append(
                (
                    label,
                    number(c["Эмодзи"]),
                    number(c["Реакции"]),
                    popular(pair[0].emojis, 1),
                    popular(pair[1].emojis, 1),
                )
            )
            time.append(
                (
                    label,
                    latency(both.response),
                    rate(c["Ночью"], total),
                    number(c["Утро"]),
                    number(c["На ночь"]),
                )
            )
        yield Section(
            f"Сообщения за {year} год",
            rows=tuple(signals),
            columns=("Месяц", "Всего", "Нежность", "Забота", "Сердца"),
        )
        yield Section(
            f"Нежность по авторам, {year}",
            "У каждого автора своя доля от его сообщений. Два последних столбца относятся ко всему чату.",
            rows=tuple(authors),
            columns=("Месяц", *names, "Обращения", "Сердца на 1 000"),
        )
        yield Section(
            f"Эмодзи и реакции за {year} год",
            "В столбцах с именами указан самый частый эмодзи в сообщениях за месяц.",
            rows=tuple(icons),
            columns=("Месяц", "Эмодзи", "Реакции", *names),
        )
        yield Section(
            f"Ритм чата за {year} год",
            rows=tuple(time),
            columns=("Месяц", "Медиана ответа", "Ночью", "Утро", "На ночь"),
        )


def comparisons(timeline: Timeline, start: date, end: date):
    if start == end:
        return
    # Full calendar years use conventional halves. Other ranges split by days.
    if start == date(end.year, 1, 1) and end == date(end.year, 12, 31):
        middle = date(end.year, 7, 1)
    else:
        middle = start + ((end - start).days + 1) // 2 * DAY
    left = together(timeline.combine(start, middle - DAY))
    right = together(timeline.combine(middle, end))
    spans = (
        f"Первая: {date_span(start, middle - DAY)}. Вторая: {date_span(middle, end)}."
    )
    rows = [
        ("Сообщений", number(left.total), number(right.total)),
        (
            "В сутки",
            *(
                f"{b.total / n:.2f}".replace(".", ",")
                for b, n in (
                    (left, (middle - start).days),
                    (right, (end - middle).days + 1),
                )
            ),
        ),
        ("Медиана ответа", latency(left.response), latency(right.response)),
    ]
    for key in (
        "Нежность",
        "Забота",
        "Обращения",
        "Ночью",
        "Смех",
        "Планы",
        "Быт",
        "Растянутые слова",
        "Скобки",
    ):
        rows.append(
            (
                key,
                rate(left.counts[key], left.total),
                rate(right.counts[key], right.total),
            )
        )
    for key in ("Сердца", "Эмодзи", "Реакции"):
        rows.append(
            (
                key + " на 1 000",
                rate(left.counts[key], left.total, 1000),
                rate(right.counts[key], right.total, 1000),
            )
        )
    for key in (
        "Утро",
        "На ночь",
        "Скучаю",
        "Люблю тебя",
        "Ты дома",
        "Сердце в ответ",
        "Нежность в ответ",
    ):
        rows.append((key, number(left.counts[key]), number(right.counts[key])))
    yield Section(
        "Две половины периода",
        spans,
        rows=tuple(rows),
        columns=("Показатель", "Первая", "Вторая"),
    )
    if left.total and right.total:
        only_left = Counter(
            {i: n for i, n in left.emojis.items() if i not in right.emojis}
        )
        only_right = Counter(
            {i: n for i, n in right.emojis.items() if i not in left.emojis}
        )
        if only_left or only_right:
            yield Section(
                "Эмодзи одной половины",
                f"Только в первой: {popular(only_left)}. Только во второй: {popular(only_right)}.",
            )


def first_dates(timeline: Timeline) -> Section:
    rows = []
    days = sorted(timeline.days)
    for key in ("Всего", *MILESTONES):
        dates = [
            next((d for d in days if timeline.days[d][author].counts[key]), None)
            for author in (0, 1)
        ]
        if any(dates):
            label = "Сообщение" if key == "Всего" else key
            rows.append(
                (label, *(d.strftime("%d.%m.%Y") if d else "нет" for d in dates))
            )
    milestones = dict(timeline.firsts)
    run = 0
    for day in days:
        a, b = timeline.days[day]
        if a.counts["Утро"] and b.counts["Утро"]:
            milestones.setdefault("Утренние приветствия от обоих", day)
        run = run + 1 if day - DAY in timeline.days else 1
        if run == 30:
            milestones.setdefault("30-й день переписки подряд", day)
    details = [
        f"{key}: {day:%d.%m.%Y}."
        for key, day in sorted(milestones.items(), key=lambda item: item[1])
    ]
    return Section("Впервые за период", " ".join(details), rows=tuple(rows))


def build_trends(data: Recap, names: tuple[str, str]) -> Report:
    names = distinguish(names)
    timeline = data.timeline
    assert timeline is not None
    start, end = data.since or min(data.daily), data.until
    a, b = data.totals

    def by_person(*keys: str):
        return tuple(
            (key, number(a.counts[key]), number(b.counts[key])) for key in keys
        )

    def reciprocal(label: str, flag: str) -> tuple[str, str, str]:
        def value(sender: Bucket, other: Bucket) -> str:
            hits = sender.counts[label]
            return (
                f"{number(hits)} ({rate(hits, other.counts[flag])})"
                if other.counts[flag]
                else "н/д"
            )

        return label, value(a, b), value(b, a)

    sections = [
        Section(
            "По авторам",
            f"{date_span(start, end)}. Доли считаются от всех сообщений за соответствующий период. Время по Ташкенту.",
            rows=(
                ("Сообщений", number(a.total), number(b.total)),
                (
                    "Первых за день",
                    number(sum(i == 0 for i in data.first.values())),
                    number(sum(i == 1 for i in data.first.values())),
                ),
                ("Медиана ответа", latency(a.response), latency(b.response)),
                ("Частые эмодзи", popular(a.emojis), popular(b.emojis)),
                *by_person(
                    "Эмодзи",
                    "Сердца",
                    "Реакции",
                    "Нежность",
                    "Забота",
                    "Спасибо",
                    "Обращения",
                    "Скучаю",
                    "Люблю тебя",
                ),
            ),
        ),
        Section(
            "Что вошло в подсчёт",
            "В «Нежность» входят сообщения с сердцами, ласковыми обращениями, «скучаю» и «обнимаю». "
            "В «Заботу» входят «ты дома?», «я рядом» и похожие фразы. "
            "Сердца считаются поштучно в тексте, подписях и реакциях. "
            "Реакции учитываются у того, кто их поставил, по дате сообщения. "
            "Время ответа считается между соседними сообщениями разных авторов.",
        ),
        *comparisons(timeline, start, end),
    ]
    change = timeline.change(start, end)
    if change and rate(change[1], 1) != rate(change[2], 1):
        boundary, before, after = change
        sections.append(
            Section(
                "Сравнение по 30 дней",
                "Наибольшая разница долей из категории «Нежность» среди соседних отрезков, прошедших проверку. "
                f"{date_span(boundary - 30 * DAY, boundary - DAY)}: {rate(before, 1)}. "
                f"{date_span(boundary, boundary + 29 * DAY)}: {rate(after, 1)}.",
            )
        )
    sections.extend(monthly(timeline, start, end, names))
    sections.append(first_dates(timeline))
    sections.extend(
        [
            Section(
                "Совпадения в ответах",
                "Учитывается следующее сообщение, если автор сменился за 30 минут. Процент берётся от сообщений собеседника с тем же признаком.",
                rows=(
                    reciprocal("Сердце в ответ", "С сердцем"),
                    reciprocal("Нежность в ответ", "Нежность"),
                    reciprocal("Смех в ответ", "Смех"),
                    reciprocal("Скобки в ответ", "Скобки"),
                    *by_person(
                        "Повтор эмодзи",
                        "Сходная фраза",
                        "Повтор стикера",
                        "Повтор GIF",
                    ),
                ),
            ),
            Section(
                "После паузы",
                "Пауза от 48 часов входит и в более короткие пороги. Для фраз порог составляет 12 часов.",
                rows=by_person(
                    "После 12 ч",
                    "После 24 ч",
                    "После 48 ч",
                    "Извинения после паузы",
                    "Забота после паузы",
                ),
            ),
            Section(
                "Ночи с перепиской",
                "Число дат с сообщениями до 06:00.",
                rows=tuple(
                    (
                        label,
                        number(timeline.days_with(0, key)),
                        number(timeline.days_with(1, key)),
                    )
                    for key, label in (
                        ("Ночью", "С 00:00"),
                        ("После 02:00", "С 02:00"),
                        ("После 04:00", "С 04:00"),
                    )
                ),
            ),
            Section(
                "Слова и привычки",
                "Повторы букв считаются от трёх одинаковых подряд, скобки от двух.",
                rows=by_person(
                    "Утро",
                    "На ночь",
                    "Планы",
                    "Быт",
                    "Извинения",
                    "Давай",
                    "Ты где",
                    "Сейчас",
                    "Пять минут",
                    "Скобки",
                    "Растянутые слова",
                    "Смех",
                    "GIF",
                )
                + (
                    (
                        "Стикеры",
                        number(data.people[0].stickers),
                        number(data.people[1].stickers),
                    ),
                ),
            ),
        ]
    )
    return Report("Динамика переписки", names, tuple(sections))
