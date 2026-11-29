"""The review page: the plan coloured by confidence and the list of what an engineer must check.

One self-contained HTML file: images are embedded, there is no script and no outside link.
# ponytail: crops are static pictures. Upgrade if SECO wants it: link each item to its element
# in a 3D viewer through the IFC id shown next to it.
"""

import base64
import html
import json
import io
import math
from collections import Counter
from datetime import date
from pathlib import Path
from urllib.parse import quote

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.collections import LineCollection

from . import config
from .schema import level
from .viewer import fonts_css

FAVICON = '<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns=\'http%3A//www.w3.org/2000/svg\' viewBox=\'0 0 32 32\'%3E%3Crect width=\'32\' height=\'32\' rx=\'8\' fill=\'%230171b9\'/%3E%3Cg stroke=\'%23fff\' stroke-width=\'1.8\' stroke-linejoin=\'round\'%3E%3Cpath d=\'M8 11 L16 7 L24 11 L16 15 Z\' fill=\'%23fff\'/%3E%3Cpath d=\'M8 11 V20 L16 24 V15 Z\' fill=\'%23fff\' fill-opacity=\'.55\'/%3E%3Cpath d=\'M16 15 V24 L24 20 V11 Z\' fill=\'%23fff\' fill-opacity=\'.25\'/%3E%3C/g%3E%3C/svg%3E">'  # the dxf2ifc mark, as the browser tab icon

HEX = {name: "#%02x%02x%02x" % tuple(round(c * 255) for c in rgb) for name, rgb in config.CONFIDENCE_COLOURS.items()}
NOT_MODELLED = ["Curved walls", "Beams", "Ramps", "Roofs", "Furniture not drawn as a named block",
                "Anything shown only on sections or elevations (true heights, level changes)"]


LOW_REASONS = {
    "single_line": "wall drawn as a single line; its thickness is a nominal value",
    "door_stub": "door with no wall beside it; a short thin wall was added to hold it",
    "enclosed_region": "closed space with no room label",
    "gap_only": "gap in a wall with no door tag or symbol",
    "flood_fill": "room area is far from the area printed on the plan",
}


def _strip(axis, thickness):
    (x1, y1), (x2, y2) = axis
    length = math.hypot(x2 - x1, y2 - y1) or 1.0
    nx, ny = -(y2 - y1) / length * thickness / 2, (x2 - x1) / length * thickness / 2
    return [(x1 + nx, y1 + ny), (x2 + nx, y2 + ny), (x2 - nx, y2 - ny), (x1 - nx, y1 - ny)]


def _boxes(plan) -> dict:
    """Bounding box (xmin, ymin, xmax, ymax) of every element that has a place on the plan."""
    boxes = {}
    walls = {w["id"]: w for w in plan["walls"]}
    for wall in plan["walls"]:
        xs, ys = zip(*_strip(wall["axis"], wall["thickness_m"]))
        boxes[wall["id"]] = (min(xs), min(ys), max(xs), max(ys))
    for opening in plan["openings"]:
        (x, y), half = opening["center"], opening["width_m"] / 2
        boxes[opening["id"]] = (x - half, y - half, x + half, y + half)
    for room in plan["rooms"]:
        xs, ys = zip(*room["polygon"])
        boxes[room["id"]] = (min(xs), min(ys), max(xs), max(ys))
    return boxes


def _extent(plan):
    points = [p for w in plan["walls"] for p in w["axis"]] + [p for r in plan["rooms"] for p in r["polygon"]]
    points = points or plan["slab"]["outline"]
    xs, ys = zip(*points)
    return (min(xs), min(ys), max(xs), max(ys))


