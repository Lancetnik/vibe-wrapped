import hashlib
import json
import re
import sqlite3
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib
from contextlib import closing
from datetime import datetime
from pathlib import Path

import wrapped


class PromptTest(unittest.TestCase):
    def test_published_prompts_match_script(self):
        script = Path(wrapped.__file__)
        digest = hashlib.sha256(script.read_bytes()).hexdigest()
        readme = script.with_name('README.md').read_text(encoding='utf-8')
        prompts = re.findall(r'```text\n(.*?)```', readme, re.DOTALL)
        self.assertEqual(len(prompts), 2)
        for lang, prompt in [('en', prompts[0]), ('ru', prompts[1])]:
            self.assertRegex(prompt, r'https://raw\.githubusercontent\.com/Lancetnik/codex-wrapped/[a-f0-9]{40}/wrapped\.py')
            self.assertIn(digest, prompt)
            self.assertIn(f'python3 -I -S wrapped.py --year 2026 --lang {lang}', prompt)


class WrappedTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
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

    def test_badges_and_layout(self):
        for count, hour, day in [(1, 0, 1), (3, 3, 5), (3, 16, 2), (15, 17, 1), (3, 8, 5), (3, 18, 5)]:
            a = wrapped.Activity(2026)
            for i in range(count):
                a.add(datetime(2026, 1, day+i, hour), 'tid')
            for ru in (True, False):
                wrapped.cover(a, a.summary(), ru, False)
        self.assertEqual(wrapped.local_time('2026-01-03T00:00:00Z'),
                         wrapped.local_time('2026-01-03T02:00:00+02:00'))

    def cli(self, *args):
        return subprocess.run([sys.executable, '-I', '-S', wrapped.__file__, '--year', '2026',
                               '--home', str(self.home), *args], cwd=self.root, capture_output=True, check=False)

    def test_cli_no_data_and_demo(self):
        empty = self.cli()
        self.assertNotEqual(empty.returncode, 0)
        self.assertEqual(list(self.root.iterdir()), [self.home])
        for lang in ('en', 'ru'):
            result = self.cli('--demo', '--lang', lang)
            self.assertEqual(result.returncode, 0, result.stderr)
            out = self.root / result.stdout.decode().strip()
            self.assertEqual({p.name for p in out.iterdir()}, {'summary.json', 'wrapped.png', 'rhythm.png'})
            self.assertIn('demo', (out / 'summary.json').read_text(encoding='utf-8'))
            for png in out.glob('*.png'):
                data = png.read_bytes()
                self.assertEqual(data[:8], b'\x89PNG\r\n\x1a\n')
                self.assertEqual(struct.unpack('>II', data[16:24]), (1080, 1350))
                self.assertEqual(len(zlib.decompress(data[41:-16])), 1350*(1+3*1080))
