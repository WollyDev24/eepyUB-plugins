import asyncio
import html
from collections import deque
from dataclasses import dataclass

from pyrogram import Client, enums
from pyrogram.errors import FloodWait, MessageNotModified, RPCError
from pyrogram.types import LinkPreviewOptions, Message

from .registry import command

_NO_PREVIEW = LinkPreviewOptions(is_disabled=True)
_MENTION = (
    '<a href="https://github.com/The-MoonTg-project/Moon-Userbot">Moon-Userbot</a>'
)


async def _safe_edit(
    message: Message,
    text: str,
    *,
    parse_mode: enums.ParseMode = enums.ParseMode.HTML,
    link_preview: bool = False,
) -> bool:
    """Edit the message safely, handling FloodWait and deleted-message errors."""
    lp = None if link_preview else _NO_PREVIEW
    try:
        await message.edit_text(text, parse_mode=parse_mode, link_preview_options=lp)
        return True
    except MessageNotModified:
        return True
    except FloodWait as exc:
        wait_s = int(getattr(exc, "value", 0) or 0)
        if wait_s > 30:
            return False
        await asyncio.sleep(wait_s)
        try:
            await message.edit_text(text, parse_mode=parse_mode, link_preview_options=lp)
            return True
        except RPCError:
            return False
    except RPCError:
        return False


async def _run_frames(
    message: Message,
    frames: tuple[str, ...] | list[str],
    interval: float,
    *,
    steps: int | None = None,
    initial_text: str | None = None,
    initial_delay: float = 0.0,
    parse_mode: enums.ParseMode = enums.ParseMode.HTML,
) -> None:
    """Play a sequence of animation frames by editing the outgoing message."""
    if initial_text is not None:
        if not await _safe_edit(message, initial_text, parse_mode=parse_mode):
            return
    if initial_delay > 0:
        await asyncio.sleep(initial_delay)

    total = steps if steps is not None else len(frames)
    count = len(frames)
    for idx in range(total):
        await asyncio.sleep(interval)
        if not await _safe_edit(message, frames[idx % count], parse_mode=parse_mode):
            return


async def _run_deque_animation(
    message: Message, chars: str, *, steps: int = 48, interval: float = 0.1
) -> None:
    """Rotate a deque of characters across the message for a simple emoji loop."""
    deq = deque(list(chars))
    for _ in range(steps):
        await asyncio.sleep(interval)
        if not await _safe_edit(message, "".join(deq), parse_mode=enums.ParseMode.DISABLED):
            return
        deq.rotate(1)


@dataclass(frozen=True)
class _FrameAnimSpec:
    name: str
    description: str
    frames: tuple[str, ...]
    interval: float
    steps: int | None = None
    initial_text: str | None = None
    initial_delay: float = 0.0


