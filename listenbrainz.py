import asyncio
import html
import io
import json
import logging
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from PIL import Image
from pyrogram import Client, enums
from pyrogram.types import LinkPreviewOptions, Message

from .registry import command

logger = logging.getLogger("userbot.listenbrainz")

BASE_DIR = Path(__file__).resolve().parent.parent
STATE_FILE = BASE_DIR / ".listenbrainz_state.json"
API_BASE = "https://api.listenbrainz.org/1"
PROFILE_BASE = "https://listenbrainz.org/user"
_USER_AGENT = "eepyUB/1.0 (https://github.com/; personal userbot)"
_NO_PREVIEW = LinkPreviewOptions(is_disabled=True)
_TAG_CLEAN_RE = re.compile(r"[^a-z0-9_]+")
_PLAYCOUNT_TTL = 300.0
_PLAYCOUNT_CACHE: dict[str, tuple[float, dict[str, int], dict[tuple[str, str], int]]] = {}


def _load_state() -> dict:
    if not STATE_FILE.is_file():
        return {}
    try:
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_state(state: dict) -> None:
    try:
        STATE_FILE.write_text(json.dumps(state, indent=2), encoding="utf-8")
    except OSError as exc:
        logger.warning("Failed to save ListenBrainz state: %s", exc)


def _http_get_bytes(url: str, timeout: int = 8, max_bytes: int = 5_000_000) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ValueError("Response too large.")
    return data


def _http_get_json(url: str, timeout: int = 10) -> dict:
    return json.loads(_http_get_bytes(url, timeout=timeout).decode("utf-8"))


def _api_get(path: str) -> dict:
    try:
        return _http_get_json(f"{API_BASE}{path}", timeout=12)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise ValueError("ListenBrainz user not found.") from exc
        raise ValueError(f"ListenBrainz API error (HTTP {exc.code}).") from exc


def _get_listen_count_sync(username: str) -> int:
    u = urllib.parse.quote(username, safe="")
    data = _api_get(f"/user/{u}/listen-count")
    return int(data.get("payload", {}).get("count", 0))


def _get_now_or_recent_sync(username: str) -> tuple[str, dict | None]:
    u = urllib.parse.quote(username, safe="")
    now_data = _api_get(f"/user/{u}/playing-now")
    now_listens = now_data.get("payload", {}).get("listens") or []
    if now_listens:
        return "now", now_listens[0]

    recent_data = _api_get(f"/user/{u}/listens?count=1")
    recent_listens = recent_data.get("payload", {}).get("listens") or []
    if recent_listens:
        return "recent", recent_listens[0]
    return "empty", None


def _get_recent_list_sync(username: str, count: int) -> list[dict]:
    u = urllib.parse.quote(username, safe="")
    data = _api_get(f"/user/{u}/listens?count={count}")
    return list(data.get("payload", {}).get("listens") or [])


def _format_ago(ts: int | None) -> str:
    if not ts:
        return ""
    diff = max(0, int(time.time() - ts))
    if diff < 60:
        return "just now"
    if diff < 3600:
        return f"{diff // 60}m ago"
    if diff < 86400:
        return f"{diff // 3600}h ago"
    return f"{diff // 86400}d ago"


def _sanitize_tag(raw: str) -> str:
    cleaned = _TAG_CLEAN_RE.sub("", raw.lower().strip().replace(" ", "_").replace("-", "_"))
    cleaned = cleaned.strip("_")
    return f"#{cleaned}" if cleaned else ""


def _extract_meta(listen: dict) -> tuple[str, str, str, str]:
    meta = listen.get("track_metadata") or {}
    track = str(meta.get("track_name") or "Unknown Track").strip()
    artist = str(meta.get("artist_name") or "Unknown Artist").strip()
    album = str(meta.get("release_name") or "").strip()
    add_info = meta.get("additional_info") or {}
    origin_url = str(add_info.get("origin_url") or "").strip()
    if origin_url and not origin_url.startswith(("http://", "https://")):
        origin_url = ""
    return track, artist, album, origin_url


