"""Reversible desktop colors and an independent, user-triggered Codex restart."""
from copy import deepcopy
from concurrent.futures import Future
import ctypes
from ctypes import wintypes as W
import json
import os
import re
import threading
import time
import tomllib
import uuid

from PySide6.QtCore import QIODevice, QSaveFile, QTimer

from global_view import PALETTES, SEMANTIC_COLORS, surface_matches
from local_io import write_json_atomic
from native_window import windows_dll


APP_ID = 'OpenAI.Codex_2p2nqsd0c76g0!App'
LAUNCH_TARGET = 'shell:AppsFolder\\' + APP_ID
BACKUP = 'codex-theme-backup.json'
MODE = 'appearanceTheme'
LEGACY_FIELDS = ('surface', 'ink', 'accent', 'accentSource', 'opaqueWindows')
FIELDS = (*LEGACY_FIELDS, 'contrast')
SUBTABLES = ('fonts', 'semanticColors')
SEMANTIC_FIELDS = ('diffAdded', 'diffRemoved', 'skill')
HEX_COLOR = re.compile(r'^#[0-9a-fA-F]{6}$')
TABLES = ('appearanceDarkChromeTheme', 'appearanceLightChromeTheme')
FIELD_NAMES = {MODE:'明暗模式', 'surface':'背景', 'ink':'文字', 'accent':'强调色',
               'accentSource':'强调色来源', 'opaqueWindows':'窗口透明效果', 'contrast':'主题对比度',
               'fonts':'字体配置', 'semanticColors':'语义配色',
               'diffAdded':'语义配色', 'diffRemoved':'语义配色', 'skill':'语义配色'}


def _check_fields(values):
    if not isinstance(values, dict) or MODE not in values:
        raise ValueError
    for key, value in values.items():
        if key == MODE:
            if value is not None and not isinstance(value, str):
                raise ValueError
        elif key in TABLES and isinstance(value, dict):
            scalar_keys = set(value) - set(SUBTABLES)
            if scalar_keys not in (set(LEGACY_FIELDS), set(FIELDS)):
                raise ValueError
            for name, color in value.items():
                if name == 'fonts':
                    if color is not None and color != {}:
                        raise ValueError
                elif name == 'semanticColors':
                    if (not isinstance(color, dict) or not color
                            or not set(color).issubset(SEMANTIC_FIELDS)):
                        raise ValueError
                    for sub_val in color.values():
                        if sub_val is not None and not (isinstance(sub_val, str) and HEX_COLOR.fullmatch(sub_val)):
                            raise ValueError
                elif color is None:
                    continue
                elif name == 'contrast':
                    if type(color) is not int or not 0 <= color <= 100:
                        raise ValueError
                elif not isinstance(color, bool if name == 'opaqueWindows' else str):
                    raise ValueError
        else:
            raise ValueError


def _replace_table(lines, name, values, newline, *, create_empty=False, remove_empty=False):
    # Require plain TOML tables and simple scalars. Preserve inline comments and other settings.
    header = re.compile(r'\s*\[' + re.escape(name) + r'\]\s*(?:#.*)?$')
    header_idx = next((i for i, line in enumerate(lines) if header.fullmatch(line.rstrip())), None)
    if header_idx is None:
        if not create_empty and all(value is None for value in values.values()):
            return False
        if lines and not lines[-1].endswith('\n'):
            lines[-1] += newline
        lines.append(f'[{name}]' + newline)
        header_idx = len(lines) - 1
    start = header_idx + 1
    end = next((i for i in range(start, len(lines)) if lines[i].lstrip().startswith('[')), len(lines))
    for key, value in values.items():
        pattern = re.compile(r'([ \t]*' + key + r"""[ \t]*=[ \t]*)(?:"(?:[^"\\]|\\.)*"|'[^']*'|true|false|[0-9]+)([ \t]*(?:#[^\r\n]*)?\r?\n?)""")
        for i in range(start, end):
            match = pattern.fullmatch(lines[i])
            if match:
                lines[i] = '' if value is None else match[1] + json.dumps(value) + match[2]
                break
        else:
            if value is not None:
                if not lines[start-1].endswith('\n'):
                    lines[start-1] += newline
                lines.insert(start, key + ' = ' + json.dumps(value) + newline)
                end += 1
    if remove_empty and all(not lines[i].strip() for i in range(start, end)):
        lines[header_idx:end] = []
        return True
    return False