_FRAME_ANIMATIONS: tuple[_FrameAnimSpec, ...] = (
    _FrameAnimSpec(
        name="stupid",
        description="Play the brain-in-trash animation.",
        initial_text="stupid boy",
        interval=0.5,
        frames=(
            "<b>YOUR BRAIN</b> ➡️ 🧠\n\n🧠         (^_^)🗑",
            "<b>YOUR BRAIN</b> ➡️ 🧠\n\n🧠       (^_^)  🗑",
            "<b>YOUR BRAIN</b> ➡️ 🧠\n\n🧠     (^_^)    🗑",
            "<b>YOUR BRAIN</b> ➡️ 🧠\n\n🧠   (^_^)      🗑",
            "<b>YOUR BRAIN</b> ➡️ 🧠\n\n🧠 (^_^)        🗑",
            "<b>YOUR BRAIN</b> ➡️ 🧠\n\n🧠&lt; (^_^ &lt;)         🗑",
            "<b>YOUR BRAIN</b> ➡️ 🧠\n\n(&gt; ^_^)&gt;🧠         🗑",
            "<b>YOUR BRAIN</b> ➡️ 🧠\n\n  (&gt; ^_^)&gt;🧠       🗑",
            "<b>YOUR BRAIN</b> ➡️ 🧠\n\n    (&gt; ^_^)&gt;🧠     🗑",
            "<b>YOUR BRAIN</b> ➡️ 🧠\n\n      (&gt; ^_^)&gt;🧠   🗑",
            "<b>YOUR BRAIN</b> ➡️ 🧠\n\n        (&gt; ^_^)&gt;🧠 🗑",
            "<b>YOUR BRAIN</b> ➡️ 🧠\n\n          (&gt; ^_^)&gt;🧠🗑",
            "<b>YOUR BRAIN</b> ➡️ 🧠\n\n           (&gt; ^_^)&gt;🗑",
            "<b>YOUR BRAIN</b> ➡️ 🧠\n\n           &lt; (^_^ &lt;)🗑",
        ),
    ),
    _FrameAnimSpec(
        name="call",
        description="Play a fake call to Telegram HQ animation.",
        initial_text="Calling Pavel Durov (ceo of telegram)......",
        interval=3.0,
        frames=(
            "<b>Connecting To Telegram Headquarters...</b>",
            "<b>Call Connected.</b>",
            "<b>Telegram: Hello This is Telegram HQ. Who is this?</b>",
            "<b>Me: Yo this is Moon ,Please Connect me to my lil bro,Pavel Durov</b>",
            "<b>User Authorised.</b>",
            "<b>Calling Shivamani</b>  <code>At +916969696969</code>",
            "<b>Private Call Connected...</b>",
            "<b>Me: Hello Sir, Please Ban This Telegram Account.</b>",
            "<b>Shivamani : May I Know Who Is This?</b>",
            "<b>Me: Yo Brah, I Am Moon</b>",
            "<b>Shivamani : OMG!!! Long time no see, Wassup cat...\nI'll Make Sure That Guy Account Will Get Blocked Within 24Hrs.</b>",
            "<b>Me: Thanks, See You Later Brah.</b>",
            "<b>Shivamani : Please Don't Thank Brah, Telegram Is Our's. Just Gimme A Call When You Become Free.</b>",
            "<b>Me: Is There Any Issue/Emergency???</b>",
            "<b>Shivamani : Yes Sur, There Is A Bug In Telegram v69.6.9.\nI Am Not Able To Fix It. If Possible, Please Help Fix The Bug.</b>",
            "<b>Me: Send Me The App On My Telegram Account, I Will Fix The Bug &amp; Send You.</b>",
            "<b>Shivamani : Sure Sur \nTC Bye Bye :)</b>",
            "<b>Private Call Disconnected.</b>",
        ),
    ),
    _FrameAnimSpec(
        name="wtf",
        description="Play the 'What The F Brah' animation.",
        initial_text="wtf",
        interval=0.8,
        frames=(
            "What",
            "What The",
            "What The F",
            "What The F Brah",
            "What The F Brah\nhttps://telegra.ph//file/f3b760e4a99340d331f9b.jpg",
        ),
    ),
    _FrameAnimSpec(
        name="ding",
        description="Play the bouncing ding-dong grid animation.",
        initial_text="ding..dong..ding..dong ...",
        initial_delay=4.0,
        interval=0.3,
        steps=30,
        frames=(
            "🔴⬛⬛⬜⬜\n⬜⬜⬜⬜⬜\n⬜⬜⬜⬜⬜",
            "⬜⬜⬛⬜⬜\n⬜⬛⬜⬜⬜\n🔴⬜⬜⬜⬜",
            "⬜⬜⬛⬜⬜\n⬜⬜⬛⬜⬜\n⬜⬜🔴⬜⬜",
            "⬜⬜⬛⬜⬜\n⬜⬜⬜⬛⬜\n⬜⬜⬜⬜🔴",
            "⬜⬜⬛⬛🔴\n⬜⬜⬜⬜⬜\n⬜⬜⬜⬜⬜",
            "⬜⬜⬛⬜⬜\n⬜⬜⬜⬛⬜\n⬜⬜⬜⬜🔴",
            "⬜⬜⬛⬜⬜\n⬜⬜⬛⬜⬜\n⬜⬜🔴⬜⬜",
            "⬜⬜⬛⬜⬜\n⬜⬛⬜⬜⬜\n🔴⬜⬜⬜⬜",
            "🔴⬛⬛⬜⬜\n⬜⬜⬜⬜⬜\n⬜⬜⬜⬜⬜",
            "⬜⬜⬜⬜⬜⬜⬜⬜⬜⬜⬜\n⬜ Moon IS BEST ⬜\n⬜⬜⬜⬜⬜⬜⬜⬜⬜⬜⬜",
        ),
    ),
    _FrameAnimSpec(
        name="hypo",
        description="Play the hypnotic square grid animation.",
        initial_text="hypo....",
        interval=0.3,
        frames=(
            "⬜⬜⬜⬜⬜⬜⬜\n⬜⬜⬜⬜⬜⬜⬜\n⬜⬜⬜⬜⬜⬜⬜\n⬜⬜⬜⬜⬜⬜⬜\n⬜⬜⬜⬜⬜⬜⬜\n⬜⬜⬜⬜⬜⬜⬜\n⬜⬜⬜⬜⬜⬜⬜",
            "⬜⬜⬜⬜⬜⬜⬜\n⬜⬜⬜⬜⬜⬜⬜\n⬜⬜⬜⬜⬜⬜⬜\n⬜⬜⬜⬛⬜⬜⬜\n⬜⬜⬜⬜⬜⬜⬜\n⬜⬜⬜⬜⬜⬜⬜\n⬜⬜⬜⬜⬜⬜⬜",
            "⬜⬜⬜⬜⬜⬜⬜\n⬜⬜⬜⬜⬜⬜⬜\n⬜⬜⬛⬛⬛⬜⬜\n⬜⬜⬛⬜⬛⬜⬜\n⬜⬜⬛⬛⬛⬜⬜\n⬜⬜⬜⬜⬜⬜⬜\n⬜⬜⬜⬜⬜⬜⬜",
            "⬜⬜⬜⬜⬜⬜⬜\n⬜⬛⬛⬛⬛⬛⬜\n⬜⬛⬜⬜⬜⬛⬜\n⬜⬛⬜⬜⬜⬛⬜\n⬜⬛⬜⬜⬜⬛⬜\n⬜⬛⬛⬛⬛⬛⬜\n⬜⬜⬜⬜⬜⬜⬜",
            "⬛⬛⬛⬛⬛⬛⬛\n⬛⬜⬜⬜⬜⬜⬛\n⬛⬜⬜⬜⬜⬜⬛\n⬛⬜⬜⬜⬜⬜⬛\n⬛⬜⬜⬜⬜⬜⬛\n⬛⬜⬜⬜⬜⬜⬛\n⬛⬛⬛⬛⬛⬛⬛",
            "⬛⬜⬛⬜⬛⬜⬛⬜\n⬜⬛⬜⬛⬜⬛⬜⬛\n⬛⬜⬛⬜⬛⬜⬛⬜\n⬜⬛⬜⬛⬜⬛⬜⬛\n⬛⬜⬛⬜⬛⬜⬛⬜\n⬜⬛⬜⬛⬜⬛⬜⬛\n⬛⬜⬛⬜⬛⬜⬛⬜\n⬜⬛⬜⬛⬜⬛⬜⬛",
            "⬜⬛⬜⬛⬜⬛⬜⬛\n⬛⬜⬛⬜⬛⬜⬛⬜\n⬜⬛⬜⬛⬜⬛⬜⬛\n⬛⬜⬛⬜⬛⬜⬛⬜\n⬜⬛⬜⬛⬜⬛⬜⬛\n⬛⬜⬛⬜⬛⬜⬛⬜\n⬜⬛⬜⬛⬜⬛⬜⬛\n⬛⬜⬛⬜⬛⬜⬛⬜",
            "⬜⬜⬜⬜⬜⬜⬜\n⬜⬛⬛⬛⬛⬛⬜\n⬜⬛⬜⬜⬜⬛⬜\n⬜⬛⬜⬛⬜⬛⬜\n⬜⬛⬜⬜⬜⬛⬜\n⬜⬛⬛⬛⬛⬛⬜\n⬜⬜⬜⬜⬜⬜⬜",
            "⬛⬛⬛⬛⬛⬛⬛\n⬛⬜⬜⬜⬜⬜⬛\n⬛⬜⬛⬛⬛⬜⬛\n⬛⬜⬛⬜⬛⬜⬛\n⬛⬜⬛⬛⬛⬜⬛\n⬛⬜⬜⬜⬜⬜⬛\n⬛⬛⬛⬛⬛⬛⬛",
            "⬜⬜⬜⬜⬜⬜⬜\n⬜⬛⬛⬛⬛⬛⬜\n⬜⬛⬜⬜⬜⬛⬜\n⬜⬛⬜⬛⬜⬛⬜\n⬜⬛⬜⬜⬜⬛⬜\n⬜⬛⬛⬛⬛⬛⬜\n⬜⬜⬜⬜⬜⬜⬜",
            "⬛⬛⬛⬛⬛⬛⬛\n⬛⬜⬜⬜⬜⬜⬛\n⬛⬜⬛⬛⬛⬜⬛\n⬛⬜⬛⬜⬛⬜⬛\n⬛⬜⬛⬛⬛⬜⬛\n⬛⬜⬜⬜⬜⬜⬛\n⬛⬛⬛⬛⬛⬛⬛",
            "⬜⬜⬜⬜⬜⬜⬜\n⬜⬛⬛⬛⬛⬛⬜\n⬜⬛⬜⬜⬜⬛⬜\n⬜⬛⬜⬛⬜⬛⬜\n⬜⬛⬜⬜⬜⬛⬜\n⬜⬛⬛⬛⬛⬛⬜\n⬜⬜⬜⬜⬜⬜⬜",
            "⬛⬛⬛⬛⬛\n⬛⬜⬜⬜⬛\n⬛⬜⬛⬜⬛\n⬛⬜⬜⬜⬛\n⬛⬛⬛⬛⬛",
            "⬜⬜⬜\n⬜⬛⬜\n⬜⬜⬜",
            "[👉🔴👈])",
        ),
    ),
    _FrameAnimSpec(
        name="kill",
        description="Play the target-killed shooting animation.",
        initial_text="You're goonnaa diieeeee!",
        initial_delay=3.0,
        interval=0.3,
        frames=(
            "Ｆｉｉｉｉｉｒｅ",
            "(　･ิω･ิ)︻デ═一--&gt;",
            "----&gt;____________",
            "------&gt;__________",
            "--------&gt;_________",
            "----------&gt;_______",
            "------------&gt;_____",
            "--------------&gt;____",
            "------------------&gt;",
            "------&gt;;(^。^)ノ",
            "(￣ー￣) DED",
            "<b>Target killed successfully (°̥̥̥̥̥̥̥̥•̀.̫•́°̥̥̥̥̥̥̥)</b>",
        ),
    ),
    _FrameAnimSpec(
        name="smoon",
        description="Play a 5x5 moon phase grid animation.",
        initial_text="smoon...",
        initial_delay=3.0,
        interval=0.2,
        steps=40,
        frames=(
            "🌗🌗🌗🌗🌗\n🌓🌓🌓🌓🌓\n🌗🌗🌗🌗🌗\n🌓🌓🌓🌓🌓\n🌗🌗🌗🌗🌗",
            "🌘🌘🌘🌘🌘\n🌔🌔🌔🌔🌔\n🌘🌘🌘🌘🌘\n🌔🌔🌔🌔🌔\n🌘🌘🌘🌘🌘",
            "🌑🌑🌑🌑🌑\n🌕🌕🌕🌕🌕\n🌑🌑🌑🌑🌑\n🌕🌕🌕🌕🌕\n🌑🌑🌑🌑🌑",
            "🌒🌒🌒🌒🌒\n🌖🌖🌖🌖🌖\n🌒🌒🌒🌒🌒\n🌖🌖🌖🌖🌖\n🌒🌒🌒🌒🌒",
            "🌓🌓🌓🌓🌓\n🌗🌗🌗🌗🌗\n🌓🌓🌓🌓🌓\n🌗🌗🌗🌗🌗\n🌓🌓🌓🌓🌓",
            "🌔🌔🌔🌔🌔\n🌘🌘🌘🌘🌘\n🌔🌔🌔🌔🌔\n🌘🌘🌘🌘🌘\n🌔🌔🌔🌔🌔",
            "🌕🌕🌕🌕🌕\n🌑🌑🌑🌑🌑\n🌕🌕🌕🌕🌕\n🌑🌑🌑🌑🌑\n🌕🌕🌕🌕🌕",
            "🌖🌖🌖🌖🌖\n🌒🌒🌒🌒🌒\n🌖🌖🌖🌖🌖\n🌒🌒🌒🌒🌒\n🌖🌖🌖🌖🌖",
        ),
    ),
    _FrameAnimSpec(
        name="deploy",
        description="Play a fake Heroku deploy animation.",
        initial_text="<code>Deploying...</code>",
        initial_delay=3.0,
        interval=3.0,
        frames=(
            "<b>Heroku Connecting To Latest Github Build</b>",
            f"<b>Build started by user</b> {_MENTION}",
            f"<b>Deploy</b> <code>535a74f0</code> <b>by user</b> {_MENTION}",
            "<b>Restarting Heroku Server...</b>",
            "<b>State changed from up to starting</b>",
            "<b>Stopping all processes with SIGTERM</b>",
            "<b>Process exited with</b> <code>status 143</code>",
            "<b>Starting process with command</b> <code>python3 -m userbot</code>",
            "<b>State changed from starting to up</b>",
            "<u>INFO:Userbot:Logged in as 557667062</u>",
            "<u>INFO:Userbot:Successfully loaded all plugins</u>",
            "<b>Build Succeeded</b>",
        ),
    ),
    _FrameAnimSpec(
        name="tmoon",
        description="Play a spinning moon phase animation.",
        initial_text="tmoon...",
        initial_delay=3.0,
        interval=0.2,
        steps=64,
        frames=("🌗", "🌘", "🌑", "🌒", "🌓", "🌔", "🌕", "🌖"),
    ),
)


