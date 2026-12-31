import asyncio
import logging
import re
import time
from contextlib import suppress
from datetime import date, datetime
from zoneinfo import ZoneInfo

from pyrogram import Client, enums, types
from pyrogram.errors import BadRequest, FloodWait, Forbidden, NotAcceptable, RPCError

from .metrics import Recap
from .report import Report, build_report, name

logger = logging.getLogger(__name__)
LOCAL = ZoneInfo("Asia/Tashkent")
_busy: set[int] = set()
_TITLE = re.compile(r"Наш \d{4} в переписке(?:\n|$)")


def is_recap(msg: types.Message) -> bool:
    if msg.rich_message and msg.rich_message.blocks:
        title = msg.rich_message.blocks[0].text
        return bool(title and _TITLE.match(title.plain_text or ""))
    return bool(msg.text and _TITLE.match(msg.text) and "Радио на двоих" in msg.text)


async def scan(
    client: Client, command: types.Message, year: int, now: datetime
) -> Recap:
    start = datetime(year, 1, 1, tzinfo=LOCAL)
    end = datetime(year + 1, 1, 1, tzinfo=LOCAL)
    data = Recap(now.date() if year == now.year else date(year, 12, 31))
    authors = {client.me.id: 0, command.chat.id: 1}
    last_progress = time.monotonic()
    cursor = {"offset_date": end} if year < now.year else {"offset_id": command.id}

    while True:
        try:
            async for msg in client.get_chat_history(command.chat.id, **cursor):
                # Resume after the last consumed id if Telegram interrupts pagination.
                cursor = {"offset_id": msg.id}
                if not msg.date:
                    continue
                when = msg.date.astimezone(LOCAL)
                if when < start:
                    return data
                if when >= end or msg.id == command.id or msg.service or msg.empty:
                    continue
                if not msg.from_user or msg.from_user.id not in authors:
                    continue
                if is_recap(msg):
                    continue
                data.add(authors[msg.from_user.id], when, msg)
                if time.monotonic() - last_progress >= 15:
                    last_progress = time.monotonic()
                    with suppress(RPCError):
                        await command.edit(
                            f"Считаю итоги за {year} год. Сообщений: {data.total}"
                        )
            return data
        except FloodWait as error:
            if error.value > 120:
                raise
            await asyncio.sleep(error.value + 1)


async def deliver(client: Client, command: types.Message, report: Report) -> None:
    try:
        await client.send_rich_message(command.chat.id, report.rich())
    except (BadRequest, Forbidden, NotAcceptable) as error:
        logger.info("Recap sent as text after %s", type(error).__name__)
        await command.edit(
            report.plain(),
            parse_mode=enums.ParseMode.DISABLED,
            disable_web_page_preview=True,
        )
    else:
        with suppress(RPCError, OSError):
            await command.delete()


async def send_recap(client: Client, command: types.Message, args: list[str]) -> None:
    if not command.from_user or command.from_user.id != client.me.id:
        return
    chat = command.chat
    if chat.type != enums.ChatType.PRIVATE or chat.id == client.me.id:
        await command.edit("Откройте личную переписку с человеком и напишите .итоги")
        return

    now = datetime.now(LOCAL)
    year = now.year
    if args:
        if (
            len(args) != 1
            or len(args[0]) != 4
            or not args[0].isdecimal()
            or not 2013 <= int(args[0]) <= now.year
        ):
            await command.edit(
                f"Укажите год с 2013 по {now.year}. Например, .итоги {now.year - 1}"
            )
            return
        year = int(args[0])

    if client.me.id in _busy:
        await command.edit("Уже считаю итоги. Дождитесь первого отчёта.")
        return
    _busy.add(client.me.id)
    try:
        await command.edit(f"Считаю итоги переписки за {year} год…")
        data = await scan(client, command, year, now)
        if not all(p.messages for p in data.people):
            await command.edit(f"За {year} год нужны сообщения от обоих собеседников.")
            return
        names = (
            name(client.me.first_name, "Автор"),
            name(chat.first_name, "Собеседник"),
        )
        await deliver(client, command, build_report(data, names))
    except FloodWait as error:
        with suppress(RPCError):
            await command.edit(
                f"Telegram просит подождать {error.value} с. Повторите .итоги позже."
            )
    except (RPCError, OSError, ValueError) as error:
        logger.warning("Recap failed: %s", type(error).__name__)
        with suppress(RPCError):
            await command.edit("Не удалось собрать итоги. Повторите команду позже.")
    finally:
        _busy.discard(client.me.id)
