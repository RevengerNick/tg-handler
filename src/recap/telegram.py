import asyncio
import logging
import re
import time
from contextlib import suppress
from datetime import datetime
from zoneinfo import ZoneInfo

from pyrogram import Client, enums, types
from pyrogram.errors import BadRequest, FloodWait, Forbidden, NotAcceptable, RPCError

from .compact import build_compact
from .metrics import Recap
from .period import DAY, Period
from .report import Report, build_report, name
from .timeline import Timeline
from .trends import build_trends

logger = logging.getLogger(__name__)
LOCAL = ZoneInfo("Asia/Tashkent")
_busy: set[int] = set()
_TITLE = re.compile(
    r"(?:Наш \d{4} в переписке|Переписка за период|Наша переписка|Динамика переписки)(?:\n|$)"
)
_SUBTITLE = re.compile(r"\d{2}\.\d{2}\.\d{4}|\d[\d ]* сообщени[еяй] за ")


def is_recap(msg: types.Message) -> bool:
    if msg.rich_message and msg.rich_message.blocks:
        title = msg.rich_message.blocks[0].text
        return bool(title and _TITLE.match(title.plain_text or ""))
    if not msg.text or not _TITLE.match(msg.text):
        return False
    lines = msg.text.split("\n", 2)
    if "Радио на двоих" in msg.text:
        return True
    return len(lines) > 1 and (" + " in lines[1] or bool(_SUBTITLE.match(lines[1])))


async def scan(
    client: Client,
    command: types.Message,
    period: Period | int,
    now: datetime,
    *,
    trends: bool = False,
) -> Recap:
    if isinstance(period, int):
        period = Period.parse([str(period)], now.date())
    end = datetime.combine(period.end + DAY, datetime.min.time(), tzinfo=LOCAL)
    data = Recap(
        period.end, since=period.start, timeline=Timeline() if trends else None
    )
    authors = {client.me.id: 0, command.chat.id: 1}
    last_progress = time.monotonic()
    cursor = (
        {"offset_date": end} if period.end < now.date() else {"offset_id": command.id}
    )
    retries = 0

    while True:
        try:
            async for msg in client.get_chat_history(command.chat.id, **cursor):
                # Resume after the last consumed id if Telegram interrupts pagination.
                cursor = {"offset_id": msg.id}
                if not msg.date:
                    continue
                when = msg.date.astimezone(LOCAL)
                if period.start and when.date() < period.start:
                    return data
                if when >= end or msg.id == command.id or msg.service or msg.empty:
                    continue
                if not msg.from_user or msg.from_user.id not in authors:
                    continue
                if is_recap(msg):
                    continue
                data.add(authors[msg.from_user.id], when, msg)
                if period.start is None:
                    data.since = when.date()
                retries = 0
                if time.monotonic() - last_progress >= 15:
                    last_progress = time.monotonic()
                    with suppress(RPCError):
                        await command.edit(
                            f"Обработано сообщений: {data.total}. Дошёл до {when:%d.%m.%Y}."
                        )
            return data
        except FloodWait as error:
            retries += 1
            if error.value > 120 or retries > 3:
                raise
            await asyncio.sleep(error.value + 1)


async def deliver(client: Client, command: types.Message, report: Report) -> None:
    for page in report.pages(30000):
        try:
            await client.send_rich_message(command.chat.id, page.rich())
        except (BadRequest, Forbidden, NotAcceptable) as error:
            code = re.fullmatch(r"\[\d{3} ([A-Z0-9_]{1,80})\]", str(error.value))
            logger.warning(
                "RichMessage rejected, using plain recap: %s",
                code[1] if code else type(error).__name__,
            )
            parts = list(page.pages(4000))
            options = {
                "parse_mode": enums.ParseMode.DISABLED,
                "disable_web_page_preview": True,
            }
            if len(parts) == 1 and page == report:
                body, entities = page.fallback()
                await command.edit(body, entities=entities or None, **options)
                return
            for part in parts:
                body, entities = part.fallback()
                await client.send_message(
                    command.chat.id, body, entities=entities or None, **options
                )
    with suppress(RPCError, OSError):
        await command.delete()


async def send_recap(
    client: Client, command: types.Message, args: list[str], *, trends: bool = False
) -> None:
    if not command.from_user or command.from_user.id != client.me.id:
        return
    chat = command.chat
    action = ".динамика" if trends else ".итоги"
    if chat.type != enums.ChatType.PRIVATE or chat.id == client.me.id:
        await command.edit(f"Откройте личную переписку с человеком и напишите {action}")
        return
    now = datetime.now(LOCAL)
    detailed = bool(args) and args[-1].casefold() == "подробно"
    try:
        period = Period.parse(args[:-1] if detailed else args, now.date())
    except ValueError:
        await command.edit(
            f"Проверьте период. Примеры: {action} {now.year - 1}, {action} 180д, "
            f"{action} 01.01.2024 31.12.2024 или {action} всё."
        )
        return

    if client.me.id in _busy:
        await command.edit("Уже считаю статистику. Дождитесь первого отчёта.")
        return
    _busy.add(client.me.id)
    try:
        await command.edit("Считаю статистику переписки…")
        data = await scan(client, command, period, now, trends=trends)
        if not all(p.messages for p in data.people):
            await command.edit(
                "За выбранный период нужны сообщения от обоих собеседников."
            )
            return
        names = (
            name(client.me.first_name, "Автор"),
            name(chat.first_name, "Собеседник"),
        )
        builder = build_compact
        if detailed:
            builder = build_trends if trends else build_report
        report = await asyncio.to_thread(builder, data, names)
        await deliver(client, command, report)
    except FloodWait as error:
        with suppress(RPCError):
            await command.edit(
                f"Telegram просит подождать {error.value} с. Повторите {action} позже."
            )
    except (RPCError, OSError, ValueError) as error:
        logger.warning("Recap failed: %s", type(error).__name__)
        with suppress(RPCError):
            await command.edit(
                "Не удалось собрать статистику. Повторите команду позже."
            )
    finally:
        _busy.discard(client.me.id)
