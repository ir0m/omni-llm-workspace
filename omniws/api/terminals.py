"""Human-operated PTYs (ephemeral and persistent multi-tab).

Explicit terminal permission (`OMNI_ALLOW_TERMINAL`) is independent of agent tool permissions.
"""
from __future__ import annotations

import asyncio
import fcntl
import json
import os
import pty
import signal
import struct
import subprocess
import sys
import termios
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field

from ..projects import ProjectError, is_project, project_path

router = APIRouter(prefix="/api/projects")
ws_router = APIRouter()

MAX_TERMINALS = 8
SCROLLBACK_LIMIT = 64 * 1024


def _pty_env() -> dict[str, str]:
    # Do not pass application keys, tokens, BASH_ENV or PYTHONPATH into the interactive shell.
    env = {key: os.environ[key] for key in ("HOME", "USER", "LOGNAME", "PATH", "LANG", "LC_ALL") if key in os.environ}
    env.update(TERM="xterm-256color", COLORTERM="truecolor")
    return env


def _spawn_pty(cwd: Path) -> tuple[int, subprocess.Popen]:
    master, slave = pty.openpty()
    try:
        process = subprocess.Popen(
            [sys.executable, str(Path(__file__).parents[1] / "pty_child.py")],
            cwd=cwd, env=_pty_env(), stdin=slave, stdout=slave, stderr=slave,
            start_new_session=True,
        )
    except Exception:
        os.close(master)
        os.close(slave)
        raise
    os.close(slave)
    os.set_blocking(master, False)
    return master, process


@dataclass
class PersistentTerminal:
    id: str
    project: str
    title: str
    master: int
    process: subprocess.Popen
    created_at: int = field(default_factory=lambda: int(time.time() * 1000))
    scrollback: bytearray = field(default_factory=bytearray)
    subscribers: set[asyncio.Queue[bytes | None]] = field(default_factory=set)
    closed: bool = False
    reader_registered: bool = False
    watch_task: asyncio.Task | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "project": self.project,
            "title": self.title,
            "created_at": self.created_at,
            "alive": not self.closed and self.process.poll() is None,
            "attached": len(self.subscribers),
        }

    def start_reader(self, loop: asyncio.AbstractEventLoop, state: Any) -> None:
        def on_readable() -> None:
            if self.closed:
                return
            try:
                data = os.read(self.master, 16384)
            except BlockingIOError:
                return
            except OSError:
                data = b""
            if not data:
                asyncio.create_task(close_session(state, self.id))
                return
            self.scrollback.extend(data)
            if len(self.scrollback) > SCROLLBACK_LIMIT:
                del self.scrollback[:-SCROLLBACK_LIMIT]
            for queue in list(self.subscribers):
                try:
                    queue.put_nowait(data)
                except asyncio.QueueFull:
                    pass

        loop.add_reader(self.master, on_readable)
        self.reader_registered = True

        async def watch() -> None:
            while not self.closed:
                if not state.settings.omni_allow_terminal or self.process.poll() is not None:
                    await close_session(state, self.id)
                    return
                await asyncio.sleep(0.5)

        self.watch_task = asyncio.create_task(watch())

    def resize(self, cols: int, rows: int) -> None:
        if not self.closed and self.master >= 0:
            fcntl.ioctl(self.master, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))

    async def write(self, text: str) -> None:
        if self.closed or self.master < 0:
            return
        data = text.encode()
        while data and not self.closed:
            try:
                count = os.write(self.master, data)
                data = data[count:]
            except BlockingIOError:
                await asyncio.sleep(0.01)
            except OSError:
                return


def _pool(state: Any) -> dict[str, PersistentTerminal]:
    pool = getattr(state, "terminal_pool", None)
    if pool is None:
        pool = {}
        state.terminal_pool = pool
    return pool


async def close_session(state: Any, session_id: str) -> bool:
    pool = _pool(state)
    term = pool.pop(session_id, None)
    if term is None or term.closed:
        return False
    term.closed = True
    if term.watch_task and term.watch_task is not asyncio.current_task():
        term.watch_task.cancel()
    foreground = None
    if term.master >= 0:
        try:
            foreground = os.tcgetpgrp(term.master)
        except OSError:
            pass
        if term.reader_registered:
            try:
                asyncio.get_running_loop().remove_reader(term.master)
            except (RuntimeError, ValueError):
                pass
            term.reader_registered = False
        try:
            os.close(term.master)
        except OSError:
            pass
        term.master = -1
    for queue in list(term.subscribers):
        try:
            queue.put_nowait(None)
        except asyncio.QueueFull:
            pass
    term.subscribers.clear()
    await asyncio.to_thread(stop_session, term.process, foreground)
    state.terminals.discard(term.process.pid)
    return True


