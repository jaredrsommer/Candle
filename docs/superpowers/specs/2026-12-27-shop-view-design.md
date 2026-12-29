# Shop view for Candle: design

Status: approved by the owner on 2026-12-27.
Mockup: `2026-12-27-shop-view-mockup.html` in this folder (open it in a browser, screen A).

## Why

The owner runs a 3018 router with GRBL and Candle on an old shop PC (Athlon II X2 220). They want a
better-looking, dark, easier interface. The current window shows every panel at once: small position
numbers, small buttons, and a console and program table that are rarely needed during a job.

Known trouble from past jobs: a zero that was lost after a job ended, a 3D view at about 5 fps on a
445,000-line file with pauses in sending, and jobs that nearly fill the machine's 284 mm of X travel.

## Goals

- A full-window "shop view" for running jobs: home, open, zero, start, watch, stop.
- Dark, readable at arm's length during setup and from across the shop while cutting.
- Show the machine's travel limits around the job, and warn before starting a job that won't fit.
- The classic window stays available, one click away, and unchanged apart from two bug fixes (rapid
  override and Hold jog distance).

## Not in this project

- Moving G-code sending to its own thread. That is the next project.
- Job queue, resume after power loss, outline tracing, phone page, alerts.
- Heightmap editing, program editing, settings, user commands and camera in the shop view. These stay
  in the classic view.

## What would make it a failure

- Any change to the program lines sent during a job, compared with the classic view. Stop and Pause
  differ on purpose; see "Stop and Pause".
- A boundary that looks trustworthy while the machine's position is unknown.
- Slower sending on the shop PC than the classic view.
- So many edits to `frmmain.cpp` that merging upstream releases becomes painful.

## Approaches considered

1. **Second view inside Candle, in C++/Qt widgets (going with this).** Shares the connection, sender
   and 3D view. Small changes to existing files.
2. **JavaScript plugin.** No compiling, but plugins only provide panels and windows, so it can't take
   over the main window cleanly.
3. **Separate app or web page.** Works on a phone, but means two programs on a slow PC and a second
   3D view. Better later, as a progress page.

The owner picked screen A from three mockups. Approach 1 was recommended to them and they didn't
object. Replacing the jog area with a large percentage while cutting (from screen C) is a proposal
they have been shown, not something they asked for.

## Decided by the owner

- Screen A, "Readout": fixed positions for everything during setup.
- Machine boundaries drawn in the view.
- The machine has limit switches and is homed at power-on.

## Stop and Pause

Today's Abort queues `M2` behind the lines already sent, so the machine keeps cutting until the
controller's buffer is empty. It is also disabled when no job runs and during the last buffered moves.
Today's Pause only stops sending new lines, so buffered moves finish. In the shop view:

- **Stop** sends a feed hold (`!`), waits for the controller to report that the hold is complete, then
  resets. Position is kept and the spindle turns off. If the controller doesn't report a hold within 2
  seconds, or the hold isn't complete within 10, it resets at once and homed is cleared. The same goes
  for Stop while homing. During a jog it cancels the jog. (Two limits, because a machine with low
  acceleration can need more than 2 seconds to brake from a rapid move.)
- A reset returns the controller to G54 and drops any G92 offset. After Stop the view selects the
  coordinate system that was active, and says so if a G92 offset was lost.
- Stop is enabled whenever connected, including homing, jogging and the last moves of a job.
- After Stop the view says "Stopped", offers "Raise Z", and does not run the user's end commands.
- **Pause** stops sending and sends a feed hold. The label is "Pausing" until the tool has stopped, then
  "Paused". The spindle keeps turning. Resume sends `~` and continues.
- Stop is a software stop. It doesn't replace the machine's power switch.
- The classic view's Abort and Pause are not changed.

## The screen

**Top bar:** machine state, file name, fit result, Console button, Classic view button.

**Left column, setup:** work position X, Y, Z in large digits, each with a Zero button; Zero X and Y;
Go to X0 Y0; jog pad; step size 0.01, 0.1, 1, 10 mm and Hold (moves while pressed).

**Left column, cutting or paused:** the position rows stay in place without their zero buttons. The jog
area is replaced by a large percentage, time left and the line number.

**Right:** the 3D view, with feed and spindle override (- and +, 10% steps) under it.

**Bottom:** progress bar with elapsed and remaining time, Open file, one main button, Stop.

The main button depends on state:

| State | Main button |
|---|---|
| Not connected | disabled, "Not connected" |
| Not homed and not unlocked | "Home" |
| Ready, job fits | "Start" |
| Ready, job doesn't fit | "Start anyway", outlined in red |
| Cutting | "Pause" |
| Paused | "Resume" |
| Changing tool (M6) | "Resume" |
| Alarm | "Home" |

At power-on the controller is locked until it is homed or unlocked. The view offers Home, and a smaller
"Unlock without homing" (`$X`). After unlocking, jog, zero and Start work, without limits shown.

**Tool change (M6):** the prompt appears inside the view, and jog and zero are unlocked until Resume.
Candle's existing tool change settings still decide what is sent.

**Jog speed:** a visible Slow / Medium / Fast choice beside the step sizes: 100, 500 and 1500 mm/min. Z is
capped at 400, and all are capped by the controller's own maximums. The numbers are the builder's
starting values, to be tuned on the machine.

Stop is always in the same place. See "Stop and Pause".

