import os
import subprocess
from pathlib import Path

import pytest


def git(path, *args):
    return subprocess.check_output(['git', '-C', str(path), '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', *args], stderr=subprocess.DEVNULL).decode().strip()


@pytest.fixture
def repo(client):
    client.post('/api/projects', json={'name': 'app', 'git_init': True, 'readme': True, 'gitignore': True})
    path = client.app.state.settings.omni_projects_dir / 'app'
    git(path, 'add', '.')
    git(path, 'commit', '-m', 'Initial')
    return path


def create(client):
    response = client.post('/api/projects/app/worktrees', json={'title': '比較作業'})
    assert response.status_code == 201, response.text
    return response.json()


def test_worktree_isolated_base_diff_merge_and_cleanup(client, repo):
    (repo / 'README.md').write_text('uncommitted original')
    (repo / '.env').write_text('private')
    item = create(client)
    child = repo.parent / item['name']
    assert (child / 'README.md').read_text() == '# app\n'
    assert not (child / '.env').exists()
    assert git(child, 'branch', '--show-current') == item['branch']
    assert client.get(f"/api/conversations/{item['conversation_id']}").json()['project'] == item['name']
    (child / 'README.md').write_text('new worktree content\n')
    (child / 'fresh.txt').write_text('new untracked\n')
    result = client.get(f"/api/projects/{item['name']}/worktree-result").json()
    assert result['paths'] == ['README.md']
    assert result['changes']['untracked'][0]['path'] == 'fresh.txt'
    diff = client.get(f"/api/projects/{item['name']}/worktree-diff", params={'path': 'README.md'}).json()
    assert '+new worktree content' in diff['patch']
    assert client.post(f"/api/projects/{item['name']}/worktree-merge").status_code == 409
    assert client.delete(f"/api/projects/{item['name']}/worktree").status_code == 409
    (repo / 'README.md').write_text('# app\n')
    git(child, 'add', '.')
    git(child, 'commit', '-m', 'Worktree result')
    assert client.post(f"/api/projects/{item['name']}/worktree-merge").status_code == 200
    assert (repo / 'fresh.txt').read_text() == 'new untracked\n'
    assert client.delete(f"/api/projects/{item['name']}/worktree").status_code == 200
    assert not child.exists()
    assert git(repo, 'rev-parse', item['branch'])
    assert client.get(f"/api/conversations/{item['conversation_id']}").status_code == 200


def ignore_notes(repo, *names):
    (repo / '.gitignore').write_text((repo / '.gitignore').read_text() + ''.join(f'{name}\n' for name in names))
    git(repo, 'add', '.gitignore')
    git(repo, 'commit', '-m', 'Keep agent notes local')


def test_worktree_gets_a_copy_of_the_ignored_agent_notes(client, repo):
    ignore_notes(repo, 'AGENTS.md', 'CLAUDE.md', 'CLAUDE.local.md')
    (repo / 'AGENTS.md').write_text('# ルール\n- scripts/check を通す\n')
    (repo / 'CLAUDE.md').write_text('@AGENTS.md\n')
    (repo.parent / 'private.txt').write_text('outside the project')
    (repo / 'CLAUDE.local.md').symlink_to(repo.parent / 'private.txt')  # never followed
    item = create(client)
    child = repo.parent / item['name']
    assert (child / 'AGENTS.md').read_text() == '# ルール\n- scripts/check を通す\n'
    assert (child / 'CLAUDE.md').read_text() == '@AGENTS.md\n'
    assert not os.path.lexists(child / 'CLAUDE.local.md')
    assert git(child, 'status', '--porcelain', '--untracked-files=all') == ''
    (child / 'feature.txt').write_text('done\n')
    git(child, 'add', 'feature.txt')
    git(child, 'commit', '-m', 'Feature')
    assert client.post(f"/api/projects/{item['name']}/worktree-merge").status_code == 200
    assert (repo / 'feature.txt').read_text() == 'done\n'
    # The untouched copies don't block removal; the source keeps its own notes
    assert client.delete(f"/api/projects/{item['name']}/worktree").status_code == 200
    assert not child.exists()
    assert (repo / 'AGENTS.md').read_text().startswith('# ルール')


