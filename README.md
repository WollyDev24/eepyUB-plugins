# 💫 eepyUB-plugins

Optional plugins for **[eepyUB](https://github.com/WollyDev24/eepyUB)**. Browse them with one-click copy buttons on the **[Plugins Directory](https://wolly.is-a.dev/eepyub/plugins)**.

## Install (No Restart Needed)

Send `.load <name>` right in Telegram — eepyUB automatically downloads the plugin from this repo, syntax-checks it, and hot-loads it live:

```text
.load afk
.load fun
.load listenbrainz
.load moon
```

To manage loaded plugins:
- **`.reload <name>`** — Hot-reload a plugin from disk
- **`.unload <name>`** — Hot-unload a plugin live
- **`.plugins`** — Interactive inline manager (enable, disable, delete, restart)

### Manual Installation

Alternatively, copy any `.py` file into `eepyUB/plugins/` and run `.load <name>` (or restart the bot):

```bash
cp moon.py ~/UserBotTG/plugins/
```

## Plugins

| File | Commands | Requirements | Description |
| --- | --- | --- | --- |
| `afk.py` | `.afk [reason]` | None | Persistent AFK auto-reply mode (disables automatically on your next message) |
| `ai.py` | `.ai <question>` | `agy` CLI | Ask Antigravity AI a question in HTML card style (auto-cleans its conversation) |
| `animations.py` | `.bombs`, `.gangster`, `.charge`, emoji loops | None | Fun frame-based and rotating emoji animations |
| `fun.py` | `.bonk`, `.hug`, `.sleep`, `.slap`, `.pat`, `.poke`, `.boop`, `.yeet`, `.highfive`, `.shrug` | None | Social/fun action commands (supports replies & names) |
| `listenbrainz.py` | `.lbset <user>`, `.np [user]`, `.lbrecent [user] [n]` | `pillow` (included in eepyUB) | ListenBrainz now playing card with 430×430 cover art, `#genre` tags & play count |
| `moon.py` | `.moon [query]`, `.port <module\|url>` | `agy` CLI | Browse & safely port modules from `The-MoonTg-project/custom_modules` to Kurigram |
| `plugin.py` | `.plugin <description>` | `agy` CLI | Generate, validate, and deploy new plugins directly from Telegram (supports reference images) |
| `quote_image.py` | `.q [text]` (reply), `.quotes [search]` | `pillow` (included in eepyUB) | Render & save dark split-panel quote cards with an interactive button gallery |

> **Note:** Plugins using `agy` (`ai.py`, `moon.py`, `plugin.py`) require the Antigravity CLI installed and authenticated on the host running `eepyUB`.

## License

Licensed under the [MIT License](LICENSE).
