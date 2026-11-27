"""Git-free archive and normal checkout validation remain equally strict."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
NODE = shutil.which('node')
GIT = shutil.which('git')
pytestmark = pytest.mark.skipif(not NODE or not GIT, reason='node and git required')


@pytest.fixture
def tree(tmp_path):
    frontend = tmp_path / 'custom_frontend'
    frontend.mkdir()
    (tmp_path / 'build').mkdir()
    shutil.copyfile(ROOT / 'build/validate_team_prisma_static.js',
                    tmp_path / 'build/validate_team_prisma_static.js')
    for name in ('help_locale.js', 'workflow_controls.js', 'prisma_task_ui.js', 'team_roles.js'):
        (frontend / name).write_text('// valid\n', encoding='utf-8')
    (frontend / 'team_prisma_locale.js').write_text(
        "RFLang.register([Array(10).fill('valid')]);\n", encoding='utf-8')
    (frontend / 'index.html').write_text('<!doctype html>\n', encoding='utf-8')
    return tmp_path


def run_validator(tree):
    return subprocess.run([NODE, str(tree / 'build/validate_team_prisma_static.js')],
                          cwd=tree, env=os.environ.copy(), capture_output=True, text=True, timeout=30)


def test_archive_fallback_has_no_git_help_and_still_rejects_bad_source(tree):
    clean = run_validator(tree)
    assert clean.returncode == 0, clean.stderr
    assert clean.stderr == ''
    (tree / 'custom_frontend/additional.js').write_text('const broken = ;\n', encoding='utf-8')
    broken = run_validator(tree)
    assert broken.returncode != 0
    assert 'SyntaxError' in broken.stderr and 'additional.js' in broken.stderr
    assert 'git diff --no-index' not in broken.stderr


def test_checkout_changed_and_untracked_files_remain_validated(tree):
    def git(*args):
        subprocess.run([GIT, *args], cwd=tree, env=os.environ.copy(), check=True, capture_output=True, text=True, timeout=30)

    tracked = tree / 'custom_frontend/changed.js'
    tracked.write_text('const valid = 1;\n', encoding='utf-8')
    git('init')
    git('add', '.')
    git('-c', 'user.name=Audit', '-c', 'user.email=audit@example.invalid',
        '-c', 'commit.gpgsign=false', 'commit', '-m', 'fixture')
    assert run_validator(tree).returncode == 0
    tracked.write_text('const broken = ;\n', encoding='utf-8')
    changed = run_validator(tree)
    assert changed.returncode != 0
    assert 'SyntaxError' in changed.stderr and 'changed.js' in changed.stderr
    tracked.write_text('const valid = 1;\n', encoding='utf-8')
    (tree / 'custom_frontend/untracked.js').write_text('const broken = ;\n', encoding='utf-8')
    untracked = run_validator(tree)
    assert untracked.returncode != 0
    assert 'SyntaxError' in untracked.stderr and 'untracked.js' in untracked.stderr
