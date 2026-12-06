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
    registry = Registry(settings, {"fake": FakeProvider("fake")})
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
    today = page.get_by_role("heading", name="今日", exact=True)
    expect(today).to_be_visible()
    # Events and tasks are saved on the server, so Today and Calendar show the same ones.
    page.get_by_role("button", name="予定を追加").click()
    dialog = page.get_by_role("dialog", name="予定の入力")
    dialog.get_by_label("件名").fill("資料を読み合わせる")
    dialog.get_by_label("開始時刻", exact=False).fill("10:30")
    dialog.get_by_role("button", name="追加", exact=True).click()
    page.get_by_role("button", name="ToDoを追加").click()
    dialog = page.get_by_role("dialog", name="ToDoの入力")
    dialog.get_by_label("件名").fill("質問をまとめる")
    dialog.get_by_role("button", name="追加", exact=True).click()
    expect(page.get_by_text("資料を読み合わせる", exact=True)).to_be_visible()
    nav.get_by_role("button", name="予定", exact=True).click()
    event = page.get_by_role("button", name="10:30 資料を読み合わせる")
    event.click()
    dialog = page.get_by_role("dialog", name="予定の入力")
    dialog.get_by_label("開始時刻", exact=False).fill("11:00")
    dialog.get_by_role("button", name="更新").click()
    event = page.get_by_role("button", name="11:00 資料を読み合わせる")
    page.get_by_role("button", name="次の週").click()
    expect(event).to_have_count(0)
    page.get_by_role("main").get_by_role("button", name="今日", exact=True).click()
    expect(event).to_be_visible()
    page.screenshot(path=str(artifacts / "agenda-desktop.png"))
    page.set_viewport_size({"width": 390, "height": 844})
    no_overflow(page)
    page.screenshot(path=str(artifacts / "agenda-mobile.png"))
    page.get_by_role("button", name="すべてのToDo").click()
    page.get_by_role("button", name="ToDoを追加").click()
    dialog = page.get_by_role("dialog", name="ToDoの入力")
    expect(dialog.get_by_label("期限（任意）")).to_have_value("")
    dialog.get_by_label("件名").fill("あとで読み返す")
    dialog.get_by_role("button", name="追加", exact=True).click()
    expect(page.get_by_text("期限なし", exact=True)).to_be_visible()
    page.get_by_role("checkbox", name="質問をまとめるの完了").check()
    nav.get_by_role("button", name="今日", exact=True).click()
    expect(page.get_by_text("質問をまとめる", exact=True)).to_have_count(0)
    expect(event).to_be_visible()
    page.set_viewport_size({"width": 1440, "height": 950})
    # Still there after a reload; a task is deleted only after confirming
    page.reload()
    expect(event).to_be_visible()
    nav.get_by_role("button", name="予定", exact=True).click()
    page.get_by_role("button", name="すべてのToDo").click()
    page.get_by_role("button", name="あとで読み返す", exact=False).click()
    dialog = page.get_by_role("dialog", name="ToDoの入力")
    dialog.get_by_role("button", name="削除", exact=True).click()
    page.screenshot(path=str(artifacts / "agenda-delete.png"))
    dialog.get_by_role("button", name="削除する").click()
    expect(page.get_by_text("あとで読み返す", exact=True)).to_have_count(0)
    page.reload()
    page.get_by_role("button", name="すべてのToDo").click()
    expect(page.get_by_text("質問をまとめる", exact=True)).to_be_visible()  # completed ones are kept
    expect(page.get_by_text("あとで読み返す", exact=True)).to_have_count(0)
    nav.get_by_role("button", name="今日", exact=True).click()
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
    page.get_by_role("button", name="新しい会話", exact=True).click()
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

    # Chat with an API model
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

    # Code with an agent that asks before editing and before running a command
    page.get_by_role("button", name="新しいチャット", exact=True).first.click()
    page.get_by_role("radio", name="Code", exact=True).click()
    shown(page, "プロジェクト").click()
    page.locator('button[title="app"]').filter(visible=True).click()
    shown(page, "実行元").select_option("opencode_free")
    shown(page, "モデル").select_option("opencode/alpha-free")
    # Approval step slider (ask = index 0)
    shown(page, "承認").fill("0")
    expect(shown(page, "承認")).to_have_attribute("aria-valuetext", "確認")
    # Close the first SSE connection. Chromium reconnects to the real fake-agent run.
    page.route("**/api/runs/*/events", lambda route: route.fulfill(
        status=200, content_type="text/event-stream", body="retry: 1600\n\n"), times=1)
    shown(page, "メッセージ").fill("hello.txt を作って")
    page.get_by_role("button", name="送信", exact=True).click()
    expect(page.get_by_text("接続が切れました。再接続しています…")).to_be_visible()
    allow = page.get_by_role("button", name="許可", exact=True)
    expect(allow).to_be_visible()
    page.screenshot(path=str(artifacts / "approval-edit.png"))
    nav.get_by_role("button", name="今日").click()
    waiting = page.get_by_role("button", name="開いて判断", exact=False)
    expect(waiting).to_be_visible(timeout=12000)
    page.screenshot(path=str(artifacts / "today-desktop.png"))
    page.set_viewport_size({"width": 390, "height": 844})
    no_overflow(page)
    page.screenshot(path=str(artifacts / "today-mobile.png"))
    nav.get_by_role("button", name="その他").click()
    nav.get_by_role("menuitem", name="予定").click()
    expect(page.get_by_role("heading", name="予定", exact=True)).to_be_visible()
    nav.get_by_role("button", name="今日").click()
    waiting.click()
    expect(allow).to_be_visible()
    page.set_viewport_size({"width": 1440, "height": 950})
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
    # Effort step slider (select xhigh / 最高 via tick button)
    page.get_by_role("button", name="最高", exact=True).click()
    expect(shown(page, "思考の深さ")).to_have_attribute("aria-valuetext", "最高")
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

    # Shared log on Today, Dock hover magnification, ⌘K Command Palette, Docs (Code + Outline + PDF + Handwritten Ink Note + Git + Scripts) + AI Drawer
    expect(nav.get_by_role("button", name="連絡")).to_have_count(0)
    dock_docs = page.locator('[data-dock-item="docs"]')
    dock_box = dock_docs.bounding_box()
    assert dock_box is not None
    page.mouse.move(dock_box["x"] + dock_box["width"] / 2, dock_box["y"] + dock_box["height"] / 2)
    page.wait_for_timeout(150)
    dock_scale = dock_docs.evaluate("(el) => new DOMMatrix(getComputedStyle(el).transform).a")
    assert dock_scale > 1.15, f"Expected Dock magnification > 1.15, got {dock_scale}"
    page.screenshot(path=str(artifacts / "dock-hover.png"))
    page.mouse.move(400, 400)

    nav.get_by_role("button", name="今日", exact=True).click()
    expect(page.get_by_role("heading", name="サーバー共有ログ・知見")).to_be_visible()
    page.get_by_role("button", name="知見を追加").click()
    page.get_by_placeholder("見出し", exact=False).fill("PDFは1ページずつ渡す")
    page.get_by_role("button", name="記録", exact=True).click()
    expect(page.get_by_text("PDFは1ページずつ渡す", exact=True)).to_be_visible()

    # ⌘K Command Palette -> jump into Docs for project "app"
    page.keyboard.press("Control+k")
    palette = page.get_by_role("dialog", name="コマンドパレット")
    expect(palette).to_be_visible()
    page.wait_for_timeout(260)  # let macOS scale-in animation settle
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
    page.wait_for_timeout(260)  # let AI drawer slide-in animation settle
    page.screenshot(path=str(artifacts / "workspace-os-desktop.png"))
    drawer.get_by_role("button", name="AI パネルを閉じる").click()

    # PDF viewer with zoom slider + annotations + 1-page AI handoff
    page.get_by_role("tab", name="ファイル").click()
    tree.get_by_role("button", name="sample.pdf", exact=True).click()
    expect(page.get_by_role("button", name="1頁をAIへ", exact=True)).to_be_visible()
    pdf_zoom = page.get_by_label("PDF拡大率", exact=True)
    expect(pdf_zoom).to_be_visible()
    pdf_zoom.fill("1.5")
    expect(pdf_zoom).to_have_attribute("aria-valuetext", "150%")
    page.get_by_role("button", name="注釈", exact=True).click()
    expect(page.get_by_label("注釈の太さ", exact=True)).to_be_visible()
    page.screenshot(path=str(artifacts / "pdf-viewer.png"))

    # Handwritten note (.ink.svg) with pen width & zoom sliders
    page.get_by_role("button", name="新しい手書きノート").click()
    canvas = page.get_by_label("手書きキャンバス", exact=True)
    expect(canvas).to_be_visible()
    pen_slider = page.get_by_label("線の太さ", exact=True)
    expect(pen_slider).to_be_visible()
    pen_slider.fill("6")
    expect(pen_slider).to_have_attribute("aria-valuetext", "6.0px")
    expect(page.get_by_label("キャンバスの拡大率", exact=True)).to_be_visible()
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

    # Mobile width check: swipe guard on InkNote canvas & swipe navigation Today -> AI -> Docs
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

    # Swipe on Today -> AI
    nav.get_by_role("button", name="今日", exact=True).click()
    expect(page.get_by_role("heading", name="今日", exact=True)).to_be_visible()
    page.evaluate("""() => {
      const target = document.querySelector('main');
      const touch = (x, y) => new Touch({ identifier: 1, target, clientX: x, clientY: y, pageX: x, pageY: y });
      target.dispatchEvent(new TouchEvent('touchstart', { bubbles: true, cancelable: true, touches: [touch(300, 300)], targetTouches: [touch(300, 300)], changedTouches: [touch(300, 300)] }));
      target.dispatchEvent(new TouchEvent('touchmove', { bubbles: true, cancelable: true, touches: [touch(180, 305)], targetTouches: [touch(180, 305)], changedTouches: [touch(180, 305)] }));
      target.dispatchEvent(new TouchEvent('touchend', { bubbles: true, cancelable: true, touches: [], targetTouches: [], changedTouches: [touch(100, 305)] }));
    }""")
    expect(nav.get_by_role("button", name="AI", exact=True)).to_have_attribute("aria-current", "page")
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
