# Metascrub

Find and remove the identifying metadata hidden in your photos, videos, audio
and documents: GPS positions, device serial numbers, author names, edit history,
download URLs, account ids, embedded previews. Everything runs locally; nothing
is uploaded. The only network use is the optional [update check](#updates).

- **Verified, not assumed.** Each file is cleaned as a private copy, re-scanned,
  and only then swapped in. If anything is left, or the file is damaged, the
  original stays untouched and you get an error.
- **Lossless by default.** Pixels, audio and video streams are never re-encoded
  at level 0. Colour profiles, rotation, animation and text encoding survive.
- **Looks inside.** Photos embedded in PDF, Office, OpenDocument, EPUB, RTF, HTML
  and SVG files are scrubbed too.
- **Scriptable.** Dry run by default, JSON output, and exit codes for CI.

It combines **[Audio Scrub](https://github.com/VanguardArts/audio-scrub)** and
**[Image Scrub](https://github.com/VanguardArts/image-scrub)** with document and
video engines.

## Screenshots

<p align="center">
  <img src="docs/screenshots/results-light.png" alt="Files with hidden information, and the details of one photo: location, author and camera" width="49%">
  <img src="docs/screenshots/results-dark.png" alt="The same screen in the dark theme" width="49%">
</p>
<p align="center">
  <img src="docs/screenshots/cleaned.png" alt="The same files after cleaning, each marked Cleaned" width="49%">
  <img src="docs/screenshots/watch.png" alt="Watching a folder and cleaning new files as they arrive" width="49%">
</p>

## What it removes

| Domain | Formats | Removed | Kept |
|---|---|---|---|
| Images | JPEG, PNG/APNG, WebP, GIF, TIFF, BMP, HEIC/HEIF, AVIF | EXIF (GPS, serials, dates, thumbnail), XMP, IPTC, C2PA, comments, AI prompts, data appended after the image (motion-photo video) | pixels, colour profile, rotation, animation, all TIFF pages |
| Video | MP4, M4V, MOV, 3GP | GPS, device make/model, dates, titles, C2PA/XMP, encoder names, telemetry tracks (GoPro/iPhone) including their samples | every audio, video and subtitle stream |
| Audio | MP3, WAV, FLAC, Ogg Vorbis, Opus, M4A | comments, lyrics, URLs, C2PA, encoder tags, purchase account ids, private frames, broadcast chunks, cover art | encoded audio, release credits (title, artist, album, track…) |
| Documents | PDF, DOCX/XLSX/PPTX (+ macro variants), ODT/ODS/ODP, EPUB, HTML, RTF, SVG | properties, XMP, thumbnails, recoverable earlier PDF revisions, template/workbook paths, printer names, editing-session ids, save times; comment and tracked-change authors become "Author 1", "Author 2" | content, comments, tracked changes |

### Limits

- **Visible content is not touched.** Names in the text, faces, or a signature
  block are yours to check. So are file names.
- **Pixel and audio watermarks are not detected or reliably removed.** Invisible
  watermarks such as SynthID live in the content, not the metadata. Image levels
  1–3 are plain re-encodes and make no promise about them.
- **Kept but reported** as *review*: files attached to PDFs, documents embedded
  in Office files, digital signatures (cleaning invalidates them), subtitle
  tracks (some drones store GPS there), HTML comments.
- **Refused with an error**: encrypted files, legacy `.doc/.xls/.ppt`, RF64 WAV.
- **Download addresses** that the system stores next to a file are removed on Linux,
  Windows and macOS. Windows' "came from the internet" mark itself is kept, so
  Windows and Office still warn about risky files.
- **Not supported**: camera RAW, MKV/WebM, AIFF, WMA, JPEG XL. Unsupported files
  are always listed as *not checked*, never silently skipped.
- Encoder settings written inside an audio/video bitstream (LAME, x264) stay.
- `.bak` files keep the original metadata. Deleted originals may be recoverable
  from disk.

## Install

### From source (pip)

```bash
pip install .            # CLI + core
pip install '.[gui]'     # + the PySide6 desktop GUI
```

Requires Python ≥ 3.9. Dependencies: Pillow, mutagen, pypdf ≥ 5, PySide6 (GUI only).

### Linux distro packages

Native (noarch) packages for every major distro family:

| Distro family | Format | Install |
|---|---|---|
| Debian 13+ / Ubuntu 26.04+ | `.deb` | `sudo apt install ./metascrub_0.5.0_all.deb` |
| Fedora / RHEL / Rocky / Alma | `.rpm` | `sudo dnf install metascrub-0.5.0-1.noarch.rpm` |
| openSUSE Leap 16 / Tumbleweed | `.rpm` | `sudo zypper install metascrub-0.5.0-1.noarch.rpm` |
| Arch / Manjaro | `PKGBUILD` | build with `makepkg`, then `sudo pacman -U metascrub-*.pkg.tar.zst` |
| NixOS / Nix | flake | `nix profile install github:VanguardArts/metascrub` |
| Any distro | Flatpak | build with `make flatpak` (not attached to releases) |
| Any distro (portable) | AppImage | build with `make appimage` (not attached to releases) |
| Any Linux (no root) | portable | `./install.sh` (installs to `~/.local`) |

### Windows / macOS

Self-contained GUI installers and standalone CLI binaries (no Python required):

| Platform | Installer | CLI |
|---|---|---|
| Windows (x64) | `metascrub-setup-windows.exe` (Inno Setup) | `metascrub-cli-windows.zip` |
| macOS (Apple Silicon) | `metascrub-gui-macos.dmg` | `metascrub-cli-macos.tar.gz` |

Intel Macs: install from source with pip (above).

Built by the same CI `release.yml` that produces the Linux `.deb`/`.rpm` on
every `v*` tag. See [docs/RELEASING.md](docs/RELEASING.md) for signing and publishing.

Build the Linux packages locally with `make deb`, `make rpm`, `make flatpak`,
`make appimage`, or `make icons` (see `Makefile`).

## Updates

> Version 0.2.0 and older cannot update themselves: install 0.3.0 or newer by hand
> once.

In the GUI, use **Menu > Check for updates**; the mode is in **Settings**. In a terminal:

```bash
metascrub update            # check, then ask before installing
metascrub update --check    # only check; exit code 1 means an update is available
metascrub update --mode off # or: automatic, manual
```

| Mode | What happens |
|---|---|
| Automatic | the GUI checks when it starts, at most once a day, and asks before installing |
| Manual (default) | nothing is checked until you ask |
| Off | no checks at all, and `metascrub update` is disabled |

A check asks GitHub for the latest release. GitHub sees your IP address, as with
any download; no file data, version number or identifier is sent. Scanning and
cleaning never use the network.

Updates are signed. The signing key is kept off GitHub, so even someone who took
over the GitHub account could not get a fake update past the app: it refuses any
release without a valid signature and any file that does not match the signed
list. (0.3.0 only compared the download with GitHub's own SHA-256.)

The Windows installer, macOS app, `.deb`, `.rpm` and standalone command-line
downloads update themselves. pip, Arch, Nix, Flatpak and `install.sh` installs
are told about new versions, or pointed to their own update method. `.deb` and
`.rpm` updates ask for your administrator password.

## Uninstall

| Format | Uninstall |
| --- | --- |
| pip / pipx | `pip uninstall metascrub` / `pipx uninstall metascrub` |
| Debian / Ubuntu / Mint (`.deb`) | `sudo apt remove metascrub` (or `sudo dpkg -r metascrub`) |
| Fedora / RHEL (`.rpm`) | `sudo dnf remove metascrub` |
| openSUSE (`.rpm`) | `sudo zypper remove metascrub` |
| Arch / Manjaro (PKGBUILD) | `sudo pacman -R metascrub` |
| NixOS / Nix (flake) | `nix profile remove metascrub` (list entries with `nix profile list`) |
| Flatpak | `flatpak uninstall com.vanguardarts.Metascrub` |
| AppImage | delete the `.AppImage` file |
| Portable (`./install.sh`) | `./uninstall.sh` |

Your settings (theme, update checks, window size, and where cleaned files go) are
in a small `metascrub/settings.json` under `~/.config` (Linux), `~/Library/Application
Support` (macOS) or `%APPDATA%` (Windows). No list of your files is kept. It can be
deleted.

## CLI

```bash
# Inspect (read-only)
metascrub scan ./folder photo.heic
metascrub scan ./folder --report report.html     # or .csv / .json

# Clean (dry run until you add --apply)
metascrub clean ./folder
metascrub clean ./folder --apply -o ./cleaned    # cleaned copies, originals untouched
metascrub clean ./folder --apply --backup        # in place, keeps NAME.bak
metascrub clean ./folder --apply                 # in place

# Audio credits
metascrub clean ./album --apply --artist "Example Artist" --year 2026 --keep-cover-art

# Verify (for CI or a pre-publish hook)
metascrub verify ./public

# Clean whatever lands in a folder
metascrub watch ~/Outbox --apply
```

Common options: `--exclude REGEX`, `--json`, `--workers N`, `--signature TEXT`.

| Exit code | Meaning |
|---|---|
| 0 | success; for `verify`, every supported file was checked and is clean |
| 1 | `verify` found removable metadata |
| 2 | something failed or could not be checked (including "no files found") |

`--level` re-encodes JPEG, PNG and WebP images in their own format: `0` = lossless
strip (default), `1` = clean re-encode, `2` = q90 + resample + faint noise, `3` =
micro-crop + resample + color jitter + noise + q88. Other image types and
animations are always stripped losslessly.

## GUI

```bash
metascrub-gui [files or folders…]
```

- **Clean files**: drop files or folders to see what they give away, in plain
  words. Select a file for its details, then press **Clean**. Nothing is written
  before that.
- **Where results go**: in place with `.bak` copies (default), in place without
  them, or to a folder. The choice is remembered.
- **Options**: re-encode pictures (levels 1-3 above), set audio credits, keep
  cover art.
- **Watch a folder**: check new files as they arrive, and clean them if you want.
- **Export report**: HTML, CSV or JSON.
- **Settings**: light, dark or system theme, and update checks.

| Shortcut | Action |
|---|---|
| Ctrl+O / Ctrl+Shift+O | Add files / a folder |
| Ctrl+Enter | Clean |
| Delete | Remove the selected files from the list |
| Ctrl+, | Settings |
| Ctrl+Q | Quit |

On a Mac, use Cmd instead of Ctrl.

## Development

```bash
pip install -e '.[gui,dev]'
QT_QPA_PLATFORM=offscreen pytest      # ffmpeg enables the media tests
```

Each engine exposes one `process(path, write)` function that both detects and
removes. `core/service.py` owns copying, re-verification and atomic replacement.

## Responsible use

Metascrub is a privacy/hygiene tool: it removes personal info, service
fingerprints and junk from files you own. Some distributors and jurisdictions
require disclosure of AI-generated content; removing provenance metadata does
not change a work's copyright status. You are responsible for how you use it.

## License

[MIT](LICENSE) © 2026 [Vanguard Arts SRL](https://vanguardarts.vip/).

## Vanguard Arts

Metascrub is made by **Vanguard Arts SRL**.

- **Website:** https://vanguardarts.vip/
- **Contact and support:** https://vanguardarts.vip/contact