def _remove_inline_empty_table(lines, table, key):
    # Codex 重写 config.toml 时可能把空子表改写为内联 `fonts = {}`。
    header = re.compile(r'\s*\[' + re.escape(table) + r'\]\s*(?:#.*)?$')
    start = next((i + 1 for i, line in enumerate(lines) if header.fullmatch(line.rstrip())), None)
    if start is None:
        return False
    end = next((i for i in range(start, len(lines)) if lines[i].lstrip().startswith('[')), len(lines))
    pattern = re.compile(r'[ \t]*' + re.escape(key) + r'[ \t]*=[ \t]*\{[ \t]*\}[ \t]*(?:#[^\r\n]*)?\r?\n?')
    for i in range(start, end):
        if pattern.fullmatch(lines[i]):
            lines[i] = ''
            return True
    return False


def _render(raw, document, changes):
    _check_fields(changes)
    expected = deepcopy(document)
    text = raw.decode('utf-8-sig')
    newline = '\r\n' if '\r\n' in text else '\n'
    lines = text.splitlines(keepends=True)
    desktop = expected.setdefault('desktop', {})
    if not isinstance(desktop, dict):
        raise ValueError
    orig_desktop = document.get('desktop', {}) if isinstance(document.get('desktop'), dict) else {}
    for key, value in changes.items():
        if key == MODE:
            if value is None:
                desktop.pop(key, None)
            else:
                desktop[key] = value
            _replace_table(lines, 'desktop', {key: value}, newline)
            continue
        table = 'desktop.' + key
        target = desktop.setdefault(key, {})
        if not isinstance(target, dict):
            raise ValueError
        orig_table = orig_desktop.get(key, {}) if isinstance(orig_desktop.get(key), dict) else {}
        scalars = {k: v for k, v in value.items() if k not in SUBTABLES}
        for field, new in scalars.items():
            if new is None:
                target.pop(field, None)
            else:
                target[field] = new
        _replace_table(lines, table, scalars, newline)
        # 同步 Codex 校验必需的 fonts 与 semanticColors 子表，恢复时只清理 Astra 新增的空子表。
        if 'fonts' in value:
            fonts = value['fonts']
            if fonts is None:
                removed = (_replace_table(lines, table + '.fonts', {}, newline, remove_empty=True)
                           or _remove_inline_empty_table(lines, table, 'fonts'))
                if removed or target.get('fonts') is None:
                    target.pop('fonts', None)
            else:
                existing = target.setdefault('fonts', {})
                if not isinstance(existing, dict):
                    raise ValueError
                if 'fonts' not in orig_table:
                    _replace_table(lines, table + '.fonts', {}, newline, create_empty=True)
        if 'semanticColors' in value:
            semantic = value['semanticColors']
            sub_target = target.setdefault('semanticColors', {})
            if not isinstance(sub_target, dict):
                raise ValueError
            for field, new in semantic.items():
                if new is None:
                    sub_target.pop(field, None)
                else:
                    sub_target[field] = new
            removed = _replace_table(lines, table + '.semanticColors', semantic, newline,
                                     remove_empty=not sub_target)
            if not sub_target and (removed or 'semanticColors' not in orig_table):
                target.pop('semanticColors', None)
    result = ''.join(lines)
    if tomllib.loads(result) != expected:
        raise ValueError('Ambiguous desktop settings')
    return result.encode('utf-8-sig' if raw.startswith(b'\xef\xbb\xbf') else 'utf-8')


