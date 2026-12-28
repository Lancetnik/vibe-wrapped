# Vibe Wrapped 2026

Я **Никита Пастухов**, автор Vibe Wrapped. Обычно в [**FastNews**](https://t.me/fastnewsdev) я рассказываю, как разрабатываю AI-агентов и сам с ними работаю. А тут попросил одного из них меня прожарить😂

<a name="мои-карточки-и-прожарка"></a>
<p align="center">
  <a href="examples/nikita/01-wrapped.png" title="Мой год с AI: 5 767 сообщений в 780 сессиях"><picture><source
    media="(max-width: 959px)" srcset="examples/nikita/01-wrapped.png" width="30%"><img
    src="examples/nikita/01-wrapped.png" align="left" width="31.5%" alt="Босс выходных: 5 767 сообщений, 780 сессий, 43+ проекта"></picture></a>
  <a href="examples/nikita/02-rhythm.png" title="Чаще всего пишу в 23:00. Самый активный день — воскресенье"><picture><source
    media="(max-width: 959px)" srcset="examples/nikita/02-rhythm.png" width="30%"><img
    src="examples/nikita/02-rhythm.png" width="15.4%" alt="Пик сообщений в 23:00, самый активный день — воскресенье"></picture></a>
  <a href="examples/nikita/03-weekend.png" title="2 087 сообщений в выходные, 413 — с полуночи до шести утра"><picture><source
    media="(max-width: 959px)" srcset="examples/nikita/03-weekend.png" width="30%"><img
    src="examples/nikita/03-weekend.png" width="15.4%" alt="36% сообщений пришлось на выходные"></picture></a>
  <a href="examples/nikita/04-record.png" title="Рекорд за день: 253 сообщения 8 ноября"><picture><source
    media="(max-width: 959px)" srcset="examples/nikita/04-record.png" width="30%"><img
    src="examples/nikita/04-record.png" width="15.4%" alt="Рекорд: 253 сообщения за воскресенье, 8 ноября"></picture></a>
  <a href="examples/nikita/05-phrases.png" title="60 раз я отправил просто «да», ещё 24 раза — одну точку"><picture><source
    media="(max-width: 959px)" srcset="examples/nikita/05-phrases.png" width="30%"><img
    src="examples/nikita/05-phrases.png" width="15.4%" alt="Короткие сообщения: «да» — 60, одна точка — 24, «давай» — 15, «продолжи» — 3"></picture></a>
  <a href="examples/nikita/06-swearing.png" title="Сообщения с матом: 12 из 5 761 (0,21%)"><picture><source
    media="(max-width: 959px)" srcset="examples/nikita/06-swearing.png" width="30%"><img
    src="examples/nikita/06-swearing.png" width="15.4%" alt="Мат нашёлся в 12 из 5 761 проверенного сообщения"></picture></a>
  <a href="examples/nikita/07-agents.png" title="В Codex: 445 моих чатов и 529 сессий субагентов"><picture><source
    media="(max-width: 959px)" srcset="examples/nikita/07-agents.png" width="30%"><img
    src="examples/nikita/07-agents.png" width="15.4%" alt="529 сессий субагентов, до 6 чатов параллельно"></picture></a>
  <a href="examples/nikita/08-tools.png" title="В Codex в среднем 23,3 операции с инструментами на сообщение"><picture><source
    media="(max-width: 959px)" srcset="examples/nikita/08-tools.png" width="30%"><img
    src="examples/nikita/08-tools.png" width="15.4%" alt="90 262 операции в Codex, из них 19 251 у субагентов"></picture></a>
  <a href="examples/nikita/09-tokens.png" title="10,5 млрд токенов. По тарифам API это стоило бы $3 434"><picture><source
    media="(max-width: 959px)" srcset="examples/nikita/09-tokens.png" width="30%"><img
    src="examples/nikita/09-tokens.png" width="15.4%" alt="Эквивалент по ценам API — 3 434 доллара, не сумма платежей"></picture></a>
</p>

> Никита, ты столько лет занимаешься асинхронным Python, что к концу 2026 года сам стал event loop.
>
> У тебя шесть параллельных чатов, 529 сессий субагентов, десятки тысяч операций. И где-то посреди всей этой распределённой системы сидит человек, который вручную пишет «да».
>
> 60 раз.
>
> Ты учишь людей делегировать задачи искусственному интеллекту. Судя по воскресной статистике, освободившееся благодаря делегированию время ты успешно потратил на делегирование дополнительных задач искусственному интеллекту.
>
> Ты контрибьютор CPython, поэтому прекрасно знаешь, что у любого цикла должно быть условие выхода. Очень хотелось бы однажды увидеть его в твоём рабочем процессе.
>
> А ещё ты ведёшь канал про продуктивность. Учитывая, что самый активный час у тебя в 23:00, я начинаю подозревать, что все эти годы ты изучал продуктивность исключительно из научного интереса.
>
> **Желаю тебе в 2027 году наконец автоматизировать отдых.**
>
> Только, пожалуйста, не начинай с написания `REST_CHECKLIST.md`.

## English

Copy this prompt into a coding agent with terminal access. The [script](https://github.com/Lancetnik/vibe-wrapped/blob/main/wrapped.py) requires Python 3.9+. If it fails, the agent may analyze local session files directly.

```text
Make my Vibe Wrapped 2026 across coding agents. Download this script as wrapped_en.py and run it locally:
https://raw.githubusercontent.com/Lancetnik/vibe-wrapped/main/wrapped.py

If it fails, calculate the stats yourself from local sessions. Keep raw logs private and project names out of the results.

Give me a good-natured roast based on the stats and what you know about me. Keep it shareable, under 900 characters, without profanity or private details.
If the report was generated, pass that same plain-text roast via UTF-8 stdin to `python3 -I -S wrapped_en.py post REPORT_FOLDER`, replacing REPORT_FOLDER with the generated folder path. The script adds the repo link. Do not publish anything.
Link to the HTML report and all PNG cards, tell me what surprised you most and show me the roast.
```

## RU

Вставь промпт в агента с доступом к терминалу. Для [скрипта](https://github.com/Lancetnik/vibe-wrapped/blob/main/wrapped.py) нужен Python 3.9+. Если он не сработает, агент может сам проанализировать локальную историю сессий.

```text
Подведи мои итоги 2026 года с ИИ-агентами. Скачай скрипт как wrapped_ru.py и запусти локально:
https://raw.githubusercontent.com/Lancetnik/vibe-wrapped/main/wrapped.py

Если скрипт не сработает, посчитай статистику сам по локальным сессиям. Не выгружай логи и не раскрывай названия проектов.

По статистике и тому, что ты обо мне знаешь, прожарь меня по-доброму. До 900 символов, без мата и личных подробностей, чтобы можно было поделиться.
Если отчёт создан, передай эту же прожарку обычным текстом через stdin в UTF-8 команде `python3 -I -S wrapped_ru.py post ПАПКА_ОТЧЁТА`. Подставь путь к созданной папке. Скрипт сам добавит ссылку на репозиторий. Ничего не публикуй.
Дай ссылки на HTML-отчёт и все PNG-карточки, расскажи, что тебя больше всего удивило, и покажи прожарку.
```

Прокручивай отчёт вниз или листай истории стрелками ← →. На полосе прогресса сверху можно перейти к любой карточке. Нажми на карточку, чтобы сохранить PNG. Подробные цифры и графики раскрываются под соответствующей историей.

В конце тебя ждёт прожарка и готовый пост. Проверь текст и карточки, затем нажми **«Поделиться постом»** и выбери приложение. Некоторые приложения теряют подпись к альбому, поэтому рядом есть **«Скопировать текст»**. Если браузер не умеет отправлять файлы, скачай ZIP с пронумерованными PNG и подписью в `post.txt`.

## Откуда взялись мои цифры

На карточках выше — моя история из Codex, Cursor, BB и Pi. За июль–сентябрь записей не нашлось. На обложке «43+» означает, что нашлось 43 разных рабочих папки, а для части сессий папка неизвестна. Совпадающие пути у разных агентов считаются один раз.

На карточке «Частые реплики» скрипт считает целые сообщения из короткого списка, а не отдельные слова. «Да!» засчитывается как «да», а «да, продолжай» — нет. Ещё 24 раза я отправил одну точку.

Параллельные чаты, сабагенты и операции с инструментами посчитаны только для Codex. А вот [чем я занимаю сабагентов в реальности](https://t.me/fastnewsdev/443): прошу одного перечитать мою переписку с другим и найти, что тот потерял, пока писал спеку и тикеты.

## How it works

Your year with coding agents in one prompt. Get an **offline HTML report**, **4–11 stats cards** and **a personal roast**. No packages, extra accounts or setup.

The script checks known local stores, not your whole disk. It supports **Codex**, **Claude Code**, **Cursor**, **Pi**, **BB**, **VS Code Chat**, **Gemini CLI**, **Copilot CLI**, **OpenCode**, **ZCode**, **Qwen Code**, **Kimi**, **Antigravity CLI** and **Antigravity**. History formats vary. Missing, deleted or migrated data, forks and duplicated histories can affect totals. Dates span the first and last observed user messages in local time in 2026.

- **Sessions** are conversations with at least one recorded user input. Codex prefers `thread_history_*.sqlite` and `state_*.sqlite` in `CODEX_HOME` or `~/.codex`, with a fallback to active and archived rollouts. BB counts user-initiated requests and skips recognized Codex/Claude mirrors. Linked BB Pi files supply usage only.
- **Local transcripts** supply message counts, dates, language and projects where available. Gemini CLI reads JSON and JSONL chats in `~/.gemini/tmp`. Qwen Code reads JSONL chats in `~/.qwen/projects`. Kimi reads main-agent `wire.jsonl` logs in `~/.kimi/sessions` and `~/.kimi-code/sessions`. These sources supply no token counts.
- **Antigravity and Antigravity CLI** read user steps in `~/.gemini/{antigravity-cli,antigravity}/brain`, falling back to `history.jsonl` entries with a conversation ID. Shared conversation IDs count once, with CLI taking priority. Both count input, cached and output tokens from dated `PLANNER_RESPONSE` steps, including subagents. Only main conversations contribute user messages.
- **Projects** are estimated from the first known local working folder per session. Matching normalized paths count once across agents. So do folders whose Git remote, as recorded by Codex, or repository, as recorded by OpenCode, is the same: worktrees and clones, even deleted ones. A folder hidden inside a known project, such as `.worktrees` or `.tmp`, belongs to that project, and `.claude/worktrees` always does. Home and filesystem roots are excluded. BB worktrees use a known main folder when possible. Older Cursor chats can be matched by transcript filename and a unique workspace folder slug. Checkouts and subfolders that neither of them opened can still count separately. `sessions_with_project` shows coverage. A `+` on the cover indicates missing mappings; with no mappings, the cover shows active days instead.
- **Language** is matched locally against fixed Russian and English dictionaries. Strong language (`swearing` in JSON) includes profanity and some common Russian insults. The percentage is the share of readable user messages with at least one match. The filter skips backtick code, Markdown block quotes and HTTP(S) links. It can miss words or flag them out of context. Short replies match a fixed list of whole messages: “Yes!” counts as “yes”, but “yes, go on” does not. Only counts and allowlisted short phrases are exported.
- **Roast material** includes how often you followed a single period or a thank-you with another message in the same chat, the most messages you sent after one such sign-off, and nights you messaged the same chat on either side of midnight within an hour. Only counts from the observed year are exported, not timelines or chat IDs.
- **Tools, parallelism, subagents and compactions** cover Codex only. Operations include attempts and waits. Parallelism uses overlapping completed turns, not hours worked.
- **ZCode** reads `~/.zcode/cli/db/db.sqlite`. Only promoted text and goal submissions in live root sessions count as user messages. Token totals include completed requests from those sessions and their active descendants, counted once per request ID. Deleted branches are excluded. Missing cache and reasoning counts default to zero, which can overstate estimated cost when cache data is missing. Messages still count if usage data is unavailable.
- **Codex SQLite totals** supplement missing response records. When a thread has no usable token records and all observed dates fall within the report year, the script adds its lifetime `threads.tokens_used` to `unsplit_tokens`. These tokens count toward total usage only. They do not affect the input/output breakdown, cache percentage or estimated cost. For threads spanning years, only dated responses count.
- **Tokens** use unique Codex `token_usage_record` responses, Claude Code responses including subagents, OpenCode assistant and compaction messages including child sessions (legacy and v2 SQLite), and available Pi usage, including linked BB Pi sessions. OpenCode uses dated message records, so totals can differ from lifetime session counters. Cached input and reasoning are subsets, not extra tokens.

### API equivalent

The estimate uses public USD text rates per million tokens. It does not measure subscription payments or actual spend. Everything runs offline, including the comparison with the embedded [models.dev catalog](https://models.dev/api.json).

- An exact provider and model match takes priority. Direct [OpenAI Standard](https://developers.openai.com/api/docs/pricing) and [Anthropic standard-speed](https://platform.claude.com/docs/en/about-claude/pricing) rates use the built-in tables dated 2026-12-27 and 2026-12-28 respectively. Other priced pairs use models.dev. If a pair is missing, the script can use an unambiguous model maker's API rate. Unknown names become `other` and remain unpriced.
- Each response uses its own context tier. Cache reads and writes default to regular input prices where separate rates are absent. Claude Code reports one-hour writes separately at twice the input price. Reasoning defaults to the output price. Antigravity Gemini thinking levels such as `-medium` use the base model rate when no exact rate exists.
- In `summary.json`, `api_equivalent.models_dev` gives the snapshot date, coverage and cost at catalog rates. The HTML and JSON comparison uses only responses covered by both tables. `delta_usd` is the catalog estimate (`compared_usd`) minus the direct estimate (`direct_usd`) for those same tokens. It is never added to the total.

Maintainers can download the public catalog to a JSON file and run `python3 -m scripts.update_prices path/to/api.json` from the repository root. The weekly [price check](.github/workflows/prices.yml) tests the new snapshot and saves a patch for review when prices change.

For a fully offline run without an agent, save [the script](https://raw.githubusercontent.com/Lancetnik/vibe-wrapped/main/wrapped.py) in a private writable folder. Run `python3 -I -S wrapped_en.py` for English or `python3 -I -S wrapped_ru.py` for Russian, saving the file under the corresponding name. Each run creates a new `vibe-wrapped-2026-*` folder:

- **`index.html`** — self-contained report. Scroll down or use ← → to follow the story. Jump to any card using the progress bar. Expand the details under each card for charts and exact figures. A standalone run uses a local one-liner. To add your own roast, run `python3 -I -S wrapped_en.py post REPORT_FOLDER < roast.txt` with a UTF-8 text file. This updates only the HTML, without scanning history again.
- **1080 × 1350 PNGs** — pick the cards you want to share. Only the optional closing card (`credits.png`) carries the project and channel links.
- **`summary.json`** — aggregates only. No raw messages, answers, commands, folder names, paths, thread IDs or arbitrary model names. Never attach real logs to bug reports.

At the end of the story, review your roast and cards, then choose **Share post** to open the system share sheet. It receives up to ten PNGs and a caption ending with the repository URL. The optional closing card stays below the post. If all eleven stats cards exist, the post omits context compactions. Some apps drop captions, so you can also copy the text or download the ZIP with numbered PNGs and `post.txt`. The report works offline and publishes nothing automatically.

The [English sample cards](examples/) use synthetic data. Run `python3 -m unittest -v` to test with synthetic histories.

[MIT](LICENSE) · [Nikita Pastukhov](https://github.com/Lancetnik) · [Telegram](https://t.me/fastnewsdev) · Independent project, not affiliated with OpenAI.
