# AutoTyper

AutoTyper is a Windows desktop app that types text and code into the focused window with human-like timing. It sends hardware scan codes, so it also works through AnyDesk, RDP and TeamViewer, which ignore ordinary simulated key presses.

## Features

- **Several fields per run**, each set to Text or Code, typed in order.
- **Human-like typing**: drifting tempo, word bursts, letter-pair rhythm, fatigue, thinking pauses, and realistic typos that are always corrected.
- **Code mode** keeps indentation exact, even in editors that auto-indent and auto-close brackets.
- **Timing**: a speed preset (Low, Normal, High) or a total duration for the whole run, never both.
- **Hidden-character check**: finds zero-width characters, odd spaces, smart quotes, lookalike letters and characters your keyboard can't type, highlights them and cleans them.
- **Stop, Resume and End run** at any time. Typing stops by itself when the target window loses focus.
- **History** of saved runs with search, filters, rename, duplicate, delete and JSON export.
- **Alarm** on this PC near the end of a long run, and sleep prevention while typing.

## Requirements

- Windows 10 or 11
- Python 3.11 or newer (from python.org, which includes tkinter)
- The same keyboard layout on this PC and on the remote PC

## Install and run

```
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python app.py
```

## Build a single .exe

```
pip install pyinstaller
pyinstaller autotyper.spec
```

The program is written to `dist\AutoTyper.exe`.

## Using AutoTyper

1. **Add your content.** Paste it into a field and choose **Text** or **Code**. Use **+ Add field** for more parts; they're typed in order, and between fields AutoTyper waits for **Resume** (or continues by itself, see Settings).
2. **Check it.** The badge next to each field shows hidden or untypeable characters, which are highlighted in the text. **Clean** lets you choose what to fix; **Undo clean** or Ctrl+Z restores the original. **Show whitespace** marks spaces and tabs.
3. **Choose the timing.** Either a speed preset, or a total time in hours, minutes and seconds. The estimate below shows how long the run takes, when it finishes and the speed it needs. A total time that would need more than about 90 WPM, or less than about 5 WPM, is refused unless you turn on **Allow long breaks**.
4. **Start.** Press **Type all** (or **Type this field** on one field). During the countdown (10 seconds by default), click into the target window, for example the AnyDesk window with your editor.
5. **Watch the progress pill.** The main window hides and a small bar shows progress, time left, speed and the finish time.

### Stop, Resume and End run

- **F9** stops and resumes. **F10** ends the run. The pill has the same buttons, and clicking them doesn't take focus from the target window.
- Moving the mouse into the **top-left corner** of the main screen also stops typing. Use it if AnyDesk captures F9 and F10.
- Typing stops by itself, before the next key, when the target window loses focus. The pill shows which window took focus, and you get a sound and a Windows notification (you can turn these off in Settings).
- **Resume** continues from the exact character where typing stopped, and only into the same window. Go back to it with Alt+Tab or by clicking its title bar: clicking inside the text would move the cursor there.
- After the run, or after **End run**, a dialog asks for a title, task type and notes, and saves the run to the history.

### Typing code

Code fields always use plain Enter for new lines and keep indentation exact. Two strategies are available in Settings:

- **Compensate** (default) removes whatever the editor inserts by itself after each Enter: auto-indent, auto-closed brackets and quotes, and braces pushed down a line. It clears everything after the cursor, so **always start in an empty file**.
- **Raw** types exactly what's in the field. Use it in plain text boxes, or in an editor with its automatic features turned off. For VS Code, these settings make Raw exact:

  ```json
  "editor.autoIndent": "none",
  "editor.autoClosingBrackets": "never",
  "editor.autoClosingQuotes": "never",
  "editor.formatOnType": false,
  "editor.acceptSuggestionOnEnter": "off",
  "editor.acceptSuggestionOnCommitCharacter": false
  ```

  Also set `editor.tabSize` and `editor.insertSpaces` to match your code.

**Dismiss autocomplete** (on by default) presses Esc before Enter and Tab, so suggestion popups and inline suggestions are not accepted. Turn it off for Jupyter notebooks, where Esc leaves edit mode.

**Indentation** can be typed as spaces or as one Tab per level (Settings). **Indent test** on the Typer tab types a short Python and JavaScript sample, so you can check the result in your editor before a real run.

## Where data is stored

Everything is stored in `%APPDATA%\AutoTyper`:

- `settings.json`: your settings
- `history.db`: saved runs (SQLite)
- `autotyper.log`: errors and warnings

## Troubleshooting

- **Nothing is typed.** If the target window runs as Administrator, run AutoTyper as Administrator too; Windows blocks keys sent to elevated windows.
- **Wrong characters appear.** The keyboard layout on this PC and on the remote PC must match.
- **Typing doesn't stop when I switch windows inside the remote session.** AutoTyper only sees focus on this PC, such as the AnyDesk window. It can't see focus changes inside the remote session.
- **F9 and F10 do nothing.** AnyDesk may capture them. Use the pill's buttons or the top-left mouse corner instead.
- **Some characters "can't be typed".** The current keyboard layout has no key for them. Start offers to replace them with the closest typeable text, or to remove them.
- **Indentation is wrong in code.** Use Compensate with an empty file, or switch your editor's automatic features off and use Raw. Run **Indent test** to check.

## Development

See `CLAUDE.md` for the project rules. Set up a development environment with:

```
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements-dev.txt
```

All of these must pass before every commit:

```
ruff check .
ruff format --check .
mypy app.py autotyper
pytest
```

The tests in `tests/ui` open windows, so they need a display. On a Linux machine without one, run them with `xvfb-run pytest`.
