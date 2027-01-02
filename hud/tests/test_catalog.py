import json
from contextlib import closing
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from catalog import CatalogRefresh,read_catalog
from unittest.mock import patch
A='00000001-0000-7000-8000-000000000001'
B='00000002-0000-7000-8000-000000000002'
class CatalogTests(unittest.TestCase):
    def test_long_title_reuse_preserves_distinct_anchors_and_aliases(self):
        from routing import PackedTitle, normalized
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            cache = CatalogRefresh(home)
            prefix = '界面\0🚂' * 400
            long = prefix + '甲'
            padded = ' ' * 1300 + ' Straße 🚂 '
            with closing(sqlite3.connect(home/'state_5.sqlite')) as db:
                db.execute('CREATE TABLE threads(id,title,rollout_path,first_user_message,name,cwd)')
                db.executemany('INSERT INTO threads VALUES(?,?,?,?,?,?)', [
                    (A, long, '', long, '别名', folder),
                    (B, padded, '', padded, None, folder)])
                db.commit()
                initial = cache.initial()
                self.assertIsInstance(initial[0]['name'], PackedTitle)
                self.assertIsInstance(initial[1]['name'], PackedTitle)
                again = cache.poll(initial, 0)
                self.assertIs(initial[0]['name'], again[0]['name'])
                self.assertEqual(again[0]['anchors'], [])
                self.assertEqual(again[1]['anchors'], [normalized(padded)])
                db.execute('UPDATE threads SET first_user_message=? WHERE id=?', (' 同名 消歧 ', A))
                db.commit()
                changed = cache.poll(again, 0)
                self.assertEqual(changed[0]['anchors'], ['同名消歧'])
                self.assertEqual(again[0]['anchors'], [])
                db.execute('UPDATE threads SET title=?, first_user_message=? WHERE id=?',
                           (prefix+'乙', '中'*400, A))
                db.commit()
                latest = cache.poll(changed, 0)
                self.assertEqual(list(map(str, latest[0]['aliases'])), ['别名', long, prefix+'乙'])
                self.assertEqual(latest[0]['anchors'], ['同名消歧', '中'*400])
                self.assertEqual(str(again[0]['name']), long)
                self.assertEqual(json.dumps(latest, default=str), json.dumps(read_catalog(home, changed), default=str))

    def test_refresh_shares_unchanged_lists_and_detaches_updates(self):
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            (home/'sessions').mkdir()
            file = str(home/'sessions'/f'rollout-{A}.jsonl')
            new_file = str(home/'sessions'/f'rollout-next-{A}.jsonl')
            with closing(sqlite3.connect(home/'state_5.sqlite')) as db:
                db.execute('CREATE TABLE threads(id,title,rollout_path,first_user_message,cwd)')
                db.execute('INSERT INTO threads VALUES(?,?,?,?,?)', (A,'one',file,'first',folder))
                db.commit()
                cache = CatalogRefresh(home)
                first = cache.history()
                second = cache.poll(first,0)
                self.assertEqual(first,second)
                for field in ('files','aliases','anchors'):
                    self.assertIs(first[0][field],second[0][field])
                db.execute('UPDATE threads SET title=?,rollout_path=?,first_user_message=?',
                           ('two',new_file,'later'))
                db.commit()
                third = cache.poll(second,0)
                self.assertEqual(third,read_catalog(home,second))
                self.assertEqual(first[0]['aliases'],['one'])
                self.assertEqual(second[0]['files'],[file])
                self.assertEqual(first[0]['anchors'],['first'])
                self.assertEqual(third[0]['aliases'],['one','two'])
                self.assertEqual(third[0]['files'],[file,new_file])
                self.assertEqual(third[0]['anchors'],['first','later'])

    def test_owned_archive_path_fast_path_still_checks_foreign_and_segment(self):
        from catalog import stale_foreign_rollout
        with tempfile.TemporaryDirectory() as folder:
            own = str(Path(folder)/f'rollout-time-{A}.jsonl.zst')
            foreign = str(Path(folder)/f'rollout-time-{B}.jsonl.zst')
            segment = str(Path(folder)/f'rollout-time-{A}_{B}.jsonl.zst')
            with patch('catalog.Path',side_effect=AssertionError('parsed own path')):
                self.assertFalse(stale_foreign_rollout(own,A))
            self.assertTrue(stale_foreign_rollout(foreign,A))
            self.assertFalse(stale_foreign_rollout(segment,A))
            self.assertFalse(stale_foreign_rollout(Path(own),A))

    def test_long_title_survives_rename_search_and_cross_session_matching(self):
        from routing import current_title_matches, normalized, resolve_thread

        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            cache = CatalogRefresh(home)
            shared = '消息与代码 abc 123\n' * 350
            first, other = shared + 'Straße', shared + '另一条'
            with closing(sqlite3.connect(home/'state_5.sqlite')) as db:
                db.execute('CREATE TABLE threads(id,title,rollout_path)')
                db.executemany('INSERT INTO threads VALUES(?,?,?)', [(A,first,''), (B,other,'')])
                db.commit()
                rows = cache.history()
                rows = cache.poll(rows, 0)
                self.assertTrue(rows[0]['name'] is rows[0]['aliases'][0])
                self.assertEqual(str(rows[0]['name']), first)
                self.assertEqual(str(rows[1]['name']), other)
                self.assertEqual(current_title_matches(rows, {normalized(first)}), [rows[0]])
                self.assertFalse(current_title_matches(rows, {normalized(shared+'Street')}))
                self.assertEqual(resolve_thread({'document_title': shared+'STRASSE'}, rows, {})[0], A)
                db.execute("UPDATE threads SET title='短标题' WHERE id=?", (A,))
                db.commit()
                updated = cache.poll(rows, 0)
            self.assertEqual(updated[0]['name'], '短标题')
            self.assertEqual(list(map(str, updated[0]['aliases'])), [first,'短标题'])
            self.assertEqual(resolve_thread({'document_title': first}, updated, {})[0], A)
            self.assertEqual(str(rows[0]['name']), first)
            self.assertIsInstance(read_catalog(home)[1]['name'], str)

    def test_scan_skips_external_links_and_filters_archives(self):
        from catalog import rollout_paths
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            day = home / 'sessions' / '2026' / '12' / '23'
            day.mkdir(parents=True)
            plain = day / f'rollout-{A}.jsonl'
            archive = home / 'archived_sessions' / f'rollout-{B}.jsonl.zst'
            archive.parent.mkdir()
            plain.touch()
            archive.touch()
            outside = home / 'outside'
            outside.mkdir()
            (outside / 'external.jsonl').touch()
            try:
                (day / 'link').symlink_to(outside, target_is_directory=True)
                (day / 'alias.jsonl').symlink_to(outside / 'external.jsonl')
            except OSError as exc:
                self.skipTest(str(exc))
            self.assertEqual(list(rollout_paths(home)), [str(plain)])
            self.assertEqual(list(rollout_paths(home, B, compressed=True)), [str(archive)])

    def test_compressed_history_and_stale_plain_path_resolve_without_duplicates(self):
        from backports import zstd
        from catalog import rollout_owner
        from telemetry import SessionTelemetry
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            day = home/'sessions'
            day.mkdir()
            plain = day/f'rollout-2026-12-15T00-00-00-{A}.jsonl'
            archive = Path(str(plain)+'.zst')
            continuation = day/f'rollout-2026-12-16T00-00-00-{A}_{B}.jsonl.zst'
            def records(n):
                rows = [('session_meta',dict(id=A)),
                        ('event_msg',dict(type='task_started',turn_id='turn')),
                        ('token_usage_record',dict(thread_id=A,turn_id='turn', response_id='resp',
                                                   model='test', usage=dict(input_tokens=10, output_tokens=n))),
                        ('event_msg',dict(type='task_complete',turn_id='turn',duration_ms=2000))]
                return b''.join(json.dumps(dict(type=k, timestamp=f'2026-12-15T00:00:0{i}Z', payload=p)).encode()+b'\n'
                                for i,(k,p) in enumerate(rows))
            archive.write_bytes(zstd.compress(records(100)))
            continuation.write_bytes(zstd.compress(records(100)))
            with closing(sqlite3.connect(home/'state_5.sqlite')) as db:
                db.execute('CREATE TABLE threads(id,title,rollout_path,name,cwd)')
                db.execute('INSERT INTO threads VALUES(?,?,?,?,?)',(A,'',str(plain),'New name',str(home/'ExampleProject')))
                db.commit()
            rows = read_catalog(home)
            self.assertEqual(rows[0]['name'],'New name')
            self.assertEqual(rows[0]['project'],'ExampleProject')
            self.assertEqual(rollout_owner(continuation), A)
            self.assertEqual(rows[0]['files'],[str(archive)])
            self.assertEqual(len(CatalogRefresh(home).history()),1)
            tail = SessionTelemetry([archive,continuation],A).poll()
            self.assertEqual(tail.outputs,100)
            with patch('backports.zstd.open',side_effect=AssertionError('repeated decompression')):
                tail.poll()
            self.assertEqual(tail.completed_performance('turn')['tokens_per_second'],50)
            plain.write_bytes(records(120))
            self.assertEqual(SessionTelemetry([archive,plain], A).poll().outputs,120)
            self.assertEqual(SessionTelemetry([plain,archive], A).poll().outputs,120)
            self.assertTrue(archive.exists())
            self.assertEqual(tail.poll().outputs,120)
            self.assertEqual(tail.poll().outputs,120)
            plain.unlink()
            self.assertEqual(tail.poll().outputs,100)
            self.assertEqual(tail.poll().outputs,100)

    def test_bad_archive_never_invents_usage_or_prevents_a_good_segment(self):
        from backports import zstd
        from telemetry import SessionTelemetry
        with tempfile.TemporaryDirectory() as folder:
            home=Path(folder)
            bad=home/'bad.jsonl.zst'
            bad.write_bytes(b'not zstandard')
            good=home/'good.jsonl'
            good.write_text(json.dumps(dict(type='session_meta',payload=dict(id=A)))+'\n')
            tail=SessionTelemetry([good,bad],A).poll()
            self.assertTrue(tail.read_warning)
            self.assertIsNone(tail.performance()['tokens_per_second'])
            bad.write_bytes(zstd.compress(good.read_bytes()))
            self.assertIsNone(tail.poll().read_warning)

    def test_history_and_binding_include_late_segments_without_recursive_rescan(self):
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            day = home/'sessions'/'2026'/'12'/'01'
            day.mkdir(parents=True)
            main = day/f'rollout-original-{A}.jsonl'
            main.touch()
            other = day/'unusual.jsonl'
            other.write_text(json.dumps(dict(type='session_meta',payload=dict(id=B)))+'\n')
            cache = CatalogRefresh(home)
            rows = {row['id']:row['files'] for row in cache.history()}
            self.assertEqual(rows,{A:[str(main)],B:[str(other)]})
            extra = day/f'rollout-more-{A}_{B}.jsonl'
            extra.touch()
            with patch('catalog.os.walk',side_effect=AssertionError('recursive rescan')):
                self.assertEqual(set(cache.segments(A, rows[A])),{str(main),str(extra)})
                self.assertNotIn(str(extra), cache.segments(B, rows[B]))

    def test_stale_foreign_index_entry_does_not_hide_real_source_errors(self):
        with tempfile.TemporaryDirectory() as folder:
            home=Path(folder)
            own=home/f'rollout-2026-11-28T00-00-00-{A}.jsonl'
            mirror=home/f'rollout-2026-11-28T01-00-00-{B}.jsonl'
            stale=home/f'rollout-2026-10-24T00-00-00-{B}.jsonl'
            mirror.touch()
            existing=[dict(id=A,files=list(map(str,[own,mirror,stale])))]
            self.assertEqual(read_catalog(home,existing)[0]['files'],list(map(str,[own,mirror])))

    def test_unchanged_catalog_skips_read_but_periodically_rechecks(self):
        with tempfile.TemporaryDirectory() as folder:
            cache=CatalogRefresh(Path(folder))
            with patch('catalog.time.monotonic',side_effect=[1,3,32]), patch('catalog.read_catalog',return_value=[]) as read:
                self.assertEqual(cache.poll([]),[])
                self.assertIsNone(cache.poll([]))
                self.assertEqual(cache.poll([]),[])
                self.assertEqual(read.call_count,2)

    def test_index_and_uncheckpointed_wal_writes_invalidate_catalog(self):
        with tempfile.TemporaryDirectory() as folder:
            home=Path(folder);cache=CatalogRefresh(home)
            with closing(sqlite3.connect(home/'state_5.sqlite')) as conn:
                conn.execute('PRAGMA journal_mode=WAL')
                conn.execute('CREATE TABLE threads(id,title,rollout_path)')
                conn.commit()
                self.assertEqual(cache.poll([]),[])
                self.assertIsNone(cache.poll([]))
                conn.execute('INSERT INTO threads VALUES(?,?,?)',(A,'first',''));conn.commit()
                rows=cache.poll([])
                self.assertEqual(rows[0]['id'],A)
                (home/'session_index.jsonl').write_text(json.dumps(dict(id=B,thread_name='added'))+'\n')
                self.assertEqual({row['id'] for row in cache.poll(rows)},{A,B})

    def test_new_thread_discovered_before_session_index_exists_without_writing_native_db(self):
        with tempfile.TemporaryDirectory() as d:
            home=Path(d);(home/'sessions').mkdir();p=home/'sessions/new.jsonl';p.write_text('')
            db=home/'state_5.sqlite'
            with closing(sqlite3.connect(db)) as c,c:
                c.execute('CREATE TABLE threads(id,title,rollout_path,first_user_message)')
                c.execute('INSERT INTO threads VALUES(?,?,?,?)',(A,'sample topic',str(p),'pingg'))
            before=db.read_bytes();rows=read_catalog(home)
            self.assertEqual(rows[0]['id'],A);self.assertEqual(rows[0]['anchors'],['pingg'])
            self.assertEqual(len(rows[0]['files']), 1)
            self.assertTrue(p.samefile(rows[0]['files'][0]))
            self.assertEqual(before, db.read_bytes())
            # A new row appears while the widget is already running.
            with closing(sqlite3.connect(db)) as c,c:c.execute('INSERT INTO threads VALUES(?,?,?,?)',(B,'sample topic',str(home/'sessions/later.jsonl'),'ping'))
            self.assertEqual({s['id'] for s in read_catalog(home,rows)},{A,B})
    def test_existing_path_reused_but_changed_path_checked_again(self):
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            (home/'sessions').mkdir()
            source = home/'sessions'/'a.jsonl'
            source.touch()
            with closing(sqlite3.connect(home/'state_5.sqlite')) as db:
                db.execute('CREATE TABLE threads(id,title,rollout_path)')
                db.execute('INSERT INTO threads VALUES(?,?,?)', (A, 'example', str(source)))
                db.commit()
                rows = read_catalog(home)
                with patch('catalog.local_rollout', side_effect=AssertionError('repeated resolution')):
                    self.assertEqual(read_catalog(home, rows), rows)
                db.execute('UPDATE threads SET rollout_path=?', (str(home/'outside.jsonl'),))
                db.commit()
                self.assertEqual(read_catalog(home, rows), rows)

    def test_unsafe_external_path_and_invalid_thread_id_not_followed(self):
        with tempfile.TemporaryDirectory() as d:
            home=Path(d)
            with closing(sqlite3.connect(home/'state_5.sqlite')) as c,c:
                c.execute('CREATE TABLE threads(id,title,rollout_path)')
                c.execute('INSERT INTO threads VALUES(?,?,?)',(A,'hello',str(home.parent/'outside.jsonl')))
                c.execute('INSERT INTO threads VALUES(?,?,?)',('../invalid','hello','bad'))
            rows=read_catalog(home);self.assertEqual(len(rows),1);self.assertEqual(rows[0]['files'],[])
    def test_catalog_refresh_reuses_titles_until_index_changes(self):
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            index = home/'session_index.jsonl'
            index.write_text(json.dumps(dict(id=A,thread_name='first'))+'\n')
            cache = CatalogRefresh(home)
            rows = cache.poll([])
            with patch('catalog.json.loads', side_effect=AssertionError('reparsed unchanged index')):
                self.assertEqual(cache.poll(rows, max_age=0), rows)
            index.write_text(json.dumps(dict(id=A,thread_name='second title'))+'\n')
            self.assertEqual(cache.poll(rows)[0]['name'], 'second title')

    def test_index_and_db_titles_are_aliases_not_duplicate_catalog_entries(self):
        with tempfile.TemporaryDirectory() as d:
            home=Path(d)
            with closing(sqlite3.connect(home/'state_5.sqlite')) as c,c:
                c.execute('CREATE TABLE threads(id,title,rollout_path)');c.execute('INSERT INTO threads VALUES(?,?,?)',(A,'sample topic',''))
            (home/'session_index.jsonl').write_text(json.dumps(dict(id=A,thread_name='Clarify sample topic'))+'\n',encoding='utf-8')
            rows=read_catalog(home);self.assertEqual(len(rows),1)
            self.assertEqual(set(rows[0]['aliases']),{'sample topic','Clarify sample topic'})

    def test_windows_verbatim_path_and_continuation_rollout_are_accepted(self):
        from catalog import foreign_rollout_name, local_rollout
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            (home / 'sessions').mkdir()
            cont = home / 'sessions' / f'rollout-2026-12-02T10-50-54-{A}_{B}.jsonl'
            cont.write_text('', encoding='utf-8')
            self.assertFalse(foreign_rollout_name(cont, A))
            self.assertTrue(foreign_rollout_name(home / 'sessions' / f'rollout-2026-12-02T10-50-54-{B}.jsonl', A))
            verbatim = '\\\\?\\' + str(cont.resolve())
            resolved = local_rollout(home, verbatim)
            self.assertIsNotNone(resolved)
            self.assertTrue(cont.samefile(resolved))

if __name__=='__main__':unittest.main()
