import random
from dataclasses import dataclass

from pyrogram import Client
from pyrogram.types import Message

from .registry import command


@dataclass(frozen=True)
class _FunAction:
    name: str
    description: str
    targeted: tuple[str, ...]
    self_messages: tuple[str, ...]


_ACTIONS: tuple[_FunAction, ...] = (
    _FunAction(
        name="bonk",
        description="Bonk a user (by reply or name) or yourself.",
        targeted=(
            "🔨 __bonks **{target}**!__ Go to horny jail!",
            "🏏 **BONK!** **{target}** has been bonked!",
            "💥 __delivers a tactical bonk to **{target}**!__",
        ),
        self_messages=(
            "🔨 __bonks themselves on the head!__ Ow.",
            "🏏 **BONK!** Wait, why did I bonk myself?",
        ),
    ),
    _FunAction(
        name="hug",
        description="Send a warm hug to a user (by reply or name).",
        targeted=(
            "🫂 __gives **{target}** a big warm hug!__",
            "🤗 __wraps **{target}** in the coziest hug!__",
            "💛 __hugs **{target}** tightly!__",
        ),
        self_messages=(
            "🫂 __hugs themselves.__ Self-care matters!",
            "🤗 __sends out a virtual group hug!__",
        ),
    ),
    _FunAction(
        name="sleep",
        description="Go to sleep, or tuck a user in (by reply or name).",
        targeted=(
            "😴 __tucks **{target}** into bed. Sweet dreams!__",
            "🛏️ __puts **{target}** to sleep... zZz__",
            "🌙 __wishes **{target}** a good night!__",
        ),
        self_messages=(
            "😴 __curls up and falls asleep... zZz__",
            "🛏️ __goes to sleep. Do not disturb!__",
            "🌙 __powers down for the night... zZz__",
        ),
    ),
    _FunAction(
        name="slap",
        description="Slap a user (by reply or name) with a large trout.",
        targeted=(
            "🐟 __slaps **{target}** around a bit with a large trout!__",
            "👋 __slaps **{target}** with a wet noodle!__",
        ),
        self_messages=("🤦 __slaps their own forehead.__",),
    ),
    _FunAction(
        name="pat",
        description="Give headpats to a user (by reply or name).",
        targeted=(
            "🫳 __gives **{target}** gentle headpats!__",
            "✨ __pats **{target}** on the head.__ Good job!",
        ),
        self_messages=("🫳 __pats themselves on the back.__",),
    ),
    _FunAction(
        name="poke",
        description="Poke a user (by reply or name).",
        targeted=(
            "👉 __pokes **{target}**!__ Hey!",
            "👀 __sneakily pokes **{target}** and runs away!__",
        ),
        self_messages=("👉 __pokes the air.__",),
    ),
    _FunAction(
        name="boop",
        description="Boop a user's nose (by reply or name).",
        targeted=(
            "👃 __boops **{target}** right on the nose!__",
            "✨ __boops **{target}**!__ Boop!",
        ),
        self_messages=("👃 __boops their own nose!__",),
    ),
    _FunAction(
        name="yeet",
        description="Yeet a user (by reply or name) into orbit.",
        targeted=(
            "🚀 __yeets **{target}** into orbit!__",
            "💨 **YEET!** **{target}** has left the chat!",
        ),
        self_messages=("🚀 __yeets themselves out the window!__",),
    ),
    _FunAction(
        name="highfive",
        description="High-five a user (by reply or name).",
        targeted=(
            "🙌 __high-fives **{target}**!__ Nice!",
            "✋ __slaps **{target}**'s hand in an epic high-five!__",
        ),
        self_messages=("🙌 __high-fives themselves. Smooth.__",),
    ),
)


def _escape_md(text: str) -> str:
    """Escape characters that break Markdown formatting."""
    for ch in ("\\", "*", "_", "`", "["):
        text = text.replace(ch, f"\\{ch}")
    return text


def _resolve_target(message: Message) -> str | None:
    """Return the target's display name from command args or a replied message."""
    arg = (message.matches[0].group(1) or "").strip() if message.matches else ""
    if arg:
        return arg

    replied = message.reply_to_message
    if replied:
        user = replied.from_user
        if user:
            name = " ".join(p for p in [user.first_name or "", user.last_name or ""] if p).strip()
            if name:
                return name
        if replied.sender_chat and replied.sender_chat.title:
            return replied.sender_chat.title
        return "someone"

    return None


def _register_action(action: _FunAction) -> None:
    @command(
        name=action.name,
        pattern=rf"^\.\s*{action.name}(?:\s+(.+))?$",
        usage=f".{action.name} [name] | reply .{action.name}",
        description=action.description,
    )
    async def _handler(client: Client, message: Message) -> None:
        target = _resolve_target(message)
        if target:
            template = random.choice(action.targeted)
            await message.edit_text(template.format(target=_escape_md(target)))
        else:
            await message.edit_text(random.choice(action.self_messages))


for _action in _ACTIONS:
    _register_action(_action)


@command(
    name="shrug",
    pattern=r"^\.\s*shrug(?:\s+(.+))?$",
    usage=".shrug [text]",
    description="Send a shrug kaomoji, optionally with text.",
)
async def shrug_handler(client: Client, message: Message) -> None:
    extra = (message.matches[0].group(1) or "").strip() if message.matches else ""
    kaomoji = r"`¯\_(ツ)_/¯`"
    await message.edit_text(f"{_escape_md(extra)} {kaomoji}" if extra else kaomoji)
