import asyncio
import ast
import html
import json
import logging
import math
import os
import re
import shutil
import tempfile
import time
import urllib.parse
import urllib.request
from collections import Counter
from pathlib import Path

from pyrogram import Client, enums
from pyrogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InlineQuery,
    InlineQueryResultArticle,
    InputTextMessageContent,
    LinkPreviewOptions,
    Message,
)

from .inline import callback_query, inline_query, is_helper_enabled, send_inline
from .registry import command

logger = logging.getLogger("userbot.moon")

BASE_DIR = Path(__file__).resolve().parent.parent
PLUGINS_DIR = Path(__file__).resolve().parent
SERVICE_NAME = "tg-userbot.service"
_NO_PREVIEW = LinkPreviewOptions(is_disabled=True)

REPO = "The-MoonTg-project/custom_modules"
BRANCH = "main"
TREE_URL = f"https://api.github.com/repos/{REPO}/git/trees/{BRANCH}?recursive=1"
RAW_BASE = f"https://raw.githubusercontent.com/{REPO}/{BRANCH}/"
BLOB_BASE = f"https://github.com/{REPO}/blob/{BRANCH}/"

_INDEX_TTL = 600.0
_MAX_SOURCE_BYTES = 100_000
_PORT_TIMEOUT_SECONDS = 330
_PAGE_SIZE = 8

_index_cache: list[str] = []
_index_ts: float = 0.0
_PORT_LOCK = asyncio.Lock()
_ACTIVE_TASKS: set[asyncio.Task] = set()

_VALIDATION_SNIPPET = """
import asyncio
import glob
import py_compile
import bot
import plugins
from pyrogram import Client, enums

for path in sorted(glob.glob("plugins/*.py")):
    py_compile.compile(path, doraise=True)

bot.load_plugins()

async def check():
    app = Client("dry_check", api_id=12345, api_hash="0" * 32, in_memory=True, parse_mode=enums.ParseMode.MARKDOWN)
    plugins.register_all(app)
    print("OK:", [c.name for c in plugins.get_commands()])

asyncio.run(check())
"""


def _http_get_text(url: str, max_bytes: int = 512_000) -> str:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "eepyUB-MoonPorter/1.0"},
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        raw = resp.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise ValueError(f"Response too large (> {max_bytes} bytes).")
    return raw.decode("utf-8", errors="replace")


def _fetch_index_sync(force: bool = False) -> list[str]:
    global _index_cache, _index_ts
    now = time.time()
    if not force and _index_cache and (now - _index_ts) < _INDEX_TTL:
        return _index_cache

    data = json.loads(_http_get_text(TREE_URL, max_bytes=2_000_000))
    paths = sorted(
        item["path"]
        for item in data.get("tree", [])
        if item.get("type") == "blob"
        and item.get("path", "").endswith(".py")
        and "/" in item.get("path", "")
    )
    _index_cache = paths
    _index_ts = now
    return paths


async def _get_index(force: bool = False) -> list[str]:
    return await asyncio.to_thread(_fetch_index_sync, force)


async def _fetch_raw(url: str) -> str:
    return await asyncio.to_thread(_http_get_text, url, _MAX_SOURCE_BYTES)


def _normalize_github_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url.strip())
    if parsed.netloc == "raw.githubusercontent.com":
        return url.strip()
    if parsed.netloc in ("github.com", "www.github.com"):
        parts = parsed.path.strip("/").split("/")
        if len(parts) >= 5 and parts[2] == "blob":
            owner, repo, _, ref = parts[:4]
            rel_path = "/".join(parts[4:])
            return f"https://raw.githubusercontent.com/{owner}/{repo}/{ref}/{rel_path}"
    raise ValueError("Unsupported URL. Provide a GitHub blob or raw.githubusercontent.com .py URL.")


def _extract_summary(source: str) -> str:
    try:
        tree = ast.parse(source)
        doc = ast.get_docstring(tree)
        if doc:
            return doc.strip().splitlines()[0][:240]
    except SyntaxError:
        pass

    match = re.search(
        r"""modules_help\s*\[[^\]]+\]\s*=\s*\{([^}]+)\}""",
        source,
        re.DOTALL,
    )
    if match:
        entries = re.findall(r"""["']([^"']+)["']\s*:\s*["']([^"']+)["']""", match.group(1))
        if entries:
            lines = [f".{k.strip()} — {v.strip()}" for k, v in entries[:6]]
            return "\n".join(lines)[:400]
    return "No description found in module source."


