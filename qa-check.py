#!/usr/bin/env python3
"""QA checklist for the Thailand Hilux Export static site.

Stdlib only. Rerun after any redesign / SEO / image integration:

    python3 ~/workspace/thailand-hilux-export/qa-check.py
    # or, from the site root:
    python3 qa-check.py [--root DIR] [--strict-warnings]

Exit code: 0 = no FAILs, 1 = at least one FAIL (warnings too, with
--strict-warnings). WARNs are mobile/SEO heuristics for a human to eyeball;
they never fail the run by themselves.

Checks
------
FAIL: expected HTML pages exist; internal links (incl. cleanUrls form,
      e.g. /stock -> stock.html, and same-site canonical/og URLs) resolve
      to files; referenced images exist (<img src>, og/twitter image,
      CSS url()); every WhatsApp link uses 923125388849; no placeholder
      text (XXX / lorem / placeholder) and no exact money price (the site
      rule is "FOB Bangkok price on request", never a fake exact FOB);
      meta viewport + non-empty <title> on every page; sitemap.xml parses,
      every entry maps to a real file, and every expected page is listed;
      stock.html carries TH-001..TH-025 with matching stock images.
WARN: missing meta description / alt text / lang, !=1 <h1>, duplicate
      titles or ids, TODO/TBD leftovers, page with no WhatsApp link,
      mobile CSS heuristics (media queries, fixed WhatsApp float,
      safe-area inset, horizontal-overflow guard, .reveal hidden without
      a no-JS fallback).
"""

import argparse
import re
import sys
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlparse

SITE_HOST = "www.motoraconnect.com"
WHATSAPP = "923125388849"

EXPECTED_PAGES = [
    "index.html",
    "stock.html",
    "hilux-revo.html",
    "fortuner.html",
    "d-max.html",
    "ranger.html",
    "triton.html",
    "shipping.html",
    "shipping-to-kenya.html",
    "shipping-to-tanzania.html",
    "shipping-to-uganda.html",
    "shipping-to-guyana.html",
    "shipping-to-jamaica.html",
    "contact.html",
]

PLACEHOLDER_RE = re.compile(r"\bXXX+\b|lorem\s+ipsum|\bplaceholder\b|example\.com", re.I)
LEFTOVER_RE = re.compile(r"\b(TODO|TBD|FIXME)\b")
# An exact money amount anywhere in visible copy / meta = fake-price risk.
# Deliberately ignores bare years, engine sizes (2.8), model codes (TH-001).
PRICE_RES = [
    re.compile(r"[$€£฿]\s?\d[\d,]*"),
    re.compile(r"\b(?:USD|THB|EUR|GBP)\s?\d[\d,]*", re.I),
    re.compile(r"\b\d{1,3}(?:,\d{3})+\s*(?:USD|THB|dollars?|baht)\b", re.I),
    re.compile(r"\bFOB\b[^<>]{0,40}?\b\d{4,}\b", re.I),
]
WA_RE = re.compile(r"(?:wa\.me/|api\.whatsapp\.com/send\?phone=|whatsapp\.com/send\?phone=)(\+?\d+)", re.I)
# A labelled range ("Indicative Thailand range: ฿950,000-1,150,000") is not an
# exact FOB price, but it is still a published number a human must verify is
# real - so WARN (grouped), and strip it before the exact-price FAIL scan.
PRICE_RANGE_RE = re.compile(
    r"(?:[$€£฿]|USD|THB)\s?\d[\d,]*\s*[–—-]\s*(?:[$€£฿]|USD|THB)?\s?\d[\d,]*", re.I)
IMAGE_EXTS = {".webp", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".avif", ".ico"}


