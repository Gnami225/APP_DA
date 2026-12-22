"""Thème « Plan d'ingénieur » : identité visuelle de toute l'application.

- Couleurs, polices (IBM Plex Sans / Mono, servies par l'app : dossier static/) et angles : .streamlit/config.toml
  ([theme], [theme.light], [theme.dark] = « Plan de nuit », au choix de chaque utilisateur : menu ⋮ › Settings).
- Feuille de style unique (CSS) : bandeau, navigation, cartes, indicateurs, tableaux, messages, formulaires.
- Icônes : les émojis des libellés sont remplacés à l'affichage par des icônes Material au trait (une seule famille,
  une seule couleur). Les VALEURS des options ne changent pas (le code qui les compare continue de fonctionner) :
  seul ce qui est affiché est converti. Là où Streamlit n'affiche pas d'icônes (listes déroulantes), l'émoji est
  simplement retiré.
"""
from __future__ import annotations

import functools
import re

import streamlit as st

BLEU, NUIT, ORANGE = "#0B3D91", "#0B2545", "#F29200"

# émoji → icône Material Symbols (https://fonts.google.com/icons)
ICONES = {
    "📝": "edit_note", "📂": "folder_open", "✅": "check_circle", "🛒": "shopping_cart", "🧾": "receipt_long",
    "📥": "move_to_inbox", "🏬": "warehouse", "📦": "inventory_2", "🔗": "hub", "🚚": "local_shipping",
    "🏗": "construction", "📈": "trending_up", "📊": "monitoring", "⚙": "settings", "📋": "assignment",
    "📄": "description", "🤖": "smart_toy", "✨": "auto_awesome", "⚠": "warning", "🔁": "sync_alt", "❌": "cancel",
    "➕": "add", "💰": "payments", "📤": "outbox", "🚐": "airport_shuttle", "🎙": "mic", "⏳": "hourglass_top",
    "🚜": "agriculture", "✍": "draw", "💾": "save", "🔄": "refresh", "🛡": "shield", "🕒": "schedule",
    "📷": "photo_camera", "⛽": "local_gas_station", "🎤": "mic", "🚫": "block", "📓": "menu_book", "🔎": "search",
    "✉": "mail", "🗑": "delete", "⬇": "download", "❓": "help", "⚖": "balance", "📁": "folder",
    "🔔": "notifications", "⛔": "block", "🆕": "fiber_new", "🗂": "folder_copy", "📗": "table_view",
    "🔍": "search", "🚦": "traffic", "🔧": "build", "📑": "summarize", "🌐": "public", "📎": "attach_file",
    "🚛": "local_shipping", "🚨": "emergency", "🏢": "business", "🏭": "factory", "✂": "content_cut", "⚡": "bolt",
    "⭐": "star", "🔒": "lock", "☀": "sunny", "⛅": "partly_cloudy_day", "🌦": "rainy", "🌧": "rainy",
    "⛈": "thunderstorm", "🧭": "explore", "👷": "engineering", "🔊": "volume_up", "🦺": "engineering",
    "📚": "library_books", "🏅": "workspace_premium", "💬": "chat", "🗣": "record_voice_over", "🎚": "tune",
    "📍": "location_on", "✋": "pan_tool", "🖨": "print", "📜": "history", "🏷": "sell", "➡": "arrow_forward",
    "💡": "lightbulb", "🧪": "science", "☁": "cloud_upload", "🗄": "database", "🏠": "home", "🗓": "event",
    "♻": "autorenew", "⬜": "check_box_outline_blank", "✏": "edit", "📍": "location_on", "🔑": "key",
    "👤": "person", "👥": "group", "📅": "calendar_month", "📆": "calendar_month", "🖼": "image", "🧮": "calculate",
    "📌": "push_pin", "🔐": "lock", "🗺": "map", "🛠": "handyman", "📞": "call", "📧": "mail", "🧹": "mop",
    "🏁": "flag", "🎯": "target", "🧰": "home_repair_service", "📃": "article", "🆗": "check",
    "↩": "undo", "🖊": "edit", "🧑": "person", "🙋": "person", "🏆": "emoji_events", "📉": "trending_down",
    "🗒": "sticky_note_2", "🧱": "foundation", "🪪": "badge", "🔢": "pin", "📐": "straighten", "🛑": "block",
}
# pastilles d'état → point de couleur
POINTS = {"🟢": "green", "🟠": "orange", "🔴": "red", "🟡": "orange", "🔵": "blue", "⚪": "gray", "⚫": "gray",
          "🟣": "violet", "🟤": "orange"}
