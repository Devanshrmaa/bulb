# Ambient Sync: your screen's colours on your Wipro smart bulb

Ambient Sync reads your screen about 20 times a second. It picks the colour that
matters (the dominant, vivid one, not a muddy average) and glides your Wipro
smart bulb to it. A sunset turns the room orange, an underwater scene turns it
blue, and a dark scene dims the bulb. When you pause or quit, the bulb goes back
to how it was.

- Works with **Wipro Next / Wipro smart Wi-Fi colour bulbs**. They run on Tuya's
  platform, so other Tuya colour bulbs work too.
- Talks to the bulb **directly over your home Wi-Fi**, with no cloud in the loop,
  so it reacts quickly.
- **Mac app** with its own window and menu-bar icon, plus Windows and Linux.
- A **control panel** (in your browser on Windows and Linux): live colour preview, moods (Movie, Gaming,
  Chill, Party), brightness, smoothness, colour richness, and screen area.
- Two bulbs? Give one the **left** of the screen and the other the **right**.

> **Why not OpenBDRE?** `WiproOpenSource/openbdre` is Wipro's big-data / Hadoop
> ETL framework. It has nothing for smart bulbs, so this app uses
> [tinytuya](https://github.com/jasonacox/tinytuya), the standard open-source
> library for local control of Tuya-based bulbs like Wipro's.

---

## 1. Install

### macOS: the app

**Download the ready-made app** (built by GitHub Actions on real Macs):

1. Open this repo on GitHub, then **Actions → macOS app →** the latest green run.
2. Under **Artifacts**, download `Ambient-Sync-macOS-arm64` (Apple Silicon:
   M1/M2/M3/M4) or `Ambient-Sync-macOS-x86_64` (Intel Macs). Unzip it.
   The Intel one also runs on Apple Silicon (macOS offers to install Rosetta the
   first time), so use it if the arm64 download is missing: GitHub sometimes
   runs out of Apple Silicon Macs to build on.
3. Drag **Ambient Sync.app** into **Applications**.
4. The first time you open it, macOS says it can't verify the developer, because
   the app isn't notarised by Apple. Go to **System Settings → Privacy &
   Security**, scroll down and click **Open Anyway**. Or run this once in Terminal:

   ```bash
   xattr -dr com.apple.quarantine "/Applications/Ambient Sync.app"
   ```

**Or build it yourself** on your Mac (needs Python 3.10+ from python.org or Homebrew):

```bash
cd screen-sync
./packaging/macos/build.sh
```

That makes `dist/Ambient Sync.app` for your Mac's own chip, and a zip you can share.
An app you build yourself opens straight away, without the "can't verify the
developer" step.

**The two permissions macOS asks for**, both needed:

| Permission | Why | Where |
| --- | --- | --- |
| **Screen Recording** | To see the colours on your screen. Without it, macOS only shows the app your wallpaper. | System Settings → Privacy & Security → Screen Recording → turn on **Ambient Sync**, then quit and reopen it |
| **Local Network** (macOS 15+) | To talk to the bulb on your Wi-Fi | Click **Allow** when asked, or System Settings → Privacy & Security → Local Network |

The control panel is the app's window. Close it and Ambient Sync keeps syncing from
the **menu bar** (◉ while syncing, ○ when paused); open the app again to bring the
window back. The menu has Start/Pause, the Control Panel, the settings folder and
Quit. Quitting restores your lights. Your settings and bulb keys live in
`~/Library/Application Support/Ambient Sync/`.

### Windows

1. Install **Python 3.10+** from <https://www.python.org/downloads/>. Tick
   **"Add python.exe to PATH"** during setup.
2. Double-click **`start-windows.bat`** in this folder. The first run installs what
   it needs, then the control panel opens in your browser.

### macOS or Linux from source (no app)

```bash
cd screen-sync
./start-mac-linux.sh
```

On a Mac this still asks for Screen Recording, but for **Terminal**, the app
you started it from.

---

## 2. Connect your Wipro bulb (one time, about 10 minutes)

To change colour quickly, the app talks to the bulb directly. For that it needs
the bulb's **device ID** and **local key**, a password the bulb gets when it's
paired. The Wipro app hides the key, so you fetch it once through Tuya's free
developer cloud:

1. **Move the bulb to the Smart Life app.** In the Wipro app, remove the bulb.
   Install **Smart Life** (Android or iPhone), sign up, and add the bulb there.
   Your phone must be on the same 2.4 GHz Wi-Fi as your computer. To reset the
   bulb, switch it off and on 3 times until it blinks.
2. **Create a Tuya cloud project.** Sign up at <https://iot.tuya.com>, then go to
   **Cloud → Development → Create Cloud Project**:
   - Development method: **Smart Home**
   - Data center: the one that serves your **Smart Life account's region**, which
     can differ from where you live. Check it in Smart Life under **Me → Settings →
     Account and Security → Region**: India uses **India**, Canada and the US use
     **Western America**. With the wrong one, the project shows no devices.
   - If a wizard asks which APIs to add, keep the defaults. Make sure **IoT Core**
     and **Authorization Token Management** are on (project → **Service API**).
3. **Link Smart Life to the project.** In the project, open **Devices → Link App
   Account → Add App Account**. A QR code appears. Scan it with Smart Life
   (**Me** tab → scan icon at the top) and confirm. Your bulb now shows in the
   project's device list.
4. **Copy the Access ID and Access Secret** from the project's **Overview** page.
5. **Fetch the keys.** Pick one:
   - **In the app (easiest):** open the control panel → **Set up bulbs**, choose the
     data center, paste the two values and press **Find my bulbs**. It saves
     `devices.json` and starts driving your bulbs right away. The secret isn't saved.
   - **Or in a terminal:** run `python -m tinytuya wizard` inside this folder and
     answer its questions. It writes the same `devices.json`.

**More bulbs, or another brand?** Bulbs from other Tuya-based brands work the same
way, such as Havells bulbs that use the **DigiTap** app. Add the bulb to the same
Smart Life account, then press **Find my bulbs** again. Each bulb gets its own card,
where you can give it a side of the screen. It has to be a colour bulb.

> Re-pairing a bulb gives it a **new local key**. If you ever re-pair, run the
> setup again. Tuya's free IoT Core plan expires after a while. If setup starts
> failing with a permission error, extend it in the Tuya console under Cloud →
> Cloud Services.

### Optional: `config.json`

`devices.json` is enough. If you want to fix a bulb's IP address (faster to
connect) or give each bulb part of the screen, copy `config.example.json` to
`config.json` and edit it. When `config.json` lists bulbs, it is used instead of
`devices.json`.

