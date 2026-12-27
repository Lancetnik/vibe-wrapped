#!/usr/bin/env python3
"""Codex Wrapped: local history to an offline report and a deck of PNGs. Python 3.9+."""

from __future__ import annotations

import argparse
import base64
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
from html import escape
from pathlib import Path

TOOLS = {'commandExecution', 'fileChange', 'webSearch', 'imageView', 'mcpToolCall',
         'collabAgentToolCall', 'sleep'}
PHRASES = {'да', 'нет', 'ок', 'давай', 'продолжай', 'продолжи', 'что там', 'ну что',
           'спасибо', 'го', 'дальше', 'yes', 'no', 'ok', 'thanks', 'continue', 'go', 'go on', '.', '?'}
# https://developers.openai.com/api/docs/pricing — Standard text, USD per million.
# (uncached input, cached input, output); second tuple only above 272k input.
RATE_DATE = '2026-12-27'
RATES = {
    'gpt-6.3-astra': ((8, .40, 40), (16, .80, 60)),
    'gpt-6.2-astra': ((8, .40, 40), (16, .80, 60)),
    'gpt-6-astra': ((10, 1, 50), (20, 2, 75)),
    'gpt-6.2-sol': ((2, .10, 10), (4, .20, 15)),
    'gpt-6.1-sol': ((2, .10, 10), (4, .20, 15)),
    'gpt-6-sol': ((2, .20, 10), (4, .40, 15)),
    'gpt-6.1-terra': ((1, .05, 5), (2, .10, 7.5)),
    'gpt-6-luna': ((.10, .01, .50), (.20, .02, .75)),
    'gpt-5.6-sol': ((5, .50, 30), (10, 1, 45)),
    'gpt-5.6-terra': ((2, .20, 12), (4, .40, 18)),
    'gpt-5.6-luna': ((.20, .02, 1.20), (.40, .04, 1.80)),
    'gpt-5.5': ((5, .50, 30), (10, 1, 45)),
    'gpt-5.4': ((2.50, .25, 15), (5, .50, 22.50)),
    'gpt-5.4-mini': ((.75, .075, 4.50),),
    'gpt-5.4-nano': ((.20, .02, 1.25),),
    'gpt-5.3-codex': ((1.75, .175, 14),),
    'gpt-5.2': ((1.75, .175, 14),),
    'gpt-5.1': ((1.25, .125, 10),),
}
MODELS = set(RATES) | {'gpt-5', 'gpt-5-codex', 'gpt-5.1-codex', 'gpt-5.1-codex-max', 'gpt-5.2-codex', 'gpt-6'}


def api_cost(model, inputs, cached, outputs):
    rates = RATES.get(model)
    if not rates:
        return None
    fresh, hit, generated = rates[-1] if inputs > 272_000 else rates[0]
    return ((inputs - cached) * fresh + cached * hit + outputs * generated) / 1_000_000


def phrase_id(item):
    """Only return literal dictionary entries, never a substring or free-form text."""
    text = item.get('message')
    if text is None:
        content = item.get('content', [])
        if not isinstance(content, list) or len(content) != 1 or not isinstance(content[0], dict):
            return None
        text = content[0].get('text')
    if not isinstance(text, str) or len(text) > 40:
        return None
    clean = ' '.join(text.lower().split())
    if clean not in ('.', '?'):
        clean = clean.rstrip('.!?')
    return clean if clean in PHRASES else None


def peak_threads(intervals):
    # Half-open intervals: finish before starting at the same timestamp.
    points = []
    for start, end, tid in intervals:
        if end > start:
            points.extend(((start, 1, tid), (end, -1, tid)))
    active = Counter()
    peak = 0
    for _, delta, tid in sorted(points, key=lambda x: (x[0], x[1])):
        active[tid] += delta
        if not active[tid]:
            del active[tid]
        peak = max(peak, len(active))
    return peak or None


