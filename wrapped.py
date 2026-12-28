#!/usr/bin/env python3
"""Vibe Wrapped: local history to an offline report and a deck of PNGs. Python 3.9+."""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import math
import os
import random
import re
import sqlite3
import struct
import sys
import tempfile
import zlib
from collections import Counter
from contextlib import closing, suppress
from datetime import date, datetime, timedelta
from html import escape
from itertools import chain
from pathlib import Path
from urllib.parse import unquote, urlsplit

TOOLS = {'commandExecution', 'fileChange', 'webSearch', 'imageView', 'mcpToolCall',
         'collabAgentToolCall', 'sleep'}
PHRASES = {'да', 'нет', 'ок', 'давай', 'продолжай', 'продолжи', 'что там', 'ну что',
           'спасибо', 'го', 'дальше', 'yes', 'no', 'ok', 'thanks', 'continue', 'go', 'go on', '.', '?'}
# https://developers.openai.com/api/docs/pricing — Standard text, USD per million.
# (uncached input, cached input, output); second tuple only above 272k input.
RATE_DATE = '2026-12-27'
CLAUDE_RATE_DATE = '2026-12-28'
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
    # https://platform.claude.com/docs/en/about-claude/pricing — second tuple only above 100k input.
    'claude-fable-5-2': ((8, .20, 40),),
    'claude-mythos-5-2': ((8, .20, 40),),
    'claude-fable-5-1': ((10, .25, 50),),
    'claude-mythos-5-1': ((10, .25, 50),),
    'claude-fable-5': ((10, 1, 50),),
    'claude-mythos-5': ((10, 1, 50),),
    'claude-opus-5-6': ((4, .20, 20),),
    'claude-opus-5-5': ((4, .20, 20),),
    'claude-opus-5': ((5, .50, 25),),
    'claude-opus-4-8': ((5, .50, 25),),
    'claude-opus-4-7': ((5, .50, 25),),
    'claude-opus-4-6': ((5, .50, 25),),
    'claude-opus-4-5': ((5, .50, 25),),
    'claude-opus-4-1': ((15, 1.50, 75),),
    'claude-opus-4': ((15, 1.50, 75),),
    'claude-sonnet-5-6': ((2, .10, 10),),
    'claude-sonnet-5-5': ((2, .10, 10),),
    'claude-sonnet-5': ((2, .20, 10),),
    'claude-sonnet-4-6': ((3, .30, 15),),
    'claude-sonnet-4-5': ((3, .30, 15),),
    'claude-sonnet-4': ((3, .30, 15),),
    'claude-haiku-5-5': ((.10, .01, .50), (.50, .05, 2.50)),
    'claude-haiku-4-5': ((1, .10, 5),),
}
MODELS = set(RATES) | {'gpt-5', 'gpt-5-codex', 'gpt-5.1-codex', 'gpt-5.1-codex-max', 'gpt-5.2-codex', 'gpt-6'}


def api_cost(model, inputs, cached, outputs, writes=(0, 0)):
    """Inputs include Claude cache writes: 5-minute ones cost 1.25x the input rate, 1-hour ones 2x."""
    rates = RATES.get(model)
    if not rates:
        return None
    fresh, hit, generated = rates[-1] if inputs > (100_000 if model.startswith('claude-') else 272_000) else rates[0]
    short, long = writes
    return ((inputs - cached + .25 * short + long) * fresh + cached * hit + outputs * generated) / 1_000_000


# Whole words only. Limit prefixes so «страхуй» and «употреблять» stay out.
# language_stats folds ё to е before matching.
SWEAR_WORD = re.compile(r'''
    \b(?:
        бля(?:ть|д[а-я]*)?
      | д[оа]лб[оа]еб[а-я]*
      | (?:на|за|вы|про|от|до|подъ?|разъ|объ|съ|въ|у|по|пере|надо)?еб(?:[аеилну][а-я]*)?
      | (?:за|на|по|о|а|ни|не|до|от|в)?ху[йяюе][а-я]*
      | (?:за|на|по|о|от|до|с|рас|про|вы)?пизд[а-я]* | пздц
      | (?:мудак|мудач|мудил|пид[оа]р|г[ао]ндон|ублюд|гнид|мраз)[а-я]*
      | сук(?:а|и|у|ой|ам|ами|ах)
      | fuck(?:ing|ed|s|er)? | shit(?:ty)? | bullshit
    )\b
''', re.VERBOSE)


def language_stats(content):
    """Reduce a user message immediately to a fixed phrase ID and one boolean."""
    if isinstance(content, dict):
        content = content.get('content', content.get('message', content.get('text')))
    if isinstance(content, list):
        content = ' '.join(x['text'] for x in content if isinstance(x, dict) and isinstance(x.get('text'), str))
    if not isinstance(content, str) or not content.strip():
        return None
    phrase = ' '.join(content.lower().split()) if len(content) <= 40 else ''
    if phrase not in ('.', '?'):
        phrase = phrase.rstrip('.!?')
    text = re.sub(r'```[\s\S]*?```|`[^`\n]*`|https?://\S+|^[ \t]*>.*$', ' ', content, flags=re.MULTILINE)
    hit = bool(SWEAR_WORD.search(text.lower().replace('ё', 'е')))
    return (phrase if phrase in PHRASES else None, hit)


def swear_rate(checked, flagged):
    if not checked:
        return None
    return {'checked': checked, 'flagged': flagged, 'percent': round(100*flagged/checked, 3)}


def rate_label(stat):
    if stat['flagged'] and stat['percent'] < .01:
        return '<0.01%'
    return f"{stat['percent']:.2f}".rstrip('0').rstrip('.') + '%'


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


def project_key(raw):
    """Normalize recorded local roots in memory. Never follow paths supplied by logs."""
    if not isinstance(raw, str) or not raw or '\0' in raw:
        return None
    if raw.startswith('file:'):
        try:
            uri = urlsplit(raw)
        except ValueError:
            return None
        if uri.netloc not in ('', 'localhost'):
            return None
        raw = unquote(uri.path)
        if os.name == 'nt' and re.match(r'^/[a-zA-Z]:', raw):
            raw = raw[1:]
    path = os.path.normcase(os.path.normpath(raw))
    if not os.path.isabs(path) or path in (os.path.dirname(path), os.path.normcase(str(Path.home()))):
        return None
    return path


def main_folder(path):
    """Claude Code keeps worktrees in <repository>/.claude/worktrees/."""
    return project_key(path.partition(os.sep.join(('', '.claude', 'worktrees', '')))[0]) or path


def origin_key(raw):
    """One key per remote, over SSH or HTTPS and without credentials. Never leaves memory, like paths."""
    local = project_key(raw)
    if local or not isinstance(raw, str):
        return local
    match = re.match(r'\w+://(?:[^@/]+@)?([^/:]+)(?::\d+)?/+(.+)', raw) or re.match(r'(?:[^@/]+@)?([^/:.][^/:]*):(?!//)/*(.+)', raw)
    return re.sub(r'(?:\.git)?/*$', '', '/'.join(match.groups())).lower() if match else None


