#!/bin/sh
set -eu
cd "$(dirname "$0")"
mkdir -p dist
python3 - <<'PY'
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

files = [Path(s) for s in """
.env.example .gitignore .dockerignore README.md TEAM.md DEMO.md DESIGN.md LICENSE-RCS
Dockerfile compose.yaml main.py simulator.py requirements.txt Start.command run.sh demo.sh package.sh
""".split()]
for name,pattern in [('fleet','*.py'),('static','*.html'),('static','*.js'),('static','*.css'),('tests','*.py'),('docs','*.md'),('.github/workflows','*.yml')]:
    files.extend(sorted(Path(name).glob(pattern)))
target=Path('dist/hse-rcs.zip')
with ZipFile(target,'w',ZIP_DEFLATED) as archive:
    for path in files:
        archive.write(path,'hse-rcs/'+str(path))
with ZipFile(target) as archive:
    assert archive.testzip() is None
    print(target.resolve(),len(archive.namelist()),'files')
PY