def _find_agy() -> str | None:
    found = shutil.which("agy")
    if found:
        return found
    fallback = Path.home() / ".local" / "bin" / "agy"
    if fallback.is_file() and os.access(fallback, os.X_OK):
        return str(fallback)
    return None


def _build_env() -> dict[str, str]:
    env = os.environ.copy()
    extra_paths = [
        str(Path.home() / ".local" / "bin"),
        str(BASE_DIR / ".venv" / "bin"),
    ]
    current_path = env.get("PATH", "")
    parts = [p for p in extra_paths + current_path.split(os.pathsep) if p]
    env["PATH"] = os.pathsep.join(dict.fromkeys(parts))
    if not env.get("DISPLAY") and not env.get("WAYLAND_DISPLAY"):
        env.setdefault("SSH_CONNECTION", "1")
    return env


def _trim(text: str, limit: int = 1200) -> str:
    cleaned = text.strip()
    if len(cleaned) <= limit:
        return cleaned
    return "...\n" + cleaned[-limit:]


def _quarantine_files(paths: set[Path]) -> list[str]:
    quarantined: list[str] = []
    for path in sorted(paths):
        if path.is_file():
            target = path.with_suffix(path.suffix + ".broken")
            try:
                path.rename(target)
                quarantined.append(target.name)
            except OSError as exc:
                logger.warning("Failed to quarantine %s: %s", path.name, exc)
    return quarantined


async def _validate_plugins(env: dict[str, str]) -> tuple[bool, str]:
    venv_python = BASE_DIR / ".venv" / "bin" / "python"
    proc = await asyncio.create_subprocess_exec(
        str(venv_python),
        "-c",
        _VALIDATION_SNIPPET,
        cwd=str(BASE_DIR),
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=30)
    combined = (stdout.decode(errors="replace") + "\n" + stderr.decode(errors="replace")).strip()
    return proc.returncode == 0, combined


