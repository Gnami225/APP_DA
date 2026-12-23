"""Génération de la fiche DA au format du modèle PWC (SC/ADM/LOG/QHSE/TECH-PWC-ExB-01)."""
from __future__ import annotations

import io
import re
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import (KeepTogether, Image, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table,
                                TableStyle)

import pandas as pd
from logic import as_text, fmt_date, fmt_dh, to_num

NOIR = colors.black  # fiche 100 % noir sur blanc : aucun aplat, économie d'encre
GRID = colors.black
HERE = Path(__file__).resolve().parent


def find_logo() -> Path | None:
    """logo.png, logo.jpg ou logo.jpeg (majuscules acceptées) à côté du code."""
    for f in sorted(HERE.iterdir()):
        if f.is_file() and f.stem.lower() == "logo" and f.suffix.lower() in (".png", ".jpg", ".jpeg"):
            return f
    return None


def _logo_flowable(max_w=38 * mm, max_h=19 * mm):
    path = find_logo()
    if not path:
        return ""
    from PIL import Image as PILImage

    with PILImage.open(path) as im:
        w, h = im.size
    scale = min(max_w / w, max_h / h)  # proportions du logo respectées
    return Image(str(path), width=w * scale, height=h * scale)
NB_LIGNES_MIN = 15  # le formulaire papier comporte 15 lignes

_s = {
    "cell": ParagraphStyle("cell", fontName="Helvetica", fontSize=8.5, leading=10),
    "cellc": ParagraphStyle("cellc", fontName="Helvetica", fontSize=8.5, leading=10, alignment=TA_CENTER),
    "lab": ParagraphStyle("lab", fontName="Helvetica-Bold", fontSize=8.5, leading=10),
    "th": ParagraphStyle("th", fontName="Helvetica-Bold", fontSize=7.5, leading=9,
                         alignment=TA_CENTER, textColor=NOIR),
    "sec": ParagraphStyle("sec", fontName="Helvetica-Bold", fontSize=10, leading=12,
                          textColor=NOIR, spaceBefore=6, spaceAfter=3),
    "t1": ParagraphStyle("t1", fontName="Helvetica-Bold", fontSize=12, leading=14, alignment=TA_CENTER),
    "t2": ParagraphStyle("t2", fontName="Helvetica-Bold", fontSize=10, leading=12, alignment=TA_CENTER),
    "ref": ParagraphStyle("ref", fontName="Helvetica", fontSize=7, leading=9),
    "small": ParagraphStyle("small", fontName="Helvetica", fontSize=7.5, leading=9, textColor=NOIR),
}


