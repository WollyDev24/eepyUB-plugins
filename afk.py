import html
import json
import logging
import re
import time
from pathlib import Path

from pyrogram import Client, enums, filters
from pyrogram.types import LinkPreviewOptions, Message

from .registry import command, on_event

logger = logging.getLogger("userbot.afk")

BASE_DIR = Path(__file__).resolve().parent.parent
STATE_FILE = BASE_DIR / ".afk_state.json"
COOLDOWN_SECONDS = 900  # 15 minutes per chat
_AFK_CMD_RE = re.compile(r"^\.\s*afk(?:\s|$)", re.IGNORECASE)

_NOTIFIED: dict[int, float] = {}


def _load_state() -> dict:
    if not STATE_FILE.is_file():
        return {"active": False, "reason": "", "since": 0.0}
    try:
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return {
                "active": bool(data.get("active", False)),
                "reason": str(data.get("reason", "")),
                "since": float(data.get("since", 0.0)),
            }
    except (OSError, ValueError, TypeError) as exc:
        logger.warning("Failed to load AFK state: %s", exc)
    return {"active": False, "reason": "", "since": 0.0}


def _save_state(state: dict) -> None:
    try:
        STATE_FILE.write_text(json.dumps(state), encoding="utf-8")
    except OSError as exc:
        logger.warning("Failed to save AFK state: %s", exc)


def _format_duration(seconds: float) -> str:
    total = max(1, int(seconds))
    days, rem = divmod(total, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, secs = divmod(rem, 60)
    parts: list[str] = []
    if days:
        parts.append(f"{days}d")
    if hours:
        parts.append(f"{hours}h")
    if minutes:
        parts.append(f"{minutes}m")
    if not parts:
        parts.append(f"{secs}s")
    return " ".join(parts)


@command(
    name="afk",
    pattern=r"^\.\s*afk(?:\s+([\s\S]+))?$",
    usage=".afk [reason]",
    description="Enable AFK auto-reply mode (disables automatically on your next message).",
)
async def afk_handler(client: Client, message: Message) -> None:
    reason = (message.matches[0].group(1) or "").strip() if message.matches else ""
    state = {"active": True, "reason": reason, "since": time.time()}
    _save_state(state)
    _NOTIFIED.clear()

    lines = ["🌙 <code>AFK</code> Mode enabled"]
    if reason:
        lines.extend(["", f"<b>Reason:</b>\n<blockquote>{html.escape(reason)}</blockquote>"])
    lines.extend(["", "<i>Turns off automatically on your next message.</i>"])
    await message.edit_text(
        "\n".join(lines),
        parse_mode=enums.ParseMode.HTML,
        link_preview_options=LinkPreviewOptions(is_disabled=True),
    )


@on_event(filters.incoming & ~filters.bot)
async def afk_incoming_listener(client: Client, message: Message) -> None:
    state = _load_state()
    if not state["active"]:
        return

    is_private = message.chat.type == enums.ChatType.PRIVATE
    if not (is_private or message.mentioned):
        return

    now = time.time()
    last_sent = _NOTIFIED.get(message.chat.id, 0.0)
    if now - last_sent < COOLDOWN_SECONDS:
        return

    _NOTIFIED[message.chat.id] = now
    duration = _format_duration(now - state["since"])

    lines = [f"🌙 <code>AFK</code> — away for <b>{duration}</b>"]
    if state["reason"]:
        lines.extend(
            ["", f"<b>Reason:</b>\n<blockquote>{html.escape(state['reason'])}</blockquote>"]
        )
    try:
        await message.reply_text(
            "\n".join(lines),
            parse_mode=enums.ParseMode.HTML,
            link_preview_options=LinkPreviewOptions(is_disabled=True),
        )
    except Exception as exc:
        logger.warning("Failed to send AFK auto-reply: %s", exc)


@on_event(filters.me)
async def afk_outgoing_listener(client: Client, message: Message) -> None:
    state = _load_state()
    if not state["active"]:
        return

    raw = (message.text or message.caption or "").strip()
    if _AFK_CMD_RE.match(raw):
        return

    elapsed = time.time() - state["since"]
    if elapsed < 2.0:
        return

    state = {"active": False, "reason": "", "since": 0.0}
    _save_state(state)
    _NOTIFIED.clear()
    logger.info("AFK disabled automatically (was away for %s).", _format_duration(elapsed))
