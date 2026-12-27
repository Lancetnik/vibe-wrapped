# Codex Wrapped 2026

[Copy the prompt](#english) · [Скопировать промпт](#ru) · [Run offline](#offline)

How many times did you open Codex for *one last fix* after midnight? Get two pixel-art cards from the Codex history on your computer. No account connection, package install or log upload.

<p><img src="examples/wrapped-en.png" width="46%" alt="Demo: Night Owl, 10,373 messages and an activity calendar"> <img src="examples/rhythm-en.png" width="46%" alt="Demo: messages by hour and weekday, longest streak and busiest date"></p>

## English

Copy the whole block into **Codex Desktop or CLI** on the machine where you used it. Start in an empty folder. Review the [pinned script](https://github.com/Lancetnik/codex-wrapped/blob/db6dfc6a6e8caa647ab67ebd923b040b2bb442eb/wrapped.py) before approving access. Requires Python 3.9+.

```text
Make my Codex Wrapped for 2026. Download this single file into a fresh folder:
https://raw.githubusercontent.com/Lancetnik/codex-wrapped/db6dfc6a6e8caa647ab67ebd923b040b2bb442eb/wrapped.py
Verify SHA-256: f6ec2bc2b2f3ba705421809c6cd64a9916786c19b7abb2e24634c0e614dcd381
Stop if verification fails. Run locally (Windows: py -3 instead of python3):
python3 -I -S wrapped.py --year 2026 --lang en
Only the script may access Codex history. Don't open raw logs, upload files, install anything or publish. If blocked or no data, stop and explain.
Link both local PNGs. From summary.json give the actual date range and one surprising comparison with numbers. Include this link for others: https://github.com/Lancetnik/codex-wrapped#english
```

## RU

Скопируйте блок целиком в **Codex Desktop или CLI** на компьютере, где вы пользовались Codex. Начните в пустой папке. Перед выдачей доступа можно [прочитать скрипт](https://github.com/Lancetnik/codex-wrapped/blob/db6dfc6a6e8caa647ab67ebd923b040b2bb442eb/wrapped.py). Нужен Python 3.9+.

```text
Подведи мои итоги 2026 года с Codex. Скачай в новую папку один файл:
https://raw.githubusercontent.com/Lancetnik/codex-wrapped/db6dfc6a6e8caa647ab67ebd923b040b2bb442eb/wrapped.py
Проверь SHA-256: f6ec2bc2b2f3ba705421809c6cd64a9916786c19b7abb2e24634c0e614dcd381
Если проверка не прошла, остановись. Запусти локально (на Windows вместо python3 — py -3):
python3 -I -S wrapped.py --year 2026 --lang ru
Историю Codex читай только этим скриптом. Не открывай сырые логи, ничего не устанавливай, не выгружай и не публикуй. Если нет доступа или данных, остановись и объясни причину.
Дай ссылки на обе локальные PNG. По summary.json назови фактический период и одно неожиданное сравнение с цифрами. Добавь ссылки: повторить — https://github.com/Lancetnik/codex-wrapped#ru · автор — https://t.me/fastnewsdev
```

<p><img src="examples/wrapped-ru.png" width="46%" alt="Пример: Ночной кодер и календарь активности"> <img src="examples/rhythm-ru.png" width="46%" alt="Пример: распределение сообщений по часам и дням недели"></p>

Примеры вымышленные. На карточках видны даты и привычное время активности. Скрипт работает локально, но при запуске через агента цифры из `summary.json` попадут в диалог с моделью. Если хотите оставить даже цифры на компьютере, [запустите скрипт сами](#offline). Период на карточке — от первого до последнего найденного сообщения, а не гарантия полной истории за год.

## Offline

Download [wrapped.py](https://raw.githubusercontent.com/Lancetnik/codex-wrapped/db6dfc6a6e8caa647ab67ebd923b040b2bb442eb/wrapped.py) and run it in a writable folder outside any shared workspace. The script uses only the Python standard library. On Windows replace `python3` with `py -3`.

```sh
python3 -I -S wrapped.py --demo --year 2026          # synthetic data, no history access
python3 -I -S wrapped.py --year 2026 --lang en       # your local history
python3 -I -S wrapped.py --year 2026 --lang ru       # на русском
```

Each run prints the name of a new `codex-wrapped-2026-*` folder containing `wrapped.png`, `rhythm.png` (1080 × 1350) and `summary.json`. No files are overwritten. To use a nonstandard Codex directory pass `--home PATH` or set `CODEX_HOME`. To recap another year change `--year`.

**Privacy:** the script makes no network requests. It does not output prompts, answers, commands, project names, paths, or thread IDs in the cards or JSON. Cards do reveal activity patterns and dates. If you ask an agent to interpret the summary, those aggregates enter your conversation. For fully offline use, run the script yourself. Never attach a real log to a bug report.

### What counts

- One message = a recorded user input in a top-level conversation. A chat is a distinct thread with at least one such input. These are not hours worked or a measure of productivity.
- The default location is `~/.codex`. The script prefers read-only `thread_history_*.sqlite` with `state_*.sqlite` for thread metadata. It selects no message bodies from SQLite. If unavailable, incompatible or empty for that year, it streams `rollout-*.jsonl` under `sessions` and `archived_sessions` locally. JSONL events may contain text; only metadata is used. It never follows paths listed in a log.
- To avoid counting the same activity twice, sources are not summed. JSONL uses the fuller of `user_message` and completed user items per file. Identifiers are deduplicated when present. Mixed formats, forks, missing IDs, automation and partial migrations can affect totals. Histories from other machines or deleted chats are not recovered.
- The calendar uses local time, Monday first. Brighter cells mean more messages. The dates are the first and last **observed** messages in the year. Gaps may reflect missing history. Check `source` and `skipped_records_or_files` in the summary.
- Titles are playful rules, not rankings: fewer than three active days, ≥18% of messages between midnight and 06:00, ≥35% on weekends, a 14-day streak, ≥35% from 06:00 to 11:00, or *One More Fix*, in that order.

All previews use `--demo`. Run `python3 -m unittest -v` to test with synthetic histories only.

[MIT](LICENSE) · [Nikita Pastukhov](https://github.com/Lancetnik) · [Telegram](https://t.me/fastnewsdev) · Independent project, not affiliated with OpenAI.