class Activity:
    def __init__(self, year):
        self.year = year
        self.days = Counter()
        self.hours = Counter()
        self.sessions = Counter()
        self.timeline = {}
        self.seen = set()
        self.skipped = 0
        self.heat = Counter()
        self.project_by_session = {}
        self.origins = {}
        self.subs = set()
        self.ops = Counter()
        self.compactions = Counter()
        self.peak: int | None = None
        self.checked = self.flagged = 0
        self.phrases = Counter()
        self.usage = Counter()
        self.models = Counter()
        self.priced_tokens = 0
        self.costs = Counter()
        self.responses = set()
        self.rollouts = set()
        self.thread_tokens = {}
        self.excluded_threads = set()
        self.native = False
        self.sources = {}
        self.unavailable = []

    def add_origin(self, cwd, url):
        path, origin = project_key(cwd), origin_key(url)
        if path and origin:
            self.origins[main_folder(path)] = origin

    def add_checkout(self, cwd, main):
        """A worktree, clone or subfolder of a repository whose main folder is known."""
        path, main = project_key(cwd), project_key(main)
        if path and main and main_folder(path) != main:
            origin = self.origins.setdefault(main_folder(path), main)
            if origin != main:
                self.origins.setdefault(main, origin)

    def project_id(self, path, known):
        """A folder hidden inside a known project, like .worktrees or .tmp, belongs to that project."""
        parts = path.split(os.sep)
        outer = (os.sep.join(parts[:i]) for i, part in enumerate(parts) if part.startswith('.'))
        path = next((folder for folder in outer if folder in known), path)
        path = self.origins.get(path, path)
        return self.origins.get(path, path)  # A checkout leads to the main folder, which can have a remote.

    def project_counts(self):
        folders = {main_folder(path) for path in self.project_by_session.values()}
        known = folders.union(self.origins, self.origins.values())
        return {'projects': len({self.project_id(path, known) for path in folders}) or None,
                'sessions_with_project': len(self.project_by_session)}

    def merge(self, name, part):
        for counter in ('days', 'hours', 'heat', 'usage', 'models', 'costs'):
            getattr(self, counter).update(getattr(part, counter))
        self.sessions.update({(name, tid): n for tid, n in part.sessions.items()})
        self.timeline.update({(name, tid): events for tid, events in part.timeline.items()})
        self.project_by_session.update({(name, tid): key for tid, key in part.project_by_session.items()})
        self.priced_tokens += part.priced_tokens
        self.responses.update(part.responses)
        self.checked += part.checked
        self.flagged += part.flagged
        self.phrases.update(part.phrases)
        if name == 'Codex':
            self.subs, self.ops = part.subs, part.ops
            self.compactions, self.peak = part.compactions, part.peak

    def add(self, when, thread, identifier=None, cwd=None, language=None):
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
        if thread not in self.project_by_session:
            project = project_key(cwd)
            if project:
                self.project_by_session[thread] = project
        phrase = None
        if language is not None:
            phrase, hit = language
            self.checked += 1
            self.flagged += int(hit)
            if phrase in PHRASES:
                self.phrases[phrase] += 1
        signoff = phrase if phrase in ('.', 'спасибо', 'thanks') else None
        self.timeline.setdefault(thread, []).append((when, signoff))

    def roast_material(self):
        # Files and SQLite keys need not be chronological. Only strictly later
        # user messages in this same source and chat count as a follow-up.
        followups = {}
        nights = set()
        for events in self.timeline.values():
            ordered = sorted(events, key=lambda e: e[0], reverse=True)
            later = previous = None
            remaining = 0
            for i, (when, phrase) in enumerate(ordered):
                if previous != when:
                    later, previous, remaining = previous, when, i
                if later and when.date() != later.date() and later - when <= timedelta(hours=1):
                    nights.add(when.date())
                if phrase:
                    counts = followups.setdefault(phrase, {'sent': 0, 'followed_up': 0, 'within_5_min': 0,
                                                            'max_later_messages': 0})
                    counts['sent'] += 1
                    if later:
                        counts['followed_up'] += 1
                        counts['within_5_min'] += int(later - when <= timedelta(minutes=5))
                        counts['max_later_messages'] = max(counts['max_later_messages'], remaining)
        return {'same_chat_user_followups': followups, 'nights_crossing_midnight_same_chat_within_1h': len(nights),
                'single_message_chats': sum(count == 1 for count in self.sessions.values()),
                'messages_06_to_noon': sum(self.hours[h] for h in range(6, 12))}

    def token_record(self, payload, model, writes=(0, 0)):
        """Return whether a response is covered, including copies already counted."""
        rid = payload.get('response_id')
        usage = payload.get('usage')
        if not isinstance(rid, str) or not rid:
            return False
        if rid in self.responses:
            return True
        if not isinstance(usage, dict):
            return False
        counts = {k: usage.get(k, 0) for k in ('input_tokens', 'cached_input_tokens',
                                                'output_tokens', 'reasoning_output_tokens')}
        if not all(type(v) is int and 0 <= v < 10**12 for v in counts.values()):
            return False
        if (counts['cached_input_tokens'] > counts['input_tokens'] or
                counts['reasoning_output_tokens'] > counts['output_tokens'] or not any(counts.values())):
            return False
        self.responses.add(rid)
        self.usage.update(counts)
        model = re.sub(r'-\d{8}$', '', model) if isinstance(model, str) else None
        model = model if model in MODELS else 'other'
        self.models[model] += 1
        self.price(model, counts, writes=writes)
        return True

    def total_tokens(self):
        return self.usage['input_tokens'] + self.usage['output_tokens'] + self.usage['unsplit_tokens']

    def price(self, model, counts, times=1, writes=(0, 0)):
        inputs, outputs = counts['input_tokens'], counts['output_tokens']
        amount = api_cost(model, inputs, counts['cached_input_tokens'], outputs, writes)
        if amount is not None:
            self.priced_tokens += (inputs + outputs) * times
            self.costs[model] += amount * times

    def estimate(self):
        if not self.priced_tokens:
            return None
        return {'standard_usd': round(sum(self.costs.values()), 8), 'rate_date': RATE_DATE,
                'claude_rate_date': CLAUDE_RATE_DATE,
                'priced_tokens': self.priced_tokens,
                'unpriced_tokens': self.total_tokens() - self.priced_tokens,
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
            'sources': self.sources, 'unavailable': self.unavailable,
            'swearing': swear_rate(self.checked, self.flagged),
            'roast_material': self.roast_material(),
            'codex_only_metrics': ['peak_parallel_chats', 'subagent_chats', 'tool_calls',
                                   'main_compactions', 'max_compactions_in_chat'],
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
            **self.project_counts(), 'peak_parallel_chats': self.peak,
            'subagent_chats': len(self.subs) or None,
            'tool_calls': dict(self.ops) or None,
            'main_compactions': sum(self.compactions.values()) or None,
            'max_compactions_in_chat': max(self.compactions.values(), default=None),
            'tokens': dict(self.usage) or None, 'model_responses': dict(self.models) or None,
            'phrases': dict(self.phrases.most_common()) or None,
        }


def role(source, thread_source=None):
    if thread_source in ('internal', 'guardian_review', 'memory_consolidation'):
        return None
    if isinstance(source, str) and source.lstrip().startswith(('{', '"')):
        try:
            source = json.loads(source)
        except ValueError:
            return None
    if isinstance(source, dict):
        sub = source.get('subagent')
        if 'internal' in source or sub == 'guardian' or (isinstance(sub, dict) and sub.get('other') == 'guardian'):
            return None
        return 'subagent' if sub is not None or thread_source == 'subagent' else 'main'
    if source in ('internal', 'guardian_review', 'memory_consolidation'):
        return None
    return 'subagent' if source == 'subagent' or thread_source == 'subagent' else 'main'


def latest(home, prefix):
    versions = {int(p.stem[len(prefix):]): p for p in home.glob(prefix + '*.sqlite')
                if p.stem[len(prefix):].isdigit() and not p.is_symlink() and p.is_file()}
    return versions[max(versions)] if versions else None


def epoch_ms(ms, seconds):
    if isinstance(ms, (int, float)):
        return ms
    if isinstance(seconds, (int, float)):
        return seconds * 1000
    return None


def sqlite_activity(home, year):
    """Request content only for user messages, not commands or model replies."""
    activity = Activity(year)
    state, history = latest(home, 'state_'), latest(home, 'thread_history_')
    if not state or not history:
        return activity
    start, end = [int(datetime(y, 1, 1).timestamp()) * 1000 for y in (year, year + 1)]
    undated_tokens = {}
    with closing(sqlite3.connect(state.as_uri() + '?mode=ro', uri=True)) as db:
        db.execute('PRAGMA trusted_schema=OFF')
        fields = {r[1] for r in db.execute('PRAGMA table_info(threads)')}
        cols = [name if name in fields else 'NULL'
                for name in ('thread_source', 'cwd', 'git_origin_url', 'tokens_used',
                             'created_at_ms', 'created_at', 'updated_at_ms', 'updated_at')]
        threads = {}
        rows = db.execute(f"SELECT id, source, {', '.join(cols)} FROM threads")
        for tid, source, thread_source, folder, url, tok, created_ms, created_s, updated_ms, updated_s in rows:
            kind = role(source, thread_source)
            if not kind:
                activity.excluded_threads.add(tid)
                continue
            threads[tid] = kind, folder
            activity.add_origin(folder, url)
            if type(tok) is not int or not (0 < tok < 10**13):
                continue
            # tokens_used is a lifetime total. Never prorate it across years.
            created = epoch_ms(created_ms, created_s)
            updated = epoch_ms(updated_ms, updated_s)
            if any(t is not None and not start <= t < end for t in (created, updated)):
                continue
            if created is None:
                undated_tokens[tid] = tok
            else:
                activity.thread_tokens[tid] = tok
    with closing(sqlite3.connect(history.as_uri() + '?mode=ro', uri=True)) as db:
        db.execute('PRAGMA trusted_schema=OFF')
        # Older databases can lack either timestamp. Check history outside the
        # report window without reading its contents.
        if activity.thread_tokens or undated_tokens:
            outside = db.execute('''SELECT DISTINCT thread_id FROM thread_items
                                    WHERE created_at_ms < ? OR created_at_ms >= ?''', (start, end))
            for (tid,) in outside:
                activity.thread_tokens.pop(tid, None)
                undated_tokens.pop(tid, None)
        columns = {r[1] for r in db.execute('PRAGMA table_info(thread_items)')}
        if 'item_json' in columns:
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
            if tid in undated_tokens:
                activity.thread_tokens[tid] = undated_tokens[tid]
            if kind == 'subagent':
                activity.subs.add(tid)
            if typ == 'userMessage' and kind == 'main':
                phrase = None
                if raw:
                    try:
                        phrase = language_stats(json.loads(raw))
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
                cwd = data.get('cwd')
                thread = data.get('id') or thread
                if not isinstance(thread, str) or thread in activity.excluded_threads:
                    return
                kind = role(data.get('source'), data.get('thread_source'))
                if not kind:
                    activity.thread_tokens.pop(thread, None)
                    activity.excluded_threads.add(thread)
                    return
                if thread in activity.rollouts:
                    return
                activity.rollouts.add(thread)
                git = data.get('git')
                activity.add_origin(cwd, git.get('repository_url') if isinstance(git, dict) else None)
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
            if (born and when < born) or (ordinal is not None and ordinal < cutoff):
                continue
            if when.year != activity.year:
                if typ == 'token_usage_record':
                    activity.thread_tokens.pop(thread, None)
                continue
            if typ == 'token_usage_record' and activity.token_record(data, data.get('model') or model):
                activity.thread_tokens.pop(thread, None)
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
                phrase = language_stats(data.get('item') or data)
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


