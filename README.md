# AutoTyper

AutoTyper is a Windows desktop app that types text and code into the focused window with human-like timing. It sends hardware scan codes, so it also works through AnyDesk, RDP and TeamViewer.

The project is in development. See `CLAUDE.md` for the scope, the engine rules and the contribution rules.

## Development setup

Python 3.11 or newer is required.

```
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements-dev.txt
```

## Checks

All of these must pass before every commit:

```
ruff check .
ruff format --check .
mypy autotyper
pytest
```
