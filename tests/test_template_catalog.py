import json

import pytest

from omniws import projects, template_catalog as catalog


def test_scaffold_is_scoped_and_safe(tmp_path):
    folder = tmp_path / "irom-dev-template"
    folder.mkdir()
    path = folder / "irom-catalog.json"
    files = {"README.md": "demo", "scripts/check": "echo ok"}
    spec = {"id": "web", "name": "Web", "version": "one", "base": "web",
            "files": files, "theme": "navy", "description": "test"}
    org = {"id": "personal", "name": "個人", "templates": [spec],
           "themes": [{"id": "navy", "name": "紺", "css": ":root{}", "snapshot": {}}]}
    doc = {"format": 1, "organizations": [org]}
    path.write_text(json.dumps(doc))
    assert "files" not in catalog.summary(tmp_path)[0]["templates"][0]
    choice = dict(org="personal", template="web", theme="navy", version="one")
    result = catalog.create(tmp_path, "group/app", False, choice)
    assert (result / "web/src/irom-theme.css").read_text() == ":root{}"
    assert (result / "scripts/check").stat().st_mode & 0o111
    for key in choice:
        with pytest.raises(projects.ProjectError):
            catalog.create(tmp_path, "bad", False, {**choice, key: "bad"})
    for bad in ("../escape", ".git/config", "/tmp/escape", "a/../../bad"):
        spec["files"] = {bad: "bad"}
        path.write_text(json.dumps(doc))
        with pytest.raises(projects.ProjectError):
            catalog.create(tmp_path, "bad", False, choice)
        assert not (tmp_path / "bad").exists()