class Activity:
    def __init__(self, year, phrases=False):
        self.year = year
        self.days = Counter()
        self.hours = Counter()
        self.sessions = Counter()
        self.seen = set()
        self.skipped = 0
        self.heat = Counter()
        self.projects = set()
        self.subs = set()
        self.ops = Counter()
        self.compactions = Counter()
        self.peak: int | None = None
        self.phrases_enabled = phrases
        self.phrases = Counter()
        self.usage = Counter()
        self.models = Counter()
        self.priced_tokens = 0
        self.costs = Counter()
        self.responses = set()
        self.rollouts = set()
        self.native = False

    def add(self, when, thread, identifier=None, cwd=None, phrase=None):
        if when.year != self.year:
            return
        if identifier:
            if identifier in self.seen:
                return
            self.seen.add(identifier)
        self.sessions[thread] += 1
        self.days[when.date()] += 1
        self.hours[when.hour] += 1
        self.heat[when.weekday(), when.hour] += 1
        if isinstance(cwd, str) and cwd and cwd != str(Path.home()):
            self.projects.add(cwd)
        if self.phrases_enabled and phrase in PHRASES:
            self.phrases[phrase] += 1

    def token_record(self, payload, model):
        rid = payload.get('response_id')
        usage = payload.get('usage')
        if not isinstance(rid, str) or not rid or rid in self.responses or not isinstance(usage, dict):
            return
        counts = {k: usage.get(k, 0) for k in ('input_tokens', 'cached_input_tokens',
                                                'output_tokens', 'reasoning_output_tokens')}
        if not all(type(v) is int and 0 <= v < 10**12 for v in counts.values()):
            return
        if (counts['cached_input_tokens'] > counts['input_tokens'] or
                counts['reasoning_output_tokens'] > counts['output_tokens'] or not any(counts.values())):
            return
        self.responses.add(rid)
        self.usage.update(counts)
        model = model if isinstance(model, str) and model in MODELS else 'other'
        self.models[model] += 1
        self.price(model, counts)

    def price(self, model, counts, times=1):
        inputs, outputs = counts['input_tokens'], counts['output_tokens']
        amount = api_cost(model, inputs, counts['cached_input_tokens'], outputs)
        if amount is not None:
            self.priced_tokens += (inputs + outputs) * times
            self.costs[model] += amount * times

    def estimate(self):
        if not self.priced_tokens:
            return None
        return {'standard_usd': round(sum(self.costs.values()), 8), 'rate_date': RATE_DATE,
                'priced_tokens': self.priced_tokens,
                'unpriced_tokens': self.usage['input_tokens'] + self.usage['output_tokens'] - self.priced_tokens,
                'usd_by_model': {k: round(v, 8) for k, v in self.costs.items()}}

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
        monday = peak - timedelta(days=peak.weekday())
        week = [monday + timedelta(days=i) for i in range(7)]
        return {
            'peak_week_mon_sun': [self.days[d] if days[0] <= d <= days[-1] else None for d in week],
            'api_equivalent': self.estimate(),
            'year': self.year, 'first': str(days[0]), 'last': str(days[-1]),
            'messages': total, 'sessions': len(self.sessions), 'active_days': len(days),
            'longest_streak': longest, 'peak_date': str(peak), 'peak_messages': self.days[peak],
            'weekend': sum(weekdays[5:]), 'night_00_06': sum(self.hours[h] for h in range(6)),
            'weekdays_mon_sun': weekdays, 'hours': [self.hours[h] for h in range(24)],
            'skipped_records_or_files': self.skipped,
            'months': [sum(n for d, n in self.days.items() if d.month == m) for m in range(1, 13)],
            'weekday_hours': [[self.heat[d, h] for h in range(24)] for d in range(7)],
            'peak_hour': max(range(24), key=self.hours.__getitem__),
            'max_messages_in_chat': max(self.sessions.values()),
            'longest_quiet_days': max(((days[i]-days[i-1]).days-1 for i in range(1, len(days))), default=0),
            'workspaces': len(self.projects) or None, 'peak_parallel_chats': self.peak,
            'subagent_chats': len(self.subs) or None,
            'tool_calls': dict(self.ops) or None,
            'main_compactions': sum(self.compactions.values()) or None,
            'max_compactions_in_chat': max(self.compactions.values(), default=None),
            'tokens': dict(self.usage) or None, 'model_responses': dict(self.models) or None,
            'phrases': dict(self.phrases.most_common()) if self.phrases_enabled else None,
        }


def role(source):
    if isinstance(source, str) and source.lstrip().startswith(('{', '"')):
        try:
            source = json.loads(source)
        except ValueError:
            return None
    if isinstance(source, dict):
        sub = source.get('subagent')
        if 'internal' in source or sub == 'guardian' or (isinstance(sub, dict) and sub.get('other') == 'guardian'):
            return None
        return 'subagent' if sub is not None else 'main'
    if source in ('internal', 'guardian_review', 'memory_consolidation'):
        return None
    return 'subagent' if source == 'subagent' else 'main'


def latest(home, prefix):
    versions = {int(p.stem[len(prefix):]): p for p in home.glob(prefix + '*.sqlite')
                if p.stem[len(prefix):].isdigit() and not p.is_symlink() and p.is_file()}
    return versions[max(versions)] if versions else None