class PaletteChange:
    """Keep the original mode and each affected palette across repeated switches."""

    def __init__(self, home, data, scene, *, automatic=False):
        self.path = home / 'config.toml'
        self.backup = data / BACKUP
        self.scene = scene  # None restores the previous appearance.
        if (self.path.is_symlink() or self.backup.is_symlink() or not self.path.is_file()
                or not os.access(self.path, os.W_OK)):
            raise ValueError
        self.original = self.backup.read_bytes() if self.backup.exists() else None
        self.saved = json.loads(self.original) if self.original is not None else {}
        self.automatic = automatic
        self.last = {}
        if self.original is not None:
            if not isinstance(self.saved, dict):
                raise ValueError
            if '_astra' in self.saved:
                session = self.saved.pop('_astra')
                if not isinstance(session, dict) or session.get('path') != str(self.path.resolve()):
                    raise ValueError
                self.last = session.get('applied')
                _check_fields(self.last)
                self.automatic = True
            _check_fields(self.saved)
        if scene is None and not self.saved:
            raise ValueError
        if self.automatic and self.saved and not self.last:
            # 旧版备份没有写后快照。只恢复仍等于旧预设的字段。
            desktop = tomllib.loads(self.path.read_text('utf-8-sig')).get('desktop', {})
            if not isinstance(desktop, dict):
                raise ValueError
            for table, name in zip(TABLES, ('cosmos','ocean')):
                if table not in self.saved:
                    continue
                colors = PALETTES[name].copy()
                mode = colors.pop('variant')
                colors.update(accentSource='custom', opaqueWindows=True)
                if name == 'ocean':
                    colors.update(surface='#D5F7FC', ink='#0D2A3F', accent='#065C8C')
                if 'fonts' in self.saved[table]:
                    colors['fonts'] = {}
                if 'semanticColors' in self.saved[table]:
                    colors['semanticColors'] = {k: SEMANTIC_COLORS[name][k] for k in self.saved[table]['semanticColors']}
                self.last[table] = colors
                if desktop.get(MODE) == mode:
                    self.last[MODE] = mode
            self.last.setdefault(MODE, self.saved[MODE])
        self._prepare(self.path.read_bytes())

    def _retain_edits(self, desktop):
        # 只接管上次由 Astra 写入的字段。用户后来修改的值成为新的恢复值。
        if not self.last:
            return
        if desktop.get(MODE) != self.last[MODE]:
            self.saved[MODE] = desktop.get(MODE)
        for name in TABLES:
            current = desktop.get(name, {})
            if not isinstance(current, dict):
                raise ValueError
            saved_table = self.saved.get(name, {})
            for field, value in self.last.get(name, {}).items():
                if field == 'fonts':
                    # 用户后来配置了字体时释放接管，避免恢复时删掉用户字体。
                    if current.get('fonts') not in (None, {}) and 'fonts' in saved_table:
                        saved_table.pop('fonts', None)
                    continue
                if field == 'semanticColors':
                    current_sem = current.get('semanticColors', {})
                    if not isinstance(current_sem, dict):
                        raise ValueError
                    saved_sem = saved_table.get('semanticColors')
                    if not isinstance(saved_sem, dict):
                        continue
                    for sub_key, sub_val in value.items():
                        if sub_key not in saved_sem:
                            continue
                        actual = current_sem.get(sub_key)
                        same = (isinstance(actual, str) and isinstance(sub_val, str)
                                and actual.lower() == sub_val.lower())
                        if not same:
                            if actual is None:
                                saved_sem[sub_key] = None
                            elif isinstance(actual, str) and HEX_COLOR.fullmatch(actual):
                                saved_sem.pop(sub_key, None)
                            else:
                                raise ValueError
                    if not saved_sem:
                        saved_table.pop('semanticColors', None)
                    continue
                actual = current.get(field)
                if field in ('surface','ink','accent') and isinstance(actual,str) and isinstance(value,str):
                    same = actual.lower() == value.lower()
                else:
                    same = type(actual) is type(value) and actual == value
                if not same and field in saved_table:
                    saved_table[field] = actual
        _check_fields(self.saved)

    def differences(self):
        """Read back only affected fields. Never include config values or parser errors in notices."""
        if self.path.is_symlink():
            raise ValueError
        desktop = tomllib.loads(self.path.read_text('utf-8-sig')).get('desktop')
        if not isinstance(desktop, dict):
            raise ValueError
        changed = []
        for key, value in self.expected.items():
            group, fields = (desktop,{key:value}) if key == MODE else (desktop.get(key,{}),value)
            if not isinstance(group, dict):
                raise ValueError
            for field, expected in fields.items():
                actual = group.get(field)
                if field == 'fonts':
                    ok = (actual is None) if expected is None else isinstance(actual, dict)
                    if not ok:
                        changed.append(FIELD_NAMES[field])
                    continue
                if field == 'semanticColors':
                    if not isinstance(actual, dict):
                        if any(v is not None for v in expected.values()):
                            changed.append(FIELD_NAMES[field])
                        continue
                    for sub_key, sub_exp in expected.items():
                        sub_act = actual.get(sub_key)
                        if isinstance(sub_act, str) and isinstance(sub_exp, str):
                            sub_act, sub_exp = sub_act.lower(), sub_exp.lower()
                        if type(sub_act) is not type(sub_exp) or sub_act != sub_exp:
                            changed.append(FIELD_NAMES[sub_key])
                    continue
                if field in ('surface','ink','accent') and isinstance(actual,str) and isinstance(expected,str):
                    actual, expected = actual.lower(), expected.lower()
                if type(actual) is not type(expected) or actual != expected:
                    changed.append(FIELD_NAMES[field])
        return list(dict.fromkeys(changed))

    def _prepare(self, raw):
        document = tomllib.loads(raw.decode('utf-8-sig'))
        desktop = document.get('desktop', {})
        if not isinstance(desktop, dict):
            raise ValueError
        self._retain_edits(desktop)
        if self.scene is None:
            self.expected = self.saved
            return _render(raw, document, self.expected)
        colors = PALETTES[self.scene].copy()
        mode = colors.pop('variant')
        name = TABLES[0 if mode == 'dark' else 1]
        before = desktop.get(name, {})
        if not isinstance(before, dict):
            raise ValueError
        self.saved.setdefault(MODE, desktop.get(MODE))
        # beta.6 没有备份对比度。只在第一次实际应用该主题时补记，不改另一套备份。
        saved = self.saved.setdefault(name, {})
        for key in FIELDS:
            saved.setdefault(key, before.get(key))
        colors.update(accentSource='custom', opaqueWindows=True)
        # 补齐 Codex 校验必需的 fonts 与 semanticColors，同时保留用户已有的自定义配置。
        before_fonts = before.get('fonts')
        if before_fonts is not None and not isinstance(before_fonts, dict):
            raise ValueError
        if before_fonts is None or 'fonts' in saved:
            saved.setdefault('fonts', None)
            colors['fonts'] = {}
        before_sem = before.get('semanticColors')
        if before_sem is not None and not isinstance(before_sem, dict):
            raise ValueError
        before_sem = before_sem or {}
        saved_sem = saved.get('semanticColors')
        if saved_sem is not None and not isinstance(saved_sem, dict):
            raise ValueError
        missing_sem = {}
        for sub_key in SEMANTIC_FIELDS:
            cur = before_sem.get(sub_key)
            if cur is not None and not (isinstance(cur, str) and HEX_COLOR.fullmatch(cur)):
                raise ValueError
            if cur is None or (saved_sem and sub_key in saved_sem):
                missing_sem[sub_key] = SEMANTIC_COLORS[self.scene][sub_key]
        if missing_sem:
            target_sem = saved.setdefault('semanticColors', {})
            for sub_key in missing_sem:
                target_sem.setdefault(sub_key, before_sem.get(sub_key))
            colors['semanticColors'] = missing_sem
        _check_fields(self.saved)
        self.expected = {MODE: mode, name: colors}
        return _render(raw, document, self.expected)

    def commit(self):
        # Codex can flush other preferences on shutdown. Patch the fresh file, never replay it.
        raw = self.path.read_bytes()
        result = self._prepare(raw)
        if self.path.is_symlink() or (self.backup.read_bytes() if self.backup.exists() else None) != self.original:
            raise ValueError
        if self.scene is not None:
            backup = self.saved.copy()
            if self.automatic:
                backup['_astra'] = dict(path=str(self.path.resolve()), applied={**self.last, **self.expected})
            write_json_atomic(self.backup, backup)
        self._write(raw, result)
        if self.scene is None and not self.differences():
            self.backup.unlink()
        return raw != result

    def reassert(self):
        # 客户端退出时可能将旧颜色写回。只重放刚确认的颜色，不改最初备份。
        raw = self.path.read_bytes()
        document = tomllib.loads(raw.decode('utf-8-sig'))
        self._write(raw, _render(raw, document, self.expected))

    def _write(self, raw, result):
        if self.path.is_symlink():
            raise ValueError
        if raw != result:
            output = QSaveFile(str(self.path))
            if not output.open(QIODevice.WriteOnly):
                raise OSError
            if output.write(result) != len(result) or self.path.read_bytes() != raw:
                output.cancelWriting()
                raise OSError
            if not output.commit():
                raise OSError


