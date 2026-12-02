#!/usr/bin/env python3
"""git reorder — reorder the last N commits of the current branch.

  git reorder                      numbered one-line log of the last commits (1 = newest)
  git reorder 3                    pick a new order for the last 3 commits in your editor
  git reorder 1 3 2                put the last 3 commits in this order, no editor: the numbers
                                   are positions in `git log` (1 = newest), listed newest first
  git reorder a1b2c3 d4e5f6 ...    the same with hashes instead of positions
"""

import os
import shlex
import subprocess
import sys
import tempfile

import click


def git(*args: str) -> str:
    result = subprocess.run(["git", *args], text=True, capture_output=True)

    if result.returncode:
        message = (result.stderr or result.stdout).strip() or f"git {' '.join(args)} failed"
        raise click.ClickException(message)

    return result.stdout.strip()


def require_depth(count: int) -> None:
    if count < 2:
        raise click.ClickException("Nothing to reorder: give at least two commits.")

    if subprocess.run(["git", "rev-parse", "--verify", "--quiet", f"HEAD~{count}"], capture_output=True).returncode:
        available = git("rev-list", "--count", "HEAD")
        raise click.ClickException(f"Cannot reorder the last {count} commits: the branch has only {available}, and the root commit must stay put.")


def numbered_log(count: int) -> None:
    lines = git("log", f"--max-count={count}", "--format=%C(auto)%h%d %s").splitlines()

    for position, line in enumerate(lines, start=1):
        click.echo(f"{position:>3}  {line}")


@click.command(context_settings={"help_option_names": ["-h", "--help"]})
@click.argument("commits", nargs=-1, metavar="[N | POSITION... | HASH...]")
@click.option("--dry-run", is_flag=True, help="Show the resulting order instead of rebasing.")
def reorder(commits: tuple[str, ...], dry_run: bool) -> None:
    """Reorder the last commits of the current branch.

    Without arguments, prints the last commits numbered from the newest,
    so you can see the positions. A single number N opens the interactive rebase for the last N commits.
    Several numbers are positions in `git log` (1 = newest) listed in the
    new order, newest first: `git reorder 1 3 2` swaps the second and
    third commit. Hashes work the same way instead of positions. Neither
    opens an editor. Uncommitted changes are stashed around the rebase.
    """
    git("rev-parse", "--is-inside-work-tree")

    if not commits:
        numbered_log(10)
        return

    if len(commits) == 1 and commits[0].isdigit():
        count = int(commits[0])
        require_depth(count)
        command = ["git", "rebase", "--interactive", "--autostash", f"HEAD~{count}"]

        if dry_run:
            click.echo(shlex.join(command))
            return

        os.execvp("git", command)

    count = len(commits)
    require_depth(count)
    recent = git("rev-list", "--max-count", str(count), "HEAD").splitlines()
    wanted: list[str] = []

    positional = all(ref.isdigit() for ref in commits)

    for ref in commits:
        if positional:
            if not 1 <= int(ref) <= count:
                raise click.ClickException(f"Position {ref} is out of range: give each of 1…{count} exactly once.")

            sha = recent[int(ref) - 1]
        else:
            sha = git("rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")

        if sha not in recent:
            raise click.ClickException(f"{ref} is not among the last {count} commits.")

        if sha in wanted:
            raise click.ClickException(f"{ref} is listed twice.")

        wanted.append(sha)

    if wanted == recent:
        click.echo("Already in that order.")
        return

    todo = "".join(f"pick {sha} {git('log', '-1', '--format=%s', sha)}\n" for sha in reversed(wanted))

    if dry_run:
        click.echo("New order:")
        for position, sha in enumerate(wanted, start=1):
            click.echo(f"{position:>3}  {git('log', '-1', '--format=%C(auto)%h%d %s', sha)}")
        return

    with tempfile.NamedTemporaryFile("w", suffix=".todo", delete=False) as handle:
        handle.write(todo)
        todo_path = handle.name

    try:
        env = {**os.environ, "GIT_SEQUENCE_EDITOR": f"cp {shlex.quote(todo_path)}"}
        result = subprocess.run(["git", "rebase", "--interactive", "--autostash", f"HEAD~{count}"], env=env)
    finally:
        os.unlink(todo_path)

    if result.returncode:
        raise click.ClickException("Rebase stopped — resolve and `git rebase --continue`, or `git rebase --abort` to put everything back.")

    numbered_log(count)


if __name__ == "__main__":
    reorder()
