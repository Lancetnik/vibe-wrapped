# Codex Wrapped 2026

[Copy the prompt](#english) · [Скопировать промпт](#ru) · [Run offline](#offline)

Your year with Codex in one prompt. Get a **self-contained HTML report**, **4–9 shareable PNG cards** and **a friendly roast** based on your actual numbers. No extra sign-in or packages.

<p><img src="examples/wrapped-en.png" width="24%" alt="Night Owl"> <img src="examples/rhythm-en.png" width="24%" alt="Peak hour and weekdays"> <img src="examples/weekend-en.png" width="24%" alt="Weekend messages"> <img src="examples/agents-en.png" width="24%" alt="Subagent chats"></p>

## English

Copy the block into **Codex Desktop or CLI** on the machine where you use Codex. Start in an empty folder. Requires Python 3.9+. [Review the script](https://github.com/Lancetnik/codex-wrapped/blob/31a059854f5b5cc366c0ee145bc91bf44c70031b/wrapped.py) before approving access. The script runs offline; the summary enters your chat if you use the prompt.

```text
Make my Codex Wrapped for 2026. Download this file into a fresh folder:
https://raw.githubusercontent.com/Lancetnik/codex-wrapped/31a059854f5b5cc366c0ee145bc91bf44c70031b/wrapped.py
Verify SHA-256: baa06046b5c8cc9c4fc1d624e942a6515798befb7bd4ca396781b8609f298872
Stop if verification fails. Run locally (Windows: py -3 instead of python3):
python3 -I -S wrapped.py --year 2026 --lang en
Only the script may access history. Don't open logs, install packages, upload files or publish anything. If blocked or no data, stop and explain.
Link index.html and the PNGs. Read only summary.json for analysis. State the observed dates. Pick up to five surprising facts and write a playful three-sentence roast using the best two. Don't invent habits, costs or hours worked. End with: https://github.com/Lancetnik/codex-wrapped#english
```

**Optional:** add `--phrases` to the Python command only if you want to count messages such as “go”, “thanks” or a single period. This enables local text matching against a fixed list. Only matching list entries and counts appear in the report and summary. No match means no phrase card.

## RU

Вставь промпт в **Codex Desktop или CLI** на компьютере, где работаешь с Codex. Лучше начать в пустой папке. Нужен Python 3.9+. Перед выдачей доступа можно [прочитать скрипт](https://github.com/Lancetnik/codex-wrapped/blob/31a059854f5b5cc366c0ee145bc91bf44c70031b/wrapped.py). Он работает локально. Если используешь промпт, агрегаты из `summary.json` попадут в диалог с моделью.

```text
Подведи мои итоги 2026 года с Codex. Скачай в новую папку один файл:
https://raw.githubusercontent.com/Lancetnik/codex-wrapped/31a059854f5b5cc366c0ee145bc91bf44c70031b/wrapped.py
Проверь SHA-256: baa06046b5c8cc9c4fc1d624e942a6515798befb7bd4ca396781b8609f298872
Если проверка не прошла, остановись. Запусти локально (на Windows вместо python3 — py -3):
python3 -I -S wrapped.py --year 2026 --lang ru
Историю читай только этим скриптом. Не открывай логи, ничего не устанавливай, не выгружай и не публикуй. Если нет доступа или данных, остановись и объясни причину.
Дай ссылки на index.html и PNG. Для анализа читай только summary.json. Назови фактический период, выбери до пяти неожиданных фактов и добродушно прожарь меня в трёх предложениях на основе двух лучших находок. Не выдумывай привычки, расходы или часы работы.
В конце: повторить — https://github.com/Lancetnik/codex-wrapped#ru · автор — https://t.me/fastnewsdev
```

**По желанию:** добавь `--phrases` в конец строки с `python3`, если хочешь узнать, сколько раз отправлял «продолжай», «что там» или просто точку. Скрипт локально сверит сообщения с коротким словарём. В результат попадут только совпавшие словарные фразы и их частоты. Если совпадений нет, карточки с фразами не будет.

<p><img src="examples/wrapped-ru.png" width="24%" alt="Ночной кодер"> <img src="examples/rhythm-ru.png" width="24%" alt="Час пик"> <img src="examples/weekend-ru.png" width="24%" alt="Сообщения в выходные"> <img src="examples/agents-ru.png" width="24%" alt="Субагенты"></p>

Примеры вымышленные. Скрипт собирает от 4 до 9 карточек, в зависимости от доступных данных. В `index.html` есть тепловая карта, месяцы, статистика, короткая шутка и галерея. Нажми на карточку, чтобы сохранить PNG. Перед публикацией проверь, хочешь ли ты делиться датами и временем активности. Для полностью локального анализа запусти скрипт без агента.

## Offline

Download [wrapped.py](https://raw.githubusercontent.com/Lancetnik/codex-wrapped/31a059854f5b5cc366c0ee145bc91bf44c70031b/wrapped.py) and run it in a writable folder outside any shared workspace. The script uses the Python standard library. On Windows replace `python3` with `py -3`.

```sh
python3 -I -S wrapped.py --demo --year 2026 --phrases  # synthetic data only
python3 -I -S wrapped.py --year 2026 --lang en         # local history
python3 -I -S wrapped.py --year 2026 --lang ru         # на русском
```

Each run prints the name of a new `codex-wrapped-2026-*` folder:

- Open **`index.html`** offline. All images are embedded, with click-to-save links. It includes a rule-based one-liner. Only the prompt asks an AI to write a personalized roast in chat.
- Pick individual **1080 × 1350 PNGs**: title and calendar, rhythm, weekends, busiest day, plus agents, tool operations, compactions, tokens and phrases when available.
- **`summary.json`** contains aggregates for the roast. No raw messages, answers, commands, folder names, paths, thread IDs or arbitrary model names are exported. The script makes no network requests. Never attach real logs to bug reports.

### What counts

- Default directory: `CODEX_HOME` or `~/.codex`. Override with `--home PATH`. Dates are the first and last observed user messages in the requested local calendar year. Gaps don't prove you were offline. Missing history on other machines, deleted threads, forks and partial migrations can affect totals.
- The script prefers read-only `thread_history_*.sqlite` and `state_*.sqlite`. No message bodies are selected from SQLite by default. If native history is unavailable, incompatible or empty, it streams `rollout-*.jsonl` under `sessions` and `archived_sessions`. JSONL records can contain text; free-form text is never exported. Only `--phrases` enables matching against the fixed `PHRASES` list.
- A message is a recorded user input in a top-level conversation. A chat has at least one such input. JSONL chooses the fuller of legacy and completed user events per file. Identifiers are deduplicated when present. Workspaces count distinct working directories, excluding home. Parallelism is a lower bound from overlapping completed turns, not hours worked.
- Native operations count command, file, web, image, MCP, agent and wait events. JSONL counts distinct function/custom call IDs per rollout. These measures differ and include attempts, not just successes. Main and subagent operations are separate; guardian reviews are excluded. Compaction is not necessarily a context overflow.
- Token stats supplement either source using local `token_usage_record` events with unique response IDs. Cumulative `token_count` snapshots aren't added. Cached input and reasoning are subsets, not extra tokens. Unknown model names are grouped as `other`. Unsupported data is omitted, not converted to costs.
- The calendar starts on Monday; brighter means more messages. Titles are playful rules: fewer than three active days, ≥18% of messages between midnight and 06:00, ≥35% on weekends, a 14-day streak, ≥35% from 06:00 to 11:00, or *One More Fix*, in that order.

All previews use `--demo`. Run `python3 -m unittest -v` to test with synthetic histories only.

[MIT](LICENSE) · [Nikita Pastukhov](https://github.com/Lancetnik) · [Telegram](https://t.me/fastnewsdev) · Independent project, not affiliated with OpenAI.