def _p(text, style="cell"):
    t = as_text(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\n", "<br/>")
    return Paragraph(t, _s[style])


def _qte(v) -> str:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return as_text(v)
    return (f"{f:,.3f}".rstrip("0").rstrip(".")).replace(",", " ").replace(".", ",")


def _cachet_direction(doc: dict, mot: str, style: str) -> Paragraph:
    """Case visa quand la Direction valide elle-même : « VALIDÉ(E) PAR LA DIRECTION GÉNÉRALE », nom, date et heure en
    gras, puis « Validé à distance »."""
    esc = lambda t: as_text(t).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    quand = pd.to_datetime(as_text(doc.get("Validé le")) or as_text(doc.get("Date validation")), errors="coerce")
    heure = (f"le {quand:%d/%m/%Y} à {quand:%Hh%M}" if pd.notna(quand) and as_text(doc.get("Validé le"))
             else f"le {fmt_date(doc.get('Date validation'))}")
    return Paragraph(f"<b>{mot} PAR LA {esc(doc.get('Validé en tant que')).upper()}</b><br/>"
                     f"<b>{esc(doc.get('Validé par'))}</b><br/><b>{esc(heure)}</b><br/>Validé à distance", _s[style])


def build_pdf(da: dict, lignes: list[dict], refs: dict) -> bytes:
    """da : ligne de la table DA ; lignes : ses articles ; refs : libellés chantiers / services.
    Les articles annulés (retirés de la DA ou ramenés à une quantité 0) ne sont pas imprimés."""
    def _active(l) -> bool:
        if as_text(l.get("Statut ligne")) == "Annulée":
            return False
        try:
            return float(str(l.get("Quantité")).replace(",", ".")) > 0
        except (TypeError, ValueError):
            return True  # quantité illisible : on l'imprime telle quelle
    lignes = sorted([l for l in lignes if _active(l)], key=lambda l: (to_num(l.get("N° Ligne")) or 0))
    buf = io.BytesIO()
    W = 180 * mm
    statut = as_text(da.get("Statut"))
    numero = as_text(da.get("N° DA"))

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(NOIR)
        canvas.drawString(15 * mm, 9 * mm, f"{numero}  —  Statut : {statut}")
        canvas.drawRightString(195 * mm, 9 * mm, f"Page {doc.page}")
        tampon = {"Validée DG": "VALIDÉE DG", "Validée": "VALIDÉE", "Rejetée": "REJETÉE",
                  "Validée Resp. service": "VISA RESP. SERVICE"}.get(statut)
        if tampon:
            canvas.setFont("Helvetica-Bold", 11)
            canvas.setFillColor(NOIR)
            canvas.drawRightString(195 * mm, 287 * mm, tampon)
        canvas.restoreState()

    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm,
                            topMargin=12 * mm, bottomMargin=15 * mm,
                            title=numero or "Demande d'achat", author="PWC")
    lignes = sorted(lignes, key=lambda l: float(l.get("N° Ligne") or 0))

    def compose(n_vides: int, compact: int) -> list:
        """compact : 0 = normal ; 1, 2, 3 = interlignes et police du détail resserrés pour tenir sur 1 page."""
        story = []
        pad = (4, 2, 1.5, 1)[compact]
        taille = (8.5, 8, 7.2, 6.5)[compact]
        sl = ParagraphStyle(f"dl{compact}", parent=_s["cell"], fontSize=taille, leading=taille + 1.4)
        sc = ParagraphStyle(f"dc{compact}", parent=_s["cellc"], fontSize=taille, leading=taille + 1.4)

        def cel(v, centre=False):
            t = as_text(v).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            return Paragraph(t, sc if centre else sl)

        # ---- en-tête documentaire
        logo = _logo_flowable()
        ref = _p("Référence : SC/ADM/LOG/QHSE/TECH-PWC-ExB-01\nCréation : 05/11/2025\nRévision :\n"
                 "Accessibilité : Tous les services\nVersion : 01", "ref")
        head = Table([[logo, _p("ASSURER LES COMMANDES", "t1"), ref],
                      ["", _p("FICHE D’EXPRESSION DE BESOIN OU DE DEMANDE D’ACHAT", "t2"), ""]],
                     colWidths=[42 * mm, 88 * mm, 50 * mm], rowHeights=[11 * mm, 11 * mm])
        head.setStyle(TableStyle([
            ("GRID", (0, 0), (-1, -1), 0.8, GRID),
            ("SPAN", (0, 0), (0, 1)), ("SPAN", (2, 0), (2, 1)),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("ALIGN", (0, 0), (0, 1), "CENTER"),
        ]))
        story += [head, Paragraph("INFORMATIONS DE LA DEMANDE", _s["sec"])]

        chantier = as_text(da.get("Chantier"))
        service = as_text(da.get("Service Demandeur"))
        info = Table([
            [_p("DEMANDE D'ACHAT N°", "lab"), _p(numero, "lab"),
             _p("CHANTIER", "lab"), _p(refs.get("chantiers", {}).get(chantier, chantier))],
            [_p("DATE", "lab"), _p(fmt_date(da.get("Date DA"))), _p("CODE DA", "lab"), _p(da.get("Code DA"))],
            [_p("SERVICE DEMANDEUR", "lab"), _p(refs.get("services", {}).get(service, service)),
             _p("NOM DU RESPONSABLE DU SERVICE DEMANDEUR", "lab"), _p(da.get("Responsable"))],
            [_p("PRIORITÉ", "lab"), _p(da.get("Priorité")), _p("DATE DE BESOIN", "lab"), _p(fmt_date(da.get("Date besoin")))],
        ], colWidths=[38 * mm, 52 * mm, 38 * mm, 52 * mm])
        info.setStyle(TableStyle([
            ("GRID", (0, 0), (-1, -1), 0.8, GRID),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ]))
        story += [info, Paragraph("DÉTAIL DES BESOINS", _s["sec"])]

        # ---- lignes d'articles
        th = ["N°", "CODE PARC", "DÉSIGNATION", "RÉFÉRENCE", "COLISAGE\n(unité / ml / kg)", "QUANTITÉ", "USAGE"]
        data = [[_p(h, "th") for h in th]]
        for l in lignes:
            data.append([cel(l.get("N° Ligne"), True), cel(l.get("Code_Parc"), True),
                         cel(l.get("Désignation")), cel(l.get("Référence"), True),
                         cel(l.get("Colisage"), True), cel(_qte(l.get("Quantité")), True),
                         cel(l.get("Usage"))])
        for n in range(len(lignes) + 1, len(lignes) + n_vides + 1):
            data.append([cel(n, True), "", "", "", "", "", ""])
        det = Table(data, colWidths=[8 * mm, 17 * mm, 48 * mm, 24 * mm, 20 * mm, 18 * mm, 45 * mm],
                    repeatRows=1)
        det.setStyle(TableStyle([
            ("GRID", (0, 0), (-1, -1), 0.8, GRID),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("TOPPADDING", (0, 1), (-1, -1), pad),
            ("BOTTOMPADDING", (0, 1), (-1, -1), pad),
        ]))
        story += [det]

        # ---- visas
        titre_visas = Paragraph("VISAS", _s["sec"])
        v_dem = _p(f"Nom : {as_text(da.get('Demandeur'))}\nDate : {fmt_dh(as_text(da.get('Créé le')) or da.get('Date DA'))}\nSignature :")
        visa_resp = as_text(da.get("Visa Resp. service"))
        v_resp = _p(f"Nom : {visa_resp or as_text(da.get('Responsable'))}\n"
                    f"Date : {fmt_dh(da.get('Date visa Resp. service'))}\n"
                    + ("Validé à distance" if visa_resp else "Signature :"))
        dg_ok = statut in ("Validée DG", "Validée")
        qualite = as_text(da.get("Validé en tant que"))
        if dg_ok and qualite:  # validée par la Direction elle-même : cachet en gras, nom, date et heure
            v_val = _cachet_direction(da, "VALIDÉE", "cell")
        else:
            v_val = _p(f"Nom : {as_text(da.get('Validé par')) if dg_ok else ''}\n"
                       f"Date : {fmt_dh(as_text(da.get('Validé le')) or da.get('Date validation')) if dg_ok else ''}\n"
                       + ("Validé à distance" if dg_ok else "Signature :"))
        visas = Table([[_p(h, "th") for h in ["LE DEMANDEUR", "VISA RESPONSABLE DU SERVICE",
                                               "VALIDATION DIRECTION GÉNÉRALE"]],
                       [v_dem, v_resp, v_val]],
                      colWidths=[60 * mm] * 3, rowHeights=[None, (30, 24, 20, 18)[compact] * mm])
        visas.setStyle(TableStyle([
            ("GRID", (0, 0), (-1, -1), 0.8, GRID),
            ("VALIGN", (0, 0), (-1, 0), "MIDDLE"), ("VALIGN", (0, 1), (-1, 1), "TOP"),
        ]))
        story.append(KeepTogether([titre_visas, visas]))  # le bloc des visas ne se coupe jamais

        obs = as_text(da.get("Observations"))
        if obs:
            story += [Spacer(1, 3 * mm), _p(f"Observations : {obs}")]
        if statut == "Rejetée" and as_text(da.get("Motif rejet")):
            story += [Spacer(1, 2 * mm), _p(f"Motif du rejet : {as_text(da.get('Motif rejet'))}")]


        return story

    def hauteur(story) -> float:
        h = 0.0
        for f in story:
            if isinstance(f, KeepTogether):
                h += hauteur(f._content)
            else:
                h += f.wrap(doc.width, doc.height)[1] + f.getSpaceBefore() + f.getSpaceAfter()
        return h

    # Une seule page tant que les 15 lignes du formulaire ne sont pas toutes remplies : les cases grandissent
    # avec le texte, et les lignes vides ne complètent que la place restante (quitte à ne pas les afficher).
    # Au-delà de 15 articles, la fiche continue sur une 2e page.
    dispo = doc.height - 12 - 2 * mm
    if len(lignes) < NB_LIGNES_MIN:
        compact = next((c for c in range(4) if hauteur(compose(0, c)) <= dispo), 3)
        base = hauteur(compose(0, compact))
        h_vide = hauteur(compose(1, compact)) - base
        n = max(0, min(NB_LIGNES_MIN - len(lignes), int((dispo - base) // h_vide) if h_vide > 0 else 0))
        story = compose(n, compact)
    else:
        story = compose(0, 0)

    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()


# =========================================================================== BON DE COMMANDE
from datetime import datetime

from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import landscape

from logic import fmt_montant, montant_ligne, to_num

_s.update({
    "bc_t": ParagraphStyle("bc_t", fontName="Helvetica-Bold", fontSize=13, leading=16, alignment=TA_CENTER),
    "bc_c": ParagraphStyle("bc_c", fontName="Helvetica", fontSize=7.5, leading=9.5, alignment=TA_CENTER),
    "bc_l": ParagraphStyle("bc_l", fontName="Helvetica", fontSize=8, leading=10),
    "bc_lb": ParagraphStyle("bc_lb", fontName="Helvetica-Bold", fontSize=8, leading=9.5),
    "bc_cb": ParagraphStyle("bc_cb", fontName="Helvetica-Bold", fontSize=8.5, leading=10, alignment=TA_CENTER),
    "bc_num": ParagraphStyle("bc_num", fontName="Helvetica-Bold", fontSize=11, leading=13, alignment=TA_CENTER),
    "bc_r": ParagraphStyle("bc_r", fontName="Helvetica", fontSize=8, leading=9.5, alignment=TA_RIGHT),
    "bc_rb": ParagraphStyle("bc_rb", fontName="Helvetica-Bold", fontSize=8.5, leading=10, alignment=TA_RIGHT),
    "bc_i": ParagraphStyle("bc_i", fontName="Helvetica-BoldOblique", fontSize=7.5, leading=9, alignment=TA_CENTER),
    "bc_act": ParagraphStyle("bc_act", fontName="Helvetica", fontSize=6, leading=7),
})
NB_LIGNES_BC = 30


def _pied_pwc(nom_societe: str, titre: str, statut_txt: str = ""):
    imprime = datetime.now().strftime("%d/%m/%Y %H:%M")

    def footer(canvas, doc):
        canvas.saveState()
        w, h = doc.pagesize
        canvas.setFont("Helvetica", 7)
        canvas.drawRightString(w - 12 * mm, h - 7 * mm, f"Imprimé le {imprime}")
        canvas.drawString(12 * mm, 7 * mm, nom_societe)
        canvas.drawRightString(w - 12 * mm, 7 * mm, f"{titre} — Page {doc.page}")
        if statut_txt:
            canvas.setFont("Helvetica-Bold", 9)
            canvas.drawString(12 * mm, h - 7 * mm, statut_txt)
        canvas.restoreState()
    return footer


def _bloc_logo(param: dict, max_w=52 * mm):
    return _logo_flowable(max_w=max_w, max_h=18 * mm)  # le logo PWC contient déjà les activités


def build_bc_pdf(bc: dict, lignes: list[dict], param: dict, chantier_nom: str = "", annexe: list[dict] | None = None) -> bytes:
    """Bon de commande au format PWC : noir sur blanc, 1 page (lignes vides jusqu'à 26).
    Statut « Estimatif » : BC à prix estimés (tarification IA), mention non contractuelle et annexe des sources."""
    buf = io.BytesIO()
    numero = as_text(bc.get("N° BC"))
    statut = as_text(bc.get("Statut"))
    societe = as_text(param.get("Nom Société")) or "PUBLIC WORK CONTRACTOR (PWC)"
    avert = {"Annulé": "BC ANNULÉ", "Rejeté": "BC REJETÉ", "Émis": "EN ATTENTE DE VALIDATION",
             "Estimatif": "PRIX ESTIMÉS — DOCUMENT INTERNE NON CONTRACTUEL"}.get(statut, "")
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=12 * mm, rightMargin=12 * mm,
                            topMargin=11 * mm, bottomMargin=12 * mm, title=numero or "Bon de commande", author=societe)
    cw = [50 * mm, 27 * mm, 18 * mm, 12 * mm, 13 * mm, 20 * mm, 11 * mm, 11 * mm, 24 * mm]   # 186 mm
    W1, W2, W3 = 64 * mm, 84 * mm, 38 * mm

    # ---- en-tête
    soc = _p(f"REG. COMMERCE {as_text(param.get('Reg. Commerce'))}\nNCC : {as_text(param.get('N° CC'))}\n"
             f"{as_text(param.get('Adresse'))}\nEmail : {as_text(param.get('Email'))}", "bc_c")
    num = Table([[_p("N°", "bc_cb")], [_p(numero, "bc_num")]], colWidths=[W3], rowHeights=[11 * mm, 9 * mm])
    num.setStyle(TableStyle([("LINEBELOW", (0, 0), (-1, 0), 0.8, GRID), ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]))
    dat = Table([[_p("DATE", "bc_cb")], [_p(fmt_date(bc.get("Date BC")), "bc_cb")]], colWidths=[W3],
                rowHeights=[9 * mm, 8 * mm])
    dat.setStyle(TableStyle([("LINEBELOW", (0, 0), (-1, 0), 0.8, GRID), ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]))
    ch = as_text(bc.get("Chantier"))
    head = Table([
        [_bloc_logo(param), _p("BON DE COMMANDE ESTIMATIF" if statut == "Estimatif" else "BON DE COMMANDE", "bc_t"), num],
        [soc, _p(f"<b>CHANTIER :</b>   {chantier_nom or ch}" + (f" ({ch})" if chantier_nom and chantier_nom != ch else ""),
                 "bc_l"), dat],
        [_p(f"Tél : {as_text(param.get('Téléphone'))}", "bc_l"),
         _p(f"<b>Magasin :</b>   {as_text(bc.get('Magasin'))}", "bc_l"), ""],
        [_p(f"<b>Fournisseur :</b>   {as_text(bc.get('Fournisseur'))}", "bc_l"),
         _p(f"<b>DA N° :</b>   {as_text(bc.get('N° DA'))}", "bc_l"), ""],
    ], colWidths=[W1, W2, W3], rowHeights=[21 * mm, 17 * mm, None, None])
    head.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), 0.8, GRID), ("INNERGRID", (0, 0), (-1, -1), 0.8, GRID),
        ("SPAN", (1, 2), (2, 2)), ("SPAN", (1, 3), (2, 3)), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (2, 0), (2, 1), 0), ("RIGHTPADDING", (2, 0), (2, 1), 0),
        ("TOPPADDING", (2, 0), (2, 1), 0), ("BOTTOMPADDING", (2, 0), (2, 1), 0),
    ]))
    # « &nbsp; » pour les balises <b> : _p échappe le texte, on passe donc par Paragraph direct
    for (r, c) in [(1, 1), (2, 1), (3, 0), (3, 1)]:
        cell = head._cellvalues[r][c]
        cell.__init__(cell.text.replace("&lt;b&gt;", "<b>").replace("&lt;/b&gt;", "</b>"), cell.style)
    for r in (2, 3):  # lignes Tél / Magasin et Fournisseur / DA : au moins 8 mm, plus si le texte est long
        h = max(head._cellvalues[r][0].wrap(W1 - 12, 1000)[1], head._cellvalues[r][1].wrap(W2 + W3 - 12, 1000)[1])
        head._argH[r] = max(8 * mm, h + 8)
    story = [head, Spacer(1, 3 * mm)]

    # ---- lignes
    th = ["DÉSIGNATION", "RÉFÉRENCE", "CODE PARC", "QTÉ", "UNITÉ", "PRIX UNIT.\n(FCFA)", "REM.\n%", "TVA\n%", "MONTANT HT\n(FCFA)"]
    data = [[_p(h, "th") for h in th]]
    lignes = sorted(lignes, key=lambda l: to_num(l.get("N° Ligne")))
    for l in lignes:
        rem = to_num(l.get("Remise %"))
        tv = l.get("TVA %")
        tv = to_num(bc.get("Taux TVA")) if tv is None or as_text(tv) == "" else to_num(tv)
        data.append([_p(l.get("Désignation"), "bc_l"), _p(l.get("Référence"), "bc_c"),
                     _p(l.get("Code_Parc"), "bc_c"), _p(_qte(l.get("Quantité")), "bc_c"), _p(l.get("Unité"), "bc_c"),
                     _p(fmt_montant(l.get("Prix unitaire HT")), "bc_r"), _p(_qte(rem) if rem else "", "bc_c"), _p(_qte(tv), "bc_c"),
                     _p(fmt_montant(montant_ligne(l.get("Quantité"), l.get("Prix unitaire HT"), rem)), "bc_r")])
    # hauteur de chaque ligne = selon le texte (désignation / référence longues sur plusieurs lignes), au moins
    # une ligne standard ; les lignes vides complètent la page sans la dépasser
    pad, h_std = 2.2, 5.2 * mm
    hauteurs = [None]
    for row in data[1:]:
        h = max(c.wrap(w - 12, 1000)[1] for c, w in zip(row, cw))
        hauteurs.append(max(h_std, h + 2 * pad + 1))
    place = NB_LIGNES_BC * h_std - sum(hauteurs[1:])
    if to_num(bc.get("Remise globale (F)")) > 0:  # 2 lignes de plus dans les totaux
        place -= 2 * 6 * mm
    vides = max(0, int(place // h_std))
    data += [[""] * 9 for _ in range(vides)]
    hauteurs += [h_std] * vides
    det = Table(data, colWidths=cw, repeatRows=1, rowHeights=hauteurs)
    det.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.6, GRID), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 1), (-1, -1), pad), ("BOTTOMPADDING", (0, 1), (-1, -1), pad),
    ]))
    story.append(det)

    # ---- pied : conditions, mentions, totaux, signature
    t_ent = as_text(bc.get("Taux TVA"))
    lib_tva = f"MASSE TVA ({_qte(to_num(t_ent))} %)" if t_ent and t_ent != "Mixte" else "MASSE TVA"
    visa = "Signature"
    if statut == "Validé":
        visa = f"Signature\n\nValidé par {as_text(bc.get('Validé par'))}\nle {fmt_date(bc.get('Date validation'))}"
    elif statut == "Émis":
        visa = "Signature\n\nEn attente de validation"
    elif statut == "Estimatif":
        visa = "Document interne\n\nPrix estimés avant consultation\ndes fournisseurs"
    p_visa = (_cachet_direction(bc, "VALIDÉ", "bc_i") if statut == "Validé" and as_text(bc.get("Validé en tant que"))
              else _p(visa, "bc_i"))
    cond = _p(f"<b>Conditions de règlement :</b> {as_text(bc.get('Condition règlement'))}", "bc_l")
    cond.__init__(cond.text.replace("&lt;b&gt;", "<b>").replace("&lt;/b&gt;", "</b>"), cond.style)
    obs = as_text(bc.get("Observations"))
    p_obs = _p(f"Observations : {obs}" if obs else "", "bc_l")
    rem = to_num(bc.get("Remise globale (F)"))
    if rem > 0:  # remise globale sur le total HT
        tots = [("TOTAL HT BRUT", fmt_montant(bc.get("Total HT brut"))),
                (f"REMISE GLOBALE ({_qte(to_num(bc.get('Remise globale %')))} %)", "- " + fmt_montant(rem)),
                ("TOTAL HT NET", fmt_montant(bc.get("Total HT"))), (lib_tva, fmt_montant(bc.get("Montant TVA"))),
                ("TOTAL TTC", fmt_montant(bc.get("Total TTC")))]
    else:
        tots = [("TOTAL HT", fmt_montant(bc.get("Total HT"))), (lib_tva, fmt_montant(bc.get("Montant TVA"))),
                ("TOTAL TTC", fmt_montant(bc.get("Total TTC")))]
    nt = len(tots)
    h_obs = max((nt - 1) * 6 * mm, p_obs.wrap(sum(cw[:5]) - 12, 1000)[1] + 8)  # observations longues : la case s'agrandit
    data = [[cond if i == 0 else (p_obs if i == 1 else ""), "", _p(l, "bc_rb"), _p(v, "bc_rb")]
            for i, (l, v) in enumerate(tots)]
    data.append([_p("Mentionner T.V.A sur facture\nExemplaire à joindre à la facture", "bc_i"), "", p_visa, ""])
    hauteurs = [6 * mm] * nt + [20 * mm]
    hauteurs[nt - 1] = h_obs - (nt - 2) * 6 * mm
    pied = Table(data, colWidths=[sum(cw[:4]), cw[4], cw[5] + cw[6] + cw[7], cw[8]], rowHeights=hauteurs)
    pied.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), 0.8, GRID),
        ("GRID", (2, 0), (3, nt - 1), 0.6, GRID),
        ("LINEABOVE", (0, nt), (-1, nt), 0.8, GRID), ("LINEBEFORE", (2, nt), (2, nt), 0.8, GRID),
        ("SPAN", (0, 0), (1, 0)), ("SPAN", (0, 1), (1, nt - 1)), ("SPAN", (0, nt), (1, nt)), ("SPAN", (2, nt), (3, nt)),
        ("VALIGN", (0, 0), (-1, nt - 1), "MIDDLE"), ("VALIGN", (0, nt), (-1, nt), "TOP"),
        ("VALIGN", (0, 1), (1, nt - 1), "TOP"),
    ]))
    story.append(pied)
    if annexe:  # BC estimatif : d'où vient chaque prix
        story += [PageBreak(), _p("ANNEXE — ORIGINE DES PRIX ESTIMÉS", "bc_t"), Spacer(1, 3 * mm),
                  _p("Historique : prix d'achat PWC (actualisé au-delà d'un an). IA · analogie : déduit d'achats PWC "
                     "d'articles proches. IA · web : prix relevés sur internet en Côte d'Ivoire, convertis en FCFA HT. "
                     "Saisie acheteur : prix corrigé à la main.", "bc_l"), Spacer(1, 3 * mm)]
        ca = [52 * mm, 20 * mm, 28 * mm, 24 * mm, 16 * mm, 46 * mm]
        rows = [[_p(h, "th") for h in ("ARTICLE", "PRIX HT", "FOURCHETTE", "SOURCE", "CONFIANCE", "JUSTIFICATION / LIENS")]]
        for a in annexe:
            liens = " ".join(as_text(a.get("Liens")).split()[:3])
            rows.append([_p(a.get("Désignation"), "bc_l"), _p(a.get("Prix"), "bc_r"), _p(a.get("Fourchette"), "bc_c"),
                         _p(a.get("Source"), "bc_c"), _p(a.get("Confiance"), "bc_c"),
                         _p((as_text(a.get("Détail"))[:300] + (" " + liens if liens else "")).strip(), "bc_l")])
        t = Table(rows, colWidths=ca, repeatRows=1)
        t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.6, GRID), ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]))
        story.append(t)
    pied_page = _pied_pwc(societe, numero, avert)
    doc.build(story, onFirstPage=pied_page, onLaterPages=pied_page)
    return buf.getvalue()


