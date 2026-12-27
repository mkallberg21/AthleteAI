"""Build one director-facing PDF per sport.

The audience is the person who runs the program -- a club director, an
athletic director, a head coach with a budget -- not an engineer. So the
order is theirs: what their athletes do, what they get to see, what it
protects them from, and what it honestly cannot do yet.

Every count, share and drill name comes from sports.json, which is read out of
the shipped catalog. Nothing here is typed by hand except the prose.
"""
import base64, html, json, pathlib, subprocess, sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
from offdays import demo as demo_mod  # noqa: E402
from offdays import recognition  # noqa: E402

HERE = pathlib.Path(__file__).parent
#: The sandbox path by default; OFFDAYS_CHROME points it at any Chromium elsewhere.
CHROME = __import__("os").environ.get("OFFDAYS_CHROME", "/opt/pw-browsers/chromium-1194/chrome-linux/chrome")
_FONT_FILE = HERE / "fonts-inline.css"
if not _FONT_FILE.exists():
    raise SystemExit("run fetch_fonts.py first -- the faces must be inlined, "
                     "because Chromium renders these with no network")
FONTS = _FONT_FILE.read_text()

def e(s):
    """Escape. Nothing else.

    This used to promote the catalog's ASCII " -- " into an em dash, which is
    how the program pages ended up in a punctuation style nobody chose. The
    catalog now writes the aside as a comma at source, where the app reads it
    too, so there is nothing left to translate here.
    """
    return html.escape(str(s))


#: Preset keys are internal names. A director reads the ball, not the table.
COLOUR_WORDS = {
    "white": "white",
    "yellow": "hi-vis yellow",
    "orange": "orange",
    "optic": "optic yellow",
    "lime": "neon lime",
    "basketball": "standard orange",
    "volleyball": "the blue-and-yellow competition pattern",
}


#: Which lockup goes on which background, from the kit's asset index.
KIT = pathlib.Path(__file__).parent / "brandkit" / "OffDays-Brand-Kit"
LOCKUP_DARK = KIT / "logos" / "offdays-primary-on-dark-transparent.png"
LOCKUP_LIGHT = KIT / "logos" / "offdays-primary-on-light-transparent.png"
MARK = KIT / "icons" / "icon-mark-transparent-512.png"

#: Captures of the running coach dashboard, taken against the demo seed by
#: scripts/capture_dashboard.py. Real screenshots rather than a drawn mock:
#: a picture of a product a director has not seen yet is a promise, and the
#: honest version of that promise is the software itself.
SHOTS = pathlib.Path(__file__).parent / "shots"


def data_uri(path: pathlib.Path) -> str:
    kind = "svg+xml" if path.suffix == ".svg" else path.suffix.lstrip(".")
    return f"data:image/{kind};base64,{base64.b64encode(path.read_bytes()).decode()}"


def logo_block():
    """The primary lockup, or the wordmark if the kit is not installed.

    Sized in inches rather than pixels because the guidelines set a print
    minimum of 1.25in and the cover runs it at 1.9in. The source raster is
    1307px wide, so that lands around 690dpi -- comfortably inside native
    resolution, which matters because these assets do not scale past it.
    """
    if LOCKUP_DARK.exists():
        return (f'<img class="lockup" alt="OFFDAYS" src="{data_uri(LOCKUP_DARK)}">',
                True)
    return '<div class="wordmark">0FFDAYS</div>', False


