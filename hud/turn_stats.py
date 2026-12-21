"""由本地轮次、工具调用和最后一笔用量记录构建浮窗统计。"""
from heapq import nlargest
import math
import time


def valid_ms(value):
    return isinstance(value, (float, int)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0


class TurnClock:
    def __init__(self):
        self.ttft = self.first_seen = None
        self.calls = {}
        self.spans = set()
        self.observed = False

    def first(self, at):
        if valid_ms(at):
            self.first_seen = min(self.first_seen, at) if self.first_seen is not None else at

    def item(self, payload):
        item = payload.get('item') or {}
        kind = item.get('type')
        begin, end = payload.get('started_at_ms'), payload.get('completed_at_ms')
        if kind in ('Reasoning', 'AgentMessage'):
            self.observed = True
            self.first(begin)
        elif kind in ('CommandExecution', 'FileChange', 'McpToolCall', 'ImageView', 'Extension',
                      'WebSearch', 'CollabAgentToolCall') and valid_ms(begin) and valid_ms(end) and end >= begin:
            self.observed = True
            self.spans.add((begin, end))

    def call(self, kind, call_id, at, created):
        if not at or not call_id:
            return
        self.observed = True
        pair = self.calls.setdefault(call_id, [None, None])
        if kind.endswith('_output'):
            pair[1] = at * 1000
        else:
            pair[0] = at * 1000
            if valid_ms(created) and created <= at:
                self.first(created * 1000)

    def values(self, row, now):
        start = row['start']
        total = row['duration_ms']
        if not row['complete'] and start is not None:
            anchor = row['elapsed_anchor']
            elapsed = anchor[0]+time.monotonic()-anchor[1] if anchor else now-start
            total = max(0, round(elapsed*1000))
        ttft = self.ttft
        if ttft is None and self.first_seen is not None and start is not None:
            offset = round(self.first_seen-start*1000)
            if offset >= 0 and (total is None or offset <= total):
                ttft = offset
        out = dict(elapsed_ms=total, ttft_ms=ttft, approximate=self.ttft is None,
                   tool_ms=None, model_ms=None)
        if start is None or total is None or row['completion_conflict'] or not self.observed:
            return out

        # 工具发出至返回与执行事件可能重叠，按墙钟区间的并集计时。
        start *= 1000
        finish = start + total
        spans = list(self.spans)
        for a, b in self.calls.values():
            if a is None or (b is None and row['complete']) or (b is not None and b < a):
                return out
            spans.append((a, finish if b is None else b))
        cursor = start
        tools = 0
        for a, b in sorted(spans):
            right = min(finish, b)
            tools += max(0, right - max(cursor, a))
            cursor = max(cursor, right)
        out['tool_ms'] = round(tools)
        # 这是非工具耗时，包含联网、调度和等待，无法独立测量后台推理时间。
        out['model_ms'] = total - out['tool_ms']
        return out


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