def _register_frame_anim(spec: _FrameAnimSpec) -> None:
    @command(
        name=spec.name,
        pattern=rf"^\.\s*{spec.name}$",
        usage=f".{spec.name}",
        description=spec.description,
    )
    async def _handler(client: Client, message: Message, _spec: _FrameAnimSpec = spec) -> None:
        await _run_frames(
            message,
            _spec.frames,
            _spec.interval,
            steps=_spec.steps,
            initial_text=_spec.initial_text,
            initial_delay=_spec.initial_delay,
        )


for _spec in _FRAME_ANIMATIONS:
    _register_frame_anim(_spec)


@command(
    name="bombs",
    pattern=r"^\.\s*bombs$",
    usage=".bombs",
    description="Play a falling bombs explosion animation.",
)
async def bombs_handler(client: Client, message: Message) -> None:
    timeline: tuple[tuple[str, float], ...] = (
        ("▪️▪️▪️▪️ \n▪️▪️▪️▪️ \n▪️▪️▪️▪️ \n▪️▪️▪️▪️ \n▪️▪️▪️▪️ \n", 0.5),
        ("💣💣💣💣 \n▪️▪️▪️▪️ \n▪️▪️▪️▪️ \n▪️▪️▪️▪️ \n▪️▪️▪️▪️ \n", 0.5),
        ("▪️▪️▪️▪️ \n💣💣💣💣 \n▪️▪️▪️▪️ \n▪️▪️▪️▪️ \n▪️▪️▪️▪️ \n", 0.5),
        ("▪️▪️▪️▪️ \n▪️▪️▪️▪️ \n💣💣💣💣 \n▪️▪️▪️▪️ \n▪️▪️▪️▪️ \n", 0.5),
        ("▪️▪️▪️▪️ \n▪️▪️▪️▪️ \n▪️▪️▪️▪️ \n💣💣💣💣 \n▪️▪️▪️▪️ \n", 0.5),
        ("▪️▪️▪️▪️ \n▪️▪️▪️▪️ \n▪️▪️▪️▪️ \n▪️▪️▪️▪️ \n💣💣💣💣 \n", 1.0),
        ("▪️▪️▪️▪️ \n▪️▪️▪️▪️ \n▪️▪️▪️▪️ \n▪️▪️▪️▪️ \n💥💥💥💥 \n", 0.5),
        ("▪️▪️▪️▪️ \n▪️▪️▪️▪️ \n▪️▪️▪️▪️ \n💥💥💥💥 \n💥💥💥💥 \n", 0.5),
        ("▪️▪️▪️▪️ \n▪️▪️▪️▪️ \n▪️▪️▪️▪️ \n▪️▪️▪️▪️ \n😵😵😵😵 \n", 0.5),
        ("<b>RIP PLOXXX......</b>", 0.0),
    )
    for frame, delay in timeline:
        if not await _safe_edit(message, frame):
            return
        if delay > 0:
            await asyncio.sleep(delay)


