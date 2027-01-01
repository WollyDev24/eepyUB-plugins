import asyncio
import json
import logging
import os
import shutil
import tempfile
from pathlib import Path

from pyrogram import Client
from pyrogram.types import Message

from .registry import command

logger = logging.getLogger("userbot.plugin_builder")

BASE_DIR = Path(__file__).resolve().parent.parent
PLUGINS_DIR = Path(__file__).resolve().parent
SERVICE_NAME = "tg-userbot.service"
BUILD_TIMEOUT_SECONDS = 330

_BUILD_LOCK = asyncio.Lock()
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


def _has_image(msg: Message | None) -> bool:
    if msg is None:
        return False
    if msg.photo is not None:
        return True
    if msg.document is not None:
        mime = (msg.document.mime_type or "").lower()
        return mime.startswith("image/")
    return False


def _image_ext(msg: Message) -> str:
    if msg.photo is not None:
        return ".jpg"
    if msg.document is not None:
        file_name = (msg.document.file_name or "").lower()
        suffix = Path(file_name).suffix
        if suffix in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"):
            return suffix
        mime = (msg.document.mime_type or "").lower()
        if "png" in mime:
            return ".png"
        if "webp" in mime:
            return ".webp"
        if "gif" in mime:
            return ".gif"
    return ".jpg"


def _build_prompt(request: str, ref_image: Path | None = None) -> str:
    ref_block = ""
    if ref_image is not None:
        ref_block = (
            f"Reference image attached at: {ref_image}\n"
            "Inspect this image first using your file-reading tool and follow its visual "
            "layout/details for the user's request.\n\n"
        )
    return (
        "Read AGENT.md, plugins/registry.py, and plugins/inline.py first to follow repository conventions.\n\n"
        f"{ref_block}"
        f"User request: {request}\n\n"
        "Instructions:\n"
        "- This bot uses Kurigram (Pyrogram 2.x fork), NOT Telethon.\n"
        "- Create a new plugin in plugins/<snake_case_name>.py implementing the request "
        "(or update an existing plugin only if explicitly requested).\n"
        "- Register command(s) using @command(name=..., pattern=..., usage=..., description=...) "
        "from .registry with signature `async def handler(client: Client, message: Message)`.\n"
        "- Prefer Python stdlib or already-installed packages. If a third-party package is "
        "genuinely needed, add it to requirements.txt and install it with .venv/bin/pip.\n"
        "- Do NOT edit .env, *.session*, bot.py, plugins/registry.py, plugins/inline.py, or plugins/plugin.py.\n"
        "- Do NOT restart tg-userbot.service.\n"
        "- Verify syntax with .venv/bin/python -m py_compile on the modified/created plugin file.\n"
        "- Finish with a concise 1-3 line summary of the added/updated command(s) and usage."
    )


def _trim_output(text: str, limit: int = 1500) -> str:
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


async def _safe_edit(message: Message, text: str) -> None:
    try:
        if message.media:
            await message.edit_caption(_trim_output(text, 980))
        else:
            await message.edit_text(text)
    except Exception as exc:
        logger.warning("Failed to edit status message: %s", exc)


