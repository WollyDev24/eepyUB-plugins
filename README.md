# 💫 eepyUB-plugins

Optional plugins for **[eepyUB](https://github.com/WollyDev24/eepyUB)**.

## Plugins

| File | Commands | Requirements | Description |
| --- | --- | --- | --- |
| `afk.py` | `.afk [reason]` | None | Persistent AFK auto-reply mode (disables on your next message) |
| `ai.py` | `.ai <question>` | `agy` CLI | Ask Antigravity AI a question (auto-cleans its own conversation) |
| `animations.py` | `.bombs`, `.gangster`, `.charge`, emoji loops | None | Fun frame-based and rotating emoji animations |
| `fun.py` | `.bonk`, `.hug`, `.sleep`, `.slap`, `.pat`, `.poke`, `.boop`, `.yeet`, `.highfive`, `.shrug` | None | Social/fun action commands (supports replies & names) |
| `listenbrainz.py` | `.lbset <user>`, `.np [user]`, `.lbrecent [user] [n]` | `pillow` (included in eepyUB) | ListenBrainz now playing card with album cover, tags & play count |
| `moon.py` | `.moon [query]`, `.port <module\|url>` | `agy` CLI | Browse & safely port modules from `The-MoonTg-project/custom_modules` to Kurigram |
| `plugin.py` | `.plugin <description>` | `agy` CLI | Generate, validate, and deploy new plugins directly from Telegram |

## Installation

Copy any `.py` file from this repo into your `eepyUB/plugins/` directory and restart the bot:

```bash
cp moon.py ~/UserBotTG/plugins/
~/UserBotTG/manage.sh restart
```

> **Note:** Plugins using `agy` (`ai.py`, `moon.py`, `plugin.py`) require the Antigravity CLI installed and authenticated on the host running `eepyUB`.