CSS = """
@page { size: Letter; margin: 0.62in 0.6in 0.72in; }
@page :first { margin: 0 0 0.72in; }
* { box-sizing: border-box; }
/* OffDays design tokens, verbatim from the brand kit's tokens.css. */
:root {
  --blue:#008BFD; --blue-deep:#0063C4; --blue-wash:#E6F3FF;
  --ink:#0B1B2B; --slate:#4A5A6B; --mist:#E4E9EF;
  --paper:#F7F9FC; --court:#0A0A0B;
  --go:#12A150; --caution:#C77700; --stop:#C6362C;
  --go-wash:#E7F5EE; --caution-wash:#FBF0DF; --stop-wash:#FAEAE8;
  --radius:10px; --radius-lg:16px;
}
html { -webkit-print-color-adjust:exact; print-color-adjust:exact; }
body {
  margin:0; background:var(--paper); color:var(--ink);
  font-family:"Inter", system-ui, -apple-system, sans-serif;
  font-size:9.7pt; line-height:1.55;
}
/* Tabular figures on the numbers, and deliberately NOT on the body.
   Inter's tnum feature also swaps the hyphen for a tabular-width minus, so
   setting this document-wide put a visible gap inside every hyphenated word
   -- "off-hand" and "hi-vis" came out spaced. The guidelines ask for tabular
   figures on counts and load figures, which is what these are. */
.tile-n, .pos .top, .metric, td.name, .num { font-variant-numeric:tabular-nums; }
h1,h2,h3,h4,.tile-n,.claim q,.step h4,.pos h4,.wordmark {
  font-family:"Barlow Condensed", system-ui, sans-serif;
}
/* Restricted to claim codes and athlete identifiers by the guidelines, so it
   appears nowhere in these documents. Declared for anything added later. */
.code { font-family:"JetBrains Mono", ui-monospace, monospace; }

/* ---------- cover ---------- */
.cover { background:var(--court); color:#FFF; padding:0.7in 0.6in 0.34in;
  position:relative; overflow:hidden;
  /* Block flow with explicit spacing, not a flex column with auto margins:
     that distributed the spare height nicely on screen and then let the last
     child overflow the print box. Sized against the ordinary page box too --
     Chrome's print path does not apply the @page :first margins here, so the
     real budget is 11in less 0.62in and 0.72in, not 10.28in. */
  break-after:page; }
.cover::after { content:""; position:absolute; inset:0;
  background:linear-gradient(104deg,#008BFD 0%,#0063C4 48%,#0B1B2B 100%);
  opacity:.5;
  -webkit-mask-image:linear-gradient(112deg,transparent 30%,#000 108%);
          mask-image:linear-gradient(112deg,transparent 30%,#000 108%); }
.cover > * { position:relative; z-index:1; }
/* 1.9in against a 1.25in print minimum. The clear-space rule is the height of
   the mark on every side, which the cover padding and this margin satisfy. */
.lockup { width:1.9in; height:auto; display:block; margin:0 0.5in 0 0; }
.wordmark { font-weight:700; font-size:26pt; letter-spacing:-.02em;
  font-style:italic; color:#FFF; }
.cover-head { display:flex; justify-content:space-between; align-items:flex-start;
  border-bottom:1px solid rgba(255,255,255,.18); padding-bottom:16px; }
.cover-head .meta { text-align:right; font-size:8.2pt; color:#9FB4C8;
  line-height:1.7; letter-spacing:.04em; white-space:nowrap; }
.cover-head .meta strong { color:#FFF; font-weight:600; letter-spacing:.09em; }
.cover .kicker { font-size:9pt; letter-spacing:.19em; text-transform:uppercase;
  color:var(--blue); font-weight:600;
  font-family:"Barlow Condensed",sans-serif; }
.cover h1 { font-size:52pt; line-height:.92; margin:14px 0 0;
  letter-spacing:-.01em; font-weight:700; color:#FFF; text-transform:uppercase; }
.cover .thesis { font-size:13.4pt; line-height:1.42; color:#D7E3EE;
  margin:14px 0 0; max-width:6.4in; text-wrap:pretty; }
.tiles { display:grid; grid-template-columns:repeat(4,1fr); gap:9px;
  margin-top:28px; }
.tile { background:rgba(255,255,255,.06); border:1px solid rgba(255,255,255,.15);
  border-radius:var(--radius); padding:12px 13px 13px; }
.tile-n { font-size:27pt; font-weight:700; color:#FFF; line-height:.95;
  letter-spacing:-.01em; }
.tile-l { font-size:7.4pt; color:#9FB4C8; margin-top:6px; line-height:1.35;
  text-transform:uppercase; letter-spacing:.075em; font-weight:500; }
.claim { margin:0; padding:26px 0 20px; }
.claim q { quotes:none; display:block; font-size:34pt; font-weight:700;
  line-height:1.02; color:#FFF; max-width:6.6in; text-transform:uppercase;
  letter-spacing:-.005em; }
.claim q em { font-style:normal; color:var(--blue); }
.claim .sub { margin-top:12px; font-size:9.4pt; color:#9FB4C8; max-width:5.2in; }
.steps { padding-top:8px; display:grid; grid-template-columns:repeat(3,1fr);
  gap:16px; }
.step { border-top:2px solid var(--blue); padding-top:11px; }
.step .n { font-size:8pt; color:var(--blue); letter-spacing:.12em;
  font-weight:600; }
.step h4 { font-size:13pt; margin:4px 0 4px; color:#FFF; font-weight:600;
  text-transform:uppercase; letter-spacing:.005em; }
.step p { font-size:8.9pt; color:#A9BCCC; margin:0; line-height:1.45; }
.roster { margin-top:20px; padding-top:13px;
  border-top:1px solid rgba(255,255,255,.18); }
.roster .lbl { font-size:7.6pt; letter-spacing:.16em; text-transform:uppercase;
  color:#7E93A6; font-weight:600; }
.chips { margin-top:9px; }
.chip { display:inline-block; font-size:8.4pt; color:#DCE8F2;
  border:1px solid rgba(255,255,255,.24); border-radius:20px;
  padding:2.5px 11px; margin:0 5px 5px 0; font-weight:500; }
.cover-foot { margin-top:18px; padding-top:11px;
  border-top:1px solid rgba(255,255,255,.18); font-size:8.4pt;
  color:#7E93A6; }

/* ---------- structure ---------- */
section { margin:0 0 20px; }
/* Electric Blue is 3.4:1 on white and fails at body size, so every small blue
   element on light uses Blue Deep. Blue itself is kept for the cover (5.1:1
   on Court), rules and fills. */
.eyebrow { font-size:7.8pt; letter-spacing:.17em; text-transform:uppercase;
  color:var(--blue-deep); font-weight:600; margin:0 0 5px; }
h2 { font-size:25pt; letter-spacing:-.003em; margin:0 0 9px; font-weight:700;
  line-height:1.06; }
h3 { font-size:14pt; margin:16px 0 5px; font-weight:600; line-height:1.15;
  text-transform:uppercase; letter-spacing:.005em; }
p { margin:0 0 8px; }
.lead { font-size:11pt; line-height:1.5; color:var(--slate); }
.lead strong { color:var(--ink); font-weight:600; }
a { color:var(--blue-deep); }

.two { display:grid; grid-template-columns:1fr 1fr; gap:17px; }
.three { display:grid; grid-template-columns:repeat(3,1fr); gap:11px; }

.card { background:#FFF; border:1px solid var(--mist);
  border-radius:var(--radius); padding:13px 15px; }
.card h4 { margin:0 0 5px; font-size:12pt; font-weight:600;
  text-transform:uppercase; }
.card p { margin:0; font-size:9pt; color:var(--slate); }

.panel { border-radius:var(--radius-lg); padding:16px 18px; }
.panel.dark { background:var(--ink); color:#E8EFF6; }
.panel.dark h3 { color:#FFF; margin-top:0; }
.panel.dark p { color:#B4C4D2; }
.panel.dark strong { color:var(--blue); font-weight:600; }
.panel.gold { background:var(--caution-wash); border:1px solid #EBD5AE; }
.panel h3 { margin-top:0; }
.panel p:last-child { margin-bottom:0; }

table { width:100%; border-collapse:collapse; font-size:8.7pt; }
th { text-align:left; font-size:7.4pt; text-transform:uppercase;
  letter-spacing:.09em; color:var(--slate); font-weight:600;
  padding:0 8px 5px 0; border-bottom:1.5px solid var(--ink); }
td { padding:6px 8px 6px 0; border-bottom:1px solid var(--mist);
  vertical-align:top; }
tr { break-inside:avoid; }
thead { display:table-header-group; }
td.name { font-weight:600; white-space:nowrap; }
td.desc { color:var(--slate); }
.metric { font-size:8pt; color:var(--blue-deep); white-space:nowrap;
  font-weight:500; }
tr.gen td.name { font-weight:400; color:var(--slate); }

/* The movement itself, as keyframes. Sized so a two-frame strip is about an
   inch across -- big enough that a knee bend is legible, small enough that
   the description beside it is still the widest thing in the row. */
td.figcell { padding-right:10px; }
.fig { line-height:0; }
.fig svg { width:100%; height:auto; display:block; }
.fig.f1 svg { max-width:0.60in; }
.fig.f2 svg { max-width:1.20in; }
.fig.f3 svg { max-width:1.48in; }
.fig.f4 svg { max-width:1.66in; }
.fig.none { font-size:7.4pt; color:var(--slate); font-style:italic;
  line-height:1.3; }

.pill { display:inline-block; font-size:7pt; font-weight:600; padding:2px 7px;
  border-radius:20px; letter-spacing:.05em; text-transform:uppercase;
  white-space:nowrap; }
.p-power { background:var(--blue-wash); color:var(--blue-deep); }
.p-quickness { background:var(--caution-wash); color:var(--caution); }
.p-strength { background:var(--mist); color:var(--ink); }
.p-endurance { background:var(--go-wash); color:var(--go); }
.p-skill { background:#EEF1F5; color:var(--slate); }

.pos { border-left:3px solid var(--blue); padding:2px 0 2px 12px;
  margin-bottom:11px; break-inside:avoid; }
.pos h4 { margin:0 0 2px; font-size:13pt; font-weight:600;
  text-transform:uppercase; }
.pos .focus { font-size:9.1pt; color:var(--slate); margin:0 0 4px; }
.pos .top { font-size:8pt; color:var(--slate); font-weight:500; }

ul { margin:0 0 8px; padding-left:17px; }
li { margin-bottom:4px; }
.check { list-style:none; padding-left:0; }
.check li { padding-left:19px; position:relative; }
.check li::before { content:""; position:absolute; left:2px; top:.42em;
  width:8px; height:8px; border-radius:2px; background:var(--go); }
.cross li::before { background:var(--stop); }

.rule { height:1px; background:var(--mist); margin:17px 0; border:0; }
.break { break-before:page; }
.avoid { break-inside:avoid; }
figure.shot { margin:14px 0 0; break-inside:avoid; }
figure.shot img { width:100%; border-radius:var(--radius);
  border:1px solid var(--mist); display:block; }
figure.shot.half img { max-width:100%; }
/* The nudge list and the recognition panel sit side by side: each is a tall
   phone-width card, and stacked they each took a page of their own. */
.shotpair { display:grid; grid-template-columns:1fr 1fr; gap:16px; align-items:start; break-inside:avoid; }
.shotpair figure.shot img { max-height:4.3in; object-fit:cover; object-position:top; }
figure.shot figcaption { font-size:8.6pt; color:var(--slate); margin-top:7px;
  max-width:6.1in; line-height:1.45; }
footer { margin-top:20px; padding-top:9px; border-top:1px solid var(--mist);
  font-size:7.9pt; color:var(--slate); display:flex;
  justify-content:space-between; }
"""


