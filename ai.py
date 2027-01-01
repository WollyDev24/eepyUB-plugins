import asyncio
import html
import json
import logging
import os
import shutil
import tempfile
from pathlib import Path

from pyrogram import Client, enums
from pyrogram.types import LinkPreviewOptions, Message

from .registry import command

logger = logging.getLogger("userbot.ai")

AI_TIMEOUT_SECONDS = 135
MAX_PROMPT_LEN = 500
MAX_ANSWER_LEN = 3000

_NO_PREVIEW = LinkPreviewOptions(is_disabled=True)
_ACTIVE_TASKS: set[asyncio.Task] = set()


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
    extra_paths = [str(Path.home() / ".local" / "bin")]
    current_path = env.get("PATH", "")
    parts = [p for p in extra_paths + current_path.split(os.pathsep) if p]
    env["PATH"] = os.pathsep.join(dict.fromkeys(parts))
    if not env.get("DISPLAY") and not env.get("WAYLAND_DISPLAY"):
        env.setdefault("SSH_CONNECTION", "1")
    return env


def _trim(text: str, limit: int) -> str:
    cleaned = text.strip()
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 3].rstrip() + "..."


def _build_prompt(question: str, reply_text: str) -> str:
    parts = [
        "Answer the following question concisely in plain text (no Markdown formatting, "
        "no HTML tags, keep under 2800 characters). Do not modify any files or run commands."
    ]
    if reply_text:
        parts.append(f"\nContext (replied-to message):\n{reply_text}")
    if question:
        parts.append(f"\nQuestion:\n{question}")
    else:
        parts.append("\nPlease respond to or summarize the message above.")
    return "\n".join(parts)


def _format_card(
    prompt_display: str,
    body_label: str = "",
    body_text: str = "",
    status_line: str = "",
) -> str:
    safe_prompt = html.escape(_trim(prompt_display, MAX_PROMPT_LEN))
    parts = [
        "🤖 <code>Antigravity</code> AI",
        "",
        f"<b>Prompt:</b>\n<blockquote>{safe_prompt}</blockquote>",
    ]
    if body_label and body_text:
        safe_body = html.escape(_trim(body_text, MAX_ANSWER_LEN))
        parts.extend(["", f"<b>{html.escape(body_label)}:</b>\n<blockquote>{safe_body}</blockquote>"])
    elif status_line:
        parts.extend(["", f"<i>{html.escape(status_line)}</i>"])
    return "\n".join(parts)


async def _safe_edit(
    message: Message,
    text: str,
    parse_mode: enums.ParseMode | None = enums.ParseMode.HTML,
) -> None:
    try:
        await message.edit_text(
            text, parse_mode=parse_mode, link_preview_options=_NO_PREVIEW
        )
    except Exception:
        try:
            await message.edit_text(
                text, parse_mode=enums.ParseMode.DISABLED, link_preview_options=_NO_PREVIEW
            )
        except Exception as exc:
            logger.warning("Failed to edit .ai message: %s", exc)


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
        _, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=15)
        if proc.returncode != 0:
            logger.warning(
                "Failed to clean conversation %s (exit %s): %s",
                conversation_id,
                proc.returncode,
                stderr_b.decode(errors="replace").strip(),
            )
    except Exception as exc:
        logger.warning("Error cleaning conversation %s: %s", conversation_id, exc)


async def _run_ai(
    message: Message,
    question: str,
    reply_text: str,
    prompt_display: str,
    agy_bin: str,
) -> None:
    env = _build_env()
    prompt = _build_prompt(question, reply_text)

    try:
        proc = await asyncio.create_subprocess_exec(
            agy_bin,
            "-p",
            prompt,
            "--output-format",
            "json",
            "--disable-slash-commands",
            "--print-timeout",
            "2m",
            cwd=tempfile.gettempdir(),
            env=env,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout_b, stderr_b = await asyncio.wait_for(
                proc.communicate(), timeout=AI_TIMEOUT_SECONDS
            )
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            await _safe_edit(
                message,
                _format_card(
                    prompt_display,
                    body_label="Error",
                    body_text=f"AI request timed out after {AI_TIMEOUT_SECONDS}s.",
                ),
            )
            return

        stdout = stdout_b.decode(errors="replace").strip()
        stderr = stderr_b.decode(errors="replace").strip()

        conversation_id = ""
        answer = stdout
        if stdout:
            try:
                data = json.loads(stdout)
                if isinstance(data, dict):
                    conversation_id = str(data.get("conversation_id") or "").strip()
                    if "response" in data:
                        answer = str(data.get("response") or "").strip()
            except ValueError:
                pass

        try:
            if proc.returncode != 0:
                detail = _trim(stderr or answer or f"Exit code {proc.returncode}", 1500)
                await _safe_edit(
                    message,
                    _format_card(
                        prompt_display,
                        body_label="Error",
                        body_text=f"(exit {proc.returncode})\n{detail}",
                    ),
                )
                return

            await _safe_edit(
                message,
                _format_card(
                    prompt_display,
                    body_label="Answer",
                    body_text=answer or "(no response)",
                ),
            )
        finally:
            if conversation_id:
                await _cleanup_conversation(agy_bin, conversation_id, env)
    except Exception as exc:
        logger.exception("Unexpected error in .ai command")
        await _safe_edit(
            message,
            _format_card(
                prompt_display,
                body_label="Error",
                body_text=_trim(str(exc), 500),
            ),
        )


@command(
    name="ai",
    pattern=r"^\.\s*ai(?:\s+([\s\S]+))?$",
    usage=".ai <question>",
    description="Ask Antigravity AI a question (supports replying to a message).",
)
async def ai_handler(client: Client, message: Message) -> None:
    question = (message.matches[0].group(1) or "").strip() if message.matches else ""
    reply_text = ""
    if message.reply_to_message:
        reply_text = (
            message.reply_to_message.text or message.reply_to_message.caption or ""
        ).strip()

    if not question and not reply_text:
        await message.edit_text(
            "**Usage:** `.ai <question>`\n"
            "**Example:** `.ai why is the sky blue?`\n"
            "You can also reply to a message with `.ai` or `.ai <follow-up>`."
        )
        return

    agy_bin = _find_agy()
    if not agy_bin:
        await message.edit_text(
            "❌ Could not find the `agy` CLI binary in `PATH` or `~/.local/bin/agy`."
        )
        return

    prompt_display = question if question else "(replied message)"
    await _safe_edit(message, _format_card(prompt_display, status_line="Thinking..."))

    task = asyncio.create_task(_run_ai(message, question, reply_text, prompt_display, agy_bin))
    _ACTIVE_TASKS.add(task)
    task.add_done_callback(_ACTIVE_TASKS.discard)
