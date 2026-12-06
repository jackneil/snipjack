"""What the built app runs: the same entry point as python -m snipper."""
import sys

from snipper.__main__ import main

if __name__ == "__main__":
    sys.exit(main())
