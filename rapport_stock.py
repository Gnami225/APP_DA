"""Rapport de valorisation du stock pour la direction : PDF prêt à remettre + classeur Excel.

Une seule valeur par article et par magasin : prix moyen d'achat quand il existe, sinon prix saisi ou estimé. Les
prix manquants sont estimés automatiquement à la préparation du rapport (IA, puis achats similaires, puis prix de
la même famille). Le rapport n'indique pas l'origine des prix : ce détail reste dans l'écran « Valeur du stock »."""
from __future__ import annotations

import io
import re
from datetime import datetime

import pandas as pd
from reportlab.graphics.charts.barcharts import HorizontalBarChart
from reportlab.graphics.shapes import Drawing, String
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_RIGHT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import (CondPageBreak, KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table,
                                TableStyle)

from logic import as_text

ENCRE = colors.HexColor("#1d2430")
GRIS = colors.HexColor("#5b6474")
TRAIT = colors.HexColor("#c9c4b8")
FOND = colors.HexColor("#f4f1ea")
ORANGE = colors.HexColor("#f29200")
REEL = colors.HexColor("#1f5fa8")      # barres du graphique

_st = {
    "titre": ParagraphStyle("rs_t", fontName="Helvetica-Bold", fontSize=15, leading=18, textColor=ENCRE),
    "sous": ParagraphStyle("rs_s", fontName="Helvetica", fontSize=9, leading=12, textColor=GRIS),
    "h2": ParagraphStyle("rs_h2", fontName="Helvetica-Bold", fontSize=11.5, leading=14, textColor=ENCRE,
                         spaceBefore=4, spaceAfter=3),
    "txt": ParagraphStyle("rs_x", fontName="Helvetica", fontSize=8.5, leading=11, textColor=ENCRE),
    "note": ParagraphStyle("rs_n", fontName="Helvetica", fontSize=7.5, leading=9.5, textColor=GRIS),
    "th": ParagraphStyle("rs_th", fontName="Helvetica-Bold", fontSize=7.5, leading=9, textColor=colors.white),
    "thr": ParagraphStyle("rs_thr", fontName="Helvetica-Bold", fontSize=7.5, leading=9, textColor=colors.white,
                          alignment=TA_RIGHT),
    "td": ParagraphStyle("rs_td", fontName="Helvetica", fontSize=7.5, leading=9, textColor=ENCRE),
    "tdr": ParagraphStyle("rs_tdr", fontName="Helvetica", fontSize=7.5, leading=9, textColor=ENCRE, alignment=TA_RIGHT),
    "tdb": ParagraphStyle("rs_tdb", fontName="Helvetica-Bold", fontSize=7.5, leading=9, textColor=ENCRE),
    "tdbr": ParagraphStyle("rs_tdbr", fontName="Helvetica-Bold", fontSize=7.5, leading=9, textColor=ENCRE,
                           alignment=TA_RIGHT),
    "kl": ParagraphStyle("rs_kl", fontName="Helvetica", fontSize=8, leading=10, textColor=GRIS),
    "kv": ParagraphStyle("rs_kv", fontName="Helvetica-Bold", fontSize=15, leading=18, textColor=ENCRE),
    "kc": ParagraphStyle("rs_kc", fontName="Helvetica", fontSize=7.5, leading=9.5, textColor=GRIS),
    "visa": ParagraphStyle("rs_v", fontName="Helvetica-Bold", fontSize=8, leading=10, alignment=TA_CENTER),
}


def _f(v) -> str:
    """Montant en F CFA, espaces fines comme séparateur de milliers."""
    return f"{float(v or 0):,.0f}".replace(",", " ")


def _q(v) -> str:
    v = float(v or 0)
    return f"{v:,.0f}".replace(",", " ") if v == int(v) else f"{v:,.2f}".replace(",", " ").replace(".", ",")


