"""
Build the GitHub Pages site (static only, no server):  .venv/bin/python tools/build_site.py

NOTE: docs/index.html is now a small redirect to ./atlas/ (the anonymous demo) and this script no longer writes it.
The full main page is kept, outside the published folder, in site_backup/_main_backup.html; it is also where the
twin data for --reuse-data / --twin-only (and so the Docker image) now comes from (DATA_PAGE below).
To publish the main page at the site root again: in main(), uncomment the write_static(SRC..., OUT) line (and, to
refresh the backup too, the write_static(SRC..., DATA_PAGE) line). Or by hand: cp site_backup/_main_backup.html docs/index.html

  1. runs run.py, which writes twin.html (the twin data and three.js are already inside it)
  2. copies it to docs/index.html with STATIC_SITE = true: the page then looks for a server only at
     http://localhost:8765/health (the Docker image on the visitor's computer). If one answers, Configure and other
     handover rules use it; if not, Configure shows the "docker run ..." box and other handover rules say so
  3. checks the copy loads nothing from outside the file (no 127.0.0.1, no file paths, no <script src>/<link href>;
     http://localhost:8765 is the one allowed address)

Page-only changes (viewer.html edited, same data):  python tools/build_site.py --reuse-data
  Skips run.py: takes the twin data that is already inside docs/index.html and puts it into the current viewer.html
  (the Strategies tab's data is refreshed from results/study/alloc_report/strategies_page.json when that file exists).
  Use it on a machine without the study data (data/study_v2/ is not in the repository, and without it run.py would
  fall back to the v1 routes). It also writes twin.html, so the result can be opened and checked locally.

Docker image (Dockerfile):  python tools/build_site.py --twin-only
  Only twin.html, as --reuse-data, for the image's server; docs/index.html is not touched.

Anonymous copy (double-blind demo):  add --anon to any of the above, e.g. python tools/build_site.py --reuse-data --anon
  Also writes twin_anon.html: twin.html with ANON_BUILD = true (the page's anonymous mode, as twin.html?anon=1) and the
  institute, user and link names taken out of the file itself (comments and data included). docs/index.html is not
  affected by --anon. Without --twin-only, --anon also writes
    docs/atlas/twin/index.html  the static GitHub Pages copy of twin_anon.html (as docs/index.html was of twin.html),
                                served at https://smrutee20.github.io/5G-digital-twin/atlas/twin/
    docs/atlas/index.html       the ATLAS landing page (the QR code's address, .../atlas/): two cards, the twin
                                (./twin/) and the learning platform, from tools/atlas_landing/landing.html with the
                                two preview pictures (tools/atlas_landing/*_preview.jpg) put in as data URIs
  Both are checked: nothing loaded from outside the file, and none of the names (the landing page may link only to
  the learning platform and the GitHub repository: LANDING_LINKS).

docs/screenshots/ is left as it is. GitHub Pages: Settings -> Pages -> branch main, folder /docs.
"""
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC, OUT = ROOT / "twin.html", ROOT / "docs" / "index.html"
DATA_PAGE = ROOT / "site_backup" / "_main_backup.html"          # the main page (static copy), kept outside docs/: holds the twin data
ANON_OUT = ROOT / "twin_anon.html"
ANON_SITE = ROOT / "docs" / "atlas" / "twin" / "index.html"  # the anonymous copy on GitHub Pages: .../atlas/twin/
LANDING_SRC = ROOT / "tools" / "atlas_landing" / "landing.html"  # the ATLAS landing page (template) ...
LANDING_OUT = ROOT / "docs" / "atlas" / "index.html"          # ... published at .../atlas/ (the QR code points here)
MARK = "const DATA = "
LOCAL_SERVER = '"http://localhost:8765"'                       # viewer.html's LOCAL_SERVER (the Docker image)


def reuse_data():
    """twin.html from the current viewer.html and the data inside DATA_PAGE (what run.py's build_page does,
    with the saved data instead of a new simulation). DATA_PAGE was docs/index.html before that became a redirect."""
    sys.path.insert(0, str(ROOT))
    import config as C
    old = DATA_PAGE.read_text(encoding="utf-8")
    start = old.index(MARK) + len(MARK)
    data, _ = json.JSONDecoder().raw_decode(old[start:])           # "<\/" in the page is plain "</" once decoded
    data.setdefault("delay_ms", C.DELAY_MS)                         # as run.py adds them (for the live packet status)
    data.setdefault("processing_ms", C.PROCESSING_MS)
    alloc = ROOT / "results" / "study" / "alloc_report" / "strategies_page.json"   # Strategies tab: refreshed when present
    if alloc.exists():
        data["tasks"]["allocation"] = json.loads(alloc.read_text(encoding="utf-8"))
    libs = "".join("<script>\n" + (ROOT / "vendor" / f).read_text(encoding="utf-8").replace("</script", "<\\/script")
                   + "\n</script>\n" for f in ("three.min.js", "OrbitControls.js"))
    page = (ROOT / "viewer.html").read_text(encoding="utf-8")
    page = page.replace("<!--LIBRARIES-->", libs).replace("/*DATA*/null", json.dumps(data).replace("</", "<\\/"))
    SRC.write_text(page, encoding="utf-8", newline="\n")
    walk = data["twin"].get("walk_scene", "v1")
    print(f"wrote twin.html from viewer.html and the data in {DATA_PAGE.relative_to(ROOT)} ({len(data['twin']['routes'])} routes, twin {walk})")


