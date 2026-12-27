#!/usr/bin/env python3
"""Codex Wrapped: local message metadata in, two shareable PNGs out. Python 3.9+."""

import argparse
import binascii
import json
import math
import os
import random
import sqlite3
import struct
import tempfile
import zlib
from collections import Counter
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path


class Activity:
    def __init__(self, year):
        self.year = year
        self.days = Counter()
        self.hours = Counter()
        self.sessions = set()
        self.seen = set()
        self.skipped = 0

    def add(self, when, thread, identifier=None):
        if when.year != self.year:
            return
        if identifier:
            if identifier in self.seen:
                return
            self.seen.add(identifier)
        self.sessions.add(thread)
        self.days[when.date()] += 1
        self.hours[when.hour] += 1

    def summary(self):
        days = sorted(self.days)
        total = sum(self.days.values())
        weekdays = [0] * 7
        longest = run = 0
        previous = None
        for day in days:
            weekdays[day.weekday()] += self.days[day]
            run = run + 1 if previous and (day - previous).days == 1 else 1
            longest = max(longest, run)
            previous = day
        peak = max(days, key=self.days.__getitem__)
        return {
            'year': self.year, 'first': str(days[0]), 'last': str(days[-1]),
            'messages': total, 'sessions': len(self.sessions), 'active_days': len(days),
            'longest_streak': longest, 'peak_date': str(peak), 'peak_messages': self.days[peak],
            'weekend': sum(weekdays[5:]), 'night_00_06': sum(self.hours[h] for h in range(6)),
            'weekdays_mon_sun': weekdays, 'hours': [self.hours[h] for h in range(24)],
            'skipped_records_or_files': self.skipped,
        }


def human_source(source):
    if isinstance(source, str) and source.lstrip().startswith(('{', '"')):
        try:
            source = json.loads(source)
        except ValueError:
            return False
    if isinstance(source, dict):
        return not any(k in source for k in ('subagent', 'internal'))
    return source not in ('subagent', 'internal', 'guardian_review')


def latest(home, prefix):
    versions = {int(p.stem[len(prefix):]): p for p in home.glob(prefix + '*.sqlite')
                if p.stem[len(prefix):].isdigit() and not p.is_symlink() and p.is_file()}
    return versions[max(versions)] if versions else None


def sqlite_activity(home, year):
    """Use the materialized history if available. Never select item_json, paths or prompts."""
    activity = Activity(year)
    state, history = latest(home, 'state_'), latest(home, 'thread_history_')
    if not state or not history:
        return activity
    with closing(sqlite3.connect(state.as_uri() + '?mode=ro', uri=True)) as db:
        db.execute('PRAGMA trusted_schema=OFF')
        threads = {tid for tid, source in db.execute('SELECT id, source FROM threads')
                   if human_source(source)}
    start, end = [int(datetime(y, 1, 1).timestamp()) * 1000 for y in (year, year + 1)]
    with closing(sqlite3.connect(history.as_uri() + '?mode=ro', uri=True)) as db:
        db.execute('PRAGMA trusted_schema=OFF')
        rows = db.execute('''SELECT thread_id, item_id, created_at_ms FROM thread_items
                             WHERE item_type='userMessage' AND created_at_ms>=? AND created_at_ms<?
                             ORDER BY created_at_ms''', (start, end))
        for tid, iid, ms in rows:
            if tid in threads:
                activity.add(datetime.fromtimestamp(ms / 1000), tid, iid)
    return activity


def local_time(value):
    stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
    return stamp.astimezone().replace(tzinfo=None)


def input_id(data):
    if data.get('type') == 'user_message':
        return 'legacy', data.get('client_id')
    if data.get('type') == 'item_completed':
        item = data.get('item') or {}
        if item.get('type') in ('UserMessage', 'userMessage', 'user_message'):
            return 'completed', item.get('id')
    return None