def _e(t) -> str:
    return (as_text(t).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


# =========================================================================== données
def donnees(ctx, avec_materiel: bool = True, magasins: list[str] | None = None, estimer: bool = True) -> dict:
    """Tout ce dont le rapport a besoin. Les articles sans prix sont estimés d'abord (aucun article à 0)."""
    import stock_pilotage as SP
    import valorisation as V
    t = V.tableau(ctx, None)
    if magasins and len(t):
        t = t.loc[t["Magasin"].isin(magasins)]
    if len(t) and not avec_materiel:
        t = t.loc[~t["Matériel"]]
    n_ia = 0
    if estimer and len(t) and (t["Source du prix"] == "Sans prix").any():
        import ia
        if ia.disponible():
            try:
                n_ia = V.estimer(ctx, t, web=True)
            except Exception:  # noqa: BLE001  IA indisponible : on passe aux estimations par analogie
                n_ia = 0
            if n_ia:
                t2 = V.tableau(ctx, None)
                t = t2.loc[t2["Clé"].isin(t["Clé"]) & t2["Magasin"].isin(t["Magasin"].unique())]
    t, n_auto = _completer(ctx, t)
    e = SP.etat(ctx, None)
    if magasins and len(e):
        e = e.loc[e["Magasin"].isin(magasins)]
    noms = ctx.refs()["chantiers"]
    if len(t):
        t = t.assign(NomMag=t["Magasin"].map(lambda c: noms.get(c, c)))
    lignes = []
    for mag, x in (t.groupby("Magasin") if len(t) else []):
        s = _synth(x)
        ee = e.loc[e["Magasin"] == mag] if len(e) else e
        s.update({"code": mag, "nom": noms.get(mag, mag), **_alertes(ee)})
        lignes.append(s)
    lignes.sort(key=lambda s: -s["v"])
    tot = _synth(t) if len(t) else {}
    if tot:
        tot.update({k: sum(s[k] for s in lignes) for k in ("ruptures", "sous_seuil", "dormants")})
    n_restant = int((t["PU retenu"] <= 0).sum()) if len(t) else 0
    return {"t": t, "magasins": lignes, "total": tot, "avec_materiel": avec_materiel, "date": datetime.now(),
            "societe": _societe(ctx), "n_ia": n_ia, "n_auto": n_auto, "n_restant": n_restant}


_SANS_FAMILLE = re.compile(r"^\W*(sans famille|non class|autre|divers)", re.I)


def _alertes(ee: pd.DataFrame) -> dict:
    if not len(ee):
        return {"ruptures": 0, "sous_seuil": 0, "dormants": 0}
    return {"ruptures": int((ee["Statut"] == "🔴 Rupture").sum()),
            "sous_seuil": int((ee["Statut"] == "🟠 Sous le seuil").sum()),
            "dormants": int((ee["Statut"] == "⚪ Dormant").sum())}


def _completer(ctx, t: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """Prix encore manquants après l'IA : médiane des achats similaires de PWC (même unité), sinon médiane d'au
    moins 3 articles valorisés de la même famille et de la même unité. Sans base fiable, l'article reste sans prix
    (affiché « — ») : on n'invente pas un prix."""
    if not len(t) or not (t["PU retenu"] <= 0).any():
        return t, 0
    import prix
    import tarif_ia
    t = t.copy()
    connus = t.loc[t["PU retenu"] > 0]
    n = 0
    for i, r in t.loc[t["PU retenu"] <= 0].iterrows():
        u = prix.unite(r["Unité"])
        sim = tarif_ia.similaires(ctx, {"Désignation": r["Désignation"], "Référence": r["Référence"]}, n=8)
        pus = [x["prix_ht"] for x in sim if prix.unite(x["unite"]) == u and x["prix_ht"] > 0]
        f = as_text(r["Famille"])
        if not pus and f and not _SANS_FAMILLE.match(f) and not r["Matériel"]:
            # repli : médiane d'une VRAIE famille, même unité, au moins 3 articles (jamais pour le matériel)
            fam = connus.loc[(connus["Famille"].map(as_text) == f) & (connus["Unité"].map(prix.unite) == u)]
            pus = list(fam["PU retenu"]) if len(fam) >= 3 else []
        if pus:
            pu = float(pd.Series(pus).median())
            t.loc[i, ["PU retenu", "Valeur"]] = [round(pu, 2), pu * float(r["Stock"])]
            n += 1
    return t, n


def _synth(x: pd.DataFrame) -> dict:
    return {"n": len(x), "v": float(x["Valeur"].sum()), "v_mat": float(x.loc[x["Matériel"], "Valeur"].sum()),
            "n_mat": int(x["Matériel"].sum()), "n_fam": int(x["Famille"].map(as_text).replace("", None).nunique())}


def _societe(ctx) -> str:
    try:
        import achats
        return as_text(achats.params(ctx).get("Nom Société")) or "PUBLIC WORK CONTRACTOR (PWC)"
    except Exception:  # noqa: BLE001
        return "PUBLIC WORK CONTRACTOR (PWC)"


# =========================================================================== PDF
def _tab(data, cw, droite=(), total=False, zebre=True, entete=True):
    rows = []
    for i, r in enumerate(data):
        if entete and i == 0:
            rows.append([Paragraph(_e(c), _st["thr" if j in droite else "th"]) for j, c in enumerate(r)])
        else:
            gras = total and i == len(data) - 1
            rows.append([c if not isinstance(c, str) else
                         Paragraph(c, _st[("tdbr" if gras else "tdr") if j in droite else ("tdb" if gras else "td")])
                         for j, c in enumerate(r)])
    t = Table(rows, colWidths=cw, repeatRows=1 if entete else 0)
    s = [("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("TOPPADDING", (0, 0), (-1, -1), 2.2),
         ("BOTTOMPADDING", (0, 0), (-1, -1), 2.2), ("LEFTPADDING", (0, 0), (-1, -1), 3),
         ("RIGHTPADDING", (0, 0), (-1, -1), 3), ("LINEBELOW", (0, 0), (-1, -1), 0.3, TRAIT)]
    if entete:
        s.append(("BACKGROUND", (0, 0), (-1, 0), ENCRE))
    if zebre:
        s += [("BACKGROUND", (0, i), (-1, i), FOND) for i in range(2, len(rows) - (1 if total else 0), 2)]
    if total:
        s += [("LINEABOVE", (0, -1), (-1, -1), 1, ENCRE), ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#ffe7c2"))]
    t.setStyle(TableStyle(s))
    return t


def _carte(libelle, valeur, commentaire, w, accent=ENCRE):
    t = Table([[Paragraph(libelle, _st["kl"])], [Paragraph(valeur, _st["kv"])], [Paragraph(commentaire, _st["kc"])]],
              colWidths=[w])
    t.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.6, TRAIT), ("LINEBEFORE", (0, 0), (0, -1), 3, accent),
                           ("BACKGROUND", (0, 0), (-1, -1), colors.white), ("LEFTPADDING", (0, 0), (-1, -1), 7),
                           ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2)]))
    return t


