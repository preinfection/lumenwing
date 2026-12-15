"""Build a fresh disposable guest home for the Xcode package-resolution check.

Usage (WSL, root): python3 tools/source-control/stage_package_home.py <new-home>

The home gets /var/root/dev/ScmApp (an .xcodeproj that depends on file:///var/root/dev/ScmDep,
exactVersion 1.0.0) and /var/root/dev/ScmDep, a local Git repository with one commit tagged 1.0.0.
The commit is made by the host git with the fixture-only identity and fixed dates, so its id is the
same every time; it is printed as JSON. No network, no global Git configuration.
"""
import json, os, shutil, subprocess, sys
from pathlib import Path

FIXTURE = Path(__file__).resolve().parent / 'fixture'
IDENTITY = dict(GIT_AUTHOR_NAME='Lumenwing Fixture', GIT_AUTHOR_EMAIL='fixture@lumenwing.invalid',
                GIT_COMMITTER_NAME='Lumenwing Fixture', GIT_COMMITTER_EMAIL='fixture@lumenwing.invalid',
                GIT_AUTHOR_DATE='1797073200 +0000', GIT_COMMITTER_DATE='1797073200 +0000')


def git(repo, *args):
    env = dict(os.environ, GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL='/dev/null', LC_ALL='C', **IDENTITY)
    return subprocess.run(['git', '-C', str(repo), *args], env=env, check=True, capture_output=True, text=True).stdout.strip()


def main():
    home = Path(sys.argv[1])
    if home.exists():
        raise SystemExit(f'{home} exists; a fresh home must be new')
    dev = home / 'private/var/root/dev'
    dev.mkdir(parents=True)
    (home / 'private/var/root/.lumenwing-scm-no-global-gitconfig').write_text('')
    shutil.copytree(FIXTURE / 'ScmApp', dev / 'ScmApp')
    dep = dev / 'ScmDep'
    shutil.copytree(FIXTURE / 'ScmDep', dep)
    git(dep, 'init', '-q', '-b', 'main')
    git(dep, 'config', 'user.name', IDENTITY['GIT_AUTHOR_NAME'])
    git(dep, 'config', 'user.email', IDENTITY['GIT_AUTHOR_EMAIL'])
    git(dep, 'add', '-A')
    git(dep, 'commit', '-q', '-m', 'ScmDep 1.0.0')
    git(dep, 'tag', '1.0.0')
    print(json.dumps(dict(home=str(home), dependency='/var/root/dev/ScmDep', tag='1.0.0', commit=git(dep, 'rev-parse', 'HEAD'))))


if __name__ == '__main__':
    main()