def read_rollout(path, activity):
    """Only event envelopes matter. A rollout can contain two views of the same inputs."""
    thread = path.stem
    born = None
    cutoff = 0
    streams = {'completed': [], 'legacy': []}
    # Inspect one event at a time; don't retain text or pass it to the caller.
    with path.open('rb') as stream:
        for line in stream:
            if b'"session_meta"' not in line[:256] and b'"event_msg"' not in line[:256]:
                continue
            try:
                event = json.loads(line)
                data = event['payload']
                if event['type'] == 'session_meta':
                    if not human_source(data.get('source')) or data.get('thread_source') in (
                            'subagent', 'guardian_review', 'memory_consolidation'):
                        return
                    thread = data.get('id') or thread
                    if not isinstance(thread, str):
                        activity.skipped += 1
                        return
                    if data.get('forked_from_id'):
                        cutoff = data.get('forked_from_ordinal_exclusive') or 0
                        if data.get('timestamp'):
                            born = local_time(data['timestamp'])
                elif event['type'] == 'event_msg':
                    message = input_id(data)
                    if not message:
                        continue
                    when = local_time(event['timestamp'])
                    ordinal = event.get('ordinal')
                    if (born and when < born) or (ordinal is not None and ordinal < cutoff):
                        continue
                    kind, iid = message
                    streams[kind].append((when, iid))
            except (ValueError, KeyError, TypeError, AttributeError, OverflowError, OSError):
                activity.skipped += 1
    # Prefer the fuller stream for sessions resumed across a format change.
    for when, iid in max(streams.values(), key=len):
        activity.add(when, thread, iid if isinstance(iid, str) else None)


def collect(home, year):
    home = home.expanduser().resolve()
    try:
        activity = sqlite_activity(home, year)
        if activity.days:
            return activity, 'sqlite'
    except sqlite3.Error:
        pass  # Older schemas and installations without a materialized history.
    activity = Activity(year)
    for folder in ('sessions', 'archived_sessions'):
        root = home / folder
        if root.is_symlink():
            continue
        for path in sorted(root.rglob('rollout-*.jsonl')):
            if path.is_file() and not path.is_symlink():
                try:
                    read_rollout(path, activity)
                except OSError:
                    activity.skipped += 1
    return activity, 'jsonl'


def demo(year):
    rng = random.Random(42)
    activity = Activity(year)
    day = datetime(year, 1, 5)
    while day.year == year:
        if rng.random() < (0.66 if day.weekday() < 5 else 0.83):
            for i in range(rng.randint(1, 5)):
                hour = rng.choice([0, 1, 2, 9, 11, 13, 15, 17, 18, 19, 20, 21, 22, 23])
                for _ in range(rng.randint(2, 25)):
                    activity.add(day.replace(hour=hour), (day, i))
        day += timedelta(days=1)
    return activity


# Five columns per glyph, seven bits per column (least significant bit at the top).
# Embedded pixel lettering keeps PNG output identical without fonts or a graphics stack.
FONT = {
    ' ': '0000000000', '.': '0000600000', ':': '0000360000', '/': '6010080403',
    '-': '0808080808', '+': '08083e0808', '_': '4040404040', '>': '0041221408',
    '%': '6313086463', '#': '147f147f14', '!': '00005f0000',
    '0': '3e5149453e', '1': '00427f4000', '2': '6251494946', '3': '2241494936',
    '4': '1814127f10', '5': '2745454539', '6': '3e49494932', '7': '0101710907',
    '8': '3649494936', '9': '264949493e',
    'A': '7e0909097e', 'B': '7f49494936', 'C': '3e41414122', 'D': '7f4141221c',
    'E': '7f49494941', 'F': '7f09090901', 'G': '3e4141497a', 'H': '7f0808087f',
    'I': '00417f4100', 'J': '2040413f01', 'K': '7f08142241', 'L': '7f40404040',
    'M': '7f020c027f', 'N': '7f0408107f', 'O': '3e4141413e', 'P': '7f09090906',
    'Q': '3e4151215e', 'R': '7f09192946', 'S': '2649494932', 'T': '01017f0101',
    'U': '3f4040403f', 'V': '1f2040201f', 'W': '7f2018207f', 'X': '6314081463',
    'Y': '0304780403', 'Z': '6151494543',
    'Б': '7f49494931', 'Г': '7f01010101', 'Д': '603e213f60', 'Ж': '77147f1477',
    'З': '2241494936', 'И': '7f1008047f', 'Й': '7c2112117c', 'Л': '403e01017f',
    'П': '7f0101017f', 'У': '470848483f', 'Ф': '1c227f221c', 'Ц': '3f20203f60',
    'Ч': '070808087f', 'Ш': '7f407f407f', 'Щ': '3f203f207f', 'Ы': '7f4830007f',
    'Ь': '7f48484830', 'Э': '224149493e', 'Ю': '7f083e413e', 'Я': '460919097f',
}
FONT.update({ru: FONT[en] for ru, en in ('АA', 'ВB', 'ЕE', 'КK', 'МM', 'НH', 'ОO', 'РP', 'СC', 'ТT', 'ХX')})

