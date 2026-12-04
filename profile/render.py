#!/usr/bin/env python3
"""
Animated GitHub profile cards.

Writes every card into profile/cards/ as a self-contained SVG that works inside
GitHub's image sandbox: no JavaScript, one inline <style> block with CSS
keyframes, SMIL for the rest, fonts subset to the exact characters each card
uses and embedded as base64 WOFF, text measured from the font's hmtx table.

Environment:
  GITHUB_TOKEN / PROFILE_TOKEN  token for the GraphQL API
  PROFILE_USER                  override the username in config.json
  STATIC=1                      render the final frame only (no animation)
  CARDS_DIR                     write somewhere other than profile/cards
  PROFILE_SNAPSHOT              load data from a JSON file instead of the API
  SAMPLE=1                      force the clearly labelled sample data

Requires: pip install fonttools pillow
"""
import base64
import datetime as dt
import io
import json
import math
import os
import random
import re
import sys
import urllib.error
import urllib.request

from fontTools import subset as ftsubset
from fontTools.ttLib import TTFont
from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.environ.get("CARDS_DIR") or os.path.join(HERE, "cards")
STATIC = os.environ.get("STATIC") == "1"
TOKEN = os.environ.get("PROFILE_TOKEN") or os.environ.get("GITHUB_TOKEN")
CFG = json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8"))
ICONS = json.load(open(os.path.join(HERE, "icons.json"), encoding="utf-8"))
USER = os.environ.get("PROFILE_USER") or CFG["username"]
UA = {"User-Agent": "profile-cards-render/1.0"}

# ---------------------------------------------------------------- palette
BG, BORDER, TEXT, MUTED = "#0F1012", "#26292E", "#F3EEE6", "#A29C94"
TANG, BUTTER, SAGE, BLUSH = "#FF8A3D", "#FFD45C", "#8FD694", "#FF9EB1"
HEAT = ["#1C1E22", "#2E4429", "#4C7A38", "#8FD694", "#FFD45C", "#FF8A3D"]
INK = "#17130F"            # dark text on the solid colour cards
PANEL = "#16181B"          # raised surfaces on charcoal
CREAM = "#EFE8DC"
SOLIDS = [TANG, BLUSH, SAGE, BUTTER]
LANG_COLORS = [TANG, BUTTER, SAGE, BLUSH, "#E8D9C0", "#C9A27E", "#9DB89A", "#D9B8A0"]


def esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def n(v):
    """Short number formatting for coordinates."""
    s = f"{v:.2f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def fmt(v):
    return f"{int(v):,}"


def h2r(h):
    h = h.lstrip("#")
    if len(h) == 3:
        h = "".join(ch * 2 for ch in h)
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def r2h(c):
    return "#" + "".join(f"{max(0, min(255, round(x))):02X}" for x in c)


def mix(a, b, t):
    a, b = h2r(a), h2r(b)
    return r2h([a[i] + (b[i] - a[i]) * t for i in range(3)])


def lum(h):
    def ch(c):
        c /= 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = h2r(h)
    return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b)


