# RGB Center: how it was built

RGB Center controls every light in one Windows PC from a single window: case fans, PSU and GPU
Strimer cables, RAM and the graphics card. It replaces the separate vendor apps, which don't
work with each other.

It is written for the exact parts listed below. The graphics card driver refuses any other card. The
motherboard driver only checks the lighting chip's USB ID, which other MSI boards may share with a different
header layout, so don't run it on another board.

## Contents
- [Hardware](#hardware)
- [How it fits together](#how-it-fits-together)
- [How each part is controlled](#how-each-part-is-controlled)
- [Effects and features](#effects-and-features)
- [Set it up from scratch](#set-it-up-from-scratch)
- [Problems solved along the way](#problems-solved-along-the-way)
- [Safety choices](#safety-choices)
- [Tests and tools](#tests-and-tools)
- [Known limits](#known-limits)
- [Credits and licences](#credits-and-licences)

## Hardware

| Part | Model | Connection |
|---|---|---|
| Motherboard | MSI PRO Z890-S WIFI (MS-7E54) | Three 5V ARGB headers, one JAF fan header, one 12V RGB header |
| Fans | HYXN case fans and AsiaHorse fans | Motherboard ARGB headers |
| Cables | PSU and GPU Strimers | Motherboard ARGB headers |
| Graphics card | Zotac RTX 5070 Ti, lighting firmware N762A | Its own lighting chip |
| Memory | 2 x Corsair DDR5, 10 LEDs each | Memory bus |
| CPU | Intel Core Ultra 7 265KF | Temperature only |

The NZXT Kraken cooler is left to NZXT CAM.

## How it fits together

```mermaid
flowchart LR
    W["Window<br/>web/index.html"] -->|"local web requests<br/>127.0.0.1:8145"| E["Light engine<br/>app.py + engine.py"]
    E -->|"USB, 40 frames a second"| M["Motherboard headers<br/>fans and Strimers"]
    E -->|"NVIDIA driver,<br/>only when a setting changes"| G["Graphics card"]
    E -->|"127.0.0.1:6743"| O["OpenRGB helper<br/>administrator"] --> R["RAM"]
    C["CPU temperature helper<br/>administrator"] -->|"127.0.0.1:6744"| E
    S["Screen colours"] --> E
```

There are two separate pieces:

- **The light engine** runs in the background and starts with Windows. It works out the colour of
  every LED and sends it to each device.
- **The window** is a web page shown in its own app window. Closing it leaves the lights running.

Everything talks over `127.0.0.1`, so nothing is reachable from another computer.

| File | What it does |
|---|---|
| `app.py` | Starts the engine or the window, and answers the window's requests |
| `rgbcenter/engine.py` | Main loop: effects, fades, overheat alert, timing |
| `rgbcenter/effects.py` | Each effect, as a function of LED position and time |
| `rgbcenter/config.py` | Settings: defaults, checks and safe saving |
| `rgbcenter/msi.py` | Motherboard headers |
| `rgbcenter/zotac.py` | Graphics card |
| `rgbcenter/ram.py` | RAM, through OpenRGB |
| `rgbcenter/keyboard.py` | Razer keyboard, through Razer's lighting service |
| `rgbcenter/mouse.py` | Logitech G502 HERO mouse |
| `rgbcenter/watch.py` | Key presses, time away and which game is running |
| `rgbcenter/screen.py` | Reads screen colours for Match the screen |
| `rgbcenter/cputemp.py`, `tools/cputemp.cs` | CPU temperature: the reader and its helper |
| `rgbcenter/taskbar.py` | Gives the window its own taskbar icon |
| `web/index.html` | The whole interface |

## How each part is controlled

### Fans and Strimers
The motherboard's lighting chip is a USB device (`0DB0:0076`). The engine switches the ARGB headers to
direct mode and sends the colour of every LED 40 times a second. Nothing is saved on the board, so after a
restart it shows its own rainbow until the engine starts.

### Graphics card
The card has its own chip, reached through NVIDIA's driver (I2C address `0x4B`). It behaves differently
from everything else:

- It **only shows a colour once it has been saved** to its memory. Constant updates could wear that out, so
  the engine writes to it only when a setting changes and never streams animation to it.
- It runs its own built-in effects instead. The engine picks the closest match.
- It keeps separate looks for idle and active, so both are set.
- All 16 settings go in one block, as Zotac's own software does. That cut a change from about 200 ms to 12 ms.

### RAM
Windows only lets administrators reach the memory bus. A private copy of OpenRGB runs as administrator,
limited to Corsair RAM, and the engine sends it colours 12 times a second.

### Keyboard
A Razer keyboard is controlled through the lighting service that comes with Razer Synapse, on this PC only.
The engine sends a 6 by 22 grid of colours up to 25 times a second, and only when something changed. Nothing
is saved: when RGB Center stops or lets go, the keyboard returns to its Synapse look. Key brightness lifts
the in-between shades, because light looks dimmer through keycaps. Tested with a Cynosa Chroma.

### Mouse
A Logitech G502 HERO is controlled over its own USB channel, using the packet layout from OpenRGB. Every colour
is marked temporary, so nothing is saved to the mouse, and G HUB gets the lights back when RGB Center stops or
lets go. If G HUB takes over while the app runs, the engine notices within a second and carries on. Its two
lights sit so close together that they act as one spot. Other Logitech mice are left alone until tested.

### CPU temperature
This also needs administrator rights. A small helper reads the CPU's own sensor through the PawnIO
driver. It takes no commands and only reads the sensor when asked.

## Effects and features

| Group | Effects |
|---|---|
| Simple | Solid, Breathing, Colour cycle, Rainbow wave, Gradient flow, Colour wipe, Heartbeat |
| Movement | Comet, Rainbow comet, Meteor shower, Colliding comets, Scanner, Fan spin, Rain, Double helix |
| Calm | Aurora, Ocean, Lava lamp, Candlelight |
| Lively | Twinkle, Ripple, Plasma, Fire, Fireworks, Snake |
| Reacts to you | Typing ripples |
| Follows your PC | Temperature, Load meter, Time of day, Match the screen |

| Feature | How it works |
|---|---|
| Own look per part | Any header or the RAM can have its own effect, or be off, while the rest match |
| Stop effects | Holds every light on one steady colour, then brings the effects back |
| Turn lights off | Everything goes dark and the last look is remembered |
| Temperature | Follows the graphics card (35 to 80°C) or the CPU (40 to 105°C), from blue to red |
| Rainbow colours | Colour wipe, Meteor shower, Colliding comets, Scanner, Fan spin, Twinkle, Ripple, Rain, Fireworks, Heartbeat and Typing ripples can use every colour instead of the chosen ones |
| Fan spin | Neighbouring fans turn opposite ways. Needs the right number of fans and LEDs in Setup |
| Keyboard | Patterns cross the keys left to right. Ripple spreads in rings and Match the screen lines up with the monitor |
| Load meter | Each fan, cable and RAM stick fills from green to red with CPU or graphics card use, read twice a second. Also needs the right counts in Setup |
| Time of day | Warm morning, white midday, deep orange evening and dim night, from the PC's clock. The graphics card changes six times a day |
| Match the screen | The lights follow whichever monitor you pick, including HDR ones. The graphics card shrinks the picture first, so it costs about 2% of one CPU core. It is read only while in use and never saved |
| Typing ripples | Each key sends out a ring from its own place, and clicks pulse the mouse. Keys are looked at only while this is in use. Only the place on the keyboard is noted, for a few seconds, and nothing is saved or sent |
| A look for each game | The lights change when a chosen game has a window open and change back when it closes. Games come from Game Center's list, if that app is in the folder next to this one, or from the programs open right now. Launchers and updaters don't count |
| When you're away | After a set time without input, the lights dim or go out. They stay on during games and while a video keeps the screen awake. The graphics card joins in only if asked, to spare its memory |
| Focus timer | The keyboard fills key by key, then glows for a minute and a half when the time is up. Without a keyboard, the other lights show it |
| Overheat alert | Pulses red when the CPU stays at 95°C or the graphics card at 84°C for 5 seconds. Both can be changed |
| Match the card's timing | On Colour cycle, tapping when the card turns red makes the other lights follow the card |
| Saved looks | Name a look and bring it back with one click |

## Set it up from scratch

You need Windows 11, Python 3.13 and the hardware above.

1. Close MSI Center and Mystic Light, and don't run them alongside this app: they use the same chip.
2. Download this repository and run `Start RGB Center.bat`. The first run installs what it needs.
3. Open **Setup** and press **Light it up** on each header. Name what glows, then move the LED slider
   until the red light sits on the last LED.
4. Turn on **Start with Windows** in Setup.
5. **Optional, RAM:** install [OpenRGB](https://openrgb.org) in `C:\Program Files\OpenRGB`, click the RAM card and press
   **Enable RAM**.
6. **Optional, CPU temperature:** install the PawnIO driver (FanControl includes it), choose **Temperature**,
   then **CPU**, and press **Enable CPU temperature**.

Steps 5 and 6 each show one Windows administrator prompt and add a task that runs at sign-in. To remove
them, run `tools/install_ram.ps1` or `tools/install_cputemp.ps1` as administrator with
`-Remove -User <your Windows user name>`.

Settings and logs are kept in `data`, which is not part of this repository.

## Problems solved along the way

| Problem | Cause | Fix |
|---|---|---|
| Graphics card ignored the app | Only its idle look was being set | Set the idle and active looks |
| Every effect looked the same on the fans | Patterns were stretched over 240 LEDs, so a fan only saw a sliver | Patterns repeat over a fixed length |
| Fans flickered like a dying bulb | A faulty lighting hub: the flicker stopped when it was removed | Fans connect straight to the motherboard |
| Flashes when colours changed | Colours were mixed before brightness correction, so the light dipped halfway | Mix the light itself |
| Flashes on white | White uses all three LED colours at once, so it far outshone the colour beside it | Limit white when it alternates with other colours |
| Plain white pulsed on the card | The card was told to fade between white and black | Send a steady colour when there is only one |
| Graphics card changed late | A delay meant for sliders also applied to single clicks | The first change goes straight out |
| Match the screen went dark on the HDR monitor | Windows can hand over an empty placeholder first, and the app locked on to its format | Skip empty pictures |
| Colours looked pale on the HDR monitor | Windows' conversion to normal colour came out about twice as bright | Read the HDR picture itself and scale it by the monitor's own white level |
| The mouse accepted colours but didn't show them | G HUB leaves the mouse in partial software control | Switch software control fully on, and hand it back on closing |
| Mouse lights stopped answering through Windows Dynamic Lighting | Logitech's service behind it got stuck after one unexpected request | Talk to the mouse directly instead |
| Mouse lights kept dropping out | Windows' Dynamic Lighting was colouring the mouse too, and replies got lost when both talked at once | Ask again, ride out short silences, and point to the Windows setting that turns it off |
| Two crossing strands looked like white flashes | Their colours added up | One strand passes in front of the other |
| Taskbar pin showed Python | The window shared Python's identity | The window has its own app ID and relaunch command |

**The most useful lesson:** test one thing at a time and check by eye. The fan flicker looked like a software
problem until four signal methods all flickered on the fans but stayed clean on the Strimers.

## Safety choices

- **No wear on the hardware:** nothing is saved to the motherboard, and the graphics card is written only when
  something changes.
- **Checks before writing:** the graphics card driver stops unless the card and its lighting firmware are the expected ones.
- **Administrator rights are kept small:** the engine and window run as a normal user. Only the two helpers are
  elevated, and their files sit in Program Files, where only administrators can change them.
- **Key presses stay private:** they become a place on the keyboard straight away. Which key it was is never kept.
- **Local only:** requests from other websites are refused.
- **Gentle alerts:** the overheat pulse is a slow swell, not a strobe.
- **5V and 12V:** never plug a 3-pin ARGB light into the 4-pin `JRGB1` header. It is 12V and can burn out the LEDs.
- **Power:** each ARGB header is rated at 3 A, so spread the fans across headers or use a powered hub.

## Tests and tools

Run the tests with:

```powershell
.venv\Scripts\python -m pip install pytest
.venv\Scripts\python -m pytest tests
```

There are 176 tests. They use stand-ins for the hardware, so they never touch the real lights.

The scripts in `tools` were used to answer one question each on the real hardware, such as
`identify.py` (which header is which), `signal_test.py` (is a flicker the signal or the wiring?) and
`gpu_live_test.py` (can the card be animated live?). Stop the engine before running them.

## Known limits

- The graphics card can't move in exact step with the other lights, because it runs its own animations.
- Colour cycle timing relies on the card changing colour at an even pace, which hasn't been confirmed.
- Match the screen has been tested on the desktop, not yet in a game. Protected video may show as black.
- Game looks have been tested with ordinary programs, not yet with a real game.
- The overheat alert has been checked with its test button and simulated temperatures, not a real overheat.
- Parts that share one header through a splitter always show the same thing.

## Credits and licences

- The motherboard and graphics card protocols are derived from
  [OpenRGB](https://gitlab.com/CalcProgrammer1/OpenRGB), licensed GPL-2.0-or-later. RGB Center uses the same
  licence: see [LICENSE](LICENSE).
- `tools/IntelMSR.bin` is an unmodified module from [PawnIO.Modules](https://github.com/namazso/PawnIO.Modules), taken
  from the copy that ships with LibreHardwareMonitor. It is licensed [LGPL-2.1](tools/IntelMSR.LICENSE.txt).