INK, PAPER, LIME, PINK = '14112d', 'fff4d8', 'c0ff58', 'ff81b7'
PURPLE, LILAC, PANEL = '7652ef', 'b9a5ff', '2a224e'
WIDTH, HEIGHT = 1080, 1350


class Poster:
    def __init__(self):
        self.rows = [bytearray(bytes.fromhex(INK) * WIDTH) for _ in range(HEIGHT)]

    def box(self, x, y, w, h, color):
        assert 0 <= x <= x + w <= WIDTH and 0 <= y <= y + h <= HEIGHT, (x, y, w, h)
        line = bytes.fromhex(color) * w
        for row in self.rows[y:y+h]:
            row[3*x:3*(x+w)] = line

    def text(self, x, y, text, size, color=PAPER, align='left'):
        text = str(text)
        width = (6 * len(text) - 1) * size
        x -= {'left': 0, 'center': width // 2, 'right': width}[align]
        for char in text:
            for col, bits in enumerate(bytes.fromhex(FONT[char])):
                for row in range(7):
                    if bits & (1 << row):
                        self.box(x + col * size, y + row * size, size, size, color)
            x += 6 * size

    def png(self):
        def chunk(name, data):
            return struct.pack('>I', len(data)) + name + data + struct.pack('>I', binascii.crc32(name + data))
        header = struct.pack('>IIBBBBB', WIDTH, HEIGHT, 8, 2, 0, 0, 0)
        pixels = b''.join(b'\0' + row for row in self.rows)
        return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', header) + chunk(b'IDAT', zlib.compress(pixels))
                + chunk(b'IEND', b''))


def frame(stats, demo_mode):
    p = Poster()
    p.box(55, 51, 84, 55, LIME)
    p.text(61, 58, '>_', 6, INK)
    p.text(169, 60, 'CODEX WRAPPED', 6)
    if demo_mode:
        p.text(760, 67, 'DEMO', 4, PINK, 'right')
    p.text(1025, 58, stats['year'], 7, LIME, 'right')
    p.box(55, 1205, 970, 4, PANEL)
    p.text(55, 1252, 'GITHUB.COM/LANCETNIK/CODEX-WRAPPED', 4, LILAC)
    p.text(1025, 1246, '>>', 6, LIME, 'right')
    return p


