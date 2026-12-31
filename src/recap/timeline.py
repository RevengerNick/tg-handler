"""Daily aggregates and pairwise events, independent of the Telegram API."""

import re
from array import array
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from statistics import median

import emoji

from .period import DAY

# Only fixed categories and Unicode emoji leave the per-message parser.
PATTERNS = {
    "Утро": r"доброе утро|доброго утра|с добрым утром|доброе утречко",
    "На ночь": r"спокойной ночи|сладких снов|споки|спокушки",
    "Скучаю": r"скучаю|соскучил(?:ся|ась)",
    "Люблю тебя": r"люблю тебя|тебя люблю",
    "Объятия": r"обнимаю|целую|обнимашки",
    "Обращения": r"котик|котёнок|котенок|зая|зай|зайка|солнышко|родн(?:ой|ая)|любим(?:ый|ая)|малыш(?:ка)?",
    "Спасибо": r"спасибо|благодарю",
    "Планы": r"давай вместе|увидимся|поедем|мы с тобой|сходим вместе",
    "Быт": r"поел[аи]?|поужина(?:л[аи]?|ем)|завтрак|обед|ужин|поспал[аи]?|спал[аи]?|доехал[аи]?|дома|оденься теплее|самочувствие",
    "Извинения": r"извини(?:те)?|прости(?:те)?|виноват[а]?|прошу прощения",
    "Растянутые слова": r"[а-яёa-z]*([а-яёa-z])\1{2,}[а-яёa-z]*",
    "Привет": r"приве+т+|приветик",
    "Давай": r"давай",
    "Сейчас": r"сейчас|щас",
    "Пять минут": r"пять минут|5 минут",
    "Ты где": r"ты где|где ты",
    "Ты дома": r"ты дома",
}
MARKERS = {key: re.compile(rf"\b(?:{pattern})\b") for key, pattern in PATTERNS.items()}
HEARTS = set("❤♥❣💓💕💖💗💘💝💞💟🧡💛💚💙💜🤎🖤🤍🩷🩵🩶") | {"❤‍🔥", "❤‍🩹"}
AFFECTION = {"Скучаю", "Люблю тебя", "Объятия", "Обращения"}
ECHO = {
    "Привет",
    "Давай",
    "Сейчас",
    "Пять минут",
    "Ты где",
    "Ты дома",
    "Обращения",
    "Утро",
    "На ночь",
}
MILESTONES = (
    "С сердцем",
    "Скучаю",
    "Люблю тебя",
    "Обращения",
    "Утро",
    "На ночь",
    "После 02:00",
)


@dataclass
class Bucket:
    counts: Counter[str] = field(default_factory=Counter)
    emojis: Counter[str] = field(default_factory=Counter)
    # Four bytes per turn, independent of the size of the actual messages.
    delays: array = field(default_factory=lambda: array("I"))

    def add_reaction(self, icon: str | None) -> None:
        self.counts["Реакции"] += 1
        if icon and icon.replace("\ufe0f", "") in HEARTS:
            self.counts["Сердца"] += 1

    def merge(self, other: "Bucket") -> None:
        self.counts.update(other.counts)
        self.emojis.update(other.emojis)
        self.delays.extend(other.delays)

    @property
    def total(self) -> int:
        return self.counts["Всего"]

    @property
    def response(self) -> float | None:
        return median(self.delays) if self.delays else None


def record_icons(pair: tuple[Bucket, Bucket], who: int, text: str, msg) -> set[str]:
    """Count text by sender and reactions by reactor in a two-person chat."""
    icons = [item["emoji"].replace("\ufe0f", "") for item in emoji.emoji_list(text)]
    sender = pair[who]
    sender.emojis.update(icons)
    sender.counts["Эмодзи"] += len(icons)
    sender.counts["Сердца"] += sum(icon in HEARTS for icon in icons)

    data = getattr(msg, "reactions", None)
    for reaction in getattr(data, "reactions", data) or ():
        if not reaction or reaction.is_paid or (reaction.count or 0) <= 0:
            continue
        # chosen_order=0 is the owner's first reaction. Both can use the same emoji.
        mine = reaction.chosen_order is not None
        if mine:
            pair[0].add_reaction(reaction.emoji)
        if reaction.count > int(mine):
            pair[1].add_reaction(reaction.emoji)
    return set(icons)


@dataclass
class Turn:
    when: datetime
    who: int
    flags: set[str]
    icons: set[str]
    sticker: str | None
    animation: str | None


