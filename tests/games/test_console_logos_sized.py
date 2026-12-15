"""every console logo says its own size: the SNES one had only a viewBox,
and the player's console tab (an img sized by max-height / max-width) drew
it 0 x 0, the one console with no logo"""

import re
from pathlib import Path

LOGOS = Path(__file__).resolve().parents[2] / "webui" / "static" / "img" / "consoles"


def test_every_console_logo_has_a_width_and_height():
    files = sorted(LOGOS.glob("*.svg"))
    assert files
    for f in files:
        head = f.read_text(encoding="utf-8", errors="replace")[:600]
        root = re.search(r"<svg\b[^>]*>", head)
        assert root, f.name
        assert re.search(r'\swidth="[\d.]+"', root.group(0)) and re.search(r'\sheight="[\d.]+"', root.group(0)), \
            f"{f.name} needs width and height on <svg>"