def plan_image(plan, drawing=None, bbox=None, size=1500, highlight=None, _lines=None, bounds=None, neutral=False) -> bytes:
    """PNG of the plan. bbox crops to one place (a margin is added); highlight outlines one element.
    neutral: drawing colours (dark walls, light rooms) instead of confidence colours.
    bounds: a list that receives [xmin, ymin, xmax, ymax] of the picture in plan metres (the 3D view maps elements onto it)."""
    x1, y1, x2, y2 = bbox or _extent(plan)
    pad = config.REVIEW_CROP_MARGIN if bbox else config.REVIEW_PLAN_MARGIN
    x1, y1, x2, y2 = x1 - pad, y1 - pad, x2 + pad, y2 + pad
    width, height = max(x2 - x1, 0.1), max(y2 - y1, 0.1)
    scale = size / 100 / max(width, height)
    fig, ax = plt.subplots(figsize=(max(width * scale, 2), max(height * scale, 2)))

    lines = _lines if _lines is not None else _line_array(drawing)
    if len(lines):
        mid_x, mid_y = (lines[:, 0] + lines[:, 2]) / 2, (lines[:, 1] + lines[:, 3]) / 2
        near = lines[(mid_x > x1 - 2) & (mid_x < x2 + 2) & (mid_y > y1 - 2) & (mid_y < y2 + 2)]
        ax.add_collection(LineCollection(near.reshape(-1, 2, 2), colors="#b8b8b8", linewidths=0.4 if bbox else 0.25))

    def seen(xs, ys):  # drawing what is outside the view is what makes crops slow
        return max(xs) >= x1 and min(xs) <= x2 and max(ys) >= y1 and min(ys) <= y2

    small = max(7, min(16, 240 / max(width, height))) if not bbox else 7  # readable on small plans, not crowded on big ones
    for room in plan["rooms"]:
        xs, ys = zip(*room["polygon"])
        if not seen(xs, ys):
            continue
        ax.fill(xs, ys, color="#cfe3f3" if neutral else HEX[level(room["confidence"])], alpha=0.5 if neutral else 0.25, linewidth=0)
        if not room["name"].startswith("Unnamed") or bbox:
            ax.text(sum(xs) / len(xs), sum(ys) / len(ys), f"{room['name'][:28]}\n{room['area_m2']:.1f} m2",
                    fontsize=small, ha="center", va="center", clip_on=True)
    walls = {w["id"]: w for w in plan["walls"]}
    for wall in plan["walls"]:
        xs, ys = zip(*_strip(wall["axis"], max(wall["thickness_m"], 0.08)))
        if not seen(xs, ys):
            continue
        ax.fill(xs, ys, color="#33414f" if neutral else HEX[level(wall["confidence"])], linewidth=0)
    for opening in plan["openings"]:
        wall = walls[opening["wall_id"]]
        (ax1, ay1), (ax2, ay2) = wall["axis"]
        length = math.hypot(ax2 - ax1, ay2 - ay1) or 1.0
        ux, uy, half = (ax2 - ax1) / length, (ay2 - ay1) / length, opening["width_m"] / 2
        cx, cy = opening["center"]
        if not seen((cx - half, cx + half), (cy - half, cy + half)):
            continue
        span =[[cx - ux * half, cy - uy * half], [cx + ux * half, cy + uy * half]]
        xs, ys = zip(*_strip(span, wall["thickness_m"] + 0.12))
        ax.fill(xs, ys, facecolor="white", edgecolor="black", linewidth=1.0)
        if bbox and opening["tag"]:
            ax.text(cx, cy, opening["tag"], fontsize=7, ha="center", va="center", clip_on=True)
    if highlight:
        hx1, hy1, hx2, hy2 = highlight
        ax.plot([hx1, hx2, hx2, hx1, hx1], [hy1, hy1, hy2, hy2, hy1], color="#1144cc", linewidth=1.6, linestyle="--")

    ax.margins(0)
    ax.dataLim.set_points(np.array([[x1, y1], [x2, y2]], float))  # the view to show; fixed limits plus "datalim" would warn on every plan
    ax.autoscale_view()
    ax.set_aspect("equal", adjustable="datalim")  # the axes fill the picture, so its edges are exactly the limits
    ax.axis("off")
    fig.subplots_adjust(0, 0, 1, 1)
    buffer = io.BytesIO()
    fig.savefig(buffer, format="png", dpi=100, facecolor="white")
    if bounds is not None:
        (bx1, bx2), (by1, by2) = ax.get_xlim(), ax.get_ylim()
        bounds[:] = [round(bx1, 3), round(by1, 3), round(bx2, 3), round(by2, 3)]
    plt.close(fig)
    return buffer.getvalue()


def _line_array(drawing):
    if drawing is None or not drawing.segments:
        return np.empty((0, 4))
    return np.array([(s.x1, s.y1, s.x2, s.y2) for s in drawing.segments])


def _ifc_ids(ifc_path, source_file) -> dict:
    """Plan element id -> IFC GlobalId. A door wins over the opening it fills; a bare opening (a gap) keeps its own
    id, and the 3D view draws it as a see-through box."""
    if not ifc_path:
        return {}
    import ifcopenshell
    import ifcopenshell.util.element as element

    ids = {}
    model = ifcopenshell.open(str(ifc_path))  # keep it alive: its entities die with it
    for product in model.by_type("IfcProduct"):
        trust = element.get_pset(product, "SECO_Trust") or {}
        if trust.get("SourceFile") == source_file and trust.get("ElementId"):
            if trust["ElementId"] not in ids or not product.is_a("IfcOpeningElement"):
                ids[trust["ElementId"]] = product.GlobalId
    return ids


