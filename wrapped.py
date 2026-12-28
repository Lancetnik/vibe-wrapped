#!/usr/bin/env python3
"""Vibe Wrapped: local history to an offline report and a deck of PNGs. Python 3.9+."""

from __future__ import annotations

import base64
import binascii
import hashlib
import io
import json
import math
import os
import random
import re
import sqlite3
import struct
import sys
import tempfile
import zipfile
import zlib
from collections import Counter
from contextlib import closing, suppress
from datetime import date, datetime, timedelta
from functools import lru_cache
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
DIRECT = ('openai', 'anthropic', 'google', 'deepseek', 'moonshotai', 'zai', 'alibaba',
          'minimax', 'xai', 'mistral', 'cohere')
PROVIDER_ALIASES = {'openai-codex': 'openai', 'claude-agent': 'anthropic',
                    'google-generative-ai': 'google'}


@lru_cache(maxsize=1)
def price_catalog():
    return json.loads(zlib.decompress(base64.b64decode(MODELS_DEV_DATA)))


def resolve_model(model, provider):
    """Return a public label, optional built-in model and optional models.dev rate."""
    if not isinstance(model, str) or not model:
        return 'other', None, None
    catalog = price_catalog()
    provider = provider if isinstance(provider, str) else ''
    provider = PROVIDER_ALIASES.get(provider, provider)
    if '/' in model and model not in catalog.get(provider, {}):
        prefix, _, name = model.partition('/')
        if prefix in catalog and (not provider or provider == prefix):
            provider, model = prefix, name
    canonical = re.sub(r'-\d{8}$', '', model) if model.startswith('claude-') else model
    if provider not in catalog or model not in catalog[provider]:
        # Never guess among resellers. Use the model maker's API equivalent if identifiable.
        matches = [p for p in DIRECT if model in catalog.get(p, {}) or canonical in catalog.get(p, {})]
        provider = matches[0] if len(matches) == 1 else ''
    prices = catalog.get(provider, {})
    rate = prices.get(model) or prices.get(canonical)
    maker = 'anthropic' if canonical.startswith('claude-') else 'openai'
    if canonical in MODELS and provider in ('', maker):
        return canonical, canonical, rate
    if rate:
        public_id = model if model in prices else canonical
        return f'{provider}/{public_id}', None, rate
    return 'other', None, None


def catalog_cost(rate, counts, writes):
    inputs, cached = counts['input_tokens'], counts['cached_input_tokens']
    outputs, reasoning = counts['output_tokens'], counts['reasoning_output_tokens']
    for threshold, tier in rate.get('tiers', ()):
        if inputs <= threshold:
            break
        rate = tier
    short, long = writes
    fresh = rate['input']
    # Long writes are reported separately by Claude Code (one hour, 2x input).
    return ((inputs - cached - short - long) * fresh + cached * rate.get('cache_read', fresh)
            + short * rate.get('cache_write', fresh) + long * 2 * fresh
            + (outputs - reasoning) * rate['output'] + reasoning * rate.get('reasoning', rate['output'])) / 1e6


