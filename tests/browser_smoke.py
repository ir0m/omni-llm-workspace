"""Browser smoke test for the whole screen: tabs and spaces, Chat, Code, approvals, graphs and files (requires Chromium for Playwright and a built web app).

scripts/check --ui runs it with a fresh build; by hand:
uvx --with playwright==1.56.0 python tests/browser_smoke.py /tmp/omni-smoke [--dist web/dist]

Uses a disposable app whose only executors are a fake API model and a fake OpenCode (tests/fake_acp_agent.py);
never connects to the user's server or any real service. Screenshots of PC and phone widths go to the folder,
and failure-<part>.png shows the page when a step fails. The parts have a server each and run at the same time.
"""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import traceback
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
FAKE_AGENT = ROOT / "tests" / "fake_acp_agent.py"

REVIEW = """```json
{"criteria": [{"id": "goal", "verdict": "pass", "evidence": "hello.txt:1 頼まれたファイルがある"}, {"id": "correct", "verdict": "pass", "evidence": "npm test が通る"},
 {"id": "safe", "verdict": "pass", "evidence": "秘密情報を扱わない"}, {"id": "tests", "verdict": "unclear", "evidence": "テストの変更が見つからない"}],
 "summary": "目標は満たしているが、テストを確認できない", "issues": []}
```"""

RESEARCH = """## 結論
入口は main.py です。
```json
{"angles": [{"title": "入口", "question": "main.py は何をするか"}, {"title": "テスト", "question": "テストはあるか"}, {"title": "依存", "question": "依存は何か"}]}
```"""


def serve(folder: Path, port: int, dist: Path) -> None:
    sys.path.insert(0, str(ROOT))
    import uvicorn
    from omniws.agents.agy import AgyAgent
    from omniws.agents.opencode import OpenCodeAgent
    from omniws.config import Settings
    from omniws.main import create_app
    from omniws.providers.base import ProviderError
    from omniws.providers.registry import Registry
    from tests.conftest import FakeProvider
    from tests.test_agy import fake_agy_executable

    class Priced(FakeProvider):
        async def stream(self, request, model=None):
            async for update in super().stream(request, model):
                yield {**update, "costUsd": 0.0012, "costEstimated": True} if update["sessionUpdate"] == "usage_update" else update

    settings = Settings(
        _env_file=None,
        omni_data_dir=folder / "data",
        omni_projects_dir=folder / "projects",
        omni_password="pw",
        omni_allow_network=False,
        omni_allow_opencode_free=True,
        omni_allow_agy=True,
        omni_allow_file_edit=True,
        omni_allow_terminal=True,
        omni_outside_write="deny",  # the fake agent also tries to write outside the project
        omni_public_urls=f"http://127.0.0.1:{port}",
    )
    executable = folder / "fake-opencode"
    executable.write_text(f"#!{sys.executable}\nimport runpy\nrunpy.run_path({str(FAKE_AGENT)!r}, run_name='__main__')\n")
    executable.chmod(0o700)
    agy_exec = fake_agy_executable(folder, folder / "agy.log", folder / "agy-turns.txt")
    main_py_uri = (folder / "projects" / "app" / "main.py").resolve().as_posix()
    registry = Registry(settings, {"fake": FakeProvider(
        "fake",
        chunks=[f"こんにちは、世界\n\n確認: [main.py](file://{main_py_uri}#L2) / [README](app/README.md#L1)"],
    ), "reviewer": FakeProvider("reviewer", chunks=[REVIEW]), "researcher": Priced("researcher", chunks=[RESEARCH]), "busy": FakeProvider("busy", chunks=[], fail=ProviderError("rate_limit"))})
    agents = {
        "opencode": OpenCodeAgent(settings, registry, executable=str(executable)),
        "agy": AgyAgent(settings, executable=agy_exec),
    }
    app = create_app(settings, web_dist=dist, registry=registry, agents=agents)
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


def shown(page, label: str):
    """The visible control with that label (hidden tabs keep theirs)."""
    return page.get_by_label(label, exact=True).filter(visible=True)


def button(page, name: str, exact: bool = True):
    return page.get_by_role("button", name=name, exact=exact).filter(visible=True)


def no_overflow(page) -> None:
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), "horizontal overflow"
    clipped = page.evaluate("""() => [...document.querySelectorAll('section[data-pane]')]
      .filter((el) => getComputedStyle(el).visibility === 'visible' && el.getBoundingClientRect().right > window.innerWidth + 1)
      .map((el) => el.getAttribute('aria-label'))""")
    assert not clipped, f"pane clipped past viewport width: {clipped}"


def panes(page) -> list[str]:
    return page.evaluate("""() => [...document.querySelectorAll('section[data-pane]')]
      .filter((el) => getComputedStyle(el).visibility === 'visible').map((el) => el.getAttribute('aria-label'))""")


def swipe(page, selector: str, start: int, end: int) -> None:
    page.evaluate("""([selector, start, end]) => {
      const target = [...document.querySelectorAll(selector)].find((el) => getComputedStyle(el).visibility === 'visible');
      const touch = (x) => new Touch({ identifier: 1, target, clientX: x, clientY: 300, pageX: x, pageY: 300 });
      const send = (type, x, touches) => target.dispatchEvent(new TouchEvent(type, { bubbles: true, cancelable: true, touches, targetTouches: touches, changedTouches: [touch(x)] }));
      send('touchstart', start, [touch(start)]);
      send('touchmove', (start + end) / 2, [touch((start + end) / 2)]);
      send('touchend', end, []);
    }""", [selector, start, end])


def hide(page, hidden: bool) -> None:
    """As if the user looked at another window; what the page notifies about is kept in window.notified."""
    page.evaluate("""(hidden) => {
      window.notified ??= []
      window.Notification = class { static permission = 'granted'; constructor(title, options) { window.notified.push([title, options.body, options.tag, this]) } close() {} }
      Object.defineProperty(document, 'hidden', { configurable: true, get: () => hidden })
    }""", hidden)


def notified(page, count: int) -> list[str]:
    """What was notified about, once there is that much (the page's CSP rules out wait_for_function)."""
    for _ in range(60):
        titles = page.evaluate("(window.notified ?? []).map(([title]) => title)")
        if len(titles) >= count:
            break
        page.wait_for_timeout(200)
    page.wait_for_timeout(300)  # nothing comes twice
    return page.evaluate("(window.notified ?? []).map(([title]) => title)")


def sign_in(page, base: str):
    """Logs in and returns the sidebar, its tab list, and a way to find a tab by its title."""
    page.goto(base)
    page.fill("input[type=password]", "pw")
    page.keyboard.press("Enter")
    sidebar = page.get_by_role("complementary", name="スペースとタブ")
    tabs = sidebar.get_by_role("navigation", name="タブ")
    return sidebar, tabs, lambda name: tabs.locator("li > button:first-child", has_text=name)