def _fetch_lb_tags(recording_mbid: str) -> list[str]:
    if not recording_mbid:
        return []
    try:
        data = _http_get_json(
            f"{API_BASE}/metadata/recording/?recording_mbids={urllib.parse.quote(recording_mbid, safe='')}&inc=tag",
            timeout=6,
        )
        entry = data.get(recording_mbid) or {}
        tag_block = entry.get("tag") or {}
        raw_tags: list[str] = []
        for source_key in ("recording", "artist"):
            for item in tag_block.get(source_key) or []:
                name = item.get("tag") if isinstance(item, dict) else None
                if name:
                    raw_tags.append(str(name))
        result: list[str] = []
        seen: set[str] = set()
        for t in raw_tags:
            ht = _sanitize_tag(t)
            if ht and ht not in seen:
                seen.add(ht)
                result.append(ht)
            if len(result) >= 4:
                break
        return result
    except Exception:
        return []


def _resize_cover(raw_bytes: bytes, size: int = 300) -> bytes:
    """Downscale cover art so Telegram renders a compact card matching LastFM Robot."""
    try:
        with Image.open(io.BytesIO(raw_bytes)) as img:
            img = img.convert("RGB")
            img.thumbnail((size, size), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=90, optimize=True)
            return buf.getvalue()
    except Exception:
        return raw_bytes


def _http_get_json_optional(url: str, timeout: int = 8) -> dict | None:
    req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        if resp.status == 204:
            return None
        raw = resp.read(5_000_001)
    if not raw:
        return None
    return json.loads(raw.decode("utf-8"))


def _build_playcount_cache_sync(
    username: str,
) -> tuple[dict[str, int], dict[tuple[str, str], int]]:
    u = urllib.parse.quote(username, safe="")
    by_mbid: dict[str, int] = {}
    by_name: dict[tuple[str, str], int] = {}

    try:
        stats = _http_get_json_optional(
            f"{API_BASE}/stats/user/{u}/recordings?range=all_time&count=100",
            timeout=6,
        )
        recordings = (stats or {}).get("payload", {}).get("recordings") or []
        for rec in recordings:
            cnt = int(rec.get("listen_count") or 0)
            if cnt <= 0:
                continue
            mbid = str(rec.get("recording_mbid") or "").strip()
            if mbid:
                by_mbid[mbid] = cnt
            art = str(rec.get("artist_name") or "").strip().lower()
            trk = str(rec.get("recording_name") or "").strip().lower()
            if art and trk:
                by_name[(art, trk)] = cnt
        if by_mbid or by_name:
            return by_mbid, by_name
    except Exception:
        pass

    deadline = time.monotonic() + 8.0
    max_ts: int | None = None
    for _ in range(3):
        if time.monotonic() >= deadline:
            break
        qs = f"count=1000" + (f"&max_ts={max_ts}" if max_ts is not None else "")
        try:
            data = _http_get_json_optional(f"{API_BASE}/user/{u}/listens?{qs}", timeout=6)
        except Exception:
            break
        listens = (data or {}).get("payload", {}).get("listens") or []
        if not listens:
            break
        for item in listens:
            meta = item.get("track_metadata") or {}
            art = str(meta.get("artist_name") or "").strip().lower()
            trk = str(meta.get("track_name") or "").strip().lower()
            if art and trk:
                key = (art, trk)
                by_name[key] = by_name.get(key, 0) + 1
            mbid = str(
                (meta.get("mbid_mapping") or {}).get("recording_mbid")
                or (meta.get("additional_info") or {}).get("recording_mbid")
                or ""
            ).strip()
            if mbid:
                by_mbid[mbid] = by_mbid.get(mbid, 0) + 1
        if len(listens) < 1000:
            break
        oldest = listens[-1].get("listened_at")
        if not isinstance(oldest, int):
            break
        max_ts = oldest

    return by_mbid, by_name