def sqlite_activity(home, year, phrases):
    """Only request message content when the caller opts into fixed phrase counts."""
    activity = Activity(year, phrases)
    state, history = latest(home, 'state_'), latest(home, 'thread_history_')
    if not state or not history:
        return activity
    with closing(sqlite3.connect(state.as_uri() + '?mode=ro', uri=True)) as db:
        db.execute('PRAGMA trusted_schema=OFF')
        fields = {r[1] for r in db.execute('PRAGMA table_info(threads)')}
        if 'cwd' in fields:
            rows = db.execute('SELECT id, source, cwd FROM threads')
        else:
            rows = db.execute('SELECT id, source, NULL FROM threads')
        threads = {tid: (role(source), cwd) for tid, source, cwd in rows}
    start, end = [int(datetime(y, 1, 1).timestamp()) * 1000 for y in (year, year + 1)]
    with closing(sqlite3.connect(history.as_uri() + '?mode=ro', uri=True)) as db:
        db.execute('PRAGMA trusted_schema=OFF')
        columns = {r[1] for r in db.execute('PRAGMA table_info(thread_items)')}
        if phrases and 'item_json' in columns:
            rows = db.execute('''SELECT thread_id, item_id, created_at_ms, item_type,
                               CASE WHEN item_type='userMessage' THEN item_json END FROM thread_items
                               WHERE created_at_ms>=? AND created_at_ms<? ORDER BY created_at_ms''', (start, end))
        else:
            rows = db.execute('''SELECT thread_id, item_id, created_at_ms, item_type, NULL
                               FROM thread_items WHERE created_at_ms>=? AND created_at_ms<?
                               ORDER BY created_at_ms''', (start, end))
        seen = set()
        for tid, iid, ms, typ, raw in rows:
            kind, cwd = threads.get(tid, (None, None))
            if not kind:
                continue
            if kind == 'subagent':
                activity.subs.add(tid)
            if typ == 'userMessage' and kind == 'main':
                phrase = None
                if raw:
                    try:
                        phrase = phrase_id(json.loads(raw))
                    except (ValueError, AttributeError, TypeError):
                        activity.skipped += 1
                activity.add(datetime.fromtimestamp(ms / 1000), tid, iid, cwd, phrase)
            elif (typ in TOOLS or typ == 'contextCompaction') and (typ, iid) not in seen:
                seen.add((typ, iid))
                if typ in TOOLS:
                    activity.ops[kind] += 1
                elif kind == 'main':
                    activity.compactions[tid] += 1
        fields = {r[1] for r in db.execute('PRAGMA table_info(thread_turns)')}
        if {'thread_id', 'started_at', 'completed_at'} <= fields:
            lo, hi = start // 1000, end // 1000
            times = db.execute('''SELECT started_at, completed_at, thread_id FROM thread_turns
                                  WHERE started_at<? AND completed_at>?''', (hi, lo))
            activity.peak = peak_threads((max(lo, a), min(hi, b), t) for a, b, t in times
                                         if t in activity.sessions)
        activity.native = bool(activity.days)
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


def session_role(meta):
    kind = role(meta.get('source'))
    if not kind or meta.get('thread_source') in ('guardian_review', 'memory_consolidation'):
        return None
    if meta.get('thread_source') == 'subagent':
        return 'subagent'
    return kind


def rollout_events(path, activity):
    wanted = [b'"session_meta"', b'"turn_context"', b'"token_usage_record"']
    if not activity.native:
        wanted.extend([b'"event_msg"', b'"response_item"', b'"compacted"'])
    with path.open('rb') as stream:
        for line in stream:
            prefix = line[:256]
            if not any(key in prefix for key in wanted):
                continue
            # Avoid materializing large tool outputs and images in the common format.
            if b'"type":"response_item"' in prefix and b'"function_call"' not in prefix and b'"custom_tool_call"' not in prefix:
                continue
            try:
                event = json.loads(line)
                data = event['payload']
                if not isinstance(data, dict):
                    raise ValueError('Missing event payload')
                yield event, data
            except (ValueError, KeyError, TypeError, RecursionError):
                activity.skipped += 1
                if b'"session_meta"' in prefix:
                    return


def read_rollout(path, activity):
    """Supplement native counts with token records, or use rollouts alone on older installs."""
    thread = path.stem
    born = None
    cutoff = 0
    streams = {'completed': [], 'legacy': []}
    kind, cwd, model = 'main', None, None
    calls = set()
    compact = set()
    for event, data in rollout_events(path, activity):
        try:
            typ = event['type']
            if typ == 'session_meta':
                kind = session_role(data)
                if not kind:
                    return
                cwd = data.get('cwd')
                thread = data.get('id') or thread
                if not isinstance(thread, str) or thread in activity.rollouts:
                    return
                activity.rollouts.add(thread)
                if data.get('forked_from_id') or kind == 'subagent':
                    cutoff = data.get('forked_from_ordinal_exclusive') or data.get('subagent_history_start_ordinal') or 0
                    if data.get('timestamp'):
                        born = local_time(data['timestamp'])
                continue
            if typ == 'turn_context':
                model = data.get('model')
                continue
            when = local_time(event['timestamp'])
            ordinal = event.get('ordinal')
            if when.year != activity.year or (born and when < born) or (ordinal is not None and ordinal < cutoff):
                continue
            if typ == 'token_usage_record':
                activity.token_record(data, data.get('model') or model)
            if activity.native:
                continue
            if kind == 'subagent':
                activity.subs.add(thread)
            if (typ == 'response_item' and data.get('type') in ('function_call', 'custom_tool_call')
                    and data.get('call_id')):
                calls.add(data['call_id'])
            if kind != 'main':
                continue
            if typ == 'compacted':
                compact.add(data.get('compaction_response_id') or event['timestamp'])
            message = input_id(data) if typ == 'event_msg' else None
            if message:
                key, iid = message
                phrase = phrase_id(data.get('item') or data) if activity.phrases_enabled else None
                streams[key].append((when, iid, phrase))
        except (ValueError, KeyError, TypeError, AttributeError, OverflowError, OSError):
            activity.skipped += 1
            if event.get('type') == 'session_meta':
                return
    # Prefer the fuller stream for sessions resumed across a format change.
    for when, iid, phrase in max(streams.values(), key=len):
        activity.add(when, thread, iid if isinstance(iid, str) else None, cwd, phrase)
    if calls:
        activity.ops[kind] += len(calls)
    if compact:
        activity.compactions[thread] += len(compact)