@dataclass
class Timeline:
    days: dict[date, tuple[Bucket, Bucket]] = field(default_factory=dict)
    firsts: dict[str, date] = field(default_factory=dict)
    _next: Turn | None = None

    def add(
        self, when: datetime, who: int, text: str, msg, *, care: bool, laugh: bool
    ) -> bool:
        """Return whether the message itself contains a heart."""
        day = when.date()
        if day not in self.days:
            self.days[day] = Bucket(), Bucket()
        bucket = self.days[day][who]
        counts = bucket.counts
        icons = record_icons(self.days[day], who, text, msg)
        flags = {key for key, pattern in MARKERS.items() if pattern.search(text)}
        if re.search(r"\){2,}|\({2,}", text):
            flags.add("Скобки")
        hearts = bool(icons & HEARTS)
        if hearts:
            flags.add("С сердцем")
        if hearts or flags & AFFECTION or icons & {"🥰", "🫶", "🤗", "😘", "😍"}:
            flags.add("Нежность")
        if care:
            flags.add("Забота")
        if laugh:
            flags.add("Смех")
        if when.hour < 6:
            flags.add("Ночью")
            if when.hour >= 2:
                flags.add("После 02:00")
            if when.hour >= 4:
                flags.add("После 04:00")
        counts.update(flags)
        counts["Всего"] += 1
        counts["GIF"] += bool(getattr(msg, "animation", None))
        turn = Turn(
            when,
            who,
            flags,
            icons,
            getattr(msg.sticker, "file_unique_id", None),
            getattr(getattr(msg, "animation", None), "file_unique_id", None),
        )
        if self._next:
            self._pair(turn, self._next)
        self._next = turn
        return hearts

    def _pair(self, before: Turn, after: Turn) -> None:
        # The reply date determines the month, including for a pair across midnight.
        seconds = int((after.when - before.when).total_seconds())
        if seconds < 0:
            return
        target = self.days[after.when.date()][after.who]
        for hours in (12, 24, 48):
            if seconds >= hours * 3600:
                target.counts[f"После {hours} ч"] += 1
        if seconds >= 12 * 3600:
            target.counts["Извинения после паузы"] += "Извинения" in after.flags
            target.counts["Забота после паузы"] += "Забота" in after.flags
        if before.who == after.who:
            return
        target.delays.append(seconds)
        if seconds > 1800:
            return
        shared = before.flags & after.flags
        if before.icons & after.icons:
            target.counts["Повтор эмодзи"] += 1
        if shared & ECHO:
            target.counts["Сходная фраза"] += 1
        if before.sticker and before.sticker == after.sticker:
            target.counts["Повтор стикера"] += 1
        if before.animation and before.animation == after.animation:
            target.counts["Повтор GIF"] += 1
        for key, label in (
            ("С сердцем", "Сердце в ответ"),
            ("Нежность", "Нежность в ответ"),
            ("Скобки", "Скобки в ответ"),
            ("Смех", "Смех в ответ"),
        ):
            if key in shared:
                target.counts[label] += 1
        if "Люблю тебя" in shared:
            self.firsts["«Люблю тебя» в ответ"] = after.when.date()

    def days_with(self, author: int, key: str) -> int:
        return sum(pair[author].counts[key] > 0 for pair in self.days.values())

    def combine(self, start: date, end: date) -> tuple[Bucket, Bucket]:
        totals = Bucket(), Bucket()
        for day, pair in self.days.items():
            if start <= day <= end:
                for dest, source in zip(totals, pair, strict=True):
                    dest.merge(source)
        return totals

    def months(self, start: date, end: date):
        grouped = defaultdict(lambda: (Bucket(), Bucket()))
        for day, pair in self.days.items():
            dest = grouped[day.replace(day=1)]
            for index, bucket in enumerate(pair):
                dest[index].merge(bucket)
        month = start.replace(day=1)
        while month <= end:
            yield month, grouped[month]
            month = (month.replace(day=28) + timedelta(days=4)).replace(day=1)

    def change(self, start: date, end: date) -> tuple[date, float, float] | None:
        """Compare adjacent 30-day windows, checking both 15-day halves."""
        if (end - start).days < 59:
            return None
        totals = [0]
        hits = [0]
        active = [0]
        for i in range((end - start).days + 1):
            pair = self.days.get(start + i * DAY, ())
            totals.append(totals[-1] + sum(p.total for p in pair))
            hits.append(hits[-1] + sum(p.counts["Нежность"] for p in pair))
            active.append(active[-1] + bool(pair))

        def share(i, j):
            return (hits[j] - hits[i]) / (totals[j] - totals[i])

        result = None
        best = 0.0
        for i in range(30, len(totals) - 30):
            if any(
                totals[j + 30] - totals[j] < 100 or active[j + 30] - active[j] < 7
                for j in (i - 30, i)
            ):
                continue
            if any(
                totals[j + 15] - totals[j] < 20 for j in (i - 30, i - 15, i, i + 15)
            ):
                continue
            left, right = share(i - 30, i), share(i, i + 30)
            if abs(left - right) <= best:
                continue
            previous = (share(i - 30, i - 15), share(i - 15, i))
            following = (share(i, i + 15), share(i + 15, i + 30))
            if max(previous) < min(following) or min(previous) > max(following):
                best = abs(left - right)
                result = start + i * DAY, left, right
        return result
