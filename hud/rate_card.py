"""Pure public rate-card parsers and dated USD baseline. No network or local state."""

from datetime import date, datetime, timedelta, timezone
from html.parser import HTMLParser
import re


RATE_URL = 'https://help.openai.com/en/articles/20001415-chatgpt-rate-card-enterprise-token-based-pricing'
SPEED_URL = 'https://learn.chatgpt.com/docs/pricing.md'
NUMBER = r'(?:0|[1-9]\d{0,7})(?:\.\d{1,12})?'


def model_key(value):
    return re.sub(r'[\s‐‑–]+', '-', value.strip().lower()) if isinstance(value, str) else ''


class _Article(HTMLParser):
    def __init__(self):
        super().__init__()
        self.section = self.tag = None
        self.parts = []
        self.tables = {}
        self.row = []

    def handle_starttag(self, tag, attrs):
        if tag in ('h1', 'h2', 'h3', 'h4', 'th', 'td'):
            self.tag, self.parts = tag, []
        elif tag == 'br' and self.tag:
            self.parts.append(' ')
        elif tag == 'tr':
            self.row = []

    def handle_data(self, data):
        if self.tag:
            self.parts.append(data)

    def handle_endtag(self, tag):
        if tag == self.tag:
            value = ' '.join(''.join(self.parts).split())
            if tag in ('th', 'td'):
                self.row.append(value)
            else:
                self.section = value.casefold()
            self.tag = None
        elif tag == 'tr' and self.section and self.row:
            self.tables.setdefault(self.section, []).append(self.row)


def parse_prices(source):
    article = _Article()
    article.feed(source)
    # 新费率表合并了 Chat 与 Codex，多一列适用产品，仍只接受明确的美元计价列。
    combined = 'standard rates by model' in article.tables
    section = 'standard rates by model' if combined else 'chatgpt work and codex models'
    rows = article.tables.get(section, [])
    header = ['model', 'input', 'cached input', 'output']
    if combined:
        header.insert(1, 'available in')
    if not rows or [cell.casefold() for cell in rows[0]] != header:
        raise ValueError('Unrecognized Codex USD table')
    prose = ' '.join(re.sub('<[^>]+>', ' ', source).lower().split())
    if (
        not re.search(r'per (?:1 million|1m) (?:input|tokens)', prose)
        or 'no long-context multiplier applies' not in prose
    ):
        raise ValueError('Unrecognized Codex pricing units or context rules')
    models = {}
    for row in rows[1:]:
        if combined:
            if len(row) != 5 or not re.search(r'\bCodex\b|ChatGPT Enterprise', row[1]):
                continue
            row = [row[0], *row[2:]]
        if len(row) != 4 or not all(re.fullmatch(r'\$' + NUMBER, cell) for cell in row[1:]):
            continue
        name = re.sub(r'[\s*†‡]+$', '', row[0])
        names = [name]
        if name.startswith('Daybreak ') and '(' in name:
            names = re.findall(r'GPT-[\d.]+ (?:Sol|Cyber)', name)
        elif combined:
            names = name.split(' (')[0].split(' / ')
        for key in map(model_key, names):
            values = [cell[1:] for cell in row[1:]]
            if key in models and models[key] != values:
                raise ValueError('Conflicting Codex prices')
            models[key] = values
    if not models:
        raise ValueError('Empty Codex USD table')
    # Older models have an extra Fast rule in the USD article itself.
    fast = {}
    for row in article.tables.get('additional fees and multipliers', []):
        if len(row) == 2 and 'fast and ultrafast' in row[0].lower():
            family_rate = re.search(
                r'Fast costs (' + NUMBER + r')[×x] the Standard USD token rate .*?and GPT-5\.6\.', row[1]
            )
            if family_rate:
                fast.update({key: family_rate[1] for key in models if key.startswith('gpt-5.6-')})
            for family, value in re.findall(
                r'(GPT-[\d.]+):\s*(' + NUMBER + r')[×x] Standard rate in Fast mode', row[1], re.I
            ):
                fast.update({key: value for key in models if key.startswith(model_key(family) + '-')})
    return dict(models=models, fast=fast)


def _pacific_midnight(value):
    # At midnight on the US transition Sundays the clock still uses the previous offset.
    march = date(value.year, 3, 8)
    november = date(value.year, 11, 1)
    start = march + timedelta(days=(6 - march.weekday()) % 7)
    end = november + timedelta(days=(6 - november.weekday()) % 7)
    offset = -7 if start < value <= end else -8
    return int(
        datetime(value.year, value.month, value.day, tzinfo=timezone(timedelta(hours=offset))).timestamp()
    )


