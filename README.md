# Pi Windows Desktop

Opt-in desktop tools for Pi running natively on Windows. The package includes the
Python driver. Pi on WSL and other non-Windows hosts registers no desktop tools
or prompt hooks, even if the package is installed.

## Install on Windows

Use Python 3.11 or later. Ensure the `python` on the PATH used to launch Pi is the
same interpreter where you install the requirements.

If you use an older `pi-extensions` release, add `!extensions/windows-desktop/**`
to its package extension filters before enabling this package. AI Agent Kit
applies that filter automatically and preserves an explicit Git install.

Run these commands in PowerShell to install the current pinned revision:

```powershell
$commit = (git ls-remote https://github.com/DysektAI/pi-windows-desktop.git HEAD) -split "\s+" | Select-Object -First 1
pi install "git:github.com/DysektAI/pi-windows-desktop@$commit"
python -m pip install -r "$HOME\.pi\agent\git\github.com\DysektAI\pi-windows-desktop\requirements.txt"
```

If you use a custom Pi profile, run `pi list` to find the installed package path
and use its `requirements.txt`. Start a new Pi session or run `/reload` afterward.

## Tools

- `desktop_screenshot` captures a monitor and returns an image. Use a
  vision-capable model for screenshot interpretation.
- `mouse_click`, `mouse_move`, `mouse_drag`, `mouse_scroll`, and `get_cursor`
  handle pointer input and position.
- `type_text` and `press_hotkey` send keyboard input.
- `list_windows` and `focus_window` discover and focus open windows.

## Desktop server for any agent

`mcp/` holds a small Windows app that gives every MCP client the same desktop tools: T3 Code,
Codex, Claude and others. One app runs, however many clients connect. Each connector keeps
its own screenshot coordinates, so another agent cannot change where its next click will land.
When updating the app, quit and reopen it, then restart any connected clients to use the updated connector.
A connector sends nothing until the app has proved that it is the one that wrote `server.json`.

- **One switch.** The Agents button on your screen, or Ctrl+Alt+End, turns access on or off. Off
  means agents can neither look nor control. On means both, and the server never asks again.
  The switch covers this server only: Pi's own tools listed above run separately and work whether it is on or off.
  It always starts off, and no tool can turn it on: agents cannot click the button or its menus, or press that key combination. A client may still have its own prompts.
- **You can follow it.** The pointer glides to its target and rests there before a click, with a ring
  around it. A light blue outline means an agent is looking, a darker one that it is controlling. It
  stays while the agent thinks and goes away when the agent says it is done, or after 20 seconds
  without a new action (45 when controlling). None of this appears in screenshots, and clicks pass through it.
- **It can work in one go.** `steps` runs up to 30 actions in one call, so there is no wait between them.
  `path` moves the pointer through many points in one smooth motion, for circles, shapes and drawing.
- **It can look at one window.** With `area=window` a picture shows only the window in front with its menus and
  dialogs. That is smaller, sharper and quicker to send than the whole screen.
- **It can read instead of look.** With `look=text` an action returns the names, contents and positions of the buttons,
  fields and text in the front window, so there is no picture to open. It hides password fields, and misses drawings and
  things without a name. Browsers and apps built on them turn on their screen reader support for this.
- **You can stop it.** Press Esc while an agent is controlling the desktop, or up to 45 seconds after its
  last action, and access switches off at once. The button says so while Esc works. That Esc does not
  reach the program below, and an agent pressing Esc itself does not count. Moving the mouse stops a
  pointer action without switching access off.

While access is on, any connected agent sees the whole screen, sends it to its AI provider, and can
click and type as you. Text on a web page can try to mislead an agent, so switch access off when
you are not watching.

Install the requirements, then add this command to a client. It opens the app when needed:

```text
python C:\path\to\pi-windows-desktop\mcp\connect.py
```

Drag the button to move it, or right-click it to hide it to the Windows system tray. The tray
icon shows whether Agents is on or off; click it to show/hide the button, or right-click it
for On/Off, Show/Hide and Quit. Hiding never changes access. Quit switches access off and
keeps the app closed even when clients poll. To reopen it explicitly, double-click
`mcp/open-agents.cmd` (starts off), or run `pythonw mcp/app.py`. Settings, the log and saved
screenshots are in `%USERPROFILE%\.agent-desktop`. Clients that only show text can ask for `as=file` and
open the picture from `screens` there. The newest 50 stay on disk so chats can show them. Delete them
whenever you like.

## Screenshot processing

The driver reads raw display pixels from MSS, optionally resizes the RGB image,
and writes PNG output. It does not decode supplied image files or use Pillow
ImageMath. Keep this path free of ImageMath while the pinned Pillow version
is affected by [GHSA-rr9w-vmjp-9cg9](https://github.com/python-pillow/Pillow/security/advisories/GHSA-rr9w-vmjp-9cg9).
Upgrade the pin when a fixed release is available.

## Development

Use Node 22.19.0 or later in the 22.x line, or Node 23.8.0 or later.
The Pi SDK needs the built-in Zstandard support unavailable in Node 23.0–23.7.

Run `npm ci --ignore-scripts` and `npm run verify`. On Windows the tests use the
driver's read-only cursor command. The Python driver tests run on Windows with
`python -B -m unittest discover -s tests -p "test_*.py"` after installing
`requirements.txt`.

Pi SDK 1.12.0 resolves vulnerable `minimatch` and `@isaacs/nonrecursive-glob-match`
versions, so `package.json` overrides them for development. Drop both overrides
once the SDK requires patched releases. They do not affect the installed package.