def _get_play_count_sync(
    username: str, artist: str, track: str, recording_mbid: str
) -> int | None:
    key_user = username.lower()
    now = time.time()
    cached = _PLAYCOUNT_CACHE.get(key_user)
    if cached and (now - cached[0]) < _PLAYCOUNT_TTL:
        by_mbid, by_name = cached[1], cached[2]
    else:
        by_mbid, by_name = _build_playcount_cache_sync(username)
        if by_mbid or by_name:
            _PLAYCOUNT_CACHE[key_user] = (now, by_mbid, by_name)

    if recording_mbid and recording_mbid in by_mbid:
        return by_mbid[recording_mbid]
    pair = (artist.strip().lower(), track.strip().lower())
    if pair in by_name:
        return by_name[pair]
    return None


def _enrich_track_sync(listen: dict, username: str = "") -> dict:
    track, artist, album, origin_url = _extract_meta(listen)
    meta = listen.get("track_metadata") or {}
    mbid_map = meta.get("mbid_mapping") or {}
    add_info = meta.get("additional_info") or {}

    recording_mbid = str(mbid_map.get("recording_mbid") or add_info.get("recording_mbid") or "").strip()
    caa_mbid = str(mbid_map.get("caa_release_mbid") or "").strip()
    release_mbid = str(mbid_map.get("release_mbid") or add_info.get("release_mbid") or "").strip()

    tags = _fetch_lb_tags(recording_mbid)
    cover_bytes: bytes | None = None
    track_url = origin_url or (f"https://musicbrainz.org/recording/{recording_mbid}" if recording_mbid else "")

    for mbid in (caa_mbid, release_mbid):
        if not mbid:
            continue
        try:
            cover_bytes = _http_get_bytes(
                f"https://coverartarchive.org/release/{urllib.parse.quote(mbid, safe='')}/front-500",
                timeout=6,
            )
            if cover_bytes:
                break
        except Exception:
            continue

    if cover_bytes is None or not tags or not album or not track_url:
        try:
            term = urllib.parse.urlencode({"term": f"{artist} {track}", "entity": "song", "limit": "1"})
            itunes = _http_get_json(f"https://itunes.apple.com/search?{term}", timeout=6)
            results = itunes.get("results") or []
            if results:
                hit = results[0]
                if cover_bytes is None:
                    art_url = str(hit.get("artworkUrl100") or "")
                    if art_url:
                        art_url = art_url.replace("100x100bb", "600x600bb")
                        try:
                            cover_bytes = _http_get_bytes(art_url, timeout=6)
                        except Exception:
                            pass
                if not tags:
                    genre = _sanitize_tag(str(hit.get("primaryGenreName") or ""))
                    if genre:
                        tags = [genre]
                if not album:
                    album = str(hit.get("collectionName") or "").strip()
                if not track_url:
                    candidate = str(hit.get("trackViewUrl") or "").strip()
                    if candidate.startswith(("http://", "https://")):
                        track_url = candidate
        except Exception:
            pass

    if cover_bytes:
        cover_bytes = _resize_cover(cover_bytes, 430)

    play_count = None
    if username:
        play_count = _get_play_count_sync(username, artist, track, recording_mbid)

    return {
        "cover_bytes": cover_bytes,
        "tags": tags,
        "track_url": track_url,
        "album": album,
        "play_count": play_count,
    }


def _resolve_username(explicit: str) -> str:
    if explicit:
        return explicit.strip()
    return str(_load_state().get("username") or "").strip()