def _cartes(s: dict, W: float, avec_materiel: bool, nb_mag: int | None = None):
    w = (W - 9 * mm) / 4
    mat = (f"Dont petit matériel de chantier : {_f(s['v_mat'])} F." if avec_materiel and s["v_mat"] else
           "Montant HT en F CFA.")
    c = [_carte("Valeur du stock", f"{_f(s['v'])} F", mat, w, ORANGE),
         _carte("Articles en stock", f"{s['n']}",
                (f"Répartis dans {nb_mag} magasin(s)." if nb_mag else f"{s['n_fam']} famille(s) d'articles."), w),
         _carte("Ruptures", f"{s.get('ruptures', 0)}", "Articles à zéro, déjà consommés sur le chantier.", w,
                colors.HexColor("#b3261e") if s.get("ruptures") else GRIS),
         _carte("Sous le seuil d'alerte", f"{s.get('sous_seuil', 0)}",
                f"{s.get('dormants', 0)} article(s) dormant(s), sans sortie récente.", w, GRIS)]
    t = Table([c], colWidths=[w] * 4, hAlign="LEFT")
    t.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 3 * mm),
                           ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    return t


def _graphe_magasins(mags: list[dict], W: float):
    """Barres horizontales : valeur du stock par magasin (12 premiers)."""
    m = mags[:12]
    if not m:
        return None
    h = 14 * len(m) + 30
    d = Drawing(W, h)
    c = HorizontalBarChart()
    c.x, c.y, c.width, c.height = 115, 22, W - 190, h - 28
    c.data = [[s["v"] / 1e6 for s in m][::-1]]
    c.categoryAxis.categoryNames = [s["nom"][:24] for s in m][::-1]
    c.categoryAxis.labels.fontName, c.categoryAxis.labels.fontSize = "Helvetica", 7
    c.categoryAxis.labels.dx = -4
    c.categoryAxis.strokeColor = TRAIT
    c.valueAxis.labels.fontName, c.valueAxis.labels.fontSize = "Helvetica", 7
    c.valueAxis.valueMin = 0
    c.valueAxis.strokeColor = TRAIT
    c.valueAxis.gridStrokeColor = colors.HexColor("#ebe7de")
    c.valueAxis.visibleGrid = True
    c.bars[0].fillColor = REEL
    c.bars.strokeColor = None
    c.barWidth = 9
    d.add(c)
    for i, s in enumerate(m[::-1]):
        y = c.y + (i + 0.5) * c.height / len(m) - 3
        d.add(String(W - 70, y, f"{s['v'] / 1e6:,.1f} M".replace(",", " ").replace(".", ","),
                     fontName="Helvetica-Bold", fontSize=7, fillColor=ENCRE))
    d.add(String(10, 3, "En millions de F CFA", fontName="Helvetica", fontSize=6.5, fillColor=GRIS))
    return d