def review_list(plan) -> list[dict]:
    """Flags an engineer should look at, least sure first; low-confidence elements nobody flagged are added."""
    elements = {e["id"]: e for kind in ("walls", "openings", "rooms") for e in plan[kind]}
    review = [f for f in plan["flags"] if f["severity"] == "review"]
    flagged = {f["element_id"] for f in review}
    for element in elements.values():
        if element["confidence"] < config.CONF_MEDIUM and element["id"] not in flagged:
            review.append({"element_id": element["id"], "severity": "review",
                           "reason": LOW_REASONS.get(element["rule"], f"low confidence ({element['rule']})")})
    review.sort(key=lambda f: elements[f["element_id"]]["confidence"] if f["element_id"] in elements else -1.0)
    return review


# Drawing-wide flags that are about every element of a type: the 3D view asks about them on those elements.
TYPE_FLAGS = (("stairs are modelled", "IfcStair"), ("fire-safety symbols", "IfcBuildingElementProxy"),
              ("door height is a default", "IfcDoor"), ("columns are modelled", "IfcColumn"),
              ("furniture and fittings are placed", ("IfcFurnishingElement", "IfcFlowTerminal", "IfcTransportElement")), ("window sill", "IfcWindow"))


def viewer_notes(plan, ifc_path) -> tuple[dict, list]:
    """What to check, for the 3D view: {IFC GlobalId: [reasons]} per element, and things that are not in the model
    at all (a door tag with no opening, a room that did not close), grouped: "Room not closed (6): a; b; ..."."""
    import ifcopenshell

    ids, notes, missing = _ifc_ids(ifc_path, plan["source"]["file"]), {}, {}
    model = ifcopenshell.open(str(ifc_path))
    add = lambda gid, reason: notes.setdefault(gid, []).append(reason)
    for flag in review_list(plan):
        reason, eid = flag["reason"][:1].upper() + flag["reason"][1:], flag["element_id"]
        kind = next((t for words, t in TYPE_FLAGS if words in flag["reason"]), None)
        if eid in ("storey", "slab") or (eid == "file" and "drawn as a single line" in reason):
            continue  # storey and slab values: one question below; single-line walls are asked wall by wall
        if kind:
            for product in (p for k in (kind if isinstance(kind, tuple) else (kind,)) for p in model.by_type(k)):
                add(product.GlobalId, reason)
        elif eid in ids:
            add(ids[eid], reason)
        else:
            head, _, tail = reason.partition(": ")
            missing.setdefault(head, []).append(tail.replace(" ()", ""))
    slab = next((ids[s] for s in ("slab",) if s in ids), None) or next((p.GlobalId for p in model.by_type("IfcSlab")), None)
    if slab:
        add(slab, "Values assumed for the whole storey: " + "; ".join(
            f"{what} {value} ({why.rstrip('.')})" for what, value, why in _defaults(plan)[:3]))
    general = [f"{head} ({len(tails)}): " + "; ".join(t for t in tails[:8] if t) + ("; …" if len(tails) > 8 else "")
               if any(tails) else head for head, tails in missing.items()]
    return notes, general


def _img(png: bytes, alt: str) -> str:
    return f'<img alt="{html.escape(alt)}" src="data:image/png;base64,{base64.b64encode(png).decode("ascii")}">'


def _defaults(plan) -> list[tuple[str, str, str]]:
    storey, slab = plan["storey"], plan["slab"]
    reasons = [f["reason"] for f in plan["flags"]]
    rows = [("Storey height", f"{storey['height_m']:.2f} m",
             "Storey height was not found on the drawing. A default was used." if storey["height_source"] == "default"
             else "Given when the tool was run."),
            ("Storey elevation", f"{storey['elevation_m']:+.2f} m",
             next((r for r in reasons if r.startswith(("storey elevation", "no level text"))), "Given when the tool was run.")),
            ("Slab thickness", f"{slab['thickness_m']:.2f} m", "Not shown on a plan. A default was used.")]
    door_note = next((r for r in reasons if r.startswith("door height is a default")), None)
    if door_note:
        rows.append(("Door height", f"{config.DEFAULT_DOOR_HEIGHT:.2f} m",
                     "Not found next to the door. Default used for "
                     + (door_note.split(" for ", 1)[1] if " for " in door_note else "some doors") + "."))
    if any(r.startswith("window sill") for r in reasons):
        rows.append(("Window sill and height", f"{config.DEFAULT_WINDOW_SILL:.2f} m / {config.DEFAULT_WINDOW_HEIGHT:.2f} m",
                     "Not shown on a plan. Defaults were used."))
    return rows