def work_steps(page, base: str, artifacts: Path, project: Path) -> None:
    """Chat, approvals, graphs, reload and quota."""
    from playwright.sync_api import expect

    # Local speech stub: a test never opens a microphone or contacts a speech service.
    page.add_init_script("""window.SpeechRecognition = class {
      get processLocally() { return this.local }
      set processLocally(value) { this.local = value }
      start() { if (!this.local) throw Error('not local'); window.micStarts = (window.micStarts || 0) + 1 }
      stop() { this.onend?.() }
      abort() { this.onend?.() }
    }""")
    sidebar, tabs, tab = sign_in(page, base)
    current = tabs.locator('[aria-current="page"]')
    new_tab = tabs.get_by_role("button", name="新しいタブ", exact=True).last

    # The search page is the root: it lists the projects
    expect(button(page, "app")).to_be_visible()
    page.screenshot(path=str(artifacts / "root.png"))

    # Settings: space-hold voice input configuration
    button(page, "設定メニュー").click()
    page.get_by_role("menuitem", name="設定", exact=True).click()
    page.get_by_role("button", name="入力", exact=True).click()
    trial = shown(page, "長押しを試す入力欄")
    delay = page.get_by_role("slider")
    expect(delay).to_have_value("400")
    delay.press("Home")
    expect(delay).to_have_value("200")
    trial.fill("試す")
    trial.press("End")
    trial.press("Space")
    expect(trial).to_have_value("試す ")
    page.keyboard.down("Space")
    expect(page.get_by_text("長押しを検出しました")).to_be_visible()
    page.screenshot(path=str(artifacts / "space-hold.png"))
    page.keyboard.up("Space")
    expect(trial).to_have_value("試す ")
    assert page.evaluate("window.micStarts || 0") == 0
    page.get_by_role("dialog").get_by_role("button", name="閉じる").click()

    # A chat without a project
    button(page, "プロジェクトなしで新しいチャット", exact=False).click()
    composer = shown(page, "メッセージ")
    expect(composer).to_be_focused()
    composer.dispatch_event("keydown", {"code": "Space", "key": " ", "isComposing": True})
    page.wait_for_timeout(300)
    composer.dispatch_event("keyup", {"code": "Space", "key": " "})
    assert page.evaluate("window.micStarts || 0") == 0
    composer.fill("下書き")
    composer.press("End")
    page.keyboard.down("Space")
    expect(page.get_by_role("status").filter(has_text="録音中")).to_be_visible()
    page.keyboard.press("Escape")
    page.keyboard.up("Space")
    expect(composer).to_have_value("下書き")
    assert page.evaluate("window.micStarts") == 1

    # A failed send keeps the text and the conversation; the retry doesn't make a second one
    shown(page, "実行元").select_option("fake")
    composer.fill("こんにちは")
    page.route("**/api/conversations/*/messages", lambda route: route.abort(), times=1)
    button(page, "送信").click()
    expect(page.get_by_role("alert")).to_be_visible()
    expect(composer).to_have_value("こんにちは")
    page.get_by_role("alert").get_by_role("button", name="閉じる").click()
    button(page, "送信").click()
    expect(page.get_by_text("こんにちは、世界")).to_be_visible()
    expect(tab("こんにちは")).to_have_count(1)
    assert page.evaluate("fetch('/api/conversations?include_hidden=true').then((r) => r.json()).then((l) => l.length)") == 1
    no_overflow(page)
    page.screenshot(path=str(artifacts / "chat.png"))

    # A file:// link opens the file at its line beside the chat
    page.get_by_role("link", name="main.py", exact=True).click()
    expect(current).to_contain_text("main.py")
    expect(shown(page, "パンくず")).to_contain_text("main.py")
    expect(page.locator(".cm-content")).to_contain_text("def greet")
    expect(page.locator(".cm-activeLine")).to_contain_text("return f'Hello, {name}'")
    expect(page.get_by_text("こんにちは、世界")).to_be_visible()
    assert panes(page) == ["こんにちは", "main.py"], panes(page)
    no_overflow(page)
    page.screenshot(path=str(artifacts / "split.png"))
    button(page, "分割を閉じる").last.click()
    expect(tab("main.py")).to_have_count(1)  # the tab stays
    assert panes(page) == ["こんにちは"], panes(page)

    # Project -> new chat: Code with an agent that asks before editing and before running a command
    new_tab.click()
    button(page, "app").click()
    expect(page.get_by_role("heading", name="app", exact=True)).to_be_visible()
    page.screenshot(path=str(artifacts / "project.png"))
    button(page, "新しいチャット", exact=False).last.click()
    expect(shown(page, "モード").get_by_role("radio", name="Code", exact=True)).to_be_checked()
    shown(page, "実行元").select_option("opencode_free")
    shown(page, "モデル").select_option("opencode/alpha-free")
    shown(page, "承認").select_option("ask")
    # Close the first SSE connection. Chromium reconnects to the real fake-agent run.
    page.route("**/api/runs/*/events", lambda route: route.fulfill(
        status=200, content_type="text/event-stream", body="retry: 1600\n\n"), times=1)
    shown(page, "メッセージ").fill("hello.txt を作って")
    button(page, "送信").click()
    expect(page.get_by_text("接続が切れました。再接続しています…")).to_be_visible()
    allow = button(page, "許可")
    expect(allow).to_be_visible()
    page.screenshot(path=str(artifacts / "approval-edit.png"))
    # From another tab, the sidebar's alert leads back to the waiting conversation
    tab("こんにちは").click()
    expect(allow).to_have_count(0)
    waiting = button(page, "開いて判断", exact=False)
    expect(waiting).to_be_visible(timeout=12000)
    waiting.click()
    expect(allow).to_be_visible()
    allow.click()
    expect(page.get_by_text("npm test -- --watch=false").last).to_be_visible()
    expect(allow).to_be_visible()
    page.screenshot(path=str(artifacts / "approval-command.png"))
    allow.click()
    expect(page.get_by_text("受け取った: hello.txt を作って")).to_be_visible()
    expect(allow).to_have_count(0)
    assert (project / "hello.txt").read_text() == "hi\n"
    no_overflow(page)
    page.screenshot(path=str(artifacts / "code.png"))

    # The file the agent wrote opens beside, and the browser's back button returns
    button(page, "ファイルで開く: app/hello.txt").click()
    expect(current).to_contain_text("hello.txt")
    expect(page.locator(".cm-content").filter(visible=True)).to_contain_text("hi")
    page.go_back()
    expect(current).to_contain_text("hello.txt を作って")
    page.go_forward()
    expect(current).to_contain_text("hello.txt")
    button(page, "分割を閉じる").last.click()

    # Graph: plan -> gate -> implement -> review -> gate, watched and decided in one tab
    tab("hello.txt を作って").click()
    (project / "hello.txt").unlink()  # left by the chat: the graph makes it again, as its own work
    (project / "mine.txt").write_text("not the graph's\n")
    shown(page, "app の表示").get_by_role("button", name="グラフ").click()
    page.get_by_role("radio", name="計画 → 実装 → レビュー", exact=False).click()
    shown(page, "頼むこと").fill("README を整理する")
    shown(page, "実装するモデル").select_option("opencode_free::opencode/alpha-free")
    shown(page, "レビューするモデル").select_option("reviewer::m1")
    expect(shown(page, "実地確認するモデル")).not_to_have_value("")
    shown(page, "実地確認するモデル").select_option("opencode_free::opencode/alpha-free")
    page.get_by_text("くわしい設定").filter(visible=True).click()
    expect(shown(page, "レビュー基準のファイル")).to_be_visible()
    expect(page.get_by_role("checkbox", name="作業コピーで進める", exact=False).filter(visible=True)).not_to_be_checked()
    expect(page.get_by_role("checkbox", name="完了したら変更をコミット", exact=False).filter(visible=True)).to_be_checked()
    levels = page.get_by_role("radiogroup", name="エージェントの操作").filter(visible=True)
    expect(levels.get_by_role("radio", name="編集は自動")).to_be_checked()
    page.screenshot(path=str(artifacts / "graph-new.png"), full_page=True)
    levels.scroll_into_view_if_needed()
    # What each level means is spelled out; allowed commands can be added and taken back
    rules = page.get_by_role("list", name="確認なしで許可するもの").filter(visible=True)
    shown(page, "許可するコマンドの先頭").fill("ls -la")
    button(page, "許可に追加").click()
    expect(rules).to_contain_text("ls -la")
    page.screenshot(path=str(artifacts / "graph-permissions.png"))
    button(page, "ls -la … の許可を消す").click()
    expect(rules).to_have_count(0)
    button(page, "始める").click()
    gate = page.get_by_role("region", name="実装計画の承認")
    expect(gate).to_be_visible(timeout=10000)
    expect(button(page, "計画の承認: 判断待ち")).to_be_visible()
    no_overflow(page)
    page.screenshot(path=str(artifacts / "graph-gate.png"))
    # The alert opens the run from anywhere, also after its tab was closed
    page.keyboard.press("Alt+w")
    expect(tab("グラフ")).to_have_count(0)
    alert = sidebar.get_by_role("button", name="README を整理する", exact=False)
    expect(alert).to_be_visible(timeout=10000)
    alert.click()
    gate.get_by_role("button", name="承認して続ける").click()
    hide(page, True)
    # Commands wait for an answer here, with the work so far below
    command = page.get_by_text("承認が必要です · 実装と検証 がコマンドを実行します").filter(visible=True)
    expect(command).to_be_visible(timeout=15000)
    record = page.get_by_role("list", name="作業の記録").filter(visible=True)
    expect(record.get_by_text("考え中")).to_have_count(1)
    expect(button(page, "実装と検証: 判断待ち")).to_be_visible()
    no_overflow(page)
    now = page.get_by_role("region", name="いまの動き").filter(visible=True)
    expect(now).to_contain_text("あなたの判断を待っています")
    page.screenshot(path=str(artifacts / "graph-ask.png"))
    assert notified(page, 1) == ["承認が必要です"]
    hide(page, False)
    button(page, "許可").click()
    # Another agent tries the work out: it may run commands, never edit
    expect(page.get_by_text("承認が必要です · 実地確認 がコマンドを実行します").filter(visible=True)).to_be_visible(timeout=15000)
    page.screenshot(path=str(artifacts / "graph-verify.png"))
    button(page, "許可").click()
    final = page.get_by_role("region", name="実装結果の最終確認")
    expect(final).to_be_visible(timeout=20000)
    changed = page.get_by_role("region", name="変更されたファイル").filter(visible=True)
    changed.get_by_role("button", name="hello.txt").click()
    expect(changed.get_by_text("+hi")).to_be_visible()
    button(page, "実装と検証: 完了").click()
    expect(record.get_by_text("自動で許可 1 · あなたが許可 1")).to_be_visible()
    record.get_by_role("button", name="npm test", exact=False).click()
    expect(record.get_by_text("PASS 3 tests")).to_be_visible()
    page.screenshot(path=str(artifacts / "graph-final.png"))
    button(page, "実地確認: 完了").click()
    expect(page.get_by_text("実行したコマンド: 1件").filter(visible=True)).to_be_visible()
    expect(record.get_by_text("あなたが許可 1 · 拒否 1")).to_be_visible()
    button(page, "レビュー: 完了").click()
    criteria = page.get_by_role("list", name="基準ごとの結果").filter(visible=True)
    expect(criteria.get_by_role("listitem")).to_have_count(4)
    expect(criteria).to_contain_text("確認できず")
    criteria.scroll_into_view_if_needed()
    page.screenshot(path=str(artifacts / "graph-review.png"))
    # Lines of the diff are commented on, by mouse and by keyboard; the comments outlive a failed send and a reload
    def line(number: int):
        return changed.get_by_role("button", name=f"{number}行目にコメント", exact=False)
    line(1).click()
    shown(page, "この行へのコメント").press("Escape")
    expect(line(1)).to_be_focused()
    page.keyboard.press("Enter")
    shown(page, "この行へのコメント").fill("挨拶は日本語で")
    page.screenshot(path=str(artifacts / "graph-comment.png"))
    button(page, "コメントを追加").click()
    noted = final.get_by_role("list", name="差分へのコメント")
    expect(noted).to_contain_text("hello.txt:1")
    page.set_viewport_size({"width": 390, "height": 844})
    page.wait_for_timeout(300)
    no_overflow(page)
    changed.scroll_into_view_if_needed()
    page.screenshot(path=str(artifacts / "graph-mobile.png"))
    page.set_viewport_size({"width": 1440, "height": 950})
    page.route("**/gate", lambda route: route.abort(), times=1)
    final.get_by_role("button", name="修正を指示").click()
    expect(page.get_by_text("判断を送れませんでした", exact=False).filter(visible=True)).to_be_visible()
    page.reload()
    expect(noted).to_contain_text("挨拶は日本語で")
    final.get_by_role("button", name="修正を指示").click()
    for step in ("実装と検証", "実地確認"):
        expect(page.get_by_text(f"承認が必要です · {step} がコマンドを実行します").filter(visible=True)).to_be_visible(timeout=15000)
        button(page, "許可").click()
    expect(final).to_be_visible(timeout=20000)
    expect(noted).to_have_count(0)
    button(page, "実装と検証: 完了").click()
    record.get_by_text("AI に渡した指示").last.click()
    expect(record.get_by_text("# 利用者からの修正の指示", exact=False)).to_contain_text("- hello.txt:1\n  > hi\n  挨拶は日本語で")
    # The rest of the run can be handed over: an unclear review still stops here and says why
    button(page, "権限を変更").click()
    page.get_by_role("checkbox", name="最終確認", exact=False).filter(visible=True).check()
    expect(final).to_contain_text("自動では承認しませんでした")
    hide(page, True)
    final.get_by_role("button", name="承認して続ける").click()
    expect(page.get_by_role("status").filter(has_text="完了", visible=True)).to_be_visible(timeout=10000)
    assert notified(page, 1) == ["グラフが完了しました"]
    committed = page.get_by_role("region", name="コミットの結果").filter(visible=True)
    expect(committed).to_contain_text("README を整理する")
    names = subprocess.run(["git", "-C", str(project), "show", "--name-only", "--format="], check=True, capture_output=True, text=True).stdout.split()
    assert names == [".deleted-sessions", "hello.txt"], names  # the stand-in keeps a log there; mine.txt is not the graph's
    expect(committed).to_contain_text("2 ファイル")
    committed.scroll_into_view_if_needed()
    page.screenshot(path=str(artifacts / "graph-commit.png"))
    hide(page, False)
    page.keyboard.press("Alt+w")
    expect(tab("グラフ")).to_have_count(0)
    page.evaluate("window.notified.at(-1)[3].onclick()")  # opens the run again
    expect(page.get_by_role("status").filter(has_text="完了", visible=True)).to_be_visible(timeout=10000)
    expect(now).to_have_count(0)
    page.once("dialog", lambda dialog: dialog.accept())
    button(page, "削除").click()
    expect(page.get_by_role("heading", name="作業をまとめて任せる").filter(visible=True)).to_be_visible()
    expect(page.get_by_role("complementary", name="これまでの実行").filter(visible=True).get_by_role("listitem")).to_have_count(0)

    # Research: split, looked into at the same time, one report; nothing to permit
    page.get_by_role("radio", name="分担して調査").filter(visible=True).click()
    shown(page, "頼むこと").fill("このプロジェクトの構成を調べる")
    shown(page, "分担とまとめをするモデル").select_option("researcher::m1")
    shown(page, "調査するモデル").select_option("researcher::m1")
    expect(page.get_by_role("radiogroup", name="エージェントの操作").filter(visible=True)).to_have_count(0)
    page.screenshot(path=str(artifacts / "graph-research-new.png"))
    button(page, "始める").click()
    report = page.get_by_role("region", name="調査の報告").filter(visible=True)
    expect(report).to_contain_text("入口は main.py です", timeout=15000)
    button(page, "調査: 完了").click()
    expect(record.get_by_role("button", name="Fake researcher", exact=False)).to_have_text([re.compile("1. 入口"), re.compile("2. テスト"), re.compile("3. 依存")])
    no_overflow(page)
    page.screenshot(path=str(artifacts / "graph-research.png"))
    page.once("dialog", lambda dialog: dialog.accept())
    button(page, "削除").click()
    expect(page.get_by_role("heading", name="作業をまとめて任せる").filter(visible=True)).to_be_visible()

    # The same conversation at phone width, after a reload that first can't reach the server
    tab("hello.txt を作って").click()
    page.set_viewport_size({"width": 390, "height": 844})
    page.route("**/api/auth/me", lambda route: route.abort(), times=1)
    page.reload()
    page.get_by_role("button", name="再接続").click()
    expect(page.get_by_text("受け取った: hello.txt を作って")).to_be_visible()
    page.wait_for_timeout(350)  # let the sidebar transition settle
    no_overflow(page)
    page.screenshot(path=str(artifacts / "code-mobile.png"))
    page.set_viewport_size({"width": 1440, "height": 950})

    # Chat with Antigravity (agy): model + effort selection, quota meter, per-message token usage, and Accounts card
    page.keyboard.press("Alt+n")
    button(page, "プロジェクトなしで新しいチャット", exact=False).click()
    shown(page, "実行元").select_option("agy")
    shown(page, "モデル").select_option("gemini-4-neon")
    shown(page, "思考の深さ").select_option("xhigh")
    expect(page.get_by_text("Gemini 5時間", exact=True).filter(visible=True)).to_be_visible()
    expect(page.get_by_text("10%", exact=True).filter(visible=True)).to_be_visible()
    shown(page, "メッセージ").fill("agy のテスト")
    button(page, "送信").click()
    expect(page.get_by_text("ok:gemini-4-neon:xhigh")).to_be_visible()
    expect(page.get_by_text("入力 4,000 · 出力 120 · キャッシュ 1,500 · 推論 201 · 文脈 1% / 1049k")).to_be_visible()
    expect(page.get_by_text("15%", exact=True).filter(visible=True)).to_be_visible()
    no_overflow(page)
    page.screenshot(path=str(artifacts / "agy-desktop.png"))
    page.set_viewport_size({"width": 390, "height": 844})
    page.wait_for_timeout(350)
    no_overflow(page)
    page.screenshot(path=str(artifacts / "agy-mobile.png"))
    # On a phone the buttons and the token usage fold away; the choice survives a reload, and a PC never folds
    tokens = page.get_by_text("入力 4,000 · 出力 120", exact=False).filter(visible=True)
    quota = page.get_by_text("Gemini 5時間", exact=True).filter(visible=True)
    around = [shown(page, "この会話の設定"), button(page, "ファイルを添付"), tokens, quota]
    shown(page, "メッセージ").fill("書きかけ")
    button(page, "ボタンと使用量を隠す").click()
    for part in around:
        expect(part).to_have_count(0)
    expect(shown(page, "メッセージ")).to_have_value("書きかけ")
    expect(button(page, "送信")).to_be_enabled()
    page.reload()
    expect(button(page, "ボタンと使用量を表示")).to_be_visible()
    expect(shown(page, "メッセージ")).to_have_value("書きかけ")
    expect(tokens).to_have_count(0)
    no_overflow(page)
    page.screenshot(path=str(artifacts / "chat-folded-mobile.png"))
    page.set_viewport_size({"width": 1440, "height": 950})
    for part in around:
        expect(part).to_be_visible()
    expect(button(page, "ボタンと使用量を表示")).to_have_count(0)
    page.set_viewport_size({"width": 390, "height": 844})
    button(page, "ボタンと使用量を表示").click()
    for part in around:
        expect(part).to_be_visible()
    shown(page, "メッセージ").fill("")
    page.set_viewport_size({"width": 1440, "height": 950})
    button(page, "設定メニュー").click()
    page.get_by_role("menuitem", name="設定", exact=True).click()
    dialog = page.get_by_role("dialog")
    expect(dialog.get_by_role("heading", name="Antigravity（agy）")).to_be_visible()
    expect(dialog.get_by_text("Google AI Pro", exact=True)).to_be_visible()
    page.screenshot(path=str(artifacts / "settings-accounts.png"))
    dialog.get_by_role("button", name="閉じる").click()
    # Switching between conversations shows each one intact
    tab("こんにちは").click()
    expect(page.get_by_text("こんにちは、世界")).to_be_visible()
    tab("agy のテスト").click()
    expect(page.get_by_text("ok:gemini-4-neon:xhigh")).to_be_visible()

    # Reading just above the bottom must survive a background inbox update.
    new_tab.click()
    button(page, "プロジェクトなしで新しいチャット", exact=False).click()
    shown(page, "実行元").select_option("fake")
    shown(page, "メッセージ").fill("スクロール確認\n" * 60)
    button(page, "送信").click()
    expect(page.get_by_text("こんにちは、世界").filter(visible=True)).to_be_visible()
    expect(button(page, "停止")).to_have_count(0)  # the reply is finished
    history = page.locator("main > .overflow-y-auto").filter(visible=True)
    gap = "el => el.scrollHeight - el.clientHeight - el.scrollTop"
    assert history.evaluate("el => el.scrollTop > 40") and history.evaluate(gap) == 0
    history.evaluate("el => el.scrollTop -= 40")
    page.route("**/api/inbox", lambda route: route.fulfill(json={
        "approvals": [{"request_id": "probe", "conversation_id": "other", "conversation_title": "別の承認依頼"}],
        "working": [],
    }), times=1)
    expect(button(page, "別の承認依頼", exact=False)).to_be_visible(timeout=10000)
    assert history.evaluate(gap) == 40, "inbox poll moved the conversation"
    # ... and so must a look at another tab
    tab("agy のテスト").click()
    tab("スクロール確認").click()
    assert history.evaluate(gap) == 40, "switching tabs moved the conversation"