# =========================================================================== TABLEAU COMPARATIF DES PRIX
def build_tcp_pdf(tcp: dict, fournisseurs: list[dict], lignes: list[dict], param: dict,
                  chantier_nom: str = "") -> bytes:
    """fournisseurs : [{Nom, Délai, Condition, Observation}] ; lignes : [{Désignation, Référence, Unité,
    Quantité, prix: {nom fournisseur: PU}}]. A4 paysage, noir sur blanc."""
    buf = io.BytesIO()
    societe = as_text(param.get("Nom Société")) or "PUBLIC WORK CONTRACTOR (PWC)"
    numero = as_text(tcp.get("N° TCP"))
    taux = to_num(tcp.get("Taux TVA", param.get("Taux TVA (%)")))
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=10 * mm, rightMargin=10 * mm,
                            topMargin=11 * mm, bottomMargin=12 * mm, title=numero or "TCP", author=societe)
    W = 277 * mm
    noms = [as_text(f["Nom"]) for f in fournisseurs]
    nf = max(len(noms), 1)
    compact = nf > 4  # au-delà de 4 fournisseurs : prix unitaires seulement
    fixe = [8 * mm, 49 * mm, 28 * mm, 14 * mm, 12 * mm]
    w_ret = 30 * mm
    reste = W - sum(fixe) - w_ret
    sous = 1 if compact else 2
    cw = fixe + ([reste / nf] if compact else [reste / nf * 0.42, reste / nf * 0.58]) * nf + [w_ret]

    num = Table([[_p("N°", "bc_cb")], [_p(numero, "bc_num")]], colWidths=[60 * mm], rowHeights=[8 * mm, 10 * mm])
    num.setStyle(TableStyle([("LINEBELOW", (0, 0), (-1, 0), 0.8, GRID), ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]))
    head = Table([[_bloc_logo(param), _p("TABLEAU COMPARATIF DES PRIX (TCP)", "bc_t"), num]],
                 colWidths=[60 * mm, W - 120 * mm, 60 * mm], rowHeights=[20 * mm])
    head.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.8, GRID), ("INNERGRID", (0, 0), (-1, -1), 0.8, GRID),
                              ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                              ("LEFTPADDING", (2, 0), (2, 0), 0), ("RIGHTPADDING", (2, 0), (2, 0), 0),
                              ("TOPPADDING", (2, 0), (2, 0), 0), ("BOTTOMPADDING", (2, 0), (2, 0), 0)]))
    ch = as_text(tcp.get("Chantier"))
    lab = lambda t: _p(t, "bc_lb")
    info = Table([[lab("DA N°"), _p(tcp.get("N° DA"), "bc_l"), lab("CHANTIER"), _p(chantier_nom or ch, "bc_l"),
                   lab("DATE"), _p(fmt_date(tcp.get("Date TCP")), "bc_l"), lab("ACHETEUR"), _p(tcp.get("Acheteur"), "bc_l")]],
                 colWidths=[18 * mm, 45 * mm, 22 * mm, 70 * mm, 15 * mm, 25 * mm, 24 * mm, 58 * mm])
    info.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.8, GRID), ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]))
    story = [head, Spacer(1, 2 * mm), info, Spacer(1, 3 * mm)]

    # ---- tableau des offres (une ligne par article, fournisseur retenu par article)
    h1 = [_p(t, "th") for t in ["N°", "DÉSIGNATION", "RÉFÉRENCE", "UNITÉ", "QTÉ"]]
    h2 = ["", "", "", "", ""]
    for n in noms:
        h1 += [_p(n, "th")] + ([""] if not compact else [])
        h2 += [_p("P.U. HT", "th")] if compact else [_p("P.U. HT", "th"), _p("MONTANT HT", "th")]
    h1.append(_p("RETENU", "th"))
    h2.append(_p("Fournisseur / montant", "th"))
    data = [h1, h2]
    tot = {n: 0.0 for n in noms}
    gras, coches, repart = [], [], {}
    for i, l in enumerate(lignes, start=1):
        prix = {n: to_num(l["prix"].get(n)) for n in noms}
        valides = {n: v for n, v in prix.items() if v > 0}
        mini = min(valides.values()) if valides else None
        ret = as_text(l.get("retenu"))
        row = [_p(str(i), "bc_c"), _p(l.get("Désignation"), "bc_l"), _p(l.get("Référence"), "bc_c"),
               _p(l.get("Unité"), "bc_c"), _p(_qte(l.get("Quantité")), "bc_c")]
        for j, n in enumerate(noms):
            pu = prix[n]
            mt = montant_ligne(l.get("Quantité"), pu)
            tot[n] += mt
            row += [_p(fmt_montant(pu) if pu else "—", "bc_r")]
            if not compact:
                row += [_p(fmt_montant(mt) if pu else "—", "bc_r")]
            c = 5 + sous * j
            if mini is not None and pu == mini:
                gras.append((c, len(data)))
        if ret:
            mt_ret = montant_ligne(l.get("Quantité"), prix.get(ret))
            repart[ret] = repart.get(ret, 0) + mt_ret
            row.append(_p(f"{ret}\n{fmt_montant(mt_ret)}", "bc_c"))
        else:
            row.append(_p("—", "bc_c"))
        data.append(row)
    n_l = len(data)
    last = len(cw) - 1

    def ligne_tot(label, valeurs, style="bc_rb"):
        r = ["", _p(label, "bc_rb"), "", "", ""]
        for v in valeurs:
            r += ([_p(v, style)] if compact else ["", _p(v, style)])
        return r + [""]
    tva = {n: round(tot[n] * taux / 100) for n in noms}
    total_ret = sum(repart.values())
    r_ht = ligne_tot("TOTAL OFFRE HT", [fmt_montant(tot[n]) for n in noms])
    r_ht[-1] = _p(fmt_montant(total_ret), "bc_rb")
    data.append(r_ht)
    data.append(ligne_tot(f"TVA ({_qte(taux)} %)", [fmt_montant(tva[n]) for n in noms], "bc_r"))
    r_ttc = ligne_tot("TOTAL OFFRE TTC", [fmt_montant(tot[n] + tva[n]) for n in noms])
    r_ttc[-1] = _p(fmt_montant(total_ret + round(total_ret * taux / 100)), "bc_rb")
    data.append(r_ttc)
    for lib, cle in [("Délai de livraison", "Délai"), ("Conditions de règlement", "Condition"), ("Observations", "Observation")]:
        r = ["", _p(lib, "bc_lb"), "", "", ""]
        for f in fournisseurs:
            r += [_p(f.get(cle), "bc_c")] + ([] if compact else [""])
        data.append(r + [""])
    t = Table(data, colWidths=cw, repeatRows=2)
    st_ = [("GRID", (0, 0), (-1, -1), 0.6, GRID), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
           ("SPAN", (0, 0), (0, 1)), ("SPAN", (1, 0), (1, 1)), ("SPAN", (2, 0), (2, 1)),
           ("SPAN", (3, 0), (3, 1)), ("SPAN", (4, 0), (4, 1)),
           ("LINEBEFORE", (last, 0), (last, -1), 1.4, GRID)]
    for j in range(nf):
        c = 5 + sous * j
        if not compact:
            st_.append(("SPAN", (c, 0), (c + 1, 0)))
            for r in range(n_l + 3, n_l + 6):
                st_.append(("SPAN", (c, r), (c + 1, r)))
    for r in range(n_l, n_l + 6):
        st_.append(("SPAN", (1, r), (4, r)))
    st_.append(("SPAN", (last, n_l + 3), (last, n_l + 5)))
    st_.append(("LINEABOVE", (0, n_l), (-1, n_l), 1.2, GRID))
    for c, r in gras:  # meilleur prix de l'article : cadre épais
        st_.append(("BOX", (c, r), (c + sous - 1, r), 1.6, GRID))
    t.setStyle(TableStyle(st_))
    story.append(t)

    # ---- synthèse et visas
    rep = " ; ".join(f"{n} : {fmt_montant(v)}" for n, v in repart.items())
    synth = (f"<b>Répartition retenue (HT) :</b> {_p(rep).text}&nbsp;&nbsp;&nbsp;<b>Total retenu :</b> "
             f"{fmt_montant(total_ret)} FCFA HT&nbsp;&nbsp;&nbsp;<b>Meilleur prix par article :</b> "
             f"{fmt_montant(tcp.get('Montant moins-disant HT'))} FCFA HT")
    motif = as_text(tcp.get("Motif choix"))
    story += [Spacer(1, 3 * mm), Paragraph(synth, _s["bc_l"])]
    if motif:
        story.append(Paragraph(f"<b>Motif des choix :</b> {_p(motif).text}", _s["bc_l"]))
    if as_text(tcp.get("Recommandation suivie")):
        reco = (f"<b>Aide à la décision :</b> profil « {_p(as_text(tcp.get('Profil'))).text} » — recommandation "
                f"suivie sur {_p(as_text(tcp.get('Recommandation suivie'))).text} article(s)")
        if as_text(tcp.get("Situation terrain")):
            reco += f" ; situation terrain : {_p(as_text(tcp.get('Situation terrain'))).text}"
        story.append(Paragraph(reco, _s["bc_l"]))
    story.append(Paragraph("Cadre épais : prix le plus bas de l'article. Colonne RETENU : fournisseur choisi "
                           "pour l'article (un bon de commande par fournisseur retenu).", _s["small"]))
    visas = Table([[_p("ÉTABLI PAR (ACHATS)", "th"), _p("CONTRÔLE", "th"), _p("VALIDATION (DIRECTION)", "th")],
                   [_p(f"Nom : {as_text(tcp.get('Acheteur'))}\nDate : {fmt_date(tcp.get('Date TCP'))}\nSignature :"),
                    _p("Nom :\nDate :\nSignature :"), _p("Nom :\nDate :\nSignature :")]],
                  colWidths=[W / 3] * 3, rowHeights=[None, 20 * mm])
    visas.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.8, GRID), ("VALIGN", (0, 1), (-1, 1), "TOP")]))
    story += [Spacer(1, 3 * mm), visas]
    pied = _pied_pwc(societe, numero)
    doc.build(story, onFirstPage=pied, onLaterPages=pied)
    return buf.getvalue()


