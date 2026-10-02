from __future__ import annotations

import sys
from pathlib import Path

# When started as ``python transcript_cleaner`` (the directory), sys.path[0] is the
# package folder, so the ``transcript_cleaner`` package name is not importable until
# the repository root is on sys.path.
_root = Path(__file__).resolve().parent.parent
if str(_root) not in sys.path:
    sys.path.insert(0, str(_root))

from transcript_cleaner.ui.app import TranscriptCleanerApp


def main() -> None:
    app = TranscriptCleanerApp()
    app.mainloop()


if __name__ == "__main__":
    main()
