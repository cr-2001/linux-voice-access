"""Entry point for `python -m voicectl.stt FILE.wav`."""

from .cli import main

raise SystemExit(main())
