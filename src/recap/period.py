import re
from dataclasses import dataclass
from datetime import date, timedelta

EARLIEST = date(2013, 1, 1)
DAY = timedelta(days=1)


@dataclass(frozen=True)
class Period:
    """Inclusive local dates. An open start means all available history."""

    start: date | None
    end: date

    @classmethod
    def parse(cls, args: list[str], today: date) -> "Period":
        if not args:
            return cls(today.replace(month=1, day=1), today)
        if len(args) == 1:
            key = args[0].casefold()
            if key in {"всё", "все", "all"}:
                return cls(None, today)
            if (
                re.fullmatch(r"[0-9]{4}", key)
                and EARLIEST.year <= int(key) <= today.year
            ):
                year = int(key)
                return cls(date(year, 1, 1), min(today, date(year, 12, 31)))
            if match := re.fullmatch(r"([1-9][0-9]{0,4})[дd]", key):
                start = today - (int(match[1]) - 1) * DAY
                if start >= EARLIEST:
                    return cls(start, today)
        if len(args) == 2 and all(
            re.fullmatch(r"\d{1,2}\.\d{1,2}\.\d{4}", arg) for arg in args
        ):
            start, end = (date(*map(int, arg.split(".")[::-1])) for arg in args)
            if EARLIEST <= start <= end <= today:
                return cls(start, end)
        raise ValueError("Invalid recap period")
