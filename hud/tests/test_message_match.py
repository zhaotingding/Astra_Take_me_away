"""同名、切窗和迟到的本地记录。所有消息均为合成样本。"""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from backports import zstd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from message_match import MessageMatch, VisibleMatch, project_hint
from routing import VISIBLE_MESSAGE, resolve_thread
from runtime import RuntimeEngine


A = '00000001-0000-7000-8000-000000000001'
B = '00000002-0000-7000-8000-000000000002'
TITLE = '同名对话'
SHARED = '请按照我们昨天讨论的思路继续上一次的工作'
ONE = '请列出湖面风速和水深的观测记录'
TWO = '请给出冰水交界面区域的独立复算结果'


def record(kind, **values):
    return (json.dumps(dict(type=kind, payload=values), ensure_ascii=False)+'\n').encode()


def user(text):
    return record('event_msg', type='item_completed',
                  item=dict(type='UserMessage', content=[dict(type='text', text=text)]))


class MessageMatchTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.folder = self.home/'sessions'
        self.folder.mkdir()
        self.files = {k: self.folder/('rollout-'+k+'.jsonl') for k in (A,B)}
        self.sessions = []
        for ident,text in ((A,ONE),(B,TWO)):
            self.files[ident].write_bytes(record('session_meta',id=ident)+user(SHARED)+user(text))
            self.sessions.append(dict(id=ident, name=TITLE, files=[str(self.files[ident])]))
        self.matcher = MessageMatch(self.home)
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.addCleanup(self.pool.shutdown)

    def resolve(self, text, **extra):
        frame = dict(document_title=TITLE, text=text, **extra)
        def match(rows, lines):
            return self.matcher.match(rows,lines,self.pool)
        resolve_thread(frame,self.sessions,{},evidence=match)
        if self.matcher.pending:
            self.matcher.pending.result(timeout=4)
        return resolve_thread(frame,self.sessions,{},evidence=match)

    def test_visible_content_reused_window_does_not_cross_threads(self):
        self.assertEqual(self.resolve(ONE), (A,VISIBLE_MESSAGE))
        self.assertEqual(self.resolve(TWO, mapped_thread=A), (B,VISIBLE_MESSAGE))
        self.assertIsNone(self.resolve(SHARED)[0])
        self.assertIsNone(self.resolve(ONE+'\n'+TWO, mapped_thread=A)[0])
        self.assertIsNone(self.resolve('好的\n继续\n123456789012345')[0])
        self.assertNotIn(ONE,repr(self.matcher.cache))

    def test_only_distinct_lines_outside_titles_and_headers(self):
        self.sessions.append(dict(id='unrelated',name=TWO))
        self.assertIsNone(self.resolve(TWO)[0])
        self.assertEqual(self.resolve(ONE)[0],A)

    def test_user_and_assistant_without_tools(self):
        reply = '上游表面张力采用第二组参数'
        other = '总体积计算请对照三个网格分别积分'
        with self.files[A].open('ab') as f:
            f.write(record('event_msg',type='task_complete',last_agent_message='**'+reply+'**\n'+other))
            f.write(record('response_item',type='function_call_output',output=TWO))
        self.assertIsNone(self.resolve(reply)[0])
        self.assertEqual(self.resolve(reply+'\n'+other)[0],A)
        self.assertEqual(self.resolve(TWO)[0],B)

    def test_partial_utf8_then_append_and_compressed_mirror(self):
        path=self.files[B]
        path.with_suffix('.jsonl.zst').write_bytes(zstd.compress(path.read_bytes()))
        path.unlink()
        self.assertEqual(self.resolve(TWO)[0],B)
        later='今天下游观测点的温度变化如何解释'
        data=user(later)
        with self.files[A].open('ab') as f:
            f.write(data[:-9])
        self.matcher.refresh=0
        self.assertIsNone(self.resolve(later)[0])
        with self.files[A].open('ab') as f:
            f.write(data[-9:])
        self.matcher.refresh=0
        self.assertEqual(self.resolve(later)[0],A)

    def test_missing_wrong_owner_and_bad_data_block_guess(self):
        for bad in (b'',record('session_meta',id=A),b'invalid\n',b'{"type":"session_meta"}\n'):
            self.files[B].write_bytes(bad)
            self.matcher=MessageMatch(self.home)
            self.assertIsNone(self.resolve(ONE)[0])
        self.files[B].unlink()
        self.matcher=MessageMatch(self.home)
        self.assertIsNone(self.resolve(ONE)[0])

    def test_single_title_and_durable_skip_disk(self):
        match=Mock(side_effect=AssertionError('unexpected background work'))
        frame=dict(document_title=TITLE,text=TWO)
        self.assertEqual(resolve_thread(frame,self.sessions[:1],{},evidence=match)[0],A)
        self.assertIsNone(resolve_thread(frame,self.sessions,dict(connected=True,durable_ids=[B]),evidence=match)[0])

    def test_live_route_waits_for_two_frames_and_drops_old_view(self):
        w=RuntimeEngine()
        w._init_runtime_state(home=self.home,data=self.home/'data')
        self.addCleanup(w.log_pool.shutdown)
        w.sessions=self.sessions
        w.bind=Mock()
        frame=dict(hwnd=42,header_keys=['key'],headers=[TITLE],document_title=TITLE,text=ONE)
        w._route_frame(frame)
        w.message_match.pending.result(timeout=4)
        self.assertEqual(w.ambiguous_ids,{A,B})
        w._route_frame(frame)
        w.bind.assert_not_called()
        frame['text']=TWO
        w._route_frame(frame)
        w.bind.assert_not_called()
        w.proposed_at-=1
        w._route_frame(frame)
        w.bind.assert_called_once_with(B)
        self.assertFalse(w.views)
        frame['text']=SHARED
        w._route_frame(frame)
        self.assertTrue(w.loading)
        self.assertIsNone(w.confirmed_thread)
        self.assertEqual(w.ambiguous_ids,{A,B})