def collect(home, year):
    home = home.expanduser().resolve()
    try:
        activity = sqlite_activity(home, year)
    except sqlite3.Error:
        activity = Activity(year)
    if not activity.native:
        # Keep service-thread exclusions even if only rollouts have user messages.
        fallback = Activity(year)
        fallback.excluded_threads = activity.excluded_threads
        activity = fallback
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
    if activity.thread_tokens:
        activity.usage['unsplit_tokens'] += sum(activity.thread_tokens.values())
    return activity, 'sqlite' if activity.native else 'jsonl'


# Only known local stores are inspected, never a
# recursive scan of the user's home, provider credentials or transcript exports.
def open_store(path):
    if path.is_symlink() or not path.is_file():
        raise FileNotFoundError
    db = sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)
    db.execute('PRAGMA trusted_schema=OFF')
    db.execute('PRAGMA query_only=ON')
    return db


def files(root, pattern):
    if not root.is_dir() or root.is_symlink():
        return
    base = root.resolve()
    for path in sorted(base.glob(pattern)):
        if path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(base):
            yield path


def records(path, activity):
    with path.open('rb') as stream:
        for line in stream:
            try:
                row = json.loads(line)
                if isinstance(row, dict):
                    yield row
            except (ValueError, RecursionError):
                activity.skipped += 1


def stamp(raw):
    if isinstance(raw, (int, float)):
        return datetime.fromtimestamp(raw / 1000)
    return local_time(raw)


def add_input(activity, raw, thread, key=None, content=None, cwd=None):
    try:
        when = stamp(raw)
    except (ValueError, TypeError, AttributeError, OSError, OverflowError):
        activity.skipped += 1
        return
    if when.year == activity.year:
        activity.add(when, str(thread), key if isinstance(key, str) else None, cwd, language_stats(content))


def desktop_data(home):
    if sys.platform == 'darwin':
        return home / 'Library/Application Support'
    if sys.platform == 'win32':
        return Path(os.getenv('APPDATA') or home / 'AppData/Roaming')
    return Path(os.getenv('XDG_CONFIG_HOME') or home / '.config')


def workspace_folder(folder):
    path = folder / 'workspace.json'
    if path.is_symlink() or not path.is_file():
        return None
    try:
        return json.loads(path.read_bytes()).get('folder')
    except (OSError, ValueError, AttributeError, RecursionError):
        return None


def cursor_history(root, activity, projects):
    # The plain-text agent-transcripts mirror does not provide message dates.
    with closing(open_store(root / 'state.vscdb')) as db:
        rows = db.execute('''SELECT key, json_extract(CAST(value AS TEXT), '$.createdAt'),
                                    json_extract(CAST(value AS TEXT), '$.bubbleId'),
                                    json_extract(CAST(value AS TEXT), '$.text'),
                                    CASE WHEN json_array_length(CAST(value AS TEXT), '$.workspaceUris')=1
                                    THEN json_extract(CAST(value AS TEXT), '$.workspaceUris[0]') END FROM cursorDiskKV
                             WHERE key GLOB ? AND json_valid(CAST(value AS TEXT))
                             AND json_extract(CAST(value AS TEXT), '$.type')=1''', ('bubbleId:*:*',))
        for key, raw, uid, text, cwd in rows:
            _, chat, bubble = key.split(':', 2)
            if raw:
                add_input(activity, raw, chat, uid or bubble, text, cwd)
        missing = activity.sessions.keys() - activity.project_by_session.keys()
        for chat in missing:
            row = db.execute('''SELECT json_extract(CAST(value AS TEXT), '$.workspaceIdentifier.uri.fsPath')
                                FROM cursorDiskKV WHERE key=? AND json_valid(CAST(value AS TEXT))''',
                             ('composerData:' + chat,)).fetchone()
            project = project_key(row[0]) if row else None
            if project:
                activity.project_by_session[chat] = project
    if len(activity.project_by_session) < len(activity.sessions):
        cursor_workspaces(root.parent / 'workspaceStorage', projects, activity)


def cursor_workspaces(storage, projects, activity):
    # Older chats may have a workspace index or just a transcript filename.
    # Never reverse a lossy folder slug: require one unique known local root.
    slugs = {}
    for metadata in files(storage, '*/workspace.json'):
        project = project_key(workspace_folder(metadata.parent))
        if not project:
            continue
        slug = re.sub('[^a-zA-Z0-9]+', '-', project.strip('/\\'))
        slugs.setdefault(slug, set()).add(project)
        path = metadata.with_name('state.vscdb')
        try:
            with closing(open_store(path)) as db:
                row = db.execute("SELECT value FROM ItemTable WHERE key='composer.composerData'").fetchone()
                for item in json.loads(row[0]).get('allComposers', []) if row else []:
                    chat = item.get('composerId')
                    if chat in activity.sessions:
                        activity.project_by_session.setdefault(chat, project)
        except (sqlite3.Error, OSError, ValueError, AttributeError, TypeError, RecursionError):
            continue
    for path in files(projects, '*/agent-transcripts/**/*'):
        if path.stem not in activity.sessions:
            continue
        matches = slugs.get(path.relative_to(projects.resolve()).parts[0], set())
        if len(matches) == 1:
            activity.project_by_session.setdefault(path.stem, next(iter(matches)))


def vscode_history(root, activity):
    # Base snapshots and appended request objects in VS Code's JSONL edit log.
    for path in files(root, '*/chatSessions/*.json*'):
        if path.suffix == '.json':
            try:
                edits = [{'v': json.loads(path.read_bytes())}]
            except (ValueError, RecursionError):
                activity.skipped += 1
                continue
        elif path.suffix == '.jsonl':
            edits = records(path, activity)
        else:
            continue
        cwd = workspace_folder(path.parent.parent)
        for edit in edits:
            value = edit.get('v')
            if isinstance(value, dict) and 'requests' in value:
                if value.get('isImported'):
                    break
                requests = value['requests']
            elif (edit.get('k') or [None])[0] == 'requests':
                requests = value if isinstance(value, list) else [value]
            else:
                continue
            for req in requests or []:
                if isinstance(req, dict) and req.get('timestamp'):
                    key = req.get('requestId') or f"{path.stem}:{req['timestamp']}"
                    add_input(activity, req['timestamp'], path.stem, key, req.get('message'), cwd)


def pi_file(path, activity, *, usage_only=False):
    session, cwd = path.stem, None
    for row in records(path, activity):
        if row.get('type') == 'session':
            session = row.get('id') or session
            cwd = row.get('cwd')
            continue
        msg = row.get('message')
        if row.get('type') != 'message' or not isinstance(msg, dict):
            continue
        raw = msg.get('timestamp') or row.get('timestamp')
        if msg.get('role') == 'user' and not usage_only:
            add_input(activity, raw, session, row.get('id'), msg, cwd)
        if msg.get('role') != 'assistant' or not isinstance(msg.get('usage'), dict):
            continue
        try:
            if stamp(raw).year != activity.year:
                continue
        except (ValueError, TypeError, AttributeError, OSError, OverflowError):
            activity.skipped += 1
            continue
        usage = msg['usage']
        fresh, hit, write = (usage.get(k, 0) for k in ('input', 'cacheRead', 'cacheWrite'))
        if not all(type(v) is int and v >= 0 for v in (fresh, hit, write)):
            continue
        model = msg.get('model') if msg.get('provider') in ('openai', 'openai-codex') else None
        activity.token_record({'response_id': msg.get('responseId') or row.get('id'), 'usage': {
            'input_tokens': fresh + hit + write, 'cached_input_tokens': hit,
            'output_tokens': usage.get('output', 0), 'reasoning_output_tokens': usage.get('reasoning', 0)}}, model)


def pi_history(root, activity):
    for path in files(root, '*/*.jsonl'):
        pi_file(path, activity)


