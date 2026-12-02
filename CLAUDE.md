# CLAUDE.md

Guidance for working in this repository. Read all of it before changing code or making a commit.

## Project

**AutoTyper** is a Windows desktop app (Python 3.11+, CustomTkinter) that types text and code into the focused window with human-like timing. It must work through AnyDesk, RDP and TeamViewer, so it sends hardware scan codes instead of virtual keys. It is a rewrite of the original `auto.py` console script.

Main features:

- **Typer tab:** several fields per session, each set to Text or Code, typed in order.
- **Timing:** a speed preset (Low / Normal / High) or a total duration, never both at once.
- **Hidden-character check:** detect, highlight and clean invisible or untypeable characters before typing.
- **Stop / Resume / End run**, with a focus lock on the target window.
- **History:** every run can be saved with a title and task type, then searched and loaded again.
- **Settings** that persist between runs.

Out of scope: reading the remote screen (OCR), mouse automation, non-Windows support, cloud sync.

## Layout

```
app.py                  entry point
autotyper/
  ui/                   tabs, dialogs, progress pill
  engine/keyboard.py    Win32 scan-code key sending, behind an interface
  engine/focus.py       target-window focus lock, behind an interface
  engine/clock.py       real and virtual clocks
  engine/simulated.py   SimulatedEditor used by tests to verify typed output
  engine/humanizer.py   timing and typo model
  engine/pacing.py      speed presets and total-time controller
  engine/code_mode.py   newlines, indentation and editor compensation
  engine/session.py     typing session: focus lock, Stop/Resume, typos and pacing
  text/sanitizer.py     hidden-character detection and cleaning
  runner.py             run planning and the worker-thread run controller
  storage/history.py    SQLite history
  storage/settings.py   settings.json
  alarm.py              local alarm sound
  system.py             keep awake, focus-free pill, notifications and F9/F10 hotkeys
tests/
```

Windows-only calls (`user32`, `kernel32`, `shell32`, `winsound`, `msvcrt`) stay inside `engine/keyboard.py`, `engine/focus.py`, `alarm.py` and `system.py`, so the rest of the code imports and tests on any OS.

Build in small steps: engine and tests first, UI after.

## Engine rules (must always hold)

1. Send keys with `SendInput` and `KEYEVENTF_SCANCODE` through ctypes. The `INPUT` struct includes the `MOUSEINPUT` union member so its size is correct on 64-bit Python. Never type with pyautogui, keyboard, pynput or similar libraries.
2. **Output invariant:** the text that ends up in the target equals the cleaned input. This holds with typos and corrections on, and after any number of Stop/Resume cycles at any point (mid-typo, mid-indentation fix, while Shift is held).
3. Never skip a character silently. Characters the current keyboard layout can't type (`VkKeyScanW` returns -1) block the start until they are removed or replaced.
4. Before every key-down, check the stop flag and the foreground window. If the target has lost focus, stop and send nothing more. Every key that went down gets its key-up, and every stop releases all held keys (no stuck Shift).
5. A stop takes effect within 100 ms, so every wait (pauses, countdowns) can be interrupted.
6. Resume continues from the exact character where typing stopped, and only into the original target window. If the target doesn't have focus, wait until it does, then wait the resume delay (default 2 s). Any uncorrected typo keys are backspaced first.
7. Typing runs on a worker thread. The UI is updated through a thread-safe queue and `after()`, and never freezes. Stop and Resume use thread-safe events.
8. No global mutable state: engine state lives in objects (no `STATE` dict). The keyboard and the focus check are interfaces, so tests can use a `SimulatedEditor` (an in-memory buffer that can imitate auto-indent, auto-closed brackets and quotes, and smart Home) and a fake focus source.
9. Keep the character of the human-like timing model: drifting tempo, word bursts, letter-pair and finger rhythm, Shift reach, fatigue, sentence/comma/word/thinking/distraction pauses, and realistic typos that are always corrected.

## Feature rules

### Text and Code modes