# =========================================================================== module Logistique
def _tableau_log(entetes: list[str], lignes: list[list], cw: list[float], aligne_droite: set[int] = frozenset(),
                 gras_derniere: bool = False) -> Table:
    data = [[_p(h, "th") for h in entetes]]
    for r in lignes:
        data.append([_p(v, "bc_r" if i in aligne_droite else "bc_l") for i, v in enumerate(r)])
    t = Table(data, colWidths=cw, repeatRows=1)
    st_ = [("GRID", (0, 0), (-1, -1), 0.5, GRID), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
           ("TOPPADDING", (0, 0), (-1, -1), 1.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 1.5),
           ("LINEBELOW", (0, 0), (-1, 0), 1, GRID)]
    if gras_derniere and len(lignes):
        st_.append(("LINEABOVE", (0, -1), (-1, -1), 1, GRID))
    t.setStyle(TableStyle(st_))
    return t


def _entete_log(param: dict, titre: str, droite: str, W: float) -> Table:
    head = Table([[_bloc_logo(param), _p(titre, "bc_t"), Paragraph(droite, _s["bc_cb"])]],
                 colWidths=[60 * mm, W - 120 * mm, 60 * mm], rowHeights=[20 * mm])
    head.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.8, GRID), ("INNERGRID", (0, 0), (-1, -1), 0.8, GRID),
                              ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]))
    return head


