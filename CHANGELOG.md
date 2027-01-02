# Changelog

## 0.5.0 - 2027-01-02

### Changed
- New interface. One screen replaces Inspect, Clean and Compare: drop files, see
  what they give away, press Clean. Findings have plain names and are grouped
  (location, people, device, dates...); technical names are one click away.
- Light and dark themes that follow the system, thumbnails, and a redesigned
  Watch page.
- Everything is free: the Pro tier is gone. Folder watching and image levels 2-3
  now work in the app, as they already did on the command line.

### Added
- Settings for the theme and update checks. The window size and where cleaned
  files go are remembered.
- Keyboard shortcuts and names for screen readers.
- Download addresses are found and removed on Windows and macOS too, not only on
  Linux. Windows keeps its "came from the internet" warning for cleaned files.
- Linux: "Open with" offers Metascrub for every supported type.

### Fixed
- MP4 and MOV files kept a code naming the program that wrote them.

## 0.4.0 - 2026-12-31

### Security
- Updates must now be signed with a key that is kept off GitHub. A release that is
  unsigned, altered, or signed for another version is refused.

## 0.3.0 - 2026-12-17

### Added
- Updates from inside the app: Help > Check for updates, or `metascrub update`.
  Choose Automatic, Manual (default) or Off. Downloads are checked against the
  SHA-256 that GitHub lists before anything is installed. Versions up to 0.2.0
  have no updater and need one last manual update.

### Fixed
- The `.rpm` can be installed on openSUSE (Tumbleweed and Leap 16).
- The README no longer promises Intel Mac downloads; they are Apple Silicon only.

## 0.2.0 - 2026-12-16

### Fixed
- Images were never written: `clean --apply` reported success and left every
  image unchanged.
- WAV files with a comment or software tag crashed the whole batch.
- Stripping JPEG dropped the colour profile and rotation; APNG lost its
  animation; WebP got an invalid header; TIFF became a single-page PNG.
- PDF: metadata in compressed objects, XMP, thumbnails and earlier revisions
  survived, and edits corrupted file offsets.
- RTF output was structurally broken; non-UTF-8 HTML/SVG text was destroyed.
- OOXML custom properties, comment authors and thumbnails were ignored, and empty
  dates made `core.xml` invalid. EPUB lost its required identifier and cover.
- `verify` passed missing or unreadable files and failed every clean JPEG.
- `--exclude`, `--signature`, `--keep-cover-art` and `--remove-unset-credits` did
  nothing, or only worked together with a credit option.
- The signature "udio" matched "Studio" and "Audio".
- Cleaning reset file permissions and replaced symlinks.
- GUI: scans froze the window, only the first selected file was used, and Compare
  did not show a real result.
- The `.deb` depended on a package that does not exist and could not be
  installed; it now needs Debian 13 or Ubuntu 26.04 and newer. The Arch
  `PKGBUILD` had the same kind of error.

### Added
- HEIC, AVIF, GIF, MP4/MOV/M4V/3GP, FLAC, Ogg, Opus, M4A and macro Office files.
- Scrubbing of photos embedded in documents.
- Re-scan of every result before it replaces the original.
- `--output`, `--overwrite`, `--backup`, `--report`, `watch`, multiple paths.
- Decoded GPS positions and named EXIF tags; download-origin attributes (Linux).
- GUI: drag and drop, cancel, output modes, audio credits, report export.
- Test suite and CI on Linux, Windows and macOS.

### Changed
- `verify` exits 2 when a file could not be checked, and covers all removable
  metadata rather than only AI signatures for audio.
- Image levels 1-3 keep the original format instead of converting to JPEG.
- HTML `description`, `keywords` and `robots` are kept.
- PySide6 is now the optional `gui` extra; pypdf 5 or newer is required.
- The Flatpak has file access and no longer has network access.
