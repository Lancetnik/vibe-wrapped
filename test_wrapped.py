import base64
import hashlib
import io
import json
import os
import re
import sqlite3
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile
import zlib
from contextlib import closing
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import wrapped
from scripts.update_prices import catalog


class PromptTest(unittest.TestCase):
    def test_published_prompts_link_main_generator(self):
        readme = Path(wrapped.__file__).with_name('README.md').read_text(encoding='utf-8')
        prompts = re.findall(r'```text\n(.*?)```', readme, re.DOTALL)
        self.assertEqual(len(prompts), 2)
        url = 'https://raw.githubusercontent.com/Lancetnik/vibe-wrapped/main/wrapped.py'
        for lang, prompt in [('en', prompts[0]), ('ru', prompts[1])]:
            self.assertIn(url, prompt.splitlines())
            self.assertNotIn('SHA-256', prompt)
            self.assertIn(f'wrapped_{lang}.py', prompt)
            self.assertNotIn('stdin', prompt)
            self.assertNotIn(f'wrapped_{lang}.py post ', prompt)
            self.assertNotIn('--', prompt)


class WrappedTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        # Keep collect_all fixtures isolated from installed desktop clients.
        env = patch.dict(os.environ, APPDATA=str(self.root), XDG_CONFIG_HOME=str(self.root))
        env.start()
        self.addCleanup(env.stop)
        self.home = self.root / 'fake codex'
        self.home.mkdir()

    def rollout(self, tid, events, source: object = 'cli', archive=False, **meta):
        folder = self.home / ('archived_sessions' if archive else 'sessions/2026/01/01')
        folder.mkdir(parents=True, exist_ok=True)
        header = {'type': 'session_meta', 'payload': {'id': tid, 'source': source, **meta}}
        records = [header] + [{'timestamp': stamp, 'type': 'event_msg', 'payload': payload}
                              for stamp, payload in events]
        path = folder / f'rollout-{tid}.jsonl'
        path.write_text(''.join(json.dumps(r) + '\n' for r in records), encoding='utf-8')
        return path

    def test_rollouts(self):
        msg = {'type': 'user_message', 'message': 'never print this'}
        when = '2026-01-03T02:00:00'
        item = {'type': 'item_completed', 'item': {'type': 'UserMessage', 'id': 'example'}}
        self.rollout('chat', [(when, msg), (when, item), (when, {'type': 'agent_message'})])
        self.rollout('sub', [(when, msg)], source={'subagent': {'thread_spawn': {}}})
        self.rollout('copy', [(when, item)])
        self.rollout('fork', [(when, msg), ('2026-01-04T06:00:00', msg)],
                     forked_from_id='chat', timestamp='2026-01-04T04:00:00')
        path = self.rollout('old', [('2025-12-31T23:59:59', msg), ('2026-01-01T23:00:00', msg),
                                    ('2027-01-01T00:00:00', msg)], archive=True)
        with path.open('ab') as stream:
            stream.write(b'{"type":"event_msg",')
        activity, source = wrapped.collect(self.home, 2026)
        self.assertEqual(source, 'jsonl')
        s = activity.summary()
        self.assertEqual((s['messages'], s['sessions'], s['longest_streak']), (3, 3, 2))
        self.assertEqual((s['night_00_06'], s['weekend'], s['skipped_records_or_files']), (1, 2, 1))
        self.assertEqual((s['first'], s['last']), ('2026-01-01', '2026-01-04'))
        self.assertNotIn('never print', str(s))

    def test_sqlite_preferred_and_read_only(self):
        ms = int(datetime(2026, 3, 1, 12).timestamp() * 1000)
        state = self.home / 'state_12.sqlite'
        history = self.home / 'thread_history_1.sqlite'
        (self.home / 'state_5.sqlite').touch()
        with closing(sqlite3.connect(state)) as db:
            db.execute('CREATE TABLE threads(id TEXT, source TEXT)')
            db.executemany('INSERT INTO threads VALUES(?, ?)', [('a', '"cli"'), ('b', '{"subagent":"review"}')])
            db.commit()
        with closing(sqlite3.connect(history)) as db:
            db.execute('CREATE TABLE thread_items(thread_id, item_id, item_type, created_at_ms)')
            db.executemany('INSERT INTO thread_items VALUES(?,?,?,?)', [
                ('a', 'one', 'userMessage', ms), ('a', 'one', 'userMessage', ms),
                ('a', 'two', 'agentMessage', ms), ('b', 'three', 'userMessage', ms),
                ('a', 'four', 'userMessage', 1000), ('unknown', 'five', 'userMessage', ms)])
            db.commit()
        self.rollout('also', [('2026-01-01T23:00:00', {'type': 'user_message'})])
        before = history.read_bytes()
        activity, source = wrapped.collect(self.home, 2026)
        self.assertEqual(source, 'sqlite')
        self.assertEqual(activity.summary()['messages'], 1)
        self.assertEqual(activity.summary()['first'], '2026-03-01')
        self.assertEqual(history.read_bytes(), before)

    def test_native_metrics_with_rollout_supplement(self):
        start = int(datetime(2026, 2, 1, 9).timestamp())
        with closing(sqlite3.connect(self.home / 'state_5.sqlite')) as db:
            db.execute('CREATE TABLE threads(id TEXT, source TEXT, cwd TEXT)')
            db.executemany('INSERT INTO threads VALUES(?, ?, ?)', [
                ('a', 'cli', 'redaction-canary'), ('b', 'cli', 'redaction-canary'),
                ('worker', '{"subagent":"review"}', 'private'),
                ('guard', '{"subagent":{"other":"guardian"}}', 'private')])
            db.commit()
        with closing(sqlite3.connect(self.home / 'thread_history_1.sqlite')) as db:
            db.execute('CREATE TABLE thread_items(thread_id, item_id, item_type, created_at_ms, item_json)')
            db.execute('CREATE TABLE thread_turns(thread_id, started_at, completed_at)')
            db.executemany('INSERT INTO thread_turns VALUES(?,?,?)', [
                ('a', start, start+40), ('b', start+10, start+50), ('worker', start, start+35)])
            rows = [('a', 'userMessage'), ('b', 'userMessage'), ('a', 'commandExecution'),
                    ('worker', 'fileChange'), ('guard', 'commandExecution'), ('a', 'contextCompaction')]
            db.executemany('INSERT INTO thread_items VALUES(?,?,?,?,?)', [
                (tid, i, typ, start*1000, '{"content":[{"text":"Да!"}]}') for i, (tid, typ) in enumerate(rows)])
            db.commit()
        path = self.rollout('a', [('2026-02-01T09:00:00', {'type': 'user_message'})])
        with path.open('a', encoding='utf-8') as stream:
            stream.write(json.dumps({'type': 'token_usage_record', 'timestamp': '2026-02-01T09:01:00',
                                     'payload': {'response_id': 'test', 'usage': {'input_tokens': 100}}}))
        stats = wrapped.collect(self.home, 2026)[0].summary()
        self.assertEqual(stats['messages'], 2)
        self.assertEqual(stats['phrases'], {'да': 2})
        self.assertEqual(stats['peak_parallel_chats'], 2)
        self.assertEqual(stats['tool_calls'], {'main': 1, 'subagent': 1})
        self.assertEqual(stats['tokens']['input_tokens'], 100)
        self.assertEqual(stats['main_compactions'], 1)
        self.assertNotIn('redaction-canary', str(stats))

    def test_rollout_metrics_and_redaction(self):
        when = '2026-03-20T19:11:12'
        msg = {'type': 'user_message', 'message': 'go'}
        marker = 'redaction-canary'
        path = self.rollout('chat', [(when, msg), (when, dict(msg, message=marker))], cwd=str(self.root / marker))
        usage = {'input_tokens': 100, 'cached_input_tokens': 70, 'output_tokens': 40,
                 'reasoning_output_tokens': 12}
        with path.open('a', encoding='utf-8') as stream:
            for kind, payload in [('turn_context', {'model': marker}),
                                  ('token_usage_record', {'response_id': 'abc', 'usage': usage}),
                                  ('token_usage_record', {'response_id': 'abc', 'usage': usage}),
                                  ('compacted', {}), ('response_item', {'type': 'function_call', 'call_id': 'id'})]:
                stream.write(json.dumps({'type': kind, 'timestamp': when, 'payload': payload})+'\n')
        self.rollout('bot', [(when, msg)], source={'subagent': {'other': 'guardian'}})
        self.rollout('worker', [(when, msg)], source={'subagent': 'review'})
        for lang in ('ru', 'en'):
            result = self.cli(lang)
            self.assertEqual(result.returncode, 0, result.stderr)
            out = self.root / result.stdout.decode().strip()
            self.assertIn(f'wrapped_{lang}.py post {out.name}'.encode(), result.stderr)
            raw = (out / 'summary.json').read_text(encoding='utf-8')
            page = (out / 'index.html').read_text(encoding='utf-8')
            self.assertNotIn(marker, raw + page)
            stats = json.loads(raw)
            self.assertEqual(stats['tokens'], usage)
            self.assertEqual(stats['model_responses'], {'other': 1})
            self.assertEqual(stats['phrases'], {'go': 1})
            self.assertEqual(stats['messages'], 2)
            self.assertEqual(stats['subagent_chats'], 1)
            self.assertEqual(stats['tool_calls'], {'main': 1})
            self.assertEqual(stats['main_compactions'], 1)
            self.assertTrue((out / 'phrases.png').exists())
            self.assertEqual(stats['weekday_hours'][4][19], 2)
            self.assertEqual(stats['months'][2], 2)
            self.assertEqual(stats['projects'], 1)
            self.assertEqual(stats['sessions_with_project'], 1)

    def test_models_dev_cross_check_matches_only_common_responses(self):
        rates = {'openai': {'gpt-5.4': {'input': 3, 'output': 15}},
                 'router': {'gpt-5.4': {'input': 4, 'output': 15}}}
        a = wrapped.Activity(2026)
        a.add(datetime(2026, 1, 1), 'chat')
        with patch.object(wrapped, 'price_catalog', return_value=rates):
            event = {'response_id': 'a', 'usage': {'input_tokens': 100000}}
            a.token_record(event, 'gpt-5.4', provider='openai-codex')
            a.token_record(event, 'gpt-5.4')
            a.token_record(dict(event, response_id='b'), 'gpt-5.4', provider='router')
            a.token_record(dict(event, response_id='c'), 'gpt-5.5')
            a.token_record(dict(event, response_id='d'), 'private-model', provider='private-service')
        a.usage['unsplit_tokens'] += 10
        merged = wrapped.Activity(2026)
        merged.merge('Pi', a)
        stats = merged.summary()
        estimate = stats['api_equivalent']
        self.assertEqual(estimate['standard_usd'], 1.15)
        self.assertEqual(estimate['unpriced_tokens'], 100010)
        self.assertEqual(estimate['models_dev'], {
            'rate_date': wrapped.MODELS_DEV_DATE, 'priced_tokens': 200000, 'usd': .7,
            'compared_tokens': 100000, 'direct_usd': .25, 'compared_usd': .3, 'delta_usd': .05})
        self.assertNotIn('private', str(stats))
        for ru in (True, False):
            page = wrapped.report(dict(stats, title='Test', source='all'), {}, ru)
            self.assertIn('models.dev', page)
            self.assertIn('+$0.05', page)

    def test_models_dev_tiers_cache_and_reasoning(self):
        base = {'input': 1, 'output': 2, 'context_over_200k': {'input': 99, 'output': 99},
                'tiers': [{'tier': {'type': 'context', 'size': 272000}, 'input': 3, 'output': 4,
                           'cache_read': .1, 'cache_write': 5, 'reasoning': 6}]}
        def prices(cost):
            model = {'modalities': {'input': ['text'], 'output': ['text']}, 'cost': cost}
            return catalog({'router': {'models': {'model': model}}})
        rate = prices(base)['router']['model']
        counts = dict(input_tokens=272000, cached_input_tokens=20, output_tokens=30, reasoning_output_tokens=10)
        self.assertAlmostEqual(wrapped.catalog_cost(rate, counts, (5, 0)), .27206)
        counts['input_tokens'] += 1
        self.assertAlmostEqual(wrapped.catalog_cost(rate, counts, (5, 3)),
                               (271973*3 + 20*.1 + 5*5 + 3*6 + 20*4 + 10*6) / 1e6)
        self.assertFalse(prices({'input': 0, 'output': 0}))
        for invalid in (-1, float('nan'), True):
            with self.assertRaises(ValueError):
                prices(dict(base, input=invalid))

    def test_models_dev_embedded_prices_are_reachable(self):
        prices = wrapped.price_catalog()
        self.assertIn('openrouter', prices)
        for provider, models in prices.items():
            for name, rate in models.items():
                self.assertEqual(wrapped.resolve_model(name, provider)[2], rate, (provider, name))

    def test_models_dev_provider_selection(self):
        rate = {'input': 1, 'output': 2}
        prices = {'google': {'same': rate, 'unique': rate}, 'openai': {'same': rate},
                  'openrouter': {'google/unique': {'input': 4, 'output': 5}}}
        with patch.object(wrapped, 'price_catalog', return_value=prices):
            self.assertEqual(wrapped.resolve_model('same', None), ('other', None, None))
            self.assertEqual(wrapped.resolve_model('same', 'google')[0], 'google/same')
            self.assertEqual(wrapped.resolve_model('unique', 'private')[0], 'google/unique')
            self.assertEqual(wrapped.resolve_model('openrouter/google/unique', None)[2]['input'], 4)
            a = wrapped.Activity(2026)
            tokens = {'input': 100, 'output': 10}
            wrapped.opencode_usage(a, '1', dict(modelID='google/unique', providerID='openrouter', tokens=tokens))
            wrapped.opencode_usage(a, '2', dict(model={'id': 'same', 'providerID': 'google'}, tokens=tokens))
            self.assertEqual(a.estimate()['usd_by_model'], {'openrouter/google/unique': .00045, 'google/same': .00012})
            self.assertEqual(a.estimate()['models_dev']['compared_tokens'], 0)

    def test_pi_uses_provider_and_cache_write_rate(self):
        ms = 1767427200000
        self.write_records('.pi/agent/sessions/p/1.jsonl',
                           {'type': 'message', 'id': 'a', 'message': {'role': 'user', 'timestamp': ms}},
                           {'type': 'message', 'id': 'b', 'message': {
                               'role': 'assistant', 'timestamp': ms, 'provider': 'openrouter', 'model': 'vendor/test',
                               'usage': {'input': 10, 'cacheRead': 40, 'cacheWrite': 20, 'output': 10}}})
        rate = {'input': 2, 'cache_read': .5, 'cache_write': 3, 'output': 4}
        with patch.object(wrapped, 'price_catalog', return_value={'openrouter': {'vendor/test': rate}}):
            s = self.collected_stats()
        self.assertEqual(s['sources']['Pi']['api_equivalent']['usd_by_model'], {'openrouter/vendor/test': .00014})

    def test_pricing_per_response_and_partial_coverage(self):
        a = wrapped.Activity(2026)
        a.add(datetime(2026, 1, 1), 'chat')
        self.assertIsNone(a.estimate())
        usage = {'input_tokens': 272000, 'cached_input_tokens': 270000,
                 'output_tokens': 3000, 'reasoning_output_tokens': 1000}
        event = {'response_id': 'a', 'usage': usage}
        a.token_record(event, 'gpt-6.1-sol')
        a.token_record(event, 'gpt-6.1-sol')
        a.token_record(dict(event, response_id='b', usage=dict(usage, input_tokens=272001)), 'gpt-6.1-sol')
        a.token_record(dict(event, response_id='c'), 'private-model')
        estimate = a.summary()['api_equivalent']
        self.assertEqual(estimate['priced_tokens'], 550001)
        self.assertEqual(estimate['unpriced_tokens'], 275000)
        self.assertAlmostEqual(estimate['standard_usd'], (4000+27000+30000+8004+54000+45000)/1e6)
        self.assertNotIn('private-model', str(estimate))
        self.assertIsNone(wrapped.api_cost('unsupported', 1, 1, 1))
        self.assertEqual(wrapped.api_cost('gpt-5.3-codex', 1000000, 1000000, 0), .175)
        stats = a.summary()
        stats['source'] = 'jsonl'
        for ru in (True, False):
            wrapped.token_card(stats, ru)

    def test_peak_week_and_labels(self):
        a = wrapped.Activity(2026)
        for day in (1, 3, 3, 9):
            a.add(datetime(2026, 1, day), 'chat')
        stats = a.summary()
        self.assertEqual(stats['peak_week_mon_sun'], [None, None, None, 1, 0, 2, 0])
        self.assertEqual(wrapped.daily_label(253, True), 'СООБЩЕНИЯ ЗА ДЕНЬ')
        self.assertEqual(wrapped.daily_label(111, True), 'СООБЩЕНИЙ ЗА ДЕНЬ')
        self.assertEqual(wrapped.daily_label(21, True), 'СООБЩЕНИЕ ЗА ДЕНЬ')
        self.assertEqual(wrapped.daily_label(1, False), 'MESSAGE IN ONE DAY')
        stats['source'] = 'jsonl'
        for month in range(1, 13):
            stats['peak_date'] = f'2026-{month:02}-23'
            for ru in (True, False):
                wrapped.record_card(stats, ru)

    def test_followups_are_later_user_messages_in_the_same_chat(self):
        a, b = wrapped.Activity(2026), wrapped.Activity(2026)
        for minute, text in [(9, 'private'), (3, '.'), (4, 'да'), (4, '.'), (9, 'спасибо'), (1, '.')]:
            a.add(datetime(2026, 2, 1, 13, minute), 'private-chat', language=wrapped.language_stats(text))
        a.add(datetime(2026, 2, 1, 13, 10), 'different')
        a.add(datetime(2027, 1, 1), 'private-chat')
        b.add(datetime(2026, 2, 1, 13, 12), 'private-chat')
        combined = wrapped.Activity(2026)
        combined.merge('Codex', a)
        combined.merge('Pi', b)
        material = combined.summary()['roast_material']
        followups = material['same_chat_user_followups']
        self.assertEqual(followups['.'], {'sent': 3, 'followed_up': 3, 'within_5_min': 3, 'max_later_messages': 5})
        self.assertEqual(followups['спасибо']['followed_up'], 0)
        self.assertEqual(material['single_message_chats'], 2)
        self.assertNotIn('private', str(material))
        self.assertIn('5 сообщений', wrapped.roast(combined.summary(), True))
        self.assertIn('5 more messages', wrapped.roast(combined.summary(), False))

    def test_nights_require_same_chat_and_count_once(self):
        a = wrapped.Activity(2026)
        for day in (1, 2, 3):
            for chat in ('alpha', 'beta'):
                a.add(datetime(2026, 1, day+1, 0, 30), chat)
                a.add(datetime(2026, 1, day, 23, 30), chat)
        a.add(datetime(2026, 1, 4, 23, 29), 'alpha')
        a.add(datetime(2026, 1, 5, 0, 30), 'alpha')
        a.add(datetime(2026, 1, 4, 23, 59), 'other')
        s = a.summary()
        self.assertEqual(s['roast_material']['nights_crossing_midnight_same_chat_within_1h'], 3)
        self.assertIn('3 nights', wrapped.roast(s, False))

    def test_phrase_card_counts_whole_messages(self):
        a = wrapped.Activity(2026)
        for text in ('Да!', 'да', 'да, продолжай', '.', '?'):
            a.add(datetime(2026, 1, 1), 'chat', language=wrapped.language_stats(text))
        stats = dict(a.summary(), source='jsonl')
        self.assertEqual(stats['phrases'], {'да': 2, '.': 1, '?': 1})
        for ru, expected in [(True, ['ЧАСТЫЕ РЕПЛИКИ', 'ДА', '2 СООБЩЕНИЯ', 'ТОЧКА', 'ЗНАК ВОПРОСА']),
                             (False, ['TOP SHORT MESSAGES', 'ДА', '2 MESSAGES', 'PERIOD', 'QUESTION MARK'])]:
            with patch.object(wrapped.Poster, 'text', autospec=True) as draw:
                card = dict(wrapped.deck(a, stats, ru))['phrases']
                labels = [call.args[3] for call in draw.call_args_list if call.args[0] is card]
                for label in expected:
                    self.assertIn(label, labels)

    def test_russian_strong_language(self):
        words = (
            'долбоёб долбоеб долбаёб долбоёбов долбоёбина долбоебизм долбоёбский '
            'заебался заебись заебало ебашь ёбаный ебучий наёб проебали съебись разъебал '
            'пизду пиздёж пиздить пиздец спиздили пздц блядский '
            'охуел ахуеть хуйню хуёво нихуя нахуя хуярить '
            'мудак мудаки мудила мудило пидор гандон ублюдок ублюдки гнида мразь сука'
        )
        for word in words.split():
            with self.subTest(word=word):
                self.assertEqual(wrapped.language_stats(f'Ну и {word.upper()}!'), (None, True))

    def test_strong_language_excludes_substrings_and_markup(self):
        for text in ('страхуй подстрахуй употреблять потреблять класс бляшка хулиган',
                     'мудрость командир долбить мебель учебник набережная сук сукно',
                     'test_долбоёб foo_пиздёж мразь_id shitake assignment',
                     'проверь `заебался` и https://example.org/мудак',
                     'пример\n```text\nдолбоебизм\n```\n  > охуел'):
            with self.subTest(text=text):
                self.assertEqual(wrapped.language_stats(text), (None, False))

    def test_swearing_counts_messages_not_words(self):
        path = self.rollout('chat', [])
        user = {'type': 'user_message', 'message': 'блядь fuck!'}
        agent = {'type': 'agent_message', 'message': 'fuck'}
        events = [('event_msg', user), ('turn_context', {'model': 'gpt-5.4'}), ('event_msg', agent),
                  ('turn_context', {'model': 'gpt-6.1-sol'}), ('event_msg', user),
                  ('event_msg', dict(user, message='долбоёб! охуел?')),
                  ('event_msg', agent), ('event_msg', dict(user, message='страхуй `fuck`\n> блять'))]
        with path.open('a', encoding='utf-8') as stream:
            for kind, data in events:
                stream.write(json.dumps({'type': kind, 'timestamp': '2026-03-20T14:00:00', 'payload': data})+'\n')
        s = wrapped.collect(self.home, 2026)[0].summary()
        self.assertEqual(s['swearing'], {'checked': 4, 'flagged': 3, 'percent': 75})
        self.assertIsNone(wrapped.swear_rate(0, 0))
        self.assertNotIn('блядь', str(s))
        self.assertNotIn('долбоёб', str(s))
        self.assertNotIn('fuck', str(s))

    def write_records(self, name, *rows):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(''.join(json.dumps(row) + '\n' for row in rows), encoding='utf-8')
        return path

    def collected_stats(self):
        with patch.object(wrapped, 'desktop_data', return_value=self.root):
            return wrapped.collect_all(self.home, 2026, user_home=self.root)[0].summary()

    def test_qwen_and_gemini_migrations(self):
        when = '2026-03-20T14:00:00Z'
        cwd = str(self.root / 'private-repo')
        q = {'uuid': 'q', 'sessionId': 'original', 'timestamp': when, 'type': 'user',
             'cwd': cwd, 'message': {'role': 'user', 'parts': [{'text': 'Да!'}]}}
        self.write_records('.qwen/projects/a/chats/1.jsonl', q, dict(q, type='tool_result', uuid='t'),
                           dict(q, uuid='z', message={'parts': [{'functionResponse': {}}]}),
                           dict(q, uuid='s', isSidechain=True), dict(q, uuid='n', subtype='notification'),
                           dict(q, uuid='a', subtype='agent_message'), dict(q, uuid='x', timestamp='2025-03-03'))
        self.write_records('.qwen/projects/a/chats/2.jsonl', dict(q, sessionId='fork'),
                           dict(q, sessionId='fork', uuid='q2', message={'parts': [{'text': 'private'}]}))
        gem = '.gemini/tmp/p/chats/session-1.json'
        user = {'id': 'g', 'timestamp': when, 'type': 'user', 'content': [{'text': 'нет'}]}
        self.write_records(gem, {'sessionId': 'gem', 'messages': [user]})
        path = self.write_records(gem+'l', {'sessionId': 'gem'}, user, {'$set': {'summary': 'x'}},
                                  dict(user, type='gemini', id='answer'),
                                  dict(user, id='g2', displayContent=[{'text': 'заебался'}]))
        (path.parent.parent / '.project_root').write_text(cwd, encoding='utf-8')
        with path.open('ab') as stream:
            stream.write(b'{"broken":')
        self.write_records('.gemini/tmp/p/chats/session-child.jsonl', {'kind': 'subagent'}, dict(user, id='child'))
        s = self.collected_stats()
        self.assertEqual((s['messages'], s['sessions'], s['projects']), (4, 3, 1))
        self.assertEqual(s['sources']['Qwen Code']['chats'], 2)
        self.assertEqual(s['sources']['Gemini CLI']['messages'], 2)
        self.assertEqual(s['swearing'], {'checked': 4, 'flagged': 1, 'percent': 25})
        self.assertEqual(s['phrases'], {'да': 1, 'нет': 1})
        self.assertEqual(s['skipped_records_or_files'], 1)
        self.assertNotIn('private', str(s))

    def test_kimi_main_wire_and_migration(self):
        now = 1778563950.73
        ms = int(now*1000)
        old = {'timestamp': now, 'message': {'type': 'TurnBegin', 'payload': {'user_input': [{'text': 'да'}]}}}
        self.write_records('.kimi/sessions/hash/private-old/wire.jsonl', old, dict(old, timestamp=now+120),
                           dict(old, message={'type': 'StepBegin'}))
        root = '.kimi-code/sessions/wd/session_new/'
        self.write_records(root+'state.json', {'cwd': str(self.root), 'createdAt': ms,
                                                'custom': {'kimi_cli_session_id': 'private-old'}})
        turn = {'type': 'turn.prompt', 'time': ms, 'input': [{'text': 'нет'}], 'origin': {'kind': 'user'}}
        new = dict(turn, time=ms+300000, promptId='p')
        self.write_records(root+'agents/main/wire.jsonl', turn, turn, new, new,
                           dict(turn, time=ms+10, origin={'kind': 'system_trigger'}))
        self.write_records(root+'agents/agent-1/wire.jsonl', new)
        self.write_records('.kimi-code/sessions/private-other/agents/main/wire.jsonl',
                           {'type': 'config.update', 'cwd': str(self.root)}, turn)
        s = self.collected_stats()
        self.assertEqual((s['sources']['Kimi']['messages'], s['sessions'], s['projects']), (4, 2, 1))
        self.assertEqual(s['phrases'], {'да': 2, 'нет': 2})
        self.assertNotIn('private', str(s))

    def test_kimi_legacy_project_lookup(self):
        project = str(self.root / 'private-проект')
        folder = hashlib.md5(project.encode(), usedforsecurity=False).hexdigest()
        self.write_records('.kimi/kimi.json', {'work_dirs': [{'path': project}]})
        self.write_records(f'.kimi/sessions/{folder}/old/wire.jsonl', {
            'timestamp': 1778563950.73, 'message': {'type': 'TurnBegin', 'payload': {'user_input': 'да'}}})
        self.write_records(f'.kimi/sessions/{folder}/old/subagents/child/wire.jsonl', {
            'timestamp': 1778563950.74, 'message': {'type': 'TurnBegin', 'payload': {'user_input': 'нет'}}})
        s = self.collected_stats()
        self.assertEqual((s['messages'], s['projects']), (1, 1))
        self.assertNotIn('private', str(s))
        self.assertNotIn(folder, str(s))

    def test_antigravity_transcript_mirrors_and_history_fallback(self):
        cli = '.gemini/antigravity-cli/'
        ide = '.gemini/antigravity/'
        log = 'brain/private-id/.system_generated/logs/transcript.jsonl'
        row = {'source': 'USER', 'type': 'USER_INPUT', 'step_index': 1, 'created_at': '2026-06-05T05:10:00.123456789Z',
               'content': '<ADDITIONAL_METADATA>fuck</ADDITIONAL_METADATA><USER_REQUEST>да</USER_REQUEST>'}
        self.write_records(cli+log, row)
        self.write_records(cli+log.replace('transcript.', 'transcript_full.'), row, row,
                           dict(row, step_index=2, content='нет'), dict(row, step_index=3, source='SYSTEM'),
                           dict(row, step_index=4, type='PLANNER_RESPONSE'))
        self.write_records(ide+log, row)
        self.write_records(ide+log.replace('private-id', 'other'), row)
        self.write_records(ide+'brain/other/.system_generated/subagents/child.json', {'conversationId': 'child'})
        self.write_records(ide+log.replace('private-id', 'child'), row)
        history = {'display': 'private', 'timestamp': 1778563950000, 'workspace': str(self.root),
                   'conversationId': 'private-id'}
        self.write_records(cli+'history.jsonl', history, dict(history, conversationId='fallback'),
                           dict(history, conversationId='fallback', timestamp=1778563951000),
                           dict(history, conversationId='cmd', type='slash_command'), dict(history, conversationId=None))
        s = self.collected_stats()
        self.assertEqual((s['messages'], s['sessions'], s['sessions_with_project']), (5, 3, 2))
        self.assertEqual(s['sources']['Antigravity CLI']['messages'], 4)
        self.assertEqual(s['sources']['Antigravity']['messages'], 1)
        self.assertEqual(s['phrases'], {'да': 2, 'нет': 1})
        self.assertEqual(s['swearing']['flagged'], 0)
        self.assertNotIn('private', str(s))

    def test_antigravity_user_explicit_and_planner_tokens(self):
        ide = '.gemini/antigravity/'
        cli = '.gemini/antigravity-cli/'
        ts = '2026-11-20T12:00:00.123456789Z'
        user = {'source': 'USER_EXPLICIT', 'type': 'USER_INPUT', 'step_index': 1, 'created_at': ts, 'content': 'да'}
        reply = {'type': 'PLANNER_RESPONSE', 'step_index': 2, 'created_at': ts, 'model': 'gemini-4-neon-medium',
                 'input_tokens': 100, 'cache_read_tokens': 900, 'output_tokens': 50}
        old_reply = dict(reply, step_index=3, created_at='2025-06-01T12:00:00Z', input_tokens=9999)
        child_reply = dict(reply, step_index=2, input_tokens=40, cache_read_tokens=160, output_tokens=20)
        self.write_records(cli + 'brain/shared/.system_generated/logs/transcript_full.jsonl', {'type': 'METADATA'})
        self.write_records(cli + 'brain/shared/.system_generated/logs/transcript.jsonl', user, reply)
        self.write_records(ide + 'brain/shared/.system_generated/logs/transcript.jsonl', user, reply)
        self.write_records(ide + 'brain/main/.system_generated/logs/transcript.jsonl', user, reply, old_reply)
        self.write_records(ide + 'brain/main/.system_generated/subagents/sub.json', {'conversationId': 'sub'})
        self.write_records(ide + 'brain/sub/.system_generated/logs/transcript.jsonl', user, child_reply)
        s = self.collected_stats()
        self.assertEqual(s['sources']['Antigravity CLI']['messages'], 1)
        self.assertEqual(s['sources']['Antigravity CLI']['tokens'], 1050)
        self.assertEqual(s['sources']['Antigravity']['messages'], 1)
        self.assertEqual(s['sources']['Antigravity']['tokens'], 1270)
        self.assertEqual(s['model_responses'], {'google/gemini-4-neon': 3})
        self.assertEqual(s['api_equivalent']['models_dev']['priced_tokens'], 2320)
        self.assertEqual(s['tokens'], {'input_tokens': 2200, 'cached_input_tokens': 1960,
                                       'output_tokens': 120, 'reasoning_output_tokens': 0})

    def test_all_sources_and_bb_mirrors(self):
        when = '2026-01-03T02:00:00'
        ms = int(datetime.fromisoformat(when).timestamp()*1000)
        project = self.root / 'private folder'
        self.rollout('native', [(when, {'type': 'user_message'})], cwd=str(project))

        write = self.write_records

        def store(name, script):
            target = self.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            with closing(sqlite3.connect(target)) as db:
                db.executescript(script)

        claude = {'type': 'user', 'timestamp': when, 'message': {'content': 'private'}, 'cwd': str(project) + '/.'}
        write('.claude/projects/a/1.jsonl', claude, dict(claude, isSidechain=True),
              dict(claude, message={'content': [{'type': 'tool_result'}]}))
        pi = {'type': 'message', 'message': {'role': 'user', 'timestamp': ms}, 'id': 'a'}
        answer = {'type': 'message', 'message': {'timestamp': ms, 'role': 'assistant', 'model': 'gpt-5.4',
                  'provider': 'openai', 'responseId': 'common-id', 'usage': {'input': 20, 'cacheRead': 40, 'output': 10}}}
        write('.pi/agent/sessions/p/1.jsonl', {'type': 'session', 'cwd': str(self.root / 'other')}, pi, answer)
        write('.bb/plugins/provider-pi/bridge-data/sessions/pi-1.jsonl', pi, pi, answer)
        write('.copilot/session-state/1/events.jsonl', {'type': 'user.message', 'timestamp': when})
        write('.gemini/tmp/a/chats/session-1.json', {'messages': [{'type': 'user', 'timestamp': when}]})
        write('.qwen/projects/a/chats/one.jsonl', {'type': 'user', 'timestamp': when,
                                                   'message': {'parts': [{'text': 'private'}]}})
        write('.kimi/sessions/p/one/wire.jsonl', {'timestamp': ms/1000, 'message': {
            'type': 'TurnBegin', 'payload': {'user_input': 'private'}}})
        write('.gemini/antigravity-cli/history.jsonl', {'timestamp': ms, 'conversationId': 'one', 'display': 'private'})
        write('.gemini/antigravity/brain/two/.system_generated/logs/transcript.jsonl',
              {'type': 'USER_INPUT', 'created_at': when, 'content': 'private'})
        write('Code/User/workspaceStorage/1/workspace.json', {'folder': project.as_uri()})
        write('Code/User/workspaceStorage/1/chatSessions/c.json', {'requests': [{'timestamp': ms}]})
        store('Cursor/User/globalStorage/state.vscdb', '''CREATE TABLE cursorDiskKV(key, value);
              INSERT INTO cursorDiskKV VALUES ('bubbleId:t:1', '{"type":1,"createdAt":"2026-01-03T02:00:00"}');''')
        store('.local/share/opencode/opencode.db', '''CREATE TABLE message(session_id,time_created,id,data);
              CREATE TABLE session(id,parent_id); INSERT INTO session VALUES ('a',NULL);
              INSERT INTO message VALUES ('a',1767427200000,'key','{"role":"user"}');''')
        self.zcode_store()
        store('.bb/bb.db', '''CREATE TABLE threads(id,provider_id,deleted_at,environment_id);
              CREATE TABLE events(thread_id,provider_thread_id,created_at,id,type,data);
              CREATE TABLE environments(id,project_id,path,is_worktree);
              INSERT INTO threads VALUES ('a','codex',NULL,NULL),('b','pi',NULL,'worktree');
              INSERT INTO events VALUES ('a','native',1767427200000,'1','client/turn/requested','{"initiator":"user"}'),
                ('b','pi-1',1767427200000,'2','client/turn/requested','{"initiator":"user"}'),
                ('b','pi-1',1767427200000,'3','client/turn/requested','{"initiator":"system"}');''')
        with closing(sqlite3.connect(self.root / '.bb/bb.db')) as db:
            db.executemany('INSERT INTO environments VALUES(?,?,?,?)', [
                ('main', 'private-id', str(project), 0), ('worktree', 'private-id', str(self.root / 'branch'), 1)])
            db.commit()
        with patch.object(wrapped, 'desktop_data', return_value=self.root):
            a, source = wrapped.collect_all(self.home, 2026, user_home=self.root)
        stats = a.summary()
        stats['source'] = source
        self.assertEqual(stats['unavailable'], [])
        self.assertEqual((len(stats['sources']), stats['messages'], stats['sessions']), (14, 14, 14))
        self.assertEqual(stats['swearing']['checked'], 6)
        self.assertEqual((stats['projects'], stats['sessions_with_project']), (2, 5))
        self.assertEqual(stats['sources']['BB']['projects'], 1)
        self.assertIsNone(stats['sources']['Cursor']['projects'])
        self.assertEqual(stats['sources']['BB']['messages'], 1)
        self.assertEqual(stats['api_equivalent']['priced_tokens'], 70)
        self.assertEqual(stats['tokens']['cached_input_tokens'], 40)
        self.assertNotIn('private', str(stats))
        for ru in (True, False):
            stats['title'] = wrapped.badge(stats, ru)[0]
            self.assertIn('sources', dict(wrapped.deck(a, stats, ru)))
            self.assertIn('Cursor', wrapped.report(stats, {}, ru))

    def test_cursor_metadata_only_and_ambiguous_slugs(self):
        a = wrapped.Activity(2026)
        projects = self.root / 'projects'
        storage = self.root / 'storage'
        for i, name in enumerate(('private name', 'a-b', 'a b')):
            folder = self.root / name
            metadata = storage / str(i) / 'workspace.json'
            metadata.parent.mkdir(parents=True)
            metadata.write_text(json.dumps({'folder': folder.as_uri()}), encoding='utf-8')
            slug = re.sub('[^a-zA-Z0-9]+', '-', os.path.normcase(str(folder)).strip('/\\'))
            transcript = projects / slug / 'agent-transcripts' / f'{i}.jsonl'
            transcript.parent.mkdir(parents=True, exist_ok=True)
            transcript.write_bytes(b'not a log')
            a.add(datetime(2026, 3, 5), str(i))
        wrapped.cursor_workspaces(storage, projects, a)
        self.assertEqual(a.project_counts(), {'projects': 1, 'sessions_with_project': 1})
        self.assertNotIn('private', str(a.summary()))

    def test_cursor_worktree_transcripts(self):
        a = wrapped.Activity(2026)
        folder = self.root / 'repo/.claude/worktrees/x'
        metadata = self.root / 'storage/1/workspace.json'
        metadata.parent.mkdir(parents=True)
        metadata.write_text(json.dumps({'folder': folder.as_uri()}), encoding='utf-8')
        slug = re.sub('[^a-zA-Z0-9]+', '-', os.path.normcase(str(folder)).strip('/\\'))
        transcript = self.root / 'projects' / slug / 'agent-transcripts/chat.jsonl'
        transcript.parent.mkdir(parents=True)
        transcript.touch()
        a.add(datetime(2026, 3, 5), 'chat')
        a.add(datetime(2026, 3, 5), 'main', cwd=str(self.root / 'repo'))
        wrapped.cursor_workspaces(self.root / 'storage', self.root / 'projects', a)
        self.assertEqual(a.project_counts(), {'projects': 1, 'sessions_with_project': 2})

    def test_project_coverage(self):
        a = wrapped.Activity(2026)
        when = datetime(2026, 5, 6)
        for path in (None, '', str(Path.home()), 'relative', self.root.anchor, 'file://external/path'):
            a.add(when, 'unknown', cwd=path)
        self.assertIsNone(a.summary()['projects'])
        for folder in ('one', 'two'):
            a.add(when, folder, cwd=str(self.root / folder / 'same-name'))
        a.add(when, 'one', cwd=str(self.root / 'changed'))
        a.add(when.replace(year=2025), 'old', cwd=str(self.root / 'old'))
        self.assertEqual(a.project_counts(), {'projects': 2, 'sessions_with_project': 2})
        self.assertNotIn('same-name', str(a.summary()))

    def zcode_store(self, usage_sql=''):
        root = self.root / '.zcode/cli/db'
        root.mkdir(parents=True)
        with closing(sqlite3.connect(root / 'db.sqlite')) as db:
            db.executescript('''CREATE TABLE session(id,parent_id,directory,time_deleted);
                CREATE TABLE session_input(session_id,time_created,id,kind,status,payload);
                INSERT INTO session VALUES ('a',NULL,NULL,NULL);
                INSERT INTO session_input VALUES ('a',1767427200000,'u','sendText','promoted','{"text":"private"}');
            ''' + usage_sql)

    def test_zcode_deleted_session_trees(self):
        self.zcode_store('''
            INSERT INTO session VALUES ('child','a',NULL,NULL), ('gone','a',NULL,1),
                ('deleted',NULL,NULL,1), ('hidden','deleted',NULL,NULL);
            CREATE TABLE model_usage(id,session_id,started_at,model_id,status,
                input_tokens,cache_read_input_tokens,output_tokens,reasoning_tokens);
            INSERT INTO model_usage SELECT id,id,1767427200000,'gpt-5.4','completed',100,20,10,5 FROM session;
            INSERT INTO model_usage SELECT * FROM model_usage WHERE session_id='child';
        ''')
        stats = self.collected_stats()
        self.assertEqual(stats['sources']['ZCode']['tokens'], 220)
        self.assertEqual(stats['model_responses'], {'gpt-5.4': 2})

    def test_zcode_null_breakdown(self):
        self.zcode_store('''
            CREATE TABLE model_usage(id,session_id,started_at,model_id,status,
                input_tokens,cache_read_input_tokens,output_tokens,reasoning_tokens);
            INSERT INTO model_usage VALUES ('r','a',1767427200000,'gpt-5.4','completed',100,NULL,10,3),
                ('s','a',1767427200000,'gpt-5.4','completed',50,20,5,NULL);
        ''')
        stats = self.collected_stats()
        self.assertEqual(stats['tokens'], {'input_tokens': 150, 'cached_input_tokens': 20,
                                          'output_tokens': 15, 'reasoning_output_tokens': 3})

    def test_zcode_missing_breakdown_columns(self):
        self.zcode_store('''
            CREATE TABLE model_usage(id,session_id,started_at,model_id,status,input_tokens,output_tokens);
            INSERT INTO model_usage VALUES ('r','a',1767427200000,'gpt-5.4','completed',100,10);
        ''')
        stats = self.collected_stats()
        self.assertEqual(stats['unavailable'], [])
        self.assertEqual(stats['sources']['ZCode']['messages'], 1)
        self.assertEqual(stats['sources']['ZCode']['tokens'], 110)

    def test_zcode_counts_promoted_root_inputs_and_completed_requests(self):
        root = self.root / '.zcode/cli/db'
        root.mkdir(parents=True)
        with closing(sqlite3.connect(root / 'db.sqlite')) as db:
            db.executescript('''CREATE TABLE session(id,parent_id,directory,time_deleted);
                CREATE TABLE session_input(session_id,time_created,id,kind,status,payload);
                INSERT INTO session VALUES ('a',NULL,NULL,NULL), ('b','a',NULL,NULL),
                    ('c',NULL,NULL,1);
                INSERT INTO session_input VALUES
                    ('a',1767427200000,'u','sendText','promoted','{"text":"yes"}'),
                    ('a',1767427200000,'g','sendGoalCommand','promoted','{"text":"go"}'),
                    ('a',1767427200000,'n','backgroundNotification','promoted','{}'),
                    ('a',1767427200000,'q','sendText','cancelled','{}'),
                    ('b',1767427200000,'s','sendText','promoted','{}'),
                    ('c',1767427200000,'d','sendText','promoted','{}'),
                    ('a',1767427200000,'x','sendText','promoted','broken'),
                    ('a',1700000000000,'y','sendText','promoted','{}');''')
            db.execute("UPDATE session SET directory=? WHERE id='a'", (str(self.root / 'project'),))
            db.commit()
            stats = wrapped.collect_all(self.home, 2026, user_home=self.root)[0].summary()
            self.assertEqual(stats['sources']['ZCode']['messages'], 2)
            self.assertEqual(stats['sessions'], 1)
            self.assertEqual(stats['projects'], 1)
            self.assertEqual(stats['phrases']['yes'], 1)
            self.assertIsNone(stats['sources']['ZCode']['tokens'])
            db.executescript('''CREATE TABLE model_usage(id,session_id,started_at,model_id,status,
                    input_tokens,cache_read_input_tokens,output_tokens,reasoning_tokens);
                INSERT INTO model_usage VALUES
                    ('r','a',1767427200000,'gpt-5','completed',100,80,10,3),
                    ('s','b',1767427200000,'unknown','completed',20,5,4,0),
                    ('e','a',1767427200000,'unknown','error',100,0,0,0),
                    ('x','a',1767427200000,'unknown','completed',-5,0,0,0),
                    ('y','a',1700000000000,'unknown','completed',100,0,0,0);''')
        stats = wrapped.collect_all(self.home, 2026, user_home=self.root)[0].summary()
        self.assertEqual(stats['sources']['ZCode']['tokens'], 134)
        self.assertEqual(stats['tokens'], {'input_tokens': 120, 'cached_input_tokens': 85,
                                          'output_tokens': 14, 'reasoning_output_tokens': 3})

    def test_opencode_legacy_uses_message_tokens_once(self):
        with closing(sqlite3.connect(self.root / 'opencode.db')) as db:
            db.executescript('''CREATE TABLE session(id,parent_id);
                CREATE TABLE message(session_id,time_created,id,data);
                CREATE TABLE part(message_id,data);
                INSERT INTO session VALUES ('a',NULL);
                INSERT INTO message VALUES ('a',1767427200000,'u','{"role":"user"}'),
                    ('a',1767427200000,'r','{"role":"assistant","modelID":"claude-haiku-4-5",
                    "tokens":{"input":10,"output":4,"reasoning":3,"cache":{"read":80,"write":8}}}');
                INSERT INTO part VALUES ('u','{"type":"text","text":"yes"}'),
                    ('u','{"type":"text","text":"ignored","synthetic":true}'),
                    ('r','{"type":"step-finish","tokens":{"input":10}}');''')
        activity = wrapped.Activity(2026)
        wrapped.opencode_history(self.root, activity)
        self.assertEqual(activity.phrases['yes'], 1)
        self.assertEqual(activity.usage, {'input_tokens': 98, 'cached_input_tokens': 80,
                                          'output_tokens': 7, 'reasoning_output_tokens': 3})
        self.assertAlmostEqual(activity.costs['claude-haiku-4-5'], (10 + 80*.1 + 8*1.25 + 7*5) / 1e6)

    def test_opencode_v2_counts_child_usage_and_compaction_but_only_root_prompts(self):
        root = self.root / '.local/share/opencode'
        root.mkdir(parents=True)
        with closing(sqlite3.connect(root / 'opencode.db')) as db:
            db.executescript('''CREATE TABLE session_v2(id,parent_id,directory);
                CREATE TABLE session_message(session_id,time_created,id,type,data);
                INSERT INTO session_v2 VALUES ('a',NULL,'/private/project'), ('b','a','/private/child');
                INSERT INTO session_message VALUES
                    ('a',1767427200000,'u','user','{"text":"yes"}'),
                    ('b',1767427200000,'v','user','{"text":"no"}'),
                    ('a',1767427200000,'r','assistant','{"model":{"id":"gpt-5"},"tokens":{"input":10,
                        "cache":{"read":50,"write":5},"output":2,"reasoning":6}}'),
                    ('b',1767427200000,'s','assistant','{"tokens":{"output":3}}'),
                    ('a',1767427200000,'t','compaction','{"tokens":{"input":4}}'),
                    ('a',1767427200000,'x','assistant','{"tokens":{"input":-1,"output":12}}'),
                    ('a',1767427200000,'y','assistant','broken'),
                    ('a',1700000000000,'z','assistant','{"tokens":{"input":999}}');''')
        stats = wrapped.collect_all(self.home, 2026, user_home=self.root)[0].summary()
        self.assertEqual(stats['sources']['OpenCode']['tokens'], 80)
        self.assertEqual(stats['messages'], 1)
        self.assertEqual(stats['phrases'], {'yes': 1})
        self.assertEqual(stats['tokens'], {'input_tokens': 69, 'cached_input_tokens': 50,
                                           'output_tokens': 11, 'reasoning_output_tokens': 6})
        self.assertEqual(stats['model_responses'], {'gpt-5': 1, 'other': 2})
        self.assertNotIn('/private', json.dumps(stats))

    def opencode(self, tables, rows, activity=None, native=()):
        """Rows are (table, values); a message is (table, session, ID, time, data)."""
        root = self.root / 'opencode'
        root.mkdir(exist_ok=True)
        (root / 'opencode.db').unlink(missing_ok=True)
        with closing(sqlite3.connect(root / 'opencode.db')) as db:
            for name, columns in tables.items():
                db.execute(f'CREATE TABLE {name}({columns})')
            for table, *values in rows:
                values = [json.dumps(v) if isinstance(v, dict) else str(v) if isinstance(v, Path) else v for v in values]
                db.execute(f"INSERT INTO {table} VALUES({','.join('?'*len(values))})", values)
            db.commit()
        activity = activity or wrapped.Activity(2026)
        wrapped.opencode_history(root, activity, native)
        return activity

    V1 = {'project': 'id, worktree, vcs', 'session': 'id, project_id, parent_id, directory, time_created',
          'message': 'session_id, id, time_created, data', 'part': 'message_id, data',
          'session_message': 'session_id, id, time_created, type, data'}  # Unused, but there since April 2026.
    V2 = {'project': 'id, worktree, vcs', 'session_v2': 'id, project_id, parent_id, directory, time_created',
          'session_message': 'session_id, id, time_created, type, data', 'kv': 'key, value'}

    @staticmethod
    def opencode_usage(fresh, read=0, write=0, output=0, thinking=0, **extra):
        return {'input': fresh, 'output': output, 'reasoning': thinking, 'cache': {'read': read, 'write': write}, **extra}

    def test_opencode_2(self):
        def ms(day, year=2026):
            return int(datetime(year, 5, day, 12).timestamp() * 1000)

        def user(session, key, when, text):
            return 'session_message', session, key, when, 'user', {'text': text}

        def answer(session, key, when, provider, model, tokens, kind='assistant'):
            return 'session_message', session, key, when, kind, {'model': {'providerID': provider, 'id': model}, 'tokens': tokens}

        usage, repo = self.opencode_usage, self.root / 'private-repo'
        a = self.opencode(self.V2, [
            ('project', 'git', repo, 'git'), ('project', 'global', '/', None),
            ('session_v2', 'root', 'git', None, self.root / 'worktree', ms(1)),
            ('session_v2', 'sub', 'git', 'root', repo, ms(1)),
            ('session_v2', 'fork', 'git', None, repo, ms(3)),
            ('session_v2', 'plain', 'global', None, self.root / 'folder', ms(1, 2025)),
            user('root', 'm1', ms(1), 'Да!'),
            answer('root', 'm2', ms(1), 'anthropic', 'claude-haiku-4-5-20251001', usage(10, 1000, 100, 20, 5)),
            ('session_message', 'root', 'm3', ms(1), 'synthetic', {'text': 'private'}),
            answer('root', 'm4', ms(1), 'openai', 'gpt-5.4', usage(1), 'compaction'),
            answer('root', 'm5', ms(1), 'zai', 'private-model', usage(3, 4, 0, 5, 6)),
            answer('root', 'm6', ms(1), 'other', 'gpt-5.4', usage(7)),
            ('session_message', 'root', 'm7', ms(1), 'assistant', {'error': {}}),
            user('sub', 's1', ms(1), 'private task'),
            answer('sub', 's2', ms(1), 'zai', 'private-model', usage(100)),
            # A fork starts with copies under new IDs with their old dates.
            user('fork', 'f1', ms(1), 'Да!'), answer('fork', 'f2', ms(1), 'zai', 'private-model', usage(1000)),
            user('fork', 'f3', ms(3), 'go'),
            user('plain', 'p1', ms(2), 'go'), answer('plain', 'p2', ms(2, 2025), 'zai', 'private-model', usage(1000)),
        ])
        stats = a.summary()
        self.assertEqual((stats['messages'], stats['sessions'], stats['skipped_records_or_files']), (3, 3, 0))
        self.assertEqual((stats['projects'], stats['sessions_with_project']), (2, 3))
        self.assertEqual(stats['phrases'], {'go': 2, 'да': 1})
        self.assertEqual(stats['tokens'], {'input_tokens': 1110 + 1 + 7 + 7 + 100, 'cached_input_tokens': 1004,
                                           'output_tokens': 25 + 11, 'reasoning_output_tokens': 11})
        self.assertEqual(stats['model_responses'], {'claude-haiku-4-5': 1, 'gpt-5.4': 2, 'other': 2})
        self.assertAlmostEqual(stats['api_equivalent']['usd_by_model']['claude-haiku-4-5'],
                               (10*1 + 1000*.10 + 100*1.25 + 25*5) / 1e6)
        self.assertNotIn('private', str(stats))

    def test_opencode_claude_agent(self):
        when = int(datetime(2026, 5, 1, 12).timestamp() * 1000)

        def turn(session, at, provider, fresh, text, delay=1):
            rows = [('session_message', session, f'{session}-{at}', when + at, 'user', {'text': text})] if text else []
            return [('session_message', session, f'{session}-{at}-answer', when + at + delay, 'assistant' if text else 'compaction',
                     {'model': {'providerID': provider, 'id': 'x'}, 'tokens': self.opencode_usage(fresh) if fresh else None})] + rows

        rows = [('project', 'git', self.root / 'main', 'git')]
        rows += [('session_v2', name, 'git', None, self.root / name, when) for name in ('both', 'expired')]
        rows += turn('both', 10, 'openai', 1, 'да') + turn('both', 20, 'claude-agent', 10, 'go')
        rows += turn('both', 30, 'claude-agent', 1000, None) + turn('both', 40, 'claude-agent', 10, 'go', delay=0)
        rows += turn('expired', 10, 'claude-agent', 10_000, 'ok')
        # Two inputs before one answer reach Claude Code as one message. A failed turn gets there only with a retry.
        rows += [('session_message', 'both', 'extra', when + 39, 'user', {'text': 'спасибо'})] + turn('both', 50, 'claude-agent', 0, 'yes')
        rows += turn('both', 60, 'claude-agent', 10, 'yes')[:1] + turn('both', 70, 'claude-agent', 0, 'no')
        rows += [('kv', 'plugin:0061:sessions/broken', '[' * 10_000), ('kv', 'plugin:0061:sessions/list', '[["claudeSessionID", "claude-both"]]')]
        rows += [('kv', f'plugin:0061:sessions/{name}{folder}', {'claudeSessionID': 'claude-' + name})
                 for name, folder in (('both', ':/config'), ('expired', ''))]
        # Only turns that Claude Code has on record are left to it. It never keeps compactions.
        a = self.opencode(self.V2, rows, native={'claude-both'})
        self.assertEqual((dict(a.phrases), a.usage['input_tokens']), ({'ok': 1, 'да': 1, 'спасибо': 1, 'no': 1}, 11_001))

    def collect_opencode(self, rows, claude):
        self.opencode(self.V2, rows)
        target = self.root / '.local/share/opencode'
        target.parent.mkdir(parents=True)
        (self.root / 'opencode').rename(target)
        logs = self.root / '.claude/projects/p/chat.jsonl'
        logs.parent.mkdir(parents=True)
        logs.write_text(''.join(json.dumps({'type': 'user', 'timestamp': '2026-05-01T12:00:00', 'sessionId': name,
                                            'message': {'content': 'hi'}, 'cwd': str(folder)}) + '\n'
                                for name, folder in claude.items()), encoding='utf-8')
        with patch.object(wrapped, 'desktop_data', return_value=self.root):
            return wrapped.collect_all(self.home, 2026, user_home=self.root)[0].summary()

    def test_opencode_leaves_all_input_to_claude_code(self):
        when, folders = int(datetime(2026, 5, 1, 12).timestamp() * 1000), {'one': self.root / 'one', 'two': self.root / 'two'}
        rows = [('project', 'p', self.root / 'main', 'git')]
        for name, folder in folders.items():
            rows += [('session_v2', name, 'p', None, folder, when), ('kv', f'plugin:0061:sessions/{name}', {'claudeSessionID': name}),
                     ('session_message', name, name, when, 'user', {'text': 'hi'}),
                     ('session_message', name, name + '-answer', when, 'assistant', {'model': {'providerID': 'claude-agent'},
                      'tokens': self.opencode_usage(10)})]
        stats = self.collect_opencode(rows, folders)
        self.assertEqual((stats['messages'], stats['projects'], stats['tokens']), (2, 1, None))
        self.assertEqual({k: v['projects'] for k, v in stats['sources'].items()}, {'Claude Code': 1})

    def test_opencode_1(self):
        when, usage = int(datetime(2026, 5, 1, 12).timestamp() * 1000), self.opencode_usage

        def message(key, role, *parts, at=when, session='a', **data):
            return [('message', session, key, at, {'role': role, **data})] + [('part', key, p) for p in parts]

        rows = [('session', 'a', 'x', None, self.root / 'a', when), ('session', 'fork', 'x', None, self.root / 'a', when + 5),
                *message('1', 'user', {'type': 'text', 'text': 'да'}, {'type': 'text', 'text': 'private', 'synthetic': True}),
                *message('14', 'user', '{"type":"text","text":"\\ud800"}'), *message('15', 'assistant', tokens=usage(0, 0, 0, 1, 2)),
                *message('2', 'user', '{broken', {'type': 'file'}),
                *message('3', 'user', {'type': 'text', 'text': 'private', 'synthetic': True}),
                *message('4', 'user', {'type': 'compaction', 'auto': True}),
                *message('5', 'user', {'type': 'text', 'text': 'go'}, session='fork'),
                # Before 1.3.16 output already included reasoning. The total, when recorded, fits both.
                *message('6', 'assistant', '{broken', providerID='openai', modelID='gpt-5.4', tokens=usage(10, 5, 0, 100, 80, total=115)),
                *message('7', 'assistant', tokens=usage(10, 5, 0, 20, 80, total=115)),
                *message('8', 'assistant', tokens=usage(10, 0, 0, 100, 80)), *message('13', 'assistant', tokens=usage(0, 0, 0, 7, 0, total=1)),
                # Broken values cost one record, not the whole source.
                *message('9', 'assistant', tokens=usage('10', -5, 0, -1, 3, total=13)),
                *message('10', 'assistant', at=10**25 * 1.0, tokens=usage(1)), *message('11', 'assistant', at='bad', tokens=usage(1)),
                ('message', 'a', '12', when, '{broken')]
        stats = self.opencode(self.V1, rows).summary()
        self.assertEqual((stats['messages'], stats['phrases'], stats['skipped_records_or_files']), (3, {'да': 1}, 3))
        self.assertEqual(stats['tokens'], {'input_tokens': 15 + 15 + 10, 'cached_input_tokens': 10,
                                           'output_tokens': 100 + 100 + 180 + 7 + 3, 'reasoning_output_tokens': 80*3 + 2})
        self.assertEqual(stats['model_responses'], {'gpt-5.4': 1, 'other': 4})

    def test_opencode_import(self):
        when, tokens = int(datetime(2026, 5, 1, 12).timestamp() * 1000), self.opencode_usage(100)
        rows = [('session_v2', 'done', 'x', None, self.root / 'a', when),
                ('session_message', 'done', '1', when, 'user', {'text': 'go'}),
                ('session_message', 'done', '2', when, 'assistant', {'tokens': tokens})]
        for session in ('done', 'other'):
            rows += [('session', session, 'x', None, self.root / 'a', when),
                     ('message', session, session + '1', when, {'role': 'user'}), ('part', session + '1', {'type': 'text', 'text': 'go'}),
                     ('message', session, session + '2', when, {'role': 'assistant', 'tokens': tokens})]
        # The old tables stay after the import. Then a session found only there was deleted.
        for state, count in [('sessions', 2), ('completed', 1)]:
            a = self.opencode({**self.V1, **self.V2}, rows + [('kv', 'migration.v1-v2', {'phase': state})])
            self.assertEqual((sum(a.days.values()), a.usage['input_tokens']), (count, 100 * count), state)
        self.opencode({k: v for k, v in {**self.V1, **self.V2}.items() if k != 'session'}, rows[:3])
        with self.assertRaises(sqlite3.Error):
            self.opencode({'renamed_again': 'id'}, [])

    def test_opencode_projects(self):
        when, main, clone = int(datetime(2026, 5, 1, 12).timestamp() * 1000), self.root / 'main', self.root / 'clone'
        a, b, worktree = self.root / 'a', self.root / 'b', self.root / 'worktree'
        # Folders opened in OpenCode, in another agent and in Codex with a remote; the project row; projects.
        for folders, others, known, project, count in [
                ([main, worktree, main / 'app'], [main / 'app'], [], ('p', main), 1),
                ([clone], [clone], [clone], ('p', main), 1),
                ([main, worktree, clone], [clone], [clone], ('p', main), 1),
                ([main, worktree], [worktree], [main], ('p', main), 1),
                ([clone], [a], [clone, a], ('p', main), 1),
                ([main / 'app'], [main / '.tmp/x'], [], ('p', main), 1),
                (['app'], [main], [], ('p', main), 1),
                ([a, b], [b], [], ('p', Path.home()), 2),
                ([a, b], [b], [], ('global', main), 2)]:
            activity = wrapped.Activity(2026)
            for folder in known:
                activity.add_origin(str(folder), 'git@example.com:me/repo.git')
            for i, folder in enumerate(others):
                activity.add(datetime(2026, 1, 1), f'other {i}', cwd=str(folder))
            rows = [('project', *project, 'git')]
            for i, folder in enumerate(folders):
                rows += [('session_v2', str(i), project[0], None, folder, when),
                         ('session_message', str(i), str(i), when, 'user', {'text': 'go'})]
            self.opencode(self.V2, rows, activity)
            total = len(folders) + len(others)
            self.assertEqual(activity.project_counts(), {'projects': count, 'sessions_with_project': total}, (folders, project))
            if folders == [clone]:
                self.assertEqual(activity.project_by_session['0'], wrapped.project_key(str(clone)))

    def test_opencode_links_projects_of_all_sources(self):
        when = int(datetime(2026, 5, 1, 12).timestamp() * 1000)
        stats = self.collect_opencode([
            ('project', 'p', self.root / 'main', 'git'), ('session_v2', 's', 'p', None, self.root / 'main/app', when),
            ('session_message', 's', '1', when, 'user', {'text': 'go'})], {'a': self.root / 'main', 'b': self.root / 'main/app'})
        self.assertEqual({k: v['projects'] for k, v in stats['sources'].items()}, {'Claude Code': 1, 'OpenCode': 1})
        self.assertEqual((stats['projects'], stats['sessions_with_project']), (1, 3))

    def test_claude_tokens_include_subagents_and_count_a_response_once(self):
        def answer(rid, model, out, when='2026-04-05T10:00:00', **usage):
            return {'type': 'assistant', 'timestamp': when, 'message': {
                'id': rid, 'model': model, 'usage': {'input_tokens': 10, 'output_tokens': out, **usage}}}

        def write(name, *rows):
            path = self.root / '.claude/projects' / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(''.join(json.dumps(r) + '\n' for r in rows), encoding='utf-8')

        cache = {'cache_read_input_tokens': 1000, 'cache_creation_input_tokens': 300,
                 'cache_creation': {'ephemeral_5m_input_tokens': 100, 'ephemeral_1h_input_tokens': 200}}
        user = {'type': 'user', 'timestamp': '2026-04-05T10:00:00', 'message': {'content': 'private'}}
        # Claude Code writes one line per content block; only the last has the final output count.
        write('p/chat.jsonl', user, answer('a', 'claude-opus-5-5', 1, **cache), answer('a', 'claude-opus-5-5', 50, **cache),
              answer('old', 'claude-opus-5-5', 7, when='2025-04-05T10:00:00'),
              answer('error', '<synthetic>', 0), answer('b', 'private-model', 5))
        write('p/fork.jsonl', answer('a', 'claude-opus-5-5', 50, **cache), answer('a', 'claude-opus-5-5', 1, **cache))
        write('p/chat/subagents/agent-1.jsonl', dict(user, isSidechain=True), answer('c', 'claude-haiku-4-5-20251001', 20))
        write('p/chat/subagents/workflows/w/agent-2.jsonl', answer('d', 'claude-haiku-5-5', 0, cache_read_input_tokens=100_000))
        with patch.object(wrapped, 'desktop_data', return_value=self.root):
            stats = wrapped.collect_all(self.home, 2026, user_home=self.root)[0].summary()
        self.assertEqual(stats['messages'], 1)
        self.assertEqual(stats['skipped_records_or_files'], 0)
        self.assertEqual(stats['tokens'], {'input_tokens': 1310 + 10 + 10 + 100_010, 'cached_input_tokens': 101_000,
                                           'output_tokens': 75, 'reasoning_output_tokens': 0})
        self.assertEqual(stats['model_responses'], {'claude-opus-5-5': 1, 'claude-haiku-4-5': 1, 'claude-haiku-5-5': 1, 'other': 1})
        cost = stats['sources']['Claude Code']['api_equivalent']['usd_by_model']
        self.assertAlmostEqual(cost['claude-opus-5-5'], (10*4 + 100*5 + 200*8 + 1000*.20 + 50*20) / 1e6)
        self.assertAlmostEqual(cost['claude-haiku-4-5'], (10*1 + 20*5) / 1e6)
        self.assertAlmostEqual(cost['claude-haiku-5-5'], (10*.50 + 100_000*.05) / 1e6)
        self.assertEqual(stats['api_equivalent']['unpriced_tokens'], 15)
        self.assertEqual(stats['api_equivalent']['claude_rate_date'], wrapped.CLAUDE_RATE_DATE)
        self.assertNotIn('private', str(stats))

    def test_claude_prices_and_odd_usage(self):
        cost = wrapped.api_cost
        self.assertAlmostEqual(cost('claude-haiku-5-5', 100_000, 90_000, 200, (2000, 3000)),
                               (5000*.10 + 2000*.125 + 3000*.20 + 90_000*.01 + 200*.50) / 1e6)
        self.assertAlmostEqual(cost('claude-haiku-5-5', 100_001, 90_000, 200, (2000, 3000)),
                               (5001*.50 + 2000*.625 + 3000*1 + 90_000*.05 + 200*2.50) / 1e6)
        a, responses = wrapped.Activity(2026), {}
        usage = {'input_tokens': 1, 'output_tokens': 5, 'cache_creation_input_tokens': 10,
                 'cache_creation': {'ephemeral_1h_input_tokens': 30}, 'output_tokens_details': {'thinking_tokens': 9}}
        wrapped.claude_usage({'timestamp': '2026-01-01T12:00:00', 'message': {'id': 'x', 'usage': usage}}, a, responses)
        self.assertEqual(responses['x'][0], {'input_tokens': 11, 'cached_input_tokens': 0,
                                             'output_tokens': 5, 'reasoning_output_tokens': 5})
        self.assertEqual(responses['x'][2], (0, 10))

    def test_unreadable_subagent_keeps_claude_history(self):
        logs = self.root / 'projects'
        (logs / 'p/chat/subagents').mkdir(parents=True)
        (logs / 'p/chat/subagents/agent-1.jsonl').touch()
        (logs / 'p/chat.jsonl').write_text(json.dumps(
            {'type': 'user', 'timestamp': '2026-01-03T02:00:00', 'message': {'content': 'hi'}}), encoding='utf-8')
        original = Path.open

        def guarded(path, *args, **kwargs):
            if path.name == 'agent-1.jsonl':
                raise PermissionError
            return original(path, *args, **kwargs)

        a = wrapped.Activity(2026)
        with patch.object(Path, 'open', guarded):
            wrapped.claude_history(logs, a)
        self.assertEqual((sum(a.days.values()), a.skipped), (1, 1))

    def test_broken_git_metadata_keeps_the_chat(self):
        for i, git in enumerate(('unknown', ['x'], None, {'repository_url': 5})):
            self.rollout(f'chat-{i}', [('2026-01-03T02:00:00', {'type': 'user_message'})], git=git)
        stats = wrapped.collect(self.home, 2026)[0].summary()
        self.assertEqual((stats['sessions'], stats['skipped_records_or_files']), (4, 0))

    def test_worktrees_and_clones_are_one_project(self):
        when = '2026-01-03T02:00:00'
        event = [(when, {'type': 'user_message'})]
        repo = self.root / 'private-repo'
        for i, (folder, url) in enumerate([
                (repo, 'git@example.com:private/repo.git'),
                (self.root / 'deleted-worktree', 'https://user:token@example.com/private/Repo'),
                (self.root / 'clone/subfolder', 'ssh://git@example.com:22/private/repo.git/'),
                (self.root / 'other', 'git@example.com:private/other.git'),
                (self.root / 'local-only', None)]):
            self.rollout(f'chat-{i}', event, cwd=str(folder), git={'repository_url': url} if url else None)
        rows = [{'type': 'user', 'timestamp': when, 'sessionId': str(i), 'message': {'content': 'hi'}, 'cwd': str(cwd)}
                for i, cwd in enumerate([repo / '.claude/worktrees/task', repo / '.tmp/bench/1', self.root / 'deleted-worktree'])]
        logs = self.root / '.claude/projects/p/chat.jsonl'
        logs.parent.mkdir(parents=True)
        logs.write_text(''.join(json.dumps(r) + '\n' for r in rows), encoding='utf-8')
        with patch.object(wrapped, 'desktop_data', return_value=self.root):
            stats = wrapped.collect_all(self.home, 2026, user_home=self.root)[0].summary()
        self.assertEqual((stats['projects'], stats['sessions_with_project']), (3, 8))
        self.assertEqual(stats['sources']['Codex']['projects'], 3)
        self.assertEqual(stats['sources']['Claude Code']['projects'], 1)
        for secret in ('private', 'example.com', 'token@'):
            self.assertNotIn(secret, str(stats))

    def test_codex_database_origins(self):
        ms = int(datetime(2026, 3, 1, 12).timestamp() * 1000)
        with closing(sqlite3.connect(self.home / 'state_5.sqlite')) as db:
            db.execute('CREATE TABLE threads(id TEXT, source TEXT, cwd TEXT, git_origin_url TEXT)')
            db.executemany('INSERT INTO threads VALUES(?, ?, ?, ?)', [
                (name, 'cli', str(self.root / name), 'git@example.com:me/repo.git') for name in ('main', 'worktree')])
            db.commit()
        with closing(sqlite3.connect(self.home / 'thread_history_1.sqlite')) as db:
            db.execute('CREATE TABLE thread_items(thread_id, item_id, item_type, created_at_ms)')
            db.executemany('INSERT INTO thread_items VALUES(?,?,?,?)', [
                (name, name, 'userMessage', ms) for name in ('main', 'worktree')])
            db.commit()
        self.assertEqual(wrapped.collect(self.home, 2026)[0].project_counts(), {'projects': 1, 'sessions_with_project': 2})

    def test_hidden_folders_belong_to_a_known_project(self):
        home = Path.home()
        for folders, origins, projects in [
                (['a', 'a/.worktrees/x', 'a/.tmp/bench/1'], {}, 1),
                (['a/.claude/worktrees/x', 'a/.claude/worktrees/y'], {}, 1),
                (['a', 'a/.claude/worktrees/x', 'clone'], dict.fromkeys(['a/.claude/worktrees/x', 'clone'], 'example.com:me/a'), 1),
                ([home / '.dotfiles', home / '.dotfiles/.claude/worktrees/x'], {}, 1),
                # A hidden folder can also hold unrelated projects.
                (['.data/one', '.data/two'], {}, 2),
                (['dev/a', 'dev/b', 'dev/.worktrees/a-x'], {'dev/a': 'example.com:me/a', 'dev/.worktrees/a-x': 'example.com:me/a'}, 2),
                # Home is never a project, so nothing collapses into it.
                ([home / '.claude/worktrees/x', home / '.claude/worktrees/y', home / '.codex/worktrees/1/a'], {}, 3)]:
            a = wrapped.Activity(2026)
            for folder, url in origins.items():
                a.add_origin(str(self.root / folder), url)
            for i, folder in enumerate(folders):
                a.add(datetime(2026, 1, 1), i, cwd=str(self.root / folder))
            self.assertEqual(a.project_counts()['projects'], projects, folders)

    def test_origin_keys(self):
        key = wrapped.origin_key
        for url in ('git@example.com:Me/Repo.git', 'https://example.com/me/repo', 'https://u:token@example.com/me/repo.git/',
                    'ssh://git@example.com:22/me/repo.git'):
            self.assertEqual(key(url), 'example.com/me/repo')
        self.assertEqual(key('git@example.com:12345/repo.git'), key('https://example.com/12345/repo'))
        self.assertEqual(key(str(self.root / 'mirror')), key((self.root / 'mirror').as_uri()))
        self.assertIsNotNone(key(str(self.root / 'mirror')))
        self.assertEqual(key('git@example.com:/srv/a.git'), key('ssh://git@example.com/srv/a.git'))
        for url in (None, '', '../repo', 5):
            self.assertIsNone(key(url))

    def test_sparse_history_and_concurrency(self):
        self.rollout('tiny', [('2026-02-01T10:00:00', {'type': 'user_message'})])
        result = self.cli()
        self.assertEqual(result.returncode, 0, result.stderr)
        out = self.root / result.stdout.decode().strip()
        self.assertEqual({p.stem for p in out.glob('*.png')}, {'wrapped', 'rhythm', 'weekend', 'record', 'credits'})
        self.assertEqual(wrapped.peak_threads([(1, 3, 'a'), (2, 4, 'a'), (2, 4, 'b'), (4, 5, 'c')]), 2)
        self.assertIsNone(wrapped.peak_threads([]))

    def test_card_titles_and_credits(self):
        activity = wrapped.demo(2026)
        stats = dict(activity.summary(), source='demo', sources={
            'Codex': {'messages': 8000, 'chats': 500, 'projects': 15}, 'Pi': {'messages': 2000},
        })
        for ru in (True, False):
            with patch.object(wrapped.Poster, 'text', autospec=True) as draw:
                for name, _ in wrapped.deck(activity, stats, ru):
                    labels = [str(call.args[3]).lower() for call in draw.call_args_list]
                    self.assertEqual(wrapped.card_title(name, ru).lower() in labels,
                                     name in ('phrases', 'tools'), name)
                    for address in ('vibe wrapped', 'github.com/lancetnik/vibe-wrapped', 't.me/fastnewsdev'):
                        self.assertEqual(address in labels, name == 'credits', name)
                    draw.reset_mock()

    def test_badges_and_layout(self):
        for count, hour, day in [(1, 0, 1), (3, 3, 5), (3, 16, 2), (15, 17, 1), (3, 8, 5), (3, 18, 5)]:
            a = wrapped.Activity(2026)
            for i in range(count):
                a.add(datetime(2026, 1, day+i, hour), 'tid')
            for ru in (True, False):
                wrapped.cover(a, a.summary(), ru, False)
        self.assertEqual(wrapped.local_time('2026-01-03T00:00:00Z'),
                         wrapped.local_time('2026-01-03T02:00:00+02:00'))

    def cli(self, lang='en'):
        script = self.root / f'wrapped_{lang}.py'
        script.write_bytes(Path(wrapped.__file__).read_bytes())
        env = dict(os.environ, HOME=str(self.root), USERPROFILE=str(self.root), CODEX_HOME=str(self.home),
                   APPDATA=str(self.root), XDG_CONFIG_HOME=str(self.root))
        return subprocess.run([sys.executable, '-I', '-S', str(script)], env=env,
                              cwd=self.root, capture_output=True, check=False)

    def test_cli_no_data_and_demo(self):
        empty = self.cli()
        self.assertNotEqual(empty.returncode, 0)
        self.assertFalse(list(self.root.glob('vibe-wrapped-*')))
        for lang in ('en', 'ru'):
            with patch.object(wrapped.tempfile, 'mkdtemp', return_value=str(self.root)):
                out = wrapped.render(wrapped.demo(2026), 'demo', lang == 'ru')
            stats = json.loads((out / 'summary.json').read_text(encoding='utf-8'))
            self.assertEqual(stats['source'], 'demo')
            self.assertEqual(len(stats['cards']), 11)
            self.assertEqual(stats['cards'][-1], 'credits.png')
            self.assertEqual({p.name for p in out.glob('*.png')}, set(stats['cards']))
            page = (out / 'index.html').read_text(encoding='utf-8')
            self.assertEqual(page.count('download="'), 12)
            for filename in stats['cards']:
                title = wrapped.card_title(Path(filename).stem, lang == 'ru')
                self.assertIn(f'alt="{title}"', page)
            self.assertIn('Сообщения «ok»' if lang == 'ru' else 'Messages: “ok”', page)
            self.assertIn('Сообщений с крепкими выражениями' if lang == 'ru' else 'Messages with strong language', page)
            self.assertIn('href="https://t.me/fastnewsdev"', page)
            self.assertIn('href="https://github.com/Lancetnik/vibe-wrapped#', page)
            self.assertIn('<title>Vibe Wrapped 2026</title>', page)
            self.assertIn(f'lang="{lang}"', page)
            self.assertEqual(page.count('<script'), 1)
            script, = re.findall(r'<script>(.*?)</script>', page, re.S)
            digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
            self.assertIn(f"script-src 'sha256-{digest}'", page)
            self.assertIn("default-src 'none'", page)
            self.assertIn('Поделиться постом' if lang == 'ru' else 'Share post', page)
            self.check_album(page, out, stats['cards'][:-1], wrapped.roast(stats, lang == 'ru'))
            for png in out.glob('*.png'):
                data = png.read_bytes()
                self.assertEqual(data[:8], b'\x89PNG\r\n\x1a\n')
                self.assertEqual(struct.unpack('>II', data[16:24]), (1080, 1350))
                self.assertEqual(len(zlib.decompress(data[41:-16])), 1350*(1+3*1080))

    def check_album(self, page, out, cards, text):
        blob, = re.findall(r'href="data:application/zip;base64,([^"]+)"', page)
        with zipfile.ZipFile(io.BytesIO(base64.b64decode(blob))) as archive:
            ordered = [f'{i:02}-{name}' for i, name in enumerate(cards, 1)]
            self.assertEqual(archive.namelist(), ordered + ['post.txt'])
            self.assertEqual(re.findall(r'data-post="([^"]+)"', page), ordered)
            for name, numbered in zip(cards, ordered):
                self.assertEqual(archive.read(numbered), (out / name).read_bytes())
            self.assertEqual(archive.read('post.txt').decode(), f'{text}\n\nhttps://{wrapped.REPO}')

    def test_share_post_card_limit(self):
        full = wrapped.post_cards(wrapped.CARD_TITLES)
        self.assertEqual(len(full), 10)
        self.assertNotIn('context', full)
        self.assertNotIn('credits', full)
        self.assertEqual(full['tokens'], '10-tokens.png')
        self.assertEqual(wrapped.post_cards(['wrapped', 'record', 'credits']),
                         {'wrapped': '01-wrapped.png', 'record': '02-record.png'})

    def test_one_story_sequence_ends_with_the_post_and_preserves_the_album_limit(self):
        a = wrapped.demo(2026)
        a.sources = {name: dict(messages=n, chats=10, projects=4, tokens=None, api_equivalent=None,
                                first='2026-03-01', last='2026-04-01')
                     for name, n in [('Codex', 5000), ('Pi', 5373)]}
        for ru in (True, False):
            s = dict(a.summary(), title=wrapped.badge(a.summary(), ru)[0], source='demo')
            cards = {k: b'PNG' for k in wrapped.CARD_TITLES}
            page = wrapped.report(s, cards, ru)
            self.assertNotIn('data-mode=', page)
            self.assertNotIn('data-topic=', page)
            steps = [k for k in cards if k != 'credits'] + ['post']
            progress = page.split('<nav id="progress"', 1)[1].split('</nav>', 1)[0]
            self.assertEqual(re.findall(r'href="#(\w+)"', progress), steps)
            stories, post = page.split('<div id="post"', 1)
            self.assertEqual(re.findall(r'<figure class="story" id="(\w+)"', stories), steps[:-1])
            self.assertEqual(re.findall(r'href="#(\w+)" class="button next', stories), steps[1:])
            self.assertNotIn('id="share"', stories)
            self.assertLess(post.index('id="caption"'), post.index('id="share"'))
            self.assertIn('Пик в 20:00' if ru else 'Peak hour · 20:00', page)
            self.assertIn('20:00 · 857', page)
            self.assertIn('Сверка тарифов' if ru else 'Rate check', page)
            self.assertIn('download="context.png"', stories)
            self.assertIn('data-post="10-tokens.png"', stories)
            self.assertNotIn('credits.png', stories)
            self.assertEqual(page.count('data-post="'), 10)
            self.assertIn('<h2>Pi</h2>', page)
            self.assertIn('download="credits.png"', post)

    def test_story_sequence_skips_missing_data_and_handles_partial_usage(self):
        a = wrapped.Activity(2026)
        a.add(datetime(2026, 2, 1, 13), 'chat')

        def story():
            stats = dict(a.summary(), title='First contact', source='all')
            cards = {name: b'PNG' for name, card in wrapped.deck(a, stats, False)}
            return wrapped.report(stats, cards, False)

        first = ['wrapped', 'rhythm', 'weekend', 'record']
        self.assertEqual(re.findall(r'<figure class="story" id="(\w+)"', story()), first)
        a.checked = 1
        a.usage['unsplit_tokens'] = 73000
        page = story()
        self.assertEqual(re.findall(r'<figure class="story" id="(\w+)"', page), first + ['swearing', 'tokens'])
        self.assertIn('73 000', page)
        self.assertNotIn('models.dev', page)
        self.assertEqual(page.count('data-post="'), 6)

    def test_personal_roast_updates_only_the_offline_post(self):
        a = wrapped.Activity(2026)
        a.add(datetime(2026, 2, 1), 'chat')
        with patch.object(wrapped.tempfile, 'mkdtemp', return_value=str(self.root)):
            wrapped.render(a, 'all', True)
        page = self.root / 'index.html'
        original = page.read_text(encoding='utf-8')
        summary = (self.root / 'summary.json').read_bytes()
        command = [sys.executable, '-I', '-S', wrapped.__file__, 'post', str(self.root)]
        for text in ('Привет!\n\n</article><script>alert(1)</script><!--/post--> & 🦉', 'Другой текст.'):
            subprocess.run(command, input=text.encode(), check=True)
            updated = page.read_text(encoding='utf-8')
            self.assertEqual(updated.count('<script'), 1)
            self.assertIn(wrapped.escape(text), updated)
            self.assertEqual(updated.split('<!--post-->')[0], original.split('<!--post-->')[0])
            self.assertEqual(updated.split('<!--/post-->')[1], original.split('<!--/post-->')[1])
            self.check_album(updated, self.root, json.loads(summary)['cards'][:-1], text)
            self.assertEqual((self.root / 'summary.json').read_bytes(), summary)
        result = subprocess.run(command, input=b'  ', capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(page.read_text(encoding='utf-8'), updated)

    def codex_token_history(self, threads, messages):
        with closing(sqlite3.connect(self.home / 'state_5.sqlite')) as db:
            db.execute('''CREATE TABLE threads(id, source, thread_source, tokens_used,
                          created_at_ms, updated_at_ms, created_at, updated_at)''')
            db.executemany("INSERT INTO threads VALUES(?, 'cli', ?, ?, ?, ?, ?, ?)", threads)
            db.commit()
        with closing(sqlite3.connect(self.home / 'thread_history_1.sqlite')) as db:
            db.execute('CREATE TABLE thread_items(thread_id, item_id, item_type, created_at_ms)')
            db.executemany("INSERT INTO thread_items VALUES(?, ?, 'userMessage', ?)",
                           [(tid, str(i), ms) for i, (tid, ms) in enumerate(messages)])
            db.commit()

    def token_rollout(self, tid, rid, when='2026-03-01T10:00:00', **meta):
        with self.rollout(tid, [], **meta).open('a', encoding='utf-8') as stream:
            stream.write(json.dumps({'type': 'token_usage_record', 'timestamp': when,
                                     'payload': {'response_id': rid, 'model': 'gpt-5.4',
                                                 'usage': {'input_tokens': 100}}}) + '\n')

    def test_duplicate_response_does_not_enable_sqlite_fallback(self):
        now = int(datetime(2026, 3, 1).timestamp()) * 1000
        self.codex_token_history([(tid, 'user', 100, now, now, None, None) for tid in ('a', 'b', 'c')],
                                 [('a', now), ('b', now), ('c', now)])
        self.token_rollout('a', 'same-response')
        self.token_rollout('b', 'same-response')
        self.token_rollout('c', None)  # malformed record, still needs fallback
        a, _ = wrapped.collect(self.home, 2026)
        self.assertEqual(a.total_tokens(), 200)
        self.assertEqual(a.usage['unsplit_tokens'], 100)
        self.assertEqual(a.estimate()['priced_tokens'], 100)

    def test_sqlite_thread_source_and_rollout_exclusions(self):
        now = int(datetime(2026, 3, 1).timestamp()) * 1000
        roles = {'a': 'user', 'b': 'subagent', 'c': 'guardian_review', 'd': 'memory_consolidation',
                 'e': 'internal', 'f': None}
        self.codex_token_history([(tid, kind, 50, now, now, None, None) for tid, kind in roles.items()],
                                 [(tid, now) for tid in ('a', 'b', 'c', 'd', 'e')])
        self.token_rollout('c', 'guardian')
        self.token_rollout('f', 'memory', thread_source='memory_consolidation')
        a, _ = wrapped.collect(self.home, 2026)
        self.assertEqual(a.total_tokens(), 100)
        self.assertEqual(a.sessions, {'a': 1})
        self.assertEqual(a.subs, {'b'})

    def test_sqlite_service_filter_survives_rollout_only_messages(self):
        now = int(datetime(2026, 3, 1).timestamp()) * 1000
        self.codex_token_history([('guard', 'guardian_review', 100, now, now, None, None)], [])
        self.token_rollout('guard', 'ignored')
        self.rollout('chat', [('2026-03-01T10:00:00', {'type': 'user_message'})])
        a, source = wrapped.collect(self.home, 2026)
        self.assertEqual(source, 'jsonl')
        self.assertEqual(a.sessions, {'chat': 1})
        self.assertEqual(a.total_tokens(), 0)

    def test_sqlite_lifetime_totals_must_fit_one_local_year(self):
        start, end = [int(datetime(y, 1, 1).timestamp()) * 1000 for y in (2026, 2027)]
        self.codex_token_history([
            ('exact', None, 10, start, end-1, None, None),
            ('after', None, 20, start, end, None, None),
            ('before', None, 40, start-1, start, None, None),
            ('seconds', None, 80, None, None, start//1000, end//1000),
            ('undated', None, 160, None, None, None, None),
            ('split', None, 320, None, None, None, None),
            ('legacy', None, 640, start, None, None, None),
            ('rollout', None, 1280, start, None, None, None),
        ], [('exact', start), ('after', start), ('before', start), ('undated', start),
            ('split', start), ('split', end), ('legacy', start), ('legacy', end)])
        self.token_rollout('after', 'dated')
        self.token_rollout('rollout', 'other-year', '2027-01-02T10:00:00')
        a, _ = wrapped.collect(self.home, 2026)
        self.assertEqual(a.usage['unsplit_tokens'], 170)
        self.assertEqual(a.total_tokens(), 270)
        self.assertEqual(wrapped.collect(self.home, 2027)[0].total_tokens(), 100)

    def test_codex_sqlite_tokens_fallback_and_dedup(self):
        start_2026 = int(datetime(2026, 4, 1, 10).timestamp())
        start_2025 = int(datetime(2025, 12, 1, 10).timestamp())
        with closing(sqlite3.connect(self.home / 'state_5.sqlite')) as db:
            db.execute('CREATE TABLE threads(id TEXT, source TEXT, cwd TEXT, tokens_used INTEGER, created_at INTEGER)')
            db.executemany('INSERT INTO threads VALUES(?, ?, ?, ?, ?)', [
                ('a', 'cli', '/tmp/p', 5000, start_2026),
                ('b', 'vscode', '/tmp/p', 3000, start_2026),
                ('sub', '{"subagent":"review"}', '/tmp/p', 7000, start_2026),
                ('guard', '{"subagent":{"other":"guardian"}}', '/tmp/p', 99999, start_2026),
                ('old', 'cli', '/tmp/p', 88888, start_2025),
            ])
            db.commit()
        with closing(sqlite3.connect(self.home / 'thread_history_1.sqlite')) as db:
            db.execute('CREATE TABLE thread_items(thread_id, item_id, item_type, created_at_ms)')
            db.executemany('INSERT INTO thread_items VALUES(?,?,?,?)', [
                ('a', 'm1', 'userMessage', start_2026 * 1000),
                ('b', 'm2', 'userMessage', start_2026 * 1000),
            ])
            db.commit()
        # Rollout provides detailed token records for thread 'a'; 'b' and 'sub' must fall back to SQLite.
        path = self.rollout('a', [('2026-04-01T10:00:00', {'type': 'user_message'})])
        with path.open('a', encoding='utf-8') as stream:
            stream.write(json.dumps({'type': 'token_usage_record', 'timestamp': '2026-04-01T10:01:00',
                                     'payload': {'response_id': 'r1', 'model': 'gpt-5.4',
                                                 'usage': {'input_tokens': 1000, 'cached_input_tokens': 500,
                                                           'output_tokens': 200}}}))
        activity, source = wrapped.collect_all(self.home, 2026, user_home=self.root)
        self.assertEqual(source, 'all')
        s = activity.summary()
        # 'a' uses rollout (1000 + 200), 'b' (3000) + 'sub' (7000) use SQLite fallback; guard and old excluded.
        self.assertEqual(s['tokens']['input_tokens'], 1000)
        self.assertEqual(s['tokens']['output_tokens'], 200)
        self.assertEqual(s['tokens']['unsplit_tokens'], 10000)
        self.assertEqual(s['sources']['Codex']['tokens'], 11200)
        self.assertEqual(s['api_equivalent']['priced_tokens'], 1200)
        self.assertEqual(s['api_equivalent']['unpriced_tokens'], 10000)
        s['source'], s['title'] = 'all', 'TEST'
        for ru in (False, True):
            wrapped.token_card(s, ru)
            page = wrapped.report(s, {}, ru)
            self.assertIn('10 000', page)

    def test_codex_sqlite_only_tokens_without_rollouts(self):
        start_2026 = int(datetime(2026, 5, 1, 10).timestamp())
        with closing(sqlite3.connect(self.home / 'state_5.sqlite')) as db:
            db.execute('CREATE TABLE threads(id TEXT, source TEXT, tokens_used INTEGER, created_at INTEGER)')
            db.execute('INSERT INTO threads VALUES(?, ?, ?, ?)', ('only', 'vscode', 42000, start_2026))
            db.commit()
        with closing(sqlite3.connect(self.home / 'thread_history_1.sqlite')) as db:
            db.execute('CREATE TABLE thread_items(thread_id, item_id, item_type, created_at_ms)')
            db.execute('INSERT INTO thread_items VALUES(?,?,?,?)', ('only', 'm1', 'userMessage', start_2026 * 1000))
            db.commit()
        activity, _ = wrapped.collect_all(self.home, 2026, user_home=self.root)
        s = activity.summary()
        self.assertEqual(s['tokens'], {'unsplit_tokens': 42000})
        self.assertIsNone(s['model_responses'])
        self.assertIsNone(s['api_equivalent'])
        self.assertEqual(s['sources']['Codex']['tokens'], 42000)
        s['source'], s['title'] = 'all', 'TEST'
        for ru in (False, True):
            wrapped.token_card(s, ru)
            page = wrapped.report(s, {}, ru)
            self.assertIn('42 000', page)