@command(
    name="gangster",
    pattern=r"^\.\s*gangster$",
    usage=".gangster",
    description="Play the 'Everybody is Gangster until I arrive' animation.",
)
async def gangster_handler(client: Client, message: Message) -> None:
    timeline: tuple[tuple[str, float], ...] = (
        ("EVERyBOdy", 0.3),
        ("iZ", 0.2),
        ("GangSTur", 0.5),
        ("UNtIL ", 0.2),
        ("I", 0.3),
        ("ArRivE", 0.3),
        ("🔥🔥🔥", 0.3),
        ("EVERyBOdy iZ GangSTur UNtIL I ArRivE 🔥🔥🔥", 0.0),
    )
    for frame, delay in timeline:
        if not await _safe_edit(message, frame, parse_mode=enums.ParseMode.DISABLED):
            return
        if delay > 0:
            await asyncio.sleep(delay)


@command(
    name="charge",
    pattern=r"^\.\s*charge(?:\s+([\s\S]+))?$",
    usage=".charge [text]",
    description="Play a fake Tesla wireless charging animation.",
)
async def charge_handler(client: Client, message: Message) -> None:
    prefix_text = (message.matches[0].group(1) or "").strip() if message.matches else ""
    header = f"{html.escape(prefix_text)}\n\n" if prefix_text else ""
    base = (
        f"{header}<b>Tesla Wireless Charging (beta) Started...\n"
        "Device Detected: Apple iPad 13\nBattery Percentage:</b> "
    )
    for pct in range(10, 101, 10):
        if not await _safe_edit(message, f"{base}{pct}%"):
            return
        await asyncio.sleep(1.0)
    await _safe_edit(
        message,
        f"{header}<b>Tesla Wireless Charging (beta) Completed...\n"
        "Device Detected: Apple iPad 13 (Space Grey Variant)\n"
        'Battery Percentage:</b> <a href="https://telegra.ph/file/a45aa7450c8eefed599d9.mp4">100%</a>',
    )