def contrast(a, b):
    la, lb = sorted((lum(a), lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def on_light(hexc, bg=CREAM, need=2.6):
    """Darken very light brand colours so they read on cream."""
    c = "#" + hexc.lstrip("#")
    for _ in range(12):
        if contrast(c, bg) >= need:
            break
        c = mix(c, "#000000", 0.18)
    return c


def on_dark(hexc, bg=PANEL, need=3.0):
    c = "#" + hexc.lstrip("#")
    for _ in range(12):
        if contrast(c, bg) >= need:
            break
        c = mix(c, TEXT, 0.2)
    return c


# ---------------------------------------------------------------- fonts
FONT_FILES = {
    "d500": ("bricolage-grotesque", "bricolage-grotesque-latin-500-normal.woff", "BGa", 500),
    "d700": ("bricolage-grotesque", "bricolage-grotesque-latin-700-normal.woff", "BGb", 700),
    "d800": ("bricolage-grotesque", "bricolage-grotesque-latin-800-normal.woff", "BGc", 800),
    "mono": ("fragment-mono", "fragment-mono-latin-400-normal.woff", "FM", 400),
}


def http_get(url, headers=None, timeout=30):
    req = urllib.request.Request(url, headers={**UA, **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


class Font:
    def __init__(self, key):
        pkg, fname, self.family, self.weight = FONT_FILES[key]
        fdir = os.path.join(HERE, "fonts")
        self.path = os.path.join(fdir, fname)
        if not os.path.exists(self.path):          # fetch from the @fontsource npm package
            os.makedirs(fdir, exist_ok=True)
            data = http_get(f"https://cdn.jsdelivr.net/npm/@fontsource/{pkg}@5/files/{fname}")
            open(self.path, "wb").write(data)
        tt = TTFont(self.path)
        self.cmap = tt.getBestCmap()
        self.hmtx = tt["hmtx"].metrics
        self.upm = tt["head"].unitsPerEm
        self.cache = {}

    def width(self, s, size):
        return sum(self.hmtx[self.cmap.get(ord(c), ".notdef")][0] for c in s) * size / self.upm

    def subset_b64(self, chars):
        key = "".join(sorted(chars))
        if key not in self.cache:
            opts = ftsubset.Options()
            opts.flavor = "woff"
            opts.layout_features = []      # no kerning / ligatures: widths stay exactly hmtx
            opts.name_IDs = []
            opts.hinting = False
            opts.notdef_outline = True
            opts.desubroutinize = True
            tt = TTFont(self.path)
            sub = ftsubset.Subsetter(opts)
            sub.populate(text=key + " ")
            sub.subset(tt)
            buf = io.BytesIO()
            tt.flavor = "woff"
            tt.save(buf)
            self.cache[key] = base64.b64encode(buf.getvalue()).decode()
        return self.cache[key]


FONTS = {k: Font(k) for k in FONT_FILES}


def tw(s, f="d500", size=16):
    return FONTS[f].width(s, size)


# ---------------------------------------------------------------- card builder
class Card:
    def __init__(self, name, w, h, title, solid=None, radius=18, sample=False, frame=True):
        self.name, self.w, self.h, self.title = name, w, h, title
        self.solid, self.radius, self.sample, self.frame = solid, radius, sample, frame
        self.used = {k: set() for k in FONT_FILES}
        self.css, self.defs, self.body = [], [], []
        self.uid = 0

    def id(self, p="i"):
        self.uid += 1
        return f"{p}{self.uid}"

    # text ---------------------------------------------------------------
    def t(self, s, x, y, f="d500", size=16, fill=TEXT, anchor="start", cls="", attrs=""):
        miss = {ch for ch in str(s) if ord(ch) not in FONTS[f].cmap and ch != " "}
        if miss:
            print(f"  warning: {self.name}: font {f} has no glyph for {''.join(sorted(miss))!r}", file=sys.stderr)
        self.used[f].update(str(s))
        a = "" if anchor == "start" else f' text-anchor="{anchor}"'
        c = f"{f} {cls}".strip()
        return (f'<text x="{n(x)}" y="{n(y)}" class="{c}" font-size="{n(size)}" '
                f'fill="{fill}"{a}{attrs}>{esc(s)}</text>')

    # css ----------------------------------------------------------------
    def rule(self, css):
        """Always emitted (static styles)."""
        self.css.append(css)

    def anim(self, css):
        """Only emitted when animating (keyframes and animation rules)."""
        if not STATIC:
            self.css.append(css)

    def smil(self, s):
        return "" if STATIC else s

    def add(self, *parts):
        self.body.extend(parts)

    def motion(self, animated, still):
        """SMIL content cannot be stopped by CSS: ship a still twin for reduced motion."""
        if STATIC:
            return still
        return f'<g class="anim">{animated}</g><g class="still">{still}</g>'

    # icons --------------------------------------------------------------
    def icon(self, slug, x, y, size, fill, attrs=""):
        ic = ICONS.get(slug)
        if not ic or not ic.get("path"):
            letter = (slug[:1] or "?").upper()
            return self.t(letter, x + size / 2, y + size * 0.78, "d800", size * 0.9, fill, "middle")
        s = size / 24
        fr = ' fill-rule="evenodd"' if ic.get("evenodd") else ""
        return (f'<path d="{ic["path"]}" transform="translate({n(x)} {n(y)}) scale({s:.4f})" '
                f'fill="{fill}"{fr}{attrs}/>')

    def chip_sample(self, x=None, y=22, label="SAMPLE DATA"):
        w = tw(label, "mono", 11) + 20
        x = self.w - w - 20 if x is None else x
        return (f'<g><rect x="{n(x)}" y="{n(y)}" width="{n(w)}" height="22" rx="11" fill="none" '
                f'stroke="{BUTTER}" stroke-opacity=".7"/>'
                + self.t(label, x + w / 2, y + 15, "mono", 11, BUTTER, "middle") + "</g>")

    # output -------------------------------------------------------------
    def render(self):
        faces = []
        for k, used in self.used.items():
            if not used:
                continue
            f = FONTS[k]
            faces.append(f"@font-face{{font-family:{f.family};font-weight:{f.weight};"
                         f"src:url(data:font/woff;base64,{f.subset_b64(used)}) format('woff')}}")
            faces.append(f".{k}{{font-family:{f.family},ui-sans-serif,system-ui,sans-serif;"
                         f"font-weight:{f.weight}}}")
        base = ["text{font-kerning:none;font-variant-ligatures:none;white-space:pre}"]
        if not STATIC:
            base.append(".still{display:none}")
            base.append("@media (prefers-reduced-motion:reduce){*{animation:none!important}"
                        ".anim{display:none}.still{display:inline}}")
        css = "".join(faces + base + self.css)
        r = self.radius
        if self.solid:
            bg = f'<rect width="{self.w}" height="{self.h}" rx="{r}" fill="{self.solid}"/>'
        elif self.frame:
            bg = (f'<rect x=".5" y=".5" width="{self.w - 1}" height="{self.h - 1}" rx="{r}" '
                  f'fill="{BG}" stroke="{BORDER}"/>')
        else:
            bg = ""
        if self.sample:
            self.body.append(self.chip_sample())
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{self.w}" height="{self.h}" '
               f'viewBox="0 0 {self.w} {self.h}" fill="none" role="img" aria-labelledby="title">'
               f'<title id="title">{esc(self.title)}</title><style>{css}</style>'
               f'<defs>{"".join(self.defs)}</defs>{bg}{"".join(self.body)}</svg>')
        os.makedirs(OUT, exist_ok=True)
        path = os.path.join(OUT, self.name + ".svg")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(svg)
        print(f"  {self.name}.svg  {len(svg) // 1024} KB")
        return path


# ---------------------------------------------------------------- data
GQL_MAIN = """
query($login:String!){ user(login:$login){
  name login createdAt avatarUrl(size:320)
  followers(first:1){totalCount} following(first:1){totalCount}
  pullRequests(first:1){totalCount} issues(first:1){totalCount}
  repositoriesContributedTo(first:1, contributionTypes:[COMMIT,PULL_REQUEST,ISSUE,REPOSITORY]){totalCount}
  repositories(first:100, ownerAffiliations:OWNER, isFork:false, orderBy:{field:STARGAZERS,direction:DESC}){
    totalCount nodes{ name stargazerCount languages(first:12, orderBy:{field:SIZE,direction:DESC}){ edges{ size node{ name } } } } }
  contributionsCollection{ contributionYears }
}}"""

GQL_YEAR = """
query($login:String!,$from:DateTime!,$to:DateTime!){ user(login:$login){
  contributionsCollection(from:$from,to:$to){ totalCommitContributions restrictedContributionsCount
    contributionCalendar{ weeks{ contributionDays{ date contributionCount } } } } }}"""


def gql(query, variables):
    body = json.dumps({"query": query, "variables": variables}).encode()
    req = urllib.request.Request("https://api.github.com/graphql", data=body, headers={
        **UA, "Authorization": f"bearer {TOKEN}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=40) as r:
        out = json.loads(r.read())
    if out.get("errors"):
        raise RuntimeError(out["errors"][0].get("message"))
    return out["data"]


def fetch_github():
    u = gql(GQL_MAIN, {"login": USER})["user"]
    if not u:
        raise RuntimeError("user not found")
    days, commits = {}, 0
    for y in sorted(u["contributionsCollection"]["contributionYears"]):
        c = gql(GQL_YEAR, {"login": USER, "from": f"{y}-01-01T00:00:00Z",
                           "to": f"{y}-12-31T23:59:59Z"})["user"]["contributionsCollection"]
        commits += c["totalCommitContributions"]
        for w in c["contributionCalendar"]["weeks"]:
            for d in w["contributionDays"]:
                days[d["date"]] = d["contributionCount"]
    today = dt.date.today().isoformat()
    days = {k: v for k, v in days.items() if k <= today}
    langs = {}
    for r in u["repositories"]["nodes"]:
        for e in r["languages"]["edges"]:
            langs[e["node"]["name"]] = langs.get(e["node"]["name"], 0) + e["size"]
    return {
        "name": u["name"] or u["login"], "login": u["login"], "created": u["createdAt"][:10],
        "avatar_url": u["avatarUrl"],
        "followers": u["followers"]["totalCount"], "following": u["following"]["totalCount"],
        "repos": u["repositories"]["totalCount"],
        "stars": sum(r["stargazerCount"] for r in u["repositories"]["nodes"]),
        "commits": commits, "prs": u["pullRequests"]["totalCount"], "issues": u["issues"]["totalCount"],
        "contributed": u["repositoriesContributedTo"]["totalCount"],
        "languages": sorted(langs.items(), key=lambda kv: -kv[1]),
        "days": sorted(days.items()),
    }


def scrape_achievements():
    html = http_get(f"https://github.com/{USER}?tab=achievements").decode("utf-8", "replace")
    out, seen = [], set()
    for m in re.finditer(r'alt="Achievement: ([^"]+)"', html):
        name = m.group(1).strip()
        if name in seen:
            continue
        seen.add(name)
        tail = html[m.end():m.end() + 2500]
        nxt = tail.find('alt="Achievement:')
        tail = tail if nxt < 0 else tail[:nxt]
        t = re.search(r"achievement-tier-label[^>]*>\s*x(\d)", tail)
        out.append([name, int(t.group(1)) if t else 1])
    return out


def sample_data():
    rnd = random.Random(7)
    today = dt.date.today()
    days = []
    for i in range(730, -1, -1):
        d = today - dt.timedelta(days=i)
        base = 0 if rnd.random() < 0.28 else rnd.choice([1, 1, 2, 3, 4, 6, 8, 12])
        if d.weekday() >= 5:
            base = base // 2
        days.append((d.isoformat(), base))
    return {
        "name": CFG["name"], "login": USER, "created": (today - dt.timedelta(days=760)).isoformat(),
        "avatar_url": None, "followers": 48, "following": 30, "repos": 24, "stars": 136,
        "commits": 1240, "prs": 86, "issues": 41, "contributed": 18,
        "languages": [["JavaScript", 520000], ["TypeScript", 310000], ["Python", 160000],
                      ["CSS", 90000], ["HTML", 60000], ["C++", 30000]],
        "days": days,
    }


def load_data():
    sample = {"github": False, "achievements": False, "avatar": False}
    snap = os.environ.get("PROFILE_SNAPSHOT")
    D = None
    if os.environ.get("SAMPLE") == "1":
        D = sample_data()
        sample["github"] = True
    elif snap:
        D = json.load(open(snap, encoding="utf-8"))
        print(f"data: snapshot {snap}")
    elif TOKEN:
        try:
            D = fetch_github()
            print("data: GitHub GraphQL API")
        except Exception as e:                      # noqa: BLE001
            print(f"data: GraphQL failed ({e}); using sample data", file=sys.stderr)
    else:
        print("data: no GITHUB_TOKEN; using sample data", file=sys.stderr)
    if D is None:
        D = sample_data()
        sample["github"] = True
    if "achievements" not in D:
        try:
            D["achievements"] = [] if sample["github"] else scrape_achievements()
        except Exception as e:                      # noqa: BLE001
            print(f"achievements: scrape failed ({e})", file=sys.stderr)
            D["achievements"] = None
    if D.get("achievements") is None:
        D["achievements"] = [["Pull Shark", 2], ["Quickdraw", 1], ["YOLO", 1], ["Starstruck", 1]]
        sample["achievements"] = True
    raw = None
    local = os.environ.get("PROFILE_AVATAR")       # a file path, or "none" to skip the download
    if local:
        raw = open(local, "rb").read() if os.path.isfile(local) else None
    else:
        urls = [f"https://avatars.githubusercontent.com/{USER}?s=320"]
        if D.get("avatar_url"):
            sep = "&" if "?" in D["avatar_url"] else "?"
            urls.insert(0, D["avatar_url"] + f"{sep}s=320")
        for url in urls:
            try:
                raw = http_get(url, timeout=20)
                break
            except Exception as e:                  # noqa: BLE001
                print(f"avatar: download failed ({e})", file=sys.stderr)
    sample["avatar"] = raw is None
    D["avatar_raw"] = raw
    D["sample"] = sample
    return derive(D)


# ---------------------------------------------------------------- derived stats
def parse(d):
    return dt.date.fromisoformat(d)


def derive(D):
    days = [(parse(d), c) for d, c in D["days"]]
    days.sort()
    counts = {d: c for d, c in days}
    today = days[-1][0] if days else dt.date.today()
    D["today"] = today
    # last year grid: 53 columns ending with the current week (Sunday first)
    end = today
    start = end - dt.timedelta(days=(end.weekday() + 1) % 7) - dt.timedelta(weeks=52)
    grid = []
    d = start
    while d <= end:
        grid.append((d, counts.get(d, 0)))
        d += dt.timedelta(days=1)
    D["grid"], D["grid_start"] = grid, start
    D["year_total"] = sum(counts.get(today - dt.timedelta(days=i), 0) for i in range(365))
    D["weeks52"] = [sum(counts.get(today - dt.timedelta(days=7 * w + i), 0) for i in range(7))
                    for w in range(51, -1, -1)]
    D["last60"] = [(today - dt.timedelta(days=i), counts.get(today - dt.timedelta(days=i), 0))
                   for i in range(59, -1, -1)]
    D["total"] = sum(counts.values())
    first = next((d for d, c in days if c > 0), today)
    D["first_day"] = min(parse(D["created"]), first) if D.get("created") else first
    # streaks
    cur, d = 0, today
    if counts.get(d, 0) == 0:
        d -= dt.timedelta(days=1)
    cur_end = d
    while counts.get(d, 0) > 0:
        cur += 1
        d -= dt.timedelta(days=1)
    D["cur"] = (cur, d + dt.timedelta(days=1), cur_end) if cur else (0, None, None)
    best, run, run_start = (0, None, None), 0, None
    prev = None
    for d, c in days:
        if c > 0:
            if prev is not None and (d - prev).days == 1 and run:
                run += 1
            else:
                run, run_start = 1, d
            prev = d
            if run > best[0]:
                best = (run, run_start, d)
        else:
            run = 0
            prev = d
    D["best"] = best
    # rank (github-readme-stats style percentile)
    def exp_cdf(x):
        return 1 - 2 ** -x

    def log_cdf(x):
        return x / (1 + x)
    W = {"c": 2, "p": 3, "i": 1, "s": 4, "f": 1}
    score = (W["c"] * exp_cdf(D["commits"] / 250) + W["p"] * exp_cdf(D["prs"] / 50)
             + W["i"] * exp_cdf(D["issues"] / 25) + W["s"] * log_cdf(D["stars"] / 50)
             + W["f"] * log_cdf(D["followers"] / 10))
    pct = (1 - score / sum(W.values())) * 100
    level = "B"
    for th, lv in ((1, "S"), (12.5, "A+"), (25, "A"), (37.5, "A-"), (50, "B+")):
        if pct <= th:
            level = lv
            break
    D["rank"], D["rank_pct"] = level, pct
    D["years"] = max(0.0, (today - parse(D["created"])).days / 365.25) if D.get("created") else 0
    D["avatar"] = avatar_assets(D.get("avatar_raw"), D["name"])
    return D


def avatar_assets(raw, name):
    img = None
    if raw:
        try:
            img = Image.open(io.BytesIO(raw)).convert("RGB")
        except Exception:                           # noqa: BLE001
            img = None
    if img is None:                                 # monogram fallback
        S = 320
        img = Image.new("RGB", (S, S), BG)
        px = img.load()
        for y in range(S):
            for x in range(S):
                t = (x + y) / (2 * S)
                c = h2r(mix(TANG, BLUSH, t))
                px[x, y] = c
        dr = ImageDraw.Draw(img)
        initials = "".join(p[0] for p in name.split()[:2]).upper() or "?"
        try:
            font = ImageFont.truetype(FONTS["d800"].path, 150)
        except Exception:                           # noqa: BLE001
            font = ImageFont.load_default()
        dr.text((S / 2, S / 2 + 6), initials, fill=h2r(INK), font=font, anchor="mm")
    w, h = img.size
    s = min(w, h)
    img = img.crop(((w - s) // 2, (h - s) // 2, (w - s) // 2 + s, (h - s) // 2 + s))
    photo = img.resize((240, 240), Image.LANCZOS)
    buf = io.BytesIO()
    photo.save(buf, "JPEG", quality=84, optimize=True)
    tiles = img.resize((24, 24), Image.BOX)
    return {"b64": base64.b64encode(buf.getvalue()).decode(),
            "tiles": [[r2h(tiles.getpixel((x, y))) for x in range(24)] for y in range(24)]}


def heat_level(v, mx):
    if v <= 0 or mx <= 0:
        return 0
    return max(1, min(5, math.ceil(5 * v / mx)))


def date_s(d):
    return f"{d.strftime('%b')} {d.day}, {d.year}" if d else ""


def short_date(d):
    return f"{d.strftime('%b')} {d.day}"


# ---------------------------------------------------------------- small drawn icons
def ic_pin(x, y, c):
    return (f'<path d="M{n(x + 8)} {n(y + 17)}c-4-5-7-8.4-7-11.4a7 7 0 0 1 14 0c0 3-3 6.4-7 11.4z" '
            f'stroke="{c}" stroke-width="1.8" fill="none"/><circle cx="{n(x + 8)}" cy="{n(y + 5.8)}" '
            f'r="2.4" fill="{c}"/>')


def ic_cap(x, y, c):
    return (f'<path d="M{n(x)} {n(y + 6)}l9-4.5 9 4.5-9 4.5z" fill="{c}"/>'
            f'<path d="M{n(x + 4)} {n(y + 8.4)}v4.6c2.6 2.4 7.4 2.4 10 0v-4.6" stroke="{c}" '
            f'stroke-width="1.8" fill="none"/><path d="M{n(x + 17)} {n(y + 6.4)}v5" stroke="{c}" '
            f'stroke-width="1.6"/>')


def ic_book(x, y, c):
    return (f'<path d="M{n(x + 1)} {n(y + 2)}h6a2.5 2.5 0 0 1 2.5 2.5v12.5a2 2 0 0 0-2-2h-6.5z'
            f'M{n(x + 18)} {n(y + 2)}h-6a2.5 2.5 0 0 0-2.5 2.5v12.5a2 2 0 0 1 2-2h6.5z" '
            f'stroke="{c}" stroke-width="1.7" fill="none" stroke-linejoin="round"/>')


def ic_repo(x, y, c, s=1.0):
    return (f'<g transform="translate({n(x)} {n(y)}) scale({s})"><path d="M3 2.5A1.5 1.5 0 0 1 4.5 1H15v13H4.5'
            f'A1.5 1.5 0 0 0 3 15.5zM3 15.5A1.5 1.5 0 0 0 4.5 17H15M6 17v3l1.5-1 1.5 1v-3" stroke="{c}" '
            f'stroke-width="1.8" fill="none" stroke-linejoin="round" stroke-linecap="round"/></g>')


def rrect(x, y, w, h, tl=0, tr=0, br=0, bl=0):
    return (f"M{n(x + tl)} {n(y)}H{n(x + w - tr)}A{tr} {tr} 0 0 1 {n(x + w)} {n(y + tr)}"
            f"V{n(y + h - br)}A{br} {br} 0 0 1 {n(x + w - br)} {n(y + h)}H{n(x + bl)}"
            f"A{bl} {bl} 0 0 1 {n(x)} {n(y + h - bl)}V{n(y + tl)}A{tl} {tl} 0 0 1 {n(x + tl)} {n(y)}Z")


def card_title(c, title, sub=None, x=40, y=54):
    out = c.t(title, x, y, "d800", 26, TEXT)
    if sub:
        out += c.t(sub, x + tw(title, "d800", 26) + 14, y - 1, "mono", 13, MUTED)
    return out


# ================================================================ 1. header
def card_header(D):
    W, H = 1280, 440
    c = Card("01-header", W, H, f"{D['name']} - GitHub profile", sample=D["sample"]["github"])
    cx, cy, R = 230, 220, 104
    av = D["avatar"]
    rnd = random.Random(42)
    c.defs.append(f'<clipPath id="avc"><circle cx="{cx}" cy="{cy}" r="{R}"/></clipPath>')
    c.defs.append(f'<linearGradient id="ring" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="{TANG}"/>'
                  f'<stop offset=".5" stop-color="{BUTTER}"/><stop offset="1" stop-color="{SAGE}"/></linearGradient>')
    c.defs.append('<linearGradient id="scan" x1="0" x2="1"><stop offset="0" stop-color="#fff" stop-opacity="0"/>'
                  '<stop offset=".5" stop-color="#fff" stop-opacity=".5"/><stop offset="1" stop-color="#fff" '
                  'stop-opacity="0"/></linearGradient>')
    c.anim("@keyframes spin{to{transform:rotate(360deg)}}")
    # orbit track + halo of weekly contribution bars
    c.add(f'<circle cx="{cx}" cy="{cy}" r="180" stroke="{BORDER}" stroke-width="1.5" stroke-dasharray="3 7"/>')
    wk = D["weeks52"]
    mx = max(wk) or 1
    bars = []
    for i, v in enumerate(wk):
        a = math.radians(-90 + i * 360 / 52)
        r0, L = 124, 4 + 24 * math.sqrt(v / mx)
        col = HEAT[heat_level(v, mx)] if v else "#2A2D33"
        bars.append(f'<line x1="{n(cx + r0 * math.cos(a))}" y1="{n(cy + r0 * math.sin(a))}" '
                    f'x2="{n(cx + (r0 + L) * math.cos(a))}" y2="{n(cy + (r0 + L) * math.sin(a))}" '
                    f'stroke="{col}" stroke-width="4" stroke-linecap="round" class="hb" '
                    f'style="animation-delay:{i * 0.08:.2f}s"/>')
    c.add("<g>" + "".join(bars) + "</g>")
    c.anim(".hb{animation:hb 4.2s ease-in-out infinite both}@keyframes hb{0%,100%{opacity:.45}50%{opacity:1}}")
    # spinning gradient ring
    c.add(f'<g class="ring"><circle cx="{cx}" cy="{cy}" r="114" stroke="url(#ring)" stroke-width="5" '
          f'stroke-dasharray="250 30 80 30"/></g>')
    c.anim(f".ring{{transform-origin:{cx}px {cy}px;animation:spin 9s linear infinite}}")
    c.add(f'<circle cx="{cx}" cy="{cy}" r="{R + 2}" fill="{PANEL}"/>')
    # photo (final frame) + mosaic tiles that assemble it
    c.add(f'<image href="data:image/jpeg;base64,{av["b64"]}" x="{cx - R}" y="{cy - R}" width="{2 * R}" '
          f'height="{2 * R}" clip-path="url(#avc)" preserveAspectRatio="xMidYMid slice" class="ph"/>')
    if not STATIC:
        s = 2 * R / 24
        tiles = []
        for ty in range(24):
            for tx in range(24):
                x, y = cx - R + tx * s, cy - R + ty * s
                mxc, myc = x + s / 2, y + s / 2
                dist = math.hypot(mxc - cx, myc - cy)
                if dist > R - 2:
                    continue
                ang = math.atan2(myc - cy, mxc - cx) + rnd.uniform(-0.6, 0.6)
                mag = rnd.uniform(70, 165)
                dx, dy = math.cos(ang) * mag, math.sin(ang) * mag
                if x + dx > 440:
                    dx = 440 - x
                delay = dist / R * 0.9 + rnd.uniform(0, 0.35)
                tiles.append(f'<rect x="{n(x)}" y="{n(y)}" width="{n(s + .4)}" height="{n(s + .4)}" '
                             f'fill="{av["tiles"][ty][tx]}" class="tl" style="--dx:{dx:.0f}px;--dy:{dy:.0f}px;'
                             f'--r:{rnd.uniform(-200, 200):.0f}deg;animation-delay:{delay:.2f}s"/>')
        c.add("<g>" + "".join(tiles) + "</g>")
        print(f"  header mosaic: {len(tiles)} tiles")
        c.rule(".tl{opacity:0;transform-box:fill-box;transform-origin:center}")
        c.anim(".tl{animation:tl 14s cubic-bezier(.2,.7,.2,1) infinite both}"
               "@keyframes tl{0%{transform:translate(var(--dx),var(--dy)) rotate(var(--r));opacity:0}"
               "16%,26%{transform:translate(0px,0px) rotate(0deg);opacity:1}"
               "34%,78%{transform:translate(0px,0px) rotate(0deg);opacity:0}"
               "84%,88%{transform:translate(0px,0px) rotate(0deg);opacity:1}"
               "98%,100%{transform:translate(var(--dx),var(--dy)) rotate(var(--r));opacity:0}}"
               ".ph{animation:ph 14s linear infinite both}"
               "@keyframes ph{0%,26%{opacity:0}34%,78%{opacity:1}86%,100%{opacity:0}}"
               ".scan{animation:scan 14s ease-in-out infinite both}"
               f"@keyframes scan{{0%,42%{{transform:translateX(0px);opacity:0}}44%{{opacity:1}}"
               f"58%{{transform:translateX({2 * R + 70}px);opacity:1}}60%,100%{{transform:translateX({2 * R + 70}px);opacity:0}}}}")
        c.add(f'<g clip-path="url(#avc)"><rect x="{cx - R - 70}" y="{cy - R}" width="70" height="{2 * R}" '
              f'fill="url(#scan)" class="scan" opacity="0"/></g>')
    # orbiting tech logos (counter-rotated so they stay upright)
    orb = []
    for i, slug in enumerate(CFG["orbit"][:8]):
        a = math.radians(-90 + i * 45)
        x, y = cx + 180 * math.cos(a), cy + 180 * math.sin(a)
        col = on_dark(ICONS.get(slug, {}).get("hex", "F3EEE6"))
        orb.append(f'<g transform="translate({n(x)} {n(y)})"><g class="cnt"><circle r="18" fill="{PANEL}" '
                   f'stroke="{BORDER}" stroke-width="1.5"/>{c.icon(slug, -10, -10, 20, col)}</g></g>')
    c.add('<g class="orb">' + "".join(orb) + "</g>")
    c.anim(f".orb{{transform-origin:{cx}px {cy}px;animation:spin 48s linear infinite}}"
           ".cnt{transform-box:fill-box;transform-origin:center;animation:spin 48s linear infinite reverse}")
    # status bubble
    st = CFG.get("status", "")
    if st:
        sw = tw(st, "mono", 13) + 44
        bx, by = 286, 290
        c.add(f'<g><rect x="{bx}" y="{by}" width="{n(sw)}" height="30" rx="15" fill="{PANEL}" stroke="{BORDER}"/>'
              f'<circle cx="{bx + 17}" cy="{by + 15}" r="5" fill="{SAGE}" class="pulse"/>'
              + c.t(st, bx + 30, by + 20, "mono", 13, TEXT) + "</g>")
        c.anim(".pulse{transform-box:fill-box;transform-origin:center;animation:pulse 2s ease-in-out infinite}"
               "@keyframes pulse{50%{transform:scale(.6);opacity:.5}}")
    # ---- right column
    x0, maxw = 470, W - 470 - 48
    p1, p2 = "~/github", " $ "
    c.add(c.t(p1, x0, 86, "mono", 18, SAGE) + c.t(p2, x0 + tw(p1, "mono", 18), 86, "mono", 18, MUTED)
          + c.t("whoami", x0 + tw(p1 + p2, "mono", 18), 86, "mono", 18, TEXT))
    name = D["name"] or CFG["name"]
    size = 70
    if tw(name, "d800", size) > maxw:
        size = math.floor(size * maxw / tw(name, "d800", size))
    c.add(c.t(name, x0 - 3, 162, "d800", size, TEXT))
    # typewriter cycling roles
    c.add(c.t(">", x0, 212, "mono", 24, TANG))
    rx = x0 + tw("> ", "mono", 24)
    chw = tw("M", "mono", 24)
    roles = CFG["roles"][:4]
    span = 100 / len(roles)
    groups = []
    for i, role in enumerate(roles):
        Wr = tw(role, "mono", 24)
        k = len(role)
        s0 = i * span
        groups.append(f'<g class="rw{i}" opacity="{1 if i == 0 else 0}">'
                      + c.t(role, rx, 212, "mono", 24, TEXT)
                      + f'<rect x="{n(rx - 1)}" y="188" width="{n(Wr + 40)}" height="34" fill="{BG}" class="cv{i}" '
                        f'style="transform:translateX({n(Wr + 1)}px)"/>'
                      + f'<g class="blink"><rect x="{n(rx + 1)}" y="191" width="{n(chw - 2)}" height="27" rx="2" '
                        f'fill="{TANG}" class="cv{i}" style="transform:translateX({n(Wr + 1)}px)"/></g></g>')
        on0 = "1" if i == 0 else "0"
        tail = "1" if i == len(roles) - 1 else "0"
        c.anim(f".rw{i}{{animation:rw{i} 18s step-end infinite}}"
               f"@keyframes rw{i}{{0%{{opacity:{on0}}}{n(s0)}%{{opacity:1}}{n(s0 + span)}%{{opacity:0}}"
               f"100%{{opacity:{tail}}}}}"
               f".cv{i}{{animation:cv{i} 18s infinite}}"
               f"@keyframes cv{i}{{0%,{n(s0)}%{{transform:translateX(0px);animation-timing-function:steps({k},end)}}"
               f"{n(s0 + span * .4)}%{{transform:translateX({n(Wr + 1)}px)}}"
               f"{n(s0 + span * .78)}%{{transform:translateX({n(Wr + 1)}px);animation-timing-function:steps({k},end)}}"
               f"{n(s0 + span * .94)}%,100%{{transform:translateX(0px)}}}}")
    c.add("".join(groups))
    c.anim(".blink{animation:blink 1.05s step-end infinite}@keyframes blink{50%{opacity:0}}")
    # info lines
    info = [(ic_pin, SAGE, "", CFG.get("location", "")),
            (ic_cap, BUTTER, "", " · ".join(x for x in [CFG.get("college"), CFG.get("college_years")] if x)),
            (ic_book, BLUSH, "Learning ", CFG.get("learning", ""))]
    y = 258
    for fn, col, lead, txt in info:
        if not txt:
            continue
        c.add(fn(x0, y - 15, col))
        tx = x0 + 30
        if lead:
            c.add(c.t(lead, tx, y, "d500", 18, MUTED))
            tx += tw(lead, "d500", 18)
        c.add(c.t(txt, tx, y, "d500", 18, TEXT))
        y += 32
    # stats
    stats = [(D["followers"], "FOLLOWERS"), (D["stars"], "STARS"), (D["repos"], "REPOS"),
             (D["year_total"], "CONTRIBUTIONS / YR")]
    for i, (v, lab) in enumerate(stats):
        sx = x0 + i * 190
        if i:
            c.add(f'<line x1="{sx - 22}" y1="356" x2="{sx - 22}" y2="404" stroke="{BORDER}"/>')
        c.add(f'<g class="st" style="animation-delay:{.3 + i * .15:.2f}s">'
              + c.t(fmt(v), sx, 384, "d800", 32, [TANG, BUTTER, SAGE, BLUSH][i])
              + c.t(lab, sx, 406, "mono", 12, MUTED) + "</g>")
    c.anim(".st{animation:st .8s cubic-bezier(.2,.8,.2,1) both}"
           "@keyframes st{from{opacity:0;transform:translateY(10px)}}")
    return c.render()


# ================================================================ 2. about (chat)
def card_about(D):
    pairs = CFG["chat"][:4]
    msgs = [(q, False) for q, _ in pairs]
    msgs = []
    for q, a in pairs:
        msgs += [(q, False), (a, True)]
    W, H = 1280, 112 + len(msgs) * 56 + 82
    c = Card("02-about", W, H, "About me, as a chat")
    av = D["avatar"]
    c.defs.append('<clipPath id="mav"><circle cx="60" cy="46" r="24"/></clipPath>')
    c.add(f'<circle cx="60" cy="46" r="25" fill="{PANEL}"/>'
          f'<image href="data:image/jpeg;base64,{av["b64"]}" x="36" y="22" width="48" height="48" '
          f'clip-path="url(#mav)" preserveAspectRatio="xMidYMid slice"/>'
          f'<circle cx="78" cy="65" r="7" fill="{SAGE}" stroke="{BG}" stroke-width="3"/>')
    first = (D["name"] or CFG["name"]).split()[0]
    c.add(c.t(D["name"] or CFG["name"], 100, 42, "d700", 21, TEXT))
    c.add(c.t("online · usually replies in a commit", 100, 66, "mono", 13, SAGE))
    for i in range(3):
        c.add(f'<circle cx="{1222 + i * 9}" cy="46" r="2.6" fill="{MUTED}"/>')
    c.add(f'<line x1="0" y1="92" x2="{W}" y2="92" stroke="{BORDER}"/>')
    total, step0, step = 22.0, 0.5, 2.35
    c.anim(".dt{animation:dt .9s ease-in-out infinite}"
           "@keyframes dt{0%,60%,100%{transform:translateY(0px);opacity:.45}30%{transform:translateY(-5px);opacity:1}}")
    for i, (txt, mine) in enumerate(msgs):
        y = 112 + i * 56
        bw = tw(txt, "d500", 17) + 40
        bx = W - 40 - bw if mine else 40
        fill, ink = (TANG, INK) if mine else ("#24272C", TEXT)
        shape = rrect(bx, y, bw, 42, 18, 18, 4, 18) if mine else rrect(bx, y, bw, 42, 18, 18, 18, 4)
        t0 = step0 + i * step
        a, b = t0 / total * 100, (t0 + .95) / total * 100
        origin = "right bottom" if mine else "left bottom"
        c.add(f'<g class="b{i}"><path d="{shape}" fill="{fill}"/>'
              + c.t(txt, bx + 20, y + 27, "d500", 17, ink) + "</g>")
        c.rule(f".b{i}{{transform-box:fill-box;transform-origin:{origin}}}")
        c.anim(f".b{i}{{animation:b{i} {total}s cubic-bezier(.2,.9,.3,1.2) infinite both}}"
               f"@keyframes b{i}{{0%,{n(b)}%{{opacity:0;transform:translateY(8px) scale(.9)}}"
               f"{n(b + 2.2)}%,93.5%{{opacity:1;transform:translateY(0px) scale(1)}}"
               f"97%,100%{{opacity:0;transform:translateY(0px) scale(1)}}}}")
        if not STATIC:
            tx = W - 40 - 66 if mine else 40
            dots = "".join(f'<circle cx="{tx + 19 + k * 14}" cy="{y + 21}" r="4" fill="{INK if mine else MUTED}" '
                           f'class="dt" style="animation-delay:{k * .15:.2f}s"/>' for k in range(3))
            c.add(f'<g class="ty{i}" opacity="0"><path d="{rrect(tx, y, 66, 42, 18, 18, 18, 18)}" '
                  f'fill="{mix(TANG, BG, .35) if mine else "#24272C"}"/>{dots}</g>')
            c.anim(f".ty{i}{{animation:ty{i} {total}s linear infinite both}}"
                   f"@keyframes ty{i}{{0%,{n(a)}%{{opacity:0}}{n(a + .6)}%,{n(b - .3)}%{{opacity:1}}"
                   f"{n(b + .3)}%,100%{{opacity:0}}}}")
    # input bar
    yb = H - 66
    c.add(f'<rect x="24" y="{yb}" width="{W - 48 - 56}" height="44" rx="22" fill="{PANEL}" stroke="{BORDER}"/>'
          + c.t(f"Message {first}", 48, yb + 28, "mono", 14, MUTED)
          + f'<circle cx="{W - 46}" cy="{yb + 22}" r="22" fill="{TANG}"/>'
          f'<path d="M{W - 54} {yb + 22}h15m-6-7 7 7-7 7" stroke="{INK}" stroke-width="2.4" '
          f'stroke-linecap="round" stroke-linejoin="round" fill="none"/>')
    return c.render()


# ================================================================ 3. tech stack
def ball_defs(c, slugs):
    c.defs.append('<radialGradient id="ballg" cx=".36" cy=".3" r=".78"><stop offset="0" stop-color="#FFFFFF"/>'
                  f'<stop offset=".42" stop-color="{CREAM}"/><stop offset="1" stop-color="#B7AD9E"/></radialGradient>'
                  '<radialGradient id="rimg" cx=".5" cy=".5" r=".5"><stop offset=".72" stop-color="#5A4E40" '
                  'stop-opacity="0"/><stop offset="1" stop-color="#5A4E40" stop-opacity=".5"/></radialGradient>'
                  '<radialGradient id="shad" cx=".5" cy=".5" r=".5"><stop offset="0" stop-color="#000" '
                  'stop-opacity=".55"/><stop offset="1" stop-color="#000" stop-opacity="0"/></radialGradient>')
    for slug in slugs:
        hexc = ICONS.get(slug, {}).get("hex", "333333")
        c.defs.append(f'<g id="b-{slug}"><ellipse cx="0" cy="34" rx="22" ry="5.5" fill="url(#shad)"/>'
                      f'<circle r="27" fill="url(#ballg)"/><circle r="27" fill="url(#rimg)"/>'
                      f'{c.icon(slug, -13, -13, 26, on_light(hexc))}'
                      f'<ellipse cx="-11" cy="-15" rx="8" ry="4.5" fill="#fff" opacity=".8" '
                      f'transform="rotate(-35 -11 -15)"/></g>')


def card_stack(D):
    W, H = 1280, 440
    rings = CFG["stack"][:3]
    count = sum(len(r["items"]) for r in rings)
    c = Card("03-stack", W, H, "Tech stack")
    c.add(card_title(c, "Tech Stack", f"{count} tools · 3 orbits"))
    all_slugs = [s for r in rings for s in r["items"]]
    ball_defs(c, dict.fromkeys(all_slugs))
    centers = [(228, 268), (640, 268), (1052, 268)]
    rx, ry, dur, N = 162, 58, 32, 36
    for ri, ring in enumerate(rings):
        cx, cy = centers[ri]
        tilt = -9 if ri % 2 == 0 else 9
        direction = 1 if ri % 2 == 0 else -1
        ca, sa = math.cos(math.radians(tilt)), math.sin(math.radians(tilt))

        def pos(th):
            x, y = rx * math.cos(th), ry * math.sin(th)
            return cx + x * ca - y * sa, cy + x * sa + y * ca, math.sin(th)
        cb, cf = c.id("cb"), c.id("cf")
        c.defs.append(f'<clipPath id="{cb}"><rect x="{cx - 320}" y="{cy - 320}" width="640" height="320" '
                      f'transform="rotate({tilt} {cx} {cy})"/></clipPath>'
                      f'<clipPath id="{cf}"><rect x="{cx - 320}" y="{cy}" width="640" height="320" '
                      f'transform="rotate({tilt} {cx} {cy})"/></clipPath>')
        col = ring.get("color", TANG)
        label = f'{ring["title"]} · {len(ring["items"])}'
        c.add(c.t(label, cx, 164, "mono", 13, col, "middle"))
        ell = (f'<ellipse cx="{cx}" cy="{cy}" rx="{rx}" ry="{ry}" transform="rotate({tilt} {cx} {cy})" '
               f'stroke="{col}" stroke-opacity="{{op}}" stroke-width="1.5" stroke-dasharray="{{da}}"/>')
        items = ring["items"]
        k = len(items)

        def anim_use(slug, i, clip):
            vals_t, vals_s, vals_o = [], [], []
            for j in range(N + 1):
                th = direction * 2 * math.pi * j / N
                x, y, dep = pos(th)
                sc = 0.58 + 0.42 * (dep + 1) / 2
                vals_t.append(f"{x:.1f} {y:.1f}")
                vals_s.append(f"{sc:.3f}")
                vals_o.append(f"{0.5 + 0.5 * (dep + 1) / 2:.2f}")
            begin = f"-{dur * i / k:.3f}s"
            return (f'<use href="#b-{slug}">'
                    f'<animateTransform attributeName="transform" type="translate" values="{";".join(vals_t)}" '
                    f'dur="{dur}s" begin="{begin}" repeatCount="indefinite"/>'
                    f'<animateTransform attributeName="transform" type="scale" additive="sum" '
                    f'values="{";".join(vals_s)}" dur="{dur}s" begin="{begin}" repeatCount="indefinite"/>'
                    f'<animate attributeName="opacity" values="{";".join(vals_o)}" dur="{dur}s" begin="{begin}" '
                    f'repeatCount="indefinite"/></use>')
        animated = ""
        if not STATIC:
            back = "".join(anim_use(s, i, cb) for i, s in enumerate(items))
            front = "".join(anim_use(s, i, cf) for i, s in enumerate(items))
            animated = (f'<g clip-path="url(#{cb})">{ell.format(op=".35", da="2 6")}{back}</g>'
                        f'<g clip-path="url(#{cf})">{ell.format(op=".7", da="none")}</g>'
                        f'<g clip-path="url(#{cf})">{front}</g>')
        placed = []
        for i, s in enumerate(items):
            th = direction * 2 * math.pi * i / k   # where each item sits at t=0 (negative begin)
            x, y, dep = pos(th)
            placed.append((dep, s, x, y))
        placed.sort()
        still = ell.format(op=".5", da="2 6") + "".join(
            f'<use href="#b-{s}" transform="translate({x:.1f} {y:.1f}) scale({0.58 + 0.42 * (dep + 1) / 2:.3f})" '
            f'opacity="{0.5 + 0.5 * (dep + 1) / 2:.2f}"/>' for dep, s, x, y in placed)
        c.add(c.motion(animated, still))
    return c.render()


# ================================================================ 4a. stats (isometric bars + rank coin)
def card_stats(D):
    W, H = 630, 340
    c = Card("04-stats", W, H, "GitHub stats", sample=D["sample"]["github"])
    c.add(c.t("GitHub Stats", 32, 50, "d800", 24, TEXT))
    metrics = [("Commits", D["commits"]), ("PRs", D["prs"]), ("Issues", D["issues"]),
               ("Stars", D["stars"]), ("Contrib.", D["contributed"])]
    floor, x0, pitch, bw, dx, dy, hmax = 262, 46, 64, 34, 14, -9, 150
    scale = math.log1p(max(10, max(v for _, v in metrics)))
    c.add(f'<path d="M24 {floor + 6}H{x0 + 5 * pitch - 6}l{dx * 1.6} {dy * 1.6}H{24 + dx * 1.6}z" '
          f'fill="{PANEL}" stroke="{BORDER}"/>')
    cols = [TANG, BUTTER, SAGE, BLUSH, "#E8D9C0"]
    for i, (lab, v) in enumerate(metrics):
        x = x0 + i * pitch
        h = 12 + (hmax - 12) * math.log1p(v) / scale
        col = cols[i]
        gid = c.id("bg")
        c.defs.append(f'<linearGradient id="{gid}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{col}"/>'
                      f'<stop offset="1" stop-color="{mix(col, BG, .45)}"/></linearGradient>')
        top = floor - h
        c.add(f'<g class="bar" style="animation-delay:{.15 + i * .12:.2f}s">'
              f'<path d="M{x + bw} {n(top)}l{dx} {dy}V{floor + dy}l{-dx} {-dy}z" fill="{mix(col, "#000", .42)}"/>'
              f'<path d="M{x} {n(top)}l{dx} {dy}h{bw}l{-dx} {-dy}z" fill="{mix(col, "#fff", .3)}"/>'
              f'<rect x="{x}" y="{n(top)}" width="{bw}" height="{n(h)}" fill="url(#{gid})"/></g>')
        c.add(f'<g class="val" style="animation-delay:{.9 + i * .12:.2f}s">'
              + c.t(fmt(v), x + bw / 2 + dx / 2, top + dy - 9, "d700", 16, TEXT, "middle") + "</g>")
        c.add(c.t(lab, x + bw / 2 + 4, floor + 32, "mono", 12, MUTED, "middle"))
    c.rule(".bar{transform-box:fill-box;transform-origin:50% 100%}")
    c.anim(".bar{animation:grow 1s cubic-bezier(.2,.8,.2,1) both}@keyframes grow{from{transform:scaleY(0)}}"
           ".val{animation:pop .5s cubic-bezier(.3,1.6,.5,1) both}"
           "@keyframes pop{from{opacity:0;transform:translateY(8px)}}")
    # rank coin
    cx, cy, r = 506, 158, 64
    c.defs.append('<radialGradient id="gold" cx=".35" cy=".3" r=".8"><stop offset="0" stop-color="#FFF4C2"/>'
                  '<stop offset=".35" stop-color="#F7D774"/><stop offset=".8" stop-color="#C9971E"/>'
                  '<stop offset="1" stop-color="#8A6414"/></radialGradient>'
                  f'<clipPath id="coinc"><circle cx="{cx}" cy="{cy}" r="{r}"/></clipPath>'
                  '<linearGradient id="cshine" x1="0" x2="1"><stop offset="0" stop-color="#fff" stop-opacity="0"/>'
                  '<stop offset=".5" stop-color="#fff" stop-opacity=".7"/><stop offset="1" stop-color="#fff" '
                  'stop-opacity="0"/></linearGradient>')
    rank = D["rank"]
    rs = 54 if len(rank) == 1 else 46
    c.add(f'<ellipse cx="{cx}" cy="{cy + r + 22}" rx="46" ry="7" fill="#000" opacity=".45"/>')
    c.add(f'<g class="coin"><circle cx="{cx}" cy="{cy + 7}" r="{r}" fill="#6B4E10"/>'
          f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="url(#gold)"/>'
          f'<circle cx="{cx}" cy="{cy}" r="{r - 7}" stroke="#FFF4C2" stroke-opacity=".55" stroke-dasharray="1 5" '
          f'stroke-linecap="round" stroke-width="2"/>'
          f'<circle cx="{cx}" cy="{cy}" r="{r - 13}" stroke="#8A6414" stroke-opacity=".7" stroke-width="2"/>'
          + c.t(rank, cx + 1, cy + rs * .35 + 1.5, "d800", rs, "#FFF4C2", "middle", attrs=' opacity=".7"')
          + c.t(rank, cx, cy + rs * .35, "d800", rs, "#6B4E10", "middle")
          + f'<g clip-path="url(#coinc)"><rect x="{cx - r - 40}" y="{cy - r}" width="40" height="{2 * r}" '
            f'fill="url(#cshine)" class="cs" opacity="0" transform="rotate(18 {cx} {cy})"/></g></g>')
    c.anim(f".coin{{transform-origin:{cx}px {cy}px;animation:flip 6s ease-in-out infinite}}"
           "@keyframes flip{0%,82%{transform:scaleX(1)}88%{transform:scaleX(.03)}94%,100%{transform:scaleX(1)}}"
           ".cs{animation:cs 6s ease-in-out infinite}"
           f"@keyframes cs{{0%,90%{{opacity:0;transform:translateX(0px)}}93%{{opacity:1}}"
           f"100%{{opacity:0;transform:translateX({2 * r + 80}px)}}}}")
    c.add(c.t("RANK", cx, 268, "mono", 12, MUTED, "middle"))
    c.add(c.t(f"top {max(1, round(D['rank_pct']))}%", cx, 292, "d700", 17, TEXT, "middle"))
    return c.render()


# ================================================================ 4b. languages (3D donut)
def card_languages(D):
    W, H = 630, 340
    c = Card("04-languages", W, H, "Most used languages", sample=D["sample"]["github"])
    c.add(c.t("Most Used Languages", 32, 50, "d800", 24, TEXT))
    langs = [list(x) for x in D["languages"] if x[1] > 0]
    if len(langs) > 6:
        langs = langs[:5] + [["Other", sum(v for _, v in langs[5:])]]
    total = sum(v for _, v in langs) or 1
    cx, cy, rx, ry, k, depth = 178, 186, 126, 70, .56, 24

    def P(t, s=1.0, z=0.0):
        return cx + s * rx * math.cos(t), cy + s * ry * math.sin(t) + z

    def arc(t0, t1, s, z, move=True):
        x0, y0 = P(t0, s, z)
        x1, y1 = P(t1, s, z)
        large = 1 if abs(t1 - t0) > math.pi else 0
        sweep = 1 if t1 > t0 else 0
        head = f"M{n(x0)} {n(y0)}" if move else f"L{n(x0)} {n(y0)}"
        return f"{head}A{n(s * rx)} {n(s * ry)} 0 {large} {sweep} {n(x1)} {n(y1)}"

    def clip_iv(t0, t1, ranges):
        out = []
        for a, b in ranges:
            lo, hi = max(t0, a), min(t1, b)
            if hi - lo > 1e-4:
                out.append((lo, hi))
        return out
    front = [(0, math.pi)]
    back = [(-math.pi / 2, 0), (math.pi, 1.5 * math.pi)]
    t = -math.pi / 2 + 0.35
    slices = []
    for i, (name, v) in enumerate(langs):
        frac = v / total
        t1 = t + frac * 2 * math.pi
        slices.append((i, name, frac, t, t1))
        t = t1
    # keep the domain [-pi/2, 3pi/2] for wall maths: rotate start back if needed
    groups = []
    for i, name, frac, t0, t1 in slices:
        col = LANG_COLORS[i % len(LANG_COLORS)]
        parts = []
        for off in (0, -2 * math.pi):          # handle wrap past 3pi/2
            a0, a1 = t0 + off, t1 + off
            for lo, hi in clip_iv(a0, a1, back):
                parts.append(f'<path d="{arc(lo, hi, k, 0)}{arc(hi, lo, k, depth, False)}Z" '
                             f'fill="{mix(col, "#000", .58)}"/>')
        for off in (0, -2 * math.pi):
            a0, a1 = t0 + off, t1 + off
            for lo, hi in clip_iv(a0, a1, front):
                parts.append(f'<path d="{arc(lo, hi, 1, 0)}{arc(hi, lo, 1, depth, False)}Z" '
                             f'fill="{mix(col, "#000", .38)}"/>')
        top = f'{arc(t0, t1, 1, 0)}{arc(t1, t0, k, 0, False)}Z'
        parts.append(f'<path d="{top}" fill="{col}" stroke="{BG}" stroke-width="1.5" stroke-linejoin="round"/>')
        inner = "".join(parts)
        if i == 0:
            inner = f'<g class="lift">{inner}</g>'
        groups.append((i, f'<g class="sl" style="animation-delay:{.1 + i * .14:.2f}s">{inner}</g>'))
    # draw the lifted top slice last
    for i, g in sorted(groups, key=lambda x: x[0] == 0):
        c.add(g)
    c.rule(".sl,.lift{transform-box:fill-box}")
    c.anim(".sl{animation:drop .8s cubic-bezier(.3,1.4,.5,1) both}"
           "@keyframes drop{from{opacity:0;transform:translateY(-40px)}}"
           ".lift{animation:lift 4s ease-in-out 1.6s infinite}"
           "@keyframes lift{0%,100%{transform:translateY(0px)}50%{transform:translateY(-10px)}}")
    c.add(c.t(f"by bytes · {D['repos']} repos", cx, 308, "mono", 12, MUTED, "middle"))
    # legend
    ly = cy - len(langs) * 34 / 2 + 22
    for i, (name, v) in enumerate(langs):
        col = LANG_COLORS[i % len(LANG_COLORS)]
        y = ly + i * 34
        pct = v / total * 100
        c.add(f'<g class="lg" style="animation-delay:{.4 + i * .1:.2f}s"><rect x="354" y="{n(y - 12)}" width="13" height="13" '
              f'rx="3.5" fill="{col}"/>' + c.t(name, 378, y, "d500", 16, TEXT)
              + c.t(f"{pct:.1f}%", 598, y, "mono", 13, MUTED, "end")
              + f'<rect x="378" y="{n(y + 8)}" width="220" height="3" rx="1.5" fill="{BORDER}"/>'
              + f'<rect x="378" y="{n(y + 8)}" width="{n(max(3, 220 * pct / 100))}" height="3" rx="1.5" fill="{col}"/></g>')
    c.anim(".lg{animation:st .6s ease-out both}@keyframes st{from{opacity:0;transform:translateX(10px)}}")
    if not langs:
        c.add(c.t("No language data yet", cx, cy, "mono", 14, MUTED, "middle"))
    return c.render()


# ================================================================ 5. streak
FLAME_O = ("M0 -17C6 -9 12 -4 10.5 6C9.5 13 4.5 17 0 17C-4.5 17 -9.5 13 -10.5 6C-11.5 -2 -4.5 -4.5 -3 -11"
           "C-1 -7 1 -5 0 -17Z")
FLAME_I = "M0 -1C4 3 6.2 6 5.2 10C4.4 13.4 2 15 0 15C-2 15 -4.4 13.4 -5.2 10C-6 6.4 -2 4 0 -1Z"


def card_streak(D):
    W, H = 1280, 256
    c = Card("05-streak", W, H, "Contribution streaks", sample=D["sample"]["github"])
    cur, cs, ce = D["cur"]
    best, bs, be = D["best"]
    cols = [213, 640, 1067]
    c.add(f'<line x1="426" y1="44" x2="426" y2="212" stroke="{BORDER}"/>'
          f'<line x1="853" y1="44" x2="853" y2="212" stroke="{BORDER}"/>')
    # total
    x = cols[0]
    c.add(c.t(fmt(D["total"]), x, 122, "d800", 48, TEXT, "middle"))
    c.add(c.t("Total Contributions", x, 160, "d700", 17, TEXT, "middle"))
    c.add(c.t(f"{date_s(D['first_day'])} – Present", x, 188, "mono", 13, MUTED, "middle"))
    # current streak with ring + flame
    x, ry, r = cols[1], 110, 56
    C = 2 * math.pi * r
    f = cur / best if best else 0
    off = C * (1 - f)
    c.add(f'<circle cx="{x}" cy="{ry}" r="{r}" stroke="#24272C" stroke-width="8"/>'
          f'<circle cx="{x}" cy="{ry}" r="{r}" stroke="{TANG}" stroke-width="8" stroke-linecap="round" '
          f'stroke-dasharray="{n(C)}" stroke-dashoffset="{n(off)}" transform="rotate(-90 {x} {ry})" class="prog"/>')
    c.anim(f".prog{{animation:prog 1.6s cubic-bezier(.3,.8,.3,1) .3s both}}"
           f"@keyframes prog{{from{{stroke-dashoffset:{n(C)}}}}}")
    c.add(f'<circle cx="{x}" cy="{ry - r}" r="17" fill="{BG}"/>'
          f'<g transform="translate({x} {ry - r - 1})"><g class="flame"><path d="{FLAME_O}" fill="{TANG}"/>'
          f'<path d="{FLAME_I}" fill="{BUTTER}"/></g></g>')
    c.rule(".flame{transform-box:fill-box;transform-origin:50% 100%}")
    c.anim(".flame{animation:flame 1.3s ease-in-out infinite}"
           "@keyframes flame{0%,100%{transform:scale(1,1) skewX(0deg)}25%{transform:scale(.94,1.08) skewX(-4deg)}"
           "60%{transform:scale(1.04,.95) skewX(3deg)}}")
    c.add(c.t(fmt(cur), x, ry + 14, "d800", 40, TEXT, "middle"))
    c.add(c.t("Current Streak", x, 200, "d700", 17, TANG, "middle"))
    rng = f"{short_date(cs)} – {short_date(ce)}" if cur else "start one today"
    c.add(c.t(rng, x, 226, "mono", 13, MUTED, "middle"))
    # longest
    x = cols[2]
    c.add(c.t(fmt(best), x, 122, "d800", 48, TEXT, "middle"))
    c.add(c.t("Longest Streak", x, 160, "d700", 17, TEXT, "middle"))
    c.add(c.t(f"{short_date(bs)} – {short_date(be)}" if best else "no streak yet", x, 188, "mono", 13, MUTED, "middle"))
    return c.render()


# ================================================================ 6. contribution tetris
def card_tetris(D):
    W, H = 1280, 376
    c = Card("06-tetris", W, H, "Contribution Tetris", sample=D["sample"]["github"])
    c.add(card_title(c, "Contribution Tetris", None, y=46))
    grid = D["grid"]
    mx = max((v for _, v in grid), default=0)
    x0, gy, pitch, cs = 96, 170, 21, 17
    ncol = (len(grid) + 6) // 7
    colx = [x0 + ci * pitch + cs / 2 for ci in range(ncol)]
    claw_y = 128
    # rail
    c.add(f'<line x1="56" y1="76" x2="1224" y2="76" stroke="#3A3D43" stroke-width="3" stroke-linecap="round"/>')
    for xx in range(70, 1220, 46):
        c.add(f'<line x1="{xx}" y1="76" x2="{xx + 8}" y2="84" stroke="#2A2D33" stroke-width="2"/>')
    c.add(f'<rect x="48" y="68" width="10" height="20" rx="3" fill="#3A3D43"/>'
          f'<rect x="1222" y="68" width="10" height="20" rx="3" fill="#3A3D43"/>')
    # cells
    cells, mask = [], []
    rows_css = []
    best = None
    for idx, (d, v) in enumerate(grid):
        ci, ri = idx // 7, idx % 7
        x, y = x0 + ci * pitch, gy + ri * pitch
        lv = heat_level(v, mx)
        if best is None or v > best[1]:
            best = (d, v, x, y)
        cells.append(f'<rect x="{x}" y="{y}" width="{cs}" height="{cs}" rx="4" fill="{HEAT[lv]}" '
                     f'class="k{ci}" style="--f:{y - claw_y}"/>')
        mask.append(f'<rect x="{x}" y="{y}" width="{cs}" height="{cs}" rx="4" fill="#fff"/>')
    c.rule("[class^=k]{transform-box:fill-box;transform-origin:center}")
    for ci in range(ncol):
        p0 = ci / 53 * 54
        rows_css.append(
            f".k{ci}{{animation:k{ci} 16s cubic-bezier(.35,.6,.45,1) infinite both}}"
            f"@keyframes k{ci}{{0%,{n(p0)}%{{transform:translateY(calc(var(--f) * -1px)) scale(1);opacity:0}}"
            f"{n(p0 + .3)}%{{opacity:1}}{n(p0 + 2.8)}%{{transform:translateY(0px) scale(1)}}"
            f"{n(p0 + 3.4)}%{{transform:translateY(-4px) scale(1)}}"
            f"{n(p0 + 4)}%,80%{{transform:translateY(0px) scale(1);opacity:1}}"
            f"83%{{transform:translateY(0px) scale(1.35);opacity:1}}"
            f"87%,100%{{transform:translateY(0px) scale(0);opacity:0}}}}")
    c.anim("".join(rows_css))
    c.add("<g>" + "".join(cells) + "</g>")
    # light sweep through the squares (mask)
    c.defs.append(f'<mask id="gm" maskUnits="userSpaceOnUse" x="0" y="0" width="{W}" height="{H}">'
                  + "".join(mask) + "</mask>"
                  '<linearGradient id="swg" x1="0" x2="1"><stop offset="0" stop-color="#fff" stop-opacity="0"/>'
                  '<stop offset=".5" stop-color="#fff" stop-opacity=".55"/><stop offset="1" stop-color="#fff" '
                  'stop-opacity="0"/></linearGradient>')
    if not STATIC:
        c.add(f'<g mask="url(#gm)"><rect x="{x0 - 170}" y="{gy}" width="150" height="{7 * pitch}" '
              f'fill="url(#swg)" class="sw" opacity="0"/></g>')
        c.anim(".sw{animation:sw 16s ease-in-out infinite}"
               "@keyframes sw{0%,58%{transform:translateX(0px);opacity:0}60%{opacity:1}"
               "76%{transform:translateX(1330px);opacity:1}78%,100%{transform:translateX(1330px);opacity:0}}")
    # today pulse
    td = len(grid) - 1
    tx, ty = x0 + (td // 7) * pitch, gy + (td % 7) * pitch
    c.add(f'<g class="tdw"><rect x="{tx - 3}" y="{ty - 3}" width="{cs + 6}" height="{cs + 6}" rx="6" '
          f'stroke="{TEXT}" stroke-width="2" class="today"/></g>')
    c.rule(".today{transform-box:fill-box;transform-origin:center}")
    c.anim(".today{animation:today 1.6s ease-out infinite}"
           "@keyframes today{0%{transform:scale(.9);opacity:1}100%{transform:scale(1.35);opacity:0}}"
           ".tdw{animation:tdw 16s linear infinite}"
           "@keyframes tdw{0%,57%{opacity:0}59%,80%{opacity:1}83%,100%{opacity:0}}")
    # busiest-day tooltip
    if best and best[1] > 0:
        d, v, bx, by = best
        label = f"{v} contribution{'s' if v != 1 else ''} on {short_date(d)}"
        w = tw(label, "mono", 12) + 22
        lx = min(max(bx + cs / 2 - w / 2, x0), x0 + ncol * pitch - w)
        ly = by - 36
        c.add(f'<g class="tip"><rect x="{n(lx)}" y="{ly}" width="{n(w)}" height="26" rx="7" fill="{TEXT}"/>'
              f'<path d="M{bx + cs / 2 - 6} {ly + 26}h12l-6 6z" fill="{TEXT}"/>'
              + c.t(label, lx + w / 2, ly + 17.5, "mono", 12, INK, "middle") + "</g>")
        c.anim(".tip{animation:tip 16s ease infinite}"
               "@keyframes tip{0%,58%{opacity:0;transform:translateY(6px)}61%,79%{opacity:1;transform:translateY(0px)}"
               "82%,100%{opacity:0;transform:translateY(0px)}}")
    # crane (trolley + cable + claw + block), rides the rail in sync with the drop
    X0, X1 = colx[0], colx[-1]
    blk = (f'<rect x="-8.5" y="{claw_y - 16}" width="17" height="17" rx="4" fill="{TANG}" class="blk" '
           f'opacity="{0 if STATIC else 1}"/>')
    c.add(f'<g class="trol" style="transform:translateX({n(X1)}px)">'
          f'<circle cx="-11" cy="72" r="4" fill="#5A5E64"/><circle cx="11" cy="72" r="4" fill="#5A5E64"/>'
          f'<rect x="-21" y="78" width="42" height="16" rx="4" fill="{BUTTER}"/>'
          f'<rect x="-15" y="82" width="30" height="3" rx="1.5" fill="{INK}" opacity=".35"/>'
          f'<line x1="0" y1="94" x2="0" y2="{claw_y - 22}" stroke="{MUTED}" stroke-width="2"/>'
          f'<path d="M-13 {claw_y - 22}h26M-12 {claw_y - 22}v13l4 5M12 {claw_y - 22}v13l-4 5" stroke="{BUTTER}" '
          f'stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round" fill="none"/>{blk}</g>')
    c.anim(f".trol{{animation:trol 16s infinite}}"
           f"@keyframes trol{{0%{{transform:translateX({n(X0)}px);animation-timing-function:linear}}"
           f"54%,78%{{transform:translateX({n(X1)}px);animation-timing-function:cubic-bezier(.6,0,.3,1)}}"
           f"94%,100%{{transform:translateX({n(X0)}px)}}}}"
           ".blk{animation:blk 16s step-end infinite}@keyframes blk{0%{opacity:1}55%{opacity:0}95%{opacity:1}}")
    # month + weekday labels
    last = -99
    for ci in range(ncol):
        d = grid[ci * 7][0]
        if d.day <= 7 and ci * pitch - last > 34:
            c.add(c.t(d.strftime("%b"), x0 + ci * pitch, gy - 10, "mono", 12, MUTED))
            last = ci * pitch
    for ri, lab in ((1, "Mon"), (3, "Wed"), (5, "Fri")):
        c.add(c.t(lab, x0 - 10, gy + ri * pitch + 13, "mono", 11, MUTED, "end"))
    # legend
    ly = gy + 7 * pitch + 30
    c.add(c.t(f"{fmt(D['year_total'])} contributions in the last year", x0, ly, "mono", 13, MUTED))
    lx = x0 + ncol * pitch - 4
    lx -= tw("More", "mono", 12)
    c.add(c.t("More", lx, ly, "mono", 12, MUTED))
    lx -= 8 + 6 * 15
    for i, col in enumerate(HEAT):
        c.add(f'<rect x="{lx + i * 15}" y="{ly - 11}" width="12" height="12" rx="3" fill="{col}"/>')
    c.add(c.t("Less", lx - 8, ly, "mono", 12, MUTED, "end"))
    return c.render()


# ================================================================ 7. activity ribbon
def card_activity(D):
    W, H = 1280, 384
    series = D["last60"]
    tot = sum(v for _, v in series)
    c = Card("07-activity", W, H, "Contribution activity, last 60 days", sample=D["sample"]["github"])
    c.add(card_title(c, "Contribution Activity", f"last 60 days · {fmt(tot)} contributions"))
    x0, x1, y0, hmax = 92, 1140, 316, 168
    dx, dy = 30, -26
    fx, fy = 66, -58
    step = (x1 - x0) / (len(series) - 1)
    mx = max((v for _, v in series), default=0)
    # isometric floor grid
    fl = f"M{x0 - 22} {y0 + 12}H{x1 + 22}l{fx} {fy}H{x0 - 22 + fx}z"
    lines = [f'<path d="{fl}" fill="{PANEL}" stroke="{BORDER}"/>']
    for j in range(0, len(series), 6):
        xx = x0 + j * step - 14
        lines.append(f'<line x1="{n(xx)}" y1="{y0 + 12}" x2="{n(xx + fx)}" y2="{y0 + 12 + fy}" stroke="{BORDER}"/>')
    for fr in (1 / 3, 2 / 3):
        lines.append(f'<line x1="{n(x0 - 22 + fx * fr)}" y1="{n(y0 + 12 + fy * fr)}" x2="{n(x1 + 22 + fx * fr)}" '
                     f'y2="{n(y0 + 12 + fy * fr)}" stroke="{BORDER}"/>')
    c.add("".join(lines))
    hs = [max(1.5, hmax * v / mx) if mx else 1.5 for _, v in series]
    xs = [x0 + i * step for i in range(len(series))]
    roofs = []
    for i in range(len(series) - 1):
        h0, h1 = hs[i], hs[i + 1]
        t = (h0 + h1) / 2 / hmax
        col = mix(BUTTER, TANG, min(1, t * 1.2)) if series[i][1] or series[i + 1][1] else "#33363C"
        if h1 > h0 + .5:
            col = mix(col, "#fff", .14)
        elif h1 < h0 - .5:
            col = mix(col, "#000", .16)
        a = (xs[i], y0 - h0)
        b = (xs[i + 1], y0 - h1)
        roofs.append(f'<path d="M{n(a[0])} {n(a[1])}L{n(b[0])} {n(b[1])}l{dx} {dy}L{n(a[0] + dx)} {n(a[1] + dy)}z" '
                     f'fill="{col}" stroke="{col}" stroke-width=".6"/>')
    c.defs.append(f'<linearGradient id="ribf" gradientUnits="userSpaceOnUse" x1="0" y1="{y0 - hmax}" x2="0" y2="{y0}">'
                  f'<stop offset="0" stop-color="{BUTTER}"/><stop offset=".55" stop-color="{TANG}"/>'
                  f'<stop offset="1" stop-color="{mix(TANG, BG, .6)}"/></linearGradient>')
    front = f"M{x0} {y0}" + "".join(f"L{n(x)} {n(y0 - h)}" for x, h in zip(xs, hs)) + f"L{x1} {y0}z"
    cap = (f"M{x1} {n(y0 - hs[-1])}l{dx} {dy}V{y0 + dy}l{-dx} {-dy}z")
    c.add(f'<g class="rib">{"".join(roofs)}<path d="{front}" fill="url(#ribf)"/>'
          f'<path d="{cap}" fill="{mix(TANG, "#000", .45)}"/></g>')
    c.rule(".rib{transform-box:fill-box;transform-origin:50% 100%}")
    c.anim(".rib{animation:rise 1.4s cubic-bezier(.2,.8,.2,1) .2s both}@keyframes rise{from{transform:scaleY(0)}}")
    # dot riding the ridge
    ridge = "M" + "L".join(f"{n(x + dx / 2)} {n(y0 - h + dy / 2)}" for x, h in zip(xs, hs))
    pi = max(range(len(series)), key=lambda i: series[i][1])
    px, py = xs[pi] + dx / 2, y0 - hs[pi] + dy / 2
    dot = (f'<circle r="12" fill="{TEXT}" opacity=".16"/><circle r="6" fill="{TEXT}" stroke="{TANG}" '
           f'stroke-width="3"/>')
    c.add(c.motion(f'<g>{dot}<animateMotion path="{ridge}" dur="12s" begin="1.6s" repeatCount="indefinite" '
                   f'fill="freeze"/></g>', f'<g transform="translate({n(px)} {n(py)})">{dot}</g>'))
    # peak tag
    if mx:
        d, v = series[pi]
        label = f"Peak · {v} on {short_date(d)}"
        w = tw(label, "mono", 13) + 24
        lx = min(max(px - w / 2, 40), W - 40 - w)
        ly = max(78, py - 62)
        c.add(f'<g class="pk"><line x1="{n(px)}" y1="{n(ly + 28)}" x2="{n(px)}" y2="{n(py - 10)}" stroke="{BUTTER}" '
              f'stroke-dasharray="3 3"/><rect x="{n(lx)}" y="{n(ly)}" width="{n(w)}" height="28" rx="14" '
              f'fill="{BUTTER}"/>' + c.t(label, lx + w / 2, ly + 19, "mono", 13, INK, "middle") + "</g>")
        c.anim(".pk{animation:pop .6s cubic-bezier(.3,1.6,.5,1) 1.5s both}"
               "@keyframes pop{from{opacity:0;transform:translateY(8px)}}")
    else:
        c.add(c.t("No contributions in the last 60 days yet", W / 2, 200, "mono", 14, MUTED, "middle"))
    for i in list(range(0, len(series), 10)) + [len(series) - 1]:
        c.add(c.t(short_date(series[i][0]), xs[i], y0 + 40, "mono", 11, MUTED, "middle"))
    return c.render()


# ================================================================ 8. trophy cabinet
METALS = {
    3: ("GOLD", "S", ["#6B4E10", "#C9971E", "#FFF4C2", "#F7D774", "#7A5A12"]),
    2: ("SILVER", "A", ["#4A4E53", "#9EA4AB", "#FFFFFF", "#D9DDE2", "#5D6166"]),
    1: ("BRONZE", "B", ["#4A2810", "#A0602F", "#F6C79C", "#D08A4E", "#5A3216"]),
    0: ("UNRANKED", "C", ["#26292E", "#4A4E54", "#8A8F96", "#5A5E64", "#2E3136"]),
}
CUP = ("M-36 -136H36C36 -96 22 -66 0 -60C-22 -66 -36 -96 -36 -136Z")


def card_trophies(D):
    W, H = 1280, 404
    c = Card("08-trophies", W, H, "Trophy cabinet", sample=D["sample"]["github"])
    c.add(card_title(c, "Trophy Cabinet", "auto-ranked · gold / silver / bronze"))
    specs = [("Commits", D["commits"], (10, 100, 1000)), ("Stars", D["stars"], (1, 25, 100)),
             ("Pull Requests", D["prs"], (1, 10, 50)), ("Repositories", D["repos"], (1, 10, 30)),
             ("Followers", D["followers"], (1, 10, 100)), ("Issues", D["issues"], (1, 10, 50)),
             ("Years on GitHub", D["years"], (1, 3, 5))]
    rows = []
    for name, v, th in specs:
        tier = sum(1 for t in th if v >= t)
        target = th[tier] if tier < 3 else th[2]
        rows.append((tier, min(1.0, v / target) if target else 1.0, name, v, target))
    rows.sort(key=lambda r: (-r[0], -r[1]))
    c.defs.append('<linearGradient id="spot" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#FFF6E0" '
                  'stop-opacity=".16"/><stop offset="1" stop-color="#FFF6E0" stop-opacity="0"/></linearGradient>'
                  '<linearGradient id="ped" x1="0" x2="1"><stop offset="0" stop-color="#2A2D33"/>'
                  '<stop offset=".5" stop-color="#1C1E22"/><stop offset="1" stop-color="#111214"/></linearGradient>')
    for i, (tier, prog, name, v, target) in enumerate(rows):
        cx = 640 + (i - 3) * 168
        label, letter, stops = METALS[tier]
        gid = c.id("mt")
        st = "".join(f'<stop offset="{o}" stop-color="{s}"/>' for o, s in zip((0, .25, .5, .75, 1), stops))
        c.defs.append(f'<linearGradient id="{gid}" gradientUnits="userSpaceOnUse" x1="-36" y1="0" x2="36" y2="0" '
                      f'spreadMethod="reflect">{st}'
                      + c.smil(f'<animateTransform attributeName="gradientTransform" type="translate" '
                               f'values="0 0;144 0" dur="6s" begin="-{i * .8:.1f}s" repeatCount="indefinite"/>')
                      + "</linearGradient>")
        g = f"url(#{gid})"
        c.add(f'<rect x="{cx - 14}" y="74" width="28" height="7" rx="3" fill="#3A3D43"/>'
              f'<path d="M{cx - 11} 81H{cx + 11}L{cx + 72} 300H{cx - 72}z" fill="url(#spot)"/>')
        c.add(f'<path d="M{cx - 52} 286V318A52 11 0 0 0 {cx + 52} 318V286z" fill="url(#ped)"/>'
              f'<ellipse cx="{cx}" cy="286" rx="52" ry="11" fill="#33363C"/>'
              + c.t(label, cx, 309, "mono", 10, MUTED, "middle"))
        c.add(f'<ellipse cx="{cx}" cy="286" rx="30" ry="5" fill="#000" opacity=".45" class="sh" '
              f'style="animation-delay:-{i * .4:.1f}s"/>')
        cup = (f'<rect x="-30" y="-22" width="60" height="10" rx="3" fill="{g}"/>'
               f'<path d="M-20 -34H20L26 -22H-26Z" fill="{g}"/>'
               f'<rect x="-5" y="-58" width="10" height="24" fill="{g}"/>'
               f'<ellipse cx="0" cy="-58" rx="11" ry="4" fill="{g}"/>'
               f'<path d="M-34 -124C-60 -124 -56 -86 -22 -82M34 -124C60 -124 56 -86 22 -82" stroke="{g}" '
               f'stroke-width="7" stroke-linecap="round" fill="none"/>'
               f'<path d="{CUP}" fill="{g}"/>'
               f'<ellipse cx="0" cy="-136" rx="36" ry="6" fill="{stops[0]}" opacity=".55"/>'
               + c.t(letter, 1, -91, "d800", 30, stops[2], "middle", attrs=' opacity=".55"')
               + c.t(letter, 0, -92.5, "d800", 30, stops[0], "middle"))
        c.add(f'<g transform="translate({cx} 278)"><g class="fl" style="animation-delay:-{i * .4:.1f}s">{cup}</g></g>')
        c.add(c.t(name, cx, 348, "d700", 15, TEXT, "middle"))
        val = f"{v:.1f}" if isinstance(v, float) else fmt(v)
        c.add(c.t(f"{val} / {fmt(target) if not isinstance(target, float) else target}", cx, 367, "mono", 12, MUTED, "middle"))
        col = {3: BUTTER, 2: "#D9DDE2", 1: "#D08A4E", 0: MUTED}[tier]
        c.add(f'<rect x="{cx - 54}" y="377" width="108" height="5" rx="2.5" fill="{BORDER}"/>'
              f'<rect x="{cx - 54}" y="377" width="{n(max(4, 108 * prog))}" height="5" rx="2.5" fill="{col}" '
              f'class="pb" style="animation-delay:{.3 + i * .1:.2f}s"/>')
    c.rule(".pb{transform-box:fill-box;transform-origin:0 50%}.sh{transform-box:fill-box;transform-origin:center}")
    c.anim(".fl{animation:fl 3.2s ease-in-out infinite}@keyframes fl{0%,100%{transform:translateY(0px)}"
           "50%{transform:translateY(-8px)}}"
           ".sh{animation:sh 3.2s ease-in-out infinite}@keyframes sh{50%{transform:scale(.8);opacity:.25}}"
           ".pb{animation:pb 1.2s cubic-bezier(.2,.8,.2,1) both}@keyframes pb{from{transform:scaleX(0)}}")
    return c.render()


# ================================================================ 9. achievements
ACH = {
    "Pull Shark": (TANG, '<path d="M-17 10C-7 7 1 -6 3 -20C9 -8 13 1 18 10Z" fill="{i}"/>'
                         '<path d="M-20 15c5-4 9 4 14 0s9 4 14 0 9 4 14 0" stroke="{i}" stroke-width="3" fill="none" '
                         'stroke-linecap="round"/>'),
    "YOLO": (BLUSH, '<path d="M4 -22L-12 3H0L-4 22L12 -3H0Z" fill="{i}"/>'),
    "Quickdraw": (BUTTER, '<circle cy="3" r="15" stroke="{i}" stroke-width="3.5" fill="none"/>'
                          '<path d="M0 3V-6M-5 -18h10M12 -10l3-3" stroke="{i}" stroke-width="3.5" '
                          'stroke-linecap="round"/>'),
    "Starstruck": (BUTTER, '<path d="M0 -20L5.9 -8.1L19 -6.2L9.5 3.1L11.8 16.2L0 10L-11.8 16.2L-9.5 3.1L-19 -6.2'
                           'L-5.9 -8.1Z" fill="{i}"/>'),
    "Pair Extraordinaire": (SAGE, '<circle cx="-7" cy="0" r="11" stroke="{i}" stroke-width="3.5" fill="none"/>'
                                  '<circle cx="7" cy="0" r="11" stroke="{i}" stroke-width="3.5" fill="none"/>'),
    "Galaxy Brain": (BLUSH, '<path d="M0 0c3 0 4 3 2 5s-7 1-8-3 3-10 9-10 11 5 10 12-8 12-14 11-13-7-12-14" '
                            'stroke="{i}" stroke-width="3.2" fill="none" stroke-linecap="round"/>'),
    "Arctic Code Vault Contributor": (SAGE, '<path d="M0 -20V20M-17 -10L17 10M-17 10L17 -10M-5 -16L0 -11L5 -16'
                                           'M-5 16L0 11L5 16" stroke="{i}" stroke-width="3" stroke-linecap="round" '
                                           'fill="none"/>'),
    "Public Sponsor": (BLUSH, '<path d="M0 16C-14 6 -19 -1 -19 -8C-19 -14 -14 -18 -9 -18C-5 -18 -2 -16 0 -13'
                              'C2 -16 5 -18 9 -18C14 -18 19 -14 19 -8C19 -1 14 6 0 16Z" fill="{i}"/>'),
    "Heart On Your Sleeve": (BLUSH, '<path d="M0 16C-14 6 -19 -1 -19 -8C-19 -14 -14 -18 -9 -18C-5 -18 -2 -16 0 -13'
                                    'C2 -16 5 -18 9 -18C14 -18 19 -14 19 -8C19 -1 14 6 0 16Z" fill="{i}"/>'),
    "Open Sourcerer": (SAGE, '<circle cx="-10" cy="-12" r="4.5" fill="{i}"/><circle cx="10" cy="-12" r="4.5" '
                             'fill="{i}"/><circle cy="14" r="4.5" fill="{i}"/><path d="M-10 -8C-10 4 0 2 0 10'
                             'M10 -8C10 4 0 2 0 10" stroke="{i}" stroke-width="3" fill="none"/>'),
}
ACH_DEFAULT = (TANG, '<circle r="12" stroke="{i}" stroke-width="3.5" fill="none"/><path d="M-6 0l4 4 8-8" '
                     'stroke="{i}" stroke-width="3.5" fill="none" stroke-linecap="round" stroke-linejoin="round"/>')
LOCK = ('<rect x="-9" y="-3" width="18" height="15" rx="3" fill="{i}"/><path d="M-5.5 -3v-5a5.5 5.5 0 0 1 11 0v5" '
        'stroke="{i}" stroke-width="3" fill="none"/>')


def hexpath(r):
    pts = [(r * math.cos(math.radians(-90 + 60 * k)), r * math.sin(math.radians(-90 + 60 * k))) for k in range(6)]
    return "M" + "L".join(f"{n(x)} {n(y)}" for x, y in pts) + "Z"


def card_achievements(D):
    W, H = 1280, 304
    ach = D["achievements"]
    locked = not ach
    items = ach[:8] if ach else [[nm, 1] for nm in ["Pull Shark", "Quickdraw", "YOLO", "Starstruck",
                                                    "Pair Extraordinaire", "Galaxy Brain"]]
    c = Card("09-achievements", W, H, "GitHub achievements", sample=D["sample"]["achievements"])
    sub = f"{len(ach)} unlocked" if ach else "none unlocked yet — next up"
    c.add(card_title(c, "GitHub Achievements", sub))
    sp = 148
    start = 640 - (len(items) - 1) * sp / 2
    for i, (name, tier) in enumerate(items):
        col, glyph = ACH.get(name, ACH_DEFAULT)
        cx, cy = start + i * sp, 160
        gid = c.id("hx")
        if locked:
            body = (f'<path d="{hexpath(50)}" fill="#1C1E22" stroke="{MUTED}" stroke-opacity=".6" stroke-width="2" '
                    f'stroke-dasharray="5 5" stroke-linejoin="round"/>'
                    f'<g opacity=".35">{glyph.format(i=MUTED)}</g>'
                    f'<g transform="translate(0 30) scale(.8)">{LOCK.format(i=MUTED)}</g>')
        else:
            c.defs.append(f'<radialGradient id="{gid}" cx=".4" cy=".3" r=".8"><stop offset="0" '
                          f'stop-color="{mix(col, "#fff", .35)}"/><stop offset="1" stop-color="{mix(col, "#000", .3)}"/>'
                          '</radialGradient>')
            body = (f'<path d="{hexpath(50)}" fill="url(#{gid})" stroke="{mix(col, "#000", .45)}" stroke-width="2" '
                    f'stroke-linejoin="round"/><path d="{hexpath(40)}" stroke="{mix(col, "#fff", .5)}" '
                    f'stroke-opacity=".6" stroke-width="1.5" fill="none" stroke-linejoin="round"/>'
                    + glyph.format(i=INK))
            if tier > 1:
                body += (f'<rect x="22" y="-52" width="32" height="20" rx="10" fill="{BUTTER}" stroke="{BG}" '
                         f'stroke-width="2"/>' + c.t(f"x{tier}", 38, -38, "mono", 12, INK, "middle"))
        c.add(f'<g transform="translate({n(cx)} {cy})"><g class="spin" style="animation-delay:{.1 + i * .14:.2f}s">'
              f'<g class="flp" style="animation-delay:{2 + i * 1.3:.1f}s">{body}</g></g></g>')
        c.add(c.t(name if len(name) < 20 else name.split()[0], cx, cy + 82, "d700", 14,
                  MUTED if locked else TEXT, "middle"))
    c.rule(".spin,.flp{transform-origin:0 0}")
    c.anim(".spin{animation:spin-in .9s cubic-bezier(.3,1.4,.5,1) both}"
           "@keyframes spin-in{from{transform:rotate(-200deg) scale(0);opacity:0}}"
           ".flp{animation:flp 10s ease-in-out infinite}"
           "@keyframes flp{0%,86%{transform:scaleX(1)}91%{transform:scaleX(.04)}96%,100%{transform:scaleX(1)}}")
    return c.render()


# ================================================================ 10. competitive programming
def card_cp(D):
    W, H = 1280, 320
    c = Card("10-cp", W, H, "Competitive programming", sample=CFG.get("cp_sample", False))
    c.add(card_title(c, "Competitive Programming"))
    cw, ch, gap = 280, 216, 16
    x0 = (W - (4 * cw + 3 * gap)) / 2
    for i, p in enumerate(CFG["cp"][:4]):
        x, y = x0 + i * (cw + gap), 80
        col = p.get("color", SOLIDS[i])
        cid = c.id("cp")
        c.defs.append(f'<clipPath id="{cid}"><rect x="{n(x)}" y="{y}" width="{cw}" height="{ch}" rx="16"/></clipPath>')
        frac = min(1, p["solved"] / max(1, p.get("goal", 1)))
        inner = (f'<rect x="{n(x)}" y="{y}" width="{cw}" height="{ch}" rx="16" fill="{col}"/>'
                 f'<g clip-path="url(#{cid})"><g opacity=".12">{c.icon(p["icon"], x + 150, y + 56, 170, INK)}</g>'
                 f'<path d="M{n(x - 90)} {y}h56l-60 {ch}h-56z" fill="#fff" opacity=".35" class="shine" '
                 f'style="animation-delay:{i * 1.2:.1f}s"/></g>'
                 + c.icon(p["icon"], x + 22, y + 22, 26, INK)
                 + c.t(p["name"], x + 58, y + 43, "d800", 21, INK)
                 + c.t(fmt(p["solved"]), x + 22, y + 124, "d800", 56, INK)
                 + c.t("problems solved", x + 24, y + 146, "mono", 12, INK, attrs=' opacity=".75"')
                 + c.t(p.get("detail", ""), x + 24, y + 170, "mono", 12, INK)
                 + f'<rect x="{n(x + 22)}" y="{y + 186}" width="{cw - 44}" height="8" rx="4" fill="{INK}" opacity=".16"/>'
                 + f'<rect x="{n(x + 22)}" y="{y + 186}" width="{n(max(8, (cw - 44) * frac))}" height="8" rx="4" '
                   f'fill="{INK}" class="pb" style="animation-delay:{.3 + i * .15:.2f}s"/>'
                 + c.t(f'{p["solved"]} / {p.get("goal", "")}', x + cw - 22, y + 146, "mono", 12, INK, "end",
                       attrs=' opacity=".7"'))
        c.add(f'<g class="fl" style="animation-delay:-{i * .7:.1f}s">{inner}</g>')
    c.rule(".pb{transform-box:fill-box;transform-origin:0 50%}")
    c.anim(".fl{animation:fl 4s ease-in-out infinite}@keyframes fl{0%,100%{transform:translateY(0px)}"
           "50%{transform:translateY(-5px)}}"
           ".shine{animation:shine 5s ease-in-out infinite}@keyframes shine{0%,60%{transform:translateX(0px)}"
           "100%{transform:translateX(480px)}}"
           ".pb{animation:pb 1.2s cubic-bezier(.2,.8,.2,1) both}@keyframes pb{from{transform:scaleX(0)}}")
    return c.render()


# ================================================================ 11. project cards
def wrap(text, f, size, maxw, lines=2):
    words, out, cur = text.split(), [], ""
    for w in words:
        cand = (cur + " " + w).strip()
        if tw(cand, f, size) <= maxw:
            cur = cand
        else:
            out.append(cur)
            cur = w
    out.append(cur)
    if len(out) > lines:
        out = out[:lines]
        while tw(out[-1] + "...", f, size) > maxw and " " in out[-1]:
            out[-1] = out[-1].rsplit(" ", 1)[0]
        out[-1] += "..."
    return out


def card_project(i, p):
    W, H = 630, 230
    col = SOLIDS[i % 4]
    c = Card(f"11-project-{i + 1}", W, H, f"Project: {p['name']}", solid=col)
    c.defs.append(f'<clipPath id="pc"><rect width="{W}" height="{H}" rx="18"/></clipPath>')
    c.add(f'<g clip-path="url(#pc)"><path d="M-120 0h70l-90 {H}h-70z" fill="#fff" opacity=".3" class="shine" '
          f'style="animation-delay:{i * 1.4:.1f}s"/></g>')
    c.add(ic_repo(30, 33, INK, 1.15))
    c.add(c.t(p["name"], 62, 54, "d700", 23, INK))
    px = 62 + tw(p["name"], "d700", 23) + 12
    vis = p.get("visibility", "Public")
    pw = tw(vis, "mono", 12) + 18
    c.add(f'<rect x="{n(px)}" y="37" width="{n(pw)}" height="22" rx="11" stroke="{INK}" stroke-opacity=".5"/>'
          + c.t(vis, px + pw / 2, 52, "mono", 12, INK, "middle"))
    c.add(f'<g class="arr"><path d="M584 52L598 38M588 38H598V48" stroke="{INK}" stroke-width="2.4" '
          f'stroke-linecap="round" stroke-linejoin="round"/></g>')
    for li, line in enumerate(wrap(p["desc"], "d500", 17, 566)):
        c.add(c.t(line, 32, 100 + li * 25, "d500", 17, INK, attrs=' opacity=".85"'))
    # language pill + tech chips
    x, y = 30, 168
    if p.get("lang"):
        lw = tw(p["lang"], "mono", 13) + 40
        c.add(f'<rect x="{x}" y="{y}" width="{n(lw)}" height="30" rx="15" fill="{INK}" opacity=".12"/>'
              f'<circle cx="{x + 16}" cy="{y + 15}" r="5.5" fill="{INK}"/>' + c.t(p["lang"], x + 28, y + 20, "mono", 13, INK))
        x += lw + 10
    for slug in p.get("tech", []):
        ic = ICONS.get(slug, {})
        title = ic.get("title", slug)
        if title.lower() == p.get("lang", "").lower():
            continue
        w = tw(title, "mono", 12) + 44
        if x + w > W - 28:
            break
        c.add(f'<rect x="{n(x)}" y="{y}" width="{n(w)}" height="30" rx="15" fill="#fff" opacity=".45"/>'
              + c.icon(slug, x + 11, y + 7, 16, on_light(ic.get("hex", "17130F"), bg=mix(col, "#fff", .45), need=3))
              + c.t(title, x + 33, y + 19.5, "mono", 12, INK))
        x += w + 8
    c.anim(".shine{animation:shine 7s ease-in-out infinite}@keyframes shine{0%,70%{transform:translateX(0px)}"
           "100%{transform:translateX(900px)}}"
           ".arr{animation:arr 2.4s ease-in-out infinite}@keyframes arr{50%{transform:translate(3px,-3px)}}")
    return c.render()


# ================================================================ 12. link buttons + footer
def card_button(i, link):
    W, H = 172, 56
    slug = re.sub(r"[^a-z0-9]+", "-", link["label"].lower()).strip("-")
    c = Card(f"12-link-{i + 1}-{slug}", W, H, link["label"], radius=14)
    ic = ICONS.get(link["icon"], {})
    lw = tw(link["label"], "d700", 16)
    total = 20 + 10 + lw
    x = (W - total) / 2
    c.defs.append('<filter id="glow" x="-50%" y="-300%" width="200%" height="700%"><feGaussianBlur stdDeviation="3" '
                  'result="b"/><feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter>')
    c.add(c.icon(link["icon"], x, 15, 20, on_dark(ic.get("hex", "F3EEE6"), bg=BG)))
    c.add(c.t(link["label"], x + 30, 31, "d700", 16, TEXT))
    c.add(f'<rect x="{n(x)}" y="45" width="{n(total)}" height="3" rx="1.5" fill="{TANG}" filter="url(#glow)" '
          f'class="ul" style="animation-delay:{i * .35:.2f}s"/>')
    c.rule(".ul{transform-box:fill-box;transform-origin:center}")
    c.anim(".ul{animation:ul 3s ease-in-out infinite}@keyframes ul{0%,100%{transform:scaleX(.3);opacity:.55}"
           "50%{transform:scaleX(1);opacity:1}}")
    return c.render()


def card_footer(D):
    W, H = 1280, 112
    c = Card("12-footer", W, H, "Thanks for stopping by")
    msg = "Thanks for stopping by — let's build something that scales."
    w = tw(msg, "mono", 22)
    x = (W - w) / 2
    k = len(msg)
    chw = tw("M", "mono", 22)
    c.add(c.t(msg, x, 58, "mono", 22, TEXT))
    c.add(f'<rect x="{n(x - 1)}" y="34" width="{n(w + 30)}" height="32" fill="{BG}" class="tc" '
          f'style="transform:translateX({n(w + 2)}px)"/>')
    c.add(f'<g class="blink"><rect x="{n(x + 2)}" y="38" width="{n(chw - 3)}" height="25" rx="2" fill="{TANG}" '
          f'class="tc" style="transform:translateX({n(w + 2)}px)"/></g>')
    c.anim(f".tc{{animation:tc 14s infinite}}@keyframes tc{{0%{{transform:translateX(0px);"
           f"animation-timing-function:steps({k},end)}}45%,86%{{transform:translateX({n(w + 2)}px);"
           f"animation-timing-function:steps({k},end)}}96%,100%{{transform:translateX(0px)}}}}"
           ".blink{animation:blink 1.05s step-end infinite}@keyframes blink{50%{opacity:0}}")
    stamp = f"rendered {D['today'].isoformat()} · refreshed daily by GitHub Actions"
    c.add(c.t(stamp, W / 2, 90, "mono", 12, MUTED, "middle"))
    return c.render()


# ================================================================ main
def main():
    print(f"rendering cards for {USER}{' (STATIC)' if STATIC else ''}")
    D = load_data()
    made = [
        card_header(D), card_about(D), card_stack(D), card_stats(D), card_languages(D), card_streak(D),
        card_tetris(D), card_activity(D),
    ]
    made += [card_project(i, p) for i, p in enumerate(CFG["projects"][:4])]
    made += [card_button(i, l) for i, l in enumerate(CFG["links"][:7])]
    made.append(card_footer(D))
    keep = {os.path.basename(p) for p in made}
    for f in os.listdir(OUT):
        if f.endswith(".svg") and f not in keep:
            os.remove(os.path.join(OUT, f))
    flags = [k for k, v in D["sample"].items() if v]
    print(f"done: {len(made)} cards" + (f" (sample data used for: {', '.join(flags)})" if flags else ""))


if __name__ == "__main__":
    main()
