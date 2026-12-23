"""Browser smoke test for Chat, Code and approvals (requires Chromium for Playwright and a built web app).

scripts/check --ui runs it with a fresh build; by hand:
uvx --with playwright==1.56.0 python tests/browser_smoke.py /tmp/omni-smoke [--dist web/dist]

Uses a disposable app whose only executors are a fake API model and a fake OpenCode (tests/fake_acp_agent.py);
never connects to the user's server or any real service. Screenshots of PC and phone widths go to the folder,
and failure.png shows the page when a step fails.
"""

from pathlib import Path
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
FAKE_AGENT = ROOT / "tests" / "fake_acp_agent.py"


def serve(folder: Path, port: int, dist: Path) -> None:
    sys.path.insert(0, str(ROOT))
    import uvicorn
    from omniws.agents.agy import AgyAgent
    from omniws.agents.opencode import OpenCodeAgent
    from omniws.config import Settings
    from omniws.main import create_app
    from omniws.providers.registry import Registry
    from tests.conftest import FakeProvider
    from tests.test_agy import fake_agy_executable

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
    )})
    agents = {
        "opencode": OpenCodeAgent(settings, registry, executable=str(executable)),
        "agy": AgyAgent(settings, executable=agy_exec),
    }
    app = create_app(settings, web_dist=dist, registry=registry, agents=agents)
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


def shown(page, label: str):
    """The visible control with that label (the phone layout keeps hidden copies of some)."""
    return page.get_by_label(label, exact=True).filter(visible=True)


def no_overflow(page) -> None:
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), "horizontal overflow"
    assert page.evaluate("""() => {
      const visibleMain = [...document.querySelectorAll('main')].find((el) => el.getBoundingClientRect().width > 0);
      return !visibleMain || visibleMain.getBoundingClientRect().right <= window.innerWidth + 1;
    }"""), "main pane clipped past viewport width"