SUPPRIMES = {"👍", "👋", "🎉", "🙏", "😊", "🙂", "👉", "👌"}  # décoratifs : retirés

_EMO = re.compile(r"[\U0001F000-\U0001FAFF☀-⛿✀-➿⬀-⯿←-↪⏩-⏺⌚"
                  r"⌨⏏⭐⭕]️?")
_GARDE = {"→", "←", "↔", "↑", "↓", "✓", "✕", "✔", "✗", "★"}


def _code(e: str, md: bool) -> str:
    e = e.replace("️", "")
    if e in _GARDE:
        return e
    if not md or e in SUPPRIMES:
        return ""
    if e in POINTS:
        return f":{POINTS[e]}[:material/fiber_manual_record:]"
    if e == "⚠":
        return ":orange[:material/warning:]"
    n = ICONES.get(e)
    return f":material/{n}:" if n else ""


def conv(t, md: bool = True):
    """Texte affiché : émojis → icônes Material (md=True, texte Markdown) ou retirés (md=False)."""
    if not isinstance(t, str) or not t:
        return t
    if md and t.lstrip().startswith("<"):  # HTML brut : on ne touche pas
        return t
    if not _EMO.search(t):
        return t
    s = _EMO.sub(lambda m: _code(m.group(), md), t)
    s = re.sub(r"[ \t]{2,}(?=\S)", " ", s)  # espaces doublés par un émoji retiré (les « ␣␣⏎ » Markdown restent)
    if not t.startswith((" ", "\t")):
        s = s.lstrip(" \t")
    if not t.endswith((" ", "\t")):
        s = s.rstrip(" \t")
    return s


def _tete(label) -> tuple[str | None, str]:
    """Émoji de tête → (icône Material, reste du libellé)."""
    if not isinstance(label, str):
        return None, label
    m = _EMO.match(label.lstrip())
    if not m:
        return None, conv(label)
    e = m.group().replace("️", "")
    reste = conv(label.lstrip()[m.end():].lstrip())
    if e in ICONES:
        return f":material/{ICONES[e]}:", reste
    if e == "⚠":
        return ":material/warning:", reste
    return None, conv(label)


# =========================================================================== branchement sur Streamlit
def _arg(args, kw, i, nom):
    if nom in kw:
        return kw[nom], ("kw", nom)
    if len(args) > i:
        return args[i], ("pos", i)
    return None, None


def _pose(args, kw, ou, v):
    if ou is None:
        return args, kw
    if ou[0] == "kw":
        kw[ou[1]] = v
        return args, kw
    a = list(args)
    a[ou[1]] = v
    return tuple(a), kw


def _f_libelle(fn, i=0, nom="label", md=True):
    @functools.wraps(fn)
    def w(self, *args, **kw):
        v, ou = _arg(args, kw, i, nom)
        args, kw = _pose(args, kw, ou, conv(v, md))
        if isinstance(kw.get("placeholder"), str):  # texte indicatif : pas d'icône possible
            kw["placeholder"] = conv(kw["placeholder"], False)
        return fn(self, *args, **kw)
    return w


def _f_bouton(fn, i=0, nom="label"):
    @functools.wraps(fn)
    def w(self, *args, **kw):
        v, ou = _arg(args, kw, i, nom)
        if isinstance(v, str):
            ico, reste = _tete(v)
            if ico and not kw.get("icon") and reste:
                kw["icon"] = ico
                v = reste
            elif ico and not reste:
                v = ico  # bouton icône seule (ex. « 🔄 »)
            else:
                v = conv(v)
            args, kw = _pose(args, kw, ou, v)
        return fn(self, *args, **kw)
    return w


def _f_options(fn, md=True, i_label=0):
    @functools.wraps(fn)
    def w(self, *args, **kw):
        v, ou = _arg(args, kw, i_label, "label")
        args, kw = _pose(args, kw, ou, conv(v))
        if isinstance(kw.get("placeholder"), str):
            kw["placeholder"] = conv(kw["placeholder"], False)
        ff = kw.get("format_func") or str
        kw["format_func"] = lambda o, _ff=ff: conv(_ff(o), md)
        return fn(self, *args, **kw)
    return w


