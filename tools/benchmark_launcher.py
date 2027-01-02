"""Windows x64。让 desktop.py 和独立 Rust 原型监管同一个模拟 HUD。"""
import argparse
import ctypes as c
import json
import os
from pathlib import Path
import shutil
from statistics import median
import subprocess
import sys
import tempfile
import time

from benchmark_context import memory


ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT/'native/astra-launcher/target/release'
APP_ID = 'Astra_Take_me_away-LauncherLab'
sys.path.insert(0, str(ROOT/'hud'))
from widget_control import WidgetRequests, instance_name

# 原版使用现有 frozen 分支，只替换隔离 ID 与模拟 EXE，不改监督和 IPC 逻辑。
PYTHON_ENTRY = """
import sys
sys.path.insert(0, sys.argv.pop(1))
import release
release.TEST = True
release.APP_ID = sys.argv.pop(1)
import desktop
sys.executable = sys.argv.pop(1)
sys.frozen = True
sys.exit(desktop.main())
"""


def check(ok, message):
    if not ok:
        raise RuntimeError(message)


def cpu_ms(handle):
    times = [c.c_uint64() for _ in range(4)]
    if not c.windll.kernel32.GetProcessTimes(handle, *[c.byref(t) for t in times]):
        raise c.WinError()
    return (times[2].value + times[3].value)/10000


def sample(parent, pid):
    kernel = c.WinDLL('kernel32', use_last_error=True)
    kernel.OpenProcess.restype = c.c_void_p
    child = c.c_void_p(kernel.OpenProcess(0x0410, False, pid))
    if not child:
        raise c.WinError(c.get_last_error())
    try:
        handle = c.c_void_p(int(parent._handle))
        start = cpu_ms(handle)
        rows = []
        for _ in range(20):
            ws, commit = memory(handle)
            hud, hud_commit = memory(child)
            rows.append((ws, commit, ws+hud, commit+hud_commit))
            time.sleep(.025)
        columns = list(zip(*rows))
        return dict(launcher_MB=median(columns[0])/1e6, commit_MB=median(columns[1])/1e6,
                    pair_MB=median(columns[2])/1e6, pair_commit_MB=median(columns[3])/1e6,
                    max_MB=max(columns[0])/1e6, setup_cpu_ms=start, idle_cpu_ms=cpu_ms(handle)-start)
    finally:
        kernel.CloseHandle(child)