def build_rapport_log_pdf(rapport: dict, engins: list[dict], indicateurs: dict, facturation: list[dict],
                          alertes: list[str], param: dict, graphes: list[bytes] | None = None) -> bytes:
    """Compte rendu journalier logistique : A4 paysage, noir sur blanc.
    engins : lignes du jour ; indicateurs : {libellé: valeur} ; facturation : [{Chantier, Prestations, Montant}]."""
    buf = io.BytesIO()
    societe = as_text(param.get("Nom Société")) or "PUBLIC WORK CONTRACTOR (PWC)"
    jour = fmt_date(rapport.get("Date"))
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=10 * mm, rightMargin=10 * mm,
                            topMargin=11 * mm, bottomMargin=12 * mm, title=f"Compte rendu logistique {jour}",
                            author=societe)
    W = 277 * mm
    els = [_entete_log(param, "COMPTE RENDU JOURNALIER — LOGISTIQUE", f"Journée du<br/>{jour}", W), Spacer(1, 3 * mm)]
    els.append(Paragraph(f"<b>Chantiers :</b> {as_text(rapport.get('Chantiers')) or '—'} &nbsp;&nbsp;&nbsp; "
                        f"<b>Établi par :</b> {as_text(rapport.get('Établi par'))}", _s["bc_l"]))
    els.append(Spacer(1, 3 * mm))
    # indicateurs : bandeau
    if indicateurs:
        items = list(indicateurs.items())
        cw = [W / len(items)] * len(items)
        t = Table([[_p(k, "th") for k, _ in items], [_p(v, "bc_cb") for _, v in items]], colWidths=cw)
        t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, GRID), ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]))
        els += [t, Spacer(1, 4 * mm)]
    # compte rendu rédigé
    els.append(Paragraph("COMPTE RENDU", _s["sec"]))
    for bloc in as_text(rapport.get("Compte rendu")).split("\n"):
        b = bloc.strip()
        if not b:
            els.append(Spacer(1, 1.5 * mm))
            continue
        est_titre = bool(re.match(r"^\d+[.)]\s", b)) and len(b) < 90
        txt = b.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        els.append(Paragraph(f"<b>{txt}</b>" if est_titre else txt, _s["bc_l"]))
    # graphiques du jour (deux par ligne)
    if graphes:
        import graphes_export as GX
        els += [Spacer(1, 3 * mm), Paragraph("EN GRAPHIQUES", _s["sec"])]
        imgs = [GX.image(g, 132) for g in graphes]
        for i in range(0, len(imgs), 2):
            paire = imgs[i:i + 2] + ([""] if len(imgs[i:i + 2]) == 1 else [])
            t = Table([paire], colWidths=[W / 2, W / 2])
            t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0)]))
            els += [KeepTogether(t), Spacer(1, 2 * mm)]
    # équipements
    if engins:
        els += [Spacer(1, 3 * mm), Paragraph("ÉQUIPEMENTS DU JOUR", _s["sec"])]
        cols = ["Code", "Équipement", "Chantier", "Conducteur", "Statut", "Compteur début", "Compteur fin",
                "Utilisation", "Conso théo. (L)", "Montant (F)", "Activité / observations"]
        cw = [16, 40, 26, 22, 19, 19, 19, 19, 15, 19, 63]
        rows = [[e.get("Code_Parc"), e.get("Équipement"), e.get("Chantier"), e.get("Conducteur"), e.get("Statut jour"),
                 _qte(e.get("Compteur début")), _qte(e.get("Compteur fin")), e.get("Utilisation txt"),
                 _qte(round(to_num(e.get("Conso théorique (L)")), 1)) if to_num(e.get("Conso théorique (L)")) else "",
                 fmt_montant(e.get("Montant facturable (F)")) if to_num(e.get("Montant facturable (F)")) else "",
                 " — ".join(x for x in (as_text(e.get("Activité")), as_text(e.get("Difficultés")),
                                        as_text(e.get("Observations"))) if x)] for e in engins]
        els.append(_tableau_log(cols, rows, [c * mm for c in cw], aligne_droite={5, 6, 7, 8, 9}))
    if facturation:
        els += [Spacer(1, 3 * mm), Paragraph("PRESTATIONS IMPUTÉES (FACTURATION INTERNE)", _s["sec"])]
        rows = [[f.get("Chantier"), f.get("Prestations"), fmt_montant(f.get("Montant"))] for f in facturation]
        els.append(_tableau_log(["Chantier imputé", "Prestations", "Montant (F)"], rows,
                                [90 * mm, 40 * mm, 50 * mm], aligne_droite={1, 2}))
    if alertes:
        els += [Spacer(1, 3 * mm), Paragraph("ANOMALIES ET POINTS DE CONTRÔLE", _s["sec"])]
        for a in alertes:
            els.append(_p(f"• {a}", "bc_l"))
    doc.build(els, onFirstPage=_pied_pwc(societe, f"Compte rendu logistique du {jour}"),
              onLaterPages=_pied_pwc(societe, f"Compte rendu logistique du {jour}"))
    return buf.getvalue()


