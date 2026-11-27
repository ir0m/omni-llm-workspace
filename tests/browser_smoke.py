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

    page.goto(base)
    page.fill("input[type=password]", "pw")
    page.keyboard.press("Enter")

    # Chat with an API model
    page.get_by_role("button", name="新しいチャット", exact=True).first.click()
    shown(page, "実行元").select_option("fake")
    shown(page, "メッセージ").fill("こんにちは")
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
    shown(page, "メッセージ").fill("hello.txt を作って")
    page.get_by_role("button", name="送信", exact=True).click()
    allow = page.get_by_role("button", name="許可", exact=True)
    expect(allow).to_be_visible()
    page.screenshot(path=str(artifacts / "approval-edit.png"))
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
    page.reload()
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
