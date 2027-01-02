"""Windows x64 离线分词基准。每次用新解释器，输出 JSON，不启动真实 HUD 或 CLI。"""
import ctypes
import gc
import json
from pathlib import Path
import sys
import time


ROOT = Path(__file__).resolve().parents[1]
TEXT = 'Astra 中文分词 👩‍💻 def f(x): return x + 123\r\n'


class Counters(ctypes.Structure):
    # PROCESS_MEMORY_COUNTERS_EX2，旧系统若不支持专用工作集则停止测量。
    _fields_ = [('cb', ctypes.c_uint32), ('faults', ctypes.c_uint32),
                ('working_set_and_pools', ctypes.c_size_t * 8),
                ('private', ctypes.c_size_t), ('private_ws', ctypes.c_size_t),
                ('shared_commit', ctypes.c_size_t)]


def memory(handle):
    counters = Counters()
    if not ctypes.windll.psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), ctypes.sizeof(counters)):
        raise ctypes.WinError()
    if not counters.private_ws:
        raise RuntimeError('需要支持 PROCESS_MEMORY_COUNTERS_EX2 的 Windows')
    return counters.private_ws, counters.private


def replay(folder):
    from backports import zstd
    from hud_fixtures import obj, start, raw, end, amount
    from telemetry import SessionTelemetry

    path = folder/'sample.jsonl'
    with path.open('w', encoding='utf-8', newline='\n') as stream:
        def write(event):
            print(json.dumps(event, ensure_ascii=False), file=stream)

        write(start())
        for i in range(2000):
            item = dict(type='message', role='assistant', id=str(i),
                        content=[dict(type='output_text', text=TEXT*24 + str(i))])
            write(obj('response_item', item, 1+i/1000))
        write(raw(s=4))
        info = dict(total_token_usage=amount(), last_token_usage=amount(), model_context_window=2000)
        write(obj('event_msg', dict(type='token_count', info=info), 5))
        write(end(s=6))
    archive = folder/'archive.jsonl.zst'
    archive.write_bytes(zstd.compress(path.read_bytes()))
    results = []
    timings = {}
    for source in (path, archive):
        start_at = time.perf_counter()
        tail = SessionTelemetry(source, 's1').poll(defer_context=True)
        if not tail.mix_pending or not tail.finish_context(lambda: False) or tail.read_warning:
            raise RuntimeError('日志回放不完整')
        timings[source.suffix[1:]+'_ms'] = (time.perf_counter()-start_at)*1000
        if len(tail.context_mix.seen) != 2000 or tail.totals['total_tokens'] != 120:
            raise RuntimeError('合成消息或用量不匹配')
        results.append(tail.context_mix.snapshot)
    if not results[0] or results[0] != results[1]:
        raise RuntimeError('压缩前后分类不一致')
    return timings, results[0]


def child(scene):
    sys.path[:0] = [str(ROOT/'hud'), str(ROOT/'hud'/'tests')]
    if scene == 'qt':
        from PySide6.QtWidgets import QApplication
        app = QApplication([])
        import hud_qt, update_panel
    from context_mix import local_encoder

    metrics = {}

    def snapshot(name):
        gc.collect()
        ws, commit = memory(ctypes.c_void_p(-1))
        metrics[name+'_MB'] = ws/1e6
        metrics[name+'_commit_MB'] = commit/1e6

    snapshot('before')
    cpu = time.process_time()
    start = time.perf_counter()
    encoder = local_encoder()
    metrics['load_ms'] = (time.perf_counter()-start)*1000
    metrics['load_cpu_ms'] = (time.process_time()-cpu)*1000
    if encoder is None:
        raise RuntimeError('请先准备本地 o200k_base 词表')
    start = time.perf_counter()
    tokens = encoder.encode_ordinary(TEXT)
    metrics['first_ms'] = (time.perf_counter()-start)*1000
    cpu = time.process_time()
    start = time.perf_counter()
    for _ in range(20000):
        encoder.encode_ordinary(TEXT)
    metrics['hot_20k_ms'] = (time.perf_counter()-start)*1000
    metrics['hot_cpu_ms'] = (time.process_time()-cpu)*1000
    snapshot('hot')
    metrics['delta_MB'] = metrics['hot_MB'] - metrics['before_MB']
    result = dict(tokens=tokens)
    if scene == 'qt':
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            timings, result['mix'] = replay(Path(folder))
        metrics.update(timings)
        snapshot('replayed')
    end = time.perf_counter()
    del encoder
    local_encoder.cache_clear()
    snapshot('cleared')
    start = time.perf_counter()
    if local_encoder().encode_ordinary(TEXT) != tokens:
        raise RuntimeError('重取编码器后分词变化')
    metrics['reacquire_ms'] = (time.perf_counter()-start)*1000
    print(json.dumps(dict(metrics=metrics, result=result, end=end)))


def run(scene):
    import subprocess
    command = [sys.executable, '-B', '-s', __file__, '--child', scene]
    with subprocess.Popen(command, stdout=subprocess.PIPE) as process:
        # 由父进程采峰值，避免分词器持有 GIL 期间采样中断。
        handle = ctypes.c_void_p(int(process._handle))
        samples = []
        while process.poll() is None:
            try:
                ws, _ = memory(handle)
            except (OSError, RuntimeError):
                if process.poll() is None:
                    raise
                break
            samples.append((time.perf_counter(), ws))
            time.sleep(.005)
        if process.returncode:
            raise RuntimeError(f'{scene} 子进程失败 {process.returncode}')
        row = json.load(process.stdout)
    # Windows perf_counter 在进程间共用时间基准。排除人为清缓存后的第二次加载。
    end = row.pop('end')
    active = [ws for at, ws in samples if at <= end]
    row['metrics'].update(peak_MB=max(active)/1e6, samples=len(active))
    return row


def main():
    import argparse
    import math
    import statistics

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runs', type=int, default=5)
    args = parser.parse_args()
    if sys.platform != 'win32' or ctypes.sizeof(ctypes.c_void_p) != 8 or args.runs < 1:
        parser.error('需要 Windows x64 和正数轮次')
    report = {}
    for scene in ('encoder', 'qt'):
        rows = [run(scene) for _ in range(args.runs)]
        if any(row['result'] != rows[0]['result'] for row in rows):
            raise RuntimeError('重复运行结果不一致')
        metrics = [row['metrics'] for row in rows]
        summary = {}
        for key in metrics[0]:
            values = sorted(row[key] for row in metrics)
            summary[key] = dict(median=statistics.median(values),
                                p95=values[math.ceil(.95*len(values))-1], maximum=values[-1])
        report[scene] = dict(result=rows[0]['result'], summary=summary, runs=metrics)
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    if sys.argv[1:2] == ['--child']:
        child(sys.argv[2])
    else:
        main()
