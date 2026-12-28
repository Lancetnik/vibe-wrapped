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
        metrics.append((t('API equivalent', 'Эквивалент по API'), usd(estimate['standard_usd'])))
        if estimate['unpriced_tokens']:
            metrics.append((t('Tokens without a rate', 'Токенов без тарифа'), estimate['unpriced_tokens']))
        metrics.extend((k + ' / API', usd(v)) for k, v in estimate['usd_by_model'].items())
        check = estimate['models_dev']
        if check['priced_tokens']:
            metrics.append((t('Tokens priced by models.dev', 'Токенов с ценой в models.dev'), check['priced_tokens']))
        if check['compared_tokens']:
            delta = check['delta_usd']
            diff = ('+' if delta > 0 else '−') + usd(abs(delta)) if delta else '$0.00'
            metrics.extend([(t('Tokens compared', 'Сверено токенов'), check['compared_tokens']),
                            (t('Same responses · direct', 'Те же ответы · прямой API'), usd(check['direct_usd'])),
                            (t('Same responses · models.dev', 'Те же ответы · models.dev'), usd(check['compared_usd'])),
                            (t('Difference · models.dev − direct', 'Разница · models.dev − прямой API'), diff)])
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
        notes += t(' API estimates use public text rates. Models without a rate are excluded. '
                   'The comparison covers only responses with both direct and models.dev rates.',
                   ' Стоимость по API оценена по открытым текстовым тарифам. Модели без цены исключены. '
                   'В сверку входят только ответы с известной ценой и у разработчика, и в models.dev.')
        notes += f' <a href="https://developers.openai.com/api/docs/pricing">OpenAI · {RATE_DATE}</a>'
        notes += f' <a href="https://platform.claude.com/docs/en/about-claude/pricing">Anthropic · {CLAUDE_RATE_DATE}</a>'
        notes += f' <a href="https://models.dev/">models.dev · {MODELS_DEV_DATE}</a>'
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
NWsT/s///C9+56/z
'''
# END generated models.dev prices


if __name__ == '__main__':
    main()