def build_etat_log_pdf(etat: dict, lignes: list[dict], param: dict, chantier_nom: str = "",
                      graphes: list[bytes] | None = None) -> bytes:
    """État de facturation interne des prestations logistiques imputées à un chantier."""
    buf = io.BytesIO()
    societe = as_text(param.get("Nom Société")) or "PUBLIC WORK CONTRACTOR (PWC)"
    numero = as_text(etat.get("N° état"))
    statut = as_text(etat.get("Statut"))
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=10 * mm, rightMargin=10 * mm,
                            topMargin=11 * mm, bottomMargin=12 * mm, title=numero, author=societe)
    W = 277 * mm
    els = [_entete_log(param, "ÉTAT DE FACTURATION INTERNE — PRESTATIONS LOGISTIQUES", f"N°<br/>{numero}", W),
           Spacer(1, 3 * mm),
           Paragraph(f"<b>Chantier imputé :</b> {chantier_nom or as_text(etat.get('Chantier imputé'))} &nbsp;&nbsp; "
                     f"<b>Période :</b> du {fmt_date(etat.get('Période du'))} au {fmt_date(etat.get('Période au'))} "
                     f"&nbsp;&nbsp; <b>Établi le :</b> {fmt_date(etat.get('Date état'))} par "
                     f"{as_text(etat.get('Établi par'))}" + (f" &nbsp;&nbsp; <b>{statut.upper()}</b>"
                                                             if statut == "Annulé" else ""), _s["bc_l"]),
           Spacer(1, 3 * mm)]
    cols = ["Date", "Code", "Équipement", "Statut", "Activité", "Quantité", "Unité", "Tarif (F)", "Montant (F)"]
    cw = [21, 18, 48, 22, 78, 18, 16, 24, 32]
    rows, total = [], 0.0
    for l in lignes:
        m = to_num(l.get("Montant facturable (F)"))
        total += m
        rows.append([fmt_date(l.get("Date")), l.get("Code_Parc"), l.get("Équipement"), l.get("Statut jour"),
                     l.get("Activité"), _qte(l.get("Quantité facturable")), l.get("Unité tarif"),
                     fmt_montant(l.get("Tarif (F)")), fmt_montant(m)])
    rows.append(["", "", "", "", f"TOTAL ({len(lignes)} prestation(s))", "", "", "", fmt_montant(total)])
    els.append(_tableau_log(cols, rows, [c * mm for c in cw], aligne_droite={5, 7, 8}, gras_derniere=True))
    if as_text(etat.get("Observations")):
        els += [Spacer(1, 3 * mm), _p(f"Observations : {as_text(etat.get('Observations'))}", "bc_l")]
    if graphes:
        import graphes_export as GX
        for g in graphes:
            els += [Spacer(1, 4 * mm), KeepTogether(GX.image(g, 200))]
    sig = Table([[_p("Le gestionnaire logistique", "bc_cb"), _p("Le chef de chantier (bon pour accord)", "bc_cb"),
                  _p("La Direction", "bc_cb")], ["", "", ""]], colWidths=[W / 3] * 3, rowHeights=[8 * mm, 22 * mm])
    sig.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, GRID)]))
    els += [Spacer(1, 5 * mm), KeepTogether(sig)]
    doc.build(els, onFirstPage=_pied_pwc(societe, numero), onLaterPages=_pied_pwc(societe, numero))
    return buf.getvalue()


def build_rapport_graphique(titre: str, sous_titre: str, kpis: list[tuple[str, str]],
                            sections: list[tuple[str, list[bytes]]], param: dict, texte: str = "") -> bytes:
    """Rapport A4 portrait : en-tête PWC, bandeau d'indicateurs, sections de graphiques (images PNG)."""
    import graphes_export as GX
    buf = io.BytesIO()
    societe = as_text(param.get("Nom Société")) or "PUBLIC WORK CONTRACTOR (PWC)"
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=12 * mm, rightMargin=12 * mm, topMargin=11 * mm,
                            bottomMargin=12 * mm, title=titre.title(), author=societe)
    W = 186 * mm
    head = Table([[_bloc_logo(param), _p(titre, "bc_t")]], colWidths=[56 * mm, W - 56 * mm], rowHeights=[20 * mm])
    head.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.8, GRID), ("INNERGRID", (0, 0), (-1, -1), 0.8, GRID),
                              ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]))
    els = [head, Spacer(1, 2 * mm), _p(sous_titre, "bc_l"), Spacer(1, 3 * mm)]
    if kpis:
        n = 4
        lignes = []
        for i in range(0, len(kpis), n):
            bloc = kpis[i:i + n] + [("", "")] * (n - len(kpis[i:i + n]))
            lignes += [[_p(k, "th") for k, _ in bloc], [_p(v, "bc_cb") for _, v in bloc]]
        t = Table(lignes, colWidths=[W / n] * n)
        t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, GRID), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                               ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
        els += [t, Spacer(1, 4 * mm)]
    if texte:
        for bloc in texte.split("\n"):
            els.append(_p(bloc, "bc_l") if bloc.strip() else Spacer(1, 1.5 * mm))
        els.append(Spacer(1, 3 * mm))
    for titre_s, images in sections:
        if not images:
            continue
        els.append(Paragraph(titre_s.upper(), _s["sec"]))
        for png in images:
            els += [KeepTogether(GX.image(png, 180)), Spacer(1, 4 * mm)]
    pied = titre.capitalize()
    doc.build(els, onFirstPage=_pied_pwc(societe, pied), onLaterPages=_pied_pwc(societe, pied))
    return buf.getvalue()


# =========================================================================== suivi des travaux
def _esc(v) -> str:
    return as_text(v).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _entete_travaux(param: dict, titre: str, droite: str, info: dict, W: float) -> list:
    els = [_entete_log(param, titre, droite, W), Spacer(1, 3 * mm)]
    lig = [("Chantier", info.get("Chantier")), ("Marché", info.get("Intitulé")),
           ("Maître d'ouvrage", info.get("Maître d'ouvrage")), ("N° marché", info.get("N° marché")),
           ("Période", (f"du {fmt_date(info.get('Période du'))} " if as_text(info.get("Période du")) else "")
            + f"au {fmt_date(info.get('Période au'))}")]
    els.append(Paragraph(" &nbsp;&nbsp; ".join(f"<b>{k} :</b> {as_text(v)}" for k, v in lig if as_text(v)),
                         _s["bc_l"]))
    return els + [Spacer(1, 3 * mm)]


def _signatures_travaux(W: float) -> Table:
    sig = Table([[_p(x, "bc_cb") for x in ("Le chef de chantier", "Le conducteur de travaux", "La Direction",
                                            "Le maître d'ouvrage / contrôle")], ["", "", "", ""]],
                colWidths=[W / 4] * 4, rowHeights=[8 * mm, 22 * mm])
    sig.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, GRID)]))
    return sig


def build_attachement_pdf(info: dict, lignes: list[dict], param: dict) -> bytes:
    """Attachement contradictoire : quantités réalisées validées sur la période (A4 paysage)."""
    buf = io.BytesIO()
    societe = as_text(param.get("Nom Société")) or "PUBLIC WORK CONTRACTOR (PWC)"
    num = "ATT-" + as_text(info.get("N° situation"))
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=10 * mm, rightMargin=10 * mm,
                            topMargin=11 * mm, bottomMargin=12 * mm, title=num, author=societe)
    W = 277 * mm
    els = _entete_travaux(param, "ATTACHEMENT DES TRAVAUX RÉALISÉS", f"N°<br/>{num}", info, W)

    def _pk(v):
        if as_text(v) == "":
            return ""
        k, m = divmod(to_num(v), 1000)
        return f"{int(k)}+{m:03.0f}"
    cols = ["Date", "N° prix", "Désignation des travaux", "Unité", "Quantité", "PK début", "PK fin", "Côté",
            "Observation", "Saisi par"]
    cw = [20, 16, 88, 14, 20, 17, 17, 18, 40, 27]
    rows = [[fmt_date(l.get("Date")), l.get("N° prix"), l.get("Désignation"), l.get("Unité"),
             _qte(round(to_num(l.get("Quantité")), 3)), _pk(l.get("PK début")), _pk(l.get("PK fin")),
             l.get("Côté"), l.get("Observation"), l.get("Saisi par")] for l in lignes]
    if not rows:
        rows = [["", "", "Aucun attachement validé sur la période", "", "", "", "", "", "", ""]]
    els.append(_tableau_log(cols, rows, [c * mm for c in cw], aligne_droite={4}))
    # récapitulatif par prix
    rec = {}
    for l in lignes:
        k = (as_text(l.get("N° prix")), as_text(l.get("Désignation")), as_text(l.get("Unité")))
        rec[k] = rec.get(k, 0.0) + to_num(l.get("Quantité"))
    if rec:
        els += [Spacer(1, 3 * mm), Paragraph("RÉCAPITULATIF PAR PRIX", _s["sec"])]
        els.append(_tableau_log(["N° prix", "Désignation", "Unité", "Quantité de la période"],
                                [[k[0], k[1], k[2], _qte(round(q, 3))] for k, q in rec.items()],
                                [20 * mm, 170 * mm, 20 * mm, 40 * mm], aligne_droite={3}))
    els += [Spacer(1, 5 * mm), KeepTogether(_signatures_travaux(W))]
    doc.build(els, onFirstPage=_pied_pwc(societe, num), onLaterPages=_pied_pwc(societe, num))
    return buf.getvalue()


