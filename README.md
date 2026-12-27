# Codex Wrapped 2026

[Copy the prompt](#english) · [Скопировать промпт](#ru) · [How it works](#how-it-works)

Your year with coding agents in one prompt. Get an **offline HTML report**, **4–11 shareable PNGs** and **a personal roast**. No packages, extra accounts or setup.

<p><img src="examples/wrapped-en.png" width="24%" alt="Messages, sessions and projects"> <img src="examples/rhythm-en.png" width="24%" alt="Peak hour and weekdays"> <img src="examples/weekend-en.png" width="24%" alt="Weekend messages"> <img src="examples/agents-en.png" width="24%" alt="Subagent chats"></p>

## English

Paste this into a coding agent with terminal access on your computer. Requires Python 3.9+. The [script](https://github.com/Lancetnik/codex-wrapped/blob/0cfe21453367aa8ba24ae81e740edc09ed5ffdc5/wrapped.py) runs offline. The agent sees aggregate stats, including dictionary matches, in your chat. No project names or raw logs.

```text
Make my 2026 Wrapped across coding agents. Download this file into a fresh folder as wrapped_en.py:
https://raw.githubusercontent.com/Lancetnik/codex-wrapped/0cfe21453367aa8ba24ae81e740edc09ed5ffdc5/wrapped.py
Verify SHA-256: b0e1d830477342c3fe8ab24e8264b9199045fb580ca0db677e18abf0565ec5d1
Stop if verification fails. Run locally (Windows: py -3 instead of python3):
python3 -I -S wrapped_en.py
Only the script may access local agent histories, including to count projects, short phrases and messages with swearing. Don't open logs, install packages, upload files or publish anything. If blocked or no data, stop and explain.
Link index.html and the PNGs. Read only summary.json for analysis. Give the observed dates, messages, sessions and projects found. If fewer sessions have a project than the total, state coverage. Include tokens and the estimated API equivalent when available, not as actual spending. Pick up to five surprising facts. Connect the two funniest numbers in a three-sentence roast with a punchline. No invented habits or hours worked.
End with https://github.com/Lancetnik/codex-wrapped#english
```

## RU

Вставь промпт в агента с доступом к терминалу на своём компьютере. Нужен Python 3.9+. [Скрипт](https://github.com/Lancetnik/codex-wrapped/blob/0cfe21453367aa8ba24ae81e740edc09ed5ffdc5/wrapped.py) работает локально. В диалог с моделью попадут агрегаты, включая частоты фраз из короткого словаря. Названия проектов и переписка в отчёт не попадают.

```text
Подведи мои итоги 2026 года с ИИ-агентами. Скачай в новую папку один файл под именем wrapped_ru.py:
https://raw.githubusercontent.com/Lancetnik/codex-wrapped/0cfe21453367aa8ba24ae81e740edc09ed5ffdc5/wrapped.py
Проверь SHA-256: b0e1d830477342c3fe8ab24e8264b9199045fb580ca0db677e18abf0565ec5d1
Если проверка не прошла, остановись. Запусти локально (на Windows вместо python3 — py -3):
python3 -I -S wrapped_ru.py
Только скрипт может читать локальную историю агентов, в том числе для подсчёта проектов, коротких фраз и сообщений с матом. Сам не открывай логи, ничего не устанавливай, не выгружай и не публикуй. Если нет доступа или данных, остановись и объясни причину.
Дай ссылки на index.html и PNG. Для анализа читай только summary.json. Назови период, число сообщений, сессий и найденных проектов. Если проект известен не для всех сессий, укажи для скольких. Если есть данные, покажи токены и их эквивалент по API, не выдавая его за расходы. Выбери до пяти неожиданных фактов. Свяжи две самые смешные цифры в прожарку из трёх предложений с панчлайном. Не выдумывай привычки и часы работы.
В конце: повторить — https://github.com/Lancetnik/codex-wrapped#ru · автор — https://t.me/fastnewsdev
```

<p><img src="examples/wrapped-ru.png" width="24%" alt="Сообщения, сессии и проекты"> <img src="examples/rhythm-ru.png" width="24%" alt="Час пик"> <img src="examples/weekend-ru.png" width="24%" alt="Сообщения в выходные"> <img src="examples/agents-ru.png" width="24%" alt="Субагенты"></p>

Примеры вымышленные. На обложке «19+» означает, что нашлось 19 разных рабочих папок, а для части сессий папка неизвестна. Совпадающие пути у разных агентов считаются один раз. В HTML есть разбивка по источникам, календарь, графики и галерея. Нажми на карточку, чтобы сохранить PNG. Перед публикацией проверь, хочешь ли ты делиться датами, временем активности и статистикой речи.

## How it works

The script checks known local stores, not your whole disk. It supports **Codex**, **Claude Code**, **Cursor**, **Pi**, **BB**, **VS Code Chat**, **Gemini CLI**, **Copilot CLI** and **OpenCode**. History formats vary. Missing, deleted or migrated data, forks and duplicated histories can affect totals. Dates span the first and last observed user messages in local time in 2026.

- **Sessions** are conversations with at least one recorded user input. Codex prefers `thread_history_*.sqlite` and `state_*.sqlite` in `CODEX_HOME` or `~/.codex`, with a fallback to active and archived rollouts. BB counts user-initiated requests and skips recognized Codex/Claude mirrors. Linked BB Pi files supply usage only.
- **Projects** are estimated from the first known local working folder per session. Matching normalized paths count once across agents. Home and filesystem roots are excluded. BB worktrees use a known main folder when possible. Older Cursor chats can be matched by transcript filename and a unique workspace folder slug. Different checkouts or subfolders can still count separately. `sessions_with_project` shows coverage. A `+` on the cover indicates missing mappings; with no mappings, the cover shows active days instead.
- **Language** is matched locally against small fixed Russian and English dictionaries. Swearing is an approximation: one or more matches count once per user message, divided by user messages with readable text. This does not measure anger. Only counts and allowlisted short phrases are exported.
- **Tools, parallelism, subagents and compactions** cover Codex only. Operations include attempts and waits. Parallelism uses overlapping completed turns, not hours worked.
- **Tokens** use unique Codex `token_usage_record` responses and available Pi usage, including linked BB Pi sessions. Cached input and reasoning are subsets, not extra tokens. **API equivalent** estimates what recorded tokens with known rates would cost at [OpenAI Standard text prices](https://developers.openai.com/api/docs/pricing) as of 2026-12-27. It accounts for cached input and applicable long-context rates per response. Not a bill or subscription cost. Unknown model names are grouped as `other`.

For a fully offline run without an agent, save [the script](https://raw.githubusercontent.com/Lancetnik/codex-wrapped/0cfe21453367aa8ba24ae81e740edc09ed5ffdc5/wrapped.py) as `wrapped_en.py` or `wrapped_ru.py` in a private writable folder and run the corresponding Python line above. Each run creates a new `codex-wrapped-2026-*` folder:

- **`index.html`** — self-contained report, one-liner, charts and embedded gallery. The personalized roast is written in chat only.
- **1080 × 1350 PNGs** — pick the cards you want to share.
- **`summary.json`** — aggregates only. No raw messages, answers, commands, folder names, paths, thread IDs or arbitrary model names. Never attach real logs to bug reports.

All previews use synthetic data. Run `python3 -m unittest -v` to test with synthetic histories.

[MIT](LICENSE) · [Nikita Pastukhov](https://github.com/Lancetnik) · [Telegram](https://t.me/fastnewsdev) · Independent project, not affiliated with OpenAI.