FEEDBACK = r"""<h2 id='send' data-i18n='notesH'>Review notes (optional)</h2>
<p class='meta' data-i18n='notesP'>Marks and comments are kept in this browser while you work. Save them as a file when you want a record of the review.</p>
<form id='feedback'>
<div class='grid2'><label><span data-i18n='name'>Name or initials</span><input name='name' autocomplete='name'></label>
<label><span data-i18n='role'>Role</span><select name='role'><option value='Structural engineer' data-i18n='rStruct'>Structural engineer</option>
<option value='MEP engineer' data-i18n='rMep'>MEP engineer</option><option value='Architect' data-i18n='rArch'>Architect</option>
<option value='BIM modeller' data-i18n='rBim'>BIM modeller</option><option value='Other' data-i18n='rOther'>Other</option></select></label></div>
<label><span data-i18n='general'>General notes on this model</span><textarea name='remarks' rows='4'></textarea></label>
<p class='actions'><button type='submit' class='primary' id='go' data-i18n='saveJson'>Save notes (.json)</button>
<button type='button' id='txt' data-i18n='saveTxt'>Save as text (.txt)</button></p>
<p id='sent' role='status'></p></form>
<div id='progress' role='status'><span id='count'></span> <span id='autosave'></span> <a href='#send' data-i18n='notesH'>Review notes (optional)</a></div>
<script>
const FILE = __FILE__, LOCAL = location.protocol === 'file:';
const KEY = 'dxf2ifc:' + FILE + ':' + location.pathname, items = [...document.querySelectorAll('.item')];
const form = document.getElementById('feedback'), $ = id => document.getElementById(id);
const HOME = location.protocol.startsWith('http') ? '/' : location.pathname.split('/').slice(-3, -2)[0] === 'plans' ? '../../START%20HERE.html' : '';
if (HOME) $('home').href = HOME;
if (window.top !== window) document.querySelector('nav a.both').hidden = true;  // already side by side
const L = {
 en: {}, fr: {plan: 'Plan', assumed: 'Valeurs supposées', review: 'À revoir', rooms: 'Pièces', checks: 'Exigences', view3d: 'Vue 3D', both: 'Plan + 3D', notesNav: 'Remarques',
  verify: 'À VÉRIFIER', planH: 'Le plan', assumedH: 'Valeurs supposées', reviewH: 'À revoir', roomsH: 'Pièces', checksH: 'Exigences minimales', notInH: 'Absent du modèle',
  howH: 'Comment lire cette page', how1: 'Le plan : manque-t-il quelque chose, ou est-ce mal placé ?', how2: 'À revoir : les points incertains, du moins sûr au plus sûr. « show in 3D » ouvre l’élément.',
  how3: 'Marquer chaque point est facultatif ; vos remarques peuvent être enregistrées en fichier en bas.', ok: 'Juste', wrong: 'Faux', unsure: 'Incertain', comment: 'Commentaire (facultatif)',
  notesH: 'Remarques de revue (facultatif)', notesP: 'Les marques et commentaires restent dans ce navigateur pendant votre travail. Enregistrez-les en fichier pour garder une trace de la revue.',
  name: 'Nom ou initiales', role: 'Fonction', rStruct: 'Ingénieur structure', rMep: 'Ingénieur techniques', rArch: 'Architecte', rBim: 'Modeleur BIM', rOther: 'Autre',
  general: 'Remarques générales sur ce modèle', saveJson: 'Enregistrer (.json)', saveTxt: 'Enregistrer en texte (.txt)', marked: 'points notés sur', kept: 'gardé'},
 de: {plan: 'Plan', assumed: 'Annahmen', review: 'Zu prüfen', rooms: 'Räume', checks: 'Anforderungen', view3d: '3D-Ansicht', both: 'Plan + 3D', notesNav: 'Notizen',
  verify: 'ZU PRÜFEN', planH: 'Der Plan', assumedH: 'Angenommene Werte', reviewH: 'Zu prüfen', roomsH: 'Räume', checksH: 'Mindestanforderungen', notInH: 'Nicht im Modell',
  howH: 'So lesen Sie diese Seite', how1: 'Der Plan: fehlt etwas oder liegt etwas falsch?', how2: 'Zu prüfen: die unsicheren Punkte, die unsichersten zuerst. „show in 3D“ öffnet das Element.',
  how3: 'Das Bewerten ist optional; Ihre Notizen können unten als Datei gespeichert werden.', ok: 'Richtig', wrong: 'Falsch', unsure: 'Unsicher', comment: 'Kommentar (optional)',
  notesH: 'Prüfnotizen (optional)', notesP: 'Bewertungen und Kommentare bleiben während der Arbeit in diesem Browser. Speichern Sie sie als Datei, um die Prüfung festzuhalten.',
  name: 'Name oder Kürzel', role: 'Funktion', rStruct: 'Tragwerksplaner', rMep: 'TGA-Ingenieur', rArch: 'Architekt', rBim: 'BIM-Modellierer', rOther: 'Andere',
  general: 'Allgemeine Notizen zu diesem Modell', saveJson: 'Notizen speichern (.json)', saveTxt: 'Als Text speichern (.txt)', marked: 'Punkte bewertet von', kept: 'gespeichert'}};
let lang = 'en'; try { lang = localStorage.getItem('dxf2ifc-lang') || (navigator.language || 'en').slice(0, 2); } catch {}
if (!L[lang]) lang = 'en';
const orig = new Map();
function applyLang() {
  document.documentElement.lang = lang; $('lang').value = lang;
  document.querySelectorAll('[data-i18n]').forEach(e => { if (!orig.has(e)) orig.set(e, e.textContent); e.textContent = L[lang][e.dataset.i18n] || orig.get(e); });
  count();
}
$('lang').onchange = e => { lang = e.target.value; try { localStorage.setItem('dxf2ifc-lang', lang); } catch {} applyLang(); };
const keyOf = item => item.dataset.id + ' | ' + item.dataset.reason;
let saved = {}; try { saved = JSON.parse(localStorage.getItem(KEY)) || {}; } catch {}
saved.__started ||= Date.now();
const store = () => { try { localStorage.setItem(KEY, JSON.stringify(saved));
  $('autosave').textContent = '· ' + (L[lang].kept || 'kept') + ' ' + new Date().toTimeString().slice(0, 5); } catch {} };
function count() { const n = items.filter(i => (saved[keyOf(i)] || {}).verdict).length;
  $('count').textContent = n + ' ' + (L[lang].marked || 'items marked of') + ' ' + items.length; }
const show = item => { const v = (saved[keyOf(item)] || {}).verdict;
  item.querySelectorAll('.verdict button').forEach(b => { b.classList.toggle('on', b.dataset.v === v); b.setAttribute('aria-pressed', b.dataset.v === v); }); };
for (const item of items) {
  const entry = () => saved[keyOf(item)] ||= {};
  item.querySelectorAll('.verdict button').forEach(button => button.onclick = () => {
    const e = entry(); if (e.verdict === button.dataset.v) delete e.verdict;  // a second click takes the mark back
    else Object.assign(e, {verdict: button.dataset.v, seconds: Math.round((Date.now() - saved.__started) / 1000)}); store(); show(item); count(); });
  const note = item.querySelector('textarea');
  note.value = (saved[keyOf(item)] || {}).comment || '';
  note.oninput = () => { entry().comment = note.value; store(); };
  show(item);
}
for (const [name, value] of Object.entries(saved.__form || {})) if (form.elements[name]) form.elements[name].value = value;
form.oninput = event => { if (event.target.name) { saved.__form = Object.fromEntries(new FormData(form)); store(); } };
const kept = () => Object.entries(saved).filter(([k, v]) => !k.startsWith('__') && (v.verdict || (v.comment || '').trim()));
const answers = () => JSON.stringify({file: FILE, ...Object.fromEntries(new FormData(form)),
  minutes_on_page: +((Date.now() - saved.__started) / 60000).toFixed(1), verdicts: Object.fromEntries(kept()), sent: new Date().toISOString()}, null, 1);
const text = () => { const f = Object.fromEntries(new FormData(form)), V = {ok: 'Correct', wrong: 'Wrong', unsure: 'Not sure'};
  return [`Review notes: ${FILE}`, `Reviewer: ${f.name || '-'} (${f.role})`, `Saved: ${new Date().toLocaleString()}`, '', 'General notes:', (f.remarks || '-').trim(), '',
    `Items (${kept().length}):`, ...kept().map(([k, v]) => `- [${V[v.verdict] || 'comment'}] ${k}${(v.comment || '').trim() ? '\n    note: ' + v.comment.trim() : ''}`)].join('\r\n'); };
const download = (body, ext, type) => {
  const name = 'review-' + FILE.replace(/\.dxf$/i, '').replace(/[^\w-]+/g, '_') + '.' + ext;
  const link = Object.assign(document.createElement('a'), {download: name, href: URL.createObjectURL(new Blob([body], {type}))});
  document.body.appendChild(link); link.click(); link.remove();
  $('sent').textContent = name + ' (Downloads)';
};
$('txt').onclick = () => download(text(), 'txt', 'text/plain;charset=utf-8');
form.onsubmit = async event => {
  event.preventDefault();
  const body = answers();
  download(body, 'json', 'application/json');
  if (!LOCAL) try { await fetch('/feedback', {method: 'POST', body, headers: {'Content-Type': 'application/json'}}); } catch {}  // served: also kept with the run
};
applyLang();
</script>"""

