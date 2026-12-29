# canvas-tools

[![PyPI version](https://img.shields.io/pypi/v/drexel-canvas-tools.svg?cacheSeconds=3600)](https://pypi.org/project/drexel-canvas-tools/)
[![Python versions](https://img.shields.io/pypi/pyversions/drexel-canvas-tools.svg?cacheSeconds=3600)](https://pypi.org/project/drexel-canvas-tools/)
[![Tests](https://github.com/cameronabrams/canvas-tools/actions/workflows/tests.yaml/badge.svg)](https://github.com/cameronabrams/canvas-tools/actions/workflows/tests.yaml)
[![Documentation status](https://readthedocs.org/projects/canvas-tools/badge/?version=latest)](https://canvas-tools.readthedocs.io/en/latest/)

**canvas-tools** is a command-line tool for instructors who run courses on
[Canvas LMS](https://www.instructure.com/canvas). It talks to Canvas through
its REST API with your own API token, and needs nothing beyond Python 3.10+.

It was built for courses at Drexel University, and its default Canvas URL is
Drexel's, but it works with any Canvas instance.

Every command that changes Canvas shows exactly what it would do and changes
nothing until you add `--apply`. Afterwards it reads the result back from
Canvas and reports anything that did not take.

```bash
pip install drexel-canvas-tools
canvas-tools auth login
canvas-tools courses
```

```{toctree}
:maxdepth: 2
:caption: Contents

guide
api-notes
reference
changelog
```