def build_situation_pdf(info: dict, r: dict, param: dict) -> bytes:
    """Situation de travaux (décompte) : détail par prix + récapitulatif (A4 paysage)."""
    buf = io.BytesIO()
    societe = as_text(param.get("Nom Société")) or "PUBLIC WORK CONTRACTOR (PWC)"
    num = as_text(info.get("N° situation"))
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=8 * mm, rightMargin=8 * mm,
                            topMargin=11 * mm, bottomMargin=12 * mm, title=num, author=societe)
    W = 281 * mm
    els = _entete_travaux(param, "SITUATION DE TRAVAUX — DÉCOMPTE", f"N°<br/>{num}", info, W)
    lg = r["lignes"]
    lg = lg.loc[lg["Qté cumulée"] > 0]
    gras_l = ParagraphStyle("trv_lb", parent=_s["bc_l"], fontName="Helvetica-Bold")
    gras_r = ParagraphStyle("trv_rb", parent=_s["bc_r"], fontName="Helvetica-Bold")

    def tableau(entetes, lignes, cw, droite, gras, fonds):
        data = [[_p(h, "th") for h in entetes]]
        for i, rw in enumerate(lignes):
            b = i in gras
            data.append([Paragraph(_esc(v), (gras_r if b else _s["bc_r"]) if j in droite else
                                   (gras_l if b else _s["bc_l"])) for j, v in enumerate(rw)])
        t = Table(data, colWidths=cw, repeatRows=1)
        stl = [("GRID", (0, 0), (-1, -1), 0.5, GRID), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
               ("TOPPADDING", (0, 0), (-1, -1), 1.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 1.5)]
        stl += [("BACKGROUND", (0, i + 1), (-1, i + 1), colors.HexColor("#f0efe9")) for i in fonds]
        t.setStyle(TableStyle(stl))
        return t
    cols = ["N° prix", "Désignation", "Unité", "Qté marché", "PU HT", "Qté précéd.", "Qté période", "Qté cumulée",
            "Précédent HT", "Période HT", "Cumul HT"]
    cw = [14, 84, 12, 19, 20, 18, 18, 19, 26, 25, 26]
    rows, sections = [], []
    section = None
    for x in lg.to_dict("records"):
        if x["Section"] != section:
            section = x["Section"]
            sections.append(len(rows))
            rows.append(["", as_text(section), "", "", "", "", "", "", "", "", ""])
        rows.append([x["N° prix"], x["Désignation"], x["Unité"], _qte(round(x["Quantité"], 3)),
                     fmt_montant(x["PU HT"]), _qte(round(x["Qté précédente"], 3)), _qte(round(x["Qté période"], 3)),
                     _qte(round(x["Qté cumulée"], 3)), fmt_montant(x["Précédent HT"]), fmt_montant(x["Période HT"]),
                     fmt_montant(x["Cumul HT"])])
    rows.append(["", "TOTAUX HT", "", "", "", "", "", "", fmt_montant(r['precedent']), fmt_montant(r['periode']),
                 fmt_montant(r['cumul'])])
    els.append(tableau(cols, rows, [c * mm for c in cw], {3, 4, 5, 6, 7, 8, 9, 10},
                       set(sections) | {len(rows) - 1}, sections + [len(rows) - 1]))
    els += [Spacer(1, 4 * mm), Paragraph("DÉCOMPTE DE LA PÉRIODE", _s["sec"])]
    dec = [("Travaux de la période HT", r["periode"]),
           (f"Retenue de garantie ({r['rg']:g} %)", -r["retenue"]),
           (f"Remboursement de l'avance de démarrage ({r['ra']:g} %)", -r["remb"]),
           ("Net HT", r["net_ht"]),
           (f"TVA {r['tva_taux']:g} %", r["tva"]),
           ("NET À PAYER TTC", r["net_ttc"])]
    t = tableau(["Libellé", "Montant (F CFA)"], [[k, fmt_montant(v)] for k, v in dec], [120 * mm, 50 * mm], {1},
                {3, 5}, [5])
    els += [t, Spacer(1, 2 * mm),
            _p(f"Avancement cumulé du marché : {r['avancement'] * 100:.2f} %".replace(".", ","), "bc_l"),
            Spacer(1, 5 * mm), KeepTogether(_signatures_travaux(W))]
    doc.build(els, onFirstPage=_pied_pwc(societe, num), onLaterPages=_pied_pwc(societe, num))
    return buf.getvalue()


# =========================================================================== fiche de transfert entre magasins
def build_transfert_pdf(info: dict, lignes: list[dict], param: dict) -> bytes:
    """Fiche de transfert : magasin de départ → magasin d'arrivée, quantités envoyées / reçues, horodatages,
    signatures (expéditeur, transporteur, destinataire)."""
    buf = io.BytesIO()
    societe = as_text(param.get("Nom Société")) or "PUBLIC WORK CONTRACTOR (PWC)"
    numero = as_text(info.get("numero"))
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=10 * mm, rightMargin=10 * mm, topMargin=11 * mm,
                            bottomMargin=12 * mm, title=numero, author=societe)
    W = 190 * mm
    statut = as_text(info.get("statut"))
    els = [_entete_log(param, "FICHE DE TRANSFERT DE MATÉRIEL", f"N°<br/>{_esc(numero)}", W), Spacer(1, 3 * mm)]
    bloc = [[_p("MAGASIN DE DÉPART", "th"), _p("MAGASIN D'ARRIVÉE", "th")],
            [_p(f"{as_text(info.get('depart'))}\nEnvoyé le {as_text(info.get('envoye_le'))}\n"
                f"par {as_text(info.get('envoye_par'))}", "bc_l"),
             _p(f"{as_text(info.get('arrivee'))}\n"
                + (f"Reçu le {as_text(info.get('recu_le'))}\npar {as_text(info.get('recu_par'))}"
                   if as_text(info.get("recu_le")) else "En attente de réception"), "bc_l")]]
    t = Table(bloc, colWidths=[W / 2] * 2)
    t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, GRID), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    els += [t, Spacer(1, 2 * mm)]
    det = " &nbsp;&nbsp; ".join(x for x in [
        f"<b>Statut :</b> {_esc(statut)}" if statut else "",
        f"<b>Motif :</b> {_esc(as_text(info.get('motif')))}" if as_text(info.get("motif")) else "",
        f"<b>Fiche papier n° :</b> {_esc(as_text(info.get('fiche')))}" if as_text(info.get("fiche")) else "",
        f"<b>Véhicule :</b> {_esc(as_text(info.get('vehicule')))}" if as_text(info.get("vehicule")) else "",
        f"<b>Chauffeur :</b> {_esc(as_text(info.get('chauffeur')))}" if as_text(info.get("chauffeur")) else ""] if x)
    if det:
        els += [Paragraph(det, _s["bc_l"]), Spacer(1, 2 * mm)]
    cols = ["N°", "Désignation", "Référence", "Unité", "Envoyé", "Reçu", "Écart", "Valeur (F)"]
    cw = [8, 62, 34, 14, 17, 17, 15, 23]
    rows, total = [], 0.0
    for i, l in enumerate(lignes, 1):
        env, rec = to_num(l.get("envoye")), l.get("recu")
        val = env * to_num(l.get("pu"))
        total += val
        ecart = "" if rec in (None, "") else f"{to_num(rec) - env:+g}".replace("+0", "0")
        rows.append([str(i), as_text(l.get("designation")), as_text(l.get("reference")), as_text(l.get("unite")),
                     f"{env:g}", "" if rec in (None, "") else f"{to_num(rec):g}", ecart, fmt_montant(val) if val else ""])
    rows.append(["", f"TOTAL ({len(lignes)} article(s))", "", "", "", "", "", fmt_montant(total) if total else ""])
    els.append(_tableau_log(cols, rows, [c * mm for c in cw], aligne_droite={4, 5, 6, 7}, gras_derniere=True))
    sig = Table([[_p("Le magasinier expéditeur", "bc_cb"), _p("Le transporteur / chauffeur", "bc_cb"),
                  _p("Le magasinier destinataire", "bc_cb")], ["", "", ""]],
                colWidths=[W / 3] * 3, rowHeights=[8 * mm, 24 * mm])
    sig.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, GRID)]))
    els += [Spacer(1, 5 * mm), KeepTogether(sig),
            Spacer(1, 2 * mm), _p(f"Édité le {as_text(info.get('edite_le'))} — document généré par l'application "
                                  "PWC Opérations.", "bc_l")]
    doc.build(els, onFirstPage=_pied_pwc(societe, numero), onLaterPages=_pied_pwc(societe, numero))
    return buf.getvalue()


