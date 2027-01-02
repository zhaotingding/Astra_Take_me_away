"""Read-only desktop routing. Never infer a conversation from log recency."""
import json
import os
import re
import struct
import threading
import time
import uuid
from backports import zstd

UUID=re.compile(r'^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$',re.I)

UNIQUE_DOCUMENT = '当前文档标题已校验'
VISIBLE_MESSAGE = '同名对话 · 可见消息已校验'
VISIBLE_MATCH = '当前项目 · 可见消息已校验'
DURABLE = 'Durable 对话 · 暂无本地用量数据'
AMBIGUOUS_HOST = '多个来源待确认 · 请选对话'
WAITING_LOCAL = '等待当前对话的本地记录'


def normalized(value):
    return ''.join((value or '').split()).casefold()


class PackedTitle:
    """只在常驻目录保留长标题的无损压缩副本，显示或搜索时还原。"""
    __slots__ = ('data', 'match_length', 'line_keys')

    def __init__(self, text):
        self.data = zstd.compress(text.encode('utf8', 'surrogatepass'), 12)
        self.match_length = len(normalized(text))
        self.line_keys = None

    def __str__(self):
        return zstd.decompress(self.data).decode('utf8', 'surrogatepass')


def _matches(value, titles):
    if isinstance(value, PackedTitle):
        # 长度只用于提前排除。候选仍需比较全部规范化字符。
        if not any(len(title) == value.match_length for title in titles):
            return False
        value = str(value)
    return normalized(value) in titles


def chat_document_title(frame):
    title = normalized(frame.get('document_title'))
    return '' if title in ('codex', 'chatgpt') else title


def current_title_matches(sessions, titles):
    return [s for s in sessions if _matches(s.get('name'), titles)]


def needs_chat_selection(status):
    return (status or '').startswith(('同名对话待识别', '同名标识冲突'))

class ActiveRoutes:
    def __init__(self):self.connected=False;self.routes={};self.version=0
    def reset(self,connected):
        if self.connected == connected and not self.routes:
            return False
        self.connected = connected
        self.routes.clear()
        self.version += 1
        return True
    def consume(self,message):
        if message.get('type')!='broadcast':return False
        method=message.get('method');p=message.get('params') or {}
        before=dict(self.routes)
        if method=='thread-stream-following-changed':
            ident=p.get('conversationId');client=message.get('sourceClientId');host=p.get('hostId')
            if not isinstance(ident,str) or not UUID.fullmatch(ident) or not isinstance(client,str) or not client or not isinstance(host,str) or not host:return False
            key=(client,host)
            if p.get('following') is True:self.routes[key]=ident.lower()
            elif p.get('following') is False and self.routes.get(key)==ident.lower():self.routes.pop(key,None)
        elif method=='client-status-changed' and p.get('status')=='disconnected':
            self.routes={k:v for k,v in self.routes.items() if k[0]!=p.get('clientId')}
        if before!=self.routes:self.version+=1;return True
        return False
    def snapshot(self):
        # Durable 与本机 UUID 分属不同来源，不能用远端 ID 尝试打开本机同名文件。
        local, durable = set(), set()
        for (_, host), ident in self.routes.items():
            (durable if host == 'durable' else local).add(ident)
        return dict(connected=self.connected, ids=sorted(local), durable_ids=sorted(durable), version=self.version)