def api_cost(model, inputs, cached, outputs, writes=(0, 0)):
    """Inputs include Claude cache writes: 5-minute ones cost 1.25x the input rate, 1-hour ones 2x."""
    rates = RATES.get(model)
    if not rates:
        return None
    fresh, hit, generated = rates[-1] if inputs > (100_000 if model.startswith('claude-') else 272_000) else rates[0]
    short, long = writes if model.startswith('claude-') else (0, 0)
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
        self.catalog_totals = Counter()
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
        for counter in ('days', 'hours', 'heat', 'usage', 'models', 'costs', 'catalog_totals'):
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

    def token_record(self, payload, model, writes=(0, 0), provider=None):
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
        self.price(model, counts, writes=writes, provider=provider)
        return True

    def total_tokens(self):
        return self.usage['input_tokens'] + self.usage['output_tokens'] + self.usage['unsplit_tokens']

    def price(self, model, counts, times=1, writes=(0, 0), provider=None):
        inputs, outputs = counts['input_tokens'], counts['output_tokens']
        tokens = (inputs + outputs) * times
        label, direct, rate = resolve_model(model, provider)
        self.models[label] += times
        amount = api_cost(direct, inputs, counts['cached_input_tokens'], outputs, writes)
        if rate:
            reference = catalog_cost(rate, counts, writes)
            self.catalog_totals['priced_tokens'] += tokens
            self.catalog_totals['usd'] += reference * times
            if amount is None:
                amount = reference
            else:
                self.catalog_totals['compared_tokens'] += tokens
                self.catalog_totals['direct_usd'] += amount * times
                self.catalog_totals['compared_usd'] += reference * times
        if amount is not None:
            self.priced_tokens += tokens
            self.costs[label] += amount * times

    def estimate(self):
        if not self.priced_tokens:
            return None
        totals = self.catalog_totals
        check = {'rate_date': MODELS_DEV_DATE, 'priced_tokens': totals['priced_tokens'],
                 'usd': round(totals['usd'], 8), 'compared_tokens': totals['compared_tokens']}
        if totals['compared_tokens']:
            check.update(direct_usd=round(totals['direct_usd'], 8),
                         compared_usd=round(totals['compared_usd'], 8),
                         delta_usd=round(totals['compared_usd'] - totals['direct_usd'], 8))
        return {'standard_usd': round(sum(self.costs.values()), 8), 'rate_date': RATE_DATE,
                'models_dev': check,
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
    kind, cwd, model, provider = 'main', None, None, None
    calls = set()
    compact = set()
    for event, data in rollout_events(path, activity):
        try:
            typ = event['type']
            if typ == 'session_meta':
                cwd = data.get('cwd')
                provider = data.get('model_provider')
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
            if typ == 'token_usage_record' and activity.token_record(
                    data, data.get('model') or model, provider=data.get('model_provider') or provider):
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
        activity.token_record({'response_id': msg.get('responseId') or row.get('id'), 'usage': {
            'input_tokens': fresh + hit + write, 'cached_input_tokens': hit,
            'output_tokens': usage.get('output', 0), 'reasoning_output_tokens': usage.get('reasoning', 0)}},
            msg.get('model'), writes=(write, 0), provider=msg.get('provider'))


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
            had_usage = False
            for row in session_records(path, activity):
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
                    model = row.get('model')
                    # Antigravity appends the thinking level to Gemini model IDs.
                    if (isinstance(model, str) and model.startswith('gemini-')
                            and model not in price_catalog().get('google', {})):
                        model = re.sub(r'-(minimal|low|medium|high)$', '', model)
                    if activity.token_record({'response_id': f'ag:{tid}:{index}', 'usage': {
                        'input_tokens': fresh + cached, 'cached_input_tokens': cached,
                        'output_tokens': output, 'reasoning_output_tokens': 0}}, model, provider=row.get('provider')):
                        had_usage = True
            if tid in activity.sessions or had_usage:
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
    if activity.days:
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
        provider_id = 'm.provider_id' if 'provider_id' in fields else 'NULL'
        cache = 'COALESCE(m.cache_read_input_tokens, 0)' if 'cache_read_input_tokens' in fields else '0'
        reasoning = 'COALESCE(m.reasoning_tokens, 0)' if 'reasoning_tokens' in fields else '0'
        # Include child usage only when the entire path to its root is still live.
        rows = db.execute(f"""WITH RECURSIVE live(id) AS (
                                  SELECT id FROM session WHERE parent_id IS NULL AND time_deleted IS NULL
                                  UNION
                                  SELECT s.id FROM session s JOIN live p ON p.id=s.parent_id
                                  WHERE s.time_deleted IS NULL
                              )
                              SELECT m.id, m.started_at, {model_id}, {provider_id}, m.input_tokens, {cache},
                                     m.output_tokens, {reasoning}
                              FROM model_usage m JOIN live ON live.id=m.session_id
                              WHERE m.status='completed'""")
        for key, raw, model, provider, inputs, cached, outputs, reasoning in rows:
            try:
                if stamp(raw).year != activity.year or not key:
                    continue
            except (ValueError, TypeError, AttributeError, OSError, OverflowError):
                activity.skipped += 1
                continue
            activity.token_record({'response_id': f'zcode:{key}', 'usage': {
                'input_tokens': inputs, 'cached_input_tokens': cached,
                'output_tokens': outputs, 'reasoning_output_tokens': reasoning}}, model, provider=provider)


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
    details = model if isinstance(model, dict) else {}
    provider = details.get('providerID') or details.get('providerId') or details.get('provider') or data.get('providerID')
    model = details.get('id') or details.get('modelID') or data.get('modelID') or model
    # OpenCode stores disjoint counters. Wrapped includes reads/writes in input and reasoning in output.
    # Before 1.3.16 output already included reasoning. The total, when recorded, fits both.
    total = tokens.get('total')
    output = max(total - fresh - hit - write, output, thinking) if type(total) is int else output + thinking
    activity.token_record({'response_id': f'opencode:{key}', 'usage': {
        'input_tokens': fresh + hit + write, 'cached_input_tokens': hit,
        'output_tokens': output, 'reasoning_output_tokens': thinking}},
        model, writes=(write, 0), provider=provider)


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


def day_labels(day, ru):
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
    return weekdays[day.weekday()], label


def record_card(s, ru):
    p = frame(s, s['source'] == 'demo')
    day = date.fromisoformat(s['peak_date'])
    weekday, label = day_labels(day, ru)
    p.text(540, 151, weekday, 6, LILAC, 'center')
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


REPORT_CSS = """
:root{color-scheme:dark;--ink:#14112d;--paper:#fff5e3;--dim:#bfb1e5;--line:#403863;--panel:#211c40;
  --lime:#c0ff58;--pink:#ff87bb;--violet:#896bff;--header:78px}
*{box-sizing:border-box}
[hidden]{display:none!important}
html{scroll-padding-top:var(--header)}
body{background:var(--ink);color:var(--paper);font:16px/1.5 system-ui,sans-serif;max-width:1120px;
  margin:auto;padding:0 clamp(16px,4vw,48px);font-variant-numeric:tabular-nums}
a{color:var(--lime)}
img{display:block;width:100%;height:auto}
button,.button{font:600 15px/1.3 system-ui;color:inherit;cursor:pointer;background:none;
  padding:12px 19px;border-radius:30px;border:1px solid var(--line);text-decoration:none}
.primary{color:var(--ink);background:var(--lime);border-color:transparent}
button:hover,.button:hover{border-color:var(--dim);filter:brightness(1.1)}
:focus-visible{outline:3px solid var(--pink);outline-offset:3px}
.story:focus,#post:focus{outline:none}
.story:focus-visible .eyebrow,#post:focus-visible #post-title{text-decoration:underline;text-underline-offset:5px}
h1,h2,h3,p,figure,dl{margin:0}
h1,h2{font-size:clamp(38px,5.5vw,68px);line-height:1.04;letter-spacing:-.035em;font-weight:800;
  margin:16px 0 20px;text-wrap:balance;overflow-wrap:anywhere;color:var(--lime)}
h1{font-size:clamp(50px,7vw,86px)}
h3{font-size:18px;margin:20px 0 10px}
p,small,footer,dt,summary{color:var(--dim)}
p{max-width:68ch}
small{display:block;font-size:14px}
header{height:var(--header);position:sticky;top:0;background:var(--ink);z-index:2}
.brand,.eyebrow,#post-title,#counter{font:700 13px/1.45 ui-monospace,Menlo,monospace;text-transform:uppercase;letter-spacing:.07em}
.brand,.actions,.row{display:flex;align-items:center;gap:10px}
.row{justify-content:space-between}
header .row{height:calc(100% - 14px)}
.brand{font-size:15px;letter-spacing:.02em}
.brand svg{width:24px;fill:var(--lime)}
.brand span,#counter{color:var(--dim)}
.eyebrow{color:var(--pink)}
#progress{display:flex;gap:5px}
#progress a{flex:1;padding:9px 0;margin:-9px 0}
#progress a:after{content:'';display:block;height:4px;border-radius:3px;background:var(--line)}
#progress a.done:after{background:var(--lime)}
#progress a:hover:after{background:var(--pink)}
.story{display:grid;grid-template-columns:1.18fr 1fr;grid-template-areas:'copy card' 'extra extra';
  align-items:center;align-content:center;column-gap:clamp(28px,6vw,80px);
  min-height:min(820px,calc(100svh - var(--header)));padding:clamp(30px,6vh,70px) 0;
  border-bottom:1px solid var(--line)}
.story:nth-child(even){grid-template-columns:1fr 1.18fr;grid-template-areas:'card copy' 'extra extra'}
.story .card{grid-area:card;max-width:100%;justify-self:center;position:relative}
.card img{width:auto;max-width:100%;max-height:68vh;max-height:min(570px,68svh);height:auto;
  border-radius:20px;border:1px solid var(--line);box-shadow:0 20px 54px #08032078}
.card:after{content:'↓ PNG';position:absolute;bottom:14px;right:14px;background:var(--paper);color:var(--ink);
  padding:6px 12px;border-radius:16px;font:700 12px monospace;opacity:0}
.card:is(:focus-visible,:hover):after{opacity:1}
figcaption{grid-area:copy;min-width:0}
.lead{font-size:clamp(17px,2vw,22px);line-height:1.55;color:var(--paper);max-width:34ch}
figcaption small{margin-top:14px}
.next{display:inline-flex;align-items:center;gap:16px;margin-top:30px}
.next span{font-size:19px;line-height:1}
.story details{grid-area:extra;width:100%;margin-top:24px}
details{font-size:15px;min-width:0}
summary{font-weight:600;cursor:pointer;width:fit-content;padding:9px 0}
summary:hover{color:var(--paper)}
details[open] summary{color:var(--paper)}
.detail{margin:8px 0;background:var(--panel);padding:clamp(14px,3vw,30px);border-radius:16px}
dl.rows{margin-top:12px}
.rows .row{padding:9px 0;border-bottom:1px solid var(--line)}
.rows dt,.rank span{overflow-wrap:anywhere}
.rows dd,.rank b{text-align:right;flex-shrink:0}
dd{margin:0;font-weight:650}
.rank{display:grid;gap:10px}
.rank .row{font-size:14px;margin-bottom:5px}
.track{height:8px;background:var(--line);border-radius:8px}
.track i{display:block;background:var(--violet);border-radius:8px;height:100%}
.rank>div:first-child i{background:var(--lime)}
.bars{display:flex;gap:clamp(2px,.5vw,6px);align-items:end;height:128px;
  background:repeating-linear-gradient(to top,var(--line) 0 1px,transparent 1px 33.333%)}
.bars button{flex:1;height:100%;padding:0;border:0;border-radius:0;display:flex;align-items:end;min-width:0}
.bars i{background:var(--violet);width:100%;border-radius:3px 3px 0 0}
.bars .peak i{background:var(--lime)}
.bars button:is(:hover,:focus-visible) i{background:var(--pink)}
.chart output{display:block;color:var(--dim);font-size:13px;margin:6px 0 0;text-align:center}
.ticks{display:grid;margin-top:8px;font:12px monospace;color:var(--dim);text-align:center}
.heat{display:grid;grid-template-columns:2em repeat(24,minmax(0,1fr));gap:3px;align-items:center;text-align:center}
.heat i{height:clamp(12px,2vw,22px);background:#574991;background:color-mix(in srgb,var(--lime) var(--i),#2a224e);border-radius:2px}
.heat small,.heat b{font:12px monospace;color:var(--dim)}
.scroll{overflow:auto}
table{width:100%;font-size:14px;white-space:nowrap;border-collapse:collapse;text-align:right}
td,th{padding:10px 8px;border-bottom:1px solid var(--line)}
td:first-child,th:first-child{text-align:left}
th{color:var(--lime)}
.scroll+small,details p{margin-top:12px}
footer{display:flex;flex-wrap:wrap;gap:8px 18px;font-size:13px;margin:32px 0 8px}
footer a{color:inherit;overflow-wrap:anywhere}
#post{min-height:calc(100svh - var(--header));display:grid;align-content:center;padding:24px 0}
aside{background:var(--panel);border-radius:20px;padding:clamp(18px,4vw,42px)}
#post-title{font-size:16px;color:var(--lime);margin:0}
#post-strip{display:grid;grid-template-columns:repeat(10,1fr);gap:6px;margin:20px 0}
#post-strip img{border-radius:6px}
article{font-size:clamp(16px,1.8vw,21px);white-space:pre-wrap;overflow-wrap:anywhere;border-left:4px solid var(--pink);
  padding-left:1em;margin:1.25em 0;max-width:72ch}
.actions{gap:8px;flex-wrap:wrap;margin-bottom:12px}
#credits img{max-width:210px;border-radius:14px;border:1px solid var(--line);margin:14px 0}
footer{display:flex;flex-wrap:wrap;gap:8px 18px;font-size:13px;margin:24px 0}
footer a{color:var(--dim);overflow-wrap:anywhere}
footer a:last-child{margin-left:auto;color:var(--lime)}
@media(max-width:740px){
 :root{--header:58px}
 .brand{font-size:13px;gap:6px}
 .brand svg{width:19px}
 #counter{font-size:12px}
 button,.button{font-size:14px;padding:11px 15px}
 .story,.story:nth-child(even){grid-template-columns:minmax(0,1fr);grid-template-areas:'card' 'copy' 'extra';
   padding:24px 0;min-height:min(900px,calc(100svh - var(--header)))}
 .story .card{margin-bottom:20px}
 .card img{max-height:44vh;max-height:min(420px,44svh);border-radius:14px}
 figcaption{text-align:center}
 h1,h2{font-size:clamp(30px,8.5vw,46px);margin:8px 0 12px}
 .lead{margin:auto;font-size:16px}
 figcaption small{margin-top:8px;font-size:12px}
 .next{margin-top:18px}
 .story details{margin-top:8px}
 .story summary{margin:auto;font-size:14px}
 .heat{gap:2px}.heat small{font-size:10px;justify-self:center}.heat small:nth-child(odd){visibility:hidden}
 #post-strip{grid-template-columns:repeat(5,1fr);margin:12px 0}
 #post{padding:16px 0}
 article{margin:1em 0}
}
@media(prefers-reduced-motion:no-preference){html{scroll-behavior:smooth}}
"""


POST_SCRIPT = r"""(() => {
  const get = id => document.getElementById(id);
  const ru = document.documentElement.lang === 'ru';
  const steps = Array.from(document.querySelectorAll('main > .story, main > #post'));
  const progress = Array.from(get('progress').children);
  const header = document.querySelector('header');
  let current = -1;
  function followScroll() {
    const marker = header.offsetHeight + Math.min(window.innerHeight * 0.32, 320);
    let active = 0;
    while (active + 1 < steps.length && steps[active + 1].getBoundingClientRect().top <= marker) active++;
    if (current === active) return;
    current = active;
    progress.forEach((link, i) => {
      link.classList.toggle('done', i <= current);
      if (i === current) link.setAttribute('aria-current', 'step');
      else link.removeAttribute('aria-current');
    });
    get('counter').textContent = String(current + 1).padStart(2, '0') + ' / ' + String(steps.length).padStart(2, '0');
  }
  window.addEventListener('scroll', followScroll, {passive:true});
  window.addEventListener('resize', followScroll);
  document.addEventListener('toggle', followScroll, true);
  followScroll();
  document.addEventListener('keydown', e => {
    if (e.altKey || e.ctrlKey || e.metaKey || e.shiftKey || e.target.closest('details')) return;
    if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
    const target = steps[current + (e.key === 'ArrowRight' ? 1 : -1)];
    if (target) {
      e.preventDefault();
      target.focus({preventScroll:true});
      target.scrollIntoView();
    }
  });
  document.querySelectorAll('.bars button').forEach(button => {
    const reveal = () => {
      button.closest('.chart').querySelector('output').textContent = button.getAttribute('aria-label');
    };
    button.onclick = button.onfocus = button.onpointerenter = reveal;
  });
  const caption = get('caption');
  const share = get('share');
  const status = get('post-status');
  const links = Array.from(document.querySelectorAll('a[data-post]'));
  const text = caption.textContent;
  for (const link of links) {
    const img = link.querySelector('img').cloneNode();
    img.title = img.alt;
    get('post-strip').append(img);
  }
  const copy = get('copy');
  copy.hidden = false;
  copy.onclick = async () => {
    try {
      await navigator.clipboard.writeText(text);
      status.textContent = ru ? 'Текст со ссылкой скопирован.' : 'Caption and link copied.';
    } catch {
      const range = document.createRange();
      range.selectNodeContents(caption);
      window.getSelection().removeAllRanges();
      window.getSelection().addRange(range);
      status.textContent = ru ? 'Скопируйте выделенный текст.' : 'Copy the selected caption.';
    }
  };
  if (!navigator.share || !navigator.canShare || !links.length) return;
  const files = links.map(link => {
    const bytes = atob(link.getAttribute('href').split(',')[1]);
    return new File([Uint8Array.from(bytes, c => c.charCodeAt(0))], link.dataset.post, {type: 'image/png'});
  });
  const post = {files, text};
  // A text-only implementation may ignore the files field when text is also present.
  if (!navigator.canShare({files}) || !navigator.canShare(post)) return;
  share.hidden = false;
  get('post-zip').classList.remove('primary');
  status.textContent = ru ? 'Проверьте подпись в приложении перед отправкой.' :
                            'Check that the app kept the caption before sending.';
  share.onclick = async () => {
    share.disabled = true;
    try {
      await navigator.share(post);
    } catch (error) {
      if (error.name !== 'AbortError') {
        status.textContent = ru ? 'Не удалось передать пост. Скачайте ZIP с карточками и текстом.' :
                                  'Could not share the post. Download the ZIP with cards and caption.';
      }
    } finally {
      share.disabled = false;
    }
  };
})();"""


def post_cards(cards):
    names = [name for name in cards if name != 'credits']
    if len(names) > 10 and 'context' in names:
        names.remove('context')  # Keep the token card when all eleven stats are available.
    return {name: f'{i:02}-{name}.png' for i, name in enumerate(names[:10], 1)}


def fill_post(page, body):
    """Use only the selected, embedded PNGs. Updating a roast never reads session logs."""
    before, start, rest = page.partition('<!--post-->')
    _, end, after = rest.partition('<!--/post-->')
    # Older reports put the post before the gallery. Never scan the old caption or ZIP.
    images = re.findall(r'data-post="(\d{2}-[a-z]+\.png)" href="data:image/png;base64,([A-Za-z0-9+/=]+)"', before + after)
    if not start or not end or len(images) > 10 or not body.strip():
        raise ValueError('Expected a Vibe Wrapped report and a non-empty roast.')
    ru = '<html lang="ru">' in before
    body = body.replace('\r\n', '\n').replace('\r', '\n').strip()
    link = f'https://{REPO}'
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as archive:
        for name, encoded in images:
            archive.writestr(name, base64.b64decode(encoded, validate=True))
        archive.writestr('post.txt', f'{body}\n\n{link}')
    data = base64.b64encode(buf.getvalue()).decode('ascii')
    title = 'Твоя прожарка' if ru else 'Your roast'
    share = 'Поделиться постом' if ru else 'Share post'
    copy = 'Скопировать текст' if ru else 'Copy caption'
    download = 'Скачать пост' if ru else 'Download post'
    hint = ('В архиве — карточки по порядку и подпись в post.txt.' if ru else
            'The ZIP includes numbered cards and the caption in post.txt.')
    widget = f'''<aside aria-labelledby="post-title">
<h2 id="post-title">{title}</h2>
<article id="caption">{escape(body)}\n\n<a href="{link}">{link}</a></article>
<h3>{'Поделиться итогами' if ru else 'Share your year'} · {len(images)} PNG</h3>
<div id="post-strip"></div>
<div class="actions"><button id="share" class="primary" hidden>{share}</button>
<a id="post-zip" class="button primary" download="vibe-wrapped.zip" href="data:application/zip;base64,{data}">{download} · ZIP</a>
<button id="copy" hidden>{copy}</button></div>
<small id="post-status" role="status">{hint}</small></aside>'''
    return before + start + widget + end + after


def report_rows(metrics):
    return '<dl class="rows">' + ''.join(
        f'<div class="row"><dt>{escape(k)}</dt><dd>{escape(fmt(v))}</dd></div>'
        for k, v in metrics if v is not None) + '</dl>'


def report_bars(values, labels, step=1, suffix=''):
    high = max(values) or 1
    bars, ticks, selected = [], [], ''
    for i, (n, label) in enumerate(zip(values, labels)):
        peak = 'peak' if n == high else ''
        title = label + suffix + ' · ' + fmt(n)
        if peak and not selected:
            selected = title
        bars.append(f'<button class="{peak}" aria-label="{title}"><i style="height:{100*n/high:.2f}%"></i></button>')
        ticks.append(f'<span>{label if i % step == 0 else ""}</span>')
    return ('<div class="chart"><div class="bars">' + ''.join(bars) + '</div>'
            f'<div class="ticks" style="grid-template-columns:repeat({len(values)},1fr)">' + ''.join(ticks) +
            f'</div><output>{selected}</output></div>')


def report_ranking(items, formatter=fmt):
    ranked = sorted(items.items(), key=lambda item: -item[1])
    high = ranked[0][1] or 1
    bars = []
    for name, amount in ranked[:5]:
        bars.append(f'<div><div class="row"><span>{escape(name)}</span><b>{escape(formatter(amount))}</b></div>'
                    f'<div class="track"><i style="width:{100*amount/high:.2f}%"></i></div></div>')
    return '<div class="rank">' + ''.join(bars) + '</div>'


def story_facts(s, ru):
    """Each story uses only the aggregates behind its card."""
    def t(en, rus):
        return rus if ru else en

    n = s['messages']
    weekday, day = day_labels(date.fromisoformat(s['peak_date']), ru)
    day = day.lower() if ru else day.title()
    title, _, count = badge(s, False)
    share = f'{count/n:.0%}'
    intro = {
        'FIRST CONTACT': t(f'Your first recorded message was on {s["first"]}.',
                           f'Первое сообщение в истории за год — {s["first"]}.'),
        'NIGHT OWL': t(f'You sent {share} of your messages between midnight and 6 AM.',
                       f'С полуночи до шести утра ты отправил {share} всех сообщений.'),
        'WEEKEND BOSS': t(f'{share} of your messages landed on weekends.',
                          f'На субботу и воскресенье пришлось {share} всех сообщений.'),
        'STREAK MASTER': t(f'You chatted with agents for {count} days in a row.',
                           f'Дней подряд, когда ты писал агентам, — {count}.'),
        'EARLY BIRD': t(f'You sent {share} of your messages between 6 and 11 AM.',
                        f'С шести до одиннадцати утра ты отправил {share} всех сообщений.'),
        'ONE MORE FIX': t(f'Your busiest day was {day} with {fmt(count)} messages.',
                          f'{day} ты отправил {fmt(count)} {ru_messages(count)} за один день.'),
    }[title]
    hour, peak, weekend = s['peak_hour'], s['peak_messages'], s['weekend']
    at, messages = f'{hour:02}:00', s['hours'][hour]
    facts = {
        'wrapped': (s['title'].capitalize(), intro),
        'rhythm': (t(f'Peak hour · {at}', f'Пик в {at}'),
                   t(f'{fmt(messages)} of your messages landed between {at} and {hour:02}:59.',
                     f'С {at} до {hour:02}:59 ты отправил {fmt(messages)} {ru_messages(messages)}.')),
        'weekend': (t(f'{weekend/n:.0%} on weekends', f'{weekend/n:.0%} в выходные'),
                    t(f'Saturday and Sunday accounted for {fmt(weekend)} of {fmt(n)} messages.',
                      f'В субботу и воскресенье ты отправил {fmt(weekend)} из {fmt(n)} сообщений.')),
        'record': (f'{weekday.capitalize()}, {day}', t(f'Your busiest day reached {fmt(peak)} messages.',
                                                      f'В этот день ты отправил {fmt(peak)} {ru_messages(peak)}. Это твой рекорд.')),
    }
    if s['sources']:
        leader = max(s['sources'], key=lambda k: s['sources'][k]['messages'])
        pct = f"{s['sources'][leader]['messages']/n:.0%}"
        facts['sources'] = (leader, t(f'{pct} of your messages went to this agent.',
                                      f'На этого агента пришлось {pct} твоих сообщений.'))
    if s['subagent_chats']:
        count = fmt(s['subagent_chats'])
        facts['agents'] = (t('Your team', 'Твоя команда'),
                           t(f'Codex recorded {count} subagent chats alongside your main sessions.',
                             f'Помимо основных сессий Codex сохранил ещё {count} чатов субагентов.'))
    if s['tool_calls']:
        calls = s['tool_calls']
        total = sum(calls.values())
        pct = f"{calls.get('subagent', 0)/total:.0%}"
        facts['tools'] = (t(f'{fmt(total)} operations', 'За кулисами'),
                          t(f'Subagents accounted for {pct} of tool calls in Codex.',
                            f'На субагентов пришлось {pct} вызовов инструментов в Codex.'))
    if s['main_compactions']:
        high = s['max_compactions_in_chat']
        facts['context'] = (t('A fresh start', 'С чистого листа'),
                            t(f'The most context compactions in a single Codex chat was {high}.',
                              f'Рекорд по числу сжатий контекста в одном чате Codex — {high}.'))
    if s['swearing']:
        sw = s['swearing']
        flagged, checked = fmt(sw['flagged']), fmt(sw['checked'])
        facts['swearing'] = (t(f'{rate_label(sw)} with strong language', f'{rate_label(sw)} с крепкими выражениями'),
                             t(f'The filter flagged {flagged} out of {checked} messages.',
                               f'Фильтр нашёл совпадения в {flagged} из {checked} сообщений.'))
    if s['phrases']:
        word = max(s['phrases'], key=s['phrases'].get)
        count = s['phrases'][word]
        heading = {'.': t('Just a period', 'Одна точка'), '?': t('Just a question mark', 'Один вопросительный знак')}
        facts['phrases'] = (heading.get(word, t(f'“{word}”', f'«{word}»')),
                            t(f'You sent {fmt(count)} messages with just “{word}”.',
                              f'Ты отправил {fmt(count)} {ru_messages(count)} с одной лишь репликой «{word}».'))
    if s['tokens']:
        total = sum(s['tokens'].get(k, 0) for k in ('input_tokens', 'output_tokens', 'unsplit_tokens'))
        cost = s['api_equivalent']
        if cost:
            pct = '100%' if cost['priced_tokens'] == total else f"{min(99.9, cost['priced_tokens'] / total * 100):.1f}%"
            facts['tokens'] = (t('API estimate', 'По ценам API') + ' · ' + usd(cost['standard_usd']),
                               t(f'Public rates cover {pct} of {fmt(total)} tokens. Actual charges may differ.',
                                 f'Всего токенов — {fmt(total)}. Тарифы известны для {pct}. Фактические расходы могут отличаться.'))
        else:
            facts['tokens'] = (fmt(total), t('Tokens recorded. No rates available for these records.',
                                             'Столько токенов нашлось в истории. Данных для оценки стоимости не хватает.'))
    return facts


def story_details(s, ru, metrics, comparisons, breakdown, heat, labels):
    """Keep the original breakdowns beside the card they explain."""
    def t(en, rus):
        return rus if ru else en

    details = {}

    def add(key, title, content):
        details.setdefault(key, []).append((title, content))

    add('wrapped', t('Year in numbers', 'Год в цифрах'), report_rows(metrics['totals']))
    if breakdown:
        add('sources' if len(s['sources']) > 1 else 'wrapped',
            t('By agent', 'По агентам'), breakdown)
    hours = report_bars(s['hours'], [f'{i:02}' for i in range(24)], 4, ':00')
    months = report_bars(s['months'], t('Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec',
                                         'Янв Фев Мар Апр Май Июн Июл Авг Сен Окт Ноя Дек').split())
    weekdays = report_bars(s['weekdays_mon_sun'], labels)
    add('rhythm', t('Messages by local hour', 'Сообщения по часам'),
        f'{hours}<div class="heat">{heat}</div>')
    add('weekend', t('By weekday', 'По дням недели'), weekdays)
    add('record', t('Messages by month', 'Сообщения по месяцам'), months + report_rows(metrics['rhythm']))
    if metrics['agents']:
        key = next((name for name, field in [('agents', 'subagent_chats'), ('tools', 'tool_calls'),
                                              ('context', 'main_compactions'), ('sources', 'sources')]
                    if s[field] and (name != 'sources' or len(s['sources']) > 1)), 'wrapped')
        add(key, t('Codex activity', 'Активность в Codex'), report_rows(metrics['agents']))
    if s['swearing']:
        add('swearing', t('Messages checked', 'Проверка сообщений'), report_rows(metrics['swearing']))
    if s['phrases']:
        add('phrases', t('Short replies', 'Короткие реплики'), report_rows(metrics['phrases']))
    if s['tokens']:
        cost = s['api_equivalent']
        chart = report_ranking(cost['usd_by_model'], usd) if cost else ''
        add('tokens', t('Token breakdown', 'Расход токенов'), chart + report_rows(metrics['tokens']))
        if comparisons:
            add('tokens', t('Rate check', 'Сверка тарифов') + f' · models.dev · {MODELS_DEV_DATE}',
                report_rows(comparisons))
    result = {}
    for key, items in details.items():
        heading = items[0][0]
        body = items[0][1] + ''.join(f'<h3>{label}</h3>{html}' for label, html in items[1:])
        result[key] = f'<details><summary>{heading}</summary><div class="detail">{body}</div></details>'
    return result


def story_flow(cards, facts, details, ru):
    def t(en, rus):
        return rus if ru else en

    selected = post_cards(cards)
    names = [name for name in (cards or facts) if name != 'credits']
    steps, stories = [], []
    credits = ''

    def image(name):
        url = 'data:image/png;base64,' + base64.b64encode(cards[name]).decode('ascii')
        attr = f' data-post="{selected[name]}"' if name in selected else ''
        label = card_title(name, ru)
        hint = t('Save PNG', 'Сохранить PNG')
        return (f'<a class="card" title="{hint}"{attr} href="{url}" download="{name}.png">'
                f'<img src="{url}" alt="{label}" width="1080" height="1350"></a>')

    for i, name in enumerate(names):
        label = card_title(name, ru)
        steps.append(f'<a href="#{name}" aria-label="{label}" title="{label}"></a>')
        title, text = facts[name]
        tag = 'h1' if i == 0 else 'h2'
        card = image(name) if cards else ''
        target = names[i+1] if i+1 < len(names) else 'post'
        button = t('Next', 'Дальше')
        hint = ''
        if i == 0:
            hint = '<small>' + t('Select any card to save its PNG.', 'Нажми на любую карточку, чтобы сохранить PNG.') + '</small>'
            button = t('Start', 'Листать')
        if target == 'post':
            button = t('See my roast', 'К прожарке')
        stories.append(f'''<figure class="story" id="{name}" tabindex="-1">
{card}{details.get(name, '')}
<figcaption><div class="eyebrow">{label}</div>
<{tag}>{escape(title)}</{tag}><p class="lead">{escape(text)}</p>{hint}
<a href="#{target}" class="button next{' primary' if i == 0 or target == 'post' else ''}">{button} <span>↓</span></a>
</figcaption></figure>''')
    finale = t('Your roast', 'Твоя прожарка')
    steps.append(f'<a href="#post" aria-label="{finale}" title="{finale}"></a>')
    if 'credits' in cards:
        title = t('Closing card', 'Финальная карточка')
        credits = f'<details id="credits"><summary>{title}</summary>{image("credits")}</details>'
    return ''.join(steps), ''.join(stories), credits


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
    projects = s['projects']
    if projects and s['sessions_with_project'] < s['sessions']:
        projects = fmt(projects) + '+'
    totals = [
        (t('First message', 'Первое сообщение'), s['first']), (t('Last message', 'Последнее сообщение'), s['last']),
        (t('Messages', 'Сообщений'), s['messages']), (t('Sessions', 'Сессий'), s['sessions']),
        (t('Projects found', 'Проектов'), projects), (t('Active days', 'Активных дней'), s['active_days'])
    ]
    rhythm = [
        (t('Longest streak, days', 'Дней подряд'), s['longest_streak']),
        (t('Longest gap, full days', 'Дней без сообщений подряд'), s['longest_quiet_days']),
        (t('Most messages in a chat', 'Рекорд сообщений в чате'), s['max_messages_in_chat']),
        (t('Busiest day', 'Самый активный день'), s['peak_date']),
        (t('Messages that day', 'Сообщений за этот день'), s['peak_messages']),
        (t('Weekend messages', 'В выходные'), s['weekend']),
        (t('Midnight to 06:00', 'С полуночи до 06:00'), s['night_00_06'])]
    agents = [(name, value) for name, value in [
        (t('Subagent chats', 'Сессий субагентов'), s['subagent_chats']),
        (t('Concurrent chats, at least', 'Чатов параллельно, минимум'), s['peak_parallel_chats']),
        (t('Main compactions', 'Сжатий основного агента'), s['main_compactions']),
        (t('Most compactions in one chat', 'Максимум сжатий за чат'), s['max_compactions_in_chat'])
    ] if value is not None]
    if s['tool_calls']:
        agents.extend([(t('Main operations', 'Операций Codex'), s['tool_calls'].get('main')),
                       (t('Subagent operations', 'Операций субагентов'), s['tool_calls'].get('subagent'))])
    tokens, comparisons, swearing, phrases = [], [], [], []
    if s['tokens']:
        u = s['tokens']
        if u.get('input_tokens') or u.get('output_tokens'):
            tokens.extend([(t('Input tokens', 'Входных токенов'), u.get('input_tokens', 0)),
                            (t('Of which cached', 'Из них в кеше'), u.get('cached_input_tokens', 0)),
                            (t('Output tokens', 'Выходных токенов'), u.get('output_tokens', 0)),
                            (t('Of which reasoning', 'Из них на рассуждения'), u.get('reasoning_output_tokens', 0))])
        if u.get('unsplit_tokens'):
            tokens.append((t('Tokens without breakdown', 'Токенов без разбивки'), u['unsplit_tokens']))
        if s['model_responses']:
            tokens.extend((t('Responses: ', 'Ответов: ')+k, v) for k, v in s['model_responses'].items())
    estimate = s['api_equivalent']
    if estimate:
        tokens.append((t('API equivalent', 'Эквивалент по API'), usd(estimate['standard_usd'])))
        if estimate['unpriced_tokens']:
            tokens.append((t('Tokens without a rate', 'Токенов без тарифа'), estimate['unpriced_tokens']))
        tokens.extend((k + ' / API', usd(v)) for k, v in estimate['usd_by_model'].items())
        check = estimate['models_dev']
        if check['priced_tokens']:
            comparisons.append((t('Tokens priced by models.dev', 'Токенов с ценой в models.dev'), check['priced_tokens']))
        if check['compared_tokens']:
            delta = check['delta_usd']
            diff = ('+' if delta > 0 else '−') + usd(abs(delta)) if delta else '$0.00'
            comparisons.extend([(t('Tokens compared', 'Сверено токенов'), check['compared_tokens']),
                            (t('Same responses · direct', 'Те же ответы · прямой API'), usd(check['direct_usd'])),
                            (t('Same responses · models.dev', 'Те же ответы · models.dev'), usd(check['compared_usd'])),
                            (t('Difference · models.dev − direct', 'Разница · models.dev − прямой API'), diff)])
    if s['swearing']:
        sw = s['swearing']
        label = t('Messages with strong language', 'Сообщений с крепкими выражениями')
        swearing.append((f"{label} · {sw['flagged']} / {sw['checked']}", rate_label(sw)))
    if s['phrases']:
        phrases.extend((t(f'Messages: “{k}”', f'Сообщения «{k}»'), v) for k, v in s['phrases'].items())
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
    coverage = ''
    if s['projects']:
        known, total = fmt(s['sessions_with_project']), fmt(s['sessions'])
        coverage += '<p>' + t(f'Project identified for {known} of {total} sessions. Matching folders and recognized worktrees or clones count once across agents.',
                               f'Проект определён для {known} из {total} сессий. Одинаковые папки, распознанные worktree и копии репозитория считаются один раз.') + '</p>'
    if s['unavailable']:
        coverage += '<p>' + t('Could not read: ', 'Не удалось прочитать: ') + ', '.join(s['unavailable']) + '</p>'
    facts = story_facts(s, ru)
    metrics = {'totals': totals, 'rhythm': rhythm, 'agents': agents, 'tokens': tokens,
               'swearing': swearing, 'phrases': phrases}
    details = story_details(s, ru, metrics, comparisons, breakdown, heat, labels)
    steps, stories, credits = story_flow(cards, facts, details, ru)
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
        notes += t(' API estimates use public text rates. Models without a rate are excluded. '
                   'The comparison covers only responses with both direct and models.dev rates.',
                   ' Стоимость по API оценена по открытым текстовым тарифам. Модели без цены исключены. '
                   'В сверку входят только ответы с известной ценой и у разработчика, и в models.dev.')
        notes += f' <a href="https://developers.openai.com/api/docs/pricing">OpenAI · {RATE_DATE}</a>'
        notes += f' <a href="https://platform.claude.com/docs/en/about-claude/pricing">Anthropic · {CLAUDE_RATE_DATE}</a>'
        notes += f' <a href="https://models.dev/">models.dev · {MODELS_DEV_DATE}</a>'
    lang = 'ru' if ru else 'en'
    digest = base64.b64encode(hashlib.sha256(POST_SCRIPT.encode()).digest()).decode('ascii')
    year = str(s['year']) + (' / DEMO' if s['source'] == 'demo' else '')
    page = f'''<!doctype html><html lang="{lang}"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'; script-src 'sha256-{digest}'; base-uri 'none'; form-action 'none'">
<title>Vibe Wrapped {s['year']}</title><style>{REPORT_CSS}</style>
<header><div class="row"><div class="brand"><svg viewBox="0 0 24 20" aria-hidden="true"><path fill-rule="evenodd"
 d="M2 0H22V3H24V16H14V18H19V20H5V18H10V16H0V3H2ZM3 3V13H21V3ZM6 5H8V9H6ZM16 5H18V9H16ZM9 10H15V12H9Z"/></svg>Vibe Wrapped <span>{year}</span></div>
<span id="counter"></span></div><nav id="progress" aria-label="{t('Story progress', 'Ход истории')}">{steps}</nav></header>
<main>{stories}
<div id="post" tabindex="-1"><!--post--><!--/post--></div></main>
{credits}
<details><summary>{t('Data and methodology', 'Данные и методика')}</summary>
<p>{notes}</p>{coverage}
<p>{s['source']} · {t('Skipped records or files', 'Пропущено записей или файлов')} · {s['skipped_records_or_files']}</p>
</details>
<footer><a href="https://{REPO}#{'ru' if ru else 'english'}">{REPO}</a>
<a href="https://{CHANNEL}">{CHANNEL}</a><a href="#wrapped">{t('Back to top', 'В начало')} ↑</a></footer>
<script>{POST_SCRIPT}</script></html>'''
    return fill_post(page, roast(s, ru))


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
    if len(sys.argv) == 3 and sys.argv[1] == 'post':
        path = Path(sys.argv[2]) / 'index.html'
        try:
            page = fill_post(path.read_text(encoding='utf-8'), sys.stdin.buffer.read().decode('utf-8-sig'))
        except (ValueError, OSError) as exc:
            raise SystemExit(str(exc)) from exc
        path.write_text(page, encoding='utf-8')
        return
    if len(sys.argv) != 1:
        raise SystemExit('Run without arguments or use: post REPORT_FOLDER < roast.txt')
    home = Path(os.getenv('CODEX_HOME') or Path.home() / '.codex')
    activity, source = collect_all(home, 2026)
    script = Path(__file__)
    ru = script.stem.endswith('_ru')
    folder = render(activity, source, ru).name
    print(folder)
    if script.name in ('wrapped_en.py', 'wrapped_ru.py'):
        # Keep stdout usable as a path for callers that capture it.
        command = f'python3 -I -S {script.name} post {folder}'
        hint = ('Чтобы добавить прожарку из чата в пост, передай её без личных подробностей через stdin в UTF-8'
                if ru else 'To include the chat roast in the post, pass it without private details via UTF-8 stdin')
        print(f'{hint} → {command}', file=sys.stderr)


# Text prices from https://models.dev/api.json. Refresh with scripts/update_prices.py.
# MIT License
#
# Copyright (c) 2025 models.dev
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.
# BEGIN generated models.dev prices
MODELS_DEV_DATE = '2026-12-28'
MODELS_DEV_DATA = b'''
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
4f/8z/8CLkyadg==
'''
# END generated models.dev prices


if __name__ == '__main__':
    main()