async def _run_plugin_build(
    message: Message,
    request: str,
    agy_bin: str,
    ref_image: Path | None = None,
    temp_dir: Path | None = None,
) -> None:
    async with _BUILD_LOCK:
        before_files = set(PLUGINS_DIR.glob("*.py"))
        env = _build_env()
        prompt = _build_prompt(request, ref_image=ref_image)
        conversation_id = ""

        cmd = [
            agy_bin,
            "-p",
            prompt,
            "--output-format",
            "json",
            "--dangerously-skip-permissions",
            "--disable-slash-commands",
            "--print-timeout",
            "5m",
        ]
        if temp_dir is not None:
            cmd.extend(["--add-dir", str(temp_dir)])

        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                cwd=str(BASE_DIR),
                env=env,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            try:
                stdout_b, stderr_b = await asyncio.wait_for(
                    proc.communicate(), timeout=BUILD_TIMEOUT_SECONDS
                )
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()
                after_files = set(PLUGINS_DIR.glob("*.py"))
                quarantined = _quarantine_files(after_files - before_files)
                extra = f"\nQuarantined: `{', '.join(quarantined)}`" if quarantined else ""
                await _safe_edit(
                    message,
                    f"❌ **Plugin build timed out** after {BUILD_TIMEOUT_SECONDS}s.{extra}",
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
                detail = _trim_output(stderr or summary or f"Exit code {proc.returncode}")
                extra = f"\n**Quarantined:** `{', '.join(quarantined)}`" if quarantined else ""
                await _safe_edit(
                    message,
                    f"❌ **Plugin build failed** (exit `{proc.returncode}`).{extra}\n\n```\n{detail}\n```",
                )
                return

            ok, val_output = await _validate_plugins(env)
            if not ok:
                quarantined = _quarantine_files(new_files)
                detail = _trim_output(val_output)
                extra = f"\n**Quarantined:** `{', '.join(quarantined)}`" if quarantined else ""
                await _safe_edit(
                    message,
                    f"❌ **Plugin validation failed** (rolled back).{extra}\n\n```\n{detail}\n```",
                )
                return

            new_names = sorted(p.name for p in new_files)
            lines = ["✅ **Plugin ready!**"]
            if new_names:
                lines.append(f"**Added:** `{', '.join(new_names)}`")
            lines.append("")
            lines.append(_trim_output(summary or "Done."))

            under_systemd = bool(os.getenv("INVOCATION_ID"))
            if under_systemd:
                lines.append("")
                lines.append(f"🔄 Restarting `{SERVICE_NAME}`...")
            else:
                lines.append("")
                lines.append("ℹ️ Restart the bot manually to load the new command.")

            await _safe_edit(message, "\n".join(lines))

            if under_systemd:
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
            logger.exception("Unexpected error during .plugin build")
            after_files = set(PLUGINS_DIR.glob("*.py"))
            _quarantine_files(after_files - before_files)
            await _safe_edit(
                message,
                f"❌ **Plugin build error:** `{_trim_output(str(exc), 500)}`",
            )
        finally:
            if conversation_id:
                await _cleanup_conversation(agy_bin, conversation_id, env)
            if temp_dir is not None:
                shutil.rmtree(temp_dir, ignore_errors=True)


@command(
    name="plugin",
    pattern=r"^\.\s*plugin(?:\s+([\s\S]+))?$",
    usage=".plugin <description>",
    description="Generate, verify, and deploy a plugin with Antigravity CLI (supports reference images).",
)
async def plugin_handler(client: Client, message: Message) -> None:
    request = (message.matches[0].group(1) or "").strip() if message.matches else ""
    if not request:
        await _safe_edit(
            message,
            "**Usage:** `.plugin <description>`\n"
            "**Example:** `.plugin look up current weather for a city`\n"
            "You can also attach or reply to a reference image!",
        )
        return

    if _BUILD_LOCK.locked():
        await _safe_edit(
            message,
            "⏳ A plugin build is already in progress. Please wait for it to finish.",
        )
        return

    agy_bin = _find_agy()
    if not agy_bin:
        await _safe_edit(
            message,
            "❌ Could not find the `agy` CLI binary in `PATH` or `~/.local/bin/agy`.",
        )
        return

    media_msg = None
    if _has_image(message):
        media_msg = message
    elif _has_image(message.reply_to_message):
        media_msg = message.reply_to_message

    ref_image: Path | None = None
    temp_dir: Path | None = None
    if media_msg is not None:
        temp_dir = Path(tempfile.mkdtemp(prefix="eepy_plugin_ref_"))
        ext = _image_ext(media_msg)
        target = temp_dir / f"reference{ext}"
        try:
            downloaded = await client.download_media(media_msg, file_name=str(target))
            if downloaded:
                ref_image = Path(downloaded)
            else:
                shutil.rmtree(temp_dir, ignore_errors=True)
                temp_dir = None
        except Exception as exc:
            logger.warning("Failed to download reference image: %s", exc)
            shutil.rmtree(temp_dir, ignore_errors=True)
            temp_dir = None

    status_lines = [
        "⚙️ **Building plugin...**",
        f"> {request}",
    ]
    if ref_image is not None:
        status_lines.append("📎 Reference image attached")
    status_lines.extend(["", "Running Antigravity CLI in the background..."])
    await _safe_edit(message, "\n".join(status_lines))

    task = asyncio.create_task(
        _run_plugin_build(message, request, agy_bin, ref_image=ref_image, temp_dir=temp_dir)
    )
    _ACTIVE_TASKS.add(task)
    task.add_done_callback(_ACTIVE_TASKS.discard)