def collect(home, year, phrases=False):
    home = home.expanduser().resolve()
    try:
        activity = sqlite_activity(home, year, phrases)
    except sqlite3.Error:
        activity = None
    if not activity or not activity.native:
        activity = Activity(year, phrases)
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
    return activity, 'sqlite' if activity.native else 'jsonl'


def demo(year, phrases=False):
    rng = random.Random(42)
    activity = Activity(year, phrases)
    day = datetime(year, 1, 5)
    while day.year == year:
        if rng.random() < (0.66 if day.weekday() < 5 else 0.83):
            for i in range(rng.randint(1, 5)):
                hour = rng.choice([0, 1, 2, 9, 11, 13, 15, 17, 18, 19, 20, 21, 22, 23])
                for _ in range(rng.randint(2, 25)):
                    activity.add(day.replace(hour=hour), (day, i))
        day += timedelta(days=1)
    activity.ops.update({'main': 142512, 'subagent': 71248})
    activity.subs.update(range(1142))
    activity.peak = 6
    activity.projects.update(range(19))
    activity.compactions.update({i: i % 9 + 1 for i in range(86)})
    for model, repeats in [('gpt-5.4', 15_000), ('gpt-5.3-codex', 5000)]:
        counts = {'input_tokens': 162500, 'cached_input_tokens': 151125,
                  'output_tokens': 4250, 'reasoning_output_tokens': 1750}
        activity.models[model] = repeats
        activity.usage.update({k: v * repeats for k, v in counts.items()})
        activity.price(model, counts, repeats)
    if phrases:
        activity.phrases.update({'.': 152, 'ok': 97, 'go': 64})
    return activity