LEARN_URL = "https://anujjtiwari.github.io/SetuCity/"            # the one name left in the anonymous file (a link)
# --anon: what the anonymous file must not contain anywhere (checked after the replacements)
ANON_REPLACE = [(r"https?://anujjtiwari\.github\.io/SetuCity/?", "#"), (r"ghcr\.io/smrutee20/", ""),
                (r"IIT ?Gandhinagar", "Campus"), (r"IITGN", "campus"), (r"Setu ?city", "learning platform"),
                (r"smrutee20|anujjtiwari", "user"), (r"Lal ?Minar", "the tower"), (r"Sabarmati", "the river")]
ANON_FORBIDDEN = r"(?i)gandhinagar|iitgn|setu ?city|smrutee|anujj|github\.io|lal ?minar|sabarmati"
# the page's anonymise() in Python (viewer.html), so the names are not in the file at all, not only hidden
ANON_ROUTE = {"Hostels → Lal Minar": "Hostel area → Academic area", "Hostels → Sports complex": "Hostel area → Sports area",
              "Academic area → Guest house": "Academic area → Guest house area"}
ANON_AREA = [(r"(?i)hostel|student lounge|mini library|old mess", "Hostel area"),
             (r"(?i)academic|auditorium|^block \d$", "Academic area")]
ANON_RENAME, ANON_DROP = {"Central Arcade": "Medical center"}, r"(?i)lal minar|sabarmati|river|tower"


def anonymise_data(d):
    """What viewer.html's anonymise() does when the page opens, done on the data before it goes into the file.
    Returns the names that were taken out (they are then checked to be nowhere in the file)."""
    gone = set()
    for r in d["twin"]["routes"]:
        r["name"] = ANON_ROUTE.get(r["name"], f"Route {r['id']}")
        r.pop("places", None)
    c = d.get("context")
    if c:
        labels, areas = [], {}
        for name, x, y, *rest in c["labels"]:
            area = next((a for pat, a in ANON_AREA if re.search(pat, name)), None)
            if re.search(ANON_DROP, name) or area:
                gone.add(name)
                if area:
                    areas.setdefault(area, []).append((x, y))
            else:
                if name in ANON_RENAME:
                    gone.add(name)
                labels.append([ANON_RENAME.get(name, name), x, y, *rest])
        for name, p in areas.items():
            labels.append([name, round(sum(q[0] for q in p) / len(p), 1), round(sum(q[1] for q in p) / len(p), 1)])
        c["labels"] = labels
        if "lalminar" in c.get("zones", {}):
            c["zones"]["tower"] = dict(c["zones"].pop("lalminar"), label="Tower")
        c["source"] = "OpenStreetMap contributors (ODbL)"
    if d.get("pcap"):
        clean = lambda s: re.sub(r"(?i)iitgn", "campus", str(s))
        d["pcap"]["captures"] = [clean(s) for s in d["pcap"].get("captures", [])]
        for fr in d["pcap"].get("frames", []):
            fr["capture"] = clean(fr["capture"])
        return gone - {"Guest House", "Indoor Sports Complex"}           # generic words, fine as text


REPO_URL = "https://github.com/smrutee20/5G-digital-twin"
LANDING_LINKS = (LEARN_URL, REPO_URL)                           # the only outside addresses the landing page may hold
LANDING_PICTURES = {"{{TWIN_PREVIEW}}": "twin_preview.jpg", "{{SETUCITY_PREVIEW}}": "setucity_preview.jpg"}


def write_landing():
    """docs/atlas/index.html: the landing page template with its two preview pictures put in as data URIs, checked to
    load nothing from outside and to hold no names other than its two links (and the learning platform's own name)."""
    import base64
    page = LANDING_SRC.read_text(encoding="utf-8")
    for key, name in LANDING_PICTURES.items():
        assert page.count(key) == 1, f"{LANDING_SRC.name}: {key} not found once"
        b64 = base64.b64encode((LANDING_SRC.parent / name).read_bytes()).decode("ascii")
        page = page.replace(key, "data:image/jpeg;base64," + b64)
    checked = page
    for url in LANDING_LINKS:
        checked = checked.replace(url, "")
    checked = re.sub(r"Setu(<b>)?City(</b>)?", "", checked)          # the platform's name on its card is allowed
    problems = sorted(set(re.findall(r"https?://[^\s\"'<>)]+", checked)))      # any other outside address
    problems += re.findall(r'<script[^>]+src=|<link[^>]+href="(?!data:)|<img[^>]+src="(?!data:)|@import|url\((?!data:)', checked)
    problems += sorted(set(re.findall(ANON_FORBIDDEN, checked)))
    if problems:
        sys.exit(f"{LANDING_OUT.relative_to(ROOT)}: outside resources or names left: {problems}")
    LANDING_OUT.parent.mkdir(parents=True, exist_ok=True)
    LANDING_OUT.write_text(page, encoding="utf-8", newline="\n")
    print(f"wrote {LANDING_OUT.relative_to(ROOT)} ({LANDING_OUT.stat().st_size / 1e3:.0f} kB), landing page (links: ./twin/, "
          "the learning platform, the GitHub repository)")