def bb_history(root, activity, native):
    # Provider mirrors can contain replayed inputs, system prompts and forks.
    # Count only user-initiated BB events; use registered Pi files for usage only.
    links = set()
    with closing(open_store(root / 'bb.db')) as db:
        mapped = {}
        folders = {}
        fields = {r[1] for r in db.execute('PRAGMA table_info(environments)')}
        if {'id', 'project_id', 'path', 'is_worktree'} <= fields and any(
                r[1] == 'environment_id' for r in db.execute('PRAGMA table_info(threads)')):
            # Map BB worktrees to their project's main folder, if known.
            roots = {}
            for pid, path in db.execute('SELECT project_id, path FROM environments WHERE is_worktree=0 ORDER BY id'):
                if pid and project_key(path):
                    roots.setdefault(pid, path)
            for tid, pid, path, worktree in db.execute('''SELECT t.id, e.project_id, e.path, e.is_worktree
                    FROM threads t JOIN environments e ON t.environment_id=e.id'''):
                folders[tid] = roots.get(pid, path) if worktree else path
        for tid, pid in db.execute('SELECT DISTINCT thread_id, provider_thread_id FROM events WHERE provider_thread_id IS NOT NULL'):
            mapped.setdefault(tid, set()).add(pid)
        rows = db.execute('''SELECT e.thread_id, t.provider_id, e.created_at, e.id,
                                    json_extract(e.data,'$.input') FROM events e
                             JOIN threads t ON t.id=e.thread_id WHERE e.type='client/turn/requested'
                             AND json_extract(e.data,'$.initiator')='user' AND t.deleted_at IS NULL''')
        for tid, provider, raw, uid, content in rows:
            ids = mapped.get(tid, set())
            if provider in ('codex', 'claude', 'claude-code') and ids.intersection(native):
                continue
            if provider == 'pi':
                links.update(ids)
            if isinstance(content, str) and content.startswith('['):
                try:
                    content = json.loads(content)
                except ValueError:
                    content = None
            add_input(activity, raw, tid, uid, content, folders.get(tid))
    for path in files(root / 'plugins/provider-pi/bridge-data/sessions', '*.jsonl'):
        if path.stem in links:
            pi_file(path, activity, usage_only=True)


def claude_usage(row, activity, responses):
    """One response spans several lines, repeated in forks. Keep the line with the most output."""
    msg = row.get('message')
    if not isinstance(msg, dict) or not isinstance(msg.get('usage'), dict) or msg.get('model') == '<synthetic>':
        return
    rid, usage = msg.get('id'), msg['usage']
    split, details = (v if isinstance(v, dict) else {}
                      for v in (usage.get('cache_creation'), usage.get('output_tokens_details')))
    fresh, hit, write, output = (usage.get(k) or 0 for k in ('input_tokens', 'cache_read_input_tokens',
                                                             'cache_creation_input_tokens', 'output_tokens'))
    long, thinking = split.get('ephemeral_1h_input_tokens') or 0, details.get('thinking_tokens') or 0
    if not isinstance(rid, str) or not all(type(v) is int and v >= 0 for v in (fresh, hit, write, output, long, thinking)):
        return
    if rid in responses and responses[rid][0]['output_tokens'] >= output:
        return
    long, thinking = min(long, write), min(thinking, output)
    try:
        if stamp(row.get('timestamp')).year != activity.year:
            return
    except (ValueError, TypeError, AttributeError, OSError, OverflowError):
        activity.skipped += 1
        return
    responses[rid] = ({'input_tokens': fresh + hit + write, 'cached_input_tokens': hit, 'output_tokens': output,
                       'reasoning_output_tokens': thinking},
                      msg.get('model'), (write - long, long))


def claude_history(root, activity):
    responses = {}
    # Subagent transcripts contain no input from the user, only usage of their own.
    for path in files(root, '*/*/subagents/**/*.jsonl'):
        try:
            for row in records(path, activity):
                if row.get('type') == 'assistant':
                    claude_usage(row, activity, responses)
        except OSError:
            activity.skipped += 1
    for path in files(root, '*/*.jsonl'):
        for row in records(path, activity):
            if row.get('type') == 'assistant':
                claude_usage(row, activity, responses)
            if row.get('type') != 'user' or row.get('isMeta') or row.get('isSidechain'):
                continue
            msg = row.get('message') or {}
            content = msg.get('content') if isinstance(msg, dict) else None
            if isinstance(content, list) and not any(isinstance(c, dict) and c.get('type') == 'text' for c in content):
                continue
            if content and not row.get('toolUseResult'):
                add_input(activity, row.get('timestamp'), row.get('sessionId') or path.stem, row.get('uuid'),
                          content, row.get('cwd'))
    for rid, (usage, model, writes) in responses.items():
        activity.token_record({'response_id': rid, 'usage': usage}, model, writes)


def session_records(path, activity):
    """Keep reading other sessions if one log disappears or is unreadable."""
    try:
        yield from records(path, activity)
    except OSError:
        activity.skipped += 1


def session_metadata(path, activity):
    if path.is_file() and not path.is_symlink():
        try:
            data = json.loads(path.read_bytes())
            if isinstance(data, dict):
                return data
        except (OSError, ValueError, RecursionError):
            pass
        activity.skipped += 1
    return {}


def gemini_history(root, activity):
    # A resumed JSON session is copied to JSONL, including the original message IDs.
    for path in files(root, '*/chats/session-*.json*'):
        if path.suffix == '.jsonl':
            messages = session_records(path, activity)
            data = next(messages, {})
            if data.get('type') == 'user':
                messages = chain([data], messages)
        elif path.suffix == '.json':
            data = session_metadata(path, activity)
            messages = data.get('messages')
            if not isinstance(messages, list):
                continue
        else:
            continue
        if data.get('kind') == 'subagent':
            continue
        cwd = data.get('projectRoot')
        marker = path.parent.parent / '.project_root'
        if not cwd and marker.is_file() and not marker.is_symlink():
            with suppress(OSError, ValueError):
                cwd = marker.read_text(encoding='utf-8').strip()
        for msg in messages:
            if isinstance(msg, dict) and msg.get('type') == 'user':
                content = msg.get('displayContent') or msg.get('content') or msg
                add_input(activity, msg.get('timestamp'), data.get('sessionId') or path.stem, msg.get('id'), content, cwd)


def qwen_history(root, activity):
    for path in files(root, '*/chats/*.jsonl'):
        for row in session_records(path, activity):
            if (row.get('type') != 'user' or row.get('isSidechain') or row.get('isMeta')
                    or row.get('externalInputKind') or row.get('subtype') or row.get('provenance') == 'system'):
                continue
            msg = row.get('message')
            if not isinstance(msg, dict):
                continue
            parts = msg.get('parts', msg.get('content'))
            if isinstance(parts, list) and any(isinstance(p, dict) and 'functionResponse' in p for p in parts):
                continue
            add_input(activity, row.get('timestamp'), row.get('sessionId') or path.stem,
                      row.get('uuid'), parts, row.get('cwd'))


def kimi_history(base, activity):
    # Only the main wire stream contains user turns. Context snapshots repeat them.
    # Kimi names workspace folders after the MD5 of the path in its local index.
    folders = {}
    for index in files(base / '.kimi', 'kimi.json'):
        work_dirs = session_metadata(index, activity).get('work_dirs')
        for item in work_dirs if isinstance(work_dirs, list) else ():
            if isinstance(item, dict) and isinstance(item.get('path'), str):
                cwd = item['path']
                folders[hashlib.md5(cwd.encode(), usedforsecurity=False).hexdigest()] = cwd
    for path in files(base / '.kimi', 'sessions/*/*/wire.jsonl'):
        tid = path.parent.name
        cwd = folders.get(path.parent.parent.name)
        for row in session_records(path, activity):
            msg = row.get('message')
            if not isinstance(msg, dict) or msg.get('type') != 'TurnBegin':
                continue
            payload = msg.get('payload')
            content = payload.get('user_input') if isinstance(payload, dict) else None
            raw = row.get('timestamp')
            # Legacy wire timestamps are Unix seconds, often fractional.
            if isinstance(raw, (float, int)):
                raw *= 1000
            add_input(activity, raw, tid, content=content, cwd=cwd)

    original = set(activity.sessions)
    for pattern in ('sessions/*/*/agents/main/wire.jsonl', 'sessions/*/agents/main/wire.jsonl'):
        for path in files(base / '.kimi-code', pattern):
            folder = path.parents[2]
            state = session_metadata(folder / 'state.json', activity)
            custom = state.get('custom')
            legacy = custom.get('kimi_cli_session_id') if isinstance(custom, dict) else None
            tid = legacy if isinstance(legacy, str) and legacy else folder.name
            cwd = state.get('cwd')
            project = project_key(cwd)
            if tid in original and project:
                activity.project_by_session.setdefault(tid, project)
            for row in session_records(path, activity):
                if row.get('type') == 'config.update':
                    cwd = row.get('cwd') or cwd
                elif row.get('type') == 'turn.prompt':
                    # The importer replays the old context at one synthetic timestamp.
                    if tid in original and row.get('time') == state.get('createdAt'):
                        continue
                    origin = row.get('origin')
                    if isinstance(origin, dict) and origin.get('kind') == 'user':
                        add_input(activity, row.get('time'), tid, row.get('promptId'), row.get('input'), cwd)


