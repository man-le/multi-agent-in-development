"""Work copies. Agents never touch your repository: each one works in its own clone.

Changes come back as patches made by git, not from what an agent says it changed.
"""
from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

# A repository can carry instructions or tool settings for agents. They would change how the agents
# on this workflow behave, so they are left out of the work copies. Your repository is not changed.
HIDDEN = (".agents", ".claude", ".codex", ".cursor", ".copilot", ".mcp.json", ".vscode/mcp.json", ".github/mcp.json",
          ".github/skills", ".github/agents", ".github/hooks", ".github/instructions", ".github/copilot-instructions.md",
          ".github/copilot", ".cursorrules")
HIDDEN_ANYWHERE = ("AGENTS.md", "AGENTS.override.md", "CLAUDE.md", "CLAUDE.local.md", "GEMINI.md")

GIT = ["git", "-c", "core.hooksPath=.git/no-hooks", "-c", "core.autocrlf=false", "-c", "core.safecrlf=false",
       "-c", "core.longpaths=true", "-c", "core.quotepath=false", "-c", "commit.gpgsign=false",
       "-c", "user.name=agents", "-c", "user.email=agents@localhost", "-c", "core.fsmonitor=false"]


class SandboxError(Exception):
    pass


def git(folder: Path, *args: str, stdin: str | None = None, env: dict | None = None, check: bool = True) -> str:
    full = {**{k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
            "GIT_TERMINAL_PROMPT": "0", "GIT_LFS_SKIP_SMUDGE": "1", **(env or {})}
    try:
        done = subprocess.run([*GIT, *args], cwd=folder, input=None if stdin is None else stdin.encode("utf-8", "surrogateescape"),
                              stdin=subprocess.DEVNULL if stdin is None else None, capture_output=True, env=full, timeout=600)
    except FileNotFoundError as err:
        raise SandboxError("git is not installed, or not on the PATH.") from err
    if check and done.returncode != 0:
        raise SandboxError(f"git {args[0]} failed: {done.stderr.decode(errors='replace').strip()[:600]}")
    return done.stdout.decode("utf-8", "surrogateescape")


def remove_tree(folder: Path) -> None:
    """Git marks its files read-only, which stops a normal delete on Windows."""
    def retry(function, path, _):
        try:
            os.chmod(path, stat.S_IWRITE)
            function(path)
        except OSError:
            pass
    if folder.exists():
        shutil.rmtree(folder, onexc=retry) if sys.version_info >= (3, 12) else shutil.rmtree(folder, onerror=retry)



def _is_hidden(path: str) -> bool:
    lower = path.lower()
    return (any(lower == h.lower() or lower.startswith(h.lower() + "/") for h in HIDDEN)
            or lower.rsplit("/", 1)[-1] in {h.lower() for h in HIDDEN_ANYWHERE})


class Sandbox:
    def __init__(self, repo: Path | None, folder: Path):
        self.repo, self.folder = repo, folder
        self.notices: list[str] = []
        folder.mkdir(parents=True, exist_ok=True)
        self.base = folder / "base"
        if repo is None:
            self.base.mkdir()
            git(self.base, "init", "-q")
        else:
            self._clone_repo(repo)
        git(self.base, "commit", "-q", "--allow-empty", "--no-verify", "-am", "start of the run")
        self.start = git(self.base, "rev-parse", "HEAD").strip()

    def _clone_repo(self, repo: Path) -> None:
        if git(repo, "rev-parse", "--is-inside-work-tree", check=False).strip() != "true":
            raise SandboxError(f"{repo} is not a git repository.")
        top = Path(git(repo, "rev-parse", "--show-toplevel").strip())
        self.repo = top
        self.head = git(top, "rev-parse", "--verify", "-q", "HEAD", check=False).strip()
        if not self.head:
            raise SandboxError(f"{top} has no commit yet. Commit your files once, then run again.")
        if git(top, "status", "--porcelain").strip():
            self.notices.append("Your repository has changes that are not committed. The agents work from the last commit and do not see them.")
        git(self.folder, "clone", "-q", "--no-hardlinks", "--single-branch", str(top), "base")
        git(self.base, "checkout", "-q", "--detach", self.head)
        git(self.base, "remote", "remove", "origin")
        hidden = [f for f in self.files() if _is_hidden(f)]
        if hidden:
            git(self.base, "rm", "-q", "-r", "-f", "--pathspec-from-file=-", stdin="\n".join(hidden))
            self.notices.append(f"{len(hidden)} file(s) with settings for other agent tools were left out of the work copies, "
                                f"such as {hidden[0]}. They stay in your repository.")

    def files(self) -> list[str]:
        return [f for f in git(self.base, "ls-files", "-z").split("\0") if f]

    def copy(self, name: str, *patches: str) -> Path:
        """A fresh work copy for one agent, with earlier patches already in it."""
        target = self.folder / name
        remove_tree(target)
        git(self.folder, "clone", "-q", "--no-hardlinks", "base", name)
        git(target, "remote", "remove", "origin")
        (target / ".git" / "info").mkdir(exist_ok=True)
        (target / ".git" / "info" / "exclude").write_text(
            "/.agent-job/\n__pycache__/\n.pytest_cache/\nnode_modules/\n.scannerwork/\n.sonarqube/\n", encoding="utf-8")
        for patch in patches:
            self.apply(target, patch)
        git(target, "add", "-A")
        git(target, "commit", "-q", "--allow-empty", "--no-verify", "-m", "work so far")
        return target

    @staticmethod
    def apply(folder: Path, patch: str) -> None:
        """Raises SandboxError when the patch does not fit. The folder is then left as it was."""
        if not patch.strip():
            return
        before = git(folder, "stash", "create", check=False).strip()
        try:
            git(folder, "apply", "--3way", "--whitespace=nowarn", "-", stdin=patch)
        except SandboxError:
            git(folder, "reset", "-q", "--hard")
            git(folder, "clean", "-fdq")
            if before:
                git(folder, "stash", "apply", "--index", before, check=False)
            raise

    def changes(self, folder: Path, since: str | None = None) -> str:
        """Everything that changed in a work copy, as a patch. Agent settings files are never included."""
        git(folder, "add", "-A")
        since = since or "HEAD"
        names = [n for n in git(folder, "diff", "--cached", "--name-only", "--no-renames", "-z", since).split("\0") if n]
        dropped = [n for n in names if _is_hidden(n)]
        if dropped:
            self.notices.append(f"An agent changed {', '.join(dropped[:3])}. Settings files for agents are never part of the result.")
        keep = [n for n in names if n not in dropped]
        if not keep:
            return ""
        patch = ""
        for start in range(0, len(keep), 100):        # short command lines, for Windows
            patch += git(folder, "diff", "--cached", "--binary", "--no-renames", "--no-ext-diff", "--no-textconv", "--no-color",
                         since, "--", *[f":(literal){n}" for n in keep[start:start + 100]])
        return patch

    def changed_files(self, folder: Path) -> list[str]:
        git(folder, "add", "-A")
        return [n for n in git(folder, "diff", "--cached", "--name-only", "--no-renames", "--diff-filter=d", "-z", self.start).split("\0") if n]

    def create_branch(self, branch: str, patch: str, message: str) -> str:
        """Commit the patch on a new branch in the user's repository. The checked-out files do not change."""
        index = self.folder / "branch.index"
        env = {"GIT_INDEX_FILE": str(index)}
        git(self.repo, "read-tree", self.head, env=env)
        git(self.repo, "apply", "--cached", "--whitespace=nowarn", "-", stdin=patch, env=env)
        tree = git(self.repo, "write-tree", env=env).strip()
        # The commit is made in the user's own name, from their git settings.
        done = subprocess.run(["git", "-c", "commit.gpgsign=false", "commit-tree", tree, "-p", self.head], cwd=self.repo,
                              input=message.encode(), capture_output=True)
        if done.returncode != 0:
            raise SandboxError(f"git could not make the commit: {done.stderr.decode(errors='replace').strip()[:300]}")
        git(self.repo, "update-ref", f"refs/heads/{branch}", done.stdout.decode().strip(), "0" * 40)
        index.unlink(missing_ok=True)
        return branch

    def close(self) -> None:
        remove_tree(self.folder)