async def _cleanup_conversation(
    agy_bin: str, conversation_id: str, env: dict[str, str]
) -> None:
    if not conversation_id:
        return
    try:
        proc = await asyncio.create_subprocess_exec(
            agy_bin,
            "conversations",
            "clean",
            "--yes",
            conversation_id,
            cwd=tempfile.gettempdir(),
            env=env,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        await asyncio.wait_for(proc.communicate(), timeout=15)
    except Exception as exc:
        logger.warning("Failed to clean conversation %s: %s", conversation_id, exc)


async def _safe_edit(
    target,
    text: str,
    buttons: InlineKeyboardMarkup | None = None,
    parse_mode: enums.ParseMode = enums.ParseMode.HTML,
) -> None:
    edit_fn = target.edit_message_text if isinstance(target, CallbackQuery) else target.edit_text
    try:
        await edit_fn(
            text,
            parse_mode=parse_mode,
            link_preview_options=_NO_PREVIEW,
            reply_markup=buttons,
        )
    except Exception:
        try:
            await edit_fn(
                text,
                parse_mode=enums.ParseMode.DISABLED,
                link_preview_options=_NO_PREVIEW,
                reply_markup=buttons,
            )
        except Exception as exc:
            logger.warning("Failed to edit moon message: %s", exc)


def _build_port_prompt(label: str, source_url: str, source_code: str) -> str:
    return (
        "Read AGENT.md, plugins/registry.py, and plugins/inline.py first to follow "
        "repository conventions.\n\n"
        "Task: Port this Moon-Userbot (Pyrogram) module into a native Kurigram (Pyrogram 2.x fork) "
        "plugin for UserBotTG.\n"
        f"Module: {label}\n"
        f"Source URL: {source_url}\n\n"
        "Instructions:\n"
        "1. First audit the source code below for anything malicious, obfuscated, "
        "credential-stealing, or destructive. If unsafe, do NOT write any file and explain why.\n"
        "2. Otherwise, port it cleanly to Kurigram in plugins/<snake_case_name>.py.\n"
        "3. Register command(s) with @command(name=..., pattern=..., usage=..., description=...) "
        "from .registry using `async def handler(client: Client, message: Message)`. "
        "Avoid command name collisions with existing plugins in plugins/.\n"
        "4. Match the repo's HTML blockquote card style (parse_mode=enums.ParseMode.HTML, html.escape, "
        "link_preview_options=LinkPreviewOptions(is_disabled=True)).\n"
        "5. Prefer Python stdlib or already-installed packages. If a third-party package is "
        "genuinely required, add it to requirements.txt and install it with .venv/bin/pip.\n"
        "6. Do NOT edit .env, *.session*, bot.py, plugins/registry.py, plugins/inline.py, "
        "plugins/plugin.py, or plugins/moon.py.\n"
        "7. Do NOT restart tg-userbot.service.\n"
        "8. Verify syntax with .venv/bin/python -m py_compile on the created plugin file.\n"
        "9. Reply with a concise 1-3 line summary of the ported command(s) and usage.\n\n"
        "--- SOURCE CODE START ---\n"
        f"{source_code}\n"
        "--- SOURCE CODE END ---\n"
    )


async def _run_port(target, label: str, raw_url: str, agy_bin: str) -> None:
    async with _PORT_LOCK:
        before_files = set(PLUGINS_DIR.glob("*.py"))
        env = _build_env()
        conversation_id = ""

        try:
            source_code = await _fetch_raw(raw_url)
        except Exception as exc:
            await _safe_edit(
                target,
                f"🌙 <code>Moon</code> Port Failed\n\n"
                f"<b>Module:</b> <code>{html.escape(label)}</code>\n"
                f"<b>Error:</b>\n<blockquote>{html.escape(str(exc))}</blockquote>",
                buttons=None,
            )
            return

        prompt = _build_port_prompt(label, raw_url, source_code)

        try:
            proc = await asyncio.create_subprocess_exec(
                agy_bin,
                "-p",
                prompt,
                "--output-format",
                "json",
                "--dangerously-skip-permissions",
                "--disable-slash-commands",
                "--print-timeout",
                "5m",
                cwd=str(BASE_DIR),
                env=env,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            try:
                stdout_b, stderr_b = await asyncio.wait_for(
                    proc.communicate(), timeout=_PORT_TIMEOUT_SECONDS
                )
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()
                after_files = set(PLUGINS_DIR.glob("*.py"))
                quarantined = _quarantine_files(after_files - before_files)
                extra = f"\nQuarantined: <code>{html.escape(', '.join(quarantined))}</code>" if quarantined else ""
                await _safe_edit(
                    target,
                    f"🌙 <code>Moon</code> Port Timed Out\n\n"
                    f"<b>Module:</b> <code>{html.escape(label)}</code>{extra}",
                    buttons=None,
                )
                return

            stdout = stdout_b.decode(errors="replace").strip()
            stderr = stderr_b.decode(errors="replace").strip()
            summary = stdout
            if stdout:
                try:
                    data = json.loads(stdout)
                    if isinstance(data, dict):
                        conversation_id = str(data.get("conversation_id") or "").strip()
                        if "response" in data:
                            summary = str(data.get("response") or "").strip()
                except ValueError:
                    pass

            after_files = set(PLUGINS_DIR.glob("*.py"))
            new_files = after_files - before_files

            if proc.returncode != 0:
                quarantined = _quarantine_files(new_files)
                detail = _trim(stderr or summary or f"Exit code {proc.returncode}")
                extra = (
                    f"\n<b>Quarantined:</b> <code>{html.escape(', '.join(quarantined))}</code>"
                    if quarantined
                    else ""
                )
                await _safe_edit(
                    target,
                    f"🌙 <code>Moon</code> Port Failed (exit {proc.returncode})\n\n"
                    f"<b>Module:</b> <code>{html.escape(label)}</code>{extra}\n"
                    f"<b>Error:</b>\n<blockquote>{html.escape(detail)}</blockquote>",
                    buttons=None,
                )
                return

            ok, val_output = await _validate_plugins(env)
            if not ok:
                quarantined = _quarantine_files(new_files)
                detail = _trim(val_output)
                extra = (
                    f"\n<b>Quarantined:</b> <code>{html.escape(', '.join(quarantined))}</code>"
                    if quarantined
                    else ""
                )
                await _safe_edit(
                    target,
                    f"🌙 <code>Moon</code> Validation Failed (rolled back)\n\n"
                    f"<b>Module:</b> <code>{html.escape(label)}</code>{extra}\n"
                    f"<b>Error:</b>\n<blockquote>{html.escape(detail)}</blockquote>",
                    buttons=None,
                )
                return

            new_names = sorted(p.name for p in new_files)
            lines = [
                "🌙 <code>Moon</code> Module Ported!",
                "",
                f"<b>Source:</b> <code>{html.escape(label)}</code>",
            ]
            if new_names:
                lines.append(f"<b>Added:</b> <code>{html.escape(', '.join(new_names))}</code>")
            lines.extend(["", f"<blockquote>{html.escape(_trim(summary or 'Done.'))}</blockquote>"])

            under_systemd = bool(os.getenv("INVOCATION_ID"))
            if under_systemd:
                lines.extend(["", f"<i>Restarting {SERVICE_NAME}...</i>"])
            else:
                lines.extend(["", "<i>Restart the bot manually to load the new command.</i>"])

            await _safe_edit(target, "\n".join(lines), buttons=None)

            if under_systemd and new_names:
                restart_proc = await asyncio.create_subprocess_exec(
                    "systemctl",
                    "--user",
                    "restart",
                    "--no-block",
                    SERVICE_NAME,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                await restart_proc.wait()
        except Exception as exc:
            logger.exception("Unexpected error during .port")
            after_files = set(PLUGINS_DIR.glob("*.py"))
            _quarantine_files(after_files - before_files)
            await _safe_edit(
                target,
                f"🌙 <code>Moon</code> Port Error\n\n"
                f"<blockquote>{html.escape(_trim(str(exc), 500))}</blockquote>",
                buttons=None,
            )
        finally:
            if conversation_id:
                await _cleanup_conversation(agy_bin, conversation_id, env)


def _render_categories(paths: list[str], has_buttons: bool = True):
    counts = Counter(p.split("/", 1)[0] for p in paths)
    cats = sorted(counts.items())
    text = (
        f"🌙 <code>Moon</code> Custom Modules ({len(paths)} modules)\n\n"
        "<blockquote>Pick a category to browse modules, or use <code>.port &lt;name&gt;</code> directly.</blockquote>"
    )
    if not has_buttons:
        cat_lines = [f"<code>{html.escape(c)}</code> ({n})" for c, n in cats]
        return (
            f"🌙 <code>Moon</code> Custom Modules ({len(paths)} modules)\n\n"
            f"<blockquote>{chr(10).join(cat_lines)}</blockquote>\n\n"
            "Search: <code>.moon &lt;query&gt;</code> · Port: <code>.port &lt;cat/name&gt;</code>",
            None,
        )

    kb: list[list[InlineKeyboardButton]] = []
    row: list[InlineKeyboardButton] = []
    for cat, count in cats:
        row.append(InlineKeyboardButton(f"{cat} ({count})", callback_data=f"mn:c:{cat}:1"))
        if len(row) == 3:
            kb.append(row)
            row = []
    if row:
        kb.append(row)
    kb.append([InlineKeyboardButton("✖️ Close", callback_data="mn:x")])
    return text, InlineKeyboardMarkup(kb)


def _render_category_page(paths: list[str], cat: str, page: int):
    matches = [(i, p) for i, p in enumerate(paths) if p.startswith(f"{cat}/")]
    if not matches:
        return _render_categories(paths, has_buttons=True)

    total = len(matches)
    total_pages = max(1, math.ceil(total / _PAGE_SIZE))
    page = max(1, min(page, total_pages))
    slice_items = matches[(page - 1) * _PAGE_SIZE : page * _PAGE_SIZE]

    list_lines = [f"<code>{html.escape(p.split('/', 1)[1][:-3])}</code>" for _, p in slice_items]
    text = (
        f"🌙 <code>Moon</code> — <b>{html.escape(cat)}</b> ({page}/{total_pages}, {total} modules)\n\n"
        f"<blockquote>{chr(10).join(list_lines)}</blockquote>"
    )

    kb: list[list[InlineKeyboardButton]] = []
    row: list[InlineKeyboardButton] = []
    for idx, p in slice_items:
        label = p.split("/", 1)[1][:-3]
        row.append(InlineKeyboardButton(label[:20], callback_data=f"mn:v:{idx}"))
        if len(row) == 2:
            kb.append(row)
            row = []
    if row:
        kb.append(row)

    nav_row: list[InlineKeyboardButton] = []
    if total_pages > 1:
        prev_p = ((page - 2) % total_pages) + 1
        next_p = (page % total_pages) + 1
        nav_row.append(InlineKeyboardButton("◀️", callback_data=f"mn:c:{cat}:{prev_p}"))
        nav_row.append(InlineKeyboardButton(f"{page}/{total_pages}", callback_data="mn:noop"))
        nav_row.append(InlineKeyboardButton("▶️", callback_data=f"mn:c:{cat}:{next_p}"))
    nav_row.append(InlineKeyboardButton("⬅️ Cats", callback_data="mn:cats"))
    nav_row.append(InlineKeyboardButton("✖️", callback_data="mn:x"))
    kb.append(nav_row)
    return text, InlineKeyboardMarkup(kb)


def _render_search(paths: list[str], query: str, has_buttons: bool = True):
    q = query.lower().strip()
    matches = [(i, p) for i, p in enumerate(paths) if q in p.lower()][:12]
    safe_q = html.escape(query)

    if not matches:
        text = (
            f"🌙 <code>Moon</code> Search: <b>{safe_q}</b>\n\n"
            "<i>No matching modules found.</i>"
        )
        buttons = (
            InlineKeyboardMarkup(
                [
                    [
                        InlineKeyboardButton("⬅️ Cats", callback_data="mn:cats"),
                        InlineKeyboardButton("✖️", callback_data="mn:x"),
                    ]
                ]
            )
            if has_buttons
            else None
        )
        return text, buttons

    rows = [f"<code>{html.escape(p)}</code>" for _, p in matches]
    text = (
        f"🌙 <code>Moon</code> Search: <b>{safe_q}</b> ({len(matches)} shown)\n\n"
        f"<blockquote>{chr(10).join(rows)}</blockquote>"
    )
    if not has_buttons:
        return text + "\n\nPort: <code>.port &lt;cat/name&gt;</code>", None

    kb: list[list[InlineKeyboardButton]] = []
    row: list[InlineKeyboardButton] = []
    for idx, p in matches:
        label = p.split("/", 1)[1][:-3]
        row.append(InlineKeyboardButton(label[:20], callback_data=f"mn:v:{idx}"))
        if len(row) == 2:
            kb.append(row)
            row = []
    if row:
        kb.append(row)
    kb.append(
        [
            InlineKeyboardButton("⬅️ Cats", callback_data="mn:cats"),
            InlineKeyboardButton("✖️", callback_data="mn:x"),
        ]
    )
    return text, InlineKeyboardMarkup(kb)


async def _render_detail(paths: list[str], idx: int):
    if idx < 0 or idx >= len(paths):
        return _render_categories(paths, has_buttons=True)

    rel_path = paths[idx]
    cat = rel_path.split("/", 1)[0]
    raw_url = RAW_BASE + rel_path
    blob_url = BLOB_BASE + rel_path

    try:
        source = await _fetch_raw(raw_url)
        summary = _extract_summary(source)
        size_kb = len(source.encode("utf-8")) / 1024
        size_str = f"{size_kb:.1f} KB"
    except Exception as exc:
        summary = f"Could not fetch preview: {exc}"
        size_str = "N/A"

    text = "\n".join(
        [
            f"🌙 <code>Moon</code> Module: <b>{html.escape(rel_path[:-3])}</b>",
            "",
            f"<blockquote>{html.escape(summary)}</blockquote>",
            "",
            f'<b>Size:</b> {size_str} · <a href="{html.escape(blob_url, quote=True)}">View on GitHub</a>',
        ]
    )
    buttons = InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("⚡ Port & Install", callback_data=f"mn:p:{idx}")],
            [
                InlineKeyboardButton("⬅️ Back", callback_data=f"mn:c:{cat}:1"),
                InlineKeyboardButton("✖️ Close", callback_data="mn:x"),
            ],
        ]
    )
    return text, buttons