def badge(s, ru):
    def phrase(en, rus):
        return rus if ru else en
    n = s['messages']
    if s['active_days'] < 3:
        return phrase('FIRST CONTACT', 'ПЕРВЫЙ КОНТАКТ'), phrase('ACTIVE DAYS', 'ДНЕЙ С CODEX'), s['active_days']
    if s['night_00_06'] / n >= .18:
        return phrase('NIGHT OWL', 'НОЧНОЙ КОДЕР'), phrase('MSGS 00-06H', 'СООБЩЕНИЙ 00-06Ч'), s['night_00_06']
    if s['weekend'] / n >= .35:
        return phrase('WEEKEND BOSS', 'БОСС ВЫХОДНЫХ'), phrase('WEEKEND MSGS', 'СООБЩЕНИЙ В ВЫХОДНЫЕ'), s['weekend']
    if s['longest_streak'] >= 14:
        return phrase('STREAK MASTER', 'МАСТЕР СЕРИЙ'), phrase('DAYS IN A ROW', 'ДНЕЙ ПОДРЯД'), s['longest_streak']
    if sum(s['hours'][6:11]) / n >= .35:
        return phrase('EARLY BIRD', 'РАННЯЯ ПТАШКА'), phrase('MSGS 06-11H', 'СООБЩЕНИЙ 06-11Ч'), sum(s['hours'][6:11])
    return phrase('ONE MORE FIX', 'ЕЩЕ ОДНА ПРАВКА'), phrase('MSGS IN ONE DAY', 'СООБЩЕНИЙ ЗА ДЕНЬ'), s['peak_messages']


def mascot(p, seed):
    # A tiny CRT with headphones over a generated skyline.
    rng = random.Random(seed)
    for i, color in enumerate(('211a40', '2c2157', '3c2776', '573196', '8344b5', 'be5bb6', PINK)):
        p.box(55, 150 + i*50, 970, 50, color)
    for x, y, k in [(126, 234, 8), (311, 205, 5), (939, 327, 6), (781, 237, 9), (211, 320, 4), (909, 191, 4)]:
        p.box(x-k*2, y, k*5, k, PAPER)
        p.box(x, y-k*2, k, k*5, PAPER)
    for x in range(55, 1025, 50):
        h = rng.randrange(3, 14) * 10
        p.box(x, 500-h, min(50, 1025-x), h, INK)
        for y in range(512-h, 490, 21):
            if rng.random() > .4:
                p.box(x+8, y, 9, 9, rng.choice([PINK, PURPLE, LILAC]))
    for x, y, w, h, color in [
        (420, 190, 240, 20, INK), (390, 210, 300, 30, INK), (370, 240, 340, 230, INK),
        (410, 225, 260, 200, LILAC), (395, 245, 290, 165, PAPER), (410, 230, 250, 170, PAPER),
        (420, 255, 240, 130, PURPLE), (420, 265, 240, 120, INK), (430, 385, 220, 10, INK),
        (405, 430, 270, 20, PURPLE), (390, 450, 300, 50, INK), (425, 460, 230, 30, LILAC),
        (450, 470, 40, 10, INK), (610, 470, 20, 10, LIME), (515, 350, 50, 10, LIME),
        (505, 340, 10, 10, LIME), (565, 340, 10, 10, LIME),
    ]:
        p.box(x, y, w, h, color)
    for x in (350, 680):
        p.box(x-10, 285, 70, 120, INK)
        p.box(x, 300, 50, 90, PINK)
        p.box(x, 375, 50, 15, PURPLE)
    for x in (475, 585):
        p.box(x, 294, 20, 37, LIME)
        p.box(x-8, 343, 35, 10, PINK)