_CLSID_UIA8 = '{E22AD333-B25F-460C-83D0-0581107395C9}'
_IID_UIA = '{30CBE57D-D9D0-452A-AB13-7AC5AC4825EE}'
_IID_EXPAND = '{619BE086-1F4E-4EE4-BAFA-210128738730}'
_IID_INVOKE = '{FB377FBE-8EA6-46D5-9C73-6499642D3059}'
_UIA_EXPAND_ID = 10005
_UIA_INVOKE_ID = 10000
_TREE_DESCENDANTS = 4
_TREE_CHILDREN = 2
_MENU, _MENU_BAR, _MENU_ITEM = 50009, 50010, 50011
_FILE_MENUS = {
    '文件', '檔案', 'File', 'Datei', 'Fichier', 'Archivo', 'Arquivo', 'Bestand',
    'ファイル', '파일', 'Файл',
}
_QUIT_PREFIXES = ('quit ', 'exit ', '退出 ', '結束 ', '終了 ', '종료 ', 'выйти ', 'sair ',
                  'quitter ', 'beenden ', 'salir ', 'afsluiten ')


class _Guid(ctypes.Structure):
    _fields_ = [('data1', W.DWORD), ('data2', W.WORD), ('data3', W.WORD), ('data4', ctypes.c_ubyte * 8)]

    @classmethod
    def parse(cls, text):
        value = cls()
        ctypes.memmove(ctypes.byref(value), uuid.UUID(text).bytes_le, 16)
        return value


