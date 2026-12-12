"""Wire entry point, including support for Python's safe-path (-P) mode."""

from pathlib import Path
import sys

BOT_DIRECTORY = Path(__file__).resolve().parent
sys.path.insert(0, str(BOT_DIRECTORY))
sys.path.insert(0, str(BOT_DIRECTORY / "vendor"))

import makefun_bot
import strategy


if __name__ == "__main__":
    makefun_bot.run(strategy.on_batch, on_hello=strategy.on_hello,
                    on_done=strategy.on_done)
