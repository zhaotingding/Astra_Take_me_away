"""分项估算只处理合成日志，在本地证明去重、时间边界和压缩行为。"""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from context_mix import RUNTIME, VOCAB, count_item, local_encoder
from hud_model import context_rows, context_segments, context_tooltip
from telemetry import SessionTelemetry
from hud_fixtures import amount, end, obj, raw, start


def message(role, tags, text):
    return dict(type='message', role=role,
                content=[dict(type='input_text', text=t) for t in text],
                internal_chat_message_metadata_passthrough=dict(content_item_kinds=tags))


def snapshot(seconds, size=1000):
    last = amount(i=size-10, c=0, o=10)
    return obj('event_msg', dict(type='token_count', info=dict(
        total_token_usage=amount(i=6000), last_token_usage=last, model_context_window=2000)), seconds)


class ContextMixTests(unittest.TestCase):
    def test_batch_order_keeps_missing_times_ties_slices_and_segment_rollback(self):
        import context_mix
        from telemetry import _EventBatch, _EventBlock, _event_sorter, _ordered_events
        block = _EventBlock()
        rows = [(2., 0, block.append(b'first'), 'alpha'), (None, 3, {}, None),
                (-1., 0, b'past', 'alpha'), (0., 3, b'zero', 'beta'),
                (2., 0, block.append(b'last'), 'beta'), (2., -1, b'earlier', 'gamma')]
        expected = list(_ordered_events(rows.copy()))
        sorters = [lambda ptr, size: 0]
        native = _event_sorter(context_mix.TOKEN_LIBRARY)
        if native:
            def checked(ptr, size):
                self.assertEqual(native(ptr, size), 1)
                return 1
            sorters.append(checked)
        for sorter in sorters:
            batch = _EventBatch(sorter)
            for row in rows[:3]:
                batch.append(row)
            batch.append((1., 2**80, b'damaged', 'bad'))
            batch.truncate(3)
            self.assertFalse(batch.extra)
            for row in rows[3:]:
                batch.append(row)
            self.assertEqual(list(batch.ordered()), expected)
            self.assertEqual(batch.records, [None]*len(rows))

    def test_batch_preserves_unusual_ordinals_without_truncation(self):
        from telemetry import _EventBatch, _event_sorter, _ordered_events
        self.assertIsNone(_event_sorter(None))
        rows = [(4., val, str(i), 'a') for i, val in enumerate(
            [2**90, 2**90-1, -2**80, 1.5, -1, 1, 1.25, 0, 1.5])]
        batch = _EventBatch(lambda *_: self.fail('unsupported keys must not be narrowed'))
        for row in rows:
            batch.append(row)
        self.assertEqual(list(batch.ordered()), list(_ordered_events(rows)))

    def test_packed_response_blocks_preserve_order_and_deferred_mix(self):
        from backports import zstd
        from costs import estimate
        from hud_fixtures import state
        events = [start(), obj('turn_context',dict(turn_id='t1',model='gpt-a'),1)]
        for i in range(18):
            item = dict(type='function_call_output',call_id=f'cmd-{i}',output='sample '*120+str(i))
            events.append(obj('response_item',item,2+i/10))
        events.extend([obj('response_item',message('assistant',[],['界'*5000]),4),
                       raw(s=5),snapshot(6),end(s=7)])
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'log.jsonl'
            path.write_text(''.join(json.dumps(e)+'\n' for e in reversed(events)),encoding='utf8')
            reference = SessionTelemetry(path,'s1').poll()
            # 只统计排序和延后分类共用的事件块，计时明细由 TurnClock 单独压缩。
            with patch('telemetry._PACK_BATCH_BYTES',1), patch('telemetry._EVENT_BLOCK_BYTES',8192), \
                    patch('telemetry.zstd', wraps=zstd, ZstdError=zstd.ZstdError) as codec:
                pack, unpack = codec.compress, codec.decompress
                staged = SessionTelemetry(path,'s1').poll(defer_context=True)
                self.assertIsInstance(staged.turns['t1'].clock._packed, bytes)
                self.assertGreaterEqual(pack.call_count,2)
                self.assertEqual(unpack.call_count,pack.call_count)
                self.assertTrue(staged.finish_context(lambda:False))
                self.assertEqual(unpack.call_count,pack.call_count)
                self.assertIsInstance(staged.turns['t1'].clock._packed, bytes)
                self.assertIsNone(staged._mix_jobs)
            self.assertEqual(staged.offsets,reference.offsets)
            self.assertEqual(staged.completed_performance('t1'),reference.completed_performance('t1'))
            self.assertEqual(estimate(staged,state()),estimate(reference,state()))
            self.assertEqual(vars(staged.context_mix),vars(reference.context_mix))

    def test_bad_compressed_segment_discards_already_packed_events(self):
        from backports import zstd
        events = [obj('response_item',message('assistant',[],['x'*800]),i+1) for i in range(20)]
        events.append(raw(turn='broken',s=22))
        with tempfile.TemporaryDirectory() as folder:
            broken = Path(folder)/'broken.jsonl.zst'
            broken.write_bytes(zstd.compress(b''.join(json.dumps(e).encode()+b'\n' for e in events))+b'bad archive')
            good = Path(folder)/'good.jsonl'
            good.write_text(''.join(json.dumps(e)+'\n' for e in [start(),raw(),snapshot(3),end()]))
            with patch('telemetry._EVENT_BLOCK_BYTES',8192), \
                    patch('telemetry.zstd', wraps=zstd, ZstdError=zstd.ZstdError) as codec:
                tail = SessionTelemetry([broken,good],'s1').poll(defer_context=True)
                self.assertGreater(codec.compress.call_count,0)
                self.assertTrue(tail.read_warning)
                self.assertTrue(tail.finish_context(lambda:False))
                self.assertNotIn('broken',tail.turns)
                self.assertEqual(tail.outputs,20)
                self.assertFalse(tail.context_mix.seen)

    def test_cancelled_block_replay_releases_jobs_and_never_decodes_log_fields(self):
        events = [obj('response_item',message('assistant',[],['x'*850]),i) for i in range(18)]
        events.append(snapshot(22))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'events.jsonl'
            path.write_text(''.join(json.dumps(event)+'\n' for event in events))
            with patch('telemetry._PACK_BATCH_BYTES',1), patch('telemetry._EVENT_BLOCK_BYTES',8192):
                tail = SessionTelemetry(path,'s1').poll(defer_context=True)
                self.assertTrue(tail.mix_pending)
                self.assertFalse(tail.finish_context(lambda:True))
                self.assertIsNone(tail._mix_jobs)
                self.assertIsNone(tail.context_mix.snapshot)
                tail = SessionTelemetry(path,'s1',track_context=False).poll(defer_context=True)
                self.assertFalse(tail.mix_pending)
            # 普通外部事件中的同名字段不能使反序列化入口可达。
            event = dict(events[0], packed='garbage', record='garbage')
            with patch('telemetry._unpack_event',side_effect=AssertionError('unexpected deserialization')):
                SessionTelemetry(path,'s1').consume(event)

    def test_large_segment_and_small_append_preserve_history_and_order(self):
        import marshal
        from costs import estimate
        from turn_stats import turn_metrics
        from hud_fixtures import state

        events = [start(), obj('turn_context', dict(turn_id='t1', model='gpt-a', effort='high'), 1),
                  obj('response_item', message('user', [], ['问题']), 2),
                  obj('response_item', dict(type='function_call', call_id='x', arguments='{}'), 3),
                  obj('response_item', dict(type='function_call_output', call_id='x', output='done'), 4),
                  raw(s=5), snapshot(6), end(s=7)]
        extra = [obj('event_msg', dict(type='user_message', turn_id='t1', message='补充'), 2),
                 raw(s=5), snapshot(8)]
        extra[0]['ordinal'] = 1
        with tempfile.TemporaryDirectory() as folder:
            first, second = [Path(folder)/name for name in ('first.jsonl', 'second.jsonl')]
            first.write_text(''.join(json.dumps(e)+'\n' for e in reversed(events)), encoding='utf8')
            second.write_text(json.dumps(extra[0])+'\n', encoding='utf8')
            with patch('telemetry._PACK_BATCH_BYTES', first.stat().st_size), \
                    patch('telemetry.marshal.dumps', wraps=marshal.dumps) as packed:
                tail = SessionTelemetry([first, second], 's1').poll(defer_context=True)
                self.assertEqual(packed.call_count, len(events))
                self.assertTrue(tail.finish_context(lambda: False))
                with first.open('a', encoding='utf8') as f:
                    for e in extra[1:]:
                        print(json.dumps(e), file=f)
                tail.poll()
                self.assertEqual(packed.call_count, len(events))
            with patch('telemetry._PACK_BATCH_BYTES', 10**9):
                ref = SessionTelemetry([first, second], 's1').poll()
            self.assertEqual(tail.offsets, ref.offsets)
            self.assertEqual(tail.totals, ref.totals)
            self.assertEqual(turn_metrics(tail), turn_metrics(ref))
            self.assertEqual(tail.completed_performance('t1'), ref.completed_performance('t1'))
            self.assertEqual(estimate(tail, state(), request_turn='t1'), estimate(ref, state(), request_turn='t1'))
            self.assertEqual(vars(tail.context_mix), vars(ref.context_mix))

    def test_deferred_incremental_compaction_keeps_tools_and_deduplication(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'test.jsonl'
            tail = SessionTelemetry(path, 's1')
            tool = obj('response_item', dict(type='additional_tools', tools=[dict(name='note')]), 1)
            user = obj('response_item', message('user', [], ['first']), 2)
            result = obj('response_item', dict(type='function_call_output', call_id='a', output='answer'), 6)
            for events in ([tool, user, snapshot(3)], [user, snapshot(4)],
                           [obj('compacted', dict(replacement_history=[message('developer', [], ['new'])]), 5),
                            result, raw(s=7), snapshot(8)], [result, snapshot(9)]):
                with path.open('a', encoding='utf8') as stream:
                    for event in events:
                        print(json.dumps(event), file=stream)
                tail.poll(defer_context=True)
                self.assertTrue(tail.finish_context(lambda: False, incremental=True))
                reference = SessionTelemetry(path, 's1').poll()
                self.assertEqual(vars(tail.context_mix), vars(reference.context_mix))
                self.assertEqual(tail.totals, reference.totals)

    def test_media_and_empty_items_do_not_wake_an_idle_encoder(self):
        with patch('context_mix.local_encoder', side_effect=AssertionError('cold load')):
            self.assertFalse(count_item(dict(type='message', role='user', content=[dict(type='input_image')])))
            self.assertFalse(count_item(dict(type='function_call_output', output='')))
            self.assertFalse(count_item(dict(type='reasoning', encrypted_content='skip')))

    def test_local_encoder_matches_token_ids_without_registering_python_vocabulary(self):
        import tiktoken
        from tiktoken import registry

        local_encoder.cache_clear()
        self.addCleanup(local_encoder.cache_clear)
        with patch.dict(registry.ENCODINGS, clear=True), \
                patch('tiktoken.load.read_file', side_effect=AssertionError('network')), \
                patch.dict(os.environ, TIKTOKEN_CACHE_DIR='original'):
            actual = local_encoder()
            self.assertIsNotNone(actual)
            self.assertIs(actual, local_encoder())
            self.assertEqual(os.environ['TIKTOKEN_CACHE_DIR'], 'original')
            self.assertNotIn('o200k_base', registry.ENCODINGS)
            os.environ['TIKTOKEN_CACHE_DIR'] = str(RUNTIME/'encoding')
            reference = tiktoken.get_encoding('o200k_base')
            cases = ['', '中文，English 123456', '日本語 العربية', '👋🏿👩‍💻', 'e\u0301',
                     'def f(x):\r\n    return x**2\n', '<|endoftext|>', '词表 test '*8000,
                     '\ud800', '\udc00', 'a\ud83d\ude80b', '\ud800👋\udc00']
            for text in cases:
                self.assertEqual(actual.encode_ordinary(text), reference.encode_ordinary(text))

    def test_missing_or_corrupt_local_vocab_stays_offline(self):
        self.addCleanup(local_encoder.cache_clear)
        with tempfile.TemporaryDirectory() as folder, patch('context_mix.RUNTIME', Path(folder)), \
                patch('tiktoken.load.read_file', side_effect=AssertionError('network')):
            local_encoder.cache_clear()
            self.assertIsNone(local_encoder())
            local_encoder.cache_clear()
            vocab = Path(folder)/'encoding'/VOCAB
            vocab.parent.mkdir()
            vocab.write_bytes(b'invalid')
            self.assertIsNone(local_encoder())
            self.assertEqual(vocab.read_bytes(), b'invalid')

    def test_incompatible_native_library_uses_validated_local_encoder(self):
        with tempfile.TemporaryDirectory() as folder, patch('tiktoken.load.read_file', side_effect=AssertionError):
            library = Path(folder)/'AstraToken.dll'
            library.write_bytes(b'not a library')
            local_encoder.cache_clear()
            self.addCleanup(local_encoder.cache_clear)
            with patch('context_mix.TOKEN_LIBRARY', library):
                self.assertEqual(local_encoder().encode_ordinary('hello world'), [24912, 2375])
                self.assertEqual(count_item(message('user', [], ['hello world'])), {'messages': 2})

    def test_multiple_sources_skip_superseded_text_but_keep_history(self):
        from turn_stats import turn_metrics
        from costs import estimate
        from astra_watch import watch_turn
        before = [start(), obj('turn_context', dict(turn_id='t1', model='gpt-a', effort='high'),1),
                  obj('response_item', dict(type='additional_tools',tools=[dict(name='note')]),1),
                  obj('response_item', message('user', [], ['first question']),2),
                  obj('response_item', dict(type='function_call',call_id='a',arguments='{}'),3),
                  obj('response_item', dict(type='function_call_output',call_id='a',output='old '*4000),4),
                  raw(s=5), end(ms=6000,s=6)]
        after = [obj('compacted',dict(replacement_history=[message('developer',[],['summary'])]),7),
                 obj('response_item',message('user',[],['new']),8),snapshot(9)]
        reference = SessionTelemetry('unused','s1')
        for event in before+after:
            reference.consume(event)
        with tempfile.TemporaryDirectory() as folder:
            paths = [Path(folder)/name for name in ('a.jsonl','b.jsonl')]
            for path,events in zip(paths,(before,after)):
                path.write_text(''.join(json.dumps(event)+'\n' for event in events))
            with patch('telemetry.count_item',wraps=count_item) as count:
                result = SessionTelemetry(paths,'s1').poll()
                self.assertEqual([c.args[0]['type'] for c in count.call_args_list],['additional_tools','message'])
            for extract in (lambda t:t.totals, lambda t:t.context_mix.snapshot, turn_metrics,
                            lambda t:t.turns['t1']['questions'], lambda t:estimate(t,({},set())),
                            lambda t:watch_turn(t,'t1')):
                self.assertEqual(extract(result),extract(reference))

    def test_first_paint_precedes_tokenization_and_preserves_all_boundaries(self):
        events = [
            obj('response_item', dict(type='additional_tools',tools=[dict(name='note')]),1),
            obj('response_item', message('user', [], ['old '*500]),2),
            obj('compacted', dict(replacement_history=[message('developer', [], ['summary'])]),3),
            obj('response_item', message('assistant', [], ['answer']),4),
            raw(s=5), snapshot(6),
            obj('response_item', message('user', [], ['following message']),7),
        ]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'test.jsonl'
            path.write_text(''.join(json.dumps(event)+'\n' for event in events))
            reference = SessionTelemetry(path, 's1').poll()
            with patch('telemetry.count_item', side_effect=AssertionError('blocking tokenization')):
                staged = SessionTelemetry(path, 's1').poll(defer_context=True)
            self.assertEqual(staged.totals, reference.totals)
            self.assertEqual(staged.window_usage, reference.window_usage)
            self.assertTrue(staged.mix_pending)
            self.assertIsNone(staged.context_mix.snapshot)
            self.assertTrue(staged.finish_context(lambda: False))
            self.assertFalse(staged.mix_pending)
            self.assertEqual(vars(staged.context_mix), vars(reference.context_mix))
            with path.open('a') as stream:
                stream.write(json.dumps(snapshot(8))+'\n')
            self.assertEqual(vars(staged.poll().context_mix), vars(reference.poll().context_mix))
            self.assertIsNone(SessionTelemetry(path, 's1').poll(defer_context=True, cancelled=lambda:True))
            stale = SessionTelemetry(path, 's1').poll(defer_context=True)
            self.assertFalse(stale.finish_context(lambda: True))
            self.assertIsNone(stale.context_mix.snapshot)

    def test_split_media_headers_keep_record_boundaries_and_offsets(self):
        from io import BytesIO
        from telemetry import _READ_CHUNK, _read_record
        for kind in ('image', 'audio'):
            prefix = f'"type":"input_{kind}","{kind}_url":"data:{kind}/x;base64,'.encode()
            for split in (1, len(prefix)//2, len(prefix)-1):
                head = b'{' + b' ' * (_READ_CHUNK - split - 1) + prefix
                end = b'","text":"keep"}\n'
                row = head + b'A' * (_READ_CHUNK + 50) + end
                stream = BytesIO(row + b'{}\n')
                line, consumed = _read_record(stream, None)
                self.assertEqual(consumed, len(row))
                self.assertEqual(len(line), len(head + end))
                self.assertEqual(line, head + end)
                self.assertEqual(stream.readline(), b'{}\n')

    def test_media_heavy_compactions_preserve_offsets_and_latest_mix(self):
        from backports import zstd
        from telemetry import _READ_CHUNK
        media='A'*(_READ_CHUNK*2)
        audio=dict(type='input_audio',audio_url='data:audio/wav;base64,'+media)
        image=dict(type='input_image',image_url='data:image/png;base64,'+media)
        tools=dict(type='additional_tools',tools=[dict(name='lookup')])
        row=dict(type='message',role='user',content=[image,dict(type='input_text',text='hello'),audio])
        history=[tools,row]
        records=[obj('compacted',dict(replacement_history=[message('user',[],['old'])]),1),
                 obj('compacted',dict(replacement_history=history),2),snapshot(3)]
        reference=SessionTelemetry('unused','s1')
        for record in records:
            reference.consume(record)
        data=b''.join(json.dumps(record).encode()+b'\n' for record in records)
        with tempfile.TemporaryDirectory() as folder:
            for compressed in (False,True):
                path=Path(folder)/('archive.jsonl.zst' if compressed else 'test.jsonl')
                path.write_bytes(zstd.compress(data) if compressed else data)
                with patch('telemetry.json.loads',wraps=json.loads) as loads:
                    tail=SessionTelemetry(path,'s1').poll(defer_context=True)
                self.assertLess(max(len(call.args[0]) for call in loads.call_args_list),4096)
                self.assertEqual(tail.offsets[str(path)],len(data))
                self.assertTrue(tail.finish_context(lambda:False))
                self.assertEqual(tail.compactions,reference.compactions)
                self.assertEqual(vars(tail.context_mix),vars(reference.context_mix))
                if not compressed:
                    with path.open('ab') as stream:
                        stream.write(json.dumps(snapshot(4,1234)).encode())
                    tail.poll()
                    self.assertEqual(tail.offsets[str(path)],len(data))
                    with path.open('ab') as stream:
                        stream.write(b'\n')
                    tail.poll()
                    self.assertEqual(tail.window_usage['used'],1234)

    def test_long_record_cancellation_and_malformed_media(self):
        from io import BytesIO
        from telemetry import _READ_CHUNK, _read_record
        broken=b'{"type":"input_image","image_url":"data:image/png;base64,'+b'A'*_READ_CHUNK+b'\n'
        stream=BytesIO(broken+b'{}\n')
        self.assertEqual(_read_record(stream,lambda:True),(None,0))
        stream.seek(0)
        line,size=_read_record(stream,None)
        self.assertEqual(size,len(broken))
        self.assertTrue(line.endswith(b'\n'))
        with self.assertRaises(ValueError):
            json.loads(line)
        self.assertEqual(_read_record(stream,None),(b'{}\n',3))

    def test_rank_colors_follow_quantity_and_small_categories_survive(self):
        counts = dict(tools=30, rules=40, system=10, messages=20, other=50)
        ctx = dict(used=150, limit=1000, free=850)
        snap = dict(context_window=ctx, context_mix=dict(counts=counts, overflow=False))
        for dark in (True, False):
            rows = context_rows(snap, dark)
            self.assertEqual([r[0] for r in rows], ['other','rules','tools','messages','system','free'])
            self.assertEqual(len({r[2] for r in rows}), 5)
            self.assertEqual(rows[3][2], rows[4][2])
            segments = context_segments(rows, ctx, 'used', 'free')
            self.assertEqual([(r[0], r[3]) for r in segments],
                             [('other',50), ('rules',40), ('tools',30), ('rest',30), ('free',850)])
            self.assertEqual(sum(r[3] for r in segments), ctx['limit'])
            self.assertIn('2 项', segments[3][1])
        first_color = context_rows(snap)[0][2]
        counts.update(other=10, system=50)
        self.assertEqual(context_rows(snap)[0][0], 'system')
        self.assertEqual(context_rows(snap)[0][2], first_color)

    def test_context_bar_fallback_and_tied_ranks(self):
        ctx = dict(used=60, limit=100, free=40)
        mix = dict(counts=dict(tools=30, messages=30), overflow=False)
        rows = context_rows(dict(context_window=ctx, context_mix=mix))
        self.assertEqual([x[0] for x in context_segments(rows, ctx, 'u', 'f')],
                         ['messages', 'tools', 'free'])
        self.assertEqual(context_segments([], ctx, 'u', 'f'),
                         [('used','已使用','u',60), ('free','剩余空间','f',40)])
        self.assertIn('<0.01%', context_tooltip('rules', '规则', 1, 828400))

    def test_overflow_keeps_top_categories_and_raw_estimates(self):
        ctx = dict(used=55722, limit=258400, free=202678)
        counts = dict(exchange=30000, messages=16800, tools=6600, system=4800, skills=1800)
        raw = counts.copy()
        snap = dict(context_window=ctx, context_mix=dict(counts=counts, overflow=True))
        for dark in (True, False):
            rows = context_rows(snap, dark)
            self.assertEqual([r[-1] for r in rows], [27861, 15602, 6129, 4458, 1672, 202678])
            segments = context_segments(rows, ctx, 'used', 'free')
            self.assertEqual([r[0] for r in segments], ['exchange', 'messages', 'tools', 'rest', 'free'])
            self.assertEqual(sum(r[-1] for r in segments[:-1]), ctx['used'])
            self.assertEqual(segments[-1][-1], ctx['free'])
            self.assertEqual(counts, raw)

    def test_each_fragment_is_classified_by_its_recorded_kind(self):
        self.assertIsNotNone(local_encoder())
        tags = ['model.base_instructions', 'host_skills.instructions', 'agents_md.instructions',
                'tools.deferred_namespaces', 'multi_agent.mode_instructions', 'memories.instructions',
                'current_time.reminder']
        row = message('developer', tags, ['hello']*len(tags))
        row['content'].append(dict(type='input_image', image_url='image_not_text'))
        counts = count_item(row)
        self.assertEqual(counts, dict(system=1, skills=1, rules=1, plugins=1, collaboration=1,
                                      memory=1, runtime=1))
        self.assertEqual(count_item(message('user', ['user.text'], ['hello'])), dict(messages=1))
        self.assertFalse(count_item(dict(type='reasoning', encrypted_content='skip')))

    def test_repeated_schema_and_rule_counts_keep_their_own_categories(self):
        from unittest.mock import Mock
        enc = Mock(wraps=local_encoder())
        tools = dict(type='additional_tools', tools=[dict(name='mcp__repeat', description='schema test')])
        rules = message('developer', ['agents_md.test'], ['test rules block'])
        system = message('system', [], ['test rules block'])
        with patch('context_mix.local_encoder', return_value=enc), patch.dict('context_mix._shared_counts', clear=True):
            first = count_item(tools)
            self.assertEqual(count_item(tools), first)
            self.assertEqual(count_item(rules)['rules'], count_item(system)['system'])
            self.assertEqual(enc.encode_ordinary.call_count, 2)
            count_item(message('user', [], ['test rules block']))
            self.assertEqual(enc.encode_ordinary.call_count, 3)

    def test_declarations_and_interaction_are_disjoint(self):
        t = SessionTelemetry('unused', 's1')
        tools = dict(type='additional_tools', tools=[dict(name='functions'), dict(name='mcp__demo')])
        for i in (1, 2):
            t.consume(obj('response_item', tools, i))
        t.consume(obj('response_item', dict(type='custom_tool_call_output', call_id='a',
                                            output=[dict(type='input_text', text='hello')]), 3))
        t.consume(snapshot(4))
        counts = t.context_mix.snapshot['counts']
        expected = count_item(tools)
        self.assertEqual(counts['tools'], expected['tools'])
        self.assertEqual(counts['plugins'], expected['plugins'])
        self.assertEqual(counts['exchange'], 1)
        self.assertEqual(sum(counts.values()), 1000)
        rows = context_rows(dict(context_window=t.window_usage, context_mix=t.context_mix.snapshot))
        self.assertEqual(sum(r[-1] for r in rows), 2000)

    def test_same_item_in_mirrors_and_next_tool_result(self):
        row = message('user', ['user.text'], ['hello'])
        row.update(id='unique')
        next_item = dict(type='function_call_output', output='world', call_id='next')
        seq = [obj('session_meta', dict(id='s1')), obj('response_item', row, 1),
               raw(s=2, a=amount(i=990, o=10)), obj('response_item', next_item, 3), snapshot(4)]
        with tempfile.TemporaryDirectory() as d:
            paths = [Path(d)/name for name in ('a.jsonl','b.jsonl')]
            for path in paths:
                path.write_text(''.join(json.dumps(v)+'\n' for v in seq), encoding='utf-8')
            t = SessionTelemetry(paths, 's1').poll()
            self.assertEqual(t.context_mix.snapshot['counts'], {'messages': 1, 'other': 999})
            with paths[0].open('a', encoding='utf-8') as f:
                for entry in (raw('two', s=5, a=amount(i=990, o=10)), snapshot(6)):
                    f.write(json.dumps(entry)+'\n')
            t.poll()
            self.assertEqual(t.context_mix.snapshot['counts'], {'messages': 1, 'exchange': 1, 'other': 998})

    def test_compaction_and_late_replay(self):
        t = SessionTelemetry('unused', 's1')
        original = obj('response_item', message('user', ['user.text'], ['hello world']), 1)
        t.consume(original)
        t.consume(snapshot(2))
        t.consume(obj('compacted', dict(replacement_history=[
            message('developer', ['model.base_instructions'], ['hello'])]), 3))
        self.assertIsNone(t.context_mix.snapshot)
        t.consume(original)
        t.consume(snapshot(4, 200))
        self.assertEqual(t.context_mix.snapshot['counts'], {'system': 1, 'other': 199})

    def test_missing_encoder_never_changes_total_and_overflow_is_flagged(self):
        t = SessionTelemetry('unused', 's1')
        with patch('context_mix.local_encoder', return_value=None):
            t.consume(obj('response_item', message('user', [], ['test']), 1))
            t.consume(snapshot(2, 100))
        self.assertIsNone(t.context_mix.snapshot)
        self.assertEqual(t.window_usage['used'], 100)
        t.consume(obj('response_item', message('user', [], ['hello '*250]), 3))
        t.consume(snapshot(4, 100))
        self.assertTrue(t.context_mix.snapshot['overflow'])
        self.assertNotIn('other', t.context_mix.snapshot['counts'])
        self.assertEqual(t.window_usage['used'], 100)

    def test_scanner_keeps_source_for_encoder_fallback(self):
        from telemetry import _rollout_api
        # 模拟计数接口不兼容、提纯接口仍可调用的 DLL。
        with patch('ctypes.CDLL'), patch('context_mix._token_function', side_effect=ValueError):
            self.assertIsNone(_rollout_api(Path('incompatible.dll')))

    def test_native_rollout_scanner_matches_python_across_compactions_tools_and_truncation(self):
        import context_mix
        from backports import zstd
        from costs import estimate
        from turn_stats import turn_metrics
        from telemetry import _rollout_api
        from hud_fixtures import state

        if not _rollout_api(context_mix.TOKEN_LIBRARY):
            self.skipTest('native rollout scanner DLL not configured')
        tags = ['model.base_instructions', 'host_skills.s', 'agents_md.a',
                'tools.deferred_namespaces', 'multi_agent.m', 'memories.mem', 'current_time.now']
        events = [
            obj('session_meta', dict(id='s1', model_provider='openai')),
            start(),
            obj('turn_context', dict(
                turn_id='t1', model='gpt-a', effort='high', service_tier='priority',
                user_instructions='冗长规则 '*600,
                collaboration_mode=dict(settings=dict(model='gpt-a', reasoning_effort='high')),
            ), 1),
            obj('response_item', dict(type='additional_tools', tools=[
                dict(name='lookup', description='中文/查询\n工具', parameters=dict(type='object')),
                dict(name='mcp__plugin_tool', description='插件工具'),
            ]), 1),
            obj('response_item', message('developer', tags, ['规则片段 '*20]*len(tags)), 2),
            obj('response_item', message('user', ['user.text'], ['请帮我排查问题']), 2),
            obj('event_msg', dict(type='agent_message_delta', turn_id='t1', delta='流式增量 '*400), 3),
            obj('event_msg', dict(type='item_started', turn_id='t1', started_at_ms=3000,
                                  item=dict(type='CommandExecution', id='it-1', command='dir '*200)), 3),
            obj('response_item', dict(type='function_call', call_id='c1', turn_id='t1', name='shell',
                                      arguments='{"cmd":"echo hello"}',
                                      internal_chat_message_metadata_passthrough=dict(create_time=2.5, turn_id='t1')), 3),
            obj('response_item', dict(type='function_call_output', call_id='c1', turn_id='t1',
                                      output='结果文本 '*500), 4),
            obj('event_msg', dict(type='item_completed', turn_id='t1', started_at_ms=3000, completed_at_ms=4000,
                                  item=dict(type='CommandExecution', id='it-1', aggregated_output='out '*500)), 4),
            obj('response_item', message('assistant', [], ['最终回答 '*300]), 4.5),
            raw(s=5),
            snapshot(6, 1800),
            obj('compacted', dict(replacement_history=[
                dict(type='additional_tools', tools=[dict(name='lookup_v2')]),
                message('developer', ['agents_md.root'], ['压缩后规则 '*40]),
                message('assistant', [], ['压缩摘要']),
            ]), 7),
            obj('response_item', dict(type='custom_tool_call', call_id='c2', turn_id='t1', input='custom in'), 8),
            obj('response_item', dict(type='custom_tool_call_output', call_id='c2', turn_id='t1',
                                      output=[dict(type='output_text', text='custom out')]), 8.5),
            raw('r2', s=9),
            snapshot(10, 2400),
            end(ms=9000, s=10),
        ]
        broken_events = [obj('response_item', message('assistant', [], ['损坏分段 '*200]), 11)]
        with tempfile.TemporaryDirectory() as folder:
            good = Path(folder)/'good.jsonl'
            good.write_text(''.join(json.dumps(e, ensure_ascii=False)+'\n' for e in reversed(events)), encoding='utf-8')
            broken = Path(folder)/'broken.jsonl.zst'
            broken.write_bytes(zstd.compress(b''.join(json.dumps(e).encode()+b'\n' for e in broken_events)) + b'corrupt')

            for defer in (False, True):
                native_tail = SessionTelemetry([broken, good], 's1').poll(defer_context=defer)
                if defer:
                    self.assertTrue(native_tail.mix_pending)
                    self.assertIsNotNone(native_tail._native_mix_store)
                    self.assertTrue(native_tail.finish_context(lambda: False))
                    self.assertIsNone(native_tail._native_mix_store)

                local_encoder.cache_clear()
                with patch('context_mix.TOKEN_LIBRARY', None):
                    py_tail = SessionTelemetry([broken, good], 's1').poll(defer_context=defer)
                    if defer:
                        self.assertTrue(py_tail.finish_context(lambda: False))
                local_encoder.cache_clear()

                self.assertEqual(native_tail.read_warning, py_tail.read_warning)
                self.assertEqual(native_tail.offsets, py_tail.offsets)
                self.assertEqual(native_tail.totals, py_tail.totals)
                self.assertEqual(turn_metrics(native_tail), turn_metrics(py_tail))
                self.assertEqual(native_tail.completed_performance('t1'), py_tail.completed_performance('t1'))
                self.assertEqual(estimate(native_tail, state(), request_turn='t1'),
                                 estimate(py_tail, state(), request_turn='t1'))
                self.assertEqual(vars(native_tail.context_mix), vars(py_tail.context_mix))