# Five columns per glyph, seven bits per column (least significant bit at the top).
# Embedded pixel lettering keeps PNG output identical without fonts or a graphics stack.
FONT = {
    ' ': '0000000000', '.': '0000600000', ':': '0000360000', '/': '6010080403',
    '-': '0808080808', '+': '08083e0808', '_': '4040404040', '>': '0041221408',
    '$': '242a7f2a12', '<': '0814224100', ',': '0040300000',
    '?': '0201510906', '%': '6313086463', '#': '147f147f14', '!': '00005f0000',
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
    if demo_mode:
        p.text(61, 71, 'DEMO', 3, PINK)
    p.text(1020, 64, stats['year'], 5, LIME, 'right')
    p.text(540, 1260, 'GITHUB.COM/LANCETNIK/CODEX-WRAPPED', 3, '9386bb', 'center')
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


def number(p, x, value, label):
    size = min(11, 288 // (6 * len(str(value)) - 1))
    p.text(x, 862-7*size, value, size, PAPER, 'center')
    p.text(x, 898, label, 4, LILAC, 'center')


def cover(a, s, ru, demo_mode):
    p = frame(s, demo_mode)
    mascot(p, s['messages'])
    title = badge(s, ru)[0]
    size = min(13, 960 // (len(title)*6 - 1))
    p.text(540, 570, title, size, LIME, 'center')
    labels = ('СООБЩЕНИЙ', 'ЧАТОВ', 'ДНЕЙ') if ru else ('MESSAGES', 'CHATS', 'DAYS')
    number(p, 214, s['messages'], labels[0])
    number(p, 540, s['sessions'], labels[1])
    number(p, 866, s['active_days'], labels[2])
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
        p.box(65 + ((day - start).days // 7)*18, 1040 + day.weekday()*18, 15, 15, color)
    return p


def chart(p, top, values, names, step):
    width = 960 // len(values)
    peak = max(values)
    for i, value in enumerate(values):
        x = 60 + i * width
        h = max(6, int(232 * value / peak))
        p.box(x, top+232-h, width-9, h, LIME if value == peak else PURPLE if value else PANEL)
        if i % step == 0:
            p.text(x + (width-9)//2, top+265, names[i], 4, LILAC, 'center')


def rhythm(s, ru, demo_mode):
    p = frame(s, demo_mode)
    p.text(540, 210, f"{s['peak_hour']:02}:00", 21, LIME, 'center')
    p.text(540, 402, 'ПИК СООБЩЕНИЙ' if ru else 'PEAK HOUR', 5, PAPER, 'center')
    chart(p, 519, s['hours'], [f'{h:02}' for h in range(24)], 3)
    names = 'ПН ВТ СР ЧТ ПТ СБ ВС' if ru else 'MON TUE WED THU FRI SAT SUN'
    chart(p, 871, s['weekdays_mon_sun'], names.split(), 1)
    return p


def fmt(value):
    return f'{value:,}'.replace(',', ' ') if isinstance(value, int) else str(value)


def metric_card(s, value, headline, rows, color=LIME, fraction=None):
    p = frame(s, s['source'] == 'demo')
    value = fmt(value)
    size = min(31, 940 // (len(value)*6-1))
    p.text(540, 338-size*7//2, value, size, color, 'center')
    p.text(540, 510, headline, min(8, 940 // (len(headline)*6-1)), PAPER, 'center')
    if fraction is not None:
        n = round(fraction * 48)
        for i in range(48):
            p.box(64 + i*20, 659, 14, 54, color if i < n else PANEL)
    entries = [(k, fmt(v)) for k, v in rows if v is not None]
    for i, (name, amount) in enumerate(entries):
        y = 942 + 128*i - 64*(len(entries)-1)
        p.text(65, y+7, name, min(5, 570 // (len(name)*6-1)), LILAC)
        p.text(1015, y, amount, min(7, 358 // (len(amount)*6-1)), PAPER, 'right')
    return p


def daily_label(count, ru):
    if not ru:
        return 'MESSAGE IN ONE DAY' if count == 1 else 'MESSAGES IN ONE DAY'
    if not 11 <= count % 100 <= 14:
        if count % 10 == 1:
            return 'СООБЩЕНИЕ ЗА ДЕНЬ'
        if count % 10 in (2, 3, 4):
            return 'СООБЩЕНИЯ ЗА ДЕНЬ'
    return 'СООБЩЕНИЙ ЗА ДЕНЬ'


def record_card(s, ru):
    p = frame(s, s['source'] == 'demo')
    day = date.fromisoformat(s['peak_date'])
    if ru:
        months = ('ЯНВАРЯ', 'ФЕВРАЛЯ', 'МАРТА', 'АПРЕЛЯ', 'МАЯ', 'ИЮНЯ', 'ИЮЛЯ', 'АВГУСТА',
                  'СЕНТЯБРЯ', 'ОКТЯБРЯ', 'НОЯБРЯ', 'ДЕКАБРЯ')
        weekdays = ('ПОНЕДЕЛЬНИК', 'ВТОРНИК', 'СРЕДА', 'ЧЕТВЕРГ', 'ПЯТНИЦА', 'СУББОТА', 'ВОСКРЕСЕНЬЕ')
        label = f'{day.day} {months[day.month-1]}'
    else:
        months = ('JANUARY', 'FEBRUARY', 'MARCH', 'APRIL', 'MAY', 'JUNE', 'JULY', 'AUGUST',
                  'SEPTEMBER', 'OCTOBER', 'NOVEMBER', 'DECEMBER')
        weekdays = ('MONDAY', 'TUESDAY', 'WEDNESDAY', 'THURSDAY', 'FRIDAY', 'SATURDAY', 'SUNDAY')
        label = f'{months[day.month-1]} {day.day}'
    p.text(540, 151, weekdays[day.weekday()], 6, LILAC, 'center')
    p.text(540, 236, label, 12, PAPER, 'center')
    peak = s['peak_messages']
    p.text(540, 400, peak, min(27, 940 // (6*len(str(peak))-1)), LIME, 'center')
    p.text(540, 640, daily_label(peak, ru), 6, PAPER, 'center')
    p.text(540, 791, 'НЕДЕЛЯ РЕКОРДА' if ru else 'RECORD WEEK', 4, LILAC, 'center')
    names = ('ПН ВТ СР ЧТ ПТ СБ ВС' if ru else 'MON TUE WED THU FRI SAT SUN').split()
    for i, count in enumerate(s['peak_week_mon_sun']):
        center = 126 + 138*i
        selected = i == day.weekday()
        accent = LIME if selected else LILAC
        p.text(center, 1146, names[i], 4, accent, 'center')
        if count is None:
            p.text(center, 1081, '-', 4, PANEL, 'center')
            continue
        h = max(4, round(202 * count / peak))
        p.box(center-57, 1114-h, 114, h, LIME if selected else PURPLE)
        p.text(center, 1065-h, count, min(4, 116 // (6*len(str(count))-1)), accent, 'center')
    return p


def usd(value):
    if value < .01:
        return '<$0.01'
    return f'${value:,.2f}'.replace(',', ' ')


def token_card(s, ru):
    u = s['tokens']
    total = u['input_tokens'] + u['output_tokens']
    cache = u['cached_input_tokens'] / u['input_tokens'] if u['input_tokens'] else None
    rows = [('ВХОД' if ru else 'INPUT', u['input_tokens']), ('ВЫХОД' if ru else 'OUTPUT', u['output_tokens']),
            ('ВХОД ИЗ КЕША' if ru else 'CACHED INPUT', f'{cache:.1%}' if cache is not None else None)]
    estimate = s['api_equivalent']
    if not estimate:
        return metric_card(s, total, 'УЧТЕНО ТОКЕНОВ' if ru else 'RECORDED TOKENS', rows, LILAC, cache)
    p = frame(s, s['source'] == 'demo')
    amount = estimate['standard_usd']
    main = usd(amount) if amount < 100 else f'${amount:,.0f}'
    p.text(540, 210, main, min(24, 940 // (6*len(main)-1)), LIME, 'center')
    p.text(540, 433, 'ЭКВИВАЛЕНТ ПО API' if ru else 'API EQUIVALENT', 7, PAPER, 'center')
    if estimate['unpriced_tokens']:
        percent = min(99.9, estimate['priced_tokens'] * 100 / total)
        share = '<0.1%' if percent < .1 else f'{percent:.1f}%'
        note = f'ОЦЕНЕНО {share} ТОКЕНОВ' if ru else f'{share} OF TOKENS PRICED'
        p.text(540, 531, note, 5, PINK, 'center')
    p.text(540, 664, fmt(total), min(10, 940 // (6*len(fmt(total))-1)), LILAC, 'center')
    p.text(540, 774, 'ВСЕГО ТОКЕНОВ' if ru else 'TOTAL TOKENS', 4, PAPER, 'center')
    for i, (name, value) in enumerate(rows):
        if value is not None:
            p.text(65, 900 + 112*i, name, 5, LILAC)
            p.text(1015, 900 + 112*i, fmt(value), min(6, 525 // (6*len(fmt(value))-1)), PAPER, 'right')
    return p


def deck(a, s, ru):
    def t(en, rus):
        return rus if ru else en

    demo_mode = s['source'] == 'demo'
    yield 'wrapped', cover(a, s, ru, demo_mode)
    yield 'rhythm', rhythm(s, ru, demo_mode)
    ratio = s['weekend'] / s['messages']
    yield 'weekend', metric_card(s, f'{ratio:.0%}', t('WEEKEND MESSAGES', 'СООБЩЕНИЙ В ВЫХОДНЫЕ'), [
        (t('SAT + SUN', 'СБ + ВС'), s['weekend']), (t('00-06H', 'С 00 ДО 06'), s['night_00_06']),
        (t('DAY STREAK', 'ДНЕЙ ПОДРЯД'), s['longest_streak'])], PINK, ratio)
    yield 'record', record_card(s, ru)
    if s['subagent_chats']:
        yield 'agents', metric_card(s, s['subagent_chats'], t('SUBAGENT CHATS', 'СЕССИЙ СУБАГЕНТОВ'), [
            (t('MY CHATS', 'МОИХ ЧАТОВ'), s['sessions']), (t('WORKSPACES', 'РАБОЧИХ ПАПОК'), s['workspaces']),
            (t('PARALLEL CHATS', 'ЧАТОВ ПАРАЛЛЕЛЬНО'), s['peak_parallel_chats'])], LILAC)
    if s['tool_calls']:
        calls = s['tool_calls']
        total = sum(calls.values())
        yield 'tools', metric_card(s, total, t('TOOL OPERATIONS', 'ОПЕРАЦИЙ'), [
            ('CODEX', calls.get('main')), (t('SUBAGENTS', 'СУБАГЕНТЫ'), calls.get('subagent')),
            (t('PER MESSAGE', 'НА СООБЩЕНИЕ'), f"{total/s['messages']:.1f}")], LIME, calls.get('main', 0)/total)
    if s['main_compactions']:
        yield 'context', metric_card(s, s['main_compactions'], t('CONTEXT COMPACTIONS', 'СЖАТИЙ КОНТЕКСТА'), [
            (t('MAX IN ONE CHAT', 'МАКСИМУМ В ЧАТЕ'), s['max_compactions_in_chat']),
            (t('MY CHATS', 'МОИХ ЧАТОВ'), s['sessions'])], PINK)
    if s['tokens']:
        yield 'tokens', token_card(s, ru)
    if s['phrases']:
        favorite, *rest = s['phrases'].items()
        label = t('JUST A DOT', 'ВСЕГО ОДНА ТОЧКА') if favorite[0] == '.' else favorite[0].upper()
        yield 'phrases', metric_card(s, label, f'{favorite[1]}X', [(k.upper(), f'{v}X') for k, v in rest[:3]], PINK)


def roast(s, ru):
    n, chats, hour = s['messages'], s['sessions'], s['peak_hour']
    if s['phrases'] and s['phrases'].get('.'):
        count = s['phrases']['.']
        return (f'Сообщений из одной точки: {count}. Вот что значит довести промпт-инжиниринг до минимализма.' if ru else
                f'You sent a single period {count} times. Prompt engineering has reached its theoretical minimum.')
    if s['weekend'] / n >= .35:
        return (f'В выходные ты отправил {s["weekend"]} из {n} сообщений. Хорошо, что хоть у календаря пятидневка.' if ru else
                f'{s["weekend"]} of your {n} messages landed on weekends. At least the calendar gets two days off.')
    if s['night_00_06'] / n >= .18:
        return (f'С полуночи до шести утра ты отправил {s["night_00_06"]} сообщений. Хорошо, что у Codex нет режима «Не беспокоить».' if ru else
                f'{s["night_00_06"]} messages between midnight and 6 AM. Good thing Codex has no Do Not Disturb button.')
    if s['longest_streak'] >= 7:
        return (f'Дней с Codex подряд: {s["longest_streak"]}. У некоторых закваска получает меньше внимания.' if ru else
                f'{s["longest_streak"]} days in a row with Codex. Some sourdough starters get less attention.')
    if chats >= 10:
        return (f'Чатов: {chats}. Где-нибудь среди них наверняка есть тот самый «быстрый вопрос».' if ru else
                f'{chats} chats. Somewhere in there, a quick question is still going strong.')
    return (f'Пик сообщений в {hour:02}:00. На это время у Codex теперь стоит напоминание «собраться».' if ru else
            f'Peak hour: {hour:02}:00. Codex has a recurring calendar event called “Brace yourself”.')


def report(s, cards, ru):
    def t(en, rus):
        return rus if ru else en

    labels = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'] if not ru else ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс']
    heat = '<span></span>' + ''.join(f'<small>{i:02}</small>' for i in range(24))
    high = max(max(row) for row in s['weekday_hours'])
    for d, row in enumerate(s['weekday_hours']):
        heat += f'<b>{labels[d]}</b>'
        for h, n in enumerate(row):
            intensity = round(math.sqrt(n/high)*100)
            heat += f'<i title="{labels[d]} {h:02}:00 — {n}" style="--i:{intensity}%"></i>'
    metrics = [
        (t('Messages', 'Сообщений'), s['messages']), (t('Chats', 'Чатов'), s['sessions']),
        (t('Active days', 'Активных дней'), s['active_days']), (t('Longest streak, days', 'Дней подряд'), s['longest_streak']),
        (t('Longest gap, full days', 'Дней без сообщений подряд'), s['longest_quiet_days']),
        (t('Most messages in a chat', 'Рекорд сообщений в чате'), s['max_messages_in_chat']),
        (t('Workspaces', 'Рабочих папок'), s['workspaces']), (t('Subagent chats', 'Сессий субагентов'), s['subagent_chats']),
        (t('Concurrent chats, at least', 'Чатов параллельно, минимум'), s['peak_parallel_chats']),
        (t('Main compactions', 'Сжатий основного агента'), s['main_compactions']),
        (t('Weekend messages', 'В выходные'), s['weekend']), (t('Midnight to 06:00', 'С полуночи до 06:00'), s['night_00_06'])]
    if s['tool_calls']:
        metrics.extend([(t('Main operations', 'Операций Codex'), s['tool_calls'].get('main')),
                        (t('Subagent operations', 'Операций субагентов'), s['tool_calls'].get('subagent'))])
    if s['tokens']:
        u = s['tokens']
        metrics.extend([(t('Input tokens', 'Входных токенов'), u['input_tokens']),
                        (t('Of which cached', 'Из них в кеше'), u['cached_input_tokens']),
                        (t('Output tokens', 'Выходных токенов'), u['output_tokens']),
                        (t('Of which reasoning', 'Из них на рассуждения'), u['reasoning_output_tokens'])])
        metrics.extend((t('Responses: ', 'Ответов: ')+k, v) for k, v in s['model_responses'].items())
    estimate = s['api_equivalent']
    if estimate:
        metrics.append((t('API equivalent, Standard', 'Эквивалент по API, Standard'), usd(estimate['standard_usd'])))
        if estimate['unpriced_tokens']:
            metrics.append((t('Tokens without a rate', 'Токенов без тарифа'), estimate['unpriced_tokens']))
        metrics.extend((k + ' / API', usd(v)) for k, v in estimate['usd_by_model'].items())
    if s['phrases']:
        metrics.extend((f'«{k}»', v) for k, v in s['phrases'].items())
    tiles = ''.join(f'<div><strong>{fmt(v)}</strong>{escape(k)}</div>' for k, v in metrics if v is not None)
    months = ''.join(f'<div><small>{fmt(v)}</small><i style="height:{round(115*v/max(s["months"]))}px"></i>'
                     f'<small>{i:02}</small></div>' for i, v in enumerate(s['months'], 1))
    images = []
    for name, data in cards.items():
        url = 'data:image/png;base64,' + base64.b64encode(data).decode('ascii')
        images.append(f'<a href="{url}" download="{name}.png"><img src="{url}" alt="{name}" width="1080" height="1350"></a>')
    gallery = ''.join(images)
    notes = t('Local time. Dates show observed messages, not guaranteed coverage. Missing metrics are omitted. '
              'Tokens cover recorded responses only. Operations include attempts and waits, not completed tasks. '
              'Concurrency uses overlapping completed turns, not hours worked.',
              'Местное время. Даты — от первого до последнего найденного сообщения. История может быть неполной. '
              'Недоступные метрики пропущены. Токены — только по ответам с данными о расходе. '
              'Операции включают попытки и ожидания. Параллельность — пересечение завершённых ходов, не часы работы.')
    if estimate:
        notes += t(' API equivalent: estimated Standard text rates, not a bill. Unpriced models excluded.',
                   ' Эквивалент по API — оценка токенов по тарифу Standard, не счёт. Модели без цены исключены.')
        notes += f' <a href="https://developers.openai.com/api/docs/pricing">OpenAI · {RATE_DATE}</a>'
    lang = 'ru' if ru else 'en'
    return f'''<!doctype html><html lang="{lang}"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'; base-uri 'none'">
<title>Codex Wrapped {s['year']}</title><style>
*{{box-sizing:border-box}}body{{margin:0 auto;padding:5vw;max-width:1220px;background:#14112d;color:#fff4d8;font:16px/1.5 system-ui}}
header,small,footer{{color:#b9a5ff}}header{{font:bold 17px monospace}}h1{{font:900 clamp(34px,7vw,85px)/1 system-ui;margin:.6em 0;color:#c0ff58}}
h2{{margin:2em 0 .65em}}article{{font-size:clamp(18px,2.4vw,27px);border-left:5px solid #ff81b7;padding-left:1em;margin:1.6em 0}}
section,nav{{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(150px,40%),1fr));gap:10px}}
section div{{background:#282249;padding:16px;border-radius:12px;color:#cfc2ff;font-size:14px;overflow-wrap:anywhere}}
strong{{display:block;font:700 clamp(17px,2vw,24px)/1.6 monospace;color:#fff4d8}}
.heat{{display:grid;grid-template-columns:2em repeat(24,1fr);gap:3px;align-items:center;text-align:center;min-width:610px}}
.heat i{{aspect-ratio:1.2;background:color-mix(in srgb,#c0ff58 var(--i),#2a224e);border-radius:3px}}
.scroll{{overflow-x:auto}}.months{{display:flex;gap:8px;align-items:end;min-width:620px;text-align:center}}
.months div{{flex:1}}.months i{{display:block;background:#9674ff;margin:6px 0}}
nav{{grid-template-columns:repeat(auto-fit,minmax(min(280px,100%),1fr));gap:20px}}img{{display:block;width:100%;height:auto;border-radius:16px;border:1px solid #453972}}
a{{color:#c0ff58}}footer{{margin-top:42px;font-size:14px}}</style>
<header>{s['year']} {' / DEMO' if s['source']=='demo' else ''}</header><h1>{s['title']}</h1>
{s['first']} — {s['last']}<article>{escape(roast(s, ru))}</article><section>{tiles}</section>
<h2>{t('Messages by local hour', 'Сообщения по часам')}</h2><div class="scroll"><div class="heat">{heat}</div></div>
<h2>{t('Messages by month', 'Сообщения по месяцам')}</h2><div class="scroll"><div class="months">{months}</div></div>
<h2>{t('Choose a card to save', 'Нажми на карточку, чтобы сохранить PNG')}</h2><nav>{gallery}</nav>
<footer>{notes}<p>{s['source']} · {t('Skipped records or files', 'Пропущено записей или файлов')}: {s['skipped_records_or_files']}</p>
<a href="https://github.com/Lancetnik/codex-wrapped#{'ru' if ru else 'english'}">github.com/Lancetnik/codex-wrapped</a></footer></html>'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--year', type=int, default=date.today().year)
    parser.add_argument('--lang', choices=('ru', 'en'), default='en')
    parser.add_argument('--home', type=Path, default=os.getenv('CODEX_HOME') or Path.home() / '.codex')
    parser.add_argument('--demo', action='store_true', help='Use synthetic events instead of local history')
    parser.add_argument('--phrases', action='store_true', help='Count exact matches to a fixed list of short phrases locally')
    args = parser.parse_args()
    if not 2025 <= args.year <= 2099:
        parser.error('Choose a year from 2025 to 2099.')
    ru = args.lang == 'ru'
    a, source = (demo(args.year, args.phrases), 'demo') if args.demo else collect(args.home, args.year, args.phrases)
    if not a.days:
        parser.error('Нет сообщений за этот год. Проверьте CODEX_HOME и доступ к истории.' if ru else
                     'No messages found for this year. Check CODEX_HOME and local history access.')
    stats = a.summary()
    stats['source'] = source
    stats['title'] = badge(stats, ru)[0]
    cards = {name: card.png() for name, card in deck(a, stats, ru)}
    stats['cards'] = [name + '.png' for name in cards]
    out = Path(tempfile.mkdtemp(prefix=f'codex-wrapped-{args.year}-', dir='.'))
    for name, data in cards.items():
        (out / f'{name}.png').write_bytes(data)
    (out / 'index.html').write_text(report(stats, cards, ru), encoding='utf-8')
    (out / 'summary.json').write_text(json.dumps(stats, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(out.name)


if __name__ == '__main__':
    main()
