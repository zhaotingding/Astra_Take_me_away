"""由本地轮次、工具调用和最后一笔用量记录构建浮窗统计。"""
from collections import deque
from heapq import nlargest
import math
import time


def valid_ms(value):
    return isinstance(value, (float, int)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0


class TurnClock:
    def __init__(self):
        self.ttft = self.first_seen = None
        self.calls = {}
        self.names = {}
        self.spans = set()
        self.model_spans = set()
        self.output_spans = set()
        self.started = {}
        self.observed = False

    def first(self, at):
        if valid_ms(at):
            self.first_seen = min(self.first_seen, at) if self.first_seen is not None else at

    def item(self, payload):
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
                    self.started[key] = (begin, kind, model)
                    self.observed = True
                return
            opened = self.started.pop(key, None)
            if opened and begin is None:
                begin = opened[0]
        if model:
            self.observed = True
            self.first(begin)
            if valid_ms(begin) and valid_ms(end) and end >= begin:
                self.model_spans.add((begin, end))
                if kind == 'AgentMessage':
                    self.output_spans.add((begin, end))
        elif tool and valid_ms(begin) and valid_ms(end) and end >= begin:
            self.observed = True
            self.spans.add((begin, end))

    def call(self, kind, call_id, at, created, name=None):
        if not at or not call_id:
            return
        self.observed = True
        pair = self.calls.setdefault(call_id, [None, None])
        if kind.endswith('_output'):
            pair[1] = at * 1000
        else:
            pair[0] = at * 1000
            if isinstance(name, str) and name.isascii() and name.replace('_','').isalnum():
                self.names[call_id] = name[:40]
            if valid_ms(created) and created <= at:
                self.first(created * 1000)
                if created < at:
                    self.output_spans.add((created * 1000, at * 1000))

    def output_windows(self, row, trace=None):
        """按用量记录划分请求。只配对已结束的生成事件，排除请求前的排队与工具等待。"""
        if row.start is None or not row.output_samples:
            return 0, 0
        spans = sorted(self.model_spans | self.output_spans)
        cursor = 0
        previous = row.start * 1000
        tokens = duration = 0
        total = 0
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
            total += output
            if trace is not None and output and at > row.start:
                rate = tokens * 1000 / duration if duration else None
                trace.add(round((at-row.start)*1000), total, rate, total/(at-row.start), False)
            previous = boundary
        return tokens, duration

    def values(self, row, now, *, elapsed_ms=None):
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
        spans = list(self.spans)
        running = []
        for ident, (a, b) in self.calls.items():
            if a is None or (b is None and row['complete']) or (b is not None and b < a):
                return out
            spans.append((a, finish if b is None else b))
            if b is None and a <= finish:
                running.append((a, self.names.get(ident, '')))
        if row['complete'] and self.started:
            return out
        other = [(a, kind) for a, kind, model in self.started.values() if not model and a <= finish]
        spans.extend((a,finish) for a,_ in other)
        # 同一个工具可能同时发出调用记录和执行事件，优先按调用 ID 统计。
        active = running or other
        generating = [a for a, _, model in self.started.values() if model and a <= finish]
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
            for a,b in self.model_spans:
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


class LiveTrend:
    """每个已加载的对话只保留当前轮，按秒合并，最多五分钟。"""
    def __init__(self):
        self.turn = None
        self.points = deque(maxlen=301)
        self.cache = None

    def add(self, ms, output, model, total, tool):
        second = ms // 1000
        point = (second, output, model, total, tool)
        if self.points and self.points[-1] == point:
            return
        self.cache = None
        while self.points and self.points[-1][0] >= second:
            self.points.pop()
        self.points.append(point)

    def observe(self, row, perf):
        ident = perf.get('turn_id')
        timing = perf.get('timing', {})
        ms = timing.get('elapsed_ms')
        if self.turn != ident:
            self.turn = ident
            self.points.clear()
            self.cache = None
        if row is None or ms is None or not ident:
            return
        if not self.points and perf.get('tokens_per_second') is not None:
            # 在长对话中途打开或重启时，用已有请求还原真实采样点。
            row.clock.output_windows(row, self)
        total = perf.get('tokens_per_second')
        if total is None and not self.points:
            return
        model = perf.get('model_tokens_per_second')
        if model is None:
            model = perf.get('sample_tokens_per_second', total)
        self.add(ms, perf.get('output_tokens', 0), model, total, bool(timing.get('tool_wait')))

    def series(self, seconds, mode):
        if not self.points:
            return []
        if self.cache and self.cache[:2] == (seconds, mode):
            return self.cache[2]
        cutoff = self.points[-1][0] - seconds
        values = []
        previous = None
        for second, output, model, total, tool in self.points:
            if second < cutoff:
                continue
            rate = total if mode == 'total' else model
            held = mode == 'model' and previous == (output, rate) and rate is not None
            values.append(dict(second=second, rate=rate, valid=rate is not None, held=held, tool=tool))
            previous = (output, rate) if rate is not None else None
        self.cache = (seconds, mode, values)
        return values


def model_rate(output, timing):
    ms = timing.get('model_ms')
    return output * 1000 / ms if ms and ms > 0 else None


def turn_metrics(tail):
    row = tail.turns.get(tail.turn)
    timing = row['clock'].values(row, time.time()) if row else {}
    revision = getattr(tail, 'recent_revision', None)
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
