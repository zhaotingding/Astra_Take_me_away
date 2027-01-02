"""三组独立取样。一次性进程内计分，不加载桌面界面。"""

import argparse
from lifecycle import KillJob
from local_io import write_json_atomic
import json, os, sys, time, subprocess, re, tempfile
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed
from score import Engine


def options(argv):
    parser = argparse.ArgumentParser(allow_abbrev=False)
    for key in ("input", "codex-cli-path", "model", "effort", "challenges"):
        parser.add_argument("--" + key, dest=key)
    for key, value in [("count", 3), ("parallel", 3), ("repeat", 1)]:
        parser.add_argument("--" + key, type=int, choices=[value])
    parser.add_argument("--timeout", type=int, default=180)
    parser.add_argument("--retries", choices=["0", "1"], default="0")
    args = vars(parser.parse_args(argv))
    if not args["input"] and not all(args[k] for k in ("codex-cli-path", "model", "effort")):
        parser.error("Missing CLI parameters")
    return args


def invoke(o, q):
    try:
        return collect(o, q)
    except subprocess.TimeoutExpired:
        return dict(code=-1, stdout="", stderr="", timedOut=True)
    except OSError:
        return dict(code=-1, stdout="", stderr="failed to start codex", timedOut=False)


def collect(o, q):
    # The main process has already selected the route, mode, CLI version and isolated profile.
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        cmd = [
            o["codex-cli-path"],
            "exec",
            "--strict-config",
            "--ignore-user-config",
            "-c",
            "project_doc_max_bytes=0",
            "--json",
            "--skip-git-repo-check",
            "--sandbox",
            "read-only",
            "--color",
            "never",
            "--cd",
            tmp,
            "--model",
            o["model"],
        ]
        native = os.getenv("ASTRA_NATIVE_OPTIONS") == "1"
        cmd += ["--web-search", "disabled"] if native else ["-c", 'web_search="disabled"']
        cmd += (
            ["--effort", o["effort"]]
            if native
            else ["-c", "model_reasoning_effort=" + json.dumps(o["effort"])]
        )
        cmd += ["--no-subagents", "-c", "features.shell_tool=false", "-c", "features.plugins=false"]
        if os.getenv("ASTRA_SYSTEM_PROXY") == "1":
            cmd += ["--enable", "respect_system_proxy"]
        route = os.getenv("ASTRA_PROVIDER")
        if route:
            p = json.loads(route)
            fields = ",".join(k + "=" + json.dumps(v, ensure_ascii=False) for k, v in p.items())
            cmd += [
                "-c",
                "model_provider=" + json.dumps(p["name"]),
                "-c",
                "model_providers." + p["name"] + "={" + fields + "}",
            ]
        # 三个独立 CLI 各自只处理一个请求。限制子进程的异步工作线程，不改父进程或三路并发。
        # 三条标准流均由管道接管，无需再为每个 CLI 常驻一个控制台。
        proc = subprocess.Popen(
            cmd + ["-"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=tmp,
            env=dict(os.environ, TOKIO_WORKER_THREADS="1"),
            creationflags=subprocess.DETACHED_PROCESS,
        )
        job = KillJob(proc)
        try:
            if not job.handle and proc.poll() is None:
                raise OSError("Cannot manage child process")
            stdout, stderr = proc.communicate(q["prompt"].encode(), timeout=o["timeout"])
        finally:
            job.close()
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=2)
        return dict(
            code=proc.returncode,
            stdout=stdout.decode("utf8", "replace"),
            stderr=stderr.decode("utf8", "replace"),
            timedOut=False,
        )


def parse(engine, future, question, timeout):
    sample = engine.run("parseCli", [future.result(), question, timeout])
    # 先清洗再截断，避免截断后留下部分密钥。
    if "error" in sample:
        error = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", sample["error"])
        key = os.environ.get("ASTRA_PROVIDER_API_KEY")
        if key:
            error = error.replace(key, "[REDACTED]")
        sample["error"] = error[:500]
    return sample


def repeat(o, question):
    time.sleep(1)
    return invoke(o, question)


def run(o, base):
    e = Engine(base)
    if o["input"]:
        e.load()
        return e.run("local", json.loads(Path(o["input"]).read_text("utf8")))
    bank = bool(o["challenges"])
    qs = json.loads(Path(o["challenges"]).read_text("utf8")) if bank else e.run("gen", [3])
    if len(qs) != 3:
        raise ValueError("Expected three questions")
    samples = [None] * 3
    with ThreadPoolExecutor(3) as pool:
        tasks = {pool.submit(invoke, o, q): i for i, q in enumerate(qs)}
        second = {}
        for fut in as_completed(tasks):
            i = tasks[fut]
            q = qs[i]
            s = parse(e, fut, q, o["timeout"])
            samples[i] = s
            if s["state"] != "failed":
                continue
            if bank:
                if (
                    o["retries"] != "1"
                    or s.get("errorCode") == "model_not_found"
                    or re.search(RETRY_STOP, s.get("error", ""), re.I)
                ):
                    continue
                second[pool.submit(repeat, o, q)] = (i, dict(previousAttempts=[{"state": "failed"}]))
            elif s.get("promptRejected") and os.getenv("ASTRA_REPLACE_REJECTED_SAMPLE") == "1":
                qs[i] = e.run("gen", [1, [row["expected_count"] for row in qs], q["languageId"]])[0]
                second[pool.submit(invoke, o, qs[i])] = (i, dict(replacedLanguage=q["languageId"]))
        for fut, (i, details) in second.items():
            s = parse(e, fut, qs[i], o["timeout"])
            samples[i] = dict(s, **details)
    e.load()
    return e.run("live", dict(samples=samples, challenges=qs))


def main(base):
    o = options(sys.argv[2:])
    result = run(o, base)
    # Report contains only the fields needed by the existing adapter, never CLI diagnostics.
    for r in result["rounds"]:
        r["challenges"] = [{"languageId": q.get("languageId")} for q in r.get("challenges", [])]
    write_json_atomic("report.json", result)


RETRY_STOP = r"\b(?:401|403|429)\b|unauthorized|forbidden|log[ -]?in|sign in|quota|[a-z]+[ _]limit|unknown configuration|config\.toml|invalid configuration|failed to load config|toml parse|unexpected argument|unrecognized option|unknown option"