| Field | Meaning |
| --- | --- |
| `id`, `key` | Device ID and local key (from `devices.json`) |
| `ip` | The bulb's IP, or `"Auto"` to find it on the network |
| `version` | Tuya protocol version, usually `3.3`. It's in `devices.json` after the wizard. |
| `area` | `full`, `edges`, `center`, `left`, `right`, `top` or `bottom` |
| `method` | `auto` (music mode, smooth fades), `music` or `colour` |
| `enabled` | `false` to skip a bulb |

---

## 3. Use it

- **Moods:** **Movie** (edges, smooth fades), **Gaming** (fast), **Chill** (soft,
  slow, dimmer) and **Party** (punchy, instant).
- **Colour style:** *Vivid* follows the strongest colour on screen. *Natural*
  blends the whole picture.
- **Smoothness:** how long the light takes to glide to a new colour: about half a
  second at 20%, 2.5 seconds at 60% (Movie) and 6 seconds at 100%.
- **Follow screen brightness:** dims the bulb in dark scenes. **Dark-scene glow**
  sets how dim it can get. The bulb never switches off.
- **Warm white for grey scenes:** documents and black-and-white films get a cosy
  warm light instead of a cold blue-white.
- **Test** on a bulb card flashes it red, green, blue. **Pause** puts your normal
  light back.