@command(
    name="lbset",
    pattern=r"^\.\s*lbset(?:\s+(\S+))?$",
    usage=".lbset <username>",
    description="Set your default ListenBrainz username.",
)
async def lbset_handler(client: Client, message: Message) -> None:
    username = (message.matches[0].group(1) or "").strip() if message.matches else ""
    if not username:
        await message.edit_text(
            "🎵 <code>ListenBrainz</code>\n\n"
            "<b>Usage:</b> <code>.lbset &lt;username&gt;</code>",
            parse_mode=enums.ParseMode.HTML,
            link_preview_options=_NO_PREVIEW,
        )
        return

    await message.edit_text(
        f"🎵 Checking ListenBrainz user <code>{html.escape(username)}</code>...",
        parse_mode=enums.ParseMode.HTML,
        link_preview_options=_NO_PREVIEW,
    )
    try:
        count = await asyncio.to_thread(_get_listen_count_sync, username)
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        await message.edit_text(
            f"⚠️ <code>ListenBrainz</code> Error\n\n"
            f"<blockquote>{html.escape(str(exc))}</blockquote>",
            parse_mode=enums.ParseMode.HTML,
            link_preview_options=_NO_PREVIEW,
        )
        return

    state = _load_state()
    state["username"] = username
    _save_state(state)

    profile_url = f"{PROFILE_BASE}/{urllib.parse.quote(username, safe='')}/"
    await message.edit_text(
        f"✅ <code>ListenBrainz</code> Linked\n\n"
        f'<blockquote>User: <a href="{html.escape(profile_url, quote=True)}">{html.escape(username)}</a>\n'
        f"Total listens: <b>{count:,}</b></blockquote>\n\n"
        "Use <code>.np</code> or <code>.lbrecent</code> anytime!",
        parse_mode=enums.ParseMode.HTML,
        link_preview_options=_NO_PREVIEW,
    )


@command(
    name="np",
    pattern=r"^\.\s*(?:np|lb)(?:\s+(\S+))?$",
    usage=".np [username]",
    description="Show currently playing or last played ListenBrainz track with cover.",
)
async def np_handler(client: Client, message: Message) -> None:
    arg = (message.matches[0].group(1) or "").strip() if message.matches else ""
    username = _resolve_username(arg)
    if not username:
        await message.edit_text(
            "🎵 <code>ListenBrainz</code>\n\n"
            "<blockquote>No username set yet. Run <code>.lbset &lt;username&gt;</code> "
            "or use <code>.np &lt;username&gt;</code>.</blockquote>",
            parse_mode=enums.ParseMode.HTML,
            link_preview_options=_NO_PREVIEW,
        )
        return

    try:
        status, listen = await asyncio.to_thread(_get_now_or_recent_sync, username)
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        await message.edit_text(
            f"⚠️ <code>ListenBrainz</code> Error\n\n"
            f"<blockquote>{html.escape(str(exc))}</blockquote>",
            parse_mode=enums.ParseMode.HTML,
            link_preview_options=_NO_PREVIEW,
        )
        return

    profile_url = f"{PROFILE_BASE}/{urllib.parse.quote(username, safe='')}/"
    if not arg:
        me = await client.get_me()
        display_name = (me.first_name or username).strip()
    else:
        display_name = username
    safe_user = f'<a href="{html.escape(profile_url, quote=True)}">{html.escape(display_name)}</a>'

    if status == "empty" or not listen:
        await message.edit_text(
            f"🎵 {safe_user} has no recent listens yet.",
            parse_mode=enums.ParseMode.HTML,
            link_preview_options=_NO_PREVIEW,
        )
        return

    track, artist, _, _ = _extract_meta(listen)
    extra = await asyncio.to_thread(_enrich_track_sync, listen, username)
    album = extra["album"]
    track_url = extra["track_url"]
    tags = extra["tags"]
    cover_bytes = extra["cover_bytes"]
    play_count = extra["play_count"]

    if status == "now":
        status_line = f"{safe_user} is now listening to"
    else:
        ago = _format_ago(listen.get("listened_at"))
        ago_str = f" ({ago})" if ago else ""
        status_line = f"{safe_user} was last listening to{ago_str}"

    if track_url:
        track_html = f'<a href="{html.escape(track_url, quote=True)}">{html.escape(track)}</a>'
    else:
        track_html = f"<b>{html.escape(track)}</b>"

    album_part = f", [{html.escape(album)}]" if album else ""
    plays_part = ""
    if play_count and play_count > 0:
        plays_part = f", {play_count} play{'s' if play_count != 1 else ''}"
    track_line = f"🎧 <i>{html.escape(artist)}</i> — {track_html}{album_part}{plays_part}"

    parts = [status_line, track_line]
    if tags:
        parts.extend(["", " ".join(html.escape(t) for t in tags)])
    caption = "\n".join(parts)

    if cover_bytes:
        try:
            buf = io.BytesIO(cover_bytes)
            buf.name = "cover.jpg"
            await client.send_photo(
                message.chat.id,
                photo=buf,
                caption=caption,
                parse_mode=enums.ParseMode.HTML,
                show_caption_above_media=True,
                reply_to_message_id=message.reply_to_message_id,
            )
            await message.delete()
            return
        except Exception as exc:
            logger.warning("Failed to send .np cover photo: %s", exc)

    await message.edit_text(
        caption,
        parse_mode=enums.ParseMode.HTML,
        link_preview_options=_NO_PREVIEW,
    )


