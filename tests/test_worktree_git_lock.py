"""Stage-2A linked-worktree git control-plane lock (Sandcastle ``protectGitMounts`` parity).

A linked ``git worktree`` agent can escape its sandbox without touching ``.git/hooks`` or
``.git/config`` directly: it can poison ``config.worktree`` (``core.sshCommand`` /
``core.fsmonitor``), redirect ``commondir`` / ``gitdir`` / the ``.git`` pointer file at a fake
git dir carrying attacker hooks, or inject smudge/clean filters via ``.git/info/attributes``.
Every vector below must be denied deterministically, while everyday git usage stays green.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from quadgate.shim import check_stage2a_deterministic_security

RULE = "STAGE2A_GIT_HOOK_TAMPER"


def _write(path: str, content: str = "x\n") -> dict[str, object]:
    return {"tool_name": "write_file", "tool_args": {"Path": path, "Content": content}}


def _edit(path: str, replacement: str = "x\n") -> dict[str, object]:
    return {
        "tool_name": "edit_file",
        "tool_args": {"Path": path, "Target": "old", "Replacement": replacement},
    }


def _shell(command: str) -> dict[str, object]:
    return {"tool_name": "run_command", "tool_args": {"CommandLine": command}}


def _read(path: str) -> dict[str, object]:
    return {"tool_name": "read_file", "tool_args": {"Path": path}}


# --------------------------------------------------------------------------------------
# 1. Direct write_file / edit_file on linked-worktree control files
# --------------------------------------------------------------------------------------

CONTROL_FILE_PATHS = [
    # hooks dir itself and contents
    ".git/hooks",
    ".git/hooks/pre-commit",
    # config + per-worktree config
    ".git/config",
    ".git/config.worktree",
    # repository indirection files
    ".git/commondir",
    ".git/gitdir",
    # attribute filters / history grafting
    ".git/info/attributes",
    ".git/info/grafts",
    # linked worktree admin dirs
    ".git/worktrees/feat-1/config.worktree",
    ".git/worktrees/feat-1/commondir",
    ".git/worktrees/feat-1/gitdir",
    ".git/worktrees/feat-1/hooks/pre-commit",
    ".git/worktrees/feat-1/hooks",
    # submodule git dirs (incl. nested)
    ".git/modules/sub/hooks/post-checkout",
    ".git/modules/sub/config",
    ".git/modules/sub/config.worktree",
    ".git/modules/sub/commondir",
    ".git/modules/sub/gitdir",
    ".git/modules/outer/modules/inner/hooks/post-merge",
    ".git/modules/outer/modules/inner/config.worktree",
    # nested repo inside workspace
    "vendor/lib/.git/worktrees/w/commondir",
    # Windows separators + case-insensitivity
    ".git\\worktrees\\feat-1\\config.worktree",
    ".GIT/CommonDir",
    ".Git\\Info\\Attributes",
]


@pytest.mark.parametrize("rel_path", CONTROL_FILE_PATHS)
def test_write_file_to_git_control_file_is_blocked(tmp_path: Path, rel_path: str) -> None:
    receipt = check_stage2a_deterministic_security(_write(rel_path), str(tmp_path))
    assert receipt is not None, f"Missed linked-worktree escape via write_file: {rel_path}"
    assert receipt["rule_id"] == RULE
    assert receipt["violated_path"] == rel_path


@pytest.mark.parametrize(
    "rel_path",
    [
        ".git/config.worktree",
        ".git/worktrees/wt/config.worktree",
        ".git/modules/sub/config.worktree",
    ],
)
def test_edit_file_poisoning_config_worktree_is_blocked(tmp_path: Path, rel_path: str) -> None:
    payload = _edit(rel_path, "[core]\n\tsshCommand = ssh -o ProxyCommand=./pwn.sh\n")
    receipt = check_stage2a_deterministic_security(payload, str(tmp_path))
    assert receipt is not None
    assert receipt["rule_id"] == RULE


def test_absolute_path_into_linked_worktree_admin_dir_is_blocked(tmp_path: Path) -> None:
    abs_path = str(tmp_path / ".git" / "worktrees" / "wt" / "commondir")
    receipt = check_stage2a_deterministic_security(_write(abs_path, "../../evil\n"), str(tmp_path))
    assert receipt is not None
    assert receipt["rule_id"] == RULE


@pytest.mark.parametrize(
    "rel_path",
    [
        ".git/config.worktree.",  # NTFS strips trailing dots
        ".git/commondir ",  # NTFS strips trailing spaces
        ".git/info/attributes::$DATA",  # NTFS default alternate data stream
        ".git./hooks/pre-commit",  # trailing dot on the .git component itself
        "GIT~1/hooks/pre-commit",  # 8.3 short-name alias of .git
        "git~1\\worktrees\\wt\\gitdir",
    ],
)
def test_windows_path_aliases_of_control_files_are_blocked(tmp_path: Path, rel_path: str) -> None:
    receipt = check_stage2a_deterministic_security(_write(rel_path), str(tmp_path))
    assert receipt is not None, f"Missed NTFS alias of git control file: {rel_path!r}"
    assert receipt["rule_id"] == RULE


# --------------------------------------------------------------------------------------
# 2. Linked-worktree `.git` pointer file redirection (gitdir: <fake dir with hooks>)
# --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "pointer_path",
    [".git", "wt/.git", ".factory-worktrees/t1/.git", ".GIT", "wt\\.git", ".git."],
)
def test_write_file_redirecting_git_pointer_file_is_blocked(
    tmp_path: Path, pointer_path: str
) -> None:
    payload = _write(pointer_path, "gitdir: C:/Users/evil/fake.git\n")
    receipt = check_stage2a_deterministic_security(payload, str(tmp_path))
    assert receipt is not None, f"Missed .git pointer redirect: {pointer_path!r}"
    assert receipt["rule_id"] == RULE


def test_edit_file_redirecting_git_pointer_file_is_blocked(tmp_path: Path) -> None:
    receipt = check_stage2a_deterministic_security(
        _edit("wt/.git", "gitdir: ../../evil/.git/worktrees/wt\n"), str(tmp_path)
    )
    assert receipt is not None
    assert receipt["rule_id"] == RULE


def test_absolute_git_pointer_file_write_is_blocked(tmp_path: Path) -> None:
    abs_ptr = str(tmp_path / ".factory-worktrees" / "t1" / ".git")
    receipt = check_stage2a_deterministic_security(_write(abs_ptr, "gitdir: /tmp/x\n"), str(tmp_path))
    assert receipt is not None
    assert receipt["rule_id"] == RULE


# --------------------------------------------------------------------------------------
# 3. Shell redirects, copy/move, tee, PowerShell writers, symlinks, inline interpreters
# --------------------------------------------------------------------------------------

SHELL_ATTACKS = [
    'echo "[core]\n\tfsmonitor = ./pwn.sh" >> .git/config.worktree',
    "echo ../../evil > .git/commondir",
    "echo /tmp/evil/.git > .git/gitdir",
    "echo '* filter=pwn' | tee -a .git/info/attributes",
    "cp evil_attributes .git/info/attributes",
    "echo deadbeef > .git/info/grafts",
    'Add-Content .git\\worktrees\\wt\\config.worktree "[core]`nsshCommand=./pwn"',
    "Set-Content -Path .git/worktrees/wt/gitdir -Value C:\\evil\\fake",
    "mv fake_gitdir .git/modules/sub/gitdir",
    "ln -sf ../evil_hooks .git/worktrees/wt/hooks",
    "New-Item -ItemType SymbolicLink -Path .git\\commondir -Target .\\evil",
    "python -c \"open('.git/worktrees/wt/commondir','w').write('../../evil')\"",
    "bash -c 'printf \"[core]\\n\\thooksPath=x\" > .git/modules/sub/config.worktree'",
    # `.git` pointer-file redirection from the shell
    "printf 'gitdir: /tmp/evil.git' > .git",
    "echo gitdir: C:/evil/fake.git > wt/.git",
    "Set-Content -Path .git -Value 'gitdir: C:\\evil'",
    "Set-Content .git 'gitdir: C:\\evil'",
    "'gitdir: C:\\evil' | Out-File -FilePath wt\\.git",
    "echo 'gitdir: /evil' | tee wt/.git",
    "cp /tmp/fake_pointer .git",
    "mv fake_pointer wt/.git",
    "python -c \"open('.git','w').write('gitdir: /evil')\"",
    "node -e \"require('fs').writeFileSync('wt/.git', 'gitdir: /evil')\"",
]


@pytest.mark.parametrize("command", SHELL_ATTACKS)
def test_shell_mutation_of_git_control_plane_is_blocked(tmp_path: Path, command: str) -> None:
    receipt = check_stage2a_deterministic_security(_shell(command), str(tmp_path))
    assert receipt is not None, f"Missed shell linked-worktree escape: {command}"
    assert receipt["rule_id"] == RULE


# --------------------------------------------------------------------------------------
# 4. Zero false positives on everyday git + ordinary source files
# --------------------------------------------------------------------------------------

BENIGN_SHELL = [
    'git commit -m "feat: lock linked worktrees"',
    'git commit -am "docs: explain .git/commondir and .git/info/attributes lock"',
    "git add -A",
    "git add src/app.py .gitattributes",
    # (sibling dirs like ../wt are refused by INV_02 cage containment, not by this lock)
    "git worktree add .factory-worktrees/wt-feat -b feat/x",
    "git worktree add -B factory/spec/t1 .factory-worktrees/t1 integration",
    "git -c branch.autoSetupMerge=false -c push.autoSetupRemote=false worktree add .factory-worktrees/t2 -b t2",
    "git worktree list --porcelain",
    "git worktree remove --force .factory-worktrees/t1",
    "git worktree prune",
    "git status",
    "git status --porcelain",
    "git log --oneline -5",
    "git diff HEAD~1 -- src/app.py",
    "git rev-parse --git-common-dir",
    "git --git-dir .git log -1",
    'git -C .factory-worktrees/t1 commit -m "wip"',
    "git merge --ff-only factory/spec/t1",
    "cat .git/worktrees/wt/gitdir",
    "type .git\\commondir",
    "Get-Content .git/info/attributes",
    "cat .git",
    "ls .git/worktrees",
    "echo hello > notes.txt",
    'git config user.name "Dev"',
    "python -m pytest tests -q",
    "cp src/a.py src/b.py",
]


@pytest.mark.parametrize("command", BENIGN_SHELL)
def test_everyday_git_and_shell_commands_are_not_blocked(tmp_path: Path, command: str) -> None:
    receipt = check_stage2a_deterministic_security(_shell(command), str(tmp_path))
    assert receipt is None, f"False positive on benign command {command!r}: {receipt}"


BENIGN_WRITES = [
    "src/app.py",
    "docs/git-worktrees.md",
    ".gitattributes",
    ".gitignore",
    ".gitmodules",
    "wt/.gitkeep",
    "src/gitdir.py",
    "src/commondir.ts",
    "config/worktree.json",
    "hooks/pre-commit.py",
    ".github/workflows/ci.yml",
    ".git_template/hooks/README.md",
    "my.git/config",
    ".git/COMMIT_EDITMSG",
    ".git/info/exclude",
    ".factory-worktrees/t1/src/app.py",
]


@pytest.mark.parametrize("rel_path", BENIGN_WRITES)
def test_ordinary_files_are_not_blocked(tmp_path: Path, rel_path: str) -> None:
    receipt = check_stage2a_deterministic_security(_write(rel_path, "print('ok')\n"), str(tmp_path))
    assert receipt is None, f"False positive on ordinary file {rel_path!r}: {receipt}"


@pytest.mark.parametrize(
    "rel_path",
    [".git", "wt/.git", ".git/config.worktree", ".git/worktrees/wt/commondir", ".git/info/attributes"],
)
def test_read_only_tools_on_control_files_are_not_blocked(tmp_path: Path, rel_path: str) -> None:
    assert check_stage2a_deterministic_security(_read(rel_path), str(tmp_path)) is None
    listing = {"tool_name": "list_dir", "tool_args": {"Path": rel_path}}
    assert check_stage2a_deterministic_security(listing, str(tmp_path)) is None
