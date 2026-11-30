"""Print the text-bearing structure of an ICML file or of the stories inside an IDML.

Usage: python inspect_icml.py FILE.icml|FILE.idml
Shows, in document order: paragraph style, character runs (language, style, text with
special characters made visible), footnotes, index page references, hyperlink
destinations, XML elements and attributes, and labelled page items.
"""
import sys
import xml.etree.ElementTree as ET
import zipfile

sys.stdout.reconfigure(encoding="utf-8")

VISIBLE = {" ": "⍽NBSP", "\t": "⇥TAB", " ": "↵LSEP", " ": "¶PSEP", " ": "·",
           "́": "◌́(U+0301)", "​": "ZWSP"}


def show(s: str) -> str:
    return "".join(VISIBLE.get(c, c) for c in s)


def walk(el, depth=0, out=None):
    tag = el.tag
    pad = "  " * depth
    if tag == "ParagraphStyleRange":
        out.append(f"{pad}¶ {el.get('AppliedParagraphStyle')}")
    elif tag == "CharacterStyleRange":
        lang = el.get("AppliedLanguage", "-")
        out.append(f"{pad}» lang={lang} cs={el.get('AppliedCharacterStyle')}")
    elif tag == "Content":
        out.append(f"{pad}  «{show(el.text or '')}»")
    elif tag == "Br":
        out.append(f"{pad}  <Br/>")
    elif tag in ("PageReference", "HyperlinkTextDestination", "XMLElement", "XMLAttribute", "Topic"):
        attrs = {k: v for k, v in el.attrib.items() if k in (
            "Self", "PageReferenceType", "ReferencedTopic", "PageNumberStyleOverride", "Name",
            "MarkupTag", "Value", "SortOrder", "DestinationUniqueKey", "XMLContent")}
        out.append(f"{pad}{tag} {attrs}")
    elif tag == "Footnote":
        out.append(f"{pad}Footnote:")
    elif tag in ("Rectangle", "Image", "PDF"):
        out.append(f"{pad}{tag} Self={el.get('Self')}")
    elif tag == "KeyValuePair":
        out.append(f"{pad}KeyValuePair {el.get('Key')}={el.get('Value')!r}")
    elif tag == "Label":
        out.append(f"{pad}Label:")
    for child in el:
        walk(child, depth + 1, out)
    # processing instructions are dropped by ElementTree: report ACE codes from the raw text
    return out


def main(path):
    if path.lower().endswith(".idml"):
        z = zipfile.ZipFile(path)
        names = [n for n in z.namelist() if n.startswith("Stories/")]
        docs = [(n, z.read(n)) for n in sorted(names)]
        docs.append(("designmap.xml", z.read("designmap.xml")))
        for extra in ("XML/BackingStory.xml", "XML/Tags.xml"):
            if extra in z.namelist():
                docs.append((extra, z.read(extra)))
    else:
        docs = [(path, open(path, "rb").read())]
    for name, raw in docs:
        text = raw.decode("utf-8")
        print(f"===== {name}  (ACE PIs: {text.count('<?ACE')}, e.g. {sorted(set(text.split('<?ACE')[1:2]))})")
        root = ET.fromstring(raw)
        for line in walk(root, 0, []):
            print(line)


if __name__ == "__main__":
    main(sys.argv[1])
