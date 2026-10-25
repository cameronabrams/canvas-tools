# canvas-tools

> Tools built on the Canvas LMS (Instructure) REST API

canvas-tools is a collection of command-line utilities for instructors working
with Canvas courses through its REST API: gradebook, assignments, quizzes and
files. It is at an early stage; the tools themselves are still to be written.

## Install

```bash
git clone git@github.com:cameronabrams/canvas-tools.git
cd canvas-tools
pip install -e .
```

## Authentication

The tools talk to Canvas with a personal access token (Canvas → Account →
Settings → Approved Integrations → New Access Token). Treat the token as a
password: keep it in an environment variable or a config file outside the
repository, and never commit it. `.gitignore` excludes `.env`, `*.token` and
`secrets/` as a backstop, not as a place to keep it.

```bash
export CANVAS_BASE_URL=https://canvas.drexel.edu   # or your institution's Canvas
export CANVAS_API_TOKEN=...   # never commit this
```

Anything that writes to a course (grades, assignments, files) changes a live
Canvas instance; try it against your institution's Canvas test or beta
environment first where you can.

## Documentation

Notes on the Canvas API — authentication, pagination, rate limits and the
endpoints these tools use — are in [docs/canvas-api-notes.md](docs/canvas-api-notes.md).

## Development

```bash
pip install -e '.[test]'
pytest
```

Changes are recorded in [CHANGELOG.md](CHANGELOG.md). Releases are cut with
`./scripts/release.sh <version>`.