async def close_all_sessions(state: Any) -> None:
    for sid in list(_pool(state).keys()):
        await close_session(state, sid)


class NewTerminalBody(BaseModel):
    title: str | None = Field(default=None, max_length=60)


@router.get("/{name:path}/terminal")
def status(name: str, request: Request):
    return {"enabled": request.app.state.settings.omni_allow_terminal}


@router.get("/{name:path}/terminals")
def list_terminals(name: str, request: Request):
    state = request.app.state
    pool = _pool(state)
    sessions = [term.to_dict() for term in pool.values() if term.project == name and not term.closed]
    return {"enabled": state.settings.omni_allow_terminal, "sessions": sessions}


@router.post("/{name:path}/terminals", status_code=201)
async def create_terminal(name: str, body: NewTerminalBody, request: Request):
    state = request.app.state
    if not state.settings.omni_allow_terminal:
        raise HTTPException(status_code=403, detail="端末は無効です。OMNI_ALLOW_TERMINAL=true の設定が必要です")
    try:
        cwd = project_path(state.settings.omni_projects_dir, name).resolve(strict=True)
        if not cwd.is_dir() or not is_project(state.settings.omni_projects_dir, name):
            raise ValueError()
    except (ProjectError, OSError, ValueError) as exc:
        raise HTTPException(status_code=404, detail="プロジェクトが見つかりません") from exc
    if len(state.terminals) >= MAX_TERMINALS:
        raise HTTPException(status_code=429, detail=f"端末は同時に{MAX_TERMINALS}個までです")
    master, process = await asyncio.to_thread(_spawn_pty, cwd)
    pool = _pool(state)
    project_count = sum(1 for item in pool.values() if item.project == name) + 1
    sid = str(uuid.uuid4())[:8]
    title = (body.title or "").strip() or f"シェル {project_count}"
    term = PersistentTerminal(id=sid, project=name, title=title, master=master, process=process)
    pool[sid] = term
    state.terminals.add(process.pid)
    term.start_reader(asyncio.get_running_loop(), state)
    return term.to_dict()


@router.delete("/{name:path}/terminals/{session_id}")
async def delete_terminal(name: str, session_id: str, request: Request):
    term = _pool(request.app.state).get(session_id)
    if term is None or term.project != name:
        raise HTTPException(status_code=404, detail="端末が見つかりません")
    await close_session(request.app.state, session_id)
    return {"ok": True}