def antigravity_history(root, activity, mirrored):
    # Child descriptor filenames are conversation IDs. Do not follow paths in logs.
    children = {p.stem for p in files(root, 'brain/*/.system_generated/subagents/*.json')}
    excluded = children | mirrored
    seen_transcripts = set()
    for filename in ('transcript_full.jsonl', 'transcript.jsonl'):
        for path in files(root, 'brain/*/.system_generated/logs/' + filename):
            tid = path.parents[2].name
            if tid in mirrored or tid in seen_transcripts:
                continue
            is_child = tid in children
            had_record = False
            for row in session_records(path, activity):
                had_record = True
                kind = row.get('type') or row.get('event')
                raw = row.get('created_at')
                if isinstance(raw, str):  # Python 3.9 expects three or six fractional digits.
                    raw = re.sub(r'(\.\d{6})\d+', r'\1', raw)
                index = row.get('step_index')
                if kind == 'USER_INPUT':
                    if is_child or row.get('source', 'USER') not in ('USER', 'USER_EXPLICIT'):
                        continue
                    content = row.get('content')
                    if isinstance(content, str) and '<USER_REQUEST>' in content:
                        content = content.partition('<USER_REQUEST>')[2].partition('</USER_REQUEST>')[0].strip()
                    key = f'{tid}:{index}' if isinstance(index, int) else None
                    add_input(activity, raw, tid, key, content)
                elif kind == 'PLANNER_RESPONSE' and isinstance(index, int) and raw is not None:
                    try:
                        when = stamp(raw)
                    except (ValueError, TypeError, AttributeError, OSError, OverflowError):
                        activity.skipped += 1
                        continue
                    if when.year != activity.year:
                        continue
                    fresh, cached, output = (row.get(k) or 0 for k in ('input_tokens', 'cache_read_tokens',
                                                                       'output_tokens'))
                    if not all(type(v) is int and v >= 0 for v in (fresh, cached, output)):
                        continue
                    activity.token_record({'response_id': f'ag:{tid}:{index}', 'usage': {
                        'input_tokens': fresh + cached, 'cached_input_tokens': cached,
                        'output_tokens': output, 'reasoning_output_tokens': 0}}, row.get('model'))
            if had_record:
                seen_transcripts.add(tid)

    # CLI history also survives deleted transcripts. Use it once per conversation.
    transcripts = set(activity.sessions)
    for path in files(root, 'history.jsonl'):
        for row in session_records(path, activity):
            tid = row.get('conversationId')
            if not isinstance(tid, str) or not tid or tid in excluded:
                continue
            cwd = row.get('workspace')
            if tid in transcripts:
                project = project_key(cwd)
                if project:
                    activity.project_by_session.setdefault(tid, project)
            elif row.get('type') != 'slash_command' and row.get('display'):
                add_input(activity, row.get('timestamp'), tid, content=row['display'], cwd=cwd)
    mirrored.update(seen_transcripts)


def copilot_history(root, activity):
    for path in files(root, '*/events.jsonl'):
        cwd = None
        for row in records(path, activity):
            if row.get('type') == 'session.start':
                cwd = ((row.get('data') or {}).get('context') or {}).get('cwd')
            if row.get('type') == 'user.message':
                add_input(activity, row.get('timestamp'), path.parent.name, row.get('id'), row.get('data'), cwd)


def zcode_history(root, activity):
    with closing(open_store(root / 'db.sqlite')) as db:
        # The message stream also contains generated continuations and notifications.
        rows = db.execute("""SELECT i.session_id, i.time_created, i.id, i.payload, s.directory
                             FROM session_input i JOIN session s ON s.id=i.session_id
                             WHERE s.parent_id IS NULL AND s.time_deleted IS NULL
                               AND i.status='promoted' AND i.kind IN ('sendText','sendGoalCommand')""")
        for tid, raw, key, payload, cwd in rows:
            try:
                text = json.loads(payload).get('text')
            except (ValueError, TypeError, AttributeError, RecursionError):
                activity.skipped += 1
                continue
            add_input(activity, raw, tid, key, text, cwd)

        fields = {r[1] for r in db.execute('PRAGMA table_info(model_usage)')}
        if not {'id', 'session_id', 'started_at', 'status', 'input_tokens', 'output_tokens'} <= fields:
            return
        # Cache reads and reasoning are optional subsets of the request totals.
        model_id = 'm.model_id' if 'model_id' in fields else 'NULL'
        cache = 'COALESCE(m.cache_read_input_tokens, 0)' if 'cache_read_input_tokens' in fields else '0'
        reasoning = 'COALESCE(m.reasoning_tokens, 0)' if 'reasoning_tokens' in fields else '0'
        # Include child usage only when the entire path to its root is still live.
        rows = db.execute(f"""WITH RECURSIVE live(id) AS (
                                  SELECT id FROM session WHERE parent_id IS NULL AND time_deleted IS NULL
                                  UNION
                                  SELECT s.id FROM session s JOIN live p ON p.id=s.parent_id
                                  WHERE s.time_deleted IS NULL
                              )
                              SELECT m.id, m.started_at, {model_id}, m.input_tokens, {cache},
                                     m.output_tokens, {reasoning}
                              FROM model_usage m JOIN live ON live.id=m.session_id
                              WHERE m.status='completed'""")
        for key, raw, model, inputs, cached, outputs, reasoning in rows:
            try:
                if stamp(raw).year != activity.year or not key:
                    continue
            except (ValueError, TypeError, AttributeError, OSError, OverflowError):
                activity.skipped += 1
                continue
            activity.token_record({'response_id': f'zcode:{key}', 'usage': {
                'input_tokens': inputs, 'cached_input_tokens': cached,
                'output_tokens': outputs, 'reasoning_output_tokens': reasoning}}, model)


def opencode_usage(activity, key, data):
    tokens = data.get('tokens')
    if not isinstance(tokens, dict) or not key:
        return
    cache = tokens.get('cache', {})
    if not isinstance(cache, dict):
        return
    fresh, output, thinking = (tokens.get(k, 0) for k in ('input', 'output', 'reasoning'))
    hit, write = cache.get('read', 0), cache.get('write', 0)
    if not all(type(v) is int and v >= 0 for v in (fresh, output, thinking, hit, write)):
        return
    model = data.get('model')
    model = model.get('id') if isinstance(model, dict) else data.get('modelID')
    # OpenCode stores disjoint counters. Wrapped includes reads/writes in input and reasoning in output.
    # Before 1.3.16 output already included reasoning. The total, when recorded, fits both.
    total = tokens.get('total')
    output = max(total - fresh - hit - write, output, thinking) if type(total) is int else output + thinking
    activity.token_record({'response_id': f'opencode:{key}', 'usage': {
        'input_tokens': fresh + hit + write, 'cached_input_tokens': hit,
        'output_tokens': output, 'reasoning_output_tokens': thinking}},
        model, writes=(write, 0) if isinstance(model, str) and model.startswith('claude-') else (0, 0))


def opencode_messages(db, activity, sessions, messages, where):
    def columns(table):
        return {r[1] for r in db.execute(f'PRAGMA table_info({table})')}

    fields, parts = columns(sessions), {'message_id', 'data'} <= columns('part')
    directory = 's.directory' if 'directory' in fields else 'NULL'
    main, join = 'NULL', ''
    if 'project_id' in fields and {'id', 'worktree'} <= columns('project'):
        main, join = "CASE WHEN p.id<>'global' THEN p.worktree END", 'LEFT JOIN project p ON p.id=s.project_id'
    if 'time_created' in fields:
        where += ' AND m.time_created>=s.time_created'  # A fork starts with copies that keep their dates.
    kind = 'm.type' if messages == 'session_message' else 'NULL'
    rows = db.execute(f'''SELECT m.session_id, m.time_created, m.id, {kind}, m.data, s.parent_id, {directory}, {main}
                          FROM {messages} m JOIN {sessions} s ON s.id=m.session_id {join}
                          WHERE {where} ORDER BY m.time_created, {kind}<>'user' ''')
    for tid, raw, key, role, payload, parent, cwd, repo in rows:
        try:
            if stamp(raw).year != activity.year:
                continue
            data = json.loads(payload)
        except (ValueError, TypeError, AttributeError, OSError, OverflowError):
            activity.skipped += 1
            continue
        if not isinstance(data, dict):
            continue
        activity.add_checkout(cwd, repo)
        role, text = role or data.get('role'), data.get('text')
        if role == 'user' and parts and kind == 'NULL':
            found = db.execute('''SELECT json_extract(data, '$.type'), json_extract(data, '$.text') FROM part
                                  WHERE message_id=? AND json_valid(data)
                                  AND coalesce(json_extract(data, '$.synthetic'),0)=0''', (key,)).fetchall()
            if not any(part != 'compaction' for part, _ in found):
                continue  # Written by OpenCode, not by the user.
            text = ' '.join(v for part, v in found if part == 'text' and isinstance(v, str))
        yield tid, raw, key, role, data, parent, cwd if project_key(cwd) else repo, text