- **Text:** prose rhythm, typos on. The newline key is a setting (Enter or Shift+Enter, default Shift+Enter).
- **Code:**
  - Newlines are always plain Enter. Line endings are converted to LF.
  - Detect how the source is indented (tabs or spaces, unit of 2, 4 or 8). Type indentation as one Tab per level or as spaces. Tab width is a setting.
  - An editor strategy setting:
    - **Raw** types exactly what's in the source (editor auto-indent and auto-close off, or a plain text box).
    - **Compensate** removes what the editor inserted after each Enter (auto-indent, auto-closed brackets and quotes, braces pushed below the cursor), then types the exact indentation. Assume typing starts in an empty document, so anything right of or below the cursor was inserted by the editor. Compensate must never delete source text or join lines, even when the editor inserted nothing. Watch for smart-Home toggling and for Backspace at column 0.
  - Dismiss autocomplete (Esc before Enter and Tab), on by default.
  - Slower around symbols, pauses at line ends, blank lines and before blocks, and a lower typo rate. Typos only on letters and digits in identifiers, comments and strings. When a typo isn't noticed straight away, the extra keys never cross a symbol, bracket or quote.
  - An **Indent test** button types a built-in sample so the user can pick the right strategy.
  - A help panel lists the VS Code settings that make Raw exact: `editor.autoIndent: none`, `editor.autoClosingBrackets/Quotes: never`, `editor.formatOnType: false`, `editor.acceptSuggestionOnEnter: off`, and `tabSize`/`insertSpaces` matching the source.

### Timing (exactly one mode at a time)

- **Speed** presets, as overall WPM including pauses (editable in Settings): Low 15–25, Normal 30–40, High 50–65. Code mode applies a slower multiplier.
- **Total time** (hours, minutes, optional seconds) for the whole run:
  - Finish within ±2% or ±30 s of the target, whichever is larger, including pauses and typo fixes. Stopped time doesn't count.
  - Before the run starts, show the required WPM. Block the start if it needs more than about 90 WPM, or less than about 5 WPM unless "allow long breaks" is on.
  - Pacing works as a feedback loop: recalculate after each word or line and adjust the tempo within limits.
  - Put extra time mostly into natural pauses, not evenly into every key. When time is short, cut pauses first, then the gaps between keys, but never below a floor.
- Both modes show an estimate and a finish time before the run starts.

### Hidden characters

The check runs when content changes (debounced), when Start is pressed, and from each field's **Check** button. It lists findings by category with line:column positions, highlights them, and can show whitespace. **Clean** applies the selected fixes in one step that can be undone, and reports what changed.

| Category | Default action |
|---|---|
| Zero-width and invisible: U+200B–U+200D, U+2060, U+FEFF, U+180E, U+00AD | remove |
| Bidi controls: U+200E, U+200F, U+202A–U+202E, U+2066–U+2069 | remove |
| Unusual spaces: U+00A0, U+202F, U+2000–U+200A, U+3000 | replace with a normal space |
| Control characters other than `\n` and `\t`, stray `\r` | remove |
| Smart quotes, en/em dashes, ellipsis | convert to ASCII |
| Cyrillic or Greek lookalikes inside Latin words | flag only |
| Trailing whitespace | remove in Code mode |
| Indentation mixing tabs and spaces | flag |
| Characters the current layout can't type | flag, blocks Start |

### Runs

- Fields are typed in order. Between fields, wait for Resume (default) or continue after N seconds.
- Countdown before the run starts (default 10 s). The window then shrinks to an always-on-top progress pill. Its Stop, Resume and End run buttons don't take focus when clicked.
- Hotkeys: F9 toggles Stop/Resume, F10 ends the run. Moving the mouse to the top-left screen corner also stops typing (it can be resumed), because AnyDesk may capture hotkeys.
- When focus is lost, show "Stopped: focus moved to <window title>" and play an alert with a Windows notification (on by default).
- Progress shows a bar, percent, characters done/total, current field, state (Typing / Stopped / Waiting for target), elapsed time, time left, live WPM and finish time.
- Keep the alarm (on/off, start percent, custom WAV, maximum minutes to ring) and the sleep prevention during runs.
- The app can only see focus on this PC (for example the AnyDesk window), not inside the remote session. Document this in the README.

### Saving and history

- When a run finishes, show the save dialog. After **End run**, offer to save what was typed so far. The dialog has a required title (pre-filled from the first line and the date), a task type (Text / Code / Mixed, pre-selected from the fields) and optional notes.
- Each entry stores:
  - title, task type and notes
  - every field (name, type, and the content as typed, after cleaning)
  - timing mode and value
  - start and end times, duration excluding stops, character count and average WPM
  - number of stops and status (completed or ended early)
  - a summary of the hidden-character check