def _f_alerte(fn, defaut: str):
    @functools.wraps(fn)
    def w(self, body, *args, **kw):
        if isinstance(body, str) and not kw.get("icon"):
            ico, reste = _tete(body)
            if ico and reste:
                body = reste
            kw["icon"] = ico or defaut
        elif isinstance(body, str):
            body = conv(body)
        return fn(self, body, *args, **kw)
    return w


def _f_toast(fn):
    @functools.wraps(fn)
    def w(body, *args, **kw):
        ic = kw.get("icon")
        if isinstance(ic, str) and _EMO.match(ic):
            kw["icon"] = _tete(ic + " x")[0] or ":material/info:"
        if isinstance(body, str):
            ico, reste = _tete(body)
            if ico and reste and not kw.get("icon"):
                kw["icon"], body = ico, reste
            else:
                body = conv(body)
        return fn(body, *args, **kw)
    return w


def _f_tabs(fn):
    @functools.wraps(fn)
    def w(self, tabs, *args, **kw):
        return fn(self, [conv(t) for t in tabs], *args, **kw)
    return w


def _f_chat(fn):
    @functools.wraps(fn)
    def w(self, name, *args, avatar=None, **kw):
        if isinstance(avatar, str) and _EMO.match(avatar):
            avatar = _tete(avatar + " x")[0] or avatar
        return fn(self, name, *args, avatar=avatar, **kw)
    return w


def installer():
    """Branche la conversion des libellés sur Streamlit (une fois par processus)."""
    from streamlit.delta_generator import DeltaGenerator as DG
    if getattr(DG, "_pwc_theme", False):
        return
    DG._pwc_theme = True
    for n in ("button", "download_button", "form_submit_button", "popover"):
        if hasattr(DG, n):
            setattr(DG, n, _f_bouton(getattr(DG, n)))
    if hasattr(DG, "link_button"):
        DG.link_button = _f_bouton(DG.link_button)
    for n in ("checkbox", "toggle", "text_input", "text_area", "number_input", "date_input", "time_input",
              "file_uploader", "slider", "select_slider", "camera_input", "audio_input", "expander", "status",
              "color_picker"):
        if hasattr(DG, n):
            setattr(DG, n, _f_libelle(getattr(DG, n)))
    DG.metric = _f_libelle(DG.metric)
    for n in ("markdown", "caption", "subheader", "header", "title"):
        setattr(DG, n, _f_libelle(getattr(DG, n), 0, "body"))
    for n in ("selectbox", "multiselect"):
        setattr(DG, n, _f_options(getattr(DG, n), md=False))
    for n in ("radio", "segmented_control", "pills"):
        if hasattr(DG, n):
            setattr(DG, n, _f_options(getattr(DG, n), md=True))
    DG.tabs = _f_tabs(DG.tabs)
    DG.chat_input = _f_libelle(DG.chat_input, 0, "placeholder", md=False)
    DG.chat_message = _f_chat(DG.chat_message)
    for n, ico in (("success", ":material/check_circle:"), ("info", ":material/info:"),
                   ("warning", ":material/warning:"), ("error", ":material/error:")):
        setattr(DG, n, _f_alerte(getattr(DG, n), ico))
    principal = st._main
    for n in ("button", "download_button", "form_submit_button", "popover", "link_button", "checkbox", "toggle",
              "text_input", "text_area", "number_input", "date_input", "time_input", "file_uploader", "slider",
              "select_slider", "camera_input", "audio_input", "expander", "status", "color_picker", "metric",
              "markdown", "caption", "subheader", "header", "title", "selectbox", "multiselect", "radio",
              "segmented_control", "pills", "tabs", "chat_message", "chat_input", "success", "info", "warning", "error"):
        if hasattr(DG, n) and hasattr(st, n):
            setattr(st, n, getattr(principal, n))
    st.toast = _f_toast(st.toast)


# =========================================================================== feuille de style
def icone(nom: str, cls: str = "") -> str:
    """Icône Material dans du HTML maison."""
    return f'<span class="pwc-ic {cls}" aria-hidden="true">{nom}</span>'