def _pied(societe: str, titre: str, imprime: str):
    def f(canvas, doc):
        canvas.saveState()
        w, h = doc.pagesize
        canvas.setStrokeColor(ORANGE)
        canvas.setLineWidth(2)
        canvas.line(12 * mm, h - 8 * mm, 32 * mm, h - 8 * mm)
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(GRIS)
        canvas.drawRightString(w - 12 * mm, h - 8.5 * mm, f"Édité le {imprime}")
        canvas.drawString(12 * mm, 7 * mm, f"{societe} · Document interne — confidentiel")
        canvas.drawRightString(w - 12 * mm, 7 * mm, f"{titre} — page {doc.page}")
        canvas.restoreState()
    return f


def _entete(d: dict, titre: str, sous: str, W: float):
    import pdf
    logo = pdf._logo_flowable(max_w=46 * mm, max_h=17 * mm)
    bloc = [Paragraph(titre, _st["titre"]), Paragraph(sous, _st["sous"])]
    t = Table([[logo or "", bloc]], colWidths=[52 * mm, W - 52 * mm], hAlign="LEFT")
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                           ("LINEBELOW", (0, 0), (-1, 0), 0.8, ENCRE), ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]))
    return t


def _articles(x: pd.DataFrame, W: float, avec_magasin: bool = False):
    x = x.sort_values(["Valeur", "Désignation"], ascending=[False, True])
    cols = (["Magasin"] if avec_magasin else []) + ["Désignation", "Référence", "Famille", "Unité", "Stock",
                                                    "Prix unitaire", "Valeur"]
    data = [cols]
    for r in x.to_dict("records"):
        data.append(([_e(r["NomMag"])] if avec_magasin else []) + [
            _e(r["Désignation"]), _e(r["Référence"]), _e(r["Famille"]), _e(r["Unité"]), _q(r["Stock"]),
            _f(r["PU retenu"]) if r["PU retenu"] else "—", _f(r["Valeur"]) if r["Valeur"] else "—"])
    data.append(([""] if avec_magasin else []) + [f"Total ({len(x)} article{'s' if len(x) > 1 else ''})", "", "",
                                                  "", "", "", _f(x["Valeur"].sum())])
    base = [0.31, 0.17, 0.14, 0.07, 0.08, 0.11, 0.12]
    if avec_magasin:
        base = [0.13] + [b * 0.87 for b in base]
    d0 = 1 if avec_magasin else 0
    return _tab(data, [W * b for b in base], droite={4 + d0, 5 + d0, 6 + d0}, total=True)


