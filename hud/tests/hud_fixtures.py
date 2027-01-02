"""合成日志和计费示例。供各组直接引用，不导入任何测试套件。"""
from datetime import datetime, timedelta, timezone

from pricing import parse_prices, parse_speeds


BASE_TIME = datetime(2026, 10, 24, tzinfo=timezone.utc)


def record_painters(observer):
    """记录窗口和动画图层的绘图调用，super() 继续执行各自的实际绘制。"""
    from unittest.mock import patch
    import hud_qt

    class WindowRecorder(observer, hud_qt.QPainter):
        pass

    class SceneRecorder(observer, hud_qt.ScenePainter):
        pass

    return patch.multiple(hud_qt, QPainter=WindowRecorder, ScenePainter=SceneRecorder)


def expose_test_host(hwnd):
    """Place the no-activation test host above ordinary apps before testing hit routing."""
    import ctypes
    from ctypes import wintypes
    from native_window import windows_dll

    user = windows_dll('user32')
    user.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                  ctypes.c_int, ctypes.c_int, wintypes.UINT]
    # 不激活的临时宿主可能在其他窗口背后。先置顶再立即恢复普通层级，不碰真实应用。
    for order in (-1, -2):
        if not user.SetWindowPos(hwnd, wintypes.HWND(order), 0, 0, 0, 0, 0x13):
            raise ctypes.WinError(ctypes.get_last_error())


def obj(typ, p, second=0):
    timestamp = (BASE_TIME + timedelta(seconds=second)).isoformat().replace('+00:00', 'Z')
    return dict(type=typ, payload=p, timestamp=timestamp)


def amount(i=100, o=20, c=50, r=5):
    return dict(input_tokens=i, output_tokens=o, cached_input_tokens=c, reasoning_output_tokens=r, total_tokens=i+o)


def start(turn='t1', s=0):
    return obj('event_msg', dict(type='task_started', turn_id=turn), s)


def raw(rid='r1', turn='t1', thread='s1', s=1, a=None, **fields):
    return obj('token_usage_record', dict(thread_id=thread, turn_id=turn, response_id=rid,
                                          usage=amount() if a is None else a, **fields), s)


def snap(a=None, s=2):
    info = dict(total_token_usage=amount() if a is None else a, last_token_usage=amount())
    return obj('event_msg', dict(type='token_count', info=info), s)


def end(turn='t1', ms=10000, s=10, error=None):
    return obj('event_msg', dict(type='task_complete', turn_id=turn, duration_ms=ms, error=error), s)


def price_table(model, rates):
    header = '<tr><th>Model</th><th>Input</th><th>Cached input</th><th>Output</th></tr>'
    return '<table>' + header + '<tr>' + ''.join(f'<td>{v}</td>' for v in [model, *rates]) + '</tr></table>'


def card(extra=''):
    return ('Per 1 million input tokens. No long-context multiplier applies. '
            '<h2>Chat models</h2>' + price_table('GPT A', ['$90', '$10', '$200']) +
            '<h2>ChatGPT Work and Codex models</h2>' +
            price_table('GPT A', ['$8', '$0.40', '$40']).replace('</table>', extra + '</table>') +
            '<h2>Deep research</h2>' + price_table('GPT A', ['$20', '$10', '$200']))


SPEEDS = r"""## Speed multipliers
Fast
| Model | Included usage | Credits / PAYG |
| GPT A<br />GPT B | 2.5x | 2x |
Ultrafast
| Model | Included usage | Credits / PAYG |
| GPT A | 6x | 3x\* / 6x |
Eligible overages cost 3x the Standard rate through February 28, 2027. Both cost 6x starting March 1, 2027 (Pacific time).
## Token rates
There is no separate cache-write charge.
"""
ROW_B = '<tr><td>GPT B</td><td>$2</td><td>$0.1</td><td>$10</td></tr>'


def state():
    return ({'prices': {'data': parse_prices(card(ROW_B))}, 'speeds': {'data': parse_speeds(SPEEDS)},
             'fx': {'data': {'usd':'1.25', 'cny':'8.75', 'date':'2026-11-27'}}}, frozenset())


def usage(inp=1_000_000, cache=500_000, out=100_000):
    return dict(input_tokens=inp, cached_input_tokens=cache, output_tokens=out,
                reasoning_output_tokens=out//2, cache_write_input_tokens=inp-cache)