CSS = """<style>
:root{--pwc-bleu:#0B3D91;--pwc-nuit:#0B2545;--pwc-or:#F29200;--pwc-mu:#5A7090;--pwc-bo:#D3DEEB;--pwc-fond:#F5F8FC;
  --pwc-carte:#FFFFFF;--pwc-tx:#0B2545;--pwc-grille:#E2EAF4;--pwc-teinte:#EAF0F8;--pwc-teinte-or:#FFF4E2;--pwc-or-tx:#8A4B00}
html[data-pwc-nuit]{--pwc-bleu:#8FB4F0;--pwc-mu:#8FA9D6;--pwc-bo:#24467F;--pwc-fond:#0B1E3F;--pwc-carte:#10284F;
  --pwc-tx:#E8F0FF;--pwc-grille:#102A55;--pwc-teinte:#163A75;--pwc-teinte-or:#3D3013;--pwc-or-tx:#F7C66B}
.pwc-ic{font-family:"Material Symbols Rounded";font-weight:300;font-style:normal;font-size:1.25em;line-height:1;letter-spacing:normal;
  text-transform:none;display:inline-block;white-space:nowrap;-webkit-font-feature-settings:"liga";
  font-feature-settings:"liga";font-variation-settings:"FILL" 0,"wght" 300;vertical-align:-.22em}
.pwc-mono,[data-testid="stMetricValue"],[data-testid="stMetricDelta"]{font-family:"IBM Plex Mono",monospace!important;
  font-variant-numeric:tabular-nums}
div.block-container{padding-top:2.4rem;padding-bottom:3rem}
/* ---- quadrillage de plan : accueil et connexion ---- */
.stApp:has(.pwc-grille){background-image:linear-gradient(var(--pwc-grille) 1px,transparent 1px),
  linear-gradient(90deg,var(--pwc-grille) 1px,transparent 1px);background-size:24px 24px}
/* ---- bandeau ---- */
.st-key-entete{background:#0B2545;border-radius:3px;padding:.55rem .9rem!important;margin-bottom:.55rem}
html[data-pwc-nuit] .st-key-entete{background:#071A3D;border:1px solid #24467F}
.st-key-entete p,.st-key-entete span{color:#E8F0FF}
.pwc-bar{display:flex;align-items:center;justify-content:space-between;gap:1rem;min-height:2.3rem}
.pwc-bar .t{display:flex;align-items:center;gap:.7rem;font-size:1.02rem;font-weight:500;letter-spacing:.01em;color:#fff}
.pwc-bar .lg{width:28px;height:28px;border-radius:3px;background:#F29200;display:inline-flex;align-items:center;
  justify-content:center;font-weight:600;color:#fff;font-size:.9rem}
.pwc-bar .lgi{background:#fff;border-radius:2px;padding:2px 5px;display:inline-flex;align-items:center;height:30px}
.pwc-bar .lgi img{height:26px;width:auto;display:block}
.pwc-bar .rev{font-family:"IBM Plex Mono",monospace;font-size:.68rem;color:#8FA9D6;letter-spacing:.04em}
.pwc-bar .u{display:flex;align-items:center;gap:.6rem;font-size:.85rem;color:#C9D7EE}
.pwc-badge{font-family:"IBM Plex Mono",monospace;font-size:.66rem;letter-spacing:.06em;background:#163A75;color:#BFD5FF;
  padding:.15rem .45rem;border-radius:2px}
.st-key-entete button{background:transparent!important;border:1px solid #24467F!important;color:#E8F0FF!important;
  min-height:2.2rem!important}
.st-key-entete button:hover{border-color:#8FA9D6!important;background:#163A75!important}
.st-key-entete button p,.st-key-entete button span{color:#E8F0FF!important}
/* ---- boutons ---- */
.stButton>button,.stDownloadButton>button,.stFormSubmitButton>button,.stLinkButton>a{min-height:2.5rem;font-weight:500;
  letter-spacing:.005em;box-shadow:none!important}
.stButton>button,.stDownloadButton>button,.stFormSubmitButton>button{width:100%}
button[data-testid="stBaseButton-primary"],button[data-testid="stBaseButton-primaryFormSubmit"],
a[data-testid="stBaseLinkButton-primary"]{background:var(--pwc-or)!important;border-color:var(--pwc-or)!important;
  color:#1A0F00!important}
button[data-testid="stBaseButton-primary"]:hover,button[data-testid="stBaseButton-primaryFormSubmit"]:hover{
  background:#D98200!important;border-color:#D98200!important}
button[data-testid="stBaseButton-primary"] *,button[data-testid="stBaseButton-primaryFormSubmit"] *{color:#1A0F00!important}
button[data-testid="stBaseButton-secondary"]:hover{border-color:var(--pwc-bleu)!important;color:var(--pwc-bleu)!important}
/* ---- choix (segmented / pills) : bloc rectangulaire, option active en bleu plein ---- */
[data-testid="stButtonGroup"] button{border-radius:3px!important;font-weight:400}
[data-testid="stButtonGroup"] button:is([data-testid$="Active"],[aria-checked="true"]){background:var(--pwc-bleu)!important;
  border-color:var(--pwc-bleu)!important;color:#fff!important;font-weight:500}
html[data-pwc-nuit] [data-testid="stButtonGroup"] button:is([data-testid$="Active"],[aria-checked="true"]){
  background:#F29200!important;border-color:#F29200!important;color:#1A0F00!important}
[data-testid="stButtonGroup"] button:is([data-testid$="Active"],[aria-checked="true"]) *{color:inherit!important}
/* ---- onglets st.tabs : soulignement orange ---- */
div[data-baseweb="tab-list"]{gap:1.4rem;border-bottom:1px solid var(--pwc-bo)}
div[data-baseweb="tab-list"] button{padding:.55rem 0!important}
div[data-baseweb="tab-list"] button p{font-size:.9rem}
div[data-baseweb="tab-list"] button[aria-selected="true"] p{color:var(--pwc-tx);font-weight:500}
div[data-baseweb="tab-highlight"]{background:var(--pwc-or)!important;height:2px!important}
/* ---- cartes et conteneurs ---- */
div[data-testid="stVerticalBlockBorderWrapper"],div[class*="st-key-carte-"]{border-radius:3px!important;
  box-shadow:none!important}
div[class*="st-key-carte-"]{border:1px solid var(--pwc-bo)!important;background:var(--pwc-carte);padding:.4rem .7rem .3rem}
div[data-testid="stExpander"] details{border-radius:3px;border-color:var(--pwc-bo)}
div[data-testid="stExpander"] summary p{font-weight:500}
/* ---- indicateurs ---- */
div[data-testid="stMetric"]{border-radius:3px;background:var(--pwc-carte);border:1px solid var(--pwc-bo)!important;
  padding:.65rem .9rem .55rem!important;box-shadow:none}
[data-testid="stMetricLabel"] p{font-family:"IBM Plex Mono",monospace;font-size:.68rem!important;font-weight:400!important;
  letter-spacing:.07em;text-transform:uppercase;color:var(--pwc-mu)!important}
div[data-testid="stMetricValue"]{color:var(--pwc-tx)!important;font-weight:500!important;letter-spacing:-.01em}
/* ---- titres de section : étiquette technique ---- */
.pwc-section{font-family:"IBM Plex Mono",monospace;font-size:.74rem;font-weight:500;letter-spacing:.09em;
  text-transform:uppercase;color:var(--pwc-bleu);margin:1.25rem 0 .45rem;padding:0 0 .35rem;
  border-bottom:1px solid var(--pwc-bo);display:flex;align-items:center;gap:.5rem}
.pwc-section::before{content:"";width:8px;height:8px;background:var(--pwc-or);display:inline-block}
[data-testid="stMarkdownContainer"] h5{font-size:.95rem;font-weight:500;letter-spacing:.005em}
h1,h2,h3{letter-spacing:-.005em}
/* ---- messages : filet coloré à gauche ---- */
div[data-testid="stAlert"]>div{border-radius:2px!important;border:0!important;border-left:3px solid currentColor!important;
  padding:.6rem .9rem!important}
div[data-testid="stAlertContentInfo"]{color:var(--pwc-tx)}
div[data-testid="stAlert"]:has([data-testid="stAlertContentInfo"])>div{background:var(--pwc-teinte)!important;
  border-left-color:var(--pwc-bleu)!important}
/* ---- tableaux ---- */
div[data-testid="stDataFrame"],div[data-testid="stDataEditor"],div[data-testid="stTable"]{border-radius:3px}
[data-testid="stCaptionContainer"]{color:var(--pwc-mu)}
/* ---- accueil ---- */
.pwc-hello{margin:.4rem 0 1.1rem}
.pwc-hello .d{font-family:"IBM Plex Mono",monospace;font-size:.72rem;letter-spacing:.08em;text-transform:uppercase;
  color:var(--pwc-mu)}
.pwc-hello .h{font-size:1.65rem;font-weight:500;color:var(--pwc-tx);margin-top:.15rem;letter-spacing:-.01em}
div[class*="st-key-module-"]{border-radius:3px!important;background:var(--pwc-carte);transition:border-color .2s}
div[class*="st-key-module-"]:hover{border-color:var(--pwc-bleu)!important}
.pwc-mod{min-height:104px}
.pwc-mod .i{color:var(--pwc-bleu);font-size:1.6rem}
.pwc-mod .i.a{color:var(--pwc-or)}
.pwc-mod .t{font-weight:500;font-size:1.02rem;margin:.5rem 0 .15rem;display:flex;align-items:center;gap:.5rem;flex-wrap:wrap}
.pwc-mod .s{color:var(--pwc-mu);font-size:.84rem;line-height:1.4}
.pwc-mod .n{align-self:flex-end;margin-bottom:-1rem;font-family:"IBM Plex Mono",monospace;font-size:.66rem;color:var(--pwc-mu);letter-spacing:.06em;float:right}
.pwc-mbadge{font-family:"IBM Plex Mono",monospace;background:var(--pwc-teinte-or);color:var(--pwc-or-tx);border-radius:2px;
  padding:.05rem .45rem;font-size:.64rem;letter-spacing:.06em;text-transform:uppercase}
.st-key-carte-afaire{border-left:3px solid var(--pwc-or)!important}
.pwc-afaire{font-family:"IBM Plex Mono",monospace;font-size:.7rem;font-weight:500;color:var(--pwc-mu);text-transform:uppercase;
  letter-spacing:.08em}
.st-key-afaire button{border-radius:2px!important;background:var(--pwc-teinte-or)!important;border:1px solid transparent!important;
  padding:.15rem .7rem!important;min-height:0!important}
.st-key-afaire button p{font-size:.84rem;font-weight:500;color:var(--pwc-or-tx)!important}
.st-key-afaire button:hover{border-color:var(--pwc-or)!important}
/* ---- navigation des modules ---- */
.pwc-modtitre{font-weight:500;font-size:1.05rem;display:flex;align-items:center;gap:.5rem}
.pwc-modtitre .pwc-ic{color:var(--pwc-bleu)}
.st-key-nav-barre{background:var(--pwc-carte);border:1px solid var(--pwc-bo);border-radius:3px;padding:.25rem .45rem!important;
  margin-bottom:.5rem}
.st-key-nav-module div{flex-wrap:wrap!important;overflow:visible!important;gap:.05rem!important}
.st-key-nav-module button{position:relative;border:0!important;border-radius:2px!important;background:transparent!important;
  box-shadow:none!important;padding:.45rem .65rem .55rem!important;min-height:0!important;color:var(--pwc-mu)!important}
.st-key-nav-module button p{font-size:.86rem!important;font-weight:400!important;color:inherit!important}
.st-key-nav-module button::after{content:"";position:absolute;left:.65rem;right:.65rem;bottom:.1rem;height:2px;
  background:var(--pwc-or);transform:scaleX(0);transform-origin:center;opacity:0}
.st-key-nav-module button:hover{color:var(--pwc-tx)!important;background:var(--pwc-teinte)!important}
.st-key-nav-module button:is([data-testid$="Active"],[aria-checked="true"],[data-selected="true"]){
  color:var(--pwc-tx)!important;background:transparent!important}
.st-key-nav-module button:is([data-testid$="Active"],[aria-checked="true"],[data-selected="true"]) p{font-weight:500!important}
.st-key-nav-module button:is([data-testid$="Active"],[aria-checked="true"],[data-selected="true"])::after{transform:scaleX(1);opacity:1}
.st-key-nav-accueil button{border:0!important;border-right:1px solid var(--pwc-bo)!important;border-radius:0!important;
  background:transparent!important;color:var(--pwc-mu)!important;font-weight:400!important}
.st-key-nav-accueil button:hover{color:var(--pwc-tx)!important}
/* ---- divers ---- */
.pwc-etapes{background:var(--pwc-teinte);border-left:3px solid var(--pwc-bleu);border-radius:0;padding:.55rem .9rem;
  margin:.2rem 0 .8rem;font-size:.9rem}
.pwc-engin{line-height:1.25;font-size:.92rem} .pwc-engin span{color:var(--pwc-mu);font-size:.78rem}
.st-key-carte-saisie-rapide div[data-testid="stHorizontalBlock"]{border-bottom:1px solid var(--pwc-bo);padding:.15rem 0 .35rem}
.st-key-carte-saisie-rapide div[data-testid="stHorizontalBlock"]:last-child{border-bottom:none}
[data-testid="stChatMessage"]{background:transparent;border-radius:3px}
[data-testid="stChatMessageAvatarCustom"],[data-testid^="stChatMessageAvatar"]{border-radius:3px!important}
hr{border-color:var(--pwc-bo)!important}
/* Plan de nuit : les graphiques (couleurs fixes du plan) sont éclaircis pour rester lisibles sur fond sombre */
html[data-pwc-nuit] .vega-embed{filter:brightness(1.7) saturate(1.05)}
/* ======================= couche UX (guide ui-ux-pro-max : accessibilité → tactile → lisibilité) ======================= */
/* 1. focus clavier visible partout : bleu sur fond clair (9,4:1), orange de nuit ; jamais supprimé */
:root{--pwc-focus:#0B3D91} html[data-pwc-nuit]{--pwc-focus:#FFA62B}
.stApp button:focus-visible,.stApp a:focus-visible,.stApp [role="tab"]:focus-visible,.stApp summary:focus-visible,
.stApp [role="checkbox"]:focus-visible,.stApp [role="radio"]:focus-visible{outline:2px solid var(--pwc-focus)!important;
  outline-offset:2px!important;box-shadow:none!important}
.stApp [data-baseweb="input"]:focus-within,.stApp [data-baseweb="select"]>div:focus-within,
.stApp [data-baseweb="textarea"]:focus-within{outline:2px solid var(--pwc-focus);outline-offset:1px}
.st-key-entete button:focus-visible{outline-color:#FFA62B!important}
/* 2. curseur « main » sur tout ce qui se clique */
.stApp button:not(:disabled),.stApp summary,.stApp [role="tab"],.stApp label:has(input[type="checkbox"]){cursor:pointer}
/* 3. aucun texte sous 12 px (étiquettes techniques remontées à 0,8 rem = 12 px) */
[data-testid="stMetricLabel"] p,.pwc-mod .n,.pwc-mbadge,.pwc-badge,.pwc-bar .rev,.pwc-afaire{font-size:.8rem!important}
/* 4. chiffres alignés (colonnes de montants, quantités, compteurs) */
.stApp input[type="number"],.stApp [data-testid="stTable"] td,.stApp [data-testid="stMarkdownContainer"] table td,
.pwc-chiffre{font-variant-numeric:tabular-nums}
/* 5. tuiles de l'accueil cliquables en entier (un seul geste, plus de 13 boutons « Ouvrir » identiques) */
div[class*="st-key-module-"]{position:relative}
div[class*="st-key-module-"] .stButton{position:absolute!important;inset:0;z-index:3;margin:0!important}
div[class*="st-key-module-"] .stButton button{width:100%!important;height:100%!important;opacity:0;border:0!important}
div[class*="st-key-module-"] div[data-testid="stElementContainer"]:has(.stButton){position:static!important}
div[class*="st-key-module-"]:has(button:focus-visible){outline:2px solid var(--pwc-focus);outline-offset:2px}
div[class*="st-key-module-"]:has(button:active){background:var(--pwc-teinte)!important}
@media (hover:hover){div[class*="st-key-module-"]:hover{border-color:var(--pwc-bleu)!important}}
.pwc-mod{min-height:96px;display:flex;flex-direction:column}
.pwc-mod .s{flex:1}
.pwc-go{align-self:flex-end;margin-top:.45rem;font-size:.82rem;font-weight:500;color:var(--pwc-bleu);
  display:flex;align-items:center;gap:.3rem}
.pwc-go .f{font-family:"Material Symbols Rounded";font-size:1.1rem}
/* 6. barre des modules : reste à portée en faisant défiler les longues pages */
div[data-testid="stLayoutWrapper"]:has(> .st-key-nav-barre){position:sticky;top:.4rem;z-index:40}
.st-key-nav-barre{box-shadow:0 2px 0 var(--pwc-fond)}
/* 7. tactile : cibles d'au moins 44 px, espacées */
@media (pointer:coarse){
  .stButton>button,.stDownloadButton>button,.stFormSubmitButton>button,[data-testid="stButtonGroup"] button,
  .st-key-nav-module button{min-height:44px!important}
  [data-baseweb="select"]>div,[data-baseweb="input"]{min-height:44px}}
/* 8. téléphone : bandeau sur une seule ligne, menu des modules en bande qui défile, tuiles plus compactes */
@media (max-width:640px){
  .st-key-entete{padding:.4rem .55rem!important}
  .st-key-entete [data-testid="stHorizontalBlock"]{flex-wrap:nowrap!important;gap:.4rem!important}
  .st-key-entete [data-testid="stColumn"]{min-width:0!important;width:auto!important;flex:0 0 auto!important}
  .st-key-entete [data-testid="stColumn"]:first-child{flex:1 1 auto!important}
  .pwc-bar .rev,.pwc-bar .u{display:none}
  .pwc-bar .t{font-size:.95rem}
  .st-key-entete-quitter button p{display:none}
  .st-key-entete button{min-width:44px;padding:0 .6rem!important}
  .st-key-nav-barre [data-testid="stHorizontalBlock"]{flex-wrap:nowrap!important;gap:.3rem!important}
  .st-key-nav-barre [data-testid="stColumn"]{min-width:0!important;width:auto!important}
  .st-key-nav-barre [data-testid="stColumn"]:first-child{flex:0 0 auto!important}
  .st-key-nav-barre [data-testid="stColumn"]:last-child{flex:1 1 0!important;overflow:hidden}
  .st-key-nav-accueil button p{display:none}
  .st-key-nav-accueil button{min-width:44px;padding:0 .7rem!important}
  .st-key-nav-module div[data-testid="stButtonGroup"]>div{flex-wrap:nowrap!important;overflow-x:auto!important;
    scroll-snap-type:x proximity;scrollbar-width:none;-webkit-mask-image:linear-gradient(90deg,#000 88%,transparent)}
  .st-key-nav-module button{flex:0 0 auto;scroll-snap-align:start;white-space:nowrap}
  [data-testid="stMainBlockContainer"] [data-testid="stButtonGroup"]>div{flex-wrap:nowrap!important;overflow-x:auto!important;
    scrollbar-width:none;-webkit-mask-image:linear-gradient(90deg,#000 88%,transparent)}
  [data-testid="stMainBlockContainer"] [data-testid="stButtonGroup"] button{flex:0 0 auto;white-space:nowrap}
  .pwc-mod{min-height:0}
  .pwc-mod .s{font-size:.86rem}
  .pwc-hello .h{font-size:1.4rem}}
</style>"""

JS_NUIT = """<script>
(function(){
  const w = window.parent && window.parent.document ? window.parent : window, d = w.document;
  function maj(){
    const a = d.querySelector('.stApp'); if (!a) return;
    const m = getComputedStyle(a).backgroundColor.match(/\\d+/g); if (!m) return;
    const l = (0.299*m[0] + 0.587*m[1] + 0.114*m[2]);
    if (l < 110) d.documentElement.setAttribute('data-pwc-nuit', ''); else d.documentElement.removeAttribute('data-pwc-nuit');
  }
  maj();
  if (!w.__pwcNuit) { w.__pwcNuit = true; new MutationObserver(maj).observe(d.body, {attributes:true, subtree:false});
    setInterval(maj, 1500); }
})();
</script>"""


def injecter():
    st.markdown(CSS, unsafe_allow_html=True)
    st.html(JS_NUIT, unsafe_allow_javascript=True)
