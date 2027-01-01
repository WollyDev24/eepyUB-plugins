import hashlib
import html
import io
import json
import logging
import math
import os
import random
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Tuple

from PIL import Image, ImageDraw, ImageFont, ImageOps
from pyrogram import Client, enums
from pyrogram.errors import MessageNotModified, RPCError
from pyrogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InlineQuery,
    InlineQueryResultArticle,
    InputTextMessageContent,
    LinkPreviewOptions,
    Message,
    ReplyParameters,
)

from .inline import callback_query, inline_query, is_helper_enabled, send_inline
from .registry import command

logger = logging.getLogger("userbot.quote_image")

BASE_DIR = Path(__file__).resolve().parent.parent
QUOTES_DIR = BASE_DIR / "quotes_data"
INDEX_FILE = QUOTES_DIR / "index.json"
PAGE_SIZE = 5
_MAX_SESSIONS = 50
_NO_PREVIEW = LinkPreviewOptions(is_disabled=True)

_user_client: Client | None = None
_menu_sessions: dict[str, dict] = {}

CANVAS_WIDTH = 1200
CANVAS_HEIGHT = 540
AVATAR_WIDTH = 576
TEXT_AREA_LEFT = 550
TEXT_AREA_RIGHT = 1150
TEXT_MAX_WIDTH = TEXT_AREA_RIGHT - TEXT_AREA_LEFT
TEXT_CENTER_X = (TEXT_AREA_LEFT + TEXT_AREA_RIGHT) // 2
TEXT_MAX_HEIGHT = 310

_REGULAR_FONTS = (
    "/usr/share/fonts/Adwaita/AdwaitaMono-Regular.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
)
_ITALIC_FONTS = (
    "/usr/share/fonts/Adwaita/AdwaitaMono-Italic.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Oblique.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationMono-Italic.ttf",
)


