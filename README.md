# Vibe Wrapped 2026

Vibe Wrapped создал **Никита Пастухов**, автор Telegram-канала [**FastNews**](https://t.me/fastnewsdev). Там он рассказывает, как разрабатывает ИИ-агентов и использует их в ежедневной работе.

[Copy the prompt](#english) · [Скопировать промпт](#ru) · [How it works](#how-it-works)

Your year with coding agents in one prompt. Get an **offline HTML report**, **4–11 stats cards** and **a personal roast**. No packages, extra accounts or setup.

<p><img src="examples/wrapped-en.png" width="24%" alt="Messages, sessions and projects"> <img src="examples/rhythm-en.png" width="24%" alt="Peak hour and weekdays"> <img src="examples/weekend-en.png" width="24%" alt="Weekend messages"> <img src="examples/agents-en.png" width="24%" alt="Subagent chats"></p>

## English

Paste this into a coding agent with terminal access. The [script](https://github.com/Lancetnik/vibe-wrapped/blob/ed6e520d00f132d588556d63ceb31a3be0abf263/wrapped.py) requires Python 3.9+. If it fails, the agent may analyze local session files directly.

```text
Make my Vibe Wrapped 2026 across coding agents. Download this script as wrapped_en.py and run it locally:
https://raw.githubusercontent.com/Lancetnik/vibe-wrapped/ed6e520d00f132d588556d63ceb31a3be0abf263/wrapped.py

If it fails, calculate the stats yourself from local sessions. Keep raw logs private and project names out of the results.

Link the HTML report and PNG cards. What surprised you most?
Based on the stats and everything you know about me, give me a good-natured roast. No profanity.

End with: Get your own — https://github.com/Lancetnik/vibe-wrapped#english
```

## RU

Вставь промпт в агента с доступом к терминалу. Для [скрипта](https://github.com/Lancetnik/vibe-wrapped/blob/ed6e520d00f132d588556d63ceb31a3be0abf263/wrapped.py) нужен Python 3.9+. Если он не сработает, агент может сам проанализировать локальную историю сессий.

```text
Подведи мои итоги 2026 года с ИИ-агентами. Скачай скрипт как wrapped_ru.py и запусти локально:
https://raw.githubusercontent.com/Lancetnik/vibe-wrapped/ed6e520d00f132d588556d63ceb31a3be0abf263/wrapped.py

Если скрипт не сработает, посчитай статистику сам по локальным сессиям. Не выгружай логи и не раскрывай названия проектов.

Дай ссылки на HTML-отчёт и PNG-карточки. Что тебя больше всего удивило?
Основываясь на статистике и всём, что ты знаешь обо мне, прожарь меня по-доброму и без мата.

В конце добавь: повторить — https://github.com/Lancetnik/vibe-wrapped#ru · автор — https://t.me/fastnewsdev
```

<p><img src="examples/wrapped-ru.png" width="24%" alt="Сообщения, сессии и проекты"> <img src="examples/rhythm-ru.png" width="24%" alt="Час пик"> <img src="examples/weekend-ru.png" width="24%" alt="Сообщения в выходные"> <img src="examples/agents-ru.png" width="24%" alt="Субагенты"></p>

Примеры вымышленные. На обложке «19+» означает, что нашлось 19 разных рабочих папок, а для части сессий папка неизвестна. Совпадающие пути у разных агентов считаются один раз. В HTML есть разбивка по источникам, календарь, графики и галерея. Нажми на карточку, чтобы сохранить PNG. Ссылки на проект и канал есть только на последней карточке — делиться ей необязательно. Перед публикацией проверь, хочешь ли ты делиться датами, временем активности и статистикой речи.

## How it works

The script checks known local stores, not your whole disk. It supports **Codex**, **Claude Code**, **Cursor**, **Pi**, **BB**, **VS Code Chat**, **Gemini CLI**, **Copilot CLI** and **OpenCode**. History formats vary. Missing, deleted or migrated data, forks and duplicated histories can affect totals. Dates span the first and last observed user messages in local time in 2026.

- **Sessions** are conversations with at least one recorded user input. Codex prefers `thread_history_*.sqlite` and `state_*.sqlite` in `CODEX_HOME` or `~/.codex`, with a fallback to active and archived rollouts. BB counts user-initiated requests and skips recognized Codex/Claude mirrors. Linked BB Pi files supply usage only.
- **Projects** are estimated from the first known local working folder per session. Matching normalized paths count once across agents. Home and filesystem roots are excluded. BB worktrees use a known main folder when possible. Older Cursor chats can be matched by transcript filename and a unique workspace folder slug. Different checkouts or subfolders can still count separately. `sessions_with_project` shows coverage. A `+` on the cover indicates missing mappings; with no mappings, the cover shows active days instead.
- **Language** is matched locally against small fixed Russian and English dictionaries. Swearing is an approximation: one or more matches count once per user message, divided by user messages with readable text. This does not measure anger. Only counts and allowlisted short phrases are exported.
- **Roast material** includes how often you followed a single period or a thank-you with another message in the same chat, the most messages you sent after one such sign-off, and nights you messaged the same chat on either side of midnight within an hour. Only counts from the observed year are exported, not timelines or chat IDs.
- **Tools, parallelism, subagents and compactions** cover Codex only. Operations include attempts and waits. Parallelism uses overlapping completed turns, not hours worked.
- **Tokens** use unique Codex `token_usage_record` responses and available Pi usage, including linked BB Pi sessions. Cached input and reasoning are subsets, not extra tokens. **API equivalent** estimates what recorded tokens with known rates would cost at [OpenAI Standard text prices](https://developers.openai.com/api/docs/pricing) as of 2026-12-27. It accounts for cached input and applicable long-context rates per response. Not a bill or subscription cost. Unknown model names are grouped as `other`.

For a fully offline run without an agent, save [the script](https://raw.githubusercontent.com/Lancetnik/vibe-wrapped/ed6e520d00f132d588556d63ceb31a3be0abf263/wrapped.py) in a private writable folder. Run `python3 -I -S wrapped_en.py` for English or `python3 -I -S wrapped_ru.py` for Russian, saving the file under the corresponding name. Each run creates a new `vibe-wrapped-2026-*` folder:

- **`index.html`** — self-contained report, one-liner, charts and embedded gallery. The personalized roast is written in chat only.
- **1080 × 1350 PNGs** — pick the cards you want to share. Only the optional closing card (`credits.png`) carries the project and channel links.
- **`summary.json`** — aggregates only. No raw messages, answers, commands, folder names, paths, thread IDs or arbitrary model names. Never attach real logs to bug reports.

All previews use synthetic data. Run `python3 -m unittest -v` to test with synthetic histories.

[MIT](LICENSE) · [Nikita Pastukhov](https://github.com/Lancetnik) · [Telegram](https://t.me/fastnewsdev) · Independent project, not affiliated with OpenAI.
