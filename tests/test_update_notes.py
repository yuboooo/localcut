"""Exercise the real feed generator with text that must not inject markup."""
from pathlib import Path
import subprocess
import sys
import xml.etree.ElementTree as ET

import pytest


@pytest.mark.parametrize("beta", [True, False])
def test_notes_for_native_and_legacy_windows(tmp_path, beta):
    script = Path(__file__).resolve().parents[1] / "packaging/feed.py"
    notes = tmp_path / ("packaging/BetaNotes.txt" if beta else "app/Resources/WhatsNew.txt")
    notes.parent.mkdir(parents=True)
    notes.write_text("First & second\nUse <text>\n\nNext\nTry again.\n")
    version = "1.0.0-beta.4" if beta else "1.0.0"
    dmg = tmp_path / f"LocalCut-{version}-arm64.dmg"
    dmg.write_bytes(b"test")
    subprocess.run([sys.executable, script, dmg, "fixture", version], cwd=tmp_path, check=True)
    item = ET.parse(tmp_path / "appcast.xml").find("channel/item")
    body = item.findtext("description")
    assert "<strong>First &amp; second</strong><br>Use &lt;text&gt;" in body
    assert body.count("<strong>") == 2
    assert ("No Apple Developer ID" in body) is beta
    assert item.find("enclosure").get("length") == "4"
