# Codex Wrapped 2026

[Copy the prompt](#english) · [Скопировать промпт](#ru) · [How it works](#how-it-works)

Your year with coding agents in one prompt. Get an **offline HTML report**, **4–11 shareable PNGs** and **a personal roast**. No packages, extra accounts or setup.

<p><img src="examples/wrapped-en.png" width="24%" alt="Messages, sessions and projects"> <img src="examples/rhythm-en.png" width="24%" alt="Peak hour and weekdays"> <img src="examples/weekend-en.png" width="24%" alt="Weekend messages"> <img src="examples/agents-en.png" width="24%" alt="Subagent chats"></p>

## English

Paste this into a coding agent with terminal access on your computer. Requires Python 3.9+. The [script](https://github.com/Lancetnik/codex-wrapped/blob/fe6cfad4798203bf8a969fd2ba26bacc57362f62/wrapped.py) runs offline. The agent sees aggregate stats, including dictionary matches, in your chat. The [roast](https://t.me/pymineral/624) uses strong language and can draw on context the agent already has. No project names or raw logs are exported by the script.

```text
Make my 2026 Wrapped across coding agents. Download this file into a fresh folder as wrapped_en.py:
https://raw.githubusercontent.com/Lancetnik/codex-wrapped/fe6cfad4798203bf8a969fd2ba26bacc57362f62/wrapped.py
Verify SHA-256: e89589352194b8a109b3b1749aa9ce985d6f266ad7bada85a297773716a010ae
Stop if verification fails. Run locally (Windows: py -3 instead of python3):
python3 -I -S wrapped_en.py
Only the script may access local agent histories, including to count projects, short phrases and messages with swearing. Don't open logs, install packages, upload files or publish anything. If blocked or no data, stop and explain.
Link index.html and the PNGs. Read only summary.json for the stats. Give the observed dates, messages, sessions and projects found, noting incomplete coverage. Include tokens and the estimated API equivalent when available, not as actual spending. Pick up to five surprising facts.

Based on everything you know about me, roast me and don’t hold back. Use everyday English, slang and plenty of swearing.
Give me a full stand-up bit from the perspective of the AI that had to work with me all year. What do I keep doing that I probably don’t notice? Do an impression of me in a little sketch. Take it to a ridiculous extreme, then bring the opening joke back and give me a painfully accurate job title.
Use a few telling numbers from summary.json, including roast_material, as ammunition, not a checklist. If we’ve just met, let the numbers do the talking. Cut any joke that could be about any developer. Exaggerate for comedy, not for the stats. Use only the context you already have and the summary. Don’t look anything else up, invent memories, quote private chats or reveal names, projects or personal details.
End with https://github.com/Lancetnik/codex-wrapped#english
```

## RU

Вставь промпт в агента с доступом к терминалу на своём компьютере. Нужен Python 3.9+. [Скрипт](https://github.com/Lancetnik/codex-wrapped/blob/fe6cfad4798203bf8a969fd2ba26bacc57362f62/wrapped.py) работает локально. В диалог с моделью попадут агрегаты, включая частоты фраз из короткого словаря. [Прожарка](https://t.me/pymineral/624) — с матом. Агент может использовать и то, что уже знает о тебе. Названия проектов и переписка в отчёт не попадают.

```text
Подведи мои итоги 2026 года с ИИ-агентами. Скачай в новую папку один файл под именем wrapped_ru.py:
https://raw.githubusercontent.com/Lancetnik/codex-wrapped/fe6cfad4798203bf8a969fd2ba26bacc57362f62/wrapped.py
Проверь SHA-256: e89589352194b8a109b3b1749aa9ce985d6f266ad7bada85a297773716a010ae
Если проверка не прошла, остановись. Запусти локально (на Windows вместо python3 — py -3):
python3 -I -S wrapped_ru.py
Только скрипт может читать локальную историю агентов, в том числе для подсчёта проектов, коротких фраз и сообщений с матом. Сам не открывай логи, ничего не устанавливай, не выгружай и не публикуй. Если нет доступа или данных, остановись и объясни причину.
Дай ссылки на index.html и PNG. Статистику бери только из summary.json. Назови период, число сообщений, сессий и найденных проектов. Если проект известен не для всех сессий, укажи для скольких. Если есть данные, покажи токены и их эквивалент по API, не выдавая его за расходы. Выбери до пяти неожиданных фактов.

Основываясь на всём, что ты знаешь обо мне, прожарь меня и не сдерживайся. Пиши на живом русском, со сленгом и побольше русского мата.
Выдай целый стендап от лица ИИ, которому весь год приходилось со мной работать. Что я постоянно делаю, но сам за собой не замечаю? Передразни меня. Разыграй сценку, доведи мою логику до абсурда, а в финале вернись к первой шутке и придумай мне до обидного точное название должности.
Вплети в шутки пару убойных цифр из summary.json, загляни в roast_material. Не пересказывай отчёт. Если мы только познакомились, пусть меня выдают сами цифры. Всё, что можно сказать про любого разработчика, выкини. Утрируй повадки, не факты. Используй только уже доступный контекст и сводку. Не ищи ничего дополнительно, не придумывай воспоминаний, не цитируй личную переписку и не раскрывай имена, проекты или личные подробности.
В конце: повторить — https://github.com/Lancetnik/codex-wrapped#ru · автор — https://t.me/fastnewsdev
```

<p><img src="examples/wrapped-ru.png" width="24%" alt="Сообщения, сессии и проекты"> <img src="examples/rhythm-ru.png" width="24%" alt="Час пик"> <img src="examples/weekend-ru.png" width="24%" alt="Сообщения в выходные"> <img src="examples/agents-ru.png" width="24%" alt="Субагенты"></p>

Примеры вымышленные. На обложке «19+» означает, что нашлось 19 разных рабочих папок, а для части сессий папка неизвестна. Совпадающие пути у разных агентов считаются один раз. В HTML есть разбивка по источникам, календарь, графики и галерея. Нажми на карточку, чтобы сохранить PNG. Перед публикацией проверь, хочешь ли ты делиться датами, временем активности и статистикой речи.

## How it works

The script checks known local stores, not your whole disk. It supports **Codex**, **Claude Code**, **Cursor**, **Pi**, **BB**, **VS Code Chat**, **Gemini CLI**, **Copilot CLI** and **OpenCode**. History formats vary. Missing, deleted or migrated data, forks and duplicated histories can affect totals. Dates span the first and last observed user messages in local time in 2026.

- **Sessions** are conversations with at least one recorded user input. Codex prefers `thread_history_*.sqlite` and `state_*.sqlite` in `CODEX_HOME` or `~/.codex`, with a fallback to active and archived rollouts. BB counts user-initiated requests and skips recognized Codex/Claude mirrors. Linked BB Pi files supply usage only.
- **Projects** are estimated from the first known local working folder per session. Matching normalized paths count once across agents. Home and filesystem roots are excluded. BB worktrees use a known main folder when possible. Older Cursor chats can be matched by transcript filename and a unique workspace folder slug. Different checkouts or subfolders can still count separately. `sessions_with_project` shows coverage. A `+` on the cover indicates missing mappings; with no mappings, the cover shows active days instead.
- **Language** is matched locally against small fixed Russian and English dictionaries. Swearing is an approximation: one or more matches count once per user message, divided by user messages with readable text. This does not measure anger. Only counts and allowlisted short phrases are exported.
- **Roast material** includes how often you followed a single period or a thank-you with another message in the same chat, the most messages you sent after one such sign-off, and nights you messaged the same chat on either side of midnight within an hour. Only counts from the observed year are exported, not timelines or chat IDs.
- **Tools, parallelism, subagents and compactions** cover Codex only. Operations include attempts and waits. Parallelism uses overlapping completed turns, not hours worked.
- **Tokens** use unique Codex `token_usage_record` responses and available Pi usage, including linked BB Pi sessions. Cached input and reasoning are subsets, not extra tokens. **API equivalent** estimates what recorded tokens with known rates would cost at [OpenAI Standard text prices](https://developers.openai.com/api/docs/pricing) as of 2026-12-27. It accounts for cached input and applicable long-context rates per response. Not a bill or subscription cost. Unknown model names are grouped as `other`.

For a fully offline run without an agent, save [the script](https://raw.githubusercontent.com/Lancetnik/codex-wrapped/fe6cfad4798203bf8a969fd2ba26bacc57362f62/wrapped.py) as `wrapped_en.py` or `wrapped_ru.py` in a private writable folder and run the corresponding Python line above. Each run creates a new `codex-wrapped-2026-*` folder:

- **`index.html`** — self-contained report, one-liner, charts and embedded gallery. The personalized roast is written in chat only.
- **1080 × 1350 PNGs** — pick the cards you want to share.
- **`summary.json`** — aggregates only. No raw messages, answers, commands, folder names, paths, thread IDs or arbitrary model names. Never attach real logs to bug reports.

All previews use synthetic data. Run `python3 -m unittest -v` to test with synthetic histories.

[MIT](LICENSE) · [Nikita Pastukhov](https://github.com/Lancetnik) · [Telegram](https://t.me/fastnewsdev) · Independent project, not affiliated with OpenAI.