- Black bars on films are ignored automatically.

**For the best ambience,** put the bulb behind or beside the TV or monitor, or
in a lamp pointing at the wall, not straight at your eyes.

---

## Troubleshooting

| Problem | Fix |
| --- | --- |
| Bulb card says *wrong local key or protocol version* | Run the setup again; the key changes when a bulb is re-paired. If it persists, set `"version": 3.4` (or `3.5`) in `config.json`. |
| *Can't reach the bulb* / *not found on the network* | The computer and bulb must be on the same Wi-Fi network (not a guest network). On a Mac, allow **Local Network**. Give the bulb a fixed IP in your router and put it in `config.json`. |
| Bulb connects but the colour doesn't change | In the bulb card set **Control** to **Colour mode**. Bulbs without music mode are switched to it automatically, but a few accept music mode and then ignore the colours. |
| *This bulb only does white light* | It has no colour LEDs, so it can't follow the screen. |
| Preview is black while a streaming app plays | That app blocks screen capture (DRM). Turn off **hardware acceleration** in your browser, or play local videos in VLC. |
| Mac: colours never change / match the wallpaper | Allow **Screen Recording** for Ambient Sync, then quit and reopen it. |
| Colours change in steps | Raise **Smoothness**, and set **Advanced → Bulb transition** to *Fade*. |
| Light reacts too slowly | Lower **Smoothness**. |
| Bulb lags or drops off | Lower **Advanced → Max bulb updates per second** to 4–5. |
| "Port 8765 in use" | It's already running: look for ◉ in the menu bar. Or start with `--port 8766`. |

On the Mac app, details are logged to
`~/Library/Application Support/Ambient Sync/ambient-sync.log`.

---

## Command line

```bash
python ambient.py                 # start syncing + open the control panel
python ambient.py --test          # flash each bulb red/green/blue and exit
python ambient.py --paused        # start paused
python ambient.py --dry-run       # no bulbs: just preview the colour
python ambient.py --no-ui         # no control panel, sync until Ctrl+C
python ambient.py --list-monitors # which screens can be captured
python ambient.py --help          # everything else
```

## How it works

1. **Capture:** [mss](https://github.com/BoboTiG/python-mss) grabs the chosen
   screen and samples it down to about 160×90 pixels.
2. **Colour:** letterbox bars are trimmed and near-black pixels ignored. A hue
   histogram weighted by saturation × brightness picks the dominant colour, then
   richness and warm-white blending are applied (`screen_sync/color.py`). When two
   colours are about equally strong, it stays with the one it has.
3. **Smoothing:** the light moves like a weight on a spring that never bounces, so
   it sets off gently and settles softly, even on a hard cut. Colours cross-fade
   like two lamps, so blends stay rich instead of going dim half-way.
4. **Bulb:** [tinytuya](https://github.com/jasonacox/tinytuya) sends the colour of
   that very moment over your LAN up to 12 times a second, through the bulb's
   music-mode channel (Tuya DP 28), which fades on the bulb itself and is built for
   rapid changes. It can also use the normal colour channel (DP 24). Each bulb has
   its own thread and auto-reconnect, and gets fewer colours if it can't confirm
   them in time. Its previous state is restored on pause or quit.

## Development

```bash
python -m pip install -r requirements.txt     # on a Mac: packaging/macos/install-deps.sh python3
python -m unittest discover -s tests -v
packaging/smoke_test.sh path/to/built/binary  # end-to-end check of a packaged app
```

The tests need no hardware: `tests/fake_bulb.py` is a small fake Tuya bulb that
speaks the real local protocol. Run it by hand (`python tests/fake_bulb.py`) to
watch colours arrive in your terminal.