class Lab:
    def __init__(self, base):
        self.base = base
        self.root = base/APP_ID
        self.root.mkdir()
        app = base/'测试 目录'
        app.mkdir()
        self.hud = app/'AstraHUD.exe'
        self.launcher = app/'astra-launcher.exe'
        shutil.copyfile(BUILD/'astra-launcher.exe', self.launcher)
        shutil.copyfile(BUILD/'examples/mock_hud.exe', self.hud)
        self.receipt = self.root/'instance.json'
        self.starts = self.root/'starts'
        self.lock = WidgetRequests(self.root/'home')
        self.lock.name = APP_ID+'-launcher'
        check(not self.lock.running(), '已有启动器实验正在运行')
        self.env = dict(os.environ, LOCALAPPDATA=str(base),
                        ASTRA_LAB_WIDGET=instance_name(self.root/'home'))
        self.python = [str(Path(sys.executable).with_name('pythonw.exe')), '-B', '-s', '-c',
                       PYTHON_ENTRY, str(ROOT/'hud'), APP_ID, str(self.hud)]

    def plan(self, steps):
        self.receipt.unlink(missing_ok=True)
        self.starts.write_text('', encoding='ascii')
        (self.root/'plan').write_text(steps, encoding='ascii')

    def launch(self, mode, flag='--startup'):
        command = self.python if mode == 'python' else [str(self.launcher)]
        return subprocess.Popen([*command, flag], env=self.env, cwd=self.base,
                                creationflags=subprocess.CREATE_NO_WINDOW)

    def check_exit(self, process, code, timeout=5):
        check(process.wait(timeout=timeout) == code, f'退出码 {process.returncode}，预期 {code}')

    def starts_log(self):
        return [tuple(map(int, line.split())) for line in self.starts.read_text().splitlines()]

    def run_case(self, mode, steps, code, delays):
        self.plan(steps)
        start = time.perf_counter()
        with self.launch(mode) as process:
            self.check_exit(process, code, sum(delays)+10)
        elapsed = time.perf_counter()-start
        times = [t for _, t in self.starts_log()]
        check(len(times) == len(steps.split()) and not self.lock.running(), f'重启或互斥异常 {steps}')
        gaps = [(b-a)/1000 for a, b in zip(times, times[1:])]
        for gap, delay in zip(gaps, delays, strict=True):
            check(delay-.05 <= gap < delay+1, f'退避异常 {gap}，预期 {delay}')
        return dict(elapsed_s=elapsed, gaps_s=gaps)

    def measure(self, mode, duplicate=False):
        self.plan('wait')
        start = time.perf_counter()
        with self.launch(mode) as process:
            # Windows 上原子改名可先于写入句柄释放。以回执可读为准。
            while True:
                check(process.poll() is None and time.perf_counter()-start < 10, '等待模拟 HUD 超时')
                try:
                    receipt = json.loads(self.receipt.read_text(encoding='utf8'))
                    break
                except (FileNotFoundError, PermissionError):
                    time.sleep(.001)
            ready_ms = (time.perf_counter()-start)*1000
            pid = receipt['pid']
            check(pid != process.pid and Path(receipt['exe']) == self.hud and receipt['version'] == 'lab',
                  '回执必须属于实际后台进程')
            check(self.lock.running(), '启动器没有持有约定的互斥锁')
            if duplicate:
                for other in ('rust', 'python'):
                    with self.launch(other) as second:
                        self.check_exit(second, 0)
                check([p for p, _ in self.starts_log()] == [pid], '重复拉起后台进程')
            metrics = sample(process, pid)
            with self.launch('python', '--shutdown') as stop:
                self.check_exit(stop, 0, 20)
            self.check_exit(process, 0)
        check(not self.lock.running(), '退出后互斥锁未释放')
        check([p for p, _ in self.starts_log()] == [pid], '退出时错误重拉')
        return dict(ready_ms=ready_ms, **metrics)

    def shutdown_during_backoff(self, mode):
        self.plan('1 wait')
        with self.launch(mode) as process:
            deadline = time.monotonic()+5
            while not self.starts.stat().st_size:
                check(process.poll() is None and time.monotonic() < deadline, '首次启动失败')
                time.sleep(.005)
            time.sleep(.15)
            check(self.lock.running() and not self.receipt.exists(), '退避期间应保留启动器锁')
            with self.launch('python', '--shutdown') as stop:
                self.check_exit(stop, 0, 20)
            self.check_exit(process, 0)
        check(len(self.starts_log()) == 2 and not self.lock.running(), '退避期间退出异常')

    def verify(self, stable):
        cases = {}
        for mode in ('python', 'rust'):
            self.measure(mode, duplicate=True)
            self.shutdown_during_backoff(mode)
            self.run_case(mode, '0', 0, [])
            self.run_case(mode, '10', 0, [])
            recovered = self.run_case(mode, '1 2 0', 0, [1, 2])
            exhausted = self.run_case(mode, '1 2 3 37', 37, [1, 2, 4])
            cases[mode] = dict(recover=recovered, exhausted=exhausted)
        if stable:
            cases['rust']['stable'] = self.run_case('rust', '1 2 3 stable 0', 0, [1, 2, 4, 61])
        with self.launch('rust', '--panel') as wrong:
            self.check_exit(wrong, 2)
        self.hud.unlink()
        self.run_case('rust', '', 1, [])
        check((self.root/'startup-error.log').stat().st_size > 0, '缺少启动失败诊断')
        return cases


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runs', type=int, default=7)
    parser.add_argument('--stable', action='store_true', help='附加约 68 秒的真实稳定运行重置测试')
    args = parser.parse_args()
    if not __debug__ or args.runs < 1 or sys.platform != 'win32' or c.sizeof(c.c_void_p) != 8:
        parser.error('需要 Windows x64、正数轮次和未禁用断言的解释器')
    rows = {'python': [], 'rust': []}
    with tempfile.TemporaryDirectory(prefix='astra-launcher-') as folder:
        lab = Lab(Path(folder))
        for i in range(args.runs):
            for mode in (('python', 'rust') if i % 2 == 0 else ('rust', 'python')):
                rows[mode].append(lab.measure(mode))
        cases = lab.verify(args.stable)
    print(json.dumps(dict(runs=rows, verification=cases), indent=2))


if __name__ == '__main__':
    main()