STYLE = """
:root{color-scheme:light;--blue:#0171b9;--blue-d:#015a93;--navy:#0b2a44;--tint:#e8f2fa;--tint2:#f5f9fc;--ink:#13202d;--soft:#5a6b7b;--line:#dce5ee;
  --ok:#1e7b45;--bad:#c0392b;--warn:#b7791f} html{background:#f5f9fc;scroll-behavior:smooth}
*{box-sizing:border-box}
body{font:16px/1.6 Sen,"Segoe UI",system-ui,sans-serif;color:var(--ink);background:#f5f9fc;margin:0;padding:0 0 70px}
main{max-width:1040px;margin:0 auto;padding:0 24px}
h1,h2{font-family:Domine,Georgia,serif;color:var(--navy)} h1{font-size:30px;margin:28px 0 6px;word-break:break-word}
h2{font-size:22px;margin:44px 0 14px;padding-bottom:6px;border-bottom:2px solid var(--line)}
nav{position:sticky;top:0;background:rgba(255,255,255,.94);backdrop-filter:blur(8px);border-bottom:1px solid var(--line);z-index:2;font-size:14px}
nav .in{max-width:1040px;margin:0 auto;padding:10px 24px;display:flex;gap:4px;align-items:center;flex-wrap:wrap}
nav a.brand{font-family:Domine,Georgia,serif;font-weight:700;color:var(--navy);margin-right:10px;padding-left:0} nav a.brand:not([href]):hover{background:none;color:var(--navy)}
nav a{padding:4px 10px;border-radius:8px;text-decoration:none;color:var(--soft);transition:background .2s,color .2s} nav a:hover{background:var(--tint);color:var(--blue)}
nav select{margin-left:auto;border:1px solid var(--line);border-radius:8px;padding:4px 8px;font:inherit;background:#fff}
a{color:var(--blue)} :focus-visible{outline:2px solid var(--blue);outline-offset:2px}
.badge{display:inline-block;background:#fdecea;color:var(--bad);font-weight:700;font-size:12px;padding:3px 11px;border-radius:99px;letter-spacing:.06em}
.howto{background:#fff;border:1px solid var(--line);border-left:4px solid var(--blue);border-radius:12px;padding:12px 18px;margin:18px 0} .howto ol{margin:6px 0;padding-left:22px}
.warn{background:#fff8e6;border-left:4px solid var(--warn);padding:9px 14px;margin:10px 0;border-radius:0 10px 10px 0}
table{border-collapse:collapse;width:100%;margin:6px 0;font-size:15px;background:#fff;border-radius:12px;overflow:hidden;box-shadow:0 1px 3px rgba(11,42,68,.06)}
th,td{border-bottom:1px solid var(--line);padding:8px 12px;text-align:left;vertical-align:top} th{background:var(--tint);color:var(--navy);font-weight:700}
img{max-width:100%;height:auto;border:1px solid var(--line);border-radius:10px;background:#fff}
.dot{display:inline-block;width:12px;height:12px;border-radius:50%;margin:0 6px 0 14px;vertical-align:middle}
.item{display:flex;flex-wrap:wrap;gap:18px;background:#fff;border:1px solid var(--line);border-radius:14px;padding:16px;margin:14px 0;box-shadow:0 1px 3px rgba(11,42,68,.05);transition:box-shadow .2s,transform .2s}
.item:hover{box-shadow:0 8px 24px rgba(11,42,68,.1);transform:translateY(-1px)}
.item img{width:300px;flex:none} .item>div{flex:1;min-width:260px} .item p{margin:0 0 8px} .meta{color:var(--soft);font-size:14px}
.pass{color:var(--ok);font-weight:700} .fail{color:var(--bad);font-weight:700} .na{color:var(--soft)}
code{background:var(--tint2);padding:1px 5px;border-radius:4px;font-size:13px;word-break:break-all}
button{font:inherit;font-size:14px;padding:6px 14px;border:1px solid var(--line);border-radius:8px;background:#fff;color:var(--ink);cursor:pointer;transition:all .2s}
button:hover{border-color:var(--blue);color:var(--blue)}
.verdict button.on[data-v=ok]{background:var(--ok);color:#fff;border-color:var(--ok)}
.verdict button.on[data-v=wrong]{background:var(--bad);color:#fff;border-color:var(--bad)}
.verdict button.on[data-v=unsure]{background:#5f6b78;color:#fff;border-color:#5f6b78}
.item textarea,#feedback textarea,#feedback input,#feedback select{width:100%;font:inherit;font-size:14px;border:1px solid var(--line);border-radius:8px;padding:6px 10px;background:var(--tint2)}
#feedback{background:#fff;border:1px solid var(--line);border-radius:14px;padding:16px 18px} #feedback label{display:block;margin:6px 0;color:var(--soft);font-size:14px}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:12px} .actions{display:flex;gap:8px;flex-wrap:wrap}
button.primary{background:var(--blue);color:#fff;border-color:var(--blue)} button.primary:hover{background:var(--blue-d);color:#fff}
#progress{position:fixed;bottom:0;left:0;right:0;background:var(--navy);color:#fff;padding:9px 16px;text-align:center;font-size:14px}
#progress a{color:#fff;font-weight:700;margin-left:12px}
details summary{cursor:pointer;font-weight:700}
@media (prefers-reduced-motion:reduce){*{transition:none!important}}
"""