_DEQUE_ANIMATIONS: tuple[tuple[str, str, str], ...] = (
    ("earth", "🌏🌍🌎🌎🌍🌏🌍🌎", "Play a rotating Earth emoji animation."),
    ("think", "🤔🧐🤔🧐🤔🧐", "Play a rotating thinking emoji animation."),
    ("lmao", "😂🤣😂🤣😂🤣", "Play a rotating laughing emoji animation."),
    ("clock", "🕙🕘🕗🕖🕕🕔🕓🕒🕑🕐🕛", "Play a rotating clock emoji animation."),
    ("heart", "❤️🧡💛💚💙💜🖤", "Play a rotating rainbow hearts animation."),
    ("gym", "🏃‍🏋‍🤸‍🏃‍🏋‍🤸‍🏃‍🏋‍🤸‍", "Play a rotating gym emoji animation."),
    ("moonanim", "🌗🌘🌑🌒🌓🌔🌕🌖‍", "Play a rotating moon phase emoji animation."),
    ("stars", "🦋✨🦋✨🦋✨🦋✨‍", "Play a rotating butterfly and stars animation."),
    ("boxs", "🟥🟧🟨🟩🟦🟪🟫⬛⬜", "Play a rotating colored squares animation."),
    ("rain", "🌬☁️🌩🌨🌧🌦🌥⛅🌤", "Play a rotating weather emoji animation."),
    ("bird", "𓅰𓅬𓅭𓅮𓅯", "Play a rotating bird hieroglyph animation."),
    ("fish", "𓆝𓆟𓆞𓆝𓆟", "Play a rotating fish hieroglyph animation."),
    ("goat", "𓃖𓃗𓃘𓃙𓃚𓃛𓃜", "Play a rotating goat hieroglyph animation."),
)


def _register_deque_anim(name: str, chars: str, description: str) -> None:
    @command(
        name=name,
        pattern=rf"^\.\s*{name}$",
        usage=f".{name}",
        description=description,
    )
    async def _handler(client: Client, message: Message, _chars: str = chars) -> None:
        await _run_deque_animation(message, _chars)


for _name, _chars, _desc in _DEQUE_ANIMATIONS:
    _register_deque_anim(_name, _chars, _desc)