def tile(n, label):
    return f'<div class="tile"><div class="tile-n">{e(n)}</div>' \
           f'<div class="tile-l">{e(label)}</div></div>'


def drill_rows(rows, general=False):
    out = []
    for r in rows:
        cls = ' class="gen"' if general else ""
        ball = ""
        if r["uses_ball"]:
            ball = ' <span class="metric">· ball</span>'
        # The keyframes, inline. A page cannot animate, so the strip does the
        # work the loop does on a phone: a single frame of a squat is a
        # photograph of somebody standing up.
        if demo_mod.has_demo(r["key"]):
            n = len(demo_mod.DEMOS[r["key"]].frames)
            fig = (f'<div class="fig f{min(n, 4)}">'
                   f'{demo_mod.filmstrip(r["key"])}</div>')
        else:
            fig = '<div class="fig none">on film</div>'
        out.append(
            f'<tr{cls}><td class="figcell">{fig}</td>'
            f'<td class="name">{e(r["name"])}</td>'
            f'<td><span class="pill p-{r["stimulus"].lower()}">{e(r["stimulus"])}</span></td>'
            f'<td class="metric">{e(r["metric"])}{ball}</td>'
            f'<td class="desc">{e(r["description"])}</td></tr>')
    return "\n".join(out)


def top_line(position):
    """The handful of drills that dominate a position's week."""
    return " · ".join(f'{t["name"]} {t["share"]}%' for t in position["top"])