C = '00000003-0000-7000-8000-000000000003'


def visible_session(home, ident, messages):
    folder = home / 'sessions' / '2026' / '12' / '30'
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f'rollout-2026-12-30T11-26-43-{ident}.jsonl'
    lines = [
        {'timestamp': '2026-12-30T11:26:43Z', 'type': 'session_meta',
         'payload': {'id': ident}},
    ]
    for role, text in messages:
        lines.append({
            'timestamp': '2026-12-30T11:27:00Z', 'type': 'response_item',
            'payload': {'type': 'message', 'role': role,
                        'content': [{'type': 'input_text' if role == 'user' else 'output_text',
                                     'text': text}]},
        })
    path.write_text('\n'.join(json.dumps(line, ensure_ascii=False) for line in lines) + '\n',
                    encoding='utf-8')
    return str(path)


class ProjectHintTests(unittest.TestCase):
    def test_workspace_path_uses_folder_name(self):
        self.assertEqual(project_hint(dict(document_title='D:\\ZheliHomeDev')), 'zhelihomedev')
        self.assertEqual(project_hint(dict(document_title='C:/Users/me/pet_care')), 'pet_care')
        self.assertEqual(project_hint(dict(document_title='Codex')), '')
        self.assertEqual(project_hint(dict(document_title='ChatGPT')), '')
        self.assertEqual(project_hint(dict(document_title='分析屏摄水印研究与创新方向')),
                         '分析屏摄水印研究与创新方向')


class VisibleMatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.a_lines = '第一阶段的持久化修复目标已经完成，建议下一阶段优先处理角色授权与撤销复核。'
        self.b_lines = '这是另一个会话里完全不同的长段落，用来确保正文不会被错误地归到别的对话。'
        self.files = {
            A: visible_session(self.home, A, [('user', '请按建议继续开展第二阶段修复，并补充真实数据库集成测试。'),
                                      ('assistant', self.a_lines)]),
            B: visible_session(self.home, B, [('assistant', self.b_lines)]),
            C: visible_session(self.home, C, [('assistant', self.a_lines)]),
        }
        self.sessions = [
            dict(id=A, name='未命名会话', project='ZheliHomeDev', files=[self.files[A]]),
            dict(id=B, name='另一个会话', project='ZheliHomeDev', files=[self.files[B]]),
            dict(id=C, name='其他项目', project='Other', files=[self.files[C]]),
        ]

    def tearDown(self):
        self.tmp.cleanup()

    def frame(self, text, title='D:\\ZheliHomeDev'):
        return dict(document_title=title, text=text)

    def test_visible_message_selects_the_only_matching_session_in_project(self):
        matcher = VisibleMatch()
        frame = self.frame(f'五、后续建议\n{self.a_lines}\n15:37')
        self.assertEqual(matcher.match(frame, self.sessions), A)

    def test_other_project_or_unrelated_text_is_not_guessed(self):
        matcher = VisibleMatch()
        self.assertIsNone(matcher.match(self.frame(self.a_lines, title='D:\\Elsewhere'), self.sessions))
        self.assertIsNone(matcher.match(self.frame('只有很短的按钮和状态栏文字'), self.sessions))
        self.assertIsNone(matcher.match(self.frame(self.b_lines, title='D:\\Elsewhere'), self.sessions))

    def test_shared_visible_text_across_sessions_stays_unresolved(self):
        files = dict(self.files)
        files[B] = visible_session(self.home, B, [('assistant', self.a_lines)])
        sessions = [
            dict(id=A, name='会话甲', project='ZheliHomeDev', files=[files[A]]),
            dict(id=B, name='会话乙', project='ZheliHomeDev', files=[files[B]]),
        ]
        self.assertIsNone(VisibleMatch().match(self.frame(self.a_lines), sessions))

    def test_sidebar_titles_headers_and_aliases_are_not_messages(self):
        for source in ('name', 'aliases', 'headers'):
            rows = [dict(r) for r in self.sessions]
            frame = self.frame(self.a_lines)
            if source == 'headers':
                frame[source] = [self.a_lines]
            else:
                rows[1][source] = self.a_lines if source == 'name' else [self.a_lines]
            with self.subTest(source=source):
                self.assertIsNone(VisibleMatch().match(frame, rows))

    def test_multiline_packed_alias_excludes_visible_text_even_on_later_frames(self):
        from routing import PackedTitle
        alias = PackedTitle('标题' * 800 + '\n' + self.a_lines)
        self.sessions[1]['aliases'] = [alias]
        matcher = VisibleMatch()
        self.assertIsNone(matcher.match(self.frame(self.a_lines), self.sessions))
        with patch.object(PackedTitle, '__str__', side_effect=AssertionError('repeated decompression')):
            self.assertIsNone(matcher.match(self.frame(self.a_lines), self.sessions))

    def test_same_folder_name_on_another_drive_does_not_match(self):
        self.sessions[0]['project_path'] = 'E:/ZheliHomeDev'
        self.assertIsNone(VisibleMatch().match(self.frame(self.a_lines), self.sessions))
        self.sessions[0]['project_path'] = 'd:/zheliHomeDev'
        self.assertEqual(VisibleMatch().match(self.frame(self.a_lines), self.sessions), A)

    def test_compressed_project_messages_match_only_under_local_roots(self):
        path = Path(self.files[A])
        path.with_suffix('.jsonl.zst').write_bytes(zstd.compress(path.read_bytes()))
        path.unlink()
        self.assertEqual(VisibleMatch(self.home).match(self.frame(self.a_lines), self.sessions), A)
        self.assertIsNone(VisibleMatch(self.home/'other').match(self.frame(self.a_lines), self.sessions))

    def test_standard_filename_does_not_override_log_identity(self):
        path = Path(self.files[A])
        path.write_bytes(path.read_bytes().replace(A.encode(), B.encode()))
        self.assertIsNone(VisibleMatch().match(self.frame(self.a_lines), self.sessions))
        visible_session(self.home, A, [])
        with path.open('a') as f:
            f.write(json.dumps(dict(type='event_msg',payload=dict(type='user_message',
                               thread_id=B,message=self.a_lines)))+'\n')
        self.assertIsNone(VisibleMatch().match(self.frame(self.a_lines), self.sessions))

    def test_project_larger_than_old_cache_converges_without_rescanning(self):
        import message_match
        rows = self.sessions[:1]
        for i in range(160):
            ident = f'12345678-0000-7000-8000-{i:012d}'
            path = visible_session(self.home, ident, [('user',self.b_lines)])
            rows.append(dict(id=ident, project='ZheliHomeDev', files=[path]))
        matcher = VisibleMatch()
        with ThreadPoolExecutor(max_workers=1) as pool, patch.object(
                message_match, '_scan', wraps=message_match._scan) as scan:
            hits = []
            for _ in range(6):
                hits.append(matcher.match(self.frame(self.a_lines),rows,pool))
                pool.submit(lambda: None).result(timeout=10)
            self.assertGreaterEqual(hits.count(A),2)
            self.assertEqual(scan.call_count,161)

    def test_pending_refresh_does_not_reuse_a_stale_unique_hit(self):
        m = VisibleMatch()
        rows = self.sessions[:2]
        frame = self.frame(self.a_lines)
        self.assertEqual(m.match(frame,rows), A)
        with Path(self.files[B]).open('a') as f:
            f.write(json.dumps(dict(type='event_msg',payload=dict(type='user_message',
                               message=self.a_lines)))+'\n')
        gate = threading.Event()
        with ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(gate.wait, 3)
            try:
                self.assertIsNone(m.match(frame,rows,pool))
            finally:
                gate.set()
            pool.submit(lambda: None).result(timeout=5)
            self.assertIsNone(m.match(frame,rows,pool))

    def test_unrelated_session_file_owner_is_not_used_as_evidence(self):
        copied = self.home / 'sessions' / '2026' / '12' / '30' / f'rollout-2026-12-30T11-26-43-{B}.jsonl'
        sessions = [dict(id=A, name='会话甲', project='ZheliHomeDev', files=[str(copied)])]
        self.assertIsNone(VisibleMatch().match(self.frame(self.a_lines), sessions))

    def test_appended_messages_refresh_without_losing_cached_text(self):
        matcher = VisibleMatch()
        frame = self.frame(self.a_lines)
        self.assertEqual(matcher.match(frame, self.sessions), A)
        new_line = '新增消息已经追加到同一会话日志，应当继续由当前项目唯一识别并完成绑定。'
        path = Path(self.files[A])
        with path.open('a', encoding='utf-8') as stream:
            stream.write(json.dumps({
                'type': 'response_item',
                'payload': {'type': 'message', 'role': 'assistant',
                            'content': [{'type': 'output_text', 'text': new_line}]},
            }, ensure_ascii=False) + '\n')
        self.assertEqual(matcher.match(self.frame(new_line), self.sessions), A)
        self.assertEqual(matcher.match(frame, self.sessions), A)

    def test_pooled_scan_is_collected_on_a_later_frame(self):
        matcher = VisibleMatch()
        frame = self.frame(self.a_lines)
        with ThreadPoolExecutor(max_workers=1) as pool:
            # 首次只提交索引任务；读取完成后的下一帧即可确认。
            result = matcher.match(frame, self.sessions, pool)
            for _ in range(200):
                result = matcher.match(frame, self.sessions, pool)
                if result:
                    break
                time.sleep(0.01)
        self.assertEqual(result, A)


