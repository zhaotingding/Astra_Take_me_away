"""Refresh the independent price and speed caches off the UI thread."""
from copy import deepcopy
from http.client import HTTPException
import json
import math
from pathlib import Path
import re
import threading
import time
from urllib.request import Request, urlopen

from local_io import write_json_atomic
from rate_card import (
    BASELINE, BASELINE_CHECKED, BASELINE_DATE, NUMBER, RATE_URL, SPEED_URL,
    model_key, parse_prices, parse_speeds,
)


DAY = 86400
SOURCES = {'prices': (RATE_URL, parse_prices), 'speeds': (SPEED_URL, parse_speeds)}


def _fetch(url):
    req = Request(url, headers={'User-Agent': 'Mozilla/5.0', 'Accept': 'text/html,text/markdown,*/*'})
    with urlopen(req, timeout=7) as response:
        raw = response.read(2_000_001)
    if len(raw) > 2_000_000:
        raise ValueError('Public rate document too large')
    return raw.decode('utf-8-sig')


def _valid_entry(key, entry):
    if not isinstance(entry, dict) or not isinstance(entry.get('checked'), (float, int)) or not math.isfinite(entry['checked']):
        return False
    def number(s):
        return isinstance(s, str) and re.fullmatch(NUMBER, s) is not None
    data = entry.get('data')
    if not isinstance(data, dict) or not data:
        return False
    if key == 'prices':
        models, fast = data.get('models'), data.get('fast')
        return (isinstance(models, dict) and bool(models) and all(isinstance(v, list) and len(v) == 3 and all(map(number, v)) for v in models.values())
                and isinstance(fast, dict) and all(map(number, fast.values())))
    if key == 'speeds':
        return all(isinstance(tiers, dict) and all(isinstance(rule, list) and len(rule) in (1, 3)
                   and number(rule[0]) and (len(rule) == 1 or (type(rule[1]) is int and number(rule[2])))
                   for rule in tiers.values()) for tiers in data.values())
    return False


class PriceCatalog:
    """Publish immutable snapshots. All HTTP and cache writes run off the HUD thread."""
    def __init__(self, folder, fetch=_fetch):
        self.path = Path(folder) / 'codex-public-prices-v1.json'
        self.fetch = fetch
        data = {}
        try:
            saved = json.loads(self.path.read_text(encoding='utf-8'))
            if isinstance(saved, dict):
                data = {k: v for k, v in saved.items() if k in SOURCES and _valid_entry(k, v)}
        except (OSError, ValueError):
            pass
        for key in SOURCES:
            if key not in data:
                data[key] = dict(checked=BASELINE_CHECKED, baseline=BASELINE_DATE, data=deepcopy(BASELINE[key]))
        self.state = (data, frozenset())
        self.busy = False
        self.active_model = ''
        self.seen_models = set()
        self.pending = set()
        self.last_attempt = {}

    def refresh(self, models, current, now=None):
        now = time.time() if now is None else now
        if models - self.seen_models or (current and current != self.active_model):
            self.pending.update(('prices', 'speeds'))
            self.seen_models.update(models)
        self.active_model = current
        if self.busy:
            return
        data, failed = self.state
        due = []
        unknown = models - data.get('prices', {}).get('data', {}).get('models', {}).keys()
        for key in SOURCES:
            age = now - data.get(key, {}).get('checked', 0)
            forced = key in self.pending or (key not in self.last_attempt and 'baseline' in data[key])
            retry = key in failed
            ttl = 3600 if unknown else DAY
            if (key not in data or forced or retry or age < 0 or age >= ttl) and now - self.last_attempt.get(key, float('-inf')) >= (300 if retry else 15):
                due.append(key)
        if due:
            self.pending.difference_update(due)
            self.busy = True
            self.last_attempt.update(dict.fromkeys(due, now))
            threading.Thread(target=self._update, args=(due, now), daemon=True).start()

    def _update(self, due, now):
        data, failed = self.state
        data, failed = data.copy(), set(failed)
        try:
            for key in due:
                url, parser = SOURCES[key]
                try:
                    entry = dict(checked=now, data=parser(self.fetch(url)))
                    if not _valid_entry(key, entry):
                        raise ValueError('Invalid price data')
                except (OSError, HTTPException, ValueError, LookupError, StopIteration):
                    failed.add(key)
                    continue
                data[key] = entry
                failed.discard(key)
            # Keep bundled entries out of the user's downloaded cache, even on partial refresh.
            downloaded = {k:v for k,v in data.items() if 'baseline' not in v}
            if downloaded and len(failed.intersection(due)) < len(due):
                try:
                    write_json_atomic(self.path, downloaded)
                except OSError:
                    # The validated response is still usable in memory.
                    pass
            self.state = (data, frozenset(failed))
        finally:
            self.busy = False