def _launch_port(target, label: str, raw_url: str, agy_bin: str) -> None:
    task = asyncio.create_task(_run_port(target, label, raw_url, agy_bin))
    _ACTIVE_TASKS.add(task)
    task.add_done_callback(_ACTIVE_TASKS.discard)


@inline_query(r"^moon:(.*)$")
async def moon_inline_handler(client: Client, query: InlineQuery) -> None:
    q = (query.matches[0].group(1) or "").strip() if query.matches else ""
    try:
        paths = await _get_index()
    except Exception as exc:
        result = InlineQueryResultArticle(
            title="Moon Custom Modules",
            input_message_content=InputTextMessageContent(
                f"🌙 <code>Moon</code> Error\n\n<blockquote>{html.escape(str(exc))}</blockquote>",
                parse_mode=enums.ParseMode.HTML,
                link_preview_options=_NO_PREVIEW,
            ),
        )
        await query.answer([result], cache_time=0, is_personal=True)
        return

    if q:
        text, buttons = _render_search(paths, q, has_buttons=True)
    else:
        text, buttons = _render_categories(paths, has_buttons=True)

    result = InlineQueryResultArticle(
        title="Moon Custom Modules",
        input_message_content=InputTextMessageContent(
            text,
            parse_mode=enums.ParseMode.HTML,
            link_preview_options=_NO_PREVIEW,
        ),
        reply_markup=buttons,
    )
    await query.answer([result], cache_time=0, is_personal=True)