class Page(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links = []          # (attr, raw_url)
        self.images = []         # (raw_src, alt_or_None)
        self.metas = {}          # name/property -> content
        self.title = ""
        self.h1 = 0
        self.lang = None
        self.ids = []
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "html":
            self.lang = a.get("lang")
        elif tag == "title":
            self._in_title = True
        elif tag == "h1":
            self.h1 += 1
        elif tag == "meta":
            key = a.get("name") or a.get("property")
            if key:
                self.metas[key.lower()] = a.get("content", "")
        elif tag == "img":
            self.images.append((a.get("src", ""), a.get("alt")))
            if a.get("srcset"):
                for part in a["srcset"].split(","):
                    url = part.strip().split(" ")[0]
                    if url:
                        self.images.append((url, a.get("alt")))
        for attr in ("href", "src"):
            if a.get(attr):
                self.links.append((attr, a[attr]))
        if a.get("id"):
            self.ids.append(a["id"])

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._in_title:
            self.title += data


class Report:
    def __init__(self):
        self.fails, self.warns, self.passes = [], [], 0

    def ok(self, msg):
        self.passes += 1
        print(f"  PASS  {msg}")

    def fail(self, msg):
        self.fails.append(msg)
        print(f"  FAIL  {msg}")

    def warn(self, msg):
        self.warns.append(msg)
        print(f"  WARN  {msg}")


def resolve(root: Path, page_dir: Path, raw: str):
    """Map a URL to a local path, or None if external/irrelevant.

    Handles absolute (/stock.html), relative (stock.html), cleanUrls
    (/stock -> stock.html), directory root (/ -> index.html), and
    same-site absolute URLs (canonical / og:image).
    """
    raw = raw.strip()
    if not raw or raw.startswith(("#", "mailto:", "tel:", "data:", "javascript:")):
        return None
    parsed = urlparse(raw)
    if parsed.scheme in ("http", "https"):
        if parsed.netloc != SITE_HOST:
            return None  # external (fonts, wa.me, ...) - not a file check
        path = parsed.path
    elif parsed.netloc:  # protocol-relative //host/...
        return None
    else:
        path = parsed.path
    path = unquote(path)
    if not path:
        return None
    if path.startswith("/"):
        target = root / path.lstrip("/")
    else:
        target = page_dir / path
    if path.endswith("/") or target.is_dir():
        target = target / "index.html"
    if target.suffix == "" and not target.exists():
        # cleanUrls: /stock serves stock.html
        if (target.with_suffix(".html")).exists():
            return target.with_suffix(".html")
        return target.with_suffix(".html")  # report the expected file
    return target


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=str(Path(__file__).resolve().parent),
                    help="site root (default: folder containing this script)")
    ap.add_argument("--strict-warnings", action="store_true",
                    help="exit 1 on warnings as well as failures")
    args = ap.parse_args()
    root = Path(args.root).expanduser().resolve()
    r = Report()
    print(f"QA: {root}  (WhatsApp must be {WHATSAPP})")

    # ---- 1. Expected pages exist -------------------------------------
    print("\n[1] Expected HTML pages")
    pages = {}
    for name in EXPECTED_PAGES:
        p = root / name
        if p.is_file():
            r.ok(name)
            parser = Page()
            parser.feed(p.read_text(errors="ignore"))
            pages[name] = (p, parser)
        else:
            r.fail(f"missing page: {name}")
    extra = sorted(p.name for p in root.glob("*.html") if p.name not in EXPECTED_PAGES)
    for name in extra:  # new page from another worker: audit it too
        r.warn(f"unexpected extra page (auditing it anyway): {name}")
        parser = Page()
        parser.feed((root / name).read_text(errors="ignore"))
        pages[name] = (root / name, parser)

    # ---- 2. Per-page head basics --------------------------------------
    print("\n[2] Viewport / title / description / h1 / lang")
    titles = {}
    for name, (_, pg) in sorted(pages.items()):
        vp = pg.metas.get("viewport", "")
        if "width=device-width" in vp.replace(" ", ""):
            r.ok(f"{name}: viewport")
        else:
            r.fail(f"{name}: meta viewport missing or lacks width=device-width ({vp!r})")
        title = pg.title.strip()
        if title:
            r.ok(f"{name}: title ({len(title)} chars)")
            titles.setdefault(title, []).append(name)
        else:
            r.fail(f"{name}: <title> missing/empty")
        if not pg.metas.get("description", "").strip():
            r.warn(f"{name}: no meta description")
        if pg.h1 != 1:
            r.warn(f"{name}: {pg.h1} <h1> elements (expected 1)")
        if not pg.lang:
            r.warn(f"{name}: <html> has no lang attribute")
        dup_ids = sorted({i for i in pg.ids if pg.ids.count(i) > 1})
        if dup_ids:
            r.warn(f"{name}: duplicate id(s): {', '.join(dup_ids)}")
    for title, names in titles.items():
        if len(names) > 1:
            r.warn(f"duplicate title on {', '.join(names)}: {title!r}")

    # ---- 3. Internal links resolve ------------------------------------
    print("\n[3] Internal links resolve to files")
    checked = broken = 0
    for name, (path, pg) in sorted(pages.items()):
        for attr, raw in pg.links:
            target = resolve(root, path.parent, raw)
            if target is None:
                continue
            checked += 1
            if not target.is_file():
                broken += 1
                r.fail(f"{name}: {attr}={raw!r} -> missing {target.relative_to(root) if target.is_relative_to(root) else target}")
            # fragment must exist in the target page
            frag = urlparse(raw).fragment
            if frag and target.name in pages and frag not in pages[target.name][1].ids:
                r.warn(f"{name}: link {raw!r} fragment #{frag} not found in {target.name}")
    if not broken:
        r.ok(f"all {checked} internal link(s) resolve")

    # ---- 4. Referenced images exist -----------------------------------
    print("\n[4] Referenced images exist (+ alt text)")
    img_checked = img_broken = 0
    for name, (path, pg) in sorted(pages.items()):
        refs = list(pg.images)
        for key in ("og:image", "twitter:image"):
            if pg.metas.get(key):
                refs.append((pg.metas[key], "meta"))
        for src, alt in refs:
            if alt is None or (isinstance(alt, str) and not alt.strip()):
                r.warn(f"{name}: <img src={src!r}> missing/empty alt")
            target = resolve(root, path.parent, src)
            if target is None:
                continue
            img_checked += 1
            if not target.is_file():
                img_broken += 1
                r.fail(f"{name}: image {src!r} -> missing file")
            elif target.stat().st_size == 0:
                img_broken += 1
                r.fail(f"{name}: image {src!r} is 0 bytes")
    css = root / "style.css"
    if css.is_file():
        for url in re.findall(r"url\(\s*['\"]?([^'\")]+)", css.read_text(errors="ignore")):
            target = resolve(root, root, url)
            if target is not None:
                img_checked += 1
                if not target.is_file():
                    img_broken += 1
                    r.fail(f"style.css: url({url}) -> missing file")
    else:
        r.fail("style.css missing")
    if not img_broken:
        r.ok(f"all {img_checked} referenced image(s) exist and are non-empty")

    # ---- 5. WhatsApp number -------------------------------------------
    print("\n[5] WhatsApp links")
    total_wa = bad_wa = 0
    for name, (path, _) in sorted(pages.items()):
        text = path.read_text(errors="ignore")
        nums = [n.lstrip("+") for n in WA_RE.findall(text)]
        total_wa += len(nums)
        for n in sorted(set(nums)):
            if n != WHATSAPP:
                bad_wa += 1
                r.fail(f"{name}: WhatsApp link uses {n}, expected {WHATSAPP}")
        if not nums:
            r.warn(f"{name}: no WhatsApp link on page")
    if not bad_wa:
        r.ok(f"all {total_wa} WhatsApp link(s) use {WHATSAPP}")

    # ---- 6. Placeholders / fake exact prices --------------------------
    print("\n[6] No placeholders, no exact money price")
    hits = 0
    for name, (path, _) in sorted(pages.items()):
        text = path.read_text(errors="ignore")
        ranges = PRICE_RANGE_RE.findall(text)
        if ranges:
            r.warn(f"{name}: {len(ranges)} indicative price range(s), e.g. {ranges[0]!r} "
                   "- coordinator must verify these are real, not invented")
            text = PRICE_RANGE_RE.sub(" ", text)
        for label, rx in (("placeholder text", PLACEHOLDER_RE),):
            found = rx.findall(text)
            if found:
                hits += len(found)
                r.fail(f"{name}: {len(found)}x {label}, e.g. {found[0]!r}")
        exact = [m.group(0) for rx in PRICE_RES for m in rx.finditer(text)]
        if exact:
            hits += len(exact)
            r.fail(f"{name}: {len(exact)} exact price(s), e.g. {exact[0]!r} "
                   "(rule: FOB price on request)")
        for m in LEFTOVER_RE.finditer(text):
            r.warn(f"{name}: leftover {m.group(0)} in markup")
    if not hits:
        r.ok("no XXX/lorem/placeholder and no exact $/USD/THB/FOB amount")

    # ---- 7. Stock: 25 vehicles ----------------------------------------
    print("\n[7] Stock count (25 vehicles)")
    stock = root / "stock.html"
    if stock.is_file():
        codes = sorted(set(re.findall(r"\bTH-(\d{3})\b", stock.read_text(errors="ignore"))))
        expected = [f"{i:03d}" for i in range(1, 26)]
        if codes == expected:
            r.ok("stock.html lists TH-001..TH-025")
        else:
            r.fail(f"stock.html codes {['TH-' + c for c in codes]} != TH-001..TH-025")
        missing_imgs = [f"th-{i:03d}.webp" for i in range(1, 26)
                        if not (root / "images" / "stock" / f"th-{i:03d}.webp").is_file()]
        if missing_imgs:
            r.fail(f"missing stock image(s): {', '.join(missing_imgs)}")
        else:
            r.ok("images/stock/th-001.webp..th-025.webp all exist")

    # ---- 8. Sitemap -----------------------------------------------------
    print("\n[8] Sitemap")
    sm = root / "sitemap.xml"
    if not sm.is_file():
        r.fail("sitemap.xml missing")
    else:
        try:
            tree = ET.parse(sm)
            locs = [e.text.strip() for e in tree.getroot().iter()
                    if e.tag.endswith("}loc") or e.tag == "loc"]
        except ET.ParseError as e:
            locs = []
            r.fail(f"sitemap.xml does not parse: {e}")
        listed = set()
        for loc in locs:
            target = resolve(root, root, loc)
            if target is None:
                r.warn(f"sitemap entry is external/unresolvable: {loc}")
            elif not target.is_file():
                r.fail(f"sitemap entry {loc} -> missing {target.name}")
            else:
                listed.add(target.name)
        if locs and len(listed) == len(locs):
            r.ok(f"all {len(locs)} sitemap entries map to real files")
        for name in EXPECTED_PAGES:
            if name not in listed:
                r.fail(f"{name} is not in sitemap.xml")
    robots = root / "robots.txt"
    if robots.is_file():
        if "sitemap" in robots.read_text(errors="ignore").lower():
            r.ok("robots.txt references the sitemap")
        else:
            r.warn("robots.txt has no Sitemap: line")
    else:
        r.warn("robots.txt missing")

    # ---- 9. Mobile CSS heuristics (warnings only) ---------------------
    print("\n[9] Mobile CSS heuristics (manual eyeball still needed)")
    if css.is_file():
        css_text = css.read_text(errors="ignore")
        if css_text.count("{") != css_text.count("}"):
            r.fail(f"style.css braces unbalanced: {css_text.count('{')} open vs "
                   f"{css_text.count('}')} close (truncated write?)")
        # (selector, body) pairs; inner rules of @media blocks are captured too.
        # Strip comments first so a comment above a rule doesn't pollute its
        # selector text.
        css_nc = re.sub(r"/\*.*?\*/", "", css_text, flags=re.S)
        rules = [(s.strip(), b) for s, b in re.findall(r"([^{}]+)\{([^{}]*)\}", css_nc)]

        def bodies_for(sel):
            return [b for s, b in rules
                    if sel in [part.strip() for part in s.split(",")]]

        media = re.findall(r"@media[^{]+", css_text)
        if media:
            r.ok(f"{len(media)} @media block(s): {'; '.join(m.strip() for m in media)}")
        else:
            r.warn("style.css has no @media queries - mobile layout unverified")
        if any("position:fixed" in b.replace(" ", "") for b in bodies_for(".wa-float")):
            r.ok(".wa-float is position:fixed (sticky WhatsApp)")
        else:
            r.warn(".wa-float not found as position:fixed - sticky WhatsApp may be gone")
        if "safe-area-inset" not in css_text:
            r.warn("no env(safe-area-inset-*) in CSS - fixed WhatsApp/header may sit under iPhone notch/home bar")
        if not re.search(r"overflow-x\s*:\s*(hidden|clip)", css_text):
            r.warn("no overflow-x guard on html/body - check 320-390px widths for sideways scroll (gallery/hero text)")
        if any(re.search(r"opacity:\s*0\b", b) for b in bodies_for(".reveal")):
            if re.search(r"@media\s*\(\s*scripting:\s*enabled\s*\)", css_text):
                r.ok(".reveal hidden only under @media (scripting:enabled) - no-JS safe")
            else:
                r.warn(".reveal starts opacity:0 and needs JS IntersectionObserver - content stays invisible if JS fails/blocked (add <noscript> or JS-added class)")
        # Tap-target hint: a selector passes if any of its rules gives it
        # min-height >=44px, or vertical padding that reaches ~44px total.
        for sel in (".btn", ".menu-btn", ".filter", ".main-nav a", "footer a", ".wa-float"):
            bodies = bodies_for(sel)
            if not bodies:
                continue
            heights = [int(m) for b in bodies
                       for m in re.findall(r"min-height:\s*(\d+)px", b)]
            heights += [int(m) * 2 + 18 for b in bodies
                        for m in re.findall(r"padding:\s*(\d+)px", b)]
            if not heights or max(heights) < 44:
                r.warn(f"{sel} tap height likely <44px (no min-height>=44px / enough padding found)")

    # ---- Summary --------------------------------------------------------
    print(f"\nSUMMARY: {r.passes} pass, {len(r.warns)} warn, {len(r.fails)} fail")
    if r.fails:
        print("FAILURES:")
        for f in r.fails:
            print(f"  - {f}")
    if r.warns:
        print("WARNINGS (eyeball, not blocking):")
        for w in r.warns:
            print(f"  - {w}")
    if r.fails or (args.strict_warnings and r.warns):
        return 1
    print("QA OK" if not r.warns else "QA OK with warnings above")
    return 0


if __name__ == "__main__":
    sys.exit(main())
