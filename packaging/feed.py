"""Generate a single stable or beta Sparkle item. Sign the final XML separately."""
from html import escape
from pathlib import Path
import re
import sys
import xml.etree.ElementTree as ET

image, signature, version = sys.argv[1:]
match = re.fullmatch(r"(\d+\.\d+\.\d+)(?:-beta\.([1-9]\d{0,2}))?", version)
if not match:
    raise ValueError(version)
base_version, beta = match.groups()
build = f"{base_version}b{beta}" if beta else version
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
notes = Path("packaging/BetaNotes.txt" if beta else "app/Resources/WhatsNew.txt")
# Standard Sparkle clients render this as HTML. The native panel reads the same
# heading and body pairs as text, without executing remote markup.
blocks = []
for paragraph in notes.read_text().strip().split("\n\n"):
    title, split, detail = escape(paragraph, quote=False).partition("\n")
    body = f"<strong>{title}</strong><br>{detail}" if split else title
    blocks.append(f"<p>{body}</p>")
if beta:
    blocks.append("<p><small>Beta build · No Apple Developer ID signature or notarization</small></p>")
ET.SubElement(item, "description").text = "".join(blocks)
ET.SubElement(item, f"{{{ns}}}version").text = build
ET.SubElement(item, f"{{{ns}}}shortVersionString").text = version
ET.SubElement(item, f"{{{ns}}}minimumSystemVersion").text = "26.0"
ET.SubElement(item, "enclosure", {
    "url": f"{base}/download/v{version}/{path.name}",
    "type": "application/octet-stream",
    "length": str(path.stat().st_size),
    f"{{{ns}}}edSignature": signature,
})
ET.ElementTree(rss).write(path.with_name("appcast.xml"), encoding="utf-8", xml_declaration=True)