def pdf_direction(d: dict, auteur: str = "") -> bytes:
    """Rapport complet : synthèse tous magasins puis une section par magasin."""
    buf = io.BytesIO()
    W = landscape(A4)[0] - 24 * mm
    imprime = d["date"].strftime("%d/%m/%Y à %H:%M")
    titre_doc = f"Valorisation du stock au {d['date']:%d/%m/%Y}"
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=12 * mm, rightMargin=12 * mm, topMargin=12 * mm,
                            bottomMargin=13 * mm, title=titre_doc, author=d["societe"])
    s, mags, t = d["total"], d["magasins"], d["t"]
    perim = "petit matériel de chantier inclus" if d["avec_materiel"] else "consommables seuls"
    story = [_entete(d, "RAPPORT DE VALORISATION DU STOCK",
                     f"Situation au <b>{d['date']:%d/%m/%Y}</b> · {len(mags)} magasin(s) · {perim} · montants HT "
                     "en F CFA", W), Spacer(1, 4 * mm)]
    if not s:
        story.append(Paragraph("Aucun article en stock dans le périmètre choisi.", _st["txt"]))
        doc.build(story)
        return buf.getvalue()

    # ---- 1. synthèse
    story += [_cartes(s, W, d["avec_materiel"], len(mags)), Spacer(1, 3 * mm)]
    lecture = f"Au {d['date']:%d/%m/%Y}, le stock des magasins est valorisé à <b>{_f(s['v'])} F HT</b> pour {s['n']} articles."
    if len(mags) > 1 and s["v"]:
        p1 = mags[0]["v"] / s["v"] * 100
        lecture += f" Le magasin <b>{_e(mags[0]['nom'])}</b> en concentre {p1:.0f} %"
        lecture += (f", suivi de <b>{_e(mags[1]['nom'])}</b> ({mags[1]['v'] / s['v'] * 100:.0f} %)." if len(mags) > 1
                    else ".")
    top = t.nlargest(5, "Valeur")
    if s["v"] and len(top):
        lecture += (f" Les 5 premiers articles représentent {top['Valeur'].sum() / s['v'] * 100:.0f} % de la "
                    "valeur.")
    story += [Paragraph(lecture, _st["txt"]), Spacer(1, 3 * mm)]

    # ---- 2. par magasin
    story.append(Paragraph("Valeur par magasin", _st["h2"]))
    data = [["Magasin", "Articles", "Valeur du stock", "Part du total", "Ruptures", "Sous le seuil", "Dormants"]]
    for m in mags:
        data.append([f"<b>{_e(m['nom'])}</b>", str(m["n"]), f"<b>{_f(m['v'])}</b>",
                     f"{m['v'] / s['v'] * 100:.0f} %" if s["v"] else "", str(m["ruptures"] or "—"),
                     str(m["sous_seuil"] or "—"), str(m["dormants"] or "—")])
    data.append(["Total", str(s["n"]), _f(s["v"]), "100 %", str(s["ruptures"] or "—"), str(s["sous_seuil"] or "—"),
                 str(s["dormants"] or "—")])
    cw = [W * x for x in (0.30, 0.10, 0.18, 0.11, 0.10, 0.11, 0.10)]
    story.append(_tab(data, cw, droite={1, 2, 3, 4, 5, 6}, total=True))
    g = _graphe_magasins(mags, W)
    if g and len(mags) > 1:
        story += [Spacer(1, 3 * mm), KeepTogether([Paragraph("Répartition de la valeur", _st["h2"]), g])]

    # ---- 3. familles (tous magasins) + points d'attention
    fam = (t.assign(Famille=t["Famille"].map(lambda f: as_text(f) or "Non classé"))
           .groupby("Famille").agg(n=("Valeur", "size"), v=("Valeur", "sum")).sort_values("v", ascending=False))
    data = [["Famille d'articles", "Articles", "Valeur", "Part"]]
    for f, r in fam.head(10).iterrows():
        data.append([_e(f), str(int(r["n"])), _f(r["v"]), f"{r['v'] / s['v'] * 100:.0f} %" if s["v"] else ""])
    if len(fam) > 10:
        reste = fam.iloc[10:]
        data.append([f"Autres familles ({len(reste)})", str(int(reste["n"].sum())), _f(reste["v"].sum()),
                     f"{reste['v'].sum() / s['v'] * 100:.0f} %" if s["v"] else ""])
    t_fam = _tab(data, [W * 0.26, W * 0.07, W * 0.11, W * 0.06], droite={1, 2, 3})
    pts = []
    if s["ruptures"]:
        pts.append(f"<b>{s['ruptures']} article(s) en rupture</b> : à réapprovisionner si le besoin chantier "
                   "continue.")
    if s["sous_seuil"]:
        pts.append(f"<b>{s['sous_seuil']} article(s) sous le seuil d'alerte</b>.")
    if s["dormants"]:
        pts.append(f"<b>{s['dormants']} article(s) dormant(s)</b> (sans sortie récente) : capital immobilisé, à "
                   "réaffecter vers un autre chantier ou à écouler.")
    if d["avec_materiel"] and s["v_mat"] and s["v"]:
        pts.append(f"Petit matériel de chantier (étais, dokas, échafaudages…) : {_f(s['v_mat'])} F "
                   f"({s['v_mat'] / s['v'] * 100:.0f} % de la valeur), le reste étant des consommables.")
    pts = pts or ["Aucun point bloquant."]
    attention = [Paragraph("Points d'attention", _st["h2"])] + [Paragraph("• " + p, _st["txt"]) for p in pts]
    bloc = Table([[[Paragraph("Valeur par famille d'articles", _st["h2"]), t_fam], attention]],
                 colWidths=[W * 0.52, W * 0.48], hAlign="LEFT")
    bloc.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                              ("RIGHTPADDING", (0, 0), (0, 0), 8 * mm)]))
    story += [Spacer(1, 2 * mm), CondPageBreak(55 * mm), bloc]

    # ---- 4. principaux articles
    story += [Spacer(1, 3 * mm), CondPageBreak(60 * mm),
              Paragraph("Les articles qui pèsent le plus dans la valeur", _st["h2"]),
              _articles(t.loc[t["Valeur"] > 0].nlargest(15, "Valeur"), W, avec_magasin=True)]

    # ---- 5. méthode + visas
    meth = (f"Stock arrêté au {d['date']:%d/%m/%Y} d'après les mouvements enregistrés (inventaires, entrées, sorties, "
            "transferts), valorisé au prix unitaire HT de chaque article.")
    visas = Table([[Paragraph("ÉTABLI PAR", _st["visa"]), Paragraph("VISA RESPONSABLE SUPPLY CHAIN", _st["visa"]),
                    Paragraph("VISA DIRECTION", _st["visa"])],
                   [Paragraph(_e(auteur), _st["kc"]), "", ""]], colWidths=[W / 3] * 3, rowHeights=[None, 18 * mm])
    visas.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.6, TRAIT), ("BACKGROUND", (0, 0), (-1, 0), FOND),
                               ("VALIGN", (0, 1), (-1, 1), "TOP")]))
    story += [Spacer(1, 4 * mm), KeepTogether([Paragraph(meth, _st["note"]), Spacer(1, 3 * mm), visas])]

    # ---- 6. une section par magasin
    for m in mags:
        x = t.loc[t["Magasin"] == m["code"]]
        story += [PageBreak(), _entete(d, f"MAGASIN {_e(m['nom']).upper()}",
                                       f"Valorisation au <b>{d['date']:%d/%m/%Y}</b> · {m['n']} article(s) en stock · "
                                       f"{perim}", W), Spacer(1, 4 * mm),
                  _cartes(m, W, d["avec_materiel"]), Spacer(1, 3 * mm)]
        fm = (x.assign(Famille=x["Famille"].map(lambda f: as_text(f) or "Non classé"))
              .groupby("Famille").agg(n=("Valeur", "size"), v=("Valeur", "sum")).sort_values("v", ascending=False))
        if len(fm) > 1:
            data = [["Famille", "Articles", "Valeur", "Part"]]
            for f, r in fm.head(10).iterrows():
                data.append([_e(f), str(int(r["n"])), _f(r["v"]), f"{r['v'] / m['v'] * 100:.0f} %" if m["v"] else ""])
            story += [Paragraph("Par famille d'articles", _st["h2"]),
                      _tab(data, [W * 0.3, W * 0.08, W * 0.14, W * 0.07], droite={1, 2, 3}), Spacer(1, 3 * mm)]
        story += [Paragraph("Détail des articles", _st["h2"]), _articles(x, W)]

    pied = _pied(d["societe"], titre_doc, imprime)
    doc.build(story, onFirstPage=pied, onLaterPages=pied)
    return buf.getvalue()


