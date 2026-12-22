"""Mosaïque de l'accueil (A), fil de la journée (C) et habillage « salle de contrôle » du thème
de nuit (B). Aucune image : uniquement les vrais chiffres, des mini-graphiques dessinés en SVG et du mouvement.

Mouvement (guide motion-design) :
- arrivée : tuiles en cascade (ease-out-quart, 320 ms, 40 ms d'écart, plafonné) ;
- chiffres qui défilent jusqu'à leur valeur (700 ms, une fois) ; courbe, anneau et barres qui se tracent
  (ease-in-out, 600 à 900 ms) : ils montrent une quantité, d'où un mouvement plus lent ;
- bandeau « en direct » : défilement linéaire (c'est du temps), mis en pause au survol ;
- nuit : un seul balayage à l'arrivée sur la grande tuile, voyant « en direct » qui respire lentement ;
- survol : bordure 150 ms, seulement sur un appareil à souris ; tout s'arrête si le téléphone réduit les animations.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from html import escape

import pandas as pd
import streamlit as st

from logic import as_text, to_num

TONS = {"or": "var(--pwc-or)", "bl": "var(--pwc-bleu)", "ve": "#178060", "ro": "#B42318"}


def _n(v, dec: int = 0) -> str:
    return f"{v:,.{dec}f}".replace(",", " ").replace(".", ",")


def _ts(s: pd.Series) -> pd.Series:
    return pd.to_datetime(s.map(as_text), errors="coerce")


# =========================================================================== événements (fil + bandeau)
def evenements(ctx, jours: int = 7, maxi: int = 14) -> list[dict]:
    """Derniers faits marquants (aujourd'hui en priorité) : [{t: datetime, txt, ton}] du plus récent au plus ancien."""
    ev = []
    lim = datetime.now() - timedelta(days=jours)

    def ajoute(df, col, fmt, ton):
        if not len(df) or col not in df:
            return
        t = _ts(df[col])
        x = df.assign(_t=t).loc[t >= lim]
        for r in x.to_dict("records"):
            try:
                ev.append({"t": r["_t"].to_pydatetime(), "txt": fmt(r), "ton": ton})
            except Exception:  # noqa: BLE001
                pass
    try:
        da = ctx.load("DA")
        ajoute(da, "Créé le", lambda r: f"DA {as_text(r['N° DA'])} émise · {as_text(r['Chantier'])}", "bl")
        ajoute(da.loc[da["Statut"].map(as_text) == "Validée DG"] if len(da) else da, "Validé le",
               lambda r: f"DA {as_text(r['N° DA'])} validée", "ve")
    except Exception:  # noqa: BLE001
        pass
    try:
        bc = ctx.load("BC")
        ajoute(bc, "Créé le", lambda r: f"BC {as_text(r['N° BC'])} émis · {as_text(r['Fournisseur'])}", "bl")
    except Exception:  # noqa: BLE001
        pass
    try:
        m = ctx.load("STOCK_MOUVEMENTS")
        m = m.loc[m["Type"].map(as_text) == "Entrée réception"] if len(m) else m
        if len(m):
            m = m.drop_duplicates(subset=["N° BL", "Magasin"])
        ajoute(m, "Créé le", lambda r: f"BL {as_text(r['N° BL']) or ''} réceptionné · {as_text(r['Magasin'])}".replace("BL  ", "BL "), "ve")
    except Exception:  # noqa: BLE001
        pass
    try:
        s = ctx.load("SORTIES_VEHICULES")
        if len(s):
            s = s.loc[s["Statut"].map(as_text) != "Annulée"]
            s1 = s.assign(_h=s["Date sortie"].map(as_text) + " " + s["Heure sortie"].map(as_text))
            ajoute(s1, "_h", lambda r: f"{as_text(r['Code_Parc'])} sorti · {as_text(r['Itinéraire'])[:40] or as_text(r['Objet'])}", "bl")
            s2 = s.loc[s["Date retour"].map(as_text) != ""]
            s2 = s2.assign(_h=s2["Date retour"].map(as_text) + " " + s2["Heure retour"].map(as_text))
            ajoute(s2, "_h", lambda r: f"{as_text(r['Code_Parc'])} rentré" + (
                f" · {_n(to_num(r['Km parcourus']))} km" if to_num(r.get("Km parcourus")) else ""), "ve")
    except Exception:  # noqa: BLE001
        pass
    try:
        j = ctx.load("JOURNAL_CHANTIER")
        noms = ctx.refs().get("chantiers", {})
        ajoute(j, "Créé le", lambda r: f"Journal reçu · {noms.get(as_text(r['Chantier']), as_text(r['Chantier']))}", "ve")
    except Exception:  # noqa: BLE001
        pass
    ev.sort(key=lambda e: e["t"], reverse=True)
    return ev[:maxi]


def _quand(t: datetime) -> str:
    d = t.date()
    if d == date.today():
        return t.strftime("%H:%M")
    if d == date.today() - timedelta(days=1):
        return "hier"
    return t.strftime("%d/%m")


def bandeau(ctx):
    """Bandeau « en direct » sous l'en-tête : les derniers événements défilent (pause au survol)."""
    try:
        ev = evenements(ctx, jours=3, maxi=10)
    except Exception:  # noqa: BLE001
        return
    if not ev:
        return
    items = "".join(f'<span class="e"><i style="background:{TONS[e["ton"]]}"></i><b>{_quand(e["t"])}</b>'
                    f'{escape(e["txt"])}</span>' for e in ev)
    st.markdown(f'<div class="pwc-live" aria-label="Derniers événements"><span class="l"><span class="p"></span>'
                f'En direct</span><div class="f"><div class="r">{items}{items}</div></div></div>',
                unsafe_allow_html=True)


# =========================================================================== tuiles
def _spark(vals: list[float], ton: str) -> str:
    if len(vals) < 2 or max(vals) == min(vals) == 0:
        return ""
    hi = max(vals) or 1
    xy = [(i * 300 / (len(vals) - 1), 62 - v / hi * 52) for i, v in enumerate(vals)]
    pts = " ".join(f"{x:.1f},{y:.1f}" for x, y in xy)
    lx, ly = xy[-1]
    return (f'<div class="sp"><svg viewBox="0 0 300 66" preserveAspectRatio="none" aria-hidden="true">'
            f'<polygon points="0,66 {pts} 300,66" fill="{TONS[ton]}" opacity=".08"/>'
            f'<polyline points="{pts}" fill="none" stroke="{TONS[ton]}" stroke-width="2" vector-effect="non-scaling-stroke"'
            f' stroke-linejoin="round"/></svg><span class="pt" style="left:100%;top:{ly / 66 * 100:.1f}%;'
            f'background:{TONS[ton]}"></span></div>')


def _anneau(frac: float, ton: str) -> str:
    off = 176 * (1 - max(0., min(1., frac)))
    return (f'<svg class="an" width="64" height="64" viewBox="0 0 64 64" aria-hidden="true">'
            f'<circle cx="32" cy="32" r="28" fill="none" stroke="var(--pwc-teinte)" stroke-width="6"/>'
            f'<circle cx="32" cy="32" r="28" fill="none" stroke="{TONS[ton]}" stroke-width="6" stroke-dasharray="176" '
            f'stroke-dashoffset="{off:.1f}" transform="rotate(-90 32 32)" style="--off:{off:.1f}"/></svg>')


def _barres(lignes: list[tuple[str, float]], ton: str) -> str:
    return '<div class="bx">' + "".join(
        f'<span class="bn">{escape(n)}</span><span class="bt"><i style="width:{max(0, min(1, f)) * 100:.0f}%;'
        f'background:{TONS[ton]}"></i></span><span class="bp">{f * 100:.0f} %</span>' for n, f in lignes) + "</div>"


def tuiles(ctx, user: dict, onglets: dict, nb_valider) -> list[dict]:
    """Tuiles de la mosaïque selon les droits, avec les vrais chiffres. Un calcul qui échoue retire sa tuile."""
    T = []
    # --- DA (grande tuile) : à valider, sinon en circuit ; courbe des DA émises sur 14 jours
    try:
        if any(m in onglets for m in ("Validation DA", "Achats", "Mes DA", "Nouvelle DA")):
            from schema import DA_EN_ATTENTE
            da = ctx.load("DA")
            av = nb_valider(user) if "Validation DA" in onglets else 0
            enc = int(da["Statut"].isin(DA_EN_ATTENTE).sum()) if len(da) else 0
            urg = int((da["Statut"].isin(DA_EN_ATTENTE) & da["Priorité"].map(as_text).isin(["Urgente", "Critique"])).sum()) if len(da) else 0
            t = _ts(da["Créé le"]) if len(da) else pd.Series(dtype="datetime64[ns]")
            jours = [date.today() - timedelta(days=13 - k) for k in range(14)]
            par = t.dt.date.value_counts() if len(t) else {}
            serie = [float(par.get(j, 0)) for j in jours]
            mod = "Validation DA" if av else next((m for m in ("Achats", "Mes DA", "Validation DA", "Nouvelle DA") if m in onglets))
            T.append({"k": "da", "taille": "xl", "titre": "DA à valider" if "Validation DA" in onglets else "DA en circuit",
                      "n": av if "Validation DA" in onglets else enc, "u": "",
                      "detail": (f"dont {urg} urgente(s) · " if urg else "") + f"{enc} en circuit de validation",
                      "viz": _spark(serie, "bl"), "pied": f"{int(sum(serie))} DA émises sur 14 jours",
                      "module": mod, "etat": {}, "ton": "or" if av else "bl"})
    except Exception:  # noqa: BLE001
        pass
    try:
        if "Validation BC" in onglets:
            bc = ctx.load("BC")
            n = int((bc["Statut"].map(as_text) == "Émis").sum()) if len(bc) else 0
            T.append({"k": "bc", "taille": "s", "titre": "BC à valider", "n": n, "u": "", "detail": "bons de commande émis",
                      "module": "Validation BC", "etat": {}, "ton": "or" if n else "ve"})
    except Exception:  # noqa: BLE001
        pass
    if "Logistique" in onglets:
        try:
            import remontees as R
            t = R.par_chantier(ctx, date.today() - timedelta(days=30), date.today())
            stock = float(t["Stock gasoil (L)"].sum()) if len(t) else 0.
            cons = float(t["Gasoil consommé (L)"].sum()) if len(t) else 0.
            if stock or cons:
                jr = stock / (cons / 30) if cons else 0
                T.append({"k": "gasoil", "taille": "m", "titre": "Gasoil en cuve", "n": stock, "u": " L",
                          "detail": f"≈ {_n(jr)} j d'autonomie" if jr else f"{_n(cons)} L consommés sur 30 j",
                          "viz": _anneau(jr / 30 if jr else 0, "or" if jr and jr < 7 else "bl"), "module": "Logistique",
                          "etat": {"log-vue": "⛽ Carburant"}, "ton": "or" if jr and jr < 7 else "bl", "anneau": True})
        except Exception:  # noqa: BLE001
            pass
        try:
            import logistique as LG
            import remontees as R
            p, em = len(LG.parc(ctx)), len(R.en_mission(ctx))
            if p:
                T.append({"k": "parc", "taille": "m", "titre": "Engins et véhicules", "n": p, "u": "",
                          "detail": f"{em} en mission en ce moment", "viz": _barres([("En mission", em / p)], "bl"),
                          "module": "Logistique", "etat": {"log-vue": "🚐 Sorties véhicules"} if em else {}, "ton": "bl"})
        except Exception:  # noqa: BLE001
            pass
        try:
            import pieces
            rp = pieces.resume(ctx, 30)
            n = int(rp["expirees"]) + int(rp["bientot"])
            T.append({"k": "pieces", "taille": "s", "titre": "Pièces administratives", "n": n, "u": "",
                      "detail": f"{rp['expirees']} expirée(s) · {rp['bientot']} sous 30 j", "module": "Logistique",
                      "etat": {"log-vue": "🛡️ Pièces administratives", "pc-vue": "alertes"},
                      "ton": "ro" if rp["expirees"] else "or" if n else "ve"})
        except Exception:  # noqa: BLE001
            pass
    if "Travaux" in onglets:
        try:
            import travaux as TR
            lignes = []
            for code, nom in ctx.refs().get("chantiers", {}).items():
                d = TR.dqe(ctx, code)
                if len(d):
                    lignes.append((nom[:16], TR.taux(TR.avancement(ctx, code, d=d))))
            if lignes:
                lignes.sort(key=lambda x: -x[1])
                T.append({"k": "chantiers", "taille": "m", "titre": "Avancement des chantiers", "n": len(lignes),
                          "u": " chantier" + ("s" if len(lignes) > 1 else ""), "detail": "montant exécuté / DQE",
                          "viz": _barres(lignes[:3], "bl"), "module": "Travaux", "etat": {}, "ton": "bl"})
        except Exception:  # noqa: BLE001
            pass
    try:
        if any(m in onglets for m in ("Stocks", "Magasin")):
            import stock_pilotage as SP
            e = SP.etat(ctx, None)
            if len(e):
                rup = int((e["Stock"] <= 0).sum())
                T.append({"k": "stock", "taille": "s", "titre": "Ruptures de stock", "n": rup, "u": "",
                          "detail": f"sur {len(e)} article(s) suivis", "module": "Stocks" if "Stocks" in onglets else "Magasin",
                          "etat": {}, "ton": "ro" if rup else "ve"})
    except Exception:  # noqa: BLE001
        pass
    return T


def _html_tuile(t: dict, i: int) -> str:
    ton = TONS[t["ton"]]
    val = t["n"]
    dec = 0 if float(val).is_integer() else 1
    v = f'<div class="v" data-n="{val}" data-u="{escape(t["u"])}" style="color:{ton if t["ton"] in ("or", "ro") else "var(--pwc-tx)"}">' \
        f'{_n(val, dec)}{escape(t["u"])}</div>'
    tete = f'<div class="k"><i style="background:{ton}"></i>{escape(t["titre"])}</div>'
    corps = f'{v}<div class="d">{escape(t["detail"])}</div>'
    if t.get("anneau"):
        corps = f'<div class="ring">{t["viz"]}<div>{corps}</div></div>'
    elif t.get("viz"):
        corps += t["viz"]
    pied = f'<div class="pd">{escape(t["pied"])}</div>' if t.get("pied") else ""
    return f'<div class="pwc-bt t-{t["taille"]}" style="--d:{i * 40}ms">{tete}{corps}{pied}' \
           f'<span class="go" aria-hidden="true">arrow_forward</span></div>'


def _tuile(c, t: dict, i: int, ouvrir):
    with c.container(key=f"bt-{t['k']}"):
        st.markdown(_html_tuile(t, i), unsafe_allow_html=True)
        st.button(f"Ouvrir {t['titre']}", key=f"tgo-{t['k']}", on_click=ouvrir, args=(t["module"], t["etat"]),
                  width="stretch")


def _fil(c, ev: list[dict]):
    with c.container(key="bt-fil"):
        if ev:
            auj = [e for e in ev if e["t"].date() == date.today()]
            titre = "Fil de la journée" if auj else "Derniers événements"
            lig = "".join(f'<div class="ev" style="--d:{80 + k * 60}ms"><span class="h">{_quand(e["t"])}</span>'
                          f'<span class="o" style="background:{TONS[e["ton"]]}"></span><span>{escape(e["txt"])}</span></div>'
                          for k, e in enumerate((auj or ev)[:6]))
        else:
            titre, lig = "Fil de la journée", '<div class="ev vide">Rien n\'a encore été saisi aujourd\'hui.</div>'
        st.markdown(f'<div class="pwc-bt t-fil" style="--d:40ms"><div class="k"><i style="background:var(--pwc-bleu)">'
                    f'</i>{titre}</div><div class="fil">{lig}</div></div>', unsafe_allow_html=True)


JS = """<script>
(function(){
  const w = window.parent && window.parent.document ? window.parent : window, d = w.document;
  if (w.matchMedia && w.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  if (d.querySelector('.pwc-anim-off')) return;
  d.querySelectorAll('.pwc-bt .v[data-n]').forEach((el, i) => {
    if (el.__pwc) return; el.__pwc = true;
    const n = parseFloat(el.dataset.n), u = el.dataset.u || '';
    if (!isFinite(n) || Math.abs(n) < 2) return;
    const dec = Number.isInteger(n) ? 0 : 1, t0 = performance.now() + 140 + i * 40, D = 700;
    const f = v => v.toLocaleString('fr-FR', {minimumFractionDigits: dec, maximumFractionDigits: dec}).replace(/\\u202f/g, ' ') + u;
    el.textContent = f(0);
    (function pas(t){ const p = Math.max(0, Math.min(1, (t - t0) / D)), e = 1 - Math.pow(1 - p, 4);
      el.textContent = f(n * e); if (p < 1) w.requestAnimationFrame(pas); })(performance.now());
  });
})();
</script>"""


def mosaique(ctx, user: dict, onglets: dict, nb_valider, ouvrir, afaire: list | None = None) -> bool:
    """Accueil en mosaïque : grande tuile + tuiles moyennes, fil de la journée, petites tuiles."""
    T = tuiles(ctx, user, onglets, nb_valider)
    try:
        ev = evenements(ctx)
    except Exception:  # noqa: BLE001
        ev = []
    if not T and not ev:
        return False
    afaire = afaire or []
    vu = False
    xl = [t for t in T if t["taille"] == "xl"]
    autres = [t for t in T if t["taille"] != "xl"]
    with st.container(key="mosaique"):
        i = 0
        r1 = st.columns([2, 1, 1])
        if xl:
            _tuile(r1[0], xl[0], i, ouvrir); i += 1
        else:
            _fil(r1[0], ev)
        for c in (r1[1], r1[2]):
            for t in autres[:2]:
                _tuile(c, t, i, ouvrir); i += 1
            autres = autres[2:]
        r2 = st.columns([2, 1, 1] if autres else [2, 2])
        if xl:
            _fil(r2[0], ev)
        else:
            _actions(r2[0], afaire, ouvrir); vu = True
        if autres:
            for c in (r2[1], r2[2]):
                for t in autres[:2]:
                    _tuile(c, t, i, ouvrir); i += 1
                autres = autres[2:]
        elif xl:
            _actions(r2[1], afaire, ouvrir); vu = True
    st.html(JS, unsafe_allow_javascript=True)
    return vu  # True : « Ce qui vous attend » est dans la mosaïque


def _actions(c, items: list, ouvrir):
    """« Ce qui vous attend » : une ligne par action, un clic ouvre le module au bon endroit."""
    with c.container(key="bt-actions"):
        st.markdown(f'<div class="pwc-bt t-act" style="--d:80ms"><div class="k"><i style="background:var(--pwc-or)"></i>'
                    f'Ce qui vous attend</div>' + ("" if items else '<div class="ev vide">Rien en attente pour vous.</div>')
                    + '</div>', unsafe_allow_html=True)
        for k, (lib, mod, etat) in enumerate(items[:6]):
            st.button(lib, key=f"tact-{k}", on_click=ouvrir, args=(mod, etat), width="stretch")


CSS = """<style>
/* ============ A · mosaïque ============ */
.st-key-mosaique{gap:.6rem!important;margin-bottom:.8rem}
.st-key-mosaique [data-testid="stHorizontalBlock"]{gap:.6rem!important;align-items:stretch}
.st-key-mosaique [data-testid="stColumn"]>div{height:100%;gap:.6rem!important}
div[class*="st-key-bt-"]{position:relative;flex:1 1 0;display:flex;flex-direction:column}
div[class*="st-key-bt-"]>div[data-testid="stElementContainer"]:first-child{flex:1;display:flex;flex-direction:column}
div[class*="st-key-bt-"]>div[data-testid="stElementContainer"]:first-child>div{flex:1}
div[class*="st-key-bt-"] div[data-testid="stElementContainer"]{position:static!important}
div[class*="st-key-bt-"]:not(.st-key-bt-actions) .stButton{position:absolute!important;inset:0;z-index:3;margin:0!important}
div[class*="st-key-bt-"]:not(.st-key-bt-actions) .stButton button{width:100%!important;height:100%!important;opacity:0;border:0!important}
div[class*="st-key-bt-"]:has(button:focus-visible) .pwc-bt{outline:2px solid var(--pwc-focus);outline-offset:2px}
div[class*="st-key-bt-"] [data-testid="stMarkdownContainer"],div[class*="st-key-bt-"] [data-testid="stMarkdown"]{height:100%}
.pwc-bt{position:relative;height:100%;min-height:118px;background:var(--pwc-carte);border:1px solid var(--pwc-bo);
  border-radius:4px;padding:.85rem 1rem .8rem;overflow:hidden;display:flex;flex-direction:column;
  transition:border-color 150ms ease,background-color 150ms ease;animation:bt-in 320ms cubic-bezier(.165,.84,.44,1) var(--d,0ms) both}
@keyframes bt-in{from{opacity:0;transform:translateY(10px) scale(.98)}to{opacity:1;transform:none}}
@media (hover:hover){div[class*="st-key-bt-"]:hover .pwc-bt{border-color:var(--pwc-bleu)}
  div[class*="st-key-bt-"]:hover .pwc-bt .go{opacity:1;transform:none}}
div[class*="st-key-bt-"]:has(button:active) .pwc-bt{background:var(--pwc-teinte)}
.pwc-bt .k{font-family:"IBM Plex Mono",monospace;font-size:.8rem;letter-spacing:.07em;text-transform:uppercase;
  color:var(--pwc-mu);display:flex;align-items:center;gap:.45rem}
.pwc-bt .k i{width:7px;height:7px;display:inline-block}
.pwc-bt .v{font-family:"IBM Plex Mono",monospace;font-variant-numeric:tabular-nums;font-size:1.9rem;font-weight:500;
  line-height:1.15;margin:.35rem 0 .1rem;letter-spacing:-.01em}
.pwc-bt.t-xl .v{font-size:3rem}
.pwc-bt.t-xl{min-height:262px}
.pwc-bt .d{font-size:.86rem;color:var(--pwc-mu)}
.pwc-bt .pd{font-family:"IBM Plex Mono",monospace;font-size:.78rem;color:var(--pwc-mu);margin-top:auto;padding-top:.3rem}
.pwc-bt .go{position:absolute;right:.8rem;top:.7rem;font-family:"Material Symbols Rounded";font-size:1.2rem;
  color:var(--pwc-bleu);opacity:0;transform:translateX(-4px);transition:opacity 150ms ease,transform 180ms cubic-bezier(.165,.84,.44,1)}
.pwc-bt .sp{position:relative;width:100%;flex:1;min-height:70px;margin-top:.6rem}
.pwc-bt .sp svg{position:absolute;inset:0;width:100%;height:100%;overflow:visible;
  animation:bt-trace 900ms cubic-bezier(.645,.045,.355,1) calc(var(--d,0ms) + 150ms) both}
@keyframes bt-trace{from{clip-path:inset(0 100% 0 0)}to{clip-path:inset(0 0 0 0)}}
.pwc-bt .sp .pt{position:absolute;width:8px;height:8px;border-radius:50%;transform:translate(-50%,-50%);
  box-shadow:0 0 0 3px var(--pwc-carte);animation:bt-in 240ms cubic-bezier(.165,.84,.44,1) calc(var(--d,0ms) + 1000ms) both}
.pwc-bt .ring{display:flex;align-items:center;gap:.9rem;margin-top:.3rem}
.pwc-bt .ring .v{margin-top:0}
.pwc-bt .an circle:last-child{animation:bt-anneau 900ms cubic-bezier(.645,.045,.355,1) calc(var(--d,0ms) + 150ms) both}
@keyframes bt-anneau{from{stroke-dashoffset:176}to{stroke-dashoffset:var(--off)}}
.pwc-bt .bx{display:grid;grid-template-columns:auto 1fr auto;gap:.35rem .6rem;align-items:center;margin-top:.55rem;font-size:.82rem}
.pwc-bt .bn{color:var(--pwc-tx);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:9rem}
.pwc-bt .bt{height:6px;background:var(--pwc-teinte);border-radius:3px;overflow:hidden}
.pwc-bt .bt i{display:block;height:100%;transform-origin:left;animation:bt-barre 600ms cubic-bezier(.645,.045,.355,1) calc(var(--d,0ms) + 200ms) both}
@keyframes bt-barre{from{transform:scaleX(0)}to{transform:scaleX(1)}}
.pwc-bt .bp{font-family:"IBM Plex Mono",monospace;font-variant-numeric:tabular-nums;color:var(--pwc-mu);font-size:.8rem}
/* tuile d'actions : lignes cliquables (vrais boutons, pas de calque) */
.st-key-bt-actions{background:var(--pwc-carte);border:1px solid var(--pwc-bo);border-radius:4px;padding:0 0 .6rem;
  animation:bt-in 320ms cubic-bezier(.165,.84,.44,1) 80ms both;gap:.35rem!important}
.st-key-bt-actions .pwc-bt{border:0;min-height:0;padding-bottom:.2rem;animation:none;background:transparent}
.st-key-bt-actions .stButton{position:static!important;padding:0 .8rem}
.st-key-bt-actions{flex:0 0 auto!important}
.st-key-bt-actions>div[data-testid="stElementContainer"]:first-child{flex:none!important}
.st-key-bt-actions .pwc-bt{height:auto;overflow:visible;min-height:2.9rem!important}
.st-key-bt-actions [data-testid="stMarkdownContainer"],.st-key-bt-actions [data-testid="stMarkdown"]{height:auto!important;min-height:2.9rem}
.st-key-bt-actions .stButton button{opacity:1;height:auto!important;min-height:2.6rem;justify-content:flex-start;position:relative;
  padding:.4rem 2.4rem .4rem .8rem!important;background:var(--pwc-teinte-or)!important;border:1px solid transparent!important;border-radius:3px}
.st-key-bt-actions .stButton button{align-items:center!important}
.st-key-bt-actions .stButton button>div{justify-content:flex-start;text-align:left;align-items:center}
.st-key-bt-actions .stButton button p{margin:0!important;line-height:1.3}
.st-key-bt-actions .stButton [data-testid="stMarkdownContainer"]{height:auto!important;min-height:0!important}
.st-key-bt-actions .stButton button::after{content:"arrow_forward";font-family:"Material Symbols Rounded";position:absolute;right:.8rem;
  top:50%;transform:translateY(-50%);color:var(--pwc-or-tx);font-size:1.15rem;transition:transform 180ms cubic-bezier(.165,.84,.44,1)}
@media (hover:hover){.st-key-bt-actions .stButton button:hover::after{transform:translate(3px,-50%)}}
.st-key-bt-actions .stButton button p{color:var(--pwc-or-tx)!important;font-weight:500}
.st-key-bt-actions .stButton button span{color:var(--pwc-or-tx)!important}
@media (hover:hover){.st-key-bt-actions .stButton button:hover{border-color:var(--pwc-or)!important}}
html[data-pwc-nuit] .st-key-bt-actions{background:#0D2449;border-color:#1E3D70;border-radius:0}
/* ============ C · fil de la journée ============ */
.pwc-bt.t-fil{min-height:100%}
.pwc-bt .fil{margin-top:.5rem;position:relative}
.pwc-bt .fil::before{content:"";position:absolute;left:3.45rem;top:.4rem;bottom:.4rem;width:1px;background:var(--pwc-bo)}
.pwc-bt .ev{display:grid;grid-template-columns:2.9rem 12px 1fr;gap:.55rem;align-items:center;padding:.28rem 0;font-size:.9rem;
  color:var(--pwc-tx);animation:bt-in 320ms cubic-bezier(.165,.84,.44,1) var(--d) both}
.pwc-bt .ev .h{font-family:"IBM Plex Mono",monospace;font-size:.8rem;color:var(--pwc-mu);font-variant-numeric:tabular-nums}
.pwc-bt .ev .o{width:9px;height:9px;border-radius:50%;position:relative;z-index:1;box-shadow:0 0 0 3px var(--pwc-carte)}
.pwc-bt .ev.vide{display:block;color:var(--pwc-mu)}
/* bandeau « en direct » (toutes les pages) */
.pwc-live{display:flex;align-items:center;gap:.8rem;background:var(--pwc-carte);border:1px solid var(--pwc-bo);border-radius:3px;
  padding:.35rem .7rem;margin:-.2rem 0 .6rem;overflow:hidden;font-size:.84rem}
.pwc-live .l{font-family:"IBM Plex Mono",monospace;font-size:.78rem;letter-spacing:.08em;text-transform:uppercase;color:var(--pwc-mu);
  display:flex;align-items:center;gap:.45rem;flex:0 0 auto}
.pwc-live .p{width:7px;height:7px;border-radius:50%;background:#178060;animation:bt-souffle 2.4s ease-in-out infinite}
@keyframes bt-souffle{50%{opacity:.3}}
.pwc-live .f{flex:1;overflow:hidden;-webkit-mask-image:linear-gradient(90deg,transparent,#000 4%,#000 92%,transparent)}
.pwc-live .r{display:inline-flex;gap:2.2rem;white-space:nowrap;animation:bt-defile 45s linear infinite}
.pwc-live:hover .r{animation-play-state:paused}
@keyframes bt-defile{from{transform:translateX(0)}to{transform:translateX(-50%)}}
.pwc-live .e{display:inline-flex;align-items:center;gap:.45rem;color:var(--pwc-tx)}
.pwc-live .e i{width:6px;height:6px;border-radius:50%;display:inline-block}
.pwc-live .e b{font-family:"IBM Plex Mono",monospace;font-weight:400;color:var(--pwc-mu);font-size:.8rem}
/* ============ B · salle de contrôle (thème de nuit) ============ */
html[data-pwc-nuit] .pwc-bt,html[data-pwc-nuit] div[data-testid="stMetric"],html[data-pwc-nuit] .pwc-live{
  background:#0D2449;border-color:#1E3D70;border-radius:0}
html[data-pwc-nuit] .pwc-bt::before,html[data-pwc-nuit] .pwc-bt::after,html[data-pwc-nuit] div[data-testid="stMetric"]::before,
html[data-pwc-nuit] div[data-testid="stMetric"]::after{content:"";position:absolute;width:9px;height:9px;border:1.5px solid #40C8FF;pointer-events:none}
html[data-pwc-nuit] .pwc-bt::before,html[data-pwc-nuit] div[data-testid="stMetric"]::before{top:-1px;left:-1px;border-right:0;border-bottom:0}
html[data-pwc-nuit] .pwc-bt::after,html[data-pwc-nuit] div[data-testid="stMetric"]::after{bottom:-1px;right:-1px;border-left:0;border-top:0}
html[data-pwc-nuit] div[data-testid="stMetric"]{position:relative}
html[data-pwc-nuit] .pwc-bt .v{color:#40C8FF!important}
html[data-pwc-nuit] .pwc-bt .v[style*="pwc-or"],html[data-pwc-nuit] .pwc-bt .v[style*="B42318"]{color:#FFA62B!important}
html[data-pwc-nuit] div[data-testid="stMetricValue"]{color:#40C8FF!important}
html[data-pwc-nuit] .pwc-bt.t-xl::after{width:9px}
html[data-pwc-nuit] .pwc-bt.t-xl{background-image:linear-gradient(90deg,transparent,rgba(64,200,255,.14) 50%,transparent);
  background-size:40% 100%;background-repeat:no-repeat;animation:bt-in 320ms cubic-bezier(.165,.84,.44,1) both,bt-balaye 1.4s linear .3s 1 both}
@keyframes bt-balaye{from{background-position:-60% 0}to{background-position:160% 0}}
html[data-pwc-nuit] .pwc-bt .ev .o{box-shadow:0 0 0 3px #0D2449}
html[data-pwc-nuit] .pwc-live .p{background:#3DDC97}
html[data-pwc-nuit] .pwc-bt .k,html[data-pwc-nuit] .pwc-live .l{color:#8FB4F0}
/* téléphone : une colonne, grande tuile en premier */
@media (max-width:640px){.pwc-bt.t-xl .v{font-size:2.4rem}.pwc-bt,.pwc-bt.t-xl{min-height:0}.pwc-bt .sp{min-height:56px;max-height:70px}
  .pwc-bt{padding:.7rem .85rem}.pwc-bt .v{font-size:1.6rem}.pwc-live{font-size:.8rem}}
@media (prefers-reduced-motion: reduce){.pwc-bt,.pwc-bt *,.pwc-live *{animation:none!important;transition:none!important}}
</style>"""


def injecter():
    st.markdown(CSS, unsafe_allow_html=True)