def test_worktree_with_an_edited_note_is_kept_until_it_is_dealt_with(client, repo):
    ignore_notes(repo, 'AGENTS.md')
    (repo / 'AGENTS.md').write_text('# ルール\n')
    (repo / 'CLAUDE.md').write_text('not ignored here, so a copy would be a change\n')
    item = create(client)
    child = repo.parent / item['name']
    assert not (child / 'CLAUDE.md').exists()
    (child / 'AGENTS.md').write_text('# ルール\n- 作業中に足した学び\n')
    response = client.delete(f"/api/projects/{item['name']}/worktree")
    assert response.status_code == 409 and 'AGENTS.md' in response.json()['detail']
    assert (child / 'AGENTS.md').exists()
    (child / 'AGENTS.md').write_text('# ルール\n')
    (child / 'build.pyc').write_text('another ignored file')
    response = client.delete(f"/api/projects/{item['name']}/worktree")
    assert response.status_code == 409 and 'AGENTS.md' not in response.json()['detail']
    assert (child / 'AGENTS.md').exists()  # nothing is deleted while removal is refused
    (child / 'build.pyc').unlink()
    assert client.delete(f"/api/projects/{item['name']}/worktree").status_code == 200
    assert not child.exists()


def test_worktree_limits_private_paths_and_divergence(client, repo):
    state = client.app.state
    state.settings.omni_shell_deny = 'git worktree'
    assert client.post('/api/projects/app/worktrees', json={'title': 'denied'}).status_code == 403
    state.settings.omni_shell_deny = ''
    state.settings.omni_outside_write = 'deny'
    assert client.post('/api/projects/app/worktrees', json={'title': 'denied'}).status_code == 403
    state.settings.omni_outside_write = 'mode'
    assert client.post('/api/projects/app/worktrees', json={'title': 'bad', 'base': '--help'}).status_code == 400
    item = create(client)
    child = repo.parent / item['name']
    (child / '.env').write_text('private')
    (child / 'test.txt').write_text('child')
    git(child, 'add', 'test.txt'); git(child, 'commit', '-m', 'Child')
    (repo / 'other.txt').write_text('source')
    git(repo, 'add', 'other.txt'); git(repo, 'commit', '-m', 'Source')
    assert client.post(f"/api/projects/{item['name']}/worktree-merge").status_code == 409
    assert client.get(f"/api/projects/{item['name']}/worktree-diff", params={'path': '.env'}).status_code == 403
    assert client.delete(f"/api/projects/{item['name']}/worktree").status_code == 409
    assert not (repo / 'test.txt').exists()


def test_worktree_detects_replaced_folder(client, repo):
    item = create(client)
    child = repo.parent / item['name']
    child.rename(child.with_name(child.name + '-moved'))
    child.symlink_to(repo, target_is_directory=True)
    assert client.delete(f"/api/projects/{item['name']}/worktree").status_code == 409
    assert (repo / 'README.md').exists()


def test_worktree_checkout_does_not_execute_filters_or_hooks(client, repo):
    marker = repo.parent / 'must-not-exist'
    (repo / '.gitattributes').write_text('README.md filter=unsafe\n')
    git(repo, 'add', '.gitattributes'); git(repo, 'commit', '-m', 'Attributes')
    git(repo, 'config', 'filter.unsafe.smudge', f'touch {marker}')
    hook = repo / '.git' / 'hooks' / 'post-checkout'
    hook.write_text(f'#!/bin/sh\ntouch {marker}\n')
    hook.chmod(0o700)
    item = create(client)
    assert not marker.exists()
    assert (repo.parent / item['name'] / 'README.md').read_text() == '# app\n'


