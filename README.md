# studyblock

**A physical-key website blocker for Linux + Firefox, with optional iPhone/iPad integration via [Foqos](https://github.com/awaseem/foqos).**

Lock distracting sites (YouTube by default) on your laptop. The *only* way to unlock is to hold
a QR code in front of your webcam, ideally a code you printed and left in another room.
Use the same code you already use for Foqos on iOS, and one piece of paper unlocks everything.

![Example statistics (generated from sample data)](docs/example-stats.png)
*Example output of `studyblock stats --plot`, made with sample data.*

> 🇳🇱 Nederlandstalige handleiding: [README.nl.md](README.nl.md). The program's messages are currently in Dutch.

## Features

- **Instant blocking in Firefox.** A small, force-installed extension blocks sites within ~2 seconds,
  including tabs that are already open, and restores them when you unlock. No browser restart needed.
- **QR/barcode unlock via webcam.** Only a hash of your code is stored, never the code itself.
- **Hard to bypass.**
  - A root systemd service re-applies `/etc/hosts` and Firefox policies every 20 seconds.
  - DNS-over-HTTPS is locked off, and the extension can't be disabled.
  - Remove yourself from `sudo` and you're properly stuck (see below).
- **Stats that encourage you.**
  - Today, this week, and your streak (days with ≥ 30 min of focus).
  - Charts per day, per week and per hour of the day, made with matplotlib.
- **iPhone/iPad integration (optional).**
  - An iOS Shortcut starts your Foqos profile **and** locks your laptop.
  - A second Shortcut scans your QR code and unlocks the laptop.

## Requirements

- Linux with systemd (tested on Ubuntu) and Firefox (snap or deb)
- A webcam
- Python 3 with OpenCV, qrcode and matplotlib (`install.sh` installs them via `apt`)

## Install

```bash
git clone https://github.com/<you>/studyblock.git
cd studyblock
sudo ./install.sh                  # also installs the signed extension from dist/ if present
sudo studyblock init               # scan your existing (Foqos) QR code with the webcam
# or: sudo studyblock init --generate   → creates ~/studyblock-qr.png to print (delete the file afterwards!)
```

Restart Firefox once so it picks up the extension. Check `about:addons`: you should see "studyblock" there.

## Usage

```bash
studyblock lock            # start blocking
studyblock unlock          # opens the webcam; show your QR code
studyblock status
studyblock stats           # summary in the terminal
studyblock stats --plot    # charts → ~/studyblock-stats.png
```

Blocked sites live in `/etc/studyblock/config.json` (`"sites": [...]`, root only).
Changes take effect within 20 seconds.

## iPhone / iPad (Foqos + Shortcuts)

Foqos exposes Shortcuts actions (*Start Foqos Profile*, *Stop Foqos Profile*,
*Check if Foqos Session is Active*). studyblock has a small HTTP endpoint on your local network.
Run `sudo studyblock phone-setup` to get the URL and token.

**Shortcut 1: "Study"**
1. *Start Foqos Profile*
2. *Get Contents of URL*: `POST http://<laptop>.local:8765/lock`, JSON body
   `{"token": "<token>", "source": "iphone"}`
3. Optional: *Set Focus* "Study" **on**. On the iPad, add an automation:
   Focus "Study" turns on → Run Immediately → *Start Foqos Profile*.

**Shortcut 2: "Unlock all"** (run it next to your QR code)
1. *Scan QR or Barcode*
2. *Get Contents of URL*: `POST http://<laptop>.local:8765/unlock`, JSON body
   `{"token": "<token>", "code": <scanned code>, "source": "iphone"}`

Foqos itself is unlocked by scanning in Foqos, as usual. The token alone can only *lock*
the laptop. Unlocking always requires the scanned code.

## Android (Lock + studyblock)

[Lock + studyblock](https://github.com/BramVanLandeghem/lock-studyblock) is a fork of the
open-source Android blocker [Lock](https://github.com/NathanLenias/lock-app). It adds QR codes
and barcodes as keys, next to NFC tags, plus a link to your laptop:
- starting a session also locks the laptop;
- stopping it with your QR code unlocks the laptop.

To link it, run `sudo studyblock phone-setup`, tap the QR icon in the app and scan the code
shown in the terminal.

## Making it hard to bypass

Anyone with `sudo` can stop the service. For real commitment:
1. Create a separate admin account with a long random password. Write it down and
   keep it next to your QR code.
2. Remove your daily account from sudo: `sudo deluser $USER sudo`, then log out and back in.

## How it works

| Layer | What it does |
|---|---|
| `studyblock.py daemon` (root, systemd) | Keeps the lock state and re-applies `/etc/hosts` and Firefox policies every 20 s. Unix socket for the CLI, HTTP on port 8765 for the extension (localhost only) and the iOS Shortcuts (token). |
| `/etc/hosts` | Blocks the domains for every program |
| Firefox policies | Lock DNS-over-HTTPS off, set a short DNS cache, and force-install the extension |
| Firefox extension | Asks `127.0.0.1:8765/state` every 2 s; blocks requests and redirects open tabs |
| `/var/lib/studyblock/sessions.jsonl` | Session log used for the stats |

## Building / signing the extension yourself

The signed `.xpi` in `dist/` / Releases belongs to the extension ID in
`firefox-extension/manifest.json`. If you change the extension, set your **own** `id` in
the manifest (Mozilla rejects duplicate IDs). Then sign it unlisted, either by uploading a zip
of the folder at addons.mozilla.org ("On your own") or by running:

```bash
cd firefox-extension
npx web-ext sign --channel=unlisted --api-key=… --api-secret=…
sudo studyblock install-extension web-ext-artifacts/*.xpi
```

## Security notes & limitations

- The service runs as root. The iOS endpoint uses plain HTTP and is meant for your own home
  network. Use at your own risk.
- Without the extension only `/etc/hosts` applies: tabs that are already open keep working
  until you reload them.
- Other browsers are only covered by `/etc/hosts`, unless they use their own DNS-over-HTTPS.
- Foqos sessions you start inside Foqos (not via the Shortcut) don't lock the laptop.

## Uninstall

```bash
sudo ./uninstall.sh    # only works while unlocked
```

## Credits

- [Foqos](https://github.com/awaseem/foqos) by Ali Waseem: the iOS blocker this project integrates with.
  studyblock contains no Foqos code. It only uses Foqos's Shortcuts actions.

## License

MIT, see [LICENSE](LICENSE).
