# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "ruamel.yaml",
# ]
# ///
"""
Check that the non-feedstock GitHub teams and repositories of the organization are exactly
the ones mentioned in the team YAML files.

- Teams: `resources.teams` in teams/*.yml (except dissolved teams) and the `teams` keys of
  teams/__orphaned__.yml. Feedstock teams are ignored: their description ends with
  "contributors!", or match `*-packagers` slugs.
- Repositories: `resources.repos` in teams/*.yml (except dissolved teams) and the `repos`
  keys of teams/__orphaned__.yml. Feedstock repositories end with "-feedstock"; they are
  ignored on both sides. Temporary private forks for security advisories (`-ghsa-`) too.

Lists the organization resources with the `gh` CLI (REST API), so it needs `gh` and an
authenticated session (e.g. GH_TOKEN) with the organization permission `Members: read` and
access to all repositories.

This can take a few minutes to run (~10 or so).
"""

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

from ruamel.yaml import YAML


def gh_list(path: str, jq: str, *fields: str) -> set[str]:
    """Lowercased output lines of `gh api --paginate` on a REST list endpoint."""
    cmd = ["gh", "api", "--paginate", "-X", "GET", path, "-f", "per_page=100"]
    for field in fields:
        cmd += ["-f", field]
    print(f"Listing {path} with gh (this can take a few minutes)...", flush=True)
    result = subprocess.run([*cmd, "--jq", jq], capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(f"`gh api {path}` failed: {result.stderr.strip()}")
    return {line.strip().lower() for line in result.stdout.splitlines() if line.strip()}


def is_feedstock_repo(name: str) -> bool:
    return name.lower().endswith("-feedstock") or "-ghsa-" in name.lower()


def github_teams(org: str) -> set[str]:
    """Slugs of the teams in the organization that are not feedstock teams."""
    teams = gh_list(
        f"/orgs/{org}/teams",
        '.[] | select((.description // "") | endswith("contributors!") | not) | .slug',
    )
    # *-packagers teams are self-managed; creation happens via admin-requests
    teams = {team for team in teams if not teams.endswith("-packagers")}
    if org == "conda-forge":
        teams.add("all-members")
    return teams


def github_repos(org: str) -> set[str]:
    """Names of the repositories in the organization that are not feedstocks."""
    return gh_list(
        f"/orgs/{org}/repos",
        '.[] | select(.name | (endswith("-feedstock") or contains("-ghsa-")) | not)'
        " | .name",
        "type=all",
    )


def yaml_mentions(org: str, teams_dir: Path) -> tuple[set[str], set[str]]:
    """Team slugs and non-feedstock repository names of the organization in the YAMLs."""
    yaml = YAML(typ="safe")
    teams, repos = set(), set()
    for path in sorted(teams_dir.glob("**/*.y*ml")):
        if path.suffix not in (".yml", ".yaml"):
            continue
        data = yaml.load(path.read_text(encoding="utf-8")) or {}
        if path.name.startswith("__"):
            mentioned_teams = data.get("teams") or {}
            mentioned_repos = data.get("repos") or {}
        elif data.get("dissolved"):
            continue
        else:
            resources = data.get("resources") or {}
            mentioned_teams = resources.get("teams") or ()
            mentioned_repos = resources.get("repos") or ()
        for mentioned, names in ((mentioned_teams, teams), (mentioned_repos, repos)):
            for item in mentioned:
                item_org, _, name = item.partition("/")
                if item_org == org:
                    names.add(name.lower())
    return teams, {repo for repo in repos if not is_feedstock_repo(repo)}


def report(kind: str, org: str, teams_dir: Path, in_github: set, in_yamls: set) -> bool:
    """Print the differences for one kind of resource. Return True if they match."""
    undescribed = sorted(in_github - in_yamls)
    unknown = sorted(in_yamls - in_github)
    if undescribed:
        print(
            f"::error::{len(undescribed)} non-feedstock {kind} in {org} are not described "
            f"in {teams_dir}/. Add them to a team YAML file, or to "
            f"{teams_dir}/__orphaned__.yml:"
        )
        print("\n".join(f"  - {org}/{name}" for name in undescribed))
    if unknown:
        print(
            f"::error::{len(unknown)} {kind} mentioned in {teams_dir}/ are not among the "
            f"non-feedstock {kind} of {org}. They don't exist, or they look like feedstocks:"
        )
        print("\n".join(f"  - {org}/{name}" for name in unknown))
    if not (undescribed or unknown):
        print(f"All {len(in_github)} non-feedstock {kind} in {org} are described.")
    return not (undescribed or unknown)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--org", default="conda-forge")
    parser.add_argument("--teams-dir", default="teams", type=Path)
    args = parser.parse_args(argv)

    if not shutil.which("gh"):
        print(
            "::error::The GitHub CLI (`gh`) is needed to list the organization resources."
        )
        return 1

    yaml_teams, yaml_repos = yaml_mentions(args.org, args.teams_dir)
    try:
        in_github_teams = github_teams(args.org)
        in_github_repos = github_repos(args.org)
    except RuntimeError as exc:
        print(
            f"::error::Could not list the teams and repositories of {args.org}: {exc}"
        )
        return 1
    teams_ok = report("teams", args.org, args.teams_dir, in_github_teams, yaml_teams)
    repos_ok = report("repos", args.org, args.teams_dir, in_github_repos, yaml_repos)
    return 0 if teams_ok and repos_ok else 1


if __name__ == "__main__":
    sys.exit(main())