def write_review(plan, checks, out_path, drawing=None, ifc_path=None) -> Path:
    esc = html.escape
    source, storey = plan["source"], plan["storey"]
    elements = {e["id"]: e for kind in ("walls", "openings", "rooms") for e in plan[kind]}
    boxes, ids, lines = _boxes(plan), _ifc_ids(ifc_path, source["file"]), _line_array(drawing)
    levels = Counter(level(e["confidence"]) for e in elements.values())
    kinds = Counter(o["kind"] for o in plan["openings"])
    out = [f"<!doctype html><html lang='en'><head><meta charset='utf-8'><title>Review: {esc(source['file'])}</title>" + FAVICON,
           "<meta name='viewport' content='width=device-width,initial-scale=1'>",
           f"<style>{fonts_css()}{STYLE}</style></head><body>",
           "<nav aria-label='Sections'><div class='in'><a id='home' class='brand' target='_top'>dxf2ifc</a><a href='#plan' data-i18n='plan'>Plan</a>"
           "<a href='#assumed' data-i18n='assumed'>Assumed values</a><a href='#review' data-i18n='review'>To review</a>"
           "<a href='#rooms' data-i18n='rooms'>Rooms</a><a href='#checks' data-i18n='checks'>Requirements</a>"
           "<a href='viewer.html' target='viewer' data-i18n='view3d'>3D view</a><a href='compare.html' target='_top' data-i18n='both' class='both'>Plan + 3D</a><a href='#send' data-i18n='notesNav'>Notes</a>"
           "<select id='lang' aria-label='Language'><option value='en'>EN</option><option value='fr'>FR</option>"
           "<option value='de'>DE</option></select></div></nav><main>",
           f"<h1>{esc(source['file'])}</h1>",
           f"<p><span class='badge' data-i18n='verify'>TO BE VERIFIED</span> &nbsp; Storey <b>{esc(storey['name'])}</b> &middot; "
           f"made on {date.today().isoformat()} &middot; this model was built by a program from the 2D drawing. "
           f"<a href='viewer.html' target='viewer'>Open the 3D view</a></p>",
           f"<p>{len(plan['walls'])} walls, {kinds['door']} doors, {kinds['window']} windows, "
           f"{kinds['opening']} other openings, {len(plan['rooms'])} rooms.</p><p>"]
    for name, label in (("high", "High confidence"), ("medium", "Medium"), ("low", "Low")):
        out.append(f"<span class='dot' style='background:{HEX[name]}'></span>{label}: <b>{levels[name]}</b>")
    out.append("</p>")
    out.append("<div class='howto'><b data-i18n='howH'>How to read this page</b><ol>"
               "<li data-i18n='how1'>The plan: is anything missing or in the wrong place?</li>"
               "<li data-i18n='how2'>To review: the points the converter was unsure about, least sure first. "
               "\"show in 3D\" opens the element in the 3D view.</li>"
               "<li data-i18n='how3'>Marking each point is optional; your notes can be saved as a file at the bottom.</li></ol></div>")

    for flag in plan["flags"]:  # things about the whole file come first
        if flag["element_id"] == "file" and flag["severity"] == "review" and flag["reason"].startswith(
                ("layers carry no meaning", "units guessed", "no closed room", "no walls", "stopped after")):
            out.append(f"<div class='warn'>{esc(flag['reason'][:1].upper() + flag['reason'][1:])}.</div>")

    out += ["<h2 id='plan' data-i18n='planH'>The plan</h2>", _img(plan_image(plan, _lines=lines), "plan coloured by confidence"),
            "<p class='meta'>Walls are filled in their confidence colour, rooms are tinted, openings are white boxes. "
            "Grey lines are the original drawing.</p>"]

    out += ["<h2 id='assumed' data-i18n='assumedH'>Values that were assumed</h2>", "<table><tr><th>What</th><th>Value used</th><th>Where it comes from</th></tr>"]
    out += [f"<tr><td>{esc(what)}</td><td>{esc(value)}</td><td>{esc(why)}</td></tr>" for what, value, why in _defaults(plan)]
    out.append("</table>")

    review = review_list(plan)
    out.append(f"<h2 id='review'><span data-i18n='reviewH'>To review</span> ({len(review)})</h2>")
    if not review:
        out.append("<p>Nothing was flagged.</p>")
    crops = 0
    for flag in review:
        eid, picture = flag["element_id"], ""
        if eid in boxes and crops < config.REVIEW_MAX_CROPS:
            crops += 1
            picture = _img(plan_image(plan, bbox=boxes[eid], size=config.REVIEW_CROP_PX, highlight=boxes[eid], _lines=lines),
                           f"crop around {eid}")
        meta = []
        if eid in elements:
            element = elements[eid]
            meta.append(f"Element <code>{esc(eid)}</code>, confidence {element['confidence']:.2f} ({level(element['confidence'])})")
            if eid in ids:
                meta.append(f"IFC id <code>{esc(ids[eid])}</code> "
                            f"(<a href='viewer.html#{quote(ids[eid], safe='')}' target='viewer'>show in 3D</a>)")
            src = element.get("src") or {}
            if src.get("layer") or src.get("handles"):
                meta.append(f"Drawing layer {esc(src.get('layer') or '-')}, entities {esc(', '.join(src.get('handles', [])[:6]) or '-')}")
        else:
            meta.append({"file": "Whole drawing", "storey": "Storey", "slab": "Floor slab"}.get(eid, esc(eid)))
        reason = flag["reason"][:1].upper() + flag["reason"][1:]
        out.append(f'<div class="item" data-id="{esc(eid)}" data-reason="{esc(reason[:80])}">'
                   f"{picture}<div><p><b>{esc(reason)}.</b></p>"
                   f"<p class='meta'>{'<br>'.join(meta)}</p>"
                   f"<p class='verdict' role='group' aria-label='Your verdict on: {esc(reason[:80])}'>"
                   "<button type='button' data-v='ok' aria-pressed='false' data-i18n='ok'>Correct</button> "
                   "<button type='button' data-v='wrong' aria-pressed='false' data-i18n='wrong'>Wrong</button> "
                   "<button type='button' data-v='unsure' aria-pressed='false' data-i18n='unsure'>Not sure</button></p>"
                   "<label class='meta'><span data-i18n='comment'>Comment (optional)</span><textarea rows='2'></textarea></label></div></div>")

    out += ["<h2 id='rooms' data-i18n='roomsH'>Rooms</h2>", "<table><tr><th>Room</th><th>Computed m2</th><th>Printed m2</th><th>Difference</th>"
                              "<th>Confidence</th></tr>"]
    for room in sorted(plan["rooms"], key=lambda r: r["confidence"]):
        printed = room["area_printed_m2"]
        diff = f"{(room['area_m2'] - printed) / printed * 100:+.1f} %" if printed else "-"
        out.append(f"<tr><td>{esc(room['name'])}</td><td>{room['area_m2']:.1f}</td>"
                   f"<td>{f'{printed:.1f}' if printed else '-'}</td><td>{diff}</td>"
                   f"<td><span class='dot' style='margin-left:0;background:{HEX[level(room['confidence'])]}'></span>"
                   f"{level(room['confidence'])}</td></tr>")
    out.append("</table>")

    out += ["<h2 data-i18n='notInH'>Not in the model</h2>", "<p>Add these by hand if the control needs them.</p><ul>"]
    out += [f"<li>{esc(item)}</li>" for item in NOT_MODELLED] + ["</ul>"]

    unused = plan.get("unused_text", [])
    if unused:
        out += ["<h2>Text on the drawing that was not used</h2>",
                f"<p>{plan['stats']['labels_unused']} texts matched nothing. They may hold information the program missed. "
                f"The first {len(unused)}:</p>", "<p class='meta'>" + " &middot; ".join(esc(t) for t in unused) + "</p>"]

    if checks:
        out += ["<h2 id='checks' data-i18n='checksH'>Minimum requirements</h2>",
                "<table><tr><th></th><th>Requirement</th><th>Result</th><th>Needed</th><th></th></tr>"]
        for c in checks:
            mark = {True: "<span class='pass'>pass</span>", False: "<span class='fail'>fail</span>",
                    None: "<span class='na'>not applicable</span>"}[c["passed"]]
            note = f"<br><span class='meta'>{esc(c['note'])}</span>" if c["note"] else ""
            out.append(f"<tr><td>{c['id']}</td><td>{esc(c['name'])}{note}</td><td>{esc(str(c['value']))}</td>"
                       f"<td>{esc(str(c['threshold']))}</td><td>{mark}</td></tr>")
        out.append("</table>")

    info = [f for f in plan["flags"] if f["severity"] == "info"]
    if info:
        out.append(f"<details><summary>Other notes ({len(info)})</summary><ul>")
        out += [f"<li>{esc(f['reason'])}</li>" for f in info] + ["</ul></details>"]
    out.append(FEEDBACK.replace("__FILE__", json.dumps(source["file"]).replace("</", "<\\/")))
    out.append("</main></body></html>")

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(out), encoding="utf-8")
    return out_path