def _call(ptr, index, argtypes, restype=ctypes.c_long, *args):
    vtable = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    prototype = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
    return prototype(vtable[index])(ptr, *args)


def _release(ptr):
    if ptr:
        try:
            _call(ptr, 2, [])
        except (OSError, ValueError):
            pass


def _create_uia():
    ole32 = ctypes.windll.ole32
    ole32.CoCreateInstance.argtypes = [ctypes.POINTER(_Guid), ctypes.c_void_p, W.DWORD,
                                       ctypes.POINTER(_Guid), ctypes.POINTER(ctypes.c_void_p)]
    ole32.CoCreateInstance.restype = ctypes.c_long
    out = ctypes.c_void_p()
    clsid, iid = _Guid.parse(_CLSID_UIA8), _Guid.parse(_IID_UIA)
    result = ole32.CoCreateInstance(ctypes.byref(clsid), None, 1, ctypes.byref(iid), ctypes.byref(out))
    if result or not out.value:
        raise OSError('UIA unavailable')
    return out


def _element_from_handle(uia, hwnd):
    out = ctypes.c_void_p()
    result = _call(uia, 6, [W.HWND, ctypes.POINTER(ctypes.c_void_p)], ctypes.c_long,
                   W.HWND(hwnd), ctypes.byref(out))
    if result or not out.value:
        raise OSError('Codex window unavailable')
    return out


class _IntVariant(ctypes.Structure):
    # UIA_ControlTypePropertyId 使用 VT_I4，VARIANT 在 Win64 上共 24 字节。
    _fields_ = [('vt', W.WORD), ('reserved', W.WORD * 3), ('value', W.LONG),
                ('padding', ctypes.c_byte * (2 * ctypes.sizeof(ctypes.c_void_p) - 4))]


def _control_condition(uia, kind):
    out = ctypes.c_void_p()
    result = _call(uia, 23, [ctypes.c_int, _IntVariant, ctypes.POINTER(ctypes.c_void_p)],
                   ctypes.c_long, 30003, _IntVariant(vt=3, value=kind), ctypes.byref(out))
    if result or not out.value:
        raise OSError('UIA condition unavailable')
    return out


def _element_name(element):
    out = ctypes.c_void_p()
    result = _call(element, 23, [ctypes.POINTER(ctypes.c_void_p)], ctypes.c_long, ctypes.byref(out))
    if result or not out.value:
        return ''
    try:
        return ctypes.wstring_at(out.value)
    finally:
        ctypes.windll.oleaut32.SysFreeString(out)


def _find_all(root, condition, scope):
    out = ctypes.c_void_p()
    result = _call(root, 6, [ctypes.c_int, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)],
                   ctypes.c_long, scope, condition, ctypes.byref(out))
    if result or not out.value:
        return []
    elements = []
    try:
        count = ctypes.c_int()
        if _call(out, 3, [ctypes.POINTER(ctypes.c_int)], ctypes.c_long, ctypes.byref(count)):
            return []
        for index in range(count.value):
            element = ctypes.c_void_p()
            if not _call(out, 4, [ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)], ctypes.c_long,
                         index, ctypes.byref(element)) and element.value:
                elements.append(element)
    finally:
        _release(out)
    return elements