@command(
    name="lbrecent",
    pattern=r"^\.\s*lbrecent(?:\s+(.+))?$",
    usage=".lbrecent [username] [count]",
    description="Show recent ListenBrainz tracks (default 5, max 10).",
)
async def lbrecent_handler(client: Client, message: Message) -> None:
    raw = (message.matches[0].group(1) or "").strip() if message.matches else ""
    tokens = raw.split() if raw else []
    explicit_user = ""
    count = 5

    for tok in tokens:
        if tok.isdigit():
            count = max(1, min(10, int(tok)))
        elif not explicit_user:
            explicit_user = tok

    username = _resolve_username(explicit_user)
    if not username:
        await message.edit_text(
            "🎵 <code>ListenBrainz</code>\n\n"
            "<blockquote>No username set yet. Run <code>.lbset &lt;username&gt;</code> "
            "or use <code>.lbrecent &lt;username&gt; [count]</code>.</blockquote>",
            parse_mode=enums.ParseMode.HTML,
            link_preview_options=_NO_PREVIEW,
        )
        return

    try:
        listens = await asyncio.to_thread(_get_recent_list_sync, username, count)
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        await message.edit_text(
            f"⚠️ <code>ListenBrainz</code> Error\n\n"
            f"<blockquote>{html.escape(str(exc))}</blockquote>",
            parse_mode=enums.ParseMode.HTML,
            link_preview_options=_NO_PREVIEW,
        )
        return

    profile_url = f"{PROFILE_BASE}/{urllib.parse.quote(username, safe='')}/"
    safe_user = f'<a href="{html.escape(profile_url, quote=True)}">{html.escape(username)}</a>'

    if not listens:
        await message.edit_text(
            f"🎵 <code>ListenBrainz</code> — {safe_user}\n\n"
            "<i>No recent listens found yet.</i>",
            parse_mode=enums.ParseMode.HTML,
            link_preview_options=_NO_PREVIEW,
        )
        return

    rows: list[str] = []
    for idx, listen in enumerate(listens, start=1):
        track, artist, _, _ = _extract_meta(listen)
        ago = _format_ago(listen.get("listened_at"))
        ago_str = f" <i>({ago})</i>" if ago else ""
        rows.append(f"{idx}. <b>{html.escape(track)}</b> — {html.escape(artist)}{ago_str}")

    await message.edit_text(
        f"🎵 <code>Recent Listens</code> — {safe_user}\n\n"
        f"<blockquote>{chr(10).join(rows)}</blockquote>",
        parse_mode=enums.ParseMode.HTML,
        link_preview_options=_NO_PREVIEW,
    )