def parse_speeds(source):
    match = re.search(r'^## Speed multipliers\s*$(.*?)(?=^## |\Z)', source, re.M | re.S)
    if not match or 'no separate cache-write charge' not in source.lower():
        raise ValueError('Unrecognized Codex speed or cache-write rules')
    section = match[1]
    promotion = re.search(
        r'cost\s+('
        + NUMBER
        + r')x the Standard rate\s+through\s+\w+ \d+, \d{4}\. Both cost\s+('
        + NUMBER
        + r')x starting (\w+ \d+, \d{4}) \(Pacific time\)',
        section,
    )
    tiers = {}
    current = None
    payg = included = None
    for line in section.splitlines():
        line = line.strip()
        if line in ('Fast', 'Ultrafast'):
            current, payg, included = line.lower(), None, None
        elif current and line.startswith('|'):
            cells = [cell.strip() for cell in line.strip('|').split('|')]
            if cells[0] == 'Model':
                payg = cells.index('Credits / PAYG') if 'Credits / PAYG' in cells else None
                included = cells.index('Included usage') if 'Included usage' in cells else None
                continue
            if payg is None or len(cells) <= payg:
                continue
            cell = cells[payg]
            if re.fullmatch(NUMBER + 'x', cell):
                rule = [cell[:-1]]
            elif promotion and re.fullmatch(NUMBER + r'x\\?\*\s*/\s*' + NUMBER + 'x', cell):
                rates = re.findall('(' + NUMBER + ')x', cell)
                if rates != list(promotion.groups()[:2]):
                    continue
                cutoff = datetime.strptime(promotion[3], '%B %d, %Y').date()
                rule = [rates[0], _pacific_midnight(cutoff), rates[1]]
            else:
                continue
            for name in re.split(r'<br\s*/?>', cells[0], flags=re.I):
                model = tiers.setdefault(model_key(name), {})
                model[current] = rule
                if (
                    included is not None
                    and included < len(cells)
                    and re.fullmatch(NUMBER + 'x', cells[included])
                ):
                    model[current + '_included'] = [cells[included][:-1]]
    if not tiers:
        raise ValueError('Empty speed table')
    return tiers


# Parsed from RATE_URL and SPEED_URL on 2026-12-21. Prices per million tokens.
# Only explicitly listed model IDs qualify. Never infer prices from a family prefix.
BASELINE_DATE = '2026-12-21'
BASELINE_CHECKED = datetime.fromisoformat(BASELINE_DATE).replace(tzinfo=timezone.utc).timestamp()
BASELINE = {
    'prices': {
        'models': {
            'gpt-6.3-astra': ['8.00', '0.40', '40.00'],
            'gpt-6.2-astra': ['8.00', '0.40', '40.00'],
            'gpt-6.3-astra-law': ['8.00', '0.40', '40.00'],
            'gpt-6.2-astra-law': ['8.00', '0.40', '40.00'],
            'gpt-6.2-sol': ['2.00', '0.10', '10.00'],
            'gpt-6.2-sol-work': ['2.00', '0.10', '10.00'],
            'gpt-6.1-sol': ['2.00', '0.10', '10.00'],
            'gpt-6.1-terra': ['1.00', '0.05', '5.00'],
            'gpt-6-astra': ['10.00', '1.00', '50.00'],
            'gpt-6-astra-law': ['10.00', '1.00', '50.00'],
            'gpt-6-sol': ['2.00', '0.20', '10.00'],
            'gpt-6-luna': ['0.10', '0.01', '0.50'],
            'gpt-5.6-sol': ['5.00', '0.50', '30.00'],
            'gpt-5.6-terra': ['2.00', '0.20', '12.00'],
            'gpt-5.6-luna': ['0.20', '0.02', '1.20'],
            'gpt-6-rosalind-research': ['10.00', '1.00', '50.00'],
            'gpt-5.5-rosalind-research': ['5.00', '0.50', '25.00'],
            'gpt-5.5-rosalind-discovery': ['5.00', '0.50', '25.00'],
            'gpt-5.5-cyber': ['12.50', '1.25', '75.00'],
            'gpt-5.6-cyber': ['12.50', '1.25', '75.00'],
            'gpt-6-cyber': ['20.00', '2.00', '100.00'],
            'gpt-5.3-codex': ['1.75', '0.175', '14.00'],
            'gpt-5.2': ['1.75', '0.175', '14.00'],
        },
        'fast': {'gpt-5.6-sol': '2', 'gpt-5.6-terra': '2', 'gpt-5.6-luna': '2', 'gpt-5.6-cyber': '2'},
    },
    'speeds': {
        'gpt-6.3-astra': {'fast': ['2'], 'fast_included': ['2']},
        'gpt-6.2-astra': {
            'fast': ['2'],
            'fast_included': ['2'],
            'ultrafast': ['3', 1803888000, '6'],
            'ultrafast_included': ['6'],
        },
        'gpt-6.2-sol': {
            'fast': ['2'],
            'fast_included': ['2'],
            'ultrafast': ['3', 1803888000, '6'],
            'ultrafast_included': ['6'],
        },
        'gpt-6.1-sol': {
            'fast': ['2'],
            'fast_included': ['2.5'],
            'ultrafast': ['6'],
            'ultrafast_included': ['8'],
        },
        'gpt-6.1-terra': {'fast': ['2'], 'fast_included': ['2.5']},
        'gpt-6-astra': {
            'fast': ['2'],
            'fast_included': ['2.5'],
            'ultrafast': ['6'],
            'ultrafast_included': ['8'],
        },
        'gpt-6-sol': {'fast': ['2'], 'fast_included': ['2.5']},
        'gpt-6-luna': {'fast': ['2'], 'fast_included': ['2.5']},
    },
}
