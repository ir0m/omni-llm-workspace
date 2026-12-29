import json
from pathlib import Path

from fastapi.testclient import TestClient

from omniws.template_catalog import blueprints_assets


def test_blueprints_assets_loader_and_endpoint(client: TestClient):
    projects_dir: Path = client.app.state.settings.omni_projects_dir
    assert blueprints_assets(projects_dir) == {"prompts": [], "typst": []}
    res = client.get("/api/projects/blueprints")
    assert res.status_code == 200
    assert res.json() == {"prompts": [], "typst": []}

    bp = projects_dir / "core" / "dev-blueprints"
    (bp / "prompts").mkdir(parents=True)
    (bp / "typst").mkdir(parents=True)
    (bp / "prompts" / "article.md").write_text("# 記事ドラフト", encoding="utf-8")
    (bp / "prompts" / "index.json").write_text(
        json.dumps({"prompts": [{"id": "article", "name": "記事", "file": "article.md", "description": "記事用"}]}),
        encoding="utf-8",
    )
    (bp / "typst" / "report.typ").write_text("= レポート", encoding="utf-8")
    (bp / "typst" / "index.json").write_text(
        json.dumps({"templates": [{"id": "report", "name": "レポート", "file": "report.typ", "defaultFilename": "report.typ"}]}),
        encoding="utf-8",
    )

    res2 = client.get("/api/projects/blueprints")
    assert res2.status_code == 200
    data = res2.json()
    assert len(data["prompts"]) == 1 and data["prompts"][0]["content"] == "# 記事ドラフト"
    assert len(data["typst"]) == 1 and data["typst"][0]["content"] == "= レポート"
