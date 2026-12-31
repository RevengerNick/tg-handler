"""Short reports for chat. Detailed reports use the same one-pass aggregates."""

from collections import Counter
from datetime import date

from .metrics import Recap
from .period import DAY
from .report import (
    MONTHS,
    SHORT_MONTHS,
    Report,
    Section,
    count,
    date_span,
    distinguish,
    duration,
    messages,
    number,
)
from .trends import popular


def _authors(data: Recap, names: tuple[str, str], trends: bool) -> Section:
    left, right = data.totals
    rows = [("Сообщения", *(number(p.messages) for p in data.people))]
    if not trends and len(data.daily) > 1:
        first = Counter(data.first.values())
        rows.append(("Начали день", number(first[0]), number(first[1])))
    for key in ("Эмодзи", "Сердца", "Реакции") if trends else ("Сердца", "Реакции"):
        if left.counts[key] or right.counts[key]:
            rows.append((key, number(left.counts[key]), number(right.counts[key])))
    if left.emojis or right.emojis:
        rows.append(
            (
                "Топ эмодзи",
                *(
                    popular(p.emojis, show_counts=False) if p.emojis else "—"
                    for p in (left, right)
                ),
            )
        )
    return Section(columns=("В чате", *names), rows=tuple(rows))


def _moments(data: Recap, start: date) -> list[str]:
    """Prefer two little exchanges to a list of every counter we have."""
    facts = []
    peak, hits = data.daily.most_common(1)[0]
    if len(data.daily) > 1 and hits > min(data.daily.values()):
        day = f"{peak.day} {MONTHS[peak.month - 1]}"
        if start.year != data.until.year:
            day += f" {peak.year} года"
        facts.append(f"Больше всего писали {day} ({messages(hits)}).")

    def times(n: int) -> str:
        return count(n, "раз раза раз")

    encore = sum(p.encore for p in data.people)
    if encore:
        facts.append(f"{times(encore)} собирались спать и снова писали.")
    if data.terse_reply:
        facts.append(
            f"{times(data.terse_reply)} на длинное сообщение отвечали одним словом."
        )
    if data.double_laugh:
        facts.append(f"{times(data.double_laugh)} отвечали смехом на смех.")
    if data.phrases:
        phrase, n = data.phrases.most_common(1)[0]
        if n > 1:
            facts.append(f"«{phrase.capitalize()}» написали {times(n)}.")
    streak = data.streak()
    if streak > 1 and streak < len(data.daily):
        facts.append(f"Писали {count(streak, 'день дня дней')} подряд.")
    seconds = sum(p.seconds for p in data.people)
    if seconds:
        facts.append(f"Голосовых на {duration(seconds)}.")
    return facts[:3]


def _percent(hits: int, total: int) -> str:
    if not hits:
        return "0%"
    if hits * 1000 < total:
        return "<0,1%"
    return f"{100 * hits / total:.1f}".removesuffix(".0").replace(".", ",") + "%"


def _scale(start: date, end: date):
    days = (end - start).days + 1
    months = (end.year - start.year) * 12 + end.month - start.month + 1
    if days <= 7:
        return "Дата", lambda day: day.strftime("%d.%m")
    if days <= 31:

        def week_start(day: date) -> str:
            week = start + ((day - start).days // 7) * 7 * DAY
            return week.strftime("%d.%m")

        return "Неделя с", week_start
    if months <= 12:

        def month_label(day: date) -> str:
            month = SHORT_MONTHS[day.month - 1]
            return month if start.year == end.year else f"{month} {day:%y}"

        return "Месяц", month_label
    return "Год", lambda day: str(day.year)


def _changes(data: Recap, start: date) -> Section | None:
    timeline = data.timeline
    assert timeline is not None
    column, label_for = _scale(start, data.until)
    periods: dict[str, Counter] = {}
    for day in sorted(timeline.days):
        values = periods.setdefault(label_for(day), Counter())
        for bucket in timeline.days[day]:
            values.update(bucket.counts)

    if len(periods) < 2:
        return None
    keys = [
        key
        for key in ("Всего", "Сердца", "Нежность", "Эмодзи", "Реакции")
        if any(c[key] for c in periods.values())
    ][:3]
    rows = []
    for label, counts in periods.items():
        cells = [
            _percent(counts[k], counts["Всего"])
            if k == "Нежность"
            else number(counts[k])
            for k in keys
        ]
        rows.append((label, *cells))
    return Section(columns=(column, "Сообщ.", *keys[1:]), rows=tuple(rows))


def build_compact(data: Recap, names: tuple[str, str]) -> Report:
    names = distinguish(names)
    start = data.since or min(data.daily)
    end = data.until
    trends = data.timeline is not None
    subtitle = date_span(start, end) if start != end else f"{start:%d.%m.%Y}"
    authors = _authors(data, names, trends)
    sections = [authors]
    if trends:
        title = "Динамика переписки"
        changes = _changes(data, start)
        if changes:
            sections.append(changes)
    else:
        title = "Наша переписка"
        active = count(len(data.daily), "день дня дней")
        summary = f"{messages(data.total)} за {active} общения"
        if start == date(end.year, 1, 1) and end == date(end.year, 12, 31):
            title = f"Наш {start.year} в переписке"
            subtitle = summary
        elif start != end:
            sections.insert(0, Section(fact=summary))
        facts = _moments(data, start)
        if facts:
            sections.append(Section(fact="\n".join(facts)))
    return Report(title, names, tuple(sections), subtitle=subtitle)
