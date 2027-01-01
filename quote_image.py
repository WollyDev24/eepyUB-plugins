import hashlib
import io
import os
import random
from typing import Tuple

from PIL import Image, ImageDraw, ImageFont, ImageOps
from pyrogram import Client
from pyrogram.errors import RPCError
from pyrogram.types import Message, ReplyParameters

from .registry import command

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


@command(
    name="q",
    pattern=r"^\.\s*q(?:\s+(.+))?$",
    usage="reply .q [text]",
    description="Create a quote image from the replied message.",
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
        await client.send_photo(
            chat_id=message.chat.id,
            photo=image_buf,
            reply_parameters=ReplyParameters(message_id=replied.id),
        )
        await message.delete()
    except RPCError as exc:
        await message.edit_text(f"**Quote failed:** `{exc}`")