def routing_steps(page, base: str, artifacts: Path, project: Path) -> None:
    """The automatic routing: its settings, a chat, a switch to another model, Code with approvals, and a graph."""
    from playwright.sync_api import expect

    sidebar, tabs, tab = sign_in(page, base)
    phone, desktop = {"width": 390, "height": 844}, {"width": 1440, "height": 950}
    new_tab = tabs.get_by_role("button", name="新しいタブ", exact=True).last
    dialog = page.get_by_role("dialog", name="設定", exact=True)
    choose = lambda tier, executor, model="m1": shown(page, f"{tier}のモデル").select_option(f'["{executor}","{model}"]')  # noqa: E731

    # Settings: what is chosen is saved at once and still there after a reload
    def open_settings() -> None:
        button(page, "設定メニュー").click()
        page.get_by_role("menuitem", name="設定", exact=True).click()
        dialog.get_by_role("button", name="ルーティング・費用", exact=True).click()
        expect(dialog.get_by_role("radio", name="バランス", exact=False)).to_be_visible()

    expect(button(page, "app")).to_be_visible()
    open_settings()
    expect(dialog.get_by_role("radio", name="バランス", exact=False)).to_be_checked()
    choose("軽量", "researcher")
    expect(shown(page, "軽量のモデル")).to_have_value('["researcher","m1"]')
    choose("標準", "busy")
    expect(shown(page, "標準のモデル")).to_have_value('["busy","m1"]')
    limit = shown(page, "1回の実行の費用の上限")
    with page.expect_response("**/api/settings/routing"):
        limit.fill("0.5")
        limit.press("Enter")
    with page.expect_response("**/api/settings/routing"):
        shown(page, "OpenRouter の提供元の選び方").select_option("price")
    page.screenshot(path=str(artifacts / "routing-settings.png"))
    page.reload()
    open_settings()
    expect(limit).to_have_value("0.5")
    expect(shown(page, "標準のモデル")).to_have_value('["busy","m1"]')
    page.set_viewport_size(phone)
    page.wait_for_timeout(300)
    no_overflow(page)
    assert dialog.evaluate("el => el.scrollWidth <= el.clientWidth"), "settings clipped"
    page.screenshot(path=str(artifacts / "routing-settings-mobile.png"))
    shown(page, "OpenRouter の入力の単価の上限").scroll_into_view_if_needed()
    page.screenshot(path=str(artifacts / "routing-settings-mobile-2.png"))
    page.set_viewport_size(desktop)
    dialog.get_by_role("button", name="閉じる").click()

    # A chat: a failed send can be tried again, and the reply says which model it was and why
    button(page, "プロジェクトなしで新しいチャット", exact=False).click()
    shown(page, "実行元").select_option("router")
    expect(shown(page, "ルーティングの方針")).to_have_value("balanced")
    composer, why = shown(page, "メッセージ"), page.get_by_label("ルーティングの理由").filter(visible=True)
    composer.fill("こんにちは")
    page.route("**/api/conversations/*/messages", lambda route: route.abort(), times=1)
    button(page, "送信").click()
    expect(page.get_by_role("alert")).to_be_visible()
    expect(composer).to_have_value("こんにちは")
    page.get_by_role("alert").get_by_role("button", name="閉じる").click()
    button(page, "送信").click()
    expect(page.get_by_text("入口は main.py です").filter(visible=True)).to_be_visible()
    expect(why).to_contain_text("バランス · 軽量向けの内容 · 設定で指定したモデル")
    expect(page.get_by_text("約$0.0012").filter(visible=True)).to_be_visible()
    # The model for harder work is over its limit: another one answers, and it says so
    composer.fill("この関数を直して")
    button(page, "送信").click()
    expect(why).to_have_count(2)
    expect(why.last).to_contain_text("混雑・上限のため切り替え", timeout=10000)
    # The next in the order is a subscription's CLI: it gets the conversation so far, and the reply names it
    expect(page.get_by_text("ok:gemini-4-neon", exact=False).filter(visible=True)).to_be_visible()
    expect(page.get_by_text("Antigravity（agy） に引き継ぎ（発言2件）", exact=False).filter(visible=True)).to_be_visible()
    expect(page.get_by_text("· Antigravity（", exact=False).filter(visible=True).first).to_be_visible()
    expect(shown(page, "実行元")).to_have_value("router")
    page.screenshot(path=str(artifacts / "routing-chat.png"))
    page.set_viewport_size(phone)
    page.wait_for_timeout(350)
    no_overflow(page)
    page.screenshot(path=str(artifacts / "routing-chat-mobile.png"))
    page.set_viewport_size(desktop)

    # Code: the choice survives a lost connection and an approval, and other tabs in between
    page.evaluate("""fetch('/api/settings/routing', { method: 'PUT', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ tiers: { light: { provider: 'researcher', model: 'm1' }, heavy: { provider: 'researcher', model: 'm1' },
        standard: { provider: 'opencode_free', model: 'opencode/alpha-free' } } }) }).then((r) => { if (!r.ok) throw Error(r.status) })""")
    page.reload()
    new_tab.click()
    button(page, "app").click()
    button(page, "新しいチャット", exact=False).last.click()
    shown(page, "実行元").select_option("router")
    shown(page, "承認").select_option("ask")
    page.route("**/api/runs/*/events", lambda route: route.fulfill(
        status=200, content_type="text/event-stream", body="retry: 1600\n\n"), times=1)
    composer.fill("hello.txt を作って")
    button(page, "送信").click()
    expect(page.get_by_text("接続が切れました。再接続しています…")).to_be_visible()
    allow = button(page, "許可")
    expect(allow).to_be_visible()
    expect(why).to_contain_text("標準向けの内容")
    page.screenshot(path=str(artifacts / "routing-approval.png"))
    tab("こんにちは").click()
    expect(allow).to_have_count(0)
    expect(why).to_have_count(2)
    tab("hello.txt を作って").click()
    allow.click()
    expect(page.get_by_text("npm test -- --watch=false").last).to_be_visible()
    allow.click()
    expect(page.get_by_text("受け取った: hello.txt を作って")).to_be_visible()
    expect(why).to_have_count(1)
    assert (project / "hello.txt").read_text() == "hi\n"
    expect(shown(page, "実行元")).to_have_value("router")

    # Graphs: the checks follow the author to the routing; a run shows model, reason and what it cost in all
    shown(page, "app の表示").get_by_role("button", name="グラフ").click()
    page.get_by_role("radio", name="計画 → 実装 → レビュー", exact=False).click()
    shown(page, "実装するモデル").select_option("router::balanced")
    for role in ("計画する", "実地確認する", "レビューする"):
        expect(shown(page, f"{role}モデル")).to_have_value("router::balanced")
    expect(page.get_by_text("実地確認とレビューには実装と別のモデルを使います", exact=False).filter(visible=True)).to_be_visible()
    page.screenshot(path=str(artifacts / "routing-graph-new.png"))
    page.get_by_role("radio", name="分担して調査").filter(visible=True).click()
    shown(page, "頼むこと").fill("このプロジェクトの構成を調べる")
    expect(shown(page, "調査するモデル")).to_have_value("router::balanced")
    button(page, "始める").click()
    expect(page.get_by_role("region", name="調査の報告").filter(visible=True)).to_contain_text("入口は main.py です", timeout=15000)
    summary = page.get_by_label("使うものと場所").filter(visible=True)
    expect(summary).to_contain_text("調査: 自動ルーティング（バランス）")
    expect(summary).to_contain_text("費用の合計: 約$0.0060")  # split, three parts, the report
    button(page, "調査: 完了").click()
    expect(why.first).to_contain_text("軽量向けの作業")
    no_overflow(page)
    page.screenshot(path=str(artifacts / "routing-graph.png"))
    page.set_viewport_size(phone)
    page.wait_for_timeout(350)
    no_overflow(page)
    page.screenshot(path=str(artifacts / "routing-graph-mobile.png"))


