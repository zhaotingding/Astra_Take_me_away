"""由本地轮次、工具调用和最后一笔用量记录构建浮窗统计。"""
from heapq import nlargest
import marshal
import math
import time
from backports import zstd


def valid_ms(value):
    return isinstance(value, (float, int)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0


class TurnClock:
    __slots__ = ('ttft', 'first_seen', 'calls', 'names', 'spans', 'model_spans',
                 'output_spans', 'started', 'observed', '_packed')

    def __init__(self):
        self.ttft = self.first_seen = None
        # 普通用量记录没有分段或工具事件。只在收到对应事件时分配容器。
        self.calls = self.names = self.started = None
        self.spans = self.model_spans = self.output_spans = None
        self.observed = False
        self._packed = None

    def compact(self):
        """在轮次结束或历史测速缓存后合并计时明细，迟到的事件仍能续写。"""
        if self._packed is not None:
            return
        if sum(len(c) for c in (self.calls, self.names, self.started,
                                self.spans, self.model_spans, self.output_spans) if c) < 4:
            return
        # ID、工具名和时间戳前缀在长轮次中反复出现。短轮次继续使用原容器。
        raw = marshal.dumps((self.calls, self.names, self.started,
                             self.spans, self.model_spans, self.output_spans), 2)
        self._packed = zstd.compress(raw, -3)
        self.calls = self.names = self.started = None
        self.spans = self.model_spans = self.output_spans = None

    def _restore(self):
        if self._packed is not None:
            # 只读本实例从内部容器生成的字节，不解析文件中的序列化数据。
            (self.calls, self.names, self.started,
             self.spans, self.model_spans, self.output_spans) = marshal.loads(zstd.decompress(self._packed))
            self._packed = None

    def first(self, at):
        if valid_ms(at):
            self.first_seen = min(self.first_seen, at) if self.first_seen is not None else at

    def item(self, payload):
        self._restore()
        item = payload.get('item') or {}
        kind = item.get('type')
        begin, end = payload.get('started_at_ms'), payload.get('completed_at_ms')
        key = item.get('id') or payload.get('item_id')
        model = kind in ('Reasoning', 'AgentMessage')
        tool = kind in ('CommandExecution', 'FileChange', 'McpToolCall', 'ImageView', 'Extension',
                        'WebSearch', 'CollabAgentToolCall')
        if key and (model or tool):
            if payload.get('type') == 'item_started':
                if valid_ms(begin):
                    if self.started is None:
                        self.started = {}
                    self.started[key] = (begin, kind, model)
                    self.observed = True
                return
            opened = self.started.pop(key, None) if self.started else None
            if opened and begin is None:
                begin = opened[0]
        if model:
            self.observed = True
            self.first(begin)
            if valid_ms(begin) and valid_ms(end) and end >= begin:
                span = (begin, end)
                if self.model_spans is None:
                    self.model_spans = set()
                self.model_spans.add(span)
                if kind == 'AgentMessage':
                    self._add_output(span)
        elif tool and valid_ms(begin) and valid_ms(end) and end >= begin:
            self.observed = True
            if self.spans is None:
                self.spans = set()
            self.spans.add((begin, end))

    def _add_output(self, span):
        if self.output_spans is None:
            self.output_spans = set()
        self.output_spans.add(span)

    def call(self, kind, call_id, at, created, name=None):
        if not at or not call_id:
            return
        self._restore()
        self.observed = True
        if self.calls is None:
            self.calls = {}
        pair = self.calls.setdefault(call_id, [None, None])
        if kind.endswith('_output'):
            pair[1] = at * 1000
        else:
            pair[0] = at * 1000
            if isinstance(name, str) and name.isascii() and name.replace('_','').isalnum():
                if self.names is None:
                    self.names = {}
                self.names[call_id] = name[:40]
            if valid_ms(created) and created <= at:
                self.first(created * 1000)
                if created < at:
                    self._add_output((created * 1000, at * 1000))

    def output_windows(self, row):
        """按用量记录划分请求。只配对已结束的生成事件，排除请求前的排队与工具等待。"""
        self._restore()
        if row.start is None or not row.output_samples or not self.output_spans:
            return 0, 0
        spans = self.output_spans
        if self.model_spans:
            spans = self.model_spans | spans
        spans = sorted(spans)
        cursor = 0
        previous = row.start * 1000
        tokens = duration = 0
        for at, output in sorted(row.output_samples):
            boundary = at * 1000
            left = right = None
            has_output = False
            while cursor < len(spans) and spans[cursor][0] < boundary:
                begin, end = spans[cursor]
                cursor += 1
                if previous <= begin < end <= boundary:
                    left = begin if left is None else left
                    right = end if right is None else max(right, end)
                    has_output |= (begin, end) in self.output_spans
            # 中断时可能只留下 1 ms 的推理标记。缺少回答或工具参数区间时只计入整轮吞吐。
            if output and has_output and round(right-left) > 1:
                tokens += output
                duration += round(right-left)
            previous = boundary
        return tokens, duration

    def output_increment(self, row, output):
        """首批落盘前的输出与等待无法分开，按相同的两次用量边界求增量。"""
        samples = [(at, n) for at, n in row.output_samples if n]
        if not samples or sum(n for _, n in samples) != output:
            return None
        first, last = min(samples)[0], max(samples)[0]
        if last - first < 2:
            return 0, 0
        # 同时上报的记录属于同一批，跨越边界的工具只扣区间内的等待。
        tokens = sum(n for at, n in samples if at > first)
        def non_tool_at(at):
            ms = round((at - row.start) * 1000)
            return self.values(row, at, elapsed_ms=ms)['model_ms']
        return tokens, non_tool_at(last) - non_tool_at(first)

    def values(self, row, now, *, elapsed_ms=None):
        self._restore()
        start = row['start']
        total = row['duration_ms']
        if elapsed_ms is not None:
            total = elapsed_ms
        elif not row['complete'] and start is not None:
            anchor = row['elapsed_anchor']
            elapsed = anchor[0]+time.monotonic()-anchor[1] if anchor else now-start
            total = max(0, round(elapsed*1000))
        ttft = self.ttft
        if ttft is None and self.first_seen is not None and start is not None:
            offset = round(self.first_seen-start*1000)
            if offset >= 0 and (total is None or offset <= total):
                ttft = offset
        out = dict(elapsed_ms=total, ttft_ms=ttft, approximate=self.ttft is None,
                   tool_ms=None, model_ms=None, tool_count=0, tool_wait=False)
        if start is None or total is None or row['completion_conflict'] or not self.observed:
            return out

        # 工具发出至返回与执行事件可能重叠，按墙钟区间的并集计时。
        start *= 1000
        finish = start + total
        spans = list(self.spans or ())
        running = []
        calls = self.calls.items() if self.calls else ()
        for ident, (a, b) in calls:
            if a is None or (b is None and row['complete']) or (b is not None and b < a):
                return out
            spans.append((a, finish if b is None else b))
            if b is None and a <= finish:
                running.append((a, self.names.get(ident, '') if self.names else ''))
        if row['complete'] and self.started:
            return out
        started = self.started.values() if self.started else ()
        other = [(a, kind) for a, kind, model in started if not model and a <= finish]
        spans.extend((a,finish) for a,_ in other)
        # 同一个工具可能同时发出调用记录和执行事件，优先按调用 ID 统计。
        active = running or other
        generating = [a for a, _, model in started if model and a <= finish]
        if active:
            out.update(tool_count=len(active), tool_wait=not generating,
                       tool_elapsed_ms=round(finish-min(a for a,_ in active)),
                       tool_names=list(dict.fromkeys(n for _,n in active if n))[:3])
        # 同时扫描工具与模型事件端点。只扣有工具在执行且没有模型生成的区间。
        edges = []
        def add(a, b, is_model):
            a, b = max(start,a), min(finish,b)
            if a < b:
                edges.extend(((a,is_model,1),(b,is_model,-1)))
        for a,b in spans:
            add(a,b,False)
        if edges:
            for a,b in self.model_spans or ():
                add(a,b,True)
            for a in generating:
                add(a,finish,True)
        cursor = start
        counts = [0, 0]
        tools = 0
        for tick, model, delta in sorted(edges):
            if counts[0] and not counts[1]:
                tools += tick - cursor
            counts[model] += delta
            cursor = tick
        out['tool_ms'] = round(tools)
        # 这是非工具耗时，包含联网、调度和等待，无法独立测量后台推理时间。
        out['model_ms'] = total - out['tool_ms']
        return out


def usable_generation_window(tokens, duration, output, timing):
    """判断可观测区间能否代表本轮，不按 tok/s 数值限速。"""
    # 并行工具可能与下一次参数生成重叠。独立分段的上界是墙钟时间，
    # 不能用扣过工具等待的时间作上界，否则反而会把可靠的长区间缩短。
    elapsed = timing.get('model_ms')
    if not elapsed or not 0 < duration <= timing['elapsed_ms'] or not 0 < tokens <= output:
        return False
    # 分批落盘会把大量输出压进瞬时事件。至少一半输出可配对，且时间
    # 覆盖非工具耗时的四分之一，才采用分段测速。
    if tokens * 2 < output:
        return False
    # 只有积累了至少两秒生成记录才允许扣除首包等待。不能用同一批
    # 毫秒级事件推算的首包起点把剩余时间也压到毫秒级。
    first = timing.get('ttft_ms')
    if duration >= 2000 and first is not None and 0 < first <= elapsed - duration:
        elapsed -= first
    return duration * 4 >= elapsed


def model_rate(output, timing):
    ms = timing.get('model_ms')
    return output * 1000 / ms if ms and ms > 0 else None


def turn_metrics(tail):
    row = tail.turns.get(tail.turn)
    revision = getattr(tail, 'recent_revision', None)
    # 完成后的计时不再随墙钟变化。迟到事件由 _touch 更新历史版本。
    complete = row is not None and row['complete'] and revision is not None
    if complete:
        key = (tail.turn, revision)
        previous = tail.finished_timing
        if previous and previous[0] == key:
            return dict(previous[1])
    timing = row['clock'].values(row, time.time()) if row else {}
    cached = getattr(tail, 'duration_cache', None)
    if revision is None or not cached or cached[0] != revision:
        recent = nlargest(10, (r for r in tail.turns.values() if r['complete']),
                          key=lambda r: (r['end'] or r['start'] or 0, r['start'] or 0))
        durations = [r['duration_ms'] for r in recent
                     if not r['failed'] and not r['completion_conflict'] and r['duration_ms']]
        cached = (revision, round(sum(durations)/len(durations)) if durations else None, len(durations))
        if revision is not None:
            tail.duration_cache = cached
    timing['average_ms'], timing['average_count'] = cached[1:]
    if complete:
        row['clock'].compact()
        tail.finished_timing = key, dict(timing)
    return timing


def context_snapshot(info):
    # 最近一次活跃上下文与整段对话所有请求的累计量是不同量。
    last = info.get('last_token_usage') or {}
    used, limit = last.get('total_tokens'), info.get('model_context_window')
    if not all(type(n) is int and n >= 0 for n in (used, limit)) or not limit:
        return None
    data = dict(used=used, limit=limit, percent=100*used/limit, free=max(0, limit-used))
    inp, cached, output = (last.get(k) for k in ('input_tokens', 'cached_input_tokens', 'output_tokens'))
    if all(type(n) is int and n >= 0 for n in (inp, cached, output)) and cached <= inp and inp+output == used:
        data.update(cached=cached, fresh=inp-cached, output=output)
    return data