def number(p, x, y, value, label, color, size=11):
    p.text(x, y, value, min(size, 288 // (6 * len(str(value)) - 1)), color, 'center')
    p.text(x, y+98, label, 4, PAPER, 'center')


def cover(a, s, ru, demo_mode):
    p = frame(s, demo_mode)
    mascot(p, s['messages'])
    title, reason, value = badge(s, ru)
    size = min(13, 960 // (len(title)*6 - 1))
    p.text(540, 535, title, size, LIME, 'center')
    proof = f'{reason}: {value}'
    p.text(540, 651, proof, min(5, 960 // (len(proof)*6 - 1)), LILAC, 'center')
    p.box(55, 737, 970, 202, PANEL)
    labels = ('СООБЩЕНИЙ', 'ЧАТОВ', 'ДНЕЙ') if ru else ('MESSAGES', 'CHATS', 'DAYS')
    number(p, 226, 774, s['messages'], labels[0], LIME)
    number(p, 540, 774, s['sessions'], labels[1], PINK)
    number(p, 854, 774, s['active_days'], labels[2], LILAC)
    first = date(a.year, 1, 1)
    start = first - timedelta(days=first.weekday())
    max_count = max(a.days.values())
    palette = [PANEL, '544293', PURPLE, LILAC, LIME]
    first_seen, last_seen = min(a.days), max(a.days)
    for i in range(366):
        day = first + timedelta(days=i)
        if day.year != a.year:
            break
        value = a.days[day]
        level = math.ceil(4 * math.sqrt(value / max_count))
        color = palette[level] if first_seen <= day <= last_seen else '201b38'
        p.box(55 + ((day - start).days // 7)*18, 984 + day.weekday()*18, 15, 15, color)
    p.text(55, 1143, s['first'] + ' / ' + s['last'], 4, LILAC)
    p.text(1025, 1143, '01/02', 4, PAPER, 'right')
    return p


def chart(p, top, values, names, step):
    width = 960 // len(values)
    peak = max(values)
    for i, value in enumerate(values):
        x = 60 + i * width
        h = int(227 * value / peak)
        p.box(x, top, width-7, 227, PANEL)
        p.box(x, top+227-h, width-7, h, LIME if value == peak else PURPLE)
        if i % step == 0:
            p.text(x + (width-7)//2, top+248, names[i], 3 if step > 1 else 4, LILAC, 'center')


def rhythm(s, ru, demo_mode):
    p = frame(s, demo_mode)
    p.text(55, 166, 'МОЙ РИТМ' if ru else 'MY RHYTHM', 11, LIME)
    p.text(55, 302, 'СООБЩЕНИЯ ПО ЧАСАМ' if ru else 'MESSAGES BY HOUR', 5)
    chart(p, 366, s['hours'], [f'{h:02}' for h in range(24)], 3)
    p.text(55, 693, 'ПО ДНЯМ НЕДЕЛИ' if ru else 'BY WEEKDAY', 5)
    names = 'ПН ВТ СР ЧТ ПТ СБ ВС' if ru else 'MON TUE WED THU FRI SAT SUN'
    chart(p, 754, s['weekdays_mon_sun'], names.split(), 1)
    p.text(55, 1085, ('ДНЕЙ ПОДРЯД: ' if ru else 'DAY STREAK: ') + str(s['longest_streak']), 5, PINK)
    p.text(55, 1143, s['peak_date'] + (' / ПИК: ' if ru else ' / PEAK: ') + str(s['peak_messages']), 4, LILAC)
    p.text(1025, 1143, '02/02', 4, PAPER, 'right')
    return p


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--year', type=int, default=date.today().year)
    parser.add_argument('--lang', choices=('ru', 'en'), default='en')
    parser.add_argument('--home', type=Path, default=os.getenv('CODEX_HOME') or Path.home() / '.codex')
    parser.add_argument('--demo', action='store_true', help='Use synthetic events instead of local history')
    args = parser.parse_args()
    if not 2025 <= args.year <= 2099:
        parser.error('Choose a year from 2025 to 2099.')
    ru = args.lang == 'ru'
    a, source = (demo(args.year), 'demo') if args.demo else collect(args.home, args.year)
    if not a.days:
        parser.error('Нет сообщений за этот год. Проверьте CODEX_HOME и доступ к истории.' if ru else
                     'No messages found for this year. Check CODEX_HOME and local history access.')
    stats = a.summary()
    stats['source'] = source
    stats['title'] = badge(stats, ru)[0]
    cards = {'wrapped.png': cover(a, stats, ru, args.demo), 'rhythm.png': rhythm(stats, ru, args.demo)}
    out = Path(tempfile.mkdtemp(prefix=f'codex-wrapped-{args.year}-', dir='.'))
    for name, card in cards.items():
        (out / name).write_bytes(card.png())
    (out / 'summary.json').write_text(json.dumps(stats, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(out.name)


if __name__ == '__main__':
    main()