def _pattern(element, pattern_id, iid_text):
    raw = ctypes.c_void_p()
    result = _call(element, 16, [ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)], ctypes.c_long,
                   pattern_id, ctypes.byref(raw))
    if result or not raw.value:
        return None
    try:
        iid, ptr = _Guid.parse(iid_text), ctypes.c_void_p()
        result = _call(raw, 0, [ctypes.POINTER(_Guid), ctypes.POINTER(ctypes.c_void_p)],
                       ctypes.c_long, ctypes.byref(iid), ctypes.byref(ptr))
        return ptr if not result and ptr.value else None
    finally:
        _release(raw)


def _expand(element):
    pattern = _pattern(element, _UIA_EXPAND_ID, _IID_EXPAND)
    if not pattern:
        return False
    try:
        return _call(pattern, 3, []) == 0
    finally:
        _release(pattern)


def _collapse(element):
    pattern = _pattern(element, _UIA_EXPAND_ID, _IID_EXPAND)
    if not pattern:
        return
    try:
        _call(pattern, 4, [])
    finally:
        _release(pattern)


def _invoke(element, allowed):
    pattern = _pattern(element, _UIA_INVOKE_ID, _IID_INVOKE)
    if not pattern:
        return False
    try:
        return allowed() and _call(pattern, 3, []) == 0
    finally:
        _release(pattern)


def _integer(element, slot):
    value = ctypes.c_int()
    if _call(element, slot, [ctypes.POINTER(ctypes.c_int)], ctypes.c_long, ctypes.byref(value)):
        raise OSError('UIA property unavailable')
    return value.value


def _usable(element, pid, kind):
    # CurrentProcessId / CurrentControlType / CurrentIsEnabled / CurrentIsOffscreen
    return (_integer(element, 20) == pid and _integer(element, 21) == kind
            and _integer(element, 28) and not _integer(element, 38))


def _is_quit(item):
    name = ' '.join(item.replace('&', '').casefold().split())
    name = re.sub(r'\s*ctrl\s*\+\s*q$', '', name).strip()
    return any(name == prefix + app for prefix in _QUIT_PREFIXES for app in ('chatgpt','codex'))


def _quit_from_file(root, find, allowed):
    # 限定在应用菜单栏内的唯一「文件」项，不对文档、按钮或快捷键说明执行操作。
    files = [item for bar in find(root, _MENU_BAR)
             for item in find(bar, _MENU_ITEM, _TREE_CHILDREN)
             if _element_name(item).strip() in _FILE_MENUS]
    if len(files) != 1 or not allowed() or not _expand(files[0]):
        return False
    file = files[0]
    invoked = False
    try:
        for delay in (.10, .20, .30):
            time.sleep(delay)
            if not allowed():
                return False
            # 支持直接挂在文件项的子菜单以及独立、明确命名的文件弹出菜单。
            items = find(file, _MENU_ITEM)
            if not items:
                menus = [m for m in find(root, _MENU) if _element_name(m).strip() in _FILE_MENUS]
                if len(menus) == 1:
                    items = find(menus[0], _MENU_ITEM, _TREE_CHILDREN)
            targets = [item for item in items if _is_quit(_element_name(item))]
            if len(targets) > 1:
                return False
            if targets:
                invoked = _invoke(targets[0], allowed)
                return invoked
        return False
    finally:
        if not invoked and allowed():
            _collapse(file)


def _check_launch_target():
    item = ctypes.c_void_p()
    if windows_dll('shell32').SHParseDisplayName(LAUNCH_TARGET, None, ctypes.byref(item), 0, None):
        raise OSError('Codex launcher unavailable')
    windows_dll('ole32').CoTaskMemFree(item)


def quit_codex(hwnd, pid, allowed):
    """工作线程内创建、使用和释放 UIA 对象，不跨线程传递 COM 指针。"""
    if os.name != 'nt' or not hwnd:
        return False
    ole32 = ctypes.windll.ole32
    if ole32.CoInitializeEx(None, 0) not in (0, 1):
        return False
    uia = root = None
    elements = []
    try:
        _check_launch_target()
        uia = _create_uia()
        root = _element_from_handle(uia, hwnd)

        def find(parent, kind, scope=_TREE_DESCENDANTS):
            condition = _control_condition(uia, kind)
            try:
                nodes = _find_all(parent, condition, scope)
                elements.extend(nodes)
                return [node for node in nodes if _usable(node, pid, kind)]
            finally:
                _release(condition)

        return _quit_from_file(root, find, allowed)
    finally:
        for element in elements:
            _release(element)
        _release(root)
        _release(uia)
        ole32.CoUninitialize()


