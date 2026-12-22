"""Generate a single stable Sparkle item. Sign the final XML separately."""
from pathlib import Path
import re
import sys
import xml.etree.ElementTree as ET

image, signature, version = sys.argv[1:]
assert re.fullmatch(r"\d+\.\d+\.\d+", version)
path = Path(image)
assert path.name == f"LocalCut-{version}-arm64.dmg"
base = "https://github.com/yuboooo/localcut/releases"
ns = "http://www.andymatuschak.org/xml-namespaces/sparkle"
ET.register_namespace("sparkle", ns)
rss = ET.Element("rss", version="2.0")
channel = ET.SubElement(rss, "channel")
ET.SubElement(channel, "title").text = "LocalCut"
item = ET.SubElement(channel, "item")
ET.SubElement(item, "title").text = f"LocalCut {version}"
ET.SubElement(item, "description").text = Path("app/Resources/WhatsNew.txt").read_text()
for field in ("version", "shortVersionString"):
    ET.SubElement(item, f"{{{ns}}}{field}").text = version
ET.SubElement(item, f"{{{ns}}}minimumSystemVersion").text = "26.0"
ET.SubElement(item, "enclosure", {
    "url": f"{base}/download/v{version}/{path.name}",
    "type": "application/octet-stream",
    "length": str(path.stat().st_size),
    f"{{{ns}}}edSignature": signature,
})
ET.ElementTree(rss).write(path.with_name("appcast.xml"), encoding="utf-8", xml_declaration=True)