def file_steps(page, base: str, artifacts: Path, project: Path) -> None:
    """Search, files, slides, handwriting, commands, shell, changes, spaces, dragging and phone gestures."""
    from playwright.sync_api import expect

    sidebar, tabs, tab = sign_in(page, base)
    current = tabs.locator('[aria-current="page"]')
    (project / "hello.txt").write_text("hi\n")
    button(page, "プロジェクトなしで新しいチャット", exact=False).click()
    shown(page, "実行元").select_option("fake")
    shown(page, "メッセージ").fill("短い相談")
    button(page, "送信").click()
    expect(page.get_by_text("こんにちは、世界")).to_be_visible()
    expect(tab("短い相談")).to_have_count(1)

    # Search (Ctrl+K) -> the project -> its files
    page.keyboard.press("Control+k")
    finder = page.get_by_role("dialog", name="検索・移動")
    expect(finder.get_by_role("combobox")).to_be_focused()
    page.screenshot(path=str(artifacts / "finder.png"))
    page.keyboard.type("app")
    finder.get_by_role("option", name="app main").click()
    button(page, "ファイル").click()

    # Code editor + breadcrumb + outline + asking about a part in a new chat beside it
    tree = page.get_by_role("complementary", name="ファイル一覧").filter(visible=True)
    tree.get_by_role("button", name="README.md", exact=True).click()
    tree.get_by_role("button", name="main.py", exact=True).click()
    expect(shown(page, "パンくず")).to_contain_text("main.py")
    # Back and forward belong to the tab
    button(page, "このタブで戻る").click()
    expect(shown(page, "パンくず")).to_contain_text("README.md")
    button(page, "このタブで進む").click()
    expect(shown(page, "パンくず")).to_contain_text("main.py")
    expect(button(page, "このタブで進む")).to_be_disabled()
    page.get_by_role("tab", name="目次").filter(visible=True).click()
    expect(button(page, "def greet", exact=False)).to_be_visible()
    button(page, "AIに聞く", exact=False).click()
    context = shown(page, "一緒に送る内容")
    expect(context).to_contain_text("main.py")
    assert panes(page) == ["main.py", "新しいチャット"], panes(page)
    page.screenshot(path=str(artifacts / "ask-ai.png"))
    shown(page, "モード").get_by_role("radio", name="Chat", exact=True).click()
    shown(page, "実行元").select_option("fake")
    context.get_by_role("button", name="この範囲を説明").click()
    expect(page.get_by_text("対象ファイル:", exact=False).filter(visible=True).first).to_be_visible()
    expect(context).to_have_count(0)
    page.keyboard.press("Alt+w")
    tab("main.py").click()

    # Unsaved edits: closing the tab asks first
    page.locator(".cm-content").filter(visible=True).click()
    page.keyboard.type("# edit")
    expect(current.get_by_label("未保存")).to_be_visible()
    page.once("dialog", lambda dialog: dialog.dismiss())
    page.keyboard.press("Alt+w")
    expect(current).to_contain_text("main.py")
    page.once("dialog", lambda dialog: dialog.accept())
    page.keyboard.press("Alt+w")
    expect(tab("main.py")).to_have_count(0)
    assert "# edit" not in (project / "main.py").read_text()
    # A closed tab comes back
    page.get_by_role("status").get_by_role("button", name="元に戻す").click()
    expect(tab("main.py")).to_have_count(1)
    expect(current).to_contain_text("main.py")
    # One pane fills the window, and the split is there again afterwards
    page.keyboard.press("Alt+s")
    assert len(panes(page)) == 2, panes(page)
    tab("main.py").click()
    button(page, "全画面").first.click()
    assert panes(page) == ["main.py"], panes(page)
    expect(sidebar).to_be_hidden()
    page.screenshot(path=str(artifacts / "zoomed.png"))
    button(page, "全画面をやめる").click()
    expect(sidebar).to_be_visible()
    assert len(panes(page)) == 2, panes(page)
    page.keyboard.press("Alt+z")
    assert panes(page) == ["main.py"], panes(page)
    # The same screen in another tab
    button(page, "画面の操作").click()
    page.get_by_role("menuitem", name="新しいタブに複製").click()
    expect(tab("main.py")).to_have_count(2)
    page.keyboard.press("Alt+w")
    expect(tab("main.py")).to_have_count(1)

    # Several files at once: chosen with Shift, moved into a folder (typed or dropped), and taken back
    (project / "box" / "inner").mkdir(parents=True)
    for name in ("pick1.txt", "pick2.txt", "pick3.txt", "box/inner/deep.txt"):
        (project / name).write_text(name)
    button(page, "ファイル一覧を更新").click()
    page.get_by_role("tab", name="ファイル").filter(visible=True).click()
    button(page, "選択").click()
    check_box = lambda name: tree.get_by_role("checkbox", name=f"{name} を選択")  # noqa: E731
    check_box("pick1.txt").click()
    check_box("pick3.txt").click(modifiers=["Shift"])
    expect(tree.get_by_text("3件を選択")).to_be_visible()
    page.screenshot(path=str(artifacts / "files-selected.png"))
    button(page, "選択した項目を移動").click()
    page.locator("#docs-path").filter(visible=True).fill("box")
    page.keyboard.press("Enter")
    toast = page.get_by_role("status").filter(has_text="3件を移動しました")
    expect(toast).to_be_visible()
    assert sorted(item.name for item in (project / "box").iterdir()) == ["inner", "pick1.txt", "pick2.txt", "pick3.txt"]
    toast.get_by_role("button", name="元に戻す").click()
    expect(page.get_by_text("元に戻しました")).to_be_visible()
    assert (project / "pick2.txt").is_file() and not (project / "box" / "pick2.txt").exists()
    tree.get_by_role("button", name="pick1.txt", exact=True).drag_to(tree.get_by_role("button", name="box", exact=True))
    expect(page.get_by_text("「pick1.txt」を移動しました")).to_be_visible()
    assert (project / "box" / "pick1.txt").is_file()
    # A file beside the current one, from the menu of its row
    tree.get_by_role("button", name="pick2.txt", exact=True).click(button="right")
    page.screenshot(path=str(artifacts / "file-menu.png"))
    page.get_by_role("menuitem", name="横に並べて開く").click()
    assert panes(page) == ["main.py", "pick2.txt"], panes(page)
    page.keyboard.press("Alt+w")
    # Several deleted together after one question
    check_box("pick2.txt").click()
    check_box("pick3.txt").click()
    page.once("dialog", lambda dialog: dialog.accept())
    button(page, "選択した項目を削除").click()
    expect(tree.get_by_role("button", name="pick3.txt", exact=True)).to_have_count(0)
    assert not (project / "pick2.txt").exists() and not (project / "pick3.txt").exists()
    # Open folders stay open in other tabs and after a reload
    tree.get_by_role("button", name="box", exact=True).click()
    tree.get_by_role("button", name="inner", exact=True).click()
    expect(tree.get_by_role("button", name="deep.txt", exact=True)).to_be_visible()
    tab("短い相談").click()
    page.reload()
    tab("main.py").click()
    expect(tree.get_by_role("button", name="deep.txt", exact=True)).to_be_visible()
    page.keyboard.press("Alt+w")

    # PDF viewer (simple toolbar without zoom slider) + annotations + 1-page AI handoff
    page.keyboard.press("Alt+n")
    button(page, "app").click()
    button(page, "ファイル").click()
    tree.get_by_role("button", name="sample.pdf", exact=True).click()
    expect(button(page, "1頁をAIへ")).to_be_visible()
    expect(page.get_by_label("PDF拡大率", exact=True)).to_have_count(0)
    button(page, "注釈").click()
    expect(button(page, "蛍光ペン")).to_be_visible()
    page.screenshot(path=str(artifacts / "pdf-viewer.png"))

    # Slide presenter + audience window two-way page navigation
    tree.get_by_role("button", name="deck.md", exact=True).click()
    button(page, "発表").click()
    presenter = page.get_by_role("dialog", name="発表者ビュー")
    expect(presenter.locator("footer")).to_contain_text("1 / 2")
    with page.expect_popup() as popup:
        presenter.get_by_role("button", name="投影用の画面を開く").click()
    audience = popup.value
    expect(audience.locator(".marpit h1")).to_have_text("スライド1")
    # Turn page directly from the audience screen (button) -> syncs back to Presenter
    audience.get_by_role("button", name="次のスライド", exact=True).click()
    expect(audience.locator(".marpit h2")).to_have_text("スライド2")
    expect(presenter.locator("footer")).to_contain_text("2 / 2")
    expect(presenter.get_by_label("発表者ノート", exact=True)).to_contain_text("発表メモ")
    audience.mouse.move(100, 680)
    audience.wait_for_timeout(150)
    audience.screenshot(path=str(artifacts / "audience.png"))
    # Turn page back via keyboard in audience screen -> syncs back to Presenter
    audience.keyboard.press("ArrowLeft")
    expect(audience.locator(".marpit h1")).to_have_text("スライド1")
    expect(presenter.locator("footer")).to_contain_text("1 / 2")
    audience.close()
    presenter.get_by_role("button", name="発表者ビューを閉じる").click()

    # Handwritten note (.ink.svg) without zoom/width sliders
    button(page, "新しい手書きノート").click()
    canvas = shown(page, "手書きキャンバス")
    expect(canvas).to_be_visible()
    shown(page, "線の太さ").select_option("6")
    expect(page.get_by_label("キャンバスの拡大率", exact=True)).to_have_count(0)
    box = canvas.bounding_box()
    assert box is not None
    page.mouse.move(box["x"] + 80, box["y"] + 80)
    page.mouse.down()
    page.mouse.move(box["x"] + 220, box["y"] + 160)
    page.mouse.up()
    button(page, "保存").click()
    expect(page.get_by_label("未保存", exact=True)).to_have_count(0)
    page.screenshot(path=str(artifacts / "ink-note.png"))

    # Commands (0-token execution), a shell, and the changes with their diff
    views = shown(page, "app の表示")
    views.get_by_role("button", name="コマンド").click()
    button(page, "実行").last.click()
    expect(page.get_by_text("SMOKE_SCRIPT_OK")).to_be_visible()
    views.get_by_role("button", name="端末").click()
    button(page, "新しいシェル").first.click()
    expect(page.get_by_role("status").filter(has_text="接続中", visible=True)).to_be_visible()
    views.get_by_role("button", name="変更").click()
    expect(button(page, "すべてステージ")).to_be_visible()
    button(page, "hello.txt").click()
    expect(page.get_by_role("region", name="差分").filter(visible=True)).to_contain_text("+hi")
    page.screenshot(path=str(artifacts / "changes.png"))

    # Spaces: add one, name it, move a tab there; the server keeps them for other devices
    count = tabs.locator("li").count()
    button(page, "スペースを追加").click()
    name = shown(page, "スペースの名前")
    name.fill("研究")
    name.press("Enter")
    expect(sidebar.get_by_role("heading", name="研究")).to_be_visible()
    button(page, "スペース: マイスペース").click()
    expect(tabs.locator("li")).to_have_count(count)
    tab("変更").click(button="right")
    page.get_by_role("menuitem", name="「研究」へ移す").click()
    expect(tabs.locator("li")).to_have_count(count - 1)
    button(page, "スペース: 研究").click()
    expect(tab("変更")).to_have_count(1)
    # A tab can be named; Escape leaves it alone and an empty name gives the automatic one back
    for typed, key, result in (("見直し", "Enter", "見直し"), ("やめる", "Escape", "見直し"), ("", "Enter", "変更")):
        (tab("見直し") if tab("見直し").count() else tab("変更")).click(button="right")
        page.get_by_role("menuitem", name="名前を変更").click()
        shown(page, "タブの名前").fill(typed)
        page.keyboard.press(key)
        expect(tab(result)).to_have_count(1)
    # Drag a tab to the right edge of the pane: both are on the screen
    tab("新しいタブ").first.click()
    source = tab("変更").bounding_box()
    page.mouse.move(source["x"] + 40, source["y"] + 10)
    page.mouse.down()
    page.mouse.move(700, 400, steps=6)
    page.mouse.move(1400, 420, steps=6)
    page.screenshot(path=str(artifacts / "drag-split.png"))
    page.mouse.up()
    expect(page.get_by_role("separator", name="分割の幅")).to_be_visible()
    assert panes(page) == ["新しいタブ", "変更"], panes(page)
    page.wait_for_timeout(1200)  # saved a moment after the last change
    saved = page.evaluate("fetch('/api/spaces').then((r) => r.json())")
    assert [item["name"] for item in saved["spaces"]] == ["マイスペース", "研究"], saved
    page.reload()
    expect(sidebar.get_by_role("heading", name="研究")).to_be_visible()
    assert panes(page) == ["新しいタブ", "変更"], panes(page)

    # The split is also in the sidebar, and can be changed there
    split = sidebar.get_by_role("region", name="分割")
    expect(split.locator("[data-split]")).to_have_count(2)
    split.get_by_role("button", name="分割の画面「変更」の下に分割").click()
    expect(split.locator("[data-split]")).to_have_count(3)
    assert len(panes(page)) == 3, panes(page)
    page.screenshot(path=str(artifacts / "split-sidebar.png"))
    split.get_by_role("button", name="分割をすべて解除").click()
    expect(split).to_have_count(0)
    assert len(panes(page)) == 1, panes(page)
    button(page, "配置を元に戻す").click()
    expect(split.locator("[data-split]")).to_have_count(3)
    split.get_by_role("button", name="「変更」を分割から外す").click()
    expect(split.locator("[data-split]")).to_have_count(2)
    split.get_by_role("button", name="分割をすべて解除").click()

    # Folders of tabs: made from a tab, filled by dragging, closed, reloaded, dissolved
    tab("変更").click(button="right")
    page.get_by_role("menuitem", name="新しいフォルダに入れる").click()
    shown(page, "フォルダの名前").fill("調査")
    page.keyboard.press("Enter")
    folder = tabs.locator("li", has=page.get_by_role("button", name="フォルダ「調査」（", exact=False)).first
    expect(folder.locator("li")).to_have_count(1)
    header = page.get_by_role("button", name="フォルダ「調査」（", exact=False)
    tab("新しいタブ").first.drag_to(header)
    expect(folder.locator("li")).to_have_count(2)
    page.screenshot(path=str(artifacts / "folder.png"))
    tab("変更").click()
    header.click()  # closed: only the tab on the screen is left in the list
    expect(folder.locator("li")).to_have_count(1)
    page.wait_for_timeout(1200)
    page.reload()
    expect(folder.locator("li")).to_have_count(1)
    header.click()
    expect(folder.locator("li")).to_have_count(2)
    folder.locator("li").first.click(button="right")
    page.get_by_role("menuitem", name="フォルダから出す").click()
    expect(folder.locator("li")).to_have_count(1)
    header.click(button="right")
    page.get_by_role("menuitem", name="フォルダを解除（タブは残す）").click()
    expect(folder).to_have_count(0)
    expect(tab("変更")).to_have_count(1)

    # Spaces change places by dragging or from the menu
    dots = sidebar.get_by_role("group", name="スペース").locator("button[aria-pressed]")
    names = "els => els.map((el) => el.title)"
    assert dots.evaluate_all(names) == ["マイスペース", "研究"]
    dots.nth(1).drag_to(dots.nth(0), target_position={"x": 4, "y": 16})
    expect(dots.first).to_have_attribute("title", "研究")
    dots.nth(0).click(button="right")
    page.get_by_role("menuitem", name="右へ移動").click()
    expect(dots.first).to_have_attribute("title", "マイスペース")

    # Phone width: tab list, and swiping between tabs but never on the handwriting canvas
    button(page, "スペース: マイスペース").click()
    ink = tab("note-")
    ink.click()
    page.set_viewport_size({"width": 390, "height": 844})
    page.wait_for_timeout(300)
    expect(canvas).to_be_visible()
    no_overflow(page)
    page.screenshot(path=str(artifacts / "ink-mobile.png"))
    before = page.evaluate("location.hash")
    swipe(page, '[aria-label="手書きキャンバス"]', 280, 80)
    assert page.evaluate("location.hash") == before, "swiping on the canvas changed the tab"
    button(page, "タブ（", exact=False).click()
    page.wait_for_timeout(300)
    page.screenshot(path=str(artifacts / "tabs-mobile.png"))
    tab("短い相談").click()
    reply = page.get_by_text("こんにちは、世界").filter(visible=True)
    expect(reply).to_be_visible()
    swipe(page, "main", 300, 100)
    expect(reply).to_have_count(0)
    swipe(page, "main", 100, 300)
    expect(reply).to_be_visible()
    no_overflow(page)