class UnsafeFocus(OSError):
    """Do not request exit when the target window cannot accept its Quit menu."""


class CodexProcess:
    """Pin the actual process, not its reusable PID or a window title."""
    def __init__(self, host):
        self.cancelled = threading.Event()
        self.hwnd = W.HWND(host['hwnd'])
        self.pid = host['pid']
        self.kernel = windows_dll('kernel32')
        self.user = windows_dll('user32')
        self.kernel.OpenProcess.restype = W.HANDLE
        self.handle = W.HANDLE(self.kernel.OpenProcess(0x101000, False, self.pid))
        if not self.handle:
            raise OSError
        try:
            self._verify_identity()
            self._verify_window()
        except Exception:
            self.close()
            raise

    def _verify_identity(self):
        app = ctypes.create_unicode_buffer(256)
        size = W.DWORD(len(app))
        if self.kernel.GetApplicationUserModelId(self.handle, ctypes.byref(size), app) or app.value != APP_ID:
            raise OSError

    def _verify_window(self):
        owner = W.DWORD()
        self.user.GetWindowThreadProcessId(self.hwnd, ctypes.byref(owner))
        if owner.value != self.pid or not self.user.IsWindowVisible(self.hwnd) or self.exited():
            raise OSError

    def request_exit(self, deadline):
        self._verify_window()
        user = self.user
        if user.IsIconic(self.hwnd) or not user.IsWindowEnabled(self.hwnd):
            raise UnsafeFocus
        result = Future()

        def allowed():
            owner = W.DWORD()
            user.GetWindowThreadProcessId(self.hwnd, ctypes.byref(owner))
            return (owner.value == self.pid and user.IsWindowVisible(self.hwnd)
                    and user.IsWindowEnabled(self.hwnd) and not user.IsIconic(self.hwnd)
                    and not self.cancelled.is_set() and time.monotonic() < deadline)

        def request():
            try:
                result.set_result(quit_codex(self.hwnd.value, self.pid, allowed))
            except (OSError, ValueError, ctypes.ArgumentError) as error:
                result.set_exception(error)

        # 即使 UIA 提供方无响应，也不能阻塞 Qt 或让超时后的任务再点退出。
        threading.Thread(target=request, name='astra-quit-menu', daemon=True).start()
        return result

    def exited(self):
        result = self.kernel.WaitForSingleObject(self.handle, 0)
        if result not in (0, 258):
            raise OSError
        return result == 0

    def close(self):
        self.cancelled.set()
        self.kernel.CloseHandle(self.handle)