def page(data, copy, logo, has_logo):
    d = data
    thesis, reality, worry, sport_work = copy
    label = d["label"]
    n_pos = len(d["positions"])
    own, gen = d["own_drills"], d["general_drills"]

    positions = "\n".join(
        f'<div class="pos"><h4>{e(p["label"])}</h4>'
        f'<p class="focus">{e(p["focus"])}</p>'
        f'<p class="top">{e(top_line(p))}</p>'
        f'</div>' for p in d["positions"])

    mix = sorted(d["stimulus_mix"].items(), key=lambda kv: -kv[1])
    total = sum(v for _, v in mix) or 1
    mix_html = " ".join(
        f'<span class="pill p-{k.lower()}">{e(k)} {round(v/total*100)}%</span>'
        for k, v in mix)

    seasons = ", ".join(s.title() for s in d["seasons"]) or "Year round"
    ball_note = ""
    if d["ball_sport"]:
        # Preserve catalog order: the first colour is the common ball.
        seen, cols = set(), []
        for r in own:
            if not r["uses_ball"]:
                continue
            for c in r["ball_colours"]:
                if c not in seen:
                    seen.add(c)
                    cols.append(COLOUR_WORDS.get(c, c))
        listed = cols[0] if len(cols) == 1 else \
            f'{", ".join(cols[:-1])} and {cols[-1]}'
        ball_note = (
            f'<p>Ball drills find the ball by color, size and motion at once, '
            f'and the size is checked against the athlete\'s own body, so '
            f'something orange in the background is not a ball. This sport is '
            f'set up for {e(listed)}. If an athlete owns something else, they '
            f'can show the app their ball and it learns the color in two '
            f'seconds.</p>'
            + ('<p>In this sport the ball is optional. The repetitions are '
               'counted from the athlete\'s own movement, and the ball is used '
               'to corroborate them when the camera can see it, so a drill '
               'still counts on a dark evening.</p>'
               if d["ball_optional"] else ''))

    # The real range, not the minimum. Six is true of the hundred-day
    # milestone and would undersell the ones an athlete actually meets; the
    # largest alone would oversell the rare one.
    _pools = sorted(len(m.bodies) for m in recognition.MILESTONES)
    wordings = (f"{_pools[0]} to {_pools[-1]}" if _pools[0] != _pools[-1]
                else str(_pools[0]))
    # A sport's own dashboard (seeded with that sport's drills) when it has been
    # captured, so a dance director does not read about another sport's drill.
    sport_shots = SHOTS / d["sport"]
    shots = sport_shots if (sport_shots / "dashboard.png").exists() else SHOTS
    shot_top = data_uri(shots / "dashboard.png")
    shot_nudge = data_uri(shots / "nudge.png")
    shot_recog = data_uri(shots / "recognition.png")
    chips = "".join(f'<span class="chip">{e(p["label"])}</span>'
                    for p in d["positions"])
    # Five sports here have no skill drills at all, and that is the product's
    # position rather than a hole: gymnastics, cheer, dance, track and cross
    # country are supported as conditioning only. Saying "0 drills specific to
    # dance" would read as a gap, so those pages say what is actually true.
    if own:
        borrowed = d["borrowed_from"]
        share = ""
        if borrowed:
            share = (f' Some are shared with {e(", ".join(b.title() for b in borrowed))}, '
                     f'because the movement is the same one.')
        lead = (f'{len(own)} skill drills for {label.lower()}, plus {len(gen)} '
                f'from the shared athleticism library.{share} Each is counted by '
                f'a rule written for that movement, not a general-purpose model '
                f'guessing.')
        skill_table = (
            '<table style="margin-top:11px"><thead><tr>'
            '<th style="width:16%">Movement</th><th style="width:18%">Drill</th>'
            '<th style="width:11%">Trains</th>'
            '<th style="width:14%">Counted as</th><th>What it is</th>'
            f'</tr></thead><tbody>{drill_rows(own)}</tbody></table>')
        athletic_heading = "From the shared athleticism library"
    else:
        lead = (f'{label} is supported as conditioning, and only as '
                f'conditioning. There are no {label.lower()}-specific skill '
                f'drills in this product and there will not be: the useful work '
                f'between sessions is strength, power and endurance, and the '
                f'skill itself belongs in a coached session. All {len(gen)} '
                f'drills below come from the shared athleticism library.')
        skill_table = ""
        athletic_heading = f"The {len(gen)} drills a {label.lower()} plan draws on"

    return f"""<!doctype html><html><head><meta charset="utf-8">
<title>0FFDAYS {e(label)}</title><style>{FONTS}{CSS}</style></head><body>

<div class="cover">
  <div class="cover-head">
    {logo}
    <div class="meta">FOR THE DIRECTOR OF<br><strong>{e(label.upper())}</strong><br>{e(seasons)} season</div>
  </div>
  <div style="margin-top:34px" class="kicker">Off-day training, on the record</div>
  <h1>{e(label)}</h1>
  <p class="thesis">{thesis}</p>
  <div class="tiles">
    {tile(len(own) + len(gen), "drills available")}
    {tile(n_pos, "position plans")}
    {tile(f'{d["explosive_min"]}%' if d["explosive_min"] == d["explosive_max"] else f'{d["explosive_min"]} to {d["explosive_max"]}%', "explosive share of a plan")}
    {tile(d["film_topics"], "film topics ready")}
  </div>
  <div class="claim">
    <q>Coaches see data.<br><em>The camera never records.</em></q>
    <p class="sub">Not as a promise. No video or photo of an athlete is ever
    made, there is no way for an athlete to send one, and the build fails if
    anyone adds one.</p>
  </div>
  <div class="steps">
    <div class="step"><div class="n">01</div><h4>They prop up a phone</h4>
      <p>Against a water bottle, a fence, anything. Any angle. No mount, no
      wearable, no second person.</p></div>
    <div class="step"><div class="n">02</div><h4>The phone does the counting</h4>
      <p>Pose analysis runs live in the browser, on their device, as they move.
      The camera never records: no video or photo is made, saved or sent.</p></div>
    <div class="step"><div class="n">03</div><h4>You get the number</h4>
      <p>Repetitions, range of motion, which hand. Enough to coach from, and
      nothing you would have to defend to a parent.</p></div>
  </div>
  <div class="roster">
    <div class="lbl">Plans written for</div>
    <div class="chips">{chips}</div>
  </div>
  <div class="cover-foot">
    Every figure on this page is read straight out of the product's own drill
    catalog. Nothing here is a projection.
  </div>
</div>

<div>

<section>
  <p class="eyebrow">The problem you already have</p>
  <h2>Your athletes train on their own. You have no idea whether it happened.</h2>
  <p class="lead">{reality}</p>
  <p>Every program runs on the same broken instrument: <strong>you ask, and they
  tell you.</strong> The honest kids under-report, the confident ones round up, and
  the ones quietly doing nothing are indistinguishable from the ones grinding in a
  garage. You cannot coach what you cannot see, and you certainly cannot protect
  an athlete whose real workload is a rumour.</p>
  <p>0FFDAYS turns a phone into the instrument. An athlete props it against a
  water bottle, does the drill, and the app counts the repetitions as they
  happen, the way a coach standing there would, except it never gets bored and
  never rounds up.</p>
</section>

<section class="avoid">
  <div class="panel dark">
    <h3>The part that matters to whoever signs your policies</h3>
    <p><strong>The camera never records.</strong> Pose analysis runs live in the
    browser on the athlete's own device. What reaches our servers is a number of
    repetitions and a timestamp. No video or photo is made, no clip stored anywhere, no
    footage of a minor sitting in anyone's cloud, and nothing for you or us to
    lose.</p>
    <p style="margin-top:8px">This is not a policy we promise to keep. Nothing in
    the product records an athlete, no route accepts an athlete's video, and a
    test suite fails the build if anybody ever adds one. The only video in the
    app is film a coach chooses for the team. <strong>Coaches see data. The
    camera never records.</strong></p>
  </div>
</section>

<section class="two avoid">
  <div>
    <h3>What you get to see</h3>
    <ul class="check">
      <li>Who actually trained this week, and how much</li>
      <li>Which positions are keeping up and which have gone quiet</li>
      <li>An athlete whose workload jumped sharply, before it becomes an injury</li>
      <li>A pre-practice view of who arrives fresh and who arrives cooked</li>
      <li>Exports for evaluations, at season end, in a format you keep</li>
    </ul>
  </div>
  <div>
    <h3>What nobody gets to see</h3>
    <ul class="check cross">
      <li>Any video of any athlete, ever</li>
      <li>A ranking of children by who looks best doing a drill</li>
      <li>Anything about how a body looks, in any sport</li>
      <li>An athlete's data after they leave your program</li>
    </ul>
  </div>
</section>

<section class="break">
  <p class="eyebrow">The library</p>
  <h2>What a {e(label.lower())} athlete actually does</h2>
  <p class="lead">{lead}</p>
  {ball_note}
  {skill_table}
  <h3>{athletic_heading}</h3>
  <p style="font-size:9.2pt;color:var(--ink-soft);margin-bottom:8px">Speed,
  power and strength work is not sport-specific, so it is built once and
  weighted differently for every position. Every plan in this product carries a floor
  of explosive work, the thing that makes an athlete faster rather than just
  better at their sport.</p>
  <table>
    <thead><tr><th style="width:16%">Movement</th><th style="width:18%">Drill</th><th style="width:11%">Trains</th>
    <th style="width:14%">Counted as</th><th>What it is</th></tr></thead>
    <tbody>{drill_rows(gen, True)}</tbody>
  </table>
  <p style="margin-top:11px;font-size:9pt">Across every {e(label.lower())}
  plan: {mix_html}</p>
</section>

<section class="break">
  <p class="eyebrow">Position plans</p>
  <h2>A {e(label.lower())} plan is not one plan</h2>
  <p class="lead">Each position gets its own weighting, written separately rather
  than generated from a template. The percentages are the share of that
  position's week given to each drill.</p>
  <div style="margin-top:13px">{positions}</div>
</section>

<section class="avoid">
  <p class="eyebrow">The safeguards</p>
  <h2>Built to be put down</h2>
  <p class="lead">The thing that worries a {e(label.lower())} director most is
  {worry}. A product that rewards volume without limit makes that worse. This one
  is counter-weighted on purpose.</p>
  <div class="three" style="margin-top:12px">
    <div class="card"><h4>Caps, not multipliers</h4>
    <p>Every drill has a daily ceiling and diminishing returns before it. Doing
    four hundred reps is worth barely more than two hundred, and the app says so.</p></div>
    <div class="card"><h4>Rest is scored</h4>
    <p>Streaks survive a rest day. An athlete who trains seven days a week gets a
    warning, not a badge.</p></div>
    <div class="card"><h4>Load advisories</h4>
    <p>A sharp jump in weekly workload raises a flag to the coach. It is the pattern
    that precedes most overuse injuries.</p></div>
  </div>
  <div class="panel gold" style="margin-top:12px">
    <h3>The throwing ceiling</h3>
    <p>For any sport that throws, the app tracks a daily throw count against an
    age-based ceiling of 60 throws at eight years old, rising to 150 at eighteen,
    and stops paying beyond it. This is the number no league counts, because
    pitch counts only count games.</p>
  </div>
</section>

<section class="break">
  <p class="eyebrow">The coach's view</p>
  <h2>What you see on a Monday morning</h2>
  <p class="lead">One screen, and the first thing on it is who to talk to
  today. Not a wall of charts to interpret, because the dashboard does the reading
  and hands you names.</p>
  <figure class="shot"><img src="{shot_top}" alt="The coach dashboard">
  <figcaption>The real screen, filled with made-up demonstration data for this
  sport. There is no video of athletes anywhere on it, because the camera never
  records.</figcaption></figure>
  <p>Note what the top of that screen is. Not a leaderboard: <strong>Before
  practice</strong>, the few things worth knowing before practice
  starts, such as who has not checked in on this week's assignment or whose
  workload jumped, and <strong>Needs your attention</strong>, the athletes who
  have gone quiet. The headline numbers sit beside them, where numbers belong.</p>
</section>

<section class="break">
  <p class="eyebrow">Messages that go out on their own</p>
  <h2>Someone notices, on the day, without you having to be there</h2>
  <p class="lead">A child who does {e(sport_work)} on a Tuesday evening
  currently gets a number on a dashboard you might open on Friday.
  What they wanted was for somebody to notice. Two automatic messages close
  that gap, and both are written by you, once, in advance.</p>

  <div class="two" style="margin-top:14px">
    <div>
      <h3>When they put the work in</h3>
      <p>Six moments trigger a message: their first ever session, then three,
      five, ten, thirty and a hundred days in a row.</p>
      <p><strong>No two athletes get the same sentence.</strong> Every
      milestone holds {e(wordings)} different wordings, and the same one is
      never sent twice inside a month. The first thing two children do is
      hold their phones side by side, and "your coach noticed" survives
      exactly as long as that comparison does.</p>
      <p><strong>It comes from you, by name.</strong> "Coach Rivera noticed"
      lands; "the system detected" does not. You write the words once, one
      per paragraph and as many as you like, and they arrive at the moment they
      mean something.</p>
      <p><strong>It fires once per streak, not once per day.</strong> Ten days
      is worth saying something about. Saying it again on day eleven is how a
      child learns to ignore the app. Break a streak and rebuild it and they
      are congratulated again, in words they have not had before.</p>
      <p>A senior name can be reserved for the long streaks only, so a note
      from your director of player development still means something when it
      arrives.</p>
    </div>
    <div>
      <h3>When they go quiet</h3>
      <p>An athlete who has not trained for over a week gets one message,
      <em>"Your team is still putting in work. It's been over 7 days. Ten
      minutes counts."</em></p>
      <p><strong>Weekly, never daily.</strong> A long absence produces one
      nudge a week, not seven. And a booked holiday produces none at all:
      nudging a family through a holiday they told you about is how the app
      gets deleted.</p>
      <p>Assignments get exactly two reminders: one with two days left and
      one on the day. Anything more trains people to ignore the app.</p>
      <p><strong>You get told too, but only when it is worth acting on.</strong>
      If under a third of the squad has finished an assignment by its halfway
      point, that comes to you while there is still time to change it.</p>
    </div>
  </div>

  <div class="shotpair">
  <figure class="shot half"><img src="{shot_nudge}" alt="The nudge list">
  <figcaption>One tap opens the list: who has gone quiet and for how long, with a
  single button to message them. The same list flags an athlete who needs a rest
  day, because training too much and training too little both deserve a
  word.</figcaption></figure>

  <figure class="shot half"><img src="{shot_recog}" alt="Recognition settings">
  <figcaption>Every milestone ships with wordings you are meant to replace,
  one per paragraph. The defaults are deliberately plain, so a coach reading
  them thinks "I would say that differently", which is the point. The count
  beside each box is checked against your squad, so if you have more athletes
  than ways of saying it, the screen tells you rather than two parents finding
  out in a parking lot.</figcaption></figure>
  </div>
</section>

<footer>
  <span>0FFDAYS · {e(label)} · for program directors</span>
  <span>Counts only. The camera never records.</span>
</footer>
</div>
</body></html>"""