def check(name: str, steps, base: str, artifacts: Path, project: Path) -> None:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 950})
        page.set_default_timeout(10000)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        try:
            steps(page, base, artifacts, project)
        except Exception:
            page.screenshot(path=str(artifacts / f"failure-{name}.png"))
            raise
        assert not errors, errors
        browser.close()


def run_part(name: str, steps, artifacts: Path, dist: Path) -> None:
    """One part of the test with its own server and data, so the parts can run at the same time."""
    with tempfile.TemporaryDirectory(prefix="omni-smoke-") as temporary:
        folder = Path(temporary)
        project = folder / "projects" / "app"
        project.mkdir(parents=True)
        (project / "README.md").write_text("# app\n")
        (project / "deck.md").write_text("---\nmarp: true\n---\n\n# スライド1\n\n---\n\n## スライド2\n\n<!-- 発表メモ -->\n")
        (project / "main.py").write_text("def greet(name: str) -> str:\n    return f'Hello, {name}'\n")
        (project / "scripts").mkdir()
        (project / "scripts" / "check.sh").write_text("#!/usr/bin/env bash\necho SMOKE_SCRIPT_OK\n")
        (project / "sample.pdf").write_bytes(
            b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
            b"2 0 obj<</Type/Pages/Count 1/Kids[3 0 R]>>endobj\n"
            b"3 0 obj<</Type/Page/MediaBox[0 0 200 100]/Parent 2 0 R/Resources<</Font<</F1 4 0 R>>>>/Contents 5 0 R>>endobj\n"
            b"4 0 obj<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>endobj\n"
            b"5 0 obj<</Length 44>>stream\nBT /F1 12 Tf 20 50 Td (Hello Page One) Tj ET\nendstream\nendobj\n"
            b"xref\n0 6\n0000000000 65535 f \n0000000009 00000 n \n0000000056 00000 n \n0000000111 00000 n \n0000000229 00000 n \n0000000297 00000 n \n"
            b"trailer<</Size 6/Root 1 0 R>>\nstartxref\n391\n%%EOF\n"
        )
        git = ["git", "-C", str(project), "-c", "user.name=Test", "-c", "user.email=test@example.invalid"]
        subprocess.run([*git, "init", "-q", "-b", "main"], check=True)
        subprocess.run([*git, "add", "."], check=True)
        subprocess.run([*git, "commit", "-q", "-m", "Initial"], check=True)
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        base = f"http://127.0.0.1:{port}"
        env = {key: value for key, value in os.environ.items() if not key.startswith("OMNI_")}
        with (artifacts / f"server-{name}.log").open("w") as log:
            server = subprocess.Popen(
                ["uv", "run", "--locked", "python", str(Path(__file__).resolve()), "--serve", str(folder), str(port), str(dist)],
                cwd=ROOT, env=env, stdout=log, stderr=log,
            )
            try:
                for _ in range(150):
                    if server.poll() is not None:
                        raise RuntimeError(f"Test server stopped: see {artifacts / 'server.log'}")
                    try:
                        with urllib.request.urlopen(base + "/api/health", timeout=1):
                            break
                    except OSError:
                        time.sleep(0.1)
                else:
                    raise RuntimeError("Test server did not start")
                check(name, steps, base, artifacts, project)
            finally:
                server.terminate()
                try:
                    server.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait()