def _load_font(candidates: tuple[str, ...], size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in candidates:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _wrap_text(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont, max_width: int) -> list[str]:
    """Wrap text into lines that fit within max_width pixels."""
    lines: list[str] = []
    for paragraph in text.splitlines() or [""]:
        words = paragraph.split()
        if not words:
            lines.append("")
            continue

        current = words[0]
        # Break overly long single tokens by character if needed.
        while draw.textlength(current, font=font) > max_width and len(current) > 1:
            cut = max(1, len(current) - 1)
            while cut > 1 and draw.textlength(current[:cut], font=font) > max_width:
                cut -= 1
            lines.append(current[:cut])
            current = current[cut:]

        for word in words[1:]:
            candidate = f"{current} {word}"
            if draw.textlength(candidate, font=font) <= max_width:
                current = candidate
            else:
                lines.append(current)
                current = word
                while draw.textlength(current, font=font) > max_width and len(current) > 1:
                    cut = len(current) - 1
                    while cut > 1 and draw.textlength(current[:cut], font=font) > max_width:
                        cut -= 1
                    lines.append(current[:cut])
                    current = current[cut:]
        lines.append(current)
    return lines


def _fit_quote_text(
    draw: ImageDraw.ImageDraw,
    text: str,
) -> Tuple[ImageFont.ImageFont, list[str], int, int]:
    """Choose the largest monospace font size where wrapped text fits comfortably."""
    for size in range(44, 19, -2):
        font = _load_font(_REGULAR_FONTS, size)
        lines = _wrap_text(draw, text, font, TEXT_MAX_WIDTH)
        line_height = int(size * 1.32)
        total_height = line_height * len(lines)
        if total_height <= TEXT_MAX_HEIGHT:
            return font, lines, line_height, total_height

    font = _load_font(_REGULAR_FONTS, 20)
    lines = _wrap_text(draw, text, font, TEXT_MAX_WIDTH)
    line_height = int(20 * 1.32)
    max_lines = max(1, TEXT_MAX_HEIGHT // line_height)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        if len(lines[-1]) > 3:
            lines[-1] = lines[-1][:-3].rstrip() + "..."
        else:
            lines[-1] = "..."
    return font, lines, line_height, line_height * len(lines)


def _build_left_panel(avatar_bytes: bytes | None, author_name: str) -> Image.Image:
    """Create the left avatar panel with a smooth horizontal fade to black."""
    if avatar_bytes:
        try:
            with Image.open(io.BytesIO(avatar_bytes)) as raw:
                panel = ImageOps.fit(raw.convert("RGBA"), (AVATAR_WIDTH, CANVAS_HEIGHT), method=Image.Resampling.LANCZOS)
        except Exception:
            avatar_bytes = None

    if not avatar_bytes:
        panel = Image.new("RGBA", (AVATAR_WIDTH, CANVAS_HEIGHT), (26, 28, 36, 255))
        draw = ImageDraw.Draw(panel)
        initial = (author_name.strip()[:1] or "?").upper()
        font = _load_font(_REGULAR_FONTS, 180)
        bbox = draw.textbbox((0, 0), initial, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        draw.text(
            ((AVATAR_WIDTH - 120 - tw) // 2, (CANVAS_HEIGHT - th) // 2 - bbox[1]),
            initial,
            font=font,
            fill=(190, 195, 210, 255),
        )

    # Horizontal alpha mask: solid on the left, smooth fade to 0 on the right edge.
    fade_start = int(AVATAR_WIDTH * 0.48)
    mask_1d = bytearray(AVATAR_WIDTH)
    for x in range(AVATAR_WIDTH):
        if x < fade_start:
            mask_1d[x] = 255
        else:
            t = (x - fade_start) / max(1, AVATAR_WIDTH - 1 - fade_start)
            # Smoothstep-like curve for a clean blend into pure black.
            alpha = int(255 * (1.0 - (t * t * (3.0 - 2.0 * t))))
            mask_1d[x] = max(0, min(255, alpha))

    row_mask = Image.frombytes("L", (AVATAR_WIDTH, 1), bytes(mask_1d))
    alpha_mask = row_mask.resize((AVATAR_WIDTH, CANVAS_HEIGHT), resample=Image.Resampling.NEAREST)
    panel.putalpha(alpha_mask)
    return panel


def _render_quote_image(
    text: str,
    author_name: str,
    username: str | None,
    avatar_bytes: bytes | None,
) -> io.BytesIO:
    """Render the quote card matching the dark split-panel starfield layout."""
    canvas = Image.new("RGBA", (CANVAS_WIDTH, CANVAS_HEIGHT), (0, 0, 0, 255))
    left_panel = _build_left_panel(avatar_bytes, author_name)
    canvas.alpha_composite(left_panel, (0, 0))

    draw = ImageDraw.Draw(canvas)

    # Starfield / sparkle particles scattered across the entire card.
    seed_src = f"{text}|{author_name}|{username or ''}".encode("utf-8", errors="ignore")
    rng = random.Random(hashlib.sha256(seed_src).digest())
    for _ in range(165):
        sx = rng.randint(0, CANVAS_WIDTH - 1)
        sy = rng.randint(0, CANVAS_HEIGHT - 1)
        radius = 1 if rng.random() < 0.78 else 2
        brightness = rng.randint(150, 255)
        alpha = rng.randint(140, 255)
        draw.ellipse(
            (sx - radius, sy - radius, sx + radius, sy + radius),
            fill=(brightness, brightness, brightness, alpha),
        )

    quote_font, lines, line_height, quote_height = _fit_quote_text(draw, text)
    name_font = _load_font(_ITALIC_FONTS, 24)
    user_font = _load_font(_REGULAR_FONTS, 19)

    gap_after_quote = 26
    gap_after_line = 22
    name_height = 28
    user_gap = 10
    user_height = 22 if username else 0

    total_block_height = (
        quote_height
        + gap_after_quote
        + 2
        + gap_after_line
        + name_height
        + (user_gap + user_height if username else 0)
    )
    y = max(28, (CANVAS_HEIGHT - total_block_height) // 2)

    for line in lines:
        line_w = draw.textlength(line, font=quote_font)
        draw.text((TEXT_CENTER_X - line_w / 2, y), line, font=quote_font, fill=(255, 255, 255, 255))
        y += line_height

    y += gap_after_quote - int(line_height * 0.22)
    divider_half = 170
    draw.line(
        (TEXT_CENTER_X - divider_half, y, TEXT_CENTER_X + divider_half, y),
        fill=(210, 210, 210, 255),
        width=2,
    )
    y += gap_after_line

    attribution = f"- {author_name}"
    attr_w = draw.textlength(attribution, font=name_font)
    draw.text((TEXT_CENTER_X - attr_w / 2, y), attribution, font=name_font, fill=(238, 238, 238, 255))
    y += name_height + user_gap

    if username:
        handle = f"@{username.lstrip('@')}"
        handle_w = draw.textlength(handle, font=user_font)
        draw.text((TEXT_CENTER_X - handle_w / 2, y), handle, font=user_font, fill=(165, 165, 165, 255))

    output = io.BytesIO()
    canvas.convert("RGB").save(output, format="PNG", optimize=True)
    output.seek(0)
    output.name = "quote.png"
    return output


def _extract_author(replied: Message) -> tuple[object | None, str, str | None]:
    """Resolve the quoted author entity, display name, and optional username."""
    if replied.forward_from:
        author = replied.forward_from
    elif replied.forward_from_chat:
        author = replied.forward_from_chat
    elif replied.forward_sender_name:
        return None, replied.forward_sender_name, None
    else:
        author = replied.from_user or replied.sender_chat

    if author is None:
        return None, "Unknown", None

    name = (
        " ".join(p for p in [getattr(author, "first_name", ""), getattr(author, "last_name", "")] if p).strip()
        or getattr(author, "title", None)
        or "Unknown"
    )
    username = getattr(author, "username", None)
    return author, name, username


def _load_quotes() -> list[dict]:
    if not INDEX_FILE.exists():
        return []
    try:
        data = json.loads(INDEX_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def _save_index(entries: list[dict]) -> None:
    QUOTES_DIR.mkdir(parents=True, exist_ok=True)
    tmp_path = INDEX_FILE.with_suffix(".tmp")
    tmp_path.write_text(json.dumps(entries, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp_path.replace(INDEX_FILE)


def _save_quote_entry(
    png_bytes: bytes,
    quote: str,
    author: str,
    username: str | None,
) -> dict:
    QUOTES_DIR.mkdir(parents=True, exist_ok=True)
    qid = uuid.uuid4().hex[:8]
    filename = f"{qid}.png"
    (QUOTES_DIR / filename).write_bytes(png_bytes)
    entry = {
        "id": qid,
        "quote": quote,
        "author": author,
        "username": username,
        "ts": int(time.time()),
        "file": filename,
    }
    entries = _load_quotes()
    entries.insert(0, entry)
    _save_index(entries)
    return entry


def _delete_quote_entry(qid: str) -> bool:
    entries = _load_quotes()
    new_entries: list[dict] = []
    removed: dict | None = None
    for entry in entries:
        if entry.get("id") == qid and removed is None:
            removed = entry
        else:
            new_entries.append(entry)
    if removed is None:
        return False
    _save_index(new_entries)
    filename = removed.get("file")
    if filename:
        try:
            (QUOTES_DIR / filename).unlink(missing_ok=True)
        except OSError:
            pass
    return True


def _filter_quotes(entries: list[dict], query: str) -> list[dict]:
    if not query:
        return entries
    needle = query.lower()
    return [
        e
        for e in entries
        if needle in (e.get("quote") or "").lower()
        or needle in (e.get("author") or "").lower()
        or needle in (e.get("username") or "").lower()
    ]


def _truncate(text: str, limit: int) -> str:
    clean = " ".join(text.split())
    if len(clean) <= limit:
        return clean
    return clean[: max(1, limit - 1)].rstrip() + "…"


def _new_session(chat_id: int, query: str) -> str:
    sid = uuid.uuid4().hex[:6]
    _menu_sessions[sid] = {"chat_id": chat_id, "query": query, "page": 1}
    while len(_menu_sessions) > _MAX_SESSIONS:
        oldest = next(iter(_menu_sessions))
        del _menu_sessions[oldest]
    return sid


def _render_list(sid: str, page: int, query: str) -> tuple[str, InlineKeyboardMarkup]:
    entries = _filter_quotes(_load_quotes(), query)
    total = len(entries)
    total_pages = max(1, math.ceil(total / PAGE_SIZE))
    page = max(1, min(page, total_pages))

    if sid in _menu_sessions:
        _menu_sessions[sid]["page"] = page

    header = f"🖼️ <code>Quotes</code> Gallery — Page {page}/{total_pages} ({total} saved)"
    if query:
        header += f"\nSearch: <b>{html.escape(query)}</b>"

    if not entries:
        empty_msg = (
            f"<i>No quotes matching \"{html.escape(query)}\".</i>"
            if query
            else "<i>No saved quotes yet. Reply to a message with .q to save one!</i>"
        )
        text = f"{header}\n\n{empty_msg}"
        markup = InlineKeyboardMarkup(
            [[InlineKeyboardButton("✖️ Close", callback_data="qt:x")]]
        )
        return text, markup

    start = (page - 1) * PAGE_SIZE
    page_items = entries[start : start + PAGE_SIZE]

    lines = []
    rows: list[list[InlineKeyboardButton]] = []
    for idx, entry in enumerate(page_items, start=start + 1):
        snippet = _truncate(entry.get("quote", ""), 42)
        author = entry.get("author") or "Unknown"
        lines.append(
            f"{idx}. \"{html.escape(snippet)}\" — <b>{html.escape(author)}</b>"
        )
        btn_label = f"💬 {_truncate(entry.get('quote', ''), 24)} — {_truncate(author, 14)}"
        rows.append(
            [InlineKeyboardButton(btn_label, callback_data=f"qt:v:{sid}:{entry['id']}")]
        )

    if total_pages > 1:
        prev_page = ((page - 2) % total_pages) + 1
        next_page = (page % total_pages) + 1
        rows.append(
            [
                InlineKeyboardButton("◀️", callback_data=f"qt:l:{sid}:{prev_page}"),
                InlineKeyboardButton(f"{page}/{total_pages}", callback_data="qt:noop"),
                InlineKeyboardButton("▶️", callback_data=f"qt:l:{sid}:{next_page}"),
                InlineKeyboardButton("✖️", callback_data="qt:x"),
            ]
        )
    else:
        rows.append([InlineKeyboardButton("✖️ Close", callback_data="qt:x")])

    text = f"{header}\n\n<blockquote>" + "\n".join(lines) + "</blockquote>"
    return text, InlineKeyboardMarkup(rows)


def _render_detail(sid: str, qid: str) -> tuple[str, InlineKeyboardMarkup] | None:
    entry = next((e for e in _load_quotes() if e.get("id") == qid), None)
    if entry is None:
        return None

    quote_esc = html.escape(entry.get("quote") or "")
    author_esc = html.escape(entry.get("author") or "Unknown")
    username = entry.get("username")
    attr = f"— <b>{author_esc}</b>"
    if username:
        attr += f" (@{html.escape(username.lstrip('@'))})"

    ts = entry.get("ts")
    if isinstance(ts, (int, float)):
        date_str = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    else:
        date_str = "Unknown date"

    back_page = _menu_sessions.get(sid, {}).get("page", 1)
    text = "\n".join(
        [
            "🖼️ <code>Quote</code>",
            "",
            f"<blockquote>{quote_esc}</blockquote>",
            "",
            attr,
            f"<i>Saved {date_str}</i>",
        ]
    )
    markup = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("📤 Send Image", callback_data=f"qt:s:{sid}:{qid}"),
                InlineKeyboardButton("🗑️ Delete", callback_data=f"qt:d:{sid}:{qid}"),
            ],
            [
                InlineKeyboardButton("⬅️ Back", callback_data=f"qt:l:{sid}:{back_page}"),
                InlineKeyboardButton("✖️ Close", callback_data="qt:x"),
            ],
        ]
    )
    return text, markup


@command(
    name="q",
    pattern=r"^\.\s*q(?:\s+(.+))?$",
    usage="reply .q [text]",
    description="Create & save a quote image from the replied message.",
)
async def quote_image_handler(client: Client, message: Message) -> None:
    replied = message.reply_to_message
    if not replied:
        await message.edit_text("**Usage:** Reply to a message with `.q`.")
        return

    override_text = message.matches[0].group(1) if message.matches else None
    quote_text = (override_text or replied.text or replied.caption or "").strip()
    if not quote_text:
        await message.edit_text("**Quote failed:** Replied message has no text.")
        return

    await message.edit_text("Generating quote...")

    author, author_name, username = _extract_author(replied)
    avatar_bytes: bytes | None = None
    photo = getattr(author, "photo", None) if author else None
    file_id = getattr(photo, "big_file_id", None) or getattr(photo, "small_file_id", None)
    if file_id:
        try:
            downloaded = await client.download_media(file_id, in_memory=True)
            if isinstance(downloaded, io.BytesIO):
                avatar_bytes = downloaded.getvalue()
        except Exception:
            avatar_bytes = None

    image_buf = _render_quote_image(quote_text, author_name, username, avatar_bytes)

    try:
        _save_quote_entry(image_buf.getvalue(), quote_text, author_name, username)
    except Exception as exc:
        logger.warning("Failed to save quote image to %s: %s", QUOTES_DIR, exc)

    image_buf.seek(0)

    try:
        await client.send_photo(
            chat_id=message.chat.id,
            photo=image_buf,
            reply_parameters=ReplyParameters(message_id=replied.id),
        )
        await message.delete()
    except RPCError as exc:
        await message.edit_text(f"**Quote failed:** `{exc}`")


@command(
    name="quotes",
    pattern=r"^\.\s*quotes(?:\s+(.+))?$",
    usage=".quotes [search]",
    description="Browse, send, or delete saved quote images.",
)
async def quotes_menu_handler(client: Client, message: Message) -> None:
    global _user_client
    _user_client = client

    raw_query = message.matches[0].group(1) if message.matches else None
    query = (raw_query or "").strip()
    sid = _new_session(message.chat.id, query)

    if is_helper_enabled():
        ok = await send_inline(
            client,
            message.chat.id,
            f"qt:open:{sid}",
            reply_to=message.reply_to_message_id,
        )
        if ok:
            await message.delete()
            return

    text, _ = _render_list(sid, 1, query)
    await message.edit_text(
        text,
        parse_mode=enums.ParseMode.HTML,
        link_preview_options=_NO_PREVIEW,
    )


@inline_query(r"^qt:open:([0-9a-f]+)$")
async def quotes_inline_handler(client: Client, query: InlineQuery) -> None:
    sid = query.matches[0].group(1)
    session = _menu_sessions.get(sid, {})
    search = session.get("query", "")
    text, markup = _render_list(sid, 1, search)

    await query.answer(
        results=[
            InlineQueryResultArticle(
                id=f"qt-{sid}",
                title="Quotes Gallery",
                description="Browse saved quote images",
                input_message_content=InputTextMessageContent(
                    text,
                    parse_mode=enums.ParseMode.HTML,
                    link_preview_options=_NO_PREVIEW,
                ),
                reply_markup=markup,
            )
        ],
        cache_time=0,
        is_personal=True,
    )


@callback_query(r"^qt:(.+)$")
async def quotes_callback_handler(client: Client, cb: CallbackQuery) -> None:
    payload = cb.matches[0].group(1)
    parts = payload.split(":")
    action = parts[0]

    if action == "noop":
        await cb.answer()
        return

    if action == "x":
        try:
            await cb.edit_message_text(
                "🖼️ <code>Quotes</code> Gallery closed.",
                parse_mode=enums.ParseMode.HTML,
                reply_markup=None,
            )
        except MessageNotModified:
            pass
        await cb.answer()
        return

    if action == "l" and len(parts) == 3:
        sid = parts[1]
        try:
            page = int(parts[2])
        except ValueError:
            page = 1
        search = _menu_sessions.get(sid, {}).get("query", "")
        text, markup = _render_list(sid, page, search)
        try:
            await cb.edit_message_text(
                text,
                parse_mode=enums.ParseMode.HTML,
                link_preview_options=_NO_PREVIEW,
                reply_markup=markup,
            )
        except MessageNotModified:
            pass
        await cb.answer()
        return

    if action == "v" and len(parts) == 3:
        sid, qid = parts[1], parts[2]
        detail = _render_detail(sid, qid)
        if detail is None:
            search = _menu_sessions.get(sid, {}).get("query", "")
            page = _menu_sessions.get(sid, {}).get("page", 1)
            text, markup = _render_list(sid, page, search)
            try:
                await cb.edit_message_text(
                    text,
                    parse_mode=enums.ParseMode.HTML,
                    link_preview_options=_NO_PREVIEW,
                    reply_markup=markup,
                )
            except MessageNotModified:
                pass
            await cb.answer("Quote not found.", show_alert=True)
            return
        text, markup = detail
        try:
            await cb.edit_message_text(
                text,
                parse_mode=enums.ParseMode.HTML,
                link_preview_options=_NO_PREVIEW,
                reply_markup=markup,
            )
        except MessageNotModified:
            pass
        await cb.answer()
        return

    if action == "s" and len(parts) == 3:
        sid, qid = parts[1], parts[2]
        session = _menu_sessions.get(sid)
        if not session or _user_client is None:
            await cb.answer("Menu expired after restart — run .quotes again.", show_alert=True)
            return
        entry = next((e for e in _load_quotes() if e.get("id") == qid), None)
        if entry is None:
            await cb.answer("Quote not found.", show_alert=True)
            return
        img_path = QUOTES_DIR / (entry.get("file") or "")
        if not img_path.is_file():
            await cb.answer("Image file missing on server.", show_alert=True)
            return
        try:
            await _user_client.send_photo(chat_id=session["chat_id"], photo=str(img_path))
            await cb.answer("Sent!")
        except RPCError as exc:
            await cb.answer(f"Send failed: {exc}", show_alert=True)
        return

    if action == "d" and len(parts) == 3:
        sid, qid = parts[1], parts[2]
        deleted = _delete_quote_entry(qid)
        session = _menu_sessions.get(sid, {})
        search = session.get("query", "")
        page = session.get("page", 1)
        text, markup = _render_list(sid, page, search)
        try:
            await cb.edit_message_text(
                text,
                parse_mode=enums.ParseMode.HTML,
                link_preview_options=_NO_PREVIEW,
                reply_markup=markup,
            )
        except MessageNotModified:
            pass
        await cb.answer("Deleted." if deleted else "Quote not found.")
        return

    await cb.answer()