def write_anon():
    """twin_anon.html: the anonymous mode switched on in the file, the page data anonymised, and the institute,
    landmark, user and link names taken out of its text (comments and code included)."""
    page = SRC.read_text(encoding="utf-8")
    flag = "const ANON_BUILD = false;"
    assert page.count(flag) == 1, "viewer.html: ANON_BUILD flag not found"
    page = page.replace(flag, "const ANON_BUILD = true;")
    start = page.index(MARK) + len(MARK)
    data, end = json.JSONDecoder().raw_decode(page[start:])
    gone = anonymise_data(data)
    page = page[:start] + json.dumps(data, ensure_ascii=False).replace("</", "<\\/") + page[start + end:]
    # the page's anonymise() is not needed (data already done), and its lists hold the names
    a = page.index("function anonymise(D) {")
    b = page.index("\n  return D;\n}\n", a) + len("\n  return D;\n}\n")
    page = page[:a] + "function anonymise(D) { return D; }       // done when the file was built\n" + page[b:]
    page = page.replace("<title>IITGN 5G Twin</title>", "<title>Campus 5G Digital Twin</title>")
    page = page.replace("<h1>IIT Gandhinagar 5G digital twin</h1>", "<h1>Campus 5G Digital Twin</h1>")
    # the learning-platform button keeps its link (it must open); the link is set aside, the names taken out of
    # everything else, then the link is put back. Its text on the page is "Interactive learning platform".
    hold = "\x00LEARN_URL\x00"
    page = page.replace(LEARN_URL, hold)
    page = page.replace("setucity", "learnlink")                    # the button's class / id
    for pat, new in ANON_REPLACE[1:]:
        page = re.sub(pat, new, page, flags=re.I)
    low = page.lower()
    left = sorted(set(re.findall(ANON_FORBIDDEN, page)) | {n for n in gone if n.lower() in low})
    page = page.replace(hold, LEARN_URL)
    if left:
        sys.exit(f"twin_anon.html still contains {left}")
    ANON_OUT.write_text(page, encoding="utf-8", newline="\n")
    print(f"wrote {ANON_OUT.name} (anonymous mode on, data anonymised, {ANON_OUT.stat().st_size / 1e6:.1f} MB)")


def write_static(page, out):
    """The GitHub Pages copy of a page: STATIC_SITE = true, and checked to load nothing from outside the file."""
    flag = "const STATIC_SITE = false;"
    assert page.count(flag) == 1, "viewer.html: STATIC_SITE flag not found"
    page = page.replace(flag, "const STATIC_SITE = true;")
    page = page.replace('"http://127.0.0.1:8765"', "null")          # the (unused) local-server address

    assert page.count(LOCAL_SERVER) == 1, "viewer.html: LOCAL_SERVER not found"
    checked = page.replace(LOCAL_SERVER, "")                        # the one allowed address (see step 2)
    problems = [p for p in ("127.0.0.1", "localhost:", "file://", "/Users/") if p in checked]
    problems += re.findall(r'<script[^>]+src=|<link[^>]+href="(?!data:)|<img[^>]+src="(?!data:)', checked)
    if problems:
        sys.exit(f"{out.relative_to(ROOT)} would load outside resources: {sorted(set(problems))}")

    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(page, encoding="utf-8", newline="\n")
    print(f"wrote {out.relative_to(ROOT)} ({out.stat().st_size / 1e6:.1f} MB), static (no server calls)")


def main():
    anon = "--anon" in sys.argv
    if "--twin-only" in sys.argv:
        reuse_data()
        if anon:
            write_anon()
        return
    if "--reuse-data" in sys.argv:
        reuse_data()
    else:
        subprocess.run([sys.executable, "run.py"], cwd=ROOT, check=True)
    if anon:
        write_anon()
        write_static(ANON_OUT.read_text(encoding="utf-8"), ANON_SITE)
        write_landing()
    # docs/index.html is a redirect to ./atlas/ now, so the main page is no longer written there (see the NOTE at the
    # top). To restore the main page at the site root, uncomment the first line; the second refreshes the backup
    # (and the data the Docker image is built from) after a full run with new data.
    # write_static(SRC.read_text(encoding="utf-8"), OUT)
    # write_static(SRC.read_text(encoding="utf-8"), DATA_PAGE)
    print(f"{OUT.relative_to(ROOT)} not written (redirect to ./atlas/); main page backup: {DATA_PAGE.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
