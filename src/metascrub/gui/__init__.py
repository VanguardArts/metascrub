"""PySide6 desktop GUI."""


def main():
    try:
        from .app import main as run
    except ModuleNotFoundError as exc:
        if exc.name != "PySide6":
            raise
        raise SystemExit("The GUI needs PySide6. Install it with: pip install 'metascrub[gui]'") from None
    return run()