def resolve_thread(frame,sessions,ipc,*,evidence=None):
    """The active window's unique header outranks IPC, which can retain cached routes."""
    document = chat_document_title(frame)
    headers = {normalized(v) for v in frame.get('headers', []) if v}
    titles = {document} if document else headers.copy()
    window_title = normalized(frame.get('title'))
    if not document and window_title not in ('', 'codex', 'chatgpt'):
        titles.add(window_title)
    candidates = current_title_matches(sessions, titles)
    durable = set(ipc.get('durable_ids', ())) if ipc.get('connected') else set()
    if durable:
        # 多窗口广播不能靠最近时间选源。只接受与本地活动 ID 独立吻合的唯一标题。
        local = set(ipc.get('ids', ()))
        if not local:
            return None, DURABLE
        if len(candidates) != 1 or candidates[0]['id'] not in (local - durable):
            return None, AMBIGUOUS_HOST
    if document and len(candidates) == 1:
        return candidates[0]['id'], UNIQUE_DOCUMENT
    if not candidates:
        candidates = [s for s in sessions if any(_matches(alias, titles) for alias in s.get('aliases', []))]
    matches={s['id'] for s in candidates}
    ids=set(ipc.get('ids',[])) if ipc.get('connected') else set()
    if len(matches)>1:
        # UIA 也会返回标题和侧栏条目。它们不能充当独立的正文证据。
        pairs = [(v, normalized(v)) for v in frame.get('text', '').splitlines()]
        lengths = {len(key) for _, key in pairs}
        excluded = titles.copy()
        for session in sessions:
            name = session.get('name')
            if not isinstance(name, PackedTitle) or name.match_length in lengths:
                excluded.add(normalized(str(name or '')))
        content = [v for v, key in pairs if key not in excluded]
        lines = {key for _, key in pairs} - excluded
        anchored={s['id'] for s in candidates if any(a in lines for a in s.get('anchors',[]))}
        mapped=frame.get('mapped_thread')
        native=(matches & ids)-set(frame.get('ipc_conflicts',[]))
        visible = evidence(candidates, content) & matches if evidence else set()
        if visible:
            if (len(visible)>1 or (anchored and visible.isdisjoint(anchored))
                    or (native and visible.isdisjoint(native))):
                return None,'同名标识冲突 · 右键可手动固定'
            return next(iter(visible)),VISIBLE_MESSAGE
        if len(anchored)==1:return next(iter(anchored)),'同名对话 · 消息锚点已校验'
        if mapped in matches:
            if len(native)==1 and mapped not in native:return None,'同名标识冲突 · 右键可手动固定'
            return mapped,'同名对话 · 页面标识已校验'
        if len(native)==1:return next(iter(native)),'同名对话 · IPC 标识已校验'
        return None,'同名对话待识别 · 右键可手动固定'
    if len(matches)==1:
        ident=next(iter(matches))
        return ident,'当前窗口标题已校验'
    if document or headers:return None,WAITING_LOCAL
    if len(ids)==1:return next(iter(ids)),'本地 IPC 对话已同步'
    return None,'正在识别当前对话'

def dock_position(frame,width,height):
    left=frame['x'];top=frame['y'];right=left+frame['width'];bottom=top+frame['height']
    work=frame.get('work') or [left,top,right,bottom]
    left=max(left,work[0]);top=max(top,work[1]);right=min(right,work[2]);bottom=min(bottom,work[3])
    return (max(left+8,right-width-28),max(top+48,bottom-height-max(24,round(frame['height']*.06))))

def read_exact(stream,size):
    data=bytearray()
    while len(data)<size:
        block=stream.read(min(size-len(data),65536))
        if not block:raise EOFError('IPC disconnected')
        data.extend(block)
    return bytes(data)

def read_message(stream):
    size=struct.unpack('<I',read_exact(stream,4))[0]
    if size==0 or size>256*1024*1024:raise ValueError('Invalid IPC frame')
    if size>4*1024*1024:
        remaining=size
        while remaining:
            chunk=min(remaining,65536);read_exact(stream,chunk);remaining-=chunk
        return None
    try:return json.loads(read_exact(stream,size))
    except (ValueError,UnicodeError):return None

class IPCMonitor:
    """Only initialize + observe routing broadcasts; no model or conversation mutations."""
    def __init__(self,callback):
        self.callback=callback;self.stopped=threading.Event();self.stream=None;self.router=ActiveRoutes()
    def publish(self):self.callback(self.router.snapshot())
    def start(self):
        if os.name=='nt':threading.Thread(target=self.run,daemon=True).start()
    def run(self):
        delay=.35
        while not self.stopped.is_set():
            try:
                with open(r'\\.\pipe\codex-ipc','r+b',buffering=0) as stream:
                    self.stream=stream
                    if self.router.reset(True):self.publish()
                    delay=.35
                    message=dict(type='request',requestId=str(uuid.uuid4()),sourceClientId='initializing-client',version=0,
                                 method='initialize',params={'clientType':'codex-usage-meter'})
                    payload=json.dumps(message,separators=(',',':')).encode()
                    stream.write(struct.pack('<I',len(payload))+payload)
                    while not self.stopped.is_set():
                        event=read_message(stream)
                        if isinstance(event,dict) and self.router.consume(event):self.publish()
            except (OSError,EOFError,ValueError):pass
            finally:
                self.stream=None
                if self.router.reset(False):self.publish()
            self.stopped.wait(delay);delay=min(5,delay*2)
    def close(self):
        self.stopped.set()
        # The reader is a daemon. Avoid blocking Tk while a native pipe read completes.