def test_branch_list_and_selected_starting_commit(client, repo):
    git(repo, 'checkout', '-b', 'feature/example')
    (repo / 'feature.txt').write_text('selected branch\n')
    git(repo, 'add', 'feature.txt'); git(repo, 'commit', '-m', 'Feature')
    tip = git(repo, 'rev-parse', 'HEAD')
    git(repo, 'checkout', 'main')
    git(repo, 'update-ref', 'refs/remotes/origin/feature/example', tip)
    git(repo, 'symbolic-ref', 'refs/remotes/origin/HEAD', 'refs/remotes/origin/feature/example')
    response = client.get('/api/projects/app/branches')
    assert response.status_code == 200
    data = response.json()
    assert data['current_ref'] == 'refs/heads/main'
    assert data['head'] == git(repo, 'rev-parse', 'HEAD')
    assert {row['ref'] for row in data['branches']} == {
        'refs/heads/main', 'refs/heads/feature/example', 'refs/remotes/origin/feature/example'}
    assert next(row for row in data['branches'] if row['remote'])['name'] == 'origin/feature/example'
    for ref in ('refs/heads/feature/example', 'refs/remotes/origin/feature/example'):
        result = client.post('/api/projects/app/worktrees', json={'title': 'Branch choice', 'base': ref})
        assert result.status_code == 201, result.text
        child = repo.parent / result.json()['name']
        assert result.json()['base'] == git(child, 'rev-parse', 'HEAD') == tip
        assert (child / 'feature.txt').read_text() == 'selected branch\n'
    assert not (repo / 'feature.txt').exists()


def test_branch_list_detached_empty_and_non_git(client, repo):
    head = git(repo, 'rev-parse', 'HEAD')
    git(repo, 'checkout', '--detach', head)
    data = client.get('/api/projects/app/branches').json()
    assert data['current_ref'] is None and data['head'] == head
    client.post('/api/projects', json={'name': 'empty', 'git_init': True})
    assert client.get('/api/projects/empty/branches').json() == {'branches': [], 'current_ref': None, 'head': None}
    client.post('/api/projects', json={'name': 'plain', 'git_init': False})
    assert client.get('/api/projects/plain/branches').status_code == 400


def test_worktree_of_a_nested_project_stays_in_its_group(client):
    client.post('/api/projects', json={'name': '仕事/顧客A/app', 'git_init': True, 'readme': True})
    path = client.app.state.settings.omni_projects_dir / '仕事' / '顧客A' / 'app'
    git(path, 'add', '.')
    git(path, 'commit', '-m', 'Initial')
    response = client.post('/api/projects/仕事/顧客A/app/worktrees', json={'title': '入れ子の作業'})
    assert response.status_code == 201, response.text
    item = response.json()
    assert item['name'].startswith('仕事/顧客A/app-task-') and item['source'] == '仕事/顧客A/app'
    assert (path.parent / item['name'].rsplit('/', 1)[1] / 'README.md').exists()
    names = [entry['name'] for entry in client.get('/api/projects').json()['projects']]
    assert item['name'] in names
    assert client.get(f"/api/projects/{item['name']}/worktree-result").status_code == 200
    assert client.delete(f"/api/projects/{item['name']}/worktree").status_code == 200


def test_the_list_says_when_copies_are_not_allowed(tmp_path):
    from fastapi.testclient import TestClient
    from omniws.main import create_app
    from .conftest import PASSWORD, make_settings

    for limit, expected in (("ask", True), ("deny", False)):
        settings = make_settings(tmp_path / limit, omni_outside_write=limit, omni_allow_project_create=True, omni_allow_shell=True)
        with TestClient(create_app(settings, web_dist=Path("/nonexistent"), agents={})) as client:
            assert client.post("/api/auth/login", json={"password": PASSWORD}).status_code == 200
            assert client.post("/api/projects", json={"name": "app", "git_init": True, "readme": True, "gitignore": False}).status_code < 300
            assert client.get("/api/projects/app/worktrees").json()["can_create"] is expected