def opencode_history(root, activity, native=()):
    with closing(open_store(root / 'opencode.db')) as db:
        db.text_factory = lambda raw: raw.decode('utf-8', 'replace')
        db.execute('BEGIN')  # One snapshot for all queries.
        tables = {name for name, in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        # OpenCode 1 can have session_message too, but only OpenCode 2 has session_v2.
        # It imports the old tables and leaves them behind. After that, a session found only there was deleted.
        current, state = 'session_v2' in tables, {}
        for key, value in db.execute('''SELECT key, value FROM kv WHERE key='migration.v1-v2'
                                        OR key GLOB 'plugin:*:sessions/*' ''') if 'kv' in tables else ():
            with suppress(ValueError, TypeError, RecursionError):
                value = json.loads(value)
                if isinstance(value, dict):
                    state[key] = value
        imported = state.pop('migration.v1-v2', {}).get('phase') == 'completed'
        # The Claude Agent provider runs Claude Code, which can have the same turns on record.
        mirrored = {key.partition(':sessions/')[2].partition(':')[0] for key, link in state.items()
                    if str(link.get('claudeSessionID')) in native}
        stores = []
        if current:
            stores.append(opencode_messages(db, activity, 'session_v2', 'session_message', '1'))
        if not current or not imported and {'session', 'message'} <= tables:
            stores.append(opencode_messages(db, activity, 'session', 'message',
                                            'm.session_id NOT IN (SELECT id FROM session_v2)' if current else '1'))
        waiting = {}
        for tid, raw, key, role, data, parent, cwd, text in chain(*stores):
            if role == 'assistant' and tid in mirrored and data.get('tokens'):  # Without tokens it is an error.
                model, inputs = data.get('model'), waiting.pop(tid, [])
                recorded = isinstance(model, dict) and model.get('providerID') == 'claude-agent'
                # Claude Code gets everything sent before one answer as a single message.
                for entry in inputs[:-1] if recorded else inputs:
                    add_input(activity, *entry)
                if recorded:
                    continue
            # Count usage once per message, including child sessions, never again from parts.
            if role in ('assistant', 'compaction'):
                opencode_usage(activity, key, data)
            elif role == 'user' and parent is None:
                entry = raw, tid, key, text, cwd
                if tid in mirrored:
                    waiting.setdefault(tid, []).append(entry)  # Until it is known who answers.
                else:
                    add_input(activity, *entry)
        for entry in chain(*waiting.values()):
            add_input(activity, *entry)


def collect_all(home, year, *, user_home=None):
    base = user_home or Path.home()
    desktop = desktop_data(base)
    codex, _ = collect(home, year)
    result = Activity(year)
    result.origins = codex.origins
    native = set(codex.sessions)
    stores = [
        ('Codex', home, None),
        ('Claude Code', base / '.claude/projects', claude_history),
        ('Pi', base / '.pi/agent/sessions', pi_history),
        ('Cursor', desktop / 'Cursor/User/globalStorage', cursor_history),
        ('VS Code', desktop / 'Code/User/workspaceStorage', vscode_history),
        ('Gemini CLI', base / '.gemini/tmp', gemini_history),
        ('Qwen Code', base / '.qwen/projects', qwen_history),
        ('Kimi', base, kimi_history),
        ('Antigravity CLI', base / '.gemini/antigravity-cli', antigravity_history),
        ('Antigravity', base / '.gemini/antigravity', antigravity_history),
        ('Copilot CLI', base / '.copilot/session-state', copilot_history),
        ('OpenCode', base / '.local/share/opencode', opencode_history),
        ('ZCode', base / '.zcode/cli/db', zcode_history),
        ('BB', base / '.bb', bb_history),
    ]
    parts, sources, unavailable = {}, {}, []
    antigravity_sessions = set()
    for name, root, reader in stores:
        if reader is None:
            part = codex
        elif not root.is_dir() or root.is_symlink():
            continue
        else:
            part = Activity(year)
            part.origins = codex.origins
            # Some providers persist the same response in more than one store.
            if reader in (pi_history, bb_history):
                part.responses = result.responses.copy()
            try:
                if reader in (bb_history, opencode_history):
                    reader(root, part, native)
                elif reader is cursor_history:
                    cursor_history(root, part, base / '.cursor/projects')
                elif reader is antigravity_history:
                    antigravity_history(root, part, antigravity_sessions)
                    antigravity_sessions.update(part.sessions)
                else:
                    reader(root, part)
            except (sqlite3.Error, OSError, ValueError, TypeError, AttributeError, KeyError, IndexError):
                unavailable.append(name)
                continue
        result.skipped += part.skipped
        if not part.days:
            continue
        native.update(part.sessions)
        result.merge(name, part)
        parts[name] = part
    for name, part in parts.items():  # Only now: a later source can link folders of an earlier one.
        sources[name] = {'messages': sum(part.days.values()), 'chats': len(part.sessions), **part.project_counts(),
                         'tokens': part.total_tokens() or None,
                         'api_equivalent': part.estimate(), 'checked_messages': part.checked,
                         'first': str(min(part.days)), 'last': str(max(part.days))}
    result.sources = sources
    result.unavailable = unavailable
    return result, 'all'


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
    activity.ops.update({'main': 142512, 'subagent': 71248})
    activity.subs.update(range(1142))
    activity.peak = 6
    activity.project_by_session = {tid: str(i % 19) for i, tid in enumerate(activity.sessions)}
    activity.compactions.update({i: i % 9 + 1 for i in range(86)})
    for model, repeats in [('gpt-5.4', 15_000), ('gpt-5.3-codex', 5000)]:
        counts = {'input_tokens': 162500, 'cached_input_tokens': 151125,
                  'output_tokens': 4250, 'reasoning_output_tokens': 1750}
        activity.models[model] = repeats
        activity.usage.update({k: v * repeats for k, v in counts.items()})
        activity.price(model, counts, repeats)
    activity.checked = sum(activity.days.values())
    activity.flagged = 274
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


CARD_TITLES = {
    'wrapped': ('MY YEAR WITH AI', 'МОЙ ГОД С AI'),
    'sources': ('CHAT SOURCES', 'ИСТОЧНИКИ ЧАТОВ'),
    'rhythm': ('WHEN I CHAT', 'КОГДА Я ПИШУ'),
    'weekend': ('NIGHTS AND WEEKENDS', 'НОЧИ И ВЫХОДНЫЕ'),
    'record': ('BUSIEST DAY', 'МОЙ РЕКОРД'),
    'agents': ('CHATS AND AGENTS', 'ЧАТЫ И АГЕНТЫ'),
    'tools': ('TOOL USE', 'ИНСТРУМЕНТЫ'),
    'context': ('CONTEXT WINDOW', 'ОКНО КОНТЕКСТА'),
    'swearing': ('STRONG LANGUAGE', 'КРЕПКИЕ ВЫРАЖЕНИЯ'),
    'phrases': ('TOP SHORT MESSAGES', 'ЧАСТЫЕ РЕПЛИКИ'),
    'tokens': ('TOKEN USAGE', 'РАСХОД ТОКЕНОВ'),
    'credits': ('Made with Vibe Wrapped', 'Подготовлено с Vibe Wrapped'),
}


def card_title(name, ru):
    en, rus = CARD_TITLES[name]
    return rus if ru else en


def frame(stats, demo_mode):
    p = Poster()
    if demo_mode:
        p.text(1020, 110, 'DEMO', 3, PINK, 'right')
    p.text(1020, 64, stats['year'], 5, LIME, 'right')
    return p


def badge(s, ru):
    def phrase(en, rus):
        return rus if ru else en
    n = s['messages']
    if s['active_days'] < 3:
        return phrase('FIRST CONTACT', 'ПЕРВЫЙ КОНТАКТ'), phrase('ACTIVE DAYS', 'АКТИВНЫХ ДНЕЙ'), s['active_days']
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
    number(p, 214, s['messages'], 'СООБЩЕНИЙ' if ru else 'MESSAGES')
    number(p, 540, s['sessions'], 'СЕССИЙ' if ru else 'SESSIONS')
    if s['projects']:
        suffix = '+' if s['sessions_with_project'] < s['sessions'] else ''
        number(p, 866, str(s['projects']) + suffix, 'ПРОЕКТОВ' if ru else 'PROJECTS')
    else:
        number(p, 866, s['active_days'], 'ДНЕЙ' if ru else 'DAYS')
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


def ru_messages(count):
    if not 11 <= count % 100 <= 14:
        if count % 10 == 1:
            return 'сообщение'
        if count % 10 in (2, 3, 4):
            return 'сообщения'
    return 'сообщений'


def daily_label(count, ru):
    if ru:
        return ru_messages(count).upper() + ' ЗА ДЕНЬ'
    return 'MESSAGE IN ONE DAY' if count == 1 else 'MESSAGES IN ONE DAY'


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


def source_card(s, ru):
    p = frame(s, s['source'] == 'demo')
    ranked = sorted(s['sources'].items(), key=lambda item: -item[1]['messages'])
    p.text(540, 184, 'МОИ АГЕНТЫ' if ru else 'MY AGENTS', 11, LIME, 'center')
    p.text(540, 308, 'СООБЩЕНИЙ' if ru else 'MESSAGES', 5, LILAC, 'center')
    step = min(175, 810 // len(ranked))
    size, offset, height = (4, 35, 10) if step < 80 else (5, 52, 20)
    start = 790 - step*len(ranked)//2
    for i, (name, entry) in enumerate(ranked):
        y = start + step*i
        n = entry['messages']
        p.text(65, y, name.upper(), size)
        p.text(1015, y, fmt(n), size, LILAC, 'right')
        p.box(65, y+offset, 950, height, PANEL)
        p.box(65, y+offset, max(5, round(950*n/ranked[0][1]['messages'])), height, LIME if not i else PURPLE)
    return p


def token_card(s, ru):
    u = s['tokens']
    inp, out, cached, unsplit = (u.get(k, 0) for k in ('input_tokens', 'output_tokens', 'cached_input_tokens',
                                                       'unsplit_tokens'))
    total = inp + out + unsplit
    cache = cached / inp if inp else None
    rows = ([('ВХОД' if ru else 'INPUT', inp), ('ВЫХОД' if ru else 'OUTPUT', out),
             ('ВХОД ИЗ КЕША' if ru else 'CACHED INPUT', f'{cache:.1%}' if cache is not None else None)]
            if (inp or out) else [('БЕЗ РАЗБИВКИ' if ru else 'TOTAL ONLY', unsplit)])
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


REPO = 'github.com/Lancetnik/vibe-wrapped'
CHANNEL = 't.me/fastnewsdev'


def credits_card(s, ru):
    p = frame(s, s['source'] == 'demo')
    mascot(p, s['year'])
    p.text(540, 598, 'ПОДГОТОВЛЕНО С' if ru else 'MADE WITH', 6, LILAC, 'center')
    p.text(540, 704, 'VIBE WRAPPED', 13, LIME, 'center')
    p.text(540, 933, REPO.upper(), 4, PAPER, 'center')
    p.text(540, 1050, CHANNEL.upper(), 6, PINK, 'center')
    return p


def deck(a, s, ru):
    for name, card in _cards(a, s, ru):
        if name in ('phrases', 'tools'):
            title = card_title(name, ru)
            size = min(10, 800 // (6 * len(title) - 1))
            card.text(60, 82 - size * 7 // 2, title, size)
        yield name, card


def _cards(a, s, ru):
    def t(en, rus):
        return rus if ru else en

    demo_mode = s['source'] == 'demo'
    yield 'wrapped', cover(a, s, ru, demo_mode)
    if len(s['sources']) > 1:
        yield 'sources', source_card(s, ru)
    yield 'rhythm', rhythm(s, ru, demo_mode)
    ratio = s['weekend'] / s['messages']
    yield 'weekend', metric_card(s, f'{ratio:.0%}', t('WEEKEND MESSAGES', 'СООБЩЕНИЙ В ВЫХОДНЫЕ'), [
        (t('SAT + SUN', 'СБ + ВС'), s['weekend']), (t('00-06H', 'С 00 ДО 06'), s['night_00_06']),
        (t('DAY STREAK', 'ДНЕЙ ПОДРЯД'), s['longest_streak'])], PINK, ratio)
    yield 'record', record_card(s, ru)
    codex = s['sources'].get('Codex', {'messages': s['messages'], 'chats': s['sessions']})
    if s['subagent_chats']:
        yield 'agents', metric_card(s, s['subagent_chats'], t('SUBAGENT CHATS', 'СЕССИЙ СУБАГЕНТОВ'), [
            (t('MY CHATS', 'МОИХ ЧАТОВ'), codex['chats']), (t('PROJECTS', 'ПРОЕКТОВ'), codex.get('projects', s['projects'])),
            (t('PARALLEL CHATS', 'ЧАТОВ ПАРАЛЛЕЛЬНО'), s['peak_parallel_chats'])], LILAC)
    if s['tool_calls']:
        calls = s['tool_calls']
        total = sum(calls.values())
        yield 'tools', metric_card(s, total, t('TOOL OPERATIONS', 'ОПЕРАЦИЙ'), [
            ('CODEX', calls.get('main')), (t('SUBAGENTS', 'СУБАГЕНТЫ'), calls.get('subagent')),
            (t('PER MESSAGE', 'НА СООБЩЕНИЕ'), f"{total/codex['messages']:.1f}")], LIME, calls.get('main', 0)/total)
    if s['main_compactions']:
        yield 'context', metric_card(s, s['main_compactions'], t('CONTEXT COMPACTIONS', 'СЖАТИЙ КОНТЕКСТА'), [
            (t('MAX IN ONE CHAT', 'МАКСИМУМ В ЧАТЕ'), s['max_compactions_in_chat']),
            (t('MY CHATS', 'МОИХ ЧАТОВ'), codex['chats'])], PINK)
    if s['swearing']:
        sw = s['swearing']
        headline = t('MESSAGES WITH STRONG LANGUAGE', 'СООБЩЕНИЙ С КРЕПКИМИ ВЫРАЖЕНИЯМИ')
        yield 'swearing', metric_card(s, rate_label(sw), headline, [
            (t('FLAGGED MESSAGES', 'С РУГАТЕЛЬСТВАМИ'), sw['flagged']),
            (t('CHECKED', 'ПРОВЕРЕНО'), sw['checked'])], PINK)
    if s['phrases']:
        punctuation = {'.': t('PERIOD', 'ТОЧКА'), '?': t('QUESTION MARK', 'ЗНАК ВОПРОСА')}
        (label, count), *rest = [(punctuation.get(k, k.upper()), v) for k, v in s['phrases'].items()]
        unit = t('MESSAGE' if count == 1 else 'MESSAGES', ru_messages(count).upper())
        yield 'phrases', metric_card(s, label, f'{fmt(count)} {unit}', [(k, f'{fmt(v)}X') for k, v in rest[:3]], PINK)
    if s['tokens']:
        yield 'tokens', token_card(s, ru)
    yield 'credits', credits_card(s, ru)


def signoff_roast(endings, ru):
    dot = endings.get('.')
    if dot and dot['max_later_messages'] >= 5:
        more, sent, back = dot['max_later_messages'], dot['sent'], dot['followed_up']
        if ru:
            lead = (f'В {back} случаях из {sent} после «.» ты снова писал в тот же чат. '
                    'После одной такой точки ты отправил' if back >= 2 else 'Ты отправил в чат «.», а потом туда же —')
            return f'{lead} ещё {more} {ru_messages(more)}. Вообще-то это запятая.'
        return (f'You came back to the same chat after {back} of your {sent} full stops. '
                f'One of them was followed by {more} more messages from you. That’s a comma.')
    for key in ('спасибо', 'thanks'):
        thanks = endings.get(key)
        if thanks and thanks['within_5_min'] >= 2:
            fast, sent = thanks['within_5_min'], thanks['sent']
            return (f'После «{key}» ты в {fast} случаях из {sent} снова писал в тот же чат в течение пяти минут. '
                    'Похоже, это у тебя вежливая форма «и ещё».' if ru else
                    f'After {fast} of your {sent} “{key}” messages, you were back in the same chat within five minutes. '
                    'That’s a very polite way to say “and another thing”.')
    return None


def roast(s, ru):
    n, chats, hour = s['messages'], s['sessions'], s['peak_hour']
    material = s['roast_material']
    signoff = signoff_roast(material['same_chat_user_followups'], ru)
    if signoff:
        return signoff
    nights = material['nights_crossing_midnight_same_chat_within_1h']
    if nights >= 3:
        return (f'Сколько раз ты писал в один чат по обе стороны полуночи с перерывом не больше часа? {nights}. '
                'Календарь переключает контекст чаще тебя.' if ru else
                f'On {nights} nights you messaged the same chat on both sides of midnight, at most an hour apart. '
                'Even the calendar switches context more often than you do.')
    morning, peak = material['messages_06_to_noon'], s['hours'][hour]
    if morning and hour >= 20 and peak > morning:
        return (f'На {hour}:00–{hour}:59 пришлось больше сообщений, чем на всё утро с шести до полудня: '
                f'{peak} против {morning}. Доброе утро, кстати.' if ru else
                f'You sent more messages from {hour}:00 to {hour}:59 than from 6 AM to noon: '
                f'{peak} vs. {morning}. Good morning, by the way.')
    singles, most = material['single_message_chats'], s['max_messages_in_chat']
    if singles >= 5 and most > singles:
        return (f'Чатов, где тебе хватило одного сообщения: {singles}. А в одном чате их было {most}. '
                'Вот туда и ушли все сэкономленные слова.' if ru else
                f'You sent just one message in each of {singles} chats. Then there’s the chat with {most}. '
                'So that’s where all those saved words went.')
    if s['weekend'] / n >= .35:
        return (f'В выходные ты отправил {s["weekend"]} из {n} сообщений. Хорошо, что хоть у календаря пятидневка.' if ru else
                f'{s["weekend"]} of your {n} messages landed on weekends. At least the calendar gets two days off.')
    if s['night_00_06'] / n >= .18:
        return (f'С полуночи до шести утра ты отправил {s["night_00_06"]} сообщений. Хорошо, что у агентов нет режима «Не беспокоить».' if ru else
                f'{s["night_00_06"]} messages between midnight and 6 AM. Good thing AI has no Do Not Disturb button.')
    if s['longest_streak'] >= 7:
        return (f'Дней с агентами подряд: {s["longest_streak"]}. У некоторых закваска получает меньше внимания.' if ru else
                f'{s["longest_streak"]} days in a row with AI. Some sourdough starters get less attention.')
    if chats >= 10:
        return (f'Чатов: {chats}. Где-нибудь среди них наверняка есть тот самый «быстрый вопрос».' if ru else
                f'{chats} chats. Somewhere in there, a quick question is still going strong.')
    return (f'Пик сообщений в {hour:02}:00. На это время у агента теперь стоит напоминание «собраться».' if ru else
            f'Peak hour: {hour:02}:00. Your agent has a recurring calendar event called “Brace yourself”.')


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
        (t('Messages', 'Сообщений'), s['messages']), (t('Sessions', 'Сессий'), s['sessions']),
        (t('Projects found', 'Найдено проектов'), s['projects']),
        (t('Active days', 'Активных дней'), s['active_days']), (t('Longest streak, days', 'Дней подряд'), s['longest_streak']),
        (t('Longest gap, full days', 'Дней без сообщений подряд'), s['longest_quiet_days']),
        (t('Most messages in a chat', 'Рекорд сообщений в чате'), s['max_messages_in_chat']),
        (t('Subagent chats', 'Сессий субагентов'), s['subagent_chats']),
        (t('Concurrent chats, at least', 'Чатов параллельно, минимум'), s['peak_parallel_chats']),
        (t('Main compactions', 'Сжатий основного агента'), s['main_compactions']),
        (t('Weekend messages', 'В выходные'), s['weekend']), (t('Midnight to 06:00', 'С полуночи до 06:00'), s['night_00_06'])]
    if s['tool_calls']:
        metrics.extend([(t('Main operations', 'Операций Codex'), s['tool_calls'].get('main')),
                        (t('Subagent operations', 'Операций субагентов'), s['tool_calls'].get('subagent'))])
    if s['tokens']:
        u = s['tokens']
        if u.get('input_tokens') or u.get('output_tokens'):
            metrics.extend([(t('Input tokens', 'Входных токенов'), u.get('input_tokens', 0)),
                            (t('Of which cached', 'Из них в кеше'), u.get('cached_input_tokens', 0)),
                            (t('Output tokens', 'Выходных токенов'), u.get('output_tokens', 0)),
                            (t('Of which reasoning', 'Из них на рассуждения'), u.get('reasoning_output_tokens', 0))])
        if u.get('unsplit_tokens'):
            metrics.append((t('Tokens without breakdown', 'Токенов без разбивки'), u['unsplit_tokens']))
        if s['model_responses']:
            metrics.extend((t('Responses: ', 'Ответов: ')+k, v) for k, v in s['model_responses'].items())
    estimate = s['api_equivalent']
    if estimate:
        metrics.append((t('API equivalent, Standard', 'Эквивалент по API, Standard'), usd(estimate['standard_usd'])))
        if estimate['unpriced_tokens']:
            metrics.append((t('Tokens without a rate', 'Токенов без тарифа'), estimate['unpriced_tokens']))
        metrics.extend((k + ' / API', usd(v)) for k, v in estimate['usd_by_model'].items())
    if s['swearing']:
        sw = s['swearing']
        label = t('Messages with strong language', 'Сообщений с крепкими выражениями')
        metrics.append((f"{label} · {sw['flagged']} / {sw['checked']}", rate_label(sw)))
    if s['phrases']:
        metrics.extend((t(f'Messages: “{k}”', f'Сообщения «{k}»'), v) for k, v in s['phrases'].items())
    tiles = ''.join(f'<div><strong>{escape(fmt(v))}</strong>{escape(k)}</div>' for k, v in metrics if v is not None)
    breakdown = ''
    if s['sources']:
        heads = t(['Source', 'Messages', 'Sessions', 'Projects', 'Tokens', 'API equivalent', 'Observed dates'],
                  ['Источник', 'Сообщения', 'Сессии', 'Проекты', 'Токены', 'По API', 'Период'])
        breakdown = '<div class="scroll"><table><tr>' + ''.join(f'<th>{k}</th>' for k in heads) + '</tr>'
        for name, row in s['sources'].items():
            dollars = usd(row['api_equivalent']['standard_usd']) if row['api_equivalent'] else '—'
            values = [name, row['messages'], row['chats'], row['projects'] or '—', row['tokens'] or '—', dollars,
                      row['first']+' — '+row['last']]
            breakdown += '<tr>' + ''.join(f'<td>{escape(fmt(x))}</td>' for x in values) + '</tr>'
        breakdown += '</table></div><small>' + t('— means unavailable. Parallelism, tools, compaction and subagent metrics cover Codex only.',
                                                 'Прочерк — нет данных. Параллельность, операции, сжатия и субагенты — только Codex.') + '</small>'
    if s['projects']:
        known, total = fmt(s['sessions_with_project']), fmt(s['sessions'])
        breakdown += '<p>' + t(f'Project identified for {known} of {total} sessions. Matching folders and recognized worktrees or clones count once across agents.',
                               f'Проект определён для {known} из {total} сессий. Одинаковые папки, распознанные worktree и копии репозитория считаются один раз.') + '</p>'
    if s['unavailable']:
        breakdown += '<p>' + t('Could not read: ', 'Не удалось прочитать: ') + ', '.join(s['unavailable']) + '</p>'
    months = ''.join(f'<div><small>{fmt(v)}</small><i style="height:{round(115*v/max(s["months"]))}px"></i>'
                     f'<small>{i:02}</small></div>' for i, v in enumerate(s['months'], 1))
    images = []
    for name, data in cards.items():
        url = 'data:image/png;base64,' + base64.b64encode(data).decode('ascii')
        images.append(f'<a href="{url}" download="{name}.png"><img src="{url}" alt="{card_title(name, ru)}" width="1080" height="1350"></a>')
    gallery = ''.join(images)
    notes = t('Local time. Dates show observed messages, not guaranteed coverage. Missing metrics are omitted. '
              'Operations include attempts and waits, not completed tasks. '
              'Concurrency uses overlapping completed turns, not hours worked.',
              'Местное время. Даты — от первого до последнего найденного сообщения. История может быть неполной. '
              'Недоступные метрики пропущены. '
              'Операции включают попытки и ожидания. Параллельность — пересечение завершённых ходов, не часы работы.')
    if 'Codex' in s['sources']:
        notes += t(' When response details are missing, Codex thread totals count only if the observed dates '
                   'fall within the report year. These totals have no input/output split or price.',
                   ' Если нет данных по отдельным ответам Codex, в отчёт входит сумма по чату, только если '
                   'все известные даты чата попадают в отчётный год. Для таких токенов нет разбивки на вход '
                   'и выход, их стоимость не оценивается.')
    if s['phrases']:
        notes += t(' Short replies count only as whole messages: “Yes!” counts as “yes”, but “yes, go on” does not.',
                   ' Короткие реплики считаются целиком: «Да!» засчитывается как «да», а «да, продолжай» — нет.')
    if estimate:
        notes += t(' API equivalent: estimated Standard text rates, not a bill. Unpriced models excluded.',
                   ' Эквивалент по API — оценка токенов по тарифу Standard, не счёт. Модели без цены исключены.')
        notes += f' <a href="https://developers.openai.com/api/docs/pricing">OpenAI · {RATE_DATE}</a>'
        notes += f' <a href="https://platform.claude.com/docs/en/about-claude/pricing">Anthropic · {CLAUDE_RATE_DATE}</a>'
    lang = 'ru' if ru else 'en'
    return f'''<!doctype html><html lang="{lang}"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'; base-uri 'none'">
<title>Vibe Wrapped {s['year']}</title><style>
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
table{{width:100%;margin-bottom:.5em;white-space:nowrap;border-collapse:collapse}}td,th{{text-align:left;padding:.6em;border-bottom:1px solid #453972}}th{{color:#c0ff58}}
a{{color:#c0ff58}}footer{{margin-top:42px;font-size:14px}}</style>
<header>{s['year']} {' / DEMO' if s['source']=='demo' else ''}</header><h1>{s['title']}</h1>
{s['first']} — {s['last']}<article>{escape(roast(s, ru))}</article>{breakdown}<br><br><section>{tiles}</section>
<h2>{t('Messages by local hour', 'Сообщения по часам')}</h2><div class="scroll"><div class="heat">{heat}</div></div>
<h2>{t('Messages by month', 'Сообщения по месяцам')}</h2><div class="scroll"><div class="months">{months}</div></div>
<h2>{t('Choose a card to save', 'Нажми на карточку, чтобы сохранить PNG')}</h2><nav>{gallery}</nav>
<footer>{notes}<p>{s['source']} · {t('Skipped records or files', 'Пропущено записей или файлов')}: {s['skipped_records_or_files']}</p>
<a href="https://{REPO}#{'ru' if ru else 'english'}">{REPO}</a> · <a href="https://{CHANNEL}">{CHANNEL}</a></footer></html>'''


def render(a, source, ru):
    if not a.days:
        raise SystemExit(('Нет сообщений за этот год. Проверьте доступ к истории. ' if ru else
                          'No messages found for this year. Check local history access. ') + ', '.join(a.unavailable))
    stats = a.summary()
    stats['source'] = source
    stats['title'] = badge(stats, ru)[0]
    cards = {name: card.png() for name, card in deck(a, stats, ru)}
    stats['cards'] = [name + '.png' for name in cards]
    out = Path(tempfile.mkdtemp(prefix=f'vibe-wrapped-{a.year}-', dir='.'))
    for name, data in cards.items():
        (out / f'{name}.png').write_bytes(data)
    (out / 'index.html').write_text(report(stats, cards, ru), encoding='utf-8')
    (out / 'summary.json').write_text(json.dumps(stats, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return out


def main():
    if len(sys.argv) != 1:
        raise SystemExit('Run this script without arguments.')
    home = Path(os.getenv('CODEX_HOME') or Path.home() / '.codex')
    activity, source = collect_all(home, 2026)
    print(render(activity, source, Path(__file__).stem.endswith('_ru')).name)


if __name__ == '__main__':
    main()
