"""PyInstaller entry point.

gui/app.py uses relative imports (from . import paths), which break when
PyInstaller executes it as a top-level script ("attempted relative import
with no known parent package"). This launcher imports gui.app as a proper
package module instead, so all relative imports inside gui/* resolve.
"""
import sys

from gui.app import main

if __name__ == "__main__":
    sys.exit(main())
