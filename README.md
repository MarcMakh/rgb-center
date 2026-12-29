# RGB Center

One window for the case fans, PSU and GPU Strimers, RAM and graphics card.
How it was built, and how to set it up: [BUILD.md](BUILD.md).

Open it with `Start RGB Center.bat`. Closing the window leaves the lights running;
Setup > Stop ends the engine. Tests: `.venv\Scripts\python -m pytest tests`.

| Lights | How they are driven | Notes |
|---|---|---|
| Fans, Strimers (ARGB headers 1-3, JAF, 12V) | `rgbcenter/msi.py`, USB HID `0DB0:0076` | 40 fps per LED. Never saved to the board, so a reboot restores its own effect until the engine starts |
| Graphics card (Zotac 5070 Ti, firmware N762A) | `rgbcenter/zotac.py`, NVAPI I2C `0x4B` | The card saves each change itself, so it is written only when settings change. It keeps separate idle and active looks; both must be set |
| Corsair DDR5 | `rgbcenter/ram.py`, private OpenRGB server on 127.0.0.1:6743 | Needs admin: `tools/install_ram.ps1` adds the logon task "RGB Center RAM" (`-Remove` deletes it) |
| Razer keyboard | `rgbcenter/keyboard.py`, Razer's lighting service on localhost:54235 | Live, nothing saved. Needs Razer Synapse running; the service only answers to the name `localhost`, not 127.0.0.1 |
| Logitech G502 HERO | `rgbcenter/mouse.py`, HID++ 2.0 feature `0x8070` | Colours are marked temporary, never saved. Software control must be (1, 1) or the mouse ignores them. Do not use its Dynamic Lighting (HID LampArray) device: it hangs |

- Windows' Dynamic Lighting must be off for the mouse (Settings > Personalization > Dynamic Lighting), or it fights over the colours. The Mouse card says so when that happens.
- `rgbcenter/watch.py` reads `../GameCenter/library.json` (read only) to list games; without it, games are picked from open programs.
- `data/config.json`: settings. `data/rgbcenter.log`: log. `data/factory_state.json`: lighting registers before the first write.
- `tools/identify.py`: header 1 red, 2 green, 3 blue, JAF yellow, 12V magenta. Stop the engine first.
- `tools/signal_test.py`: loops four signal methods; if one device flickers in all four, suspect its hub or cable. Stop the engine first.
- Do not run MSI Center / Mystic Light alongside it: both would drive the same chip.
- `tools/gpu_live_test.py`: shows the card ignores colours that are not saved, so it cannot be streamed to safely.
- `tools/gpu_delay_test.py`: shows whether the card lights up together with the rest (2026-12-23: it does, no delay of its own). Stop the engine first.
- `tools/make_icon.py`: redraws `rgb-fan.ico` (needs Pillow, which the app itself does not).
- Effects blend squared values because `render()` applies a gamma of 2; blending before it makes each colour change dip and look like a flash.

## CPU temperature
`tools/cputemp.cs` is a small read-only helper. The app's "Enable CPU temperature" button runs `tools/install_cputemp.ps1` as
administrator, which builds it into `Program Files\RGBCenter\cputemp` and adds the logon task "RGB Center CPU temperature".
It uses the PawnIO driver installed with FanControl and answers on 127.0.0.1:6744. Setup result: `data/cputemp_setup.log`.
To remove it, run the script as administrator with `-Remove -User <you>`.

## Overheat alert
Settings are at the bottom of Setup. Lights pulse red after 5 seconds at or above the limit, until 5 degrees cooler for 10 seconds.
Each real alert is written to `data/rgbcenter.log`.

## Match the screen
`rgbcenter/screen.py` reads a tiny thumbnail of the chosen monitor through Desktop Duplication, only while a look uses it. Nothing is stored.
It handles normal and HDR monitors.

## Licence
GPL-2.0-or-later, see [LICENSE](LICENSE): the MSI and Zotac protocols are derived from [OpenRGB](https://gitlab.com/CalcProgrammer1/OpenRGB).
`tools/IntelMSR.bin` is a separate, unmodified module from [PawnIO.Modules](https://github.com/namazso/PawnIO.Modules) under
[LGPL-2.1](tools/IntelMSR.LICENSE.txt).

This was written for one specific PC and comes with no warranty. Read [BUILD.md](BUILD.md) before running it on other hardware.