def main() -> None:
    if len(sys.argv) > 1 and sys.argv[1] == "--serve":
        serve(Path(sys.argv[2]), int(sys.argv[3]), Path(sys.argv[4]))
        return
    args = sys.argv[1:]
    dist = ROOT / "web" / "dist"
    if "--dist" in args:
        index = args.index("--dist")
        dist = Path(args[index + 1]).resolve()
        del args[index:index + 2]
    if not (dist / "index.html").is_file():
        raise SystemExit(f"No built web app at {dist}: run scripts/check --ui, or build web/ first")
    artifacts = Path(args[0] if args else "/tmp/omni-smoke").resolve()
    artifacts.mkdir(parents=True, exist_ok=True)
    for old in artifacts.glob("failure*.png"):
        old.unlink()
    with ThreadPoolExecutor() as pool:
        parts = {name: pool.submit(run_part, name, steps, artifacts, dist) for name, steps in (("work", work_steps), ("files", file_steps), ("routing", routing_steps))}
    failed = [name for name, part in parts.items() if part.exception()]
    for name in failed:
        print(f"--- {name}: see failure-{name}.png and server-{name}.log")
        traceback.print_exception(parts[name].exception())
    if failed:
        raise SystemExit(1)
    print(f"PASS: tabs, spaces, split panes, chat, code approvals, graph, routing, files, reload, phone width; screenshots in {artifacts}")


if __name__ == "__main__":
    main()