# =========================================================================== Excel
def excel_direction(d: dict) -> bytes:
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    s, mags, t = d["total"], d["magasins"], d["t"]
    b = io.BytesIO()
    ren = {"NomMag": "Magasin ", "PU retenu": "Prix unitaire HT (F)", "Valeur": "Valeur HT (F)"}
    cols = ["Magasin ", "Famille", "Code Article", "Désignation", "Référence", "Unité", "Stock",
            "Prix unitaire HT (F)", "Valeur HT (F)"]
    with pd.ExcelWriter(b, engine="openpyxl") as w:
        kpi = pd.DataFrame([
            ("Date de situation", d["date"].strftime("%d/%m/%Y %H:%M")),
            ("Périmètre", "Petit matériel de chantier inclus" if d["avec_materiel"] else "Consommables seuls"),
            ("Valeur du stock HT (F)", round(s.get("v", 0))), ("Articles en stock", s.get("n", 0)),
            ("Magasins", len(mags)), ("Ruptures", s.get("ruptures", 0)), ("Sous le seuil", s.get("sous_seuil", 0)),
            ("Dormants", s.get("dormants", 0))], columns=["Indicateur", "Valeur"])
        kpi.to_excel(w, index=False, sheet_name="SYNTHESE")
        pm = pd.DataFrame([{"Magasin": m["nom"], "Articles": m["n"], "Valeur du stock HT (F)": round(m["v"]),
                            "Part du total %": round(m["v"] / s["v"] * 100, 1) if s.get("v") else 0,
                            "Ruptures": m["ruptures"], "Sous le seuil": m["sous_seuil"], "Dormants": m["dormants"]}
                           for m in mags])
        pm.to_excel(w, index=False, sheet_name="SYNTHESE", startrow=len(kpi) + 3)
        det = (t.drop(columns=["Magasin"]).rename(columns=ren)[cols].rename(columns={"Magasin ": "Magasin"})
               if len(t) else pd.DataFrame(columns=[c.strip() for c in cols]))
        if len(det):  # article sans base de prix : case vide plutôt que 0
            vide = det["Prix unitaire HT (F)"] <= 0
            det.loc[vide, ["Prix unitaire HT (F)", "Valeur HT (F)"]] = None
        det.sort_values(["Magasin", "Valeur HT (F)"], ascending=[True, False]).to_excel(w, index=False,
                                                                                        sheet_name="DETAIL")
        pris = {"SYNTHESE", "DETAIL"}
        for m in mags:
            nom = re.sub(r"[\[\]:*?/\\]", " ", m["nom"])[:28].strip() or m["code"]
            while nom.upper() in pris:
                nom = nom[:25] + "_2"
            pris.add(nom.upper())
            x = det.loc[det["Magasin"] == m["nom"]]
            x.sort_values("Valeur HT (F)", ascending=False).to_excel(w, index=False, sheet_name=nom)
        for ws in w.book.worksheets:
            for row in ws.iter_rows():
                for c in row:
                    if isinstance(c.value, (int, float)) and abs(c.value) >= 1000:
                        c.number_format = "# ##0"
            for i, col in enumerate(ws.columns, start=1):
                lg = max((len(as_text(c.value)) for c in col), default=8)
                ws.column_dimensions[get_column_letter(i)].width = min(max(10, lg + 2), 48)
            for r in [1] + ([len(kpi) + 4] if ws.title == "SYNTHESE" else []):
                for c in ws[r]:
                    if c.value is not None:
                        c.font = Font(bold=True, color="FFFFFF")
                        c.fill = PatternFill("solid", fgColor="1D2430")
                        c.alignment = Alignment(vertical="center", wrap_text=True)
            ws.freeze_panes = "A2" if ws.title != "SYNTHESE" else None
    return b.getvalue()