# =========================================================================== pièces administratives de la flotte
def build_pieces_pdf(param: dict, kpi: list[tuple[str, str]], lignes: list[list], horizon: int, edite_le: str) -> bytes:
    """État des pièces administratives : indicateurs, puis pièces expirées ou à renouveler (les plus urgentes
    d'abord)."""
    buf = io.BytesIO()
    societe = as_text(param.get("Nom Société")) or "PUBLIC WORK CONTRACTOR (PWC)"
    titre = "ÉTAT DES PIÈCES ADMINISTRATIVES"
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=10 * mm, rightMargin=10 * mm, topMargin=11 * mm,
                            bottomMargin=12 * mm, title=titre, author=societe)
    W = 190 * mm
    els = [_entete_log(param, titre + " DE LA FLOTTE", f"Édité le<br/>{_esc(edite_le)}", W), Spacer(1, 4 * mm)]
    k = Table([[_p(a, "th") for a, _ in kpi], [_p(b, "bc_cb") for _, b in kpi]], colWidths=[W / len(kpi)] * len(kpi))
    k.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, GRID), ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]))
    els += [k, Spacer(1, 4 * mm),
            _p(f"PIÈCES EXPIRÉES OU À RENOUVELER SOUS {horizon} JOURS ({len(lignes)})", "sec"), Spacer(1, 1.5 * mm)]
    if lignes:
        els.append(_tableau_log(["Véhicule", "Immat.", "Chantier", "Pièce", "Échéance", "Jours", "État"], lignes,
                                [c * mm for c in (30, 22, 34, 42, 20, 12, 30)], aligne_droite={5}))
    else:
        els.append(_p("Aucune pièce expirée ni à renouveler sur la période.", "bc_l"))
    doc.build(els, onFirstPage=_pied_pwc(societe, titre), onLaterPages=_pied_pwc(societe, titre))
    return buf.getvalue()


# =========================================================================== flotte
def build_flotte_pdf(param: dict, kpi: list[tuple[str, str]], recap: list[list], graphes: list[bytes],
                     lignes: list[list], filtres: str, edite_le: str) -> bytes:
    """Fiche flotte (A4 paysage) : chiffres clés, graphiques, effectifs par catégorie, puis la liste complète des
    équipements avec leurs caractéristiques."""
    from reportlab.platypus import PageBreak
    import graphes_export as GX
    buf = io.BytesIO()
    societe = as_text(param.get("Nom Société")) or "PUBLIC WORK CONTRACTOR (PWC)"
    titre = "FLOTTE — ENGINS ET VÉHICULES"
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=10 * mm, rightMargin=10 * mm,
                            topMargin=10 * mm, bottomMargin=12 * mm, title=titre, author=societe)
    W = 277 * mm
    els = [_entete_log(param, titre, f"Édité le<br/>{_esc(edite_le)}", W), Spacer(1, 3 * mm)]
    if filtres:
        els += [_p(f"Sélection : {filtres}", "bc_l"), Spacer(1, 2 * mm)]
    k = Table([[_p(a, "th") for a, _ in kpi], [_p(b, "bc_cb") for _, b in kpi]], colWidths=[W / len(kpi)] * len(kpi))
    k.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, GRID), ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]))
    els += [k, Spacer(1, 3 * mm)]
    if graphes:
        g = Table([[GX.image(x, 128) for x in graphes[:2]]], colWidths=[W / 2] * 2)
        g.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP")]))
        els += [g, Spacer(1, 3 * mm)]
    els += [_p("EFFECTIFS PAR CATÉGORIE", "sec"), Spacer(1, 1.5 * mm),
            _tableau_log(["Catégorie", "Famille", "Nombre", "Affectés à un chantier", "Principales marques"],
                         recap + [["TOTAL", "", str(sum(int(r[2]) for r in recap)),
                                   str(sum(int(r[3]) for r in recap)), ""]],
                         [c * mm for c in (62, 40, 22, 38, 115)], aligne_droite={2, 3}, gras_derniere=True),
            PageBreak(),
            _p(f"LISTE DES ÉQUIPEMENTS ({len(lignes)})", "sec"), Spacer(1, 1.5 * mm),
            _tableau_log(["Code", "Catégorie", "Marque", "Modèle / désignation", "Immat.", "N° série / châssis",
                          "Chantier", "kW", "Dernier compteur", "État"], lignes,
                         [c * mm for c in (20, 34, 27, 46, 27, 38, 30, 10, 24, 21)], aligne_droite={7, 8})]
    doc.build(els, onFirstPage=_pied_pwc(societe, titre), onLaterPages=_pied_pwc(societe, titre))
    return buf.getvalue()


# =========================================================================== rapport de chantier
def build_rapport_chantier_pdf(param: dict, info: dict, kpi: list[tuple[str, str]], graphes: list[bytes],
                               t_sec: list[list], t_trv: list[list], t_jr: list[list], alertes: list[str],
                               analyse: str = "") -> bytes:
    """Rapport de chantier sur une période (A4 portrait) : chiffres clés, graphiques, progression par section,
    points d'attention, travaux réalisés, journal de chantier, visas."""
    import graphes_export as GX
    buf = io.BytesIO()
    societe = as_text(param.get("Nom Société")) or "PUBLIC WORK CONTRACTOR (PWC)"
    titre = "RAPPORT DE CHANTIER"
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=10 * mm, rightMargin=10 * mm, topMargin=10 * mm,
                            bottomMargin=12 * mm, title=f"{titre} — {info.get('chantier')}", author=societe)
    W = 190 * mm
    els = [_entete_log(param, titre, f"Période<br/>{_esc(as_text(info.get('periode')))}", W), Spacer(1, 2.5 * mm)]
    ident = [[_p("Chantier", "th"), _p(as_text(info.get("chantier")), "bc_l"), _p("N° marché", "th"),
              _p(as_text(info.get("marche")) or "—", "bc_l")],
             [_p("Maître d'ouvrage", "th"), _p(as_text(info.get("mo")) or "—", "bc_l"), _p("Édité le", "th"),
              _p(as_text(info.get("edite")), "bc_l")]]
    t = Table(ident, colWidths=[30 * mm, 70 * mm, 25 * mm, 65 * mm])
    t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, GRID), ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]))
    els += [t, Spacer(1, 3 * mm)]
    n = 4
    rows = []
    for i in range(0, len(kpi), n):
        part = kpi[i:i + n] + [("", "")] * (n - len(kpi[i:i + n]))
        rows += [[_p(a, "th") for a, _ in part], [_p(b, "bc_cb") for _, b in part]]
    k = Table(rows, colWidths=[W / n] * n)
    k.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, GRID), ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]))
    els += [k, Spacer(1, 3 * mm)]
    if graphes:
        g = Table([[GX.image(x, 92) for x in graphes[:2]]], colWidths=[W / 2] * 2)
        g.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP")]))
        els += [g, Spacer(1, 3 * mm)]
    if analyse:
        import re as _re
        els += [_p("ANALYSE DE L'ÉVOLUTION", "sec"), Spacer(1, 1 * mm)]
        for ligne in analyse.splitlines():
            ligne = ligne.strip()
            if not ligne:
                continue
            html_ = _re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", _esc(ligne.lstrip("#").strip()))
            html_ = _re.sub(r"^[-•*]\s+", "• ", html_)
            els.append(Paragraph(html_, _s["bc_l"]))
        els.append(Spacer(1, 3 * mm))
    els += [_p("PROGRESSION PAR SECTION", "sec"), Spacer(1, 1.5 * mm),
            _tableau_log(["Section", "Début", "Fin", "Progression", "Exécuté période (F HT)"], t_sec,
                         [c * mm for c in (82, 22, 22, 26, 38)], aligne_droite={1, 2, 3, 4})]
    if alertes:
        els += [Spacer(1, 3 * mm), _p("POINTS D'ATTENTION", "sec"), Spacer(1, 1 * mm)]
        els += [_p(f"• {a}", "bc_l") for a in alertes]
    els += [Spacer(1, 3 * mm), _p(f"TRAVAUX RÉALISÉS SUR LA PÉRIODE ({len(t_trv)})", "sec"), Spacer(1, 1.5 * mm)]
    if t_trv:
        tot = sum(to_num(r[-1].replace(" ", "").replace(" ", "")) for r in t_trv)
        els.append(_tableau_log(["Date", "N°", "Désignation", "Quantité", "Unité", "PK", "Valeur HT"],
                                t_trv + [["", "", "TOTAL", "", "", "", f"{tot:,.0f}".replace(",", " ")]],
                                [c * mm for c in (19, 13, 76, 20, 13, 25, 24)], aligne_droite={3, 6},
                                gras_derniere=True))
    else:
        els.append(_p("Aucun attachement validé sur la période.", "bc_l"))
    els += [Spacer(1, 3 * mm), _p(f"JOURNAL DE CHANTIER ({len(t_jr)} jour(s))", "sec"), Spacer(1, 1.5 * mm)]
    if t_jr:
        els.append(_tableau_log(["Date", "Météo", "Effectif", "Matériel", "Incidents", "Observations"], t_jr,
                                [c * mm for c in (19, 24, 15, 42, 45, 45)], aligne_droite={2}))
    else:
        els.append(_p("Aucun journal saisi sur la période.", "bc_l"))
    sig = Table([[_p("Le conducteur de travaux", "bc_cb"), _p("Le directeur technique", "bc_cb")], ["", ""]],
                colWidths=[W / 2] * 2, rowHeights=[8 * mm, 22 * mm])
    sig.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, GRID)]))
    els += [Spacer(1, 5 * mm), KeepTogether(sig)]
    doc.build(els, onFirstPage=_pied_pwc(societe, titre), onLaterPages=_pied_pwc(societe, titre))
    return buf.getvalue()