@callback_query(r"^mn:(.+)$")
async def moon_callback_handler(client: Client, cb: CallbackQuery) -> None:
    raw = cb.matches[0].group(1) if cb.matches else ""
    if raw == "noop":
        await cb.answer()
        return

    if raw == "x":
        await _safe_edit(cb, "🌙 <code>Moon</code> Browser closed.", buttons=None)
        await cb.answer()
        return

    try:
        paths = await _get_index()
    except Exception as exc:
        await cb.answer(f"GitHub error: {exc}", show_alert=True)
        return

    if raw == "cats":
        text, buttons = _render_categories(paths, has_buttons=True)
        await _safe_edit(cb, text, buttons=buttons)
        await cb.answer()
        return

    parts = raw.split(":")
    action = parts[0]

    if action == "c" and len(parts) == 3:
        cat = parts[1]
        page = int(parts[2]) if parts[2].isdigit() else 1
        text, buttons = _render_category_page(paths, cat, page)
        await _safe_edit(cb, text, buttons=buttons)
        await cb.answer()
        return

    if action == "v" and len(parts) == 2 and parts[1].isdigit():
        text, buttons = await _render_detail(paths, int(parts[1]))
        await _safe_edit(cb, text, buttons=buttons)
        await cb.answer()
        return

    if action == "p" and len(parts) == 2 and parts[1].isdigit():
        if _PORT_LOCK.locked():
            await cb.answer("Another port/build is already running!", show_alert=True)
            return
        agy_bin = _find_agy()
        if not agy_bin:
            await cb.answer("agy CLI not found on server!", show_alert=True)
            return
        idx = int(parts[1])
        if idx < 0 or idx >= len(paths):
            await cb.answer("Module index expired; reopen .moon.", show_alert=True)
            return
        rel_path = paths[idx]
        raw_url = RAW_BASE + rel_path
        await _safe_edit(
            cb,
            f"⚙️ <code>Moon</code> Porting <b>{html.escape(rel_path[:-3])}</b>\n\n"
            "<i>Auditing source &amp; porting to Kurigram via Antigravity CLI...</i>",
            buttons=None,
        )
        await cb.answer("Porting started!")
        _launch_port(cb, rel_path[:-3], raw_url, agy_bin)
        return

    await cb.answer()