@ws_router.websocket("/api/projects/{name:path}/terminal/ws")
async def terminal(ws: WebSocket, name: str, session: str | None = Query(default=None)):
    state = ws.app.state
    # Cookies alone do not prevent cross-site WebSocket hijacking. Require an explicit approved origin.
    origin = ws.headers.get("origin", "")
    own_origin = f"{'https' if ws.url.scheme == 'wss' else 'http'}://{ws.headers.get('host', '')}"
    if origin not in [own_origin, *state.settings.public_origins()] or not state.auth.is_signed_in(ws):
        await ws.close(code=1008)
        return
    if not state.settings.omni_allow_terminal:
        await ws.close(code=1008)
        return
    if session:
        await _attach_persistent(ws, state, name, session)
        return
    try:
        cwd = project_path(state.settings.omni_projects_dir, name).resolve(strict=True)
        if not cwd.is_dir() or not is_project(state.settings.omni_projects_dir, name):
            raise ValueError()
    except (ProjectError, OSError, ValueError):
        await ws.close(code=1008)
        return
    if len(state.terminals) >= MAX_TERMINALS:
        await ws.close(code=1013)
        return
    reservation = object()
    state.terminals.add(reservation)
    master, slave = -1, -1
    process = None
    tasks = []
    loop = asyncio.get_running_loop()
    ready = asyncio.Event()
    try:
        await ws.accept()
        master, slave = pty.openpty()
        process = subprocess.Popen([sys.executable, str(Path(__file__).parents[1] / "pty_child.py")],
                                   cwd=cwd, env=_pty_env(), stdin=slave, stdout=slave, stderr=slave,
                                   start_new_session=True)
        state.terminals.add(process.pid)
        state.terminals.discard(reservation)
        os.close(slave)
        slave = -1
        os.set_blocking(master, False)
        loop.add_reader(master, ready.set)

        async def output():
            while True:
                await ready.wait()
                ready.clear()
                try:
                    data = os.read(master, 16384)
                except BlockingIOError:
                    continue
                except OSError:
                    return
                if not data:
                    return
                await ws.send_bytes(data)

        async def input_():
            while True:
                raw = await ws.receive_text()
                if len(raw) > 65536:
                    return
                item = json.loads(raw)
                if not isinstance(item, dict):
                    return
                if item.get("type") == "resize":
                    cols, rows = item.get("cols"), item.get("rows")
                    if type(cols) is not int or type(rows) is not int or not (2 <= cols <= 500 and 1 <= rows <= 200):
                        return
                    fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
                elif item.get("type") == "input" and isinstance(item.get("data"), str):
                    data = item["data"].encode()
                    while data:
                        try:
                            count = os.write(master, data)
                            data = data[count:]
                        except BlockingIOError:
                            await asyncio.sleep(0.01)

        async def permission_watch():
            while state.settings.omni_allow_terminal and state.auth.is_signed_in(ws):
                await asyncio.sleep(0.5)

        tasks = [asyncio.create_task(fn()) for fn in (output, input_, permission_watch)]
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    except (OSError, WebSocketDisconnect, ValueError, RuntimeError):
        pass
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        foreground = None
        if master >= 0:
            try:
                foreground = os.tcgetpgrp(master)
            except OSError:
                pass
            loop.remove_reader(master)
            os.close(master)
        if slave >= 0:
            os.close(slave)
        if process is not None:
            # Foreground jobs can have their own process group; terminate the entire PTY session.
            await asyncio.to_thread(stop_session, process, foreground)
            state.terminals.discard(process.pid)
        state.terminals.discard(reservation)
        try:
            await ws.close()
        except (RuntimeError, WebSocketDisconnect):
            pass


async def _attach_persistent(ws: WebSocket, state: Any, project: str, session_id: str) -> None:
    term = _pool(state).get(session_id)
    if term is None or term.project != project or term.closed:
        await ws.close(code=1008)
        return
    queue: asyncio.Queue[bytes | None] = asyncio.Queue(maxsize=256)
    term.subscribers.add(queue)
    tasks = []
    try:
        await ws.accept()
        if term.scrollback:
            await ws.send_bytes(bytes(term.scrollback))

        async def output():
            while True:
                chunk = await queue.get()
                if chunk is None:
                    return
                await ws.send_bytes(chunk)

        async def input_():
            while True:
                raw = await ws.receive_text()
                if len(raw) > 65536:
                    return
                item = json.loads(raw)
                if not isinstance(item, dict):
                    return
                if item.get("type") == "resize":
                    cols, rows = item.get("cols"), item.get("rows")
                    if type(cols) is not int or type(rows) is not int or not (2 <= cols <= 500 and 1 <= rows <= 200):
                        return
                    term.resize(cols, rows)
                elif item.get("type") == "input" and isinstance(item.get("data"), str):
                    await term.write(item["data"])

        async def permission_watch():
            while not term.closed and state.settings.omni_allow_terminal and state.auth.is_signed_in(ws):
                await asyncio.sleep(0.5)

        tasks = [asyncio.create_task(fn()) for fn in (output, input_, permission_watch)]
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    except (OSError, WebSocketDisconnect, ValueError, RuntimeError):
        pass
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        term.subscribers.discard(queue)
        try:
            await ws.close()
        except (RuntimeError, WebSocketDisconnect):
            pass


def stop_session(process: subprocess.Popen, foreground: int | None):
    pids = [process.pid]
    proc = Path("/proc")
    for entry in proc.iterdir() if proc.is_dir() else []:
        if entry.name.isdigit():
            try:
                if os.getsid(int(entry.name)) == process.pid:
                    pids.append(int(entry.name))
            except (ProcessLookupError, PermissionError):
                pass
    for group in {process.pid, foreground} - {None, 0}:
        try:
            os.killpg(group, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    for pid in set(pids):
        try:
            os.kill(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    process.wait(timeout=5)