#: The catalog keeps some British spellings in position names and drill text.
#: The documents are American, so the visible text is mapped here, outside
#: <style> (the inlined fonts are base64 and must not be touched).
AMERICAN = {"Centres": "Centers", "Centre": "Center", "centre": "center", "Defence": "Defense",
            "defence": "defense", "colours": "colors", "colour": "color", "Colour": "Color",
            "travelling": "traveling", "travelled": "traveled", "practise": "practice",
            "car parks": "parking lots", "car park": "parking lot"}


def american(doc: str) -> str:
    import re as _re
    parts = _re.split(r"(<style[\s\S]*?</style>)", doc)
    for i in range(0, len(parts), 2):
        for uk, us in AMERICAN.items():
            parts[i] = _re.sub(rf"\b{uk}\b", us, parts[i])
    return "".join(parts)


def main():
    sys.path.insert(0, str(HERE))
    from sportcopy import SPORT
    data = json.loads((HERE / "sports.json").read_text())
    logo, has_logo = logo_block()
    out = HERE / "out"
    out.mkdir(exist_ok=True)
    built = []
    for key, d in sorted(data.items()):
        if key not in SPORT:
            print(f"  !! no copy for {key}")
            continue
        src = out / f"{key}-build.html"
        src.write_text(american(page(d, SPORT[key], logo, has_logo)))
        pdf = out / f"0FFDAYS-{key.replace('_','-')}-program.pdf"
        subprocess.run([
            CHROME, "--headless", "--disable-gpu", "--no-sandbox",
            "--no-pdf-header-footer", f"--print-to-pdf={pdf}",
            "--virtual-time-budget=12000", src.as_uri()],
            check=True, capture_output=True)
        built.append((d["label"], pdf))
    print(f"logo: {'user file' if has_logo else 'wordmark fallback'}")
    for label, pdf in built:
        from pypdf import PdfReader
        print(f"  {label:22} {len(PdfReader(pdf).pages)}pp  "
              f"{pdf.stat().st_size//1024}KB")


if __name__ == "__main__":
    main()