class SceneRestart:
    def __init__(self, hud):
        self.hud = hud
        self.problem = ''
        self.host_pid = None
        self.pending_pid = None
        self.checking = False
        self.check_started = 0.
        self.managed = False
        self.applied = None
        self.process = None
        self.timer = QTimer(hud)
        self.timer.timeout.connect(self.poll)

    def apply(self, scene):
        """只写入或恢复配色，不控制 Codex 进程。"""
        if not self.profile_matches():
            raise ValueError
        change = PaletteChange(self.hud.meter.home, self.hud.meter.data, scene, automatic=True)
        changed = change.commit()
        self.applied = change
        self.managed = scene is not None
        if change.differences():
            raise ValueError
        self.problem = ''
        self.checking = False
        pid = (self.hud.host or {}).get('pid')
        if pid:
            self.host_pid = pid
        if changed:
            self.pending_pid = pid
        return changed

    def restore(self):
        if not self.managed:
            return False
        return self.apply(None)

    def profile_matches(self):
        # The standalone launcher resolves CODEX_HOME or the migrated profile. Never guess
        # a different config from a window title or search other users' directories.
        profile = getattr(self.hud, 'desktop_profile', None)
        if profile is None:
            return True
        try:
            return profile() == (self.hud.meter.home, self.hud.meter.data)
        except (OSError, ValueError, KeyError, TypeError):
            return False

    def start(self, scene, target):
        """仅在用户点击确认框内的重启按钮时请求一次正常退出。"""
        if self.process:
            return '正在等待 Codex 退出。'
        host = self.hud.host
        if (not host or not all(target) or (host.get('pid'),host.get('hwnd')) != target
                or not getattr(self.hud, 'resident', False)):
            return '请先打开 Codex 主窗口，再重试。'
        if (self.hud.capture_diagnostic.get('targets') or 0) > 1:
            return '请先保存工作并关闭其他 Codex 窗口。'
        if not self.profile_matches():
            return '配置目录与 Astra 启动时不一致。请重新打开 Astra 后再试。'
        try:
            if (self.hud.global_theme != scene or not self.applied or self.applied.scene != scene
                    or self.applied.differences()):
                raise ValueError
        except (OSError, ValueError):
            return '配色已变更，请重新选择主题。'
        try:
            self.process = CodexProcess(host)
            self.deadline = time.monotonic() + 20
            self.request = self.process.request_exit(self.deadline)
        except UnsafeFocus:
            self.stop()
            return '未找到 Codex 的退出菜单。请保持 Codex 窗口可见，再点一次。'
        except OSError:
            self.stop()
            return '无法请求 Codex 正常退出。请在 Codex 设置 → 外观中手动切换。'
        self.problem = ''
        self.timer.start(250)
        return None

    def stop(self):
        self.timer.stop()
        if self.process:
            self.process.close()
            self.process = None

    def poll(self):
        if not self.process:
            return
        try:
            if not self.request.done() and time.monotonic() < self.deadline:
                return
            if not self.request.done() or not self.request.result():
                self.stop()
                self.problem = '未找到 Codex 的退出菜单。请保持 Codex 窗口可见，再点一次。'
                return
            exited = self.process.exited()
            if not exited and time.monotonic() < self.deadline:
                return
        except (OSError, ValueError, ctypes.ArgumentError):
            self.stop()
            self.problem = '无法请求 Codex 正常退出。请在 Codex 设置 → 外观中手动切换。'
            return
        self.stop()
        if not exited:
            self.problem = '未确认 Codex 退出。请保存工作并手动重启。'
            return
        # 退出时客户端可能写回旧色值。仅重放用户刚确认的配色，不覆盖其他配置。
        try:
            if self.profile_matches() and self.applied.differences():
                self.applied.reassert()
        except (OSError, ValueError):
            self.problem = '未能同步 Codex 配色，原备份已保留。'
        try:
            os.startfile(LAUNCH_TARGET)
        except OSError:
            self.problem = '无法重新打开 Codex，请从开始菜单启动。'

    def follow(self, pid):
        # 只在用户重开客户端后复用现有采样，切换对话或同进程窗口不算重启。
        if not pid:
            return
        if self.host_pid and pid != self.host_pid:
            self.pending_pid = None
            self.checking = self.managed and self.applied is not None
            self.check_started = time.monotonic()
            self.matches = self.misses = 0
            self.previous_mismatch = ()
        self.host_pid = pid
        if self.checking and time.monotonic()-self.check_started >= 45:
            # 遮挡、滚动或后台挂起只代表无法确认，不判为失败，也不补弹。
            self.checking = False

    def observe(self, samples):
        if not self.checking or time.monotonic()-self.check_started < 3:
            return
        scene = self.applied.scene
        wrong = tuple(k for k,v in samples.items() if v and not surface_matches(scene,v))
        complete = all(samples.get(k) for k in ('正文','左侧','顶部'))
        self.matches = self.matches+1 if complete and not wrong else 0
        self.misses = self.misses+1 if wrong and wrong == self.previous_mismatch else int(bool(wrong))
        self.previous_mismatch = wrong
        if self.matches < 2 and (self.misses < 3 or time.monotonic()-self.check_started < 9):
            return
        self.checking = False
        self.problem = ''
        if not self.profile_matches():
            self.problem = '配置目录与 Astra 启动时不一致。请重新打开 Astra 后再试。'
            return
        try:
            changed = self.applied.differences()
        except (OSError,ValueError):
            self.problem = '无法回读 config.toml。请检查文件是否存在且格式正确。'
            return
        if changed:
            self.problem = '重启后以下配置与写入时不同 · ' + ' / '.join(changed)
        elif wrong:
            detail = '  /  '.join(name+' '+samples[name].upper() for name in wrong)
            reason = ('配置已保存，但正文底色仍有差异。请核对 Codex 外观与配置目录。' if '正文' in wrong else
                      '正文已匹配，边缘仍有色差。请检查 Codex 的侧栏透明设置。')
            self.problem = reason + '\n' + detail + '\n目标底色 ' + PALETTES[scene]['surface']
        else:
            self.hud._theme_check_at = float('inf')