class RuntimeVisibleRouteTests(unittest.TestCase):
    def widget(self):
        w = RuntimeEngine()
        w.follow, w.loading = True, True
        w.error = w.tail = None
        w.load_target = w.thread = None
        w.ipc = dict(connected=False, ids=[])
        w.views, w.current_view = {}, None
        w.route_status = '正在识别当前对话'
        w.reconnecting_thread = None
        w.proposed, w.proposed_at, w.proposed_samples = None, 0, 0
        w.confirmed_thread = None
        w.sessions = []
        w.visible_match = VisibleMatch()
        w.log_pool = None
        w.bind = Mock()
        return w

    def test_visible_project_match_requires_stable_frames_before_binding(self):
        with tempfile.TemporaryDirectory() as folder:
            path = visible_session(Path(folder), A, [('assistant', self_line := '第一阶段的持久化修复目标已经完成，建议下一阶段优先处理角色授权与撤销复核。')])
            w = self.widget()
            w.sessions = [dict(id=A, name='未命名会话', project='ZheliHomeDev', files=[path])]
            frame = dict(hwnd=1, document_title='D:\\ZheliHomeDev', headers=[], header_keys=['header'],
                         text='五、后续建议\n' + self_line)
            w._route_frame(frame)
            w.bind.assert_not_called()
            self.assertFalse(w.views)
            self.assertEqual(w.route_source, 'visible-project')
            self.assertEqual(w.route_status, '当前项目 · 可见消息已校验')
            w.proposed_at -= 1
            w._route_frame(frame)
            w.bind.assert_called_once_with(A)
            self.assertFalse(w.views)

    def test_title_match_still_takes_precedence_over_visible_project_scan(self):
        w = self.widget()
        w.sessions = [dict(id=A, name='目标对话', project='ZheliHomeDev', files=[])]
        frame = dict(hwnd=1, document_title='目标对话', headers=[], header_keys=[], text='任意正文')
        w._route_frame(frame)
        self.assertEqual(w.route_status, '当前文档标题已校验')
        self.assertEqual(w.route_source, 'visible-header')

    def test_visible_project_does_not_override_conflicting_ipc(self):
        w = self.widget()
        w.ipc = dict(connected=True, ids=[B])
        w.visible_match = Mock(waiting=False)
        w.visible_match.match.return_value = A
        frame = dict(hwnd=1, document_title='D:/ZheliHomeDev', text='some visible content')
        w._route_frame(frame)
        w.proposed_at -= 1
        w._route_frame(frame)
        w.bind.assert_not_called()
        self.assertIsNone(w.confirmed_thread)
