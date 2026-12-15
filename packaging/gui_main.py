"""PyInstaller entry point for the standalone Metascrub GUI binary."""
import sys

from metascrub.gui import main

if __name__ == "__main__":
    sys.exit(main())
