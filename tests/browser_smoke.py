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
    from omniws.agents.opencode import OpenCodeAgent
    from omniws.config import Settings
    from omniws.main import create_app
    from omniws.providers.registry import Registry
    from tests.conftest import FakeProvider

    settings = Settings(
        _env_file=None,
        omni_data_dir=folder / "data",
        omni_projects_dir=folder / "projects",
        omni_password="pw",
        omni_allow_network=False,
        omni_allow_opencode_free=True,
        omni_outside_write="deny",  # the fake agent also tries to write outside the project
        omni_public_urls=f"http://127.0.0.1:{port}",
    )
    executable = folder / "fake-opencode"
    executable.write_text(f"#!{sys.executable}\nimport runpy\nrunpy.run_path({str(FAKE_AGENT)!r}, run_name='__main__')\n")
    executable.chmod(0o700)
    registry = Registry(settings, {"fake": FakeProvider("fake")})
    agents = {"opencode": OpenCodeAgent(settings, registry, executable=str(executable))}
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
