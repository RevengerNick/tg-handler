"""One pass in Telegram history order. Keep counts, dates and no message bodies."""

import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from .timeline import HEARTS, Bucket, Timeline, record_icons

WORD = re.compile(r"[^\W\d_]+(?:[-’'][^\W\d_]+)*")
LAUGH = re.compile(
    r"(?:[хxh][аaеe]|[аa][хxh]){2,}|\){3,}|[😂🤣]|\b(?:лол|кек|lol|ахах|хах)\b"
)
NIGHT = re.compile(
    r"\b(?:я спать|иду спать|пош[её]л спать|пошла спать|спок(?:и|ушки)?|спокойной ночи|сладких снов)\b"
)
CARE = re.compile(
    r"\b(?:ты как|как ты|как дела|как самочувствие|ты дома|ты доехал[аи]?|ты поел[аи]?|вс[её] хорошо|держись|я рядом|береги себя|выздоравливай)\b"
)
WARM = re.compile(
    r"\b(?:обнимаю|люблю тебя|я тебя люблю|целую|скучаю|горжусь тобой|спасибо|благодарю)\b|[🥰🫶🤗]"
)
SAD = re.compile(
    r"\b(?:мне грустно|я устал[а]?|тяж[её]лый день|мне плохо|нет сил|хочу плакать)\b|[😢😭💔]"
)
BRIEF = re.compile(
    r"(?:ок(?:ей)?|ok(?:ay)?|ага|угу|ясно|понял[а]?|да|нет|ладно|хорошо)[.!… )]*"
)
RITUALS = (
    "ты где",
    "ты дома",
    "доброе утро",
    "что делаешь",
    "я выхожу",
    "скинь",
    "сейчас",
    "пять минут",
    "давай",
    "скучаю",
    "люблю",
)
PHRASE = re.compile(r"\b(?:" + "|".join(RITUALS) + r")\b")


@dataclass
class Person:
    messages: int = 0
    words: int = 0
    laughs: int = 0
    warmth: int = 0
    care: int = 0
    sad: int = 0
    nights: int = 0
    goodnight: int = 0
    encore: int = 0
    voice: int = 0
    seconds: int = 0
    circles: int = 0
    photos: int = 0
    stickers: int = 0
    questions: int = 0
    brief: int = 0
    longest: int = 0
    burst: int = 0
    fast: int = 0
    last_seen: datetime | None = None


@dataclass
class Event:
    when: datetime
    who: int
    laugh: bool
    brief: bool
    caring: bool


@dataclass
class Recap:
    until: date
    since: date | None = None
    timeline: Timeline | None = None
    people: tuple[Person, Person] = field(default_factory=lambda: (Person(), Person()))
    daily: Counter[date] = field(default_factory=Counter)
    hours: Counter[int] = field(default_factory=Counter)
    first: dict[date, int] = field(default_factory=dict)
    phrases: Counter[str] = field(default_factory=Counter)
    both: set[date] = field(default_factory=set)
    pause: timedelta = timedelta()
    returned: Event | None = None
    double_laugh: int = 0
    terse_reply: int = 0
    support: int = 0
    _later: Event | None = None
    _run: int = 0
    _icons: tuple[Bucket, Bucket] = field(default_factory=lambda: (Bucket(), Bucket()))

    @property
    def totals(self) -> tuple[Bucket, Bucket]:
        if self.timeline is not None:
            return self.timeline.combine(self.since or min(self.daily), self.until)
        return self._icons

    @property
    def total(self) -> int:
        return sum(p.messages for p in self.people)

    def streak(self) -> int:
        longest = run = 0
        for day in sorted(self.daily):
            run = run + 1 if day - timedelta(days=1) in self.daily else 1
            longest = max(longest, run)
        return longest

    def add(self, who: int, when: datetime, message) -> None:
        """Consume a single message, newest first. who=0 is the account owner."""
        day = when.date()
        self.daily[day] += 1
        self.hours[when.hour] += 1
        if day in self.first and self.first[day] != who:
            self.both.add(day)
        self.first[day] = who

        p = self.people[who]
        p.messages += 1
        p.nights += when.hour < 6
        p.photos += bool(message.photo)
        p.stickers += bool(message.sticker)
        p.circles += bool(message.video_note)
        if message.voice:
            p.voice += 1
            p.seconds += message.voice.duration or 0

        text = (message.text or message.caption or "").casefold().strip()
        self.phrases.update(PHRASE.findall(text))
        words = len(WORD.findall(text))
        laugh = bool(LAUGH.search(text))
        brief = bool(BRIEF.fullmatch(text))
        p.words += words
        p.longest = max(p.longest, words)
        p.laughs += laugh
        p.brief += brief
        p.questions += "?" in text
        care = bool(CARE.search(text))
        sad = bool(SAD.search(text))
        if self.timeline is not None:
            heart = self.timeline.add(when, who, text, message, care=care, laugh=laugh)
        else:
            heart = bool(record_icons(self._icons, who, text, message) & HEARTS)
        warm = heart or bool(WARM.search(text))
        p.warmth += warm
        p.care += care
        p.sad += sad
        if NIGHT.search(text):
            p.goodnight += 1
            if p.last_seen and p.last_seen - when <= timedelta(minutes=30):
                p.encore += 1
        p.last_seen = when

        later = self._later
        if later:
            gap = later.when - when
            if self.returned is None or gap > self.pause:
                self.pause, self.returned = gap, later
            if later.who != who:
                self.people[later.who].fast += gap <= timedelta(seconds=10)
                if gap <= timedelta(minutes=30):
                    self.support += sad and later.caring
                if gap <= timedelta(minutes=5):
                    self.double_laugh += laugh and later.laugh
                    self.terse_reply += words >= 30 and later.brief
            if later.who != who or gap > timedelta(minutes=2):
                self._run = 0
        self._run += 1
        p.burst = max(p.burst, self._run)
        self._later = Event(when, who, laugh, brief, care or warm)