def steps(page, base: str, artifacts: Path, project: Path) -> None:
    from playwright.sync_api import expect

    # Local speech stub: a test never opens a microphone or contacts a speech service.
    page.add_init_script("""window.SpeechRecognition = class {
      get processLocally() { return this.local }
      set processLocally(value) { this.local = value }
      start() { if (!this.local) throw Error('not local'); window.micStarts = (window.micStarts || 0) + 1 }
      stop() { this.onend?.() }
      abort() { this.onend?.() }
    }""")
    page.goto(base)
    page.fill("input[type=password]", "pw")
    page.keyboard.press("Enter")

    nav = page.get_by_role("navigation", name="アプリ")
    expect(nav.get_by_role("button", name="AI", exact=True)).to_have_attribute("aria-current", "page")
    expect(nav.get_by_role("button", name="今日")).to_have_count(0)
    expect(nav.get_by_role("button", name="予定")).to_have_count(0)
    expect(nav.get_by_role("button", name="連絡")).to_have_count(0)

    # Settings: space-hold voice input configuration
    nav.get_by_role("button", name="設定").click()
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
    composer = shown(page, "メッセージ")
    composer.click()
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

    # Chat with an API model + file:// link jump into Docs at exact line
    page.get_by_role("button", name="新しいチャット", exact=True).first.click()
    shown(page, "実行元").select_option("fake")
    shown(page, "メッセージ").fill("こんにちは")
    page.route("**/api/conversations/*/messages", lambda route: route.abort(), times=1)
    page.get_by_role("button", name="送信", exact=True).click()
    expect(page.get_by_role("alert")).to_be_visible()
    expect(composer).to_have_value("こんにちは")
    page.get_by_role("alert").get_by_role("button", name="閉じる").click()
    page.get_by_role("button", name="送信", exact=True).click()
    expect(page.get_by_text("こんにちは、世界")).to_be_visible()
    no_overflow(page)
    page.screenshot(path=str(artifacts / "chat.png"))

    # Click file:// link -> jumps directly to Docs -> app/main.py line 2
    page.get_by_role("link", name="main.py", exact=True).click()
    expect(nav.get_by_role("button", name="文書", exact=True)).to_have_attribute("aria-current", "page")
    expect(page.get_by_role("navigation", name="パンくず")).to_contain_text("main.py")
    expect(page.locator(".cm-content")).to_contain_text("def greet")
    expect(page.locator(".cm-activeLine")).to_contain_text("return f'Hello, {name}'")
    nav.get_by_role("button", name="AI", exact=True).click()

    # Code with an agent that asks before editing and before running a command
    page.get_by_role("button", name="新しいチャット", exact=True).first.click()
    page.get_by_role("radio", name="Code", exact=True).click()
    shown(page, "プロジェクト").click()
    page.locator('button[title="app"]').filter(visible=True).click()
    shown(page, "実行元").select_option("opencode_free")
    shown(page, "モデル").select_option("opencode/alpha-free")
    shown(page, "承認").select_option("ask")
    # Close the first SSE connection. Chromium reconnects to the real fake-agent run.
    page.route("**/api/runs/*/events", lambda route: route.fulfill(
        status=200, content_type="text/event-stream", body="retry: 1600\n\n"), times=1)
    shown(page, "メッセージ").fill("hello.txt を作って")
    page.get_by_role("button", name="送信", exact=True).click()
    expect(page.get_by_text("接続が切れました。再接続しています…")).to_be_visible()
    allow = page.get_by_role("button", name="許可", exact=True)
    expect(allow).to_be_visible()
    page.screenshot(path=str(artifacts / "approval-edit.png"))
    # Switch to another chat and confirm the Sidebar approval alert jumps back to the waiting conversation
    page.get_by_role("button", name="こんにちは", exact=False).first.click()
    waiting = page.get_by_role("button", name="開いて判断", exact=False)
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

    # Workflow panel ("自動実行" tab): start plan-code-review -> pause at HumanGate -> approve via Inbox dialog
    page.get_by_role("button", name="ファイル・差分を開く", exact=True).click()
    page.get_by_role("tab", name="自動実行", exact=True).click()
    wf_panel = page.locator("#project-tab-content")
    wf_panel.get_by_label("ワークフロー種別").select_option("plan-code-review")
    wf_panel.get_by_label("目標・指示").fill("README を整理する")
    wf_panel.get_by_label("実行モデル（Coder / Planner）").select_option("fake::m1")
    wf_panel.get_by_label("レビュー用モデル（別モデル Evaluator）").select_option("fake::m1")
    wf_panel.get_by_role("button", name="開始", exact=True).click()
    expect(wf_panel.get_by_text("実装計画の承認")).to_be_visible(timeout=10000)
    no_overflow(page)
    page.screenshot(path=str(artifacts / "workflow-desktop.png"))
    wf_alert = page.get_by_role("button", name="[ワークフロー] README を整理する", exact=False)
    expect(wf_alert).to_be_visible(timeout=10000)
    wf_alert.click()
    gate_dialog = page.get_by_role("dialog", name="実装計画の承認")
    expect(gate_dialog).to_be_visible()
    page.screenshot(path=str(artifacts / "workflow-gate-dialog.png"))
    gate_dialog.get_by_role("button", name="承認して続行", exact=True).click()
    expect(wf_panel.get_by_text("実装結果の最終確認")).to_be_visible(timeout=10000)
    wf_panel.get_by_role("button", name="承認して続行", exact=True).click()
    expect(wf_panel.get_by_text("完了", exact=True).first).to_be_visible(timeout=10000)
    page.get_by_role("button", name="ファイル・差分を閉じる", exact=True).click()

    # ToolCard "文書で開く" button jumps straight to hello.txt in Docs
    page.get_by_role("button", name="文書で開く: app/hello.txt", exact=True).click()
    expect(nav.get_by_role("button", name="文書", exact=True)).to_have_attribute("aria-current", "page")
    expect(page.get_by_role("navigation", name="パンくず")).to_contain_text("hello.txt")
    expect(page.locator(".cm-content")).to_contain_text("hi")
    nav.get_by_role("button", name="AI", exact=True).click()

    # The same conversation at phone width, after a reload
    page.set_viewport_size({"width": 390, "height": 844})
    page.route("**/api/auth/me", lambda route: route.abort(), times=1)
    page.reload()
    page.get_by_role("button", name="再接続").click()
    expect(page.get_by_text("受け取った: hello.txt を作って")).to_be_visible()
    page.wait_for_timeout(350)  # let the sidebar transition settle
    no_overflow(page)
    page.screenshot(path=str(artifacts / "code-mobile.png"))

    # Chat with Antigravity (agy): model + effort selection, quota meter, per-message token usage, and Accounts card
    page.set_viewport_size({"width": 1440, "height": 950})
    page.get_by_role("button", name="新しいチャット", exact=True).first.click()
    shown(page, "実行元").select_option("agy")
    shown(page, "モデル").select_option("gemini-4-neon")
    shown(page, "思考の深さ").select_option("xhigh")
    expect(page.get_by_text("Gemini 5時間", exact=True)).to_be_visible()
    expect(page.get_by_text("10%", exact=True)).to_be_visible()
    shown(page, "メッセージ").fill("agy のテスト")
    page.get_by_role("button", name="送信", exact=True).click()
    expect(page.get_by_text("ok:gemini-4-neon:xhigh")).to_be_visible()
    expect(page.get_by_text("入力 4,000 · 出力 120 · キャッシュ 1,500 · 推論 201 · 文脈 1% / 1049k")).to_be_visible()
    expect(page.get_by_text("15%", exact=True)).to_be_visible()
    no_overflow(page)
    page.screenshot(path=str(artifacts / "agy-desktop.png"))
    page.set_viewport_size({"width": 390, "height": 844})
    page.wait_for_timeout(350)  # let the sidebar transition settle
    no_overflow(page)
    page.screenshot(path=str(artifacts / "agy-mobile.png"))
    page.set_viewport_size({"width": 1440, "height": 950})
    nav.get_by_role("button", name="設定").click()
    dialog = page.get_by_role("dialog")
    expect(dialog.get_by_role("heading", name="Antigravity（agy）")).to_be_visible()
    expect(dialog.get_by_text("Google AI Pro", exact=True)).to_be_visible()
    page.screenshot(path=str(artifacts / "settings-accounts.png"))
    dialog.get_by_role("button", name="閉じる").click()
    # Switch between conversations and confirm the earlier chat is still intact
    page.get_by_role("button", name="こんにちは", exact=False).first.click()
    expect(page.get_by_text("こんにちは、世界")).to_be_visible()
    page.get_by_role("button", name="agy のテスト", exact=False).first.click()
    expect(page.get_by_text("ok:gemini-4-neon:xhigh")).to_be_visible()

    # Reading just above the bottom must survive a background inbox update.
    page.get_by_role("button", name="新しいチャット", exact=True).first.click()
    shown(page, "実行元").select_option("fake")
    composer.fill("スクロール確認\n" * 60)
    page.get_by_role("button", name="送信", exact=True).click()
    expect(page.get_by_text("こんにちは、世界")).to_be_visible()
    expect(page.get_by_role("button", name="会話を更新", exact=True)).to_be_enabled()
    history = page.locator("main > .overflow-y-auto")
    gap = "el => el.scrollHeight - el.clientHeight - el.scrollTop"
    assert history.evaluate("el => el.scrollTop > 40") and history.evaluate(gap) == 0
    history.evaluate("el => el.scrollTop -= 40")
    page.route("**/api/inbox", lambda route: route.fulfill(json={
        "approvals": [{"request_id": "probe", "conversation_id": "other", "conversation_title": "別の承認依頼"}],
        "working": [],
    }), times=1)
    expect(page.get_by_role("button", name="別の承認依頼")).to_be_visible(timeout=10000)
    assert history.evaluate(gap) == 40, "inbox poll moved the conversation"

    # ⌘K Command Palette -> jump into Docs for project "app"
    page.keyboard.press("Control+k")
    palette = page.get_by_role("dialog", name="コマンドパレット")
    expect(palette).to_be_visible()
    page.screenshot(path=str(artifacts / "command-palette.png"))
    palette.get_by_role("button", name="app", exact=False).first.click()

    # Code editor + Breadcrumb + Outline + AI Drawer
    tree = page.get_by_role("complementary", name="ファイル一覧")
    tree.get_by_role("button", name="main.py", exact=True).click()
    expect(page.get_by_role("navigation", name="パンくず")).to_contain_text("main.py")
    expect(page.locator(".cm-content")).to_contain_text("def greet")
    page.get_by_role("tab", name="目次").click()
    expect(page.get_by_role("button", name="def greet", exact=False)).to_be_visible()
    page.get_by_role("button", name="AIに聞く", exact=False).click()
    drawer = page.get_by_role("complementary", name="AI パネル")
    expect(drawer).to_be_visible()
    expect(drawer.get_by_text("最小文脈を添付", exact=False)).to_be_visible()
    page.screenshot(path=str(artifacts / "workspace-os-desktop.png"))
    drawer.get_by_role("button", name="AI パネルを閉じる").click()

    # PDF viewer (simple toolbar without zoom slider) + annotations + 1-page AI handoff
    page.get_by_role("tab", name="ファイル").click()
    tree.get_by_role("button", name="sample.pdf", exact=True).click()
    expect(page.get_by_role("button", name="1頁をAIへ", exact=True)).to_be_visible()
    expect(page.get_by_label("PDF拡大率", exact=True)).to_have_count(0)
    page.get_by_role("button", name="注釈", exact=True).click()
    expect(page.get_by_role("button", name="蛍光ペン", exact=True)).to_be_visible()
    page.screenshot(path=str(artifacts / "pdf-viewer.png"))

    # Slide presenter + audience window two-way page navigation
    tree.get_by_role("button", name="deck.md", exact=True).click()
    page.get_by_role("button", name="発表", exact=True).click()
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
    page.get_by_role("button", name="新しい手書きノート").click()
    canvas = page.get_by_label("手書きキャンバス", exact=True)
    expect(canvas).to_be_visible()
    page.get_by_label("線の太さ", exact=True).select_option("6")
    expect(page.get_by_label("キャンバスの拡大率", exact=True)).to_have_count(0)
    box = canvas.bounding_box()
    assert box is not None
    page.mouse.move(box["x"] + 80, box["y"] + 80)
    page.mouse.down()
    page.mouse.move(box["x"] + 220, box["y"] + 160)
    page.mouse.up()
    page.get_by_role("button", name="保存", exact=True).click()
    expect(page.get_by_label("未保存", exact=True)).to_have_count(0)
    page.screenshot(path=str(artifacts / "ink-note.png"))

    # Scripts runner (0-token execution) & Git tab
    page.get_by_role("tab", name="実行").click()
    page.get_by_role("button", name="実行", exact=True).last.click()
    expect(page.get_by_text("SMOKE_SCRIPT_OK")).to_be_visible()
    page.get_by_role("tab", name="Git", exact=False).click()
    expect(page.get_by_role("button", name="すべてステージ", exact=True)).to_be_visible()

    # Mobile width check: direct AI/Docs/Settings bottom bar + InkNote swipe guard + swipe AI <-> Docs
    page.set_viewport_size({"width": 390, "height": 844})
    page.wait_for_timeout(200)
    no_overflow(page)
    page.screenshot(path=str(artifacts / "workspace-os-mobile.png"))

    # Close file tree on mobile to reveal InkNote canvas and confirm swiping on it does NOT switch apps
    page.get_by_role("button", name="ファイル一覧", exact=True).click()
    expect(page.get_by_label("手書きキャンバス", exact=True)).to_be_visible()
    page.evaluate("""() => {
      const target = document.querySelector('[aria-label="手書きキャンバス"]');
      const touch = (x, y) => new Touch({ identifier: 2, target, clientX: x, clientY: y, pageX: x, pageY: y });
      target.dispatchEvent(new TouchEvent('touchstart', { bubbles: true, cancelable: true, touches: [touch(280, 300)], targetTouches: [touch(280, 300)], changedTouches: [touch(280, 300)] }));
      target.dispatchEvent(new TouchEvent('touchmove', { bubbles: true, cancelable: true, touches: [touch(120, 305)], targetTouches: [touch(120, 305)], changedTouches: [touch(120, 305)] }));
      target.dispatchEvent(new TouchEvent('touchend', { bubbles: true, cancelable: true, touches: [], targetTouches: [], changedTouches: [touch(80, 305)] }));
    }""")
    expect(nav.get_by_role("button", name="文書", exact=True)).to_have_attribute("aria-current", "page")

    # Swipe on AI -> Docs
    nav.get_by_role("button", name="AI", exact=True).click()
    expect(nav.get_by_role("button", name="AI", exact=True)).to_have_attribute("aria-current", "page")
    page.evaluate("""() => {
      const target = document.querySelector('main');
      const touch = (x, y) => new Touch({ identifier: 1, target, clientX: x, clientY: y, pageX: x, pageY: y });
      target.dispatchEvent(new TouchEvent('touchstart', { bubbles: true, cancelable: true, touches: [touch(300, 300)], targetTouches: [touch(300, 300)], changedTouches: [touch(300, 300)] }));
      target.dispatchEvent(new TouchEvent('touchmove', { bubbles: true, cancelable: true, touches: [touch(180, 305)], targetTouches: [touch(180, 305)], changedTouches: [touch(180, 305)] }));
      target.dispatchEvent(new TouchEvent('touchend', { bubbles: true, cancelable: true, touches: [], targetTouches: [], changedTouches: [touch(100, 305)] }));
    }""")
    expect(nav.get_by_role("button", name="文書", exact=True)).to_have_attribute("aria-current", "page")
    no_overflow(page)


def check(base: str, artifacts: Path, project: Path) -> None:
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
            page.screenshot(path=str(artifacts / "failure.png"))
            raise
        assert not errors, errors
        browser.close()
    print(f"PASS: chat, code approvals (edit and command), reload, phone width; screenshots in {artifacts}")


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
        with (artifacts / "server.log").open("w") as log:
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
                check(base, artifacts, project)
            finally:
                server.terminate()
                try:
                    server.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait()


if __name__ == "__main__":
    main()