@command(
    name="moon",
    pattern=r"^\.\s*moon(?:\s+(.+))?$",
    usage=".moon [search]",
    description="Browse or search Moon custom_modules and port them via AI.",
)
async def moon_handler(client: Client, message: Message) -> None:
    query = (message.matches[0].group(1) or "").strip() if message.matches else ""
    if is_helper_enabled():
        ok = await send_inline(
            client,
            message.chat.id,
            f"moon:{query}",
            reply_to=message.reply_to_message_id,
        )
        if ok:
            await message.delete()
            return

    try:
        paths = await _get_index()
    except Exception as exc:
        await _safe_edit(
            message,
            f"🌙 <code>Moon</code> Error\n\n<blockquote>{html.escape(str(exc))}</blockquote>",
        )
        return

    if query:
        text, _ = _render_search(paths, query, has_buttons=False)
    else:
        text, _ = _render_categories(paths, has_buttons=False)
    await _safe_edit(message, text)


@command(
    name="port",
    pattern=r"^\.\s*port(?:\s+(\S+))?$",
    usage=".port <module|github_url>",
    description="Port a Moon custom_module or GitHub .py file to Kurigram via AI.",
)
async def port_handler(client: Client, message: Message) -> None:
    target = (message.matches[0].group(1) or "").strip() if message.matches else ""
    if not target:
        await _safe_edit(
            message,
            "<b>Usage:</b> <code>.port &lt;module|github_url&gt;</code>\n"
            "<b>Examples:</b>\n"
            "<blockquote><code>.port fun/cowsay</code>\n"
            "<code>.port cowsay</code>\n"
            "<code>.port https://github.com/.../file.py</code></blockquote>\n\n"
            "Or browse interactively with <code>.moon</code>.",
        )
        return

    if _PORT_LOCK.locked():
        await _safe_edit(message, "⏳ Another port is already in progress. Please wait.")
        return

    agy_bin = _find_agy()
    if not agy_bin:
        await _safe_edit(
            message,
            "❌ Could not find the <code>agy</code> CLI binary in <code>PATH</code> or <code>~/.local/bin/agy</code>.",
        )
        return

    if target.startswith(("http://", "https://")):
        try:
            raw_url = _normalize_github_url(target)
        except ValueError as exc:
            await _safe_edit(
                message,
                f"🌙 <code>Moon</code> Invalid URL\n\n<blockquote>{html.escape(str(exc))}</blockquote>",
            )
            return
        label = raw_url.rsplit("/", 1)[-1]
    else:
        try:
            paths = await _get_index()
        except Exception as exc:
            await _safe_edit(
                message,
                f"🌙 <code>Moon</code> GitHub Error\n\n<blockquote>{html.escape(str(exc))}</blockquote>",
            )
            return

        cleaned = target.strip("/").removesuffix(".py").lower()
        exact = [p for p in paths if p.removesuffix(".py").lower() == cleaned]
        if len(exact) == 1:
            rel_path = exact[0]
        else:
            by_name = [
                p for p in paths if p.split("/", 1)[1].removesuffix(".py").lower() == cleaned
            ]
            if len(by_name) == 1:
                rel_path = by_name[0]
            elif len(by_name) > 1:
                opts = "\n".join(f"<code>.port {html.escape(p[:-3])}</code>" for p in by_name[:8])
                await _safe_edit(
                    message,
                    f"🌙 Multiple matches for <b>{html.escape(target)}</b>:\n\n<blockquote>{opts}</blockquote>",
                )
                return
            else:
                await _safe_edit(
                    message,
                    f"🌙 Module <code>{html.escape(target)}</code> not found in <code>{REPO}</code>.\n"
                    f"Try <code>.moon {html.escape(cleaned)}</code> to search.",
                )
                return

        label = rel_path[:-3]
        raw_url = RAW_BASE + rel_path

    await _safe_edit(
        message,
        f"⚙️ <code>Moon</code> Porting <b>{html.escape(label)}</b>\n\n"
        "<i>Auditing source &amp; porting to Kurigram via Antigravity CLI...</i>",
    )
    _launch_port(message, label, raw_url, agy_bin)