- History tab: search by title or content, filter by type and date, sort by date, read-only view, Load into Typer, Duplicate, Rename, Delete (with confirmation), Export JSON.
- Storage: `%APPDATA%\AutoTyper\history.db` (SQLite) and `%APPDATA%\AutoTyper\settings.json`.

### UI

- CustomTkinter with rounded corners (radius about 10) on every frame, button, entry, text box and dialog.
- Simple and clean: one accent color, light/dark theme following Windows, DPI-aware.
- Tabs: Typer, History, Settings. Settings save automatically and have a Reset to defaults button.
- Don't spend long on visual polish.

## Code quality

Quality is non-negotiable. Never commit code that fails a check, breaks a test or adds untested behavior.

Before every commit, all of these must pass:

```
ruff check .
ruff format --check .
mypy app.py autotyper
pytest
```

- New behavior comes with tests, and every bug fix comes with a regression test.
- Never skip, weaken or delete a test to make it pass.
- Required test coverage: the sanitizer, the pacing math, the typo invariant, Code mode against `SimulatedEditor`, and random Stop/Resume and focus-loss cycles.
- Type hints on all functions. No bare `except`, no commented-out code, no leftover debug prints (use `logging`).
- Runtime dependency: `customtkinter` only (`requirements.txt`). Dev tools: `pytest`, `ruff`, `mypy` (`requirements-dev.txt`).

## Git rules (every commit, no exceptions)

### Branch

- Work on `dev` and push to `dev` only: `git push origin dev`.
- Don't commit to or push `main`, and never force-push, unless the user asks.

### Identity

Author and committer must both be `joeetzkorn <etzkornjoe@gmail.com>`. Set this once per clone:

```
git config user.name "joeetzkorn"
git config user.email "etzkornjoe@gmail.com"
```

Make sure no `GIT_AUTHOR_*` or `GIT_COMMITTER_*` environment variables override it.

### Unsigned commits

Every commit is unsigned: no GPG or SSH signature. Set this once per clone, and also pass `--no-gpg-sign` on every commit:

```
git config commit.gpgsign false
git config tag.gpgsign false
git commit --no-gpg-sign -m "<type>(<scope>): <description>"
```

GitHub shows an "Unverified" badge on commits signed with a key it can't match to the account. Unsigned commits show no badge, as long as vigilant mode is off in the GitHub account settings.

### Commit messages

- Format: `<type>(<scope>): <description>`. The scope is optional.
- Types: `feat`, `fix`, `docs`, `style`, `refactor`, `perf`, `test`, `build`, `ci`, `chore`, `revert`.
- Exactly one sentence on one line. No body and no trailers (no `Co-Authored-By`, `Signed-off-by` or "Generated with" lines).
- Professional, as written by a senior developer: imperative mood, lowercase description, no trailing period, specific about what changed, 72 characters or fewer.
- Never put a Claude session link, or any other claude.ai link, in a commit: not in the message and not in the files.
- Never use the word "sprint" in commit messages or code comments.

Examples:

```
feat(tools): add tool checkout 4-stage flow
fix(auth): handle expired PIN lockout correctly
docs: update API swagger descriptions
feat(engine): stop typing when the target window loses focus
fix(code-mode): prevent auto-indent from doubling leading whitespace
```

### Checks before committing and pushing

1. Run the quality gates above.
2. These must print nothing:

   ```
   git diff --cached -- . ':(exclude)CLAUDE.md' | grep -iwE 'sprints?'
   git diff --cached -- . ':(exclude)CLAUDE.md' | grep -iE 'claude\.ai'
   ```

3. After committing, check the commit:

   ```
   git log -1 --format='%an <%ae> | %cn <%ce> | sig=%G? | %s'
   git log -1 --format=%b
   ```

   The first line must show `joeetzkorn <etzkornjoe@gmail.com>` twice and `sig=N`. The second command must print nothing (no body, no trailers).
4. Before pushing, check every commit that will go out:

   ```
   git log origin/dev..HEAD --format='%h %an <%ae> | %cn <%ce> | sig=%G? | %s'
   ```

   Fix any commit that breaks a rule (amend or reword it) before pushing. Only rewrite commits that haven't been pushed yet.