**Errors:** in the shop view, the "error received" message box becomes a red panel over the 3D view with
Show console, Skip line and resume, and Stop. The machine is held, exactly as today.

**Job finished:** an in-view message with the elapsed time replaces the "Job done" message box. Status
polling continues.

**Alarm:** the panel names the alarm in plain words and offers Home, and Unlock as the second choice. After
a limit alarm the controller needs a reset first, so both buttons send it. An alarm ends the job. Candle
doesn't recognise `ALARM:n` lines today, so that parsing is part of the work.

**Console:** slides over the 3D view; it is the existing console.

## Machine boundaries

- Size comes from `$130`, `$131`, `$132`. If any is missing or zero: "Machine size unknown".
- Homed is set when `$H` returns `ok`. It is cleared on connect, on disconnect, on alarm, and on a
  controller restart that Candle didn't request. Stop holds first and then resets, which keeps the
  position, so it does not clear homed.
- Until homed, no outline is drawn in the shop view and the fit text says "Home to see limits".
- Which side of machine zero the travel lies on: stock GRBL reports positions from -travel to 0; some
  builds use 0 to +travel. Read it per axis from the position right after homing (negative means
  -travel to 0, positive means 0 to +travel). If it reads exactly 0, use Candle's existing
  "reference" setting.
- The learned direction also replaces the "reference" setting for Hold jogging and the classic outline.
  With today's default setting, a Hold jog can ask for more travel than exists. This is a bug fix that
  also affects the classic view, in its own commit.
- **Fit check:** every move in the program, rapids included, shifted by the active work offset, compared
  with X, Y and Z travel. Moves whose start is unknown (before the first full position) count by their
  end point only. The target of G53 is compared directly, as it is in machine coordinates. G28 and G30
  count up to the place named in the line; only the way from there to the stored position is left out.
- Result text: "Fits, 22.5 mm spare at X+" (tightest X or Y side) or "Goes 12.5 mm past X+" (worst
  axis). Recalculated when a file loads, the work offset changes, or homing completes.
- Parts of the toolpath outside X or Y travel are drawn red.
- The check warns; it never blocks.

## Zeroing

Zero buttons send `G10 L20 P<n>` for the active coordinate system, as the existing panel does, so the
zero is stored in the controller and survives a restart. "Go to X0 Y0" first raises Z to the higher of
its current height and 5 mm above work zero, but never above 1 mm below the top of Z travel, then moves.
It is disabled until homed, because a safe height isn't known. The zero, jog and go-to buttons work only
when the machine is idle and no job is running.

**Roughing and finishing as separate files** is how the owner works, because tool changes inside one file
haven't worked for them in Candle. So after a job ends, X, Y and Z zero stay as they were, the next file
opens without resetting anything, and only Z is zeroed again after the bit change.

## Look

Colors, sizes and layout follow screen A. Dark slate background; X red, Y green, Z blue, matching the
axis arrows; amber for finished toolpath and progress; green Start; red Stop only for stopping and
faults. Typeface: B612 (open license), bundled with the app. Styles apply only inside the shop view.
Smallest window content 1024 x 690 (a 768-high screen less title bar and taskbar). Buttons used at the machine are at least 44 px high.

## How it fits the code

- New files under `src/candle/shopview/`: the view widget, and a small limits/fit-check class with no
  UI in it so it can be tested alone.
- `frmMain` keeps owning the connection, sending and state. It passes state to the view and the view
  asks for actions; the view never writes to the connection itself.
- There is one 3D widget. It moves between the classic dock and the shop view when switching.
- Switching is allowed at any time, including during a job, and must not interrupt sending.
- The program table is hidden in the shop view, which also reduces redrawing.
- The chosen view is remembered.
- Rapid override bug found on the way: `send("\0x95")` in `frmmain.cpp` sends an empty string, so
  returning rapids to 100% does nothing. Fix as its own commit, suitable for upstream.

## Getting it onto the shop PC

The shop PC runs Windows 10; its Candle version is unknown. The result is a folder on a USB stick, copied
to the PC and run from there, with nothing to install and no internet needed.

- 64-bit Windows only, because that is what Candle's own Windows build makes.
- The folder includes the Microsoft runtime files, which Candle's own portable build doesn't add.
- Candle normally keeps settings in the Windows registry, shared by every copy. A file named
  `portable.ini` beside the program makes this copy keep its settings in its own folder, so the
  existing Candle and its settings are untouched and remain the way back.
- Windows builds are made by GitHub on the fork, because the laptop runs Linux.

## Testing

- Unit tests for the limits and fit check: both travel directions, offsets, each axis, unknown starts.
- Extend `tools/firmwaresim.py` to simulate homing, motion, offsets, holds, errors and alarms, then run
  full jobs with it.
- Send the same file from both views and compare the program lines received by the simulator. They must
  match.
- Stop and Pause during a cut, a jog, homing and the last moves, in the simulator and then in air.
- Switch views repeatedly during a simulated job.
- A 445,000-line file on the shop PC, compared with the classic view.
- On the 3018: air cut with the spindle off first.

## Order

1. Shop view with setup controls and the dark look.
2. Boundaries and fit check.
3. Cutting layout, errors, job finished and tool change.

Stop, Pause and alarm recovery are part of step 1, so no version goes to the machine without them.

## Left to the builder

Class layout, exact sizes, how the 3D widget is moved, animation (none needed), wording of alarm texts.
Work starts from upstream `develop`, on a branch named `shop-view`.
