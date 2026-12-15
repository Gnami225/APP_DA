"""Fiches de terrain PWC : journal de chantier et fiche de sortie véhicule.

Deux usages, au choix de l'équipe :
- PAPIER : la fiche est imprimée vierge, remplie à la main dans la journée, puis photographiée le soir ;
  l'IA la lit (journal_chantier.lire_journal / sorties_vehicules.lire_fiche_photo) ;
- EXCEL : la même fiche est remplie sur ordinateur ou téléphone (listes déroulantes, calculs automatiques) et
  importée le soir telle quelle ; l'application la lit directement, sans IA (lire_journal_xlsx / lire_sorties_xlsx).

Les fiches générées par l'application sont pré-remplies avec le chantier, ses engins (code parc, unité de
compteur, consommation de référence) et les tâches de son DQE (n° de prix, quantités, cumul réalisé).
La lecture repose sur les titres de blocs et d'en-têtes, pas sur des numéros de lignes : on peut ajouter des
lignes ou copier la feuille pour un autre jour sans casser l'import.
"""
from __future__ import annotations

import io
import re
import unicodedata
from datetime import date, datetime, time
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.drawing.image import Image as XLImage
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.worksheet.pagebreak import Break

ORANGE, NOIR, GRIS_T = "F29200", "1F1F1F", "6F6F6A"
F_TITRE = PatternFill("solid", fgColor=NOIR)
F_ENTETE = PatternFill("solid", fgColor="FBE3C2")
F_LABEL = PatternFill("solid", fgColor="F4F3EF")
F_SAISIE = PatternFill("solid", fgColor="FFFFFF")
F_CALC = PatternFill("solid", fgColor="EEF4EA")
F_TOTAL = PatternFill("solid", fgColor="FFF4E5")
FIN = Side(style="thin", color="B9B7AF")
CADRE = Border(left=FIN, right=FIN, top=FIN, bottom=FIN)
EPAIS = Side(style="medium", color=ORANGE)

MARQUE_JOURNAL = "PWC-JOURNAL-CHANTIER-V1"
MARQUE_SORTIE = "PWC-SORTIE-VEHICULE-V1"
METEO = ["Beau temps", "Nuageux", "Averses", "Pluie", "Intempéries (arrêt)"]
PRESENCE = ["P", "A", "C", "M"]  # présent, absent, congé, malade / permission
STATUTS_ENGIN = ["En activité", "À disposition", "En panne", "Au garage", "Non affecté"]
INCIDENTS = ["RAS", "Accident", "Presqu'accident", "Panne", "Vol / perte", "Environnement", "Visite sécurité"]
LIVRAISON = ["Livré", "Besoin"]
OBJETS_MISSION = ["Récupération de matériel", "Livraison chantier", "Enlèvement fournisseur", "Transport de personnel",
                  "Garage / entretien", "Carburant", "Administratif", "Autre"]
NIVEAUX = ["Vide", "1/4", "1/2", "3/4", "Plein"]


# =========================================================================== outils de mise en forme
def _norm(t) -> str:
    t = unicodedata.normalize("NFKD", str(t or "")).encode("ascii", "ignore").decode().upper()
    return re.sub(r"[^A-Z0-9%/]+", " ", t).strip()


class _Feuille:
    def __init__(self, ws, ncol: int):
        self.ws, self.n = ws, ncol

    def c(self, r, c, v=None, *, gras=False, taille=9, coul=NOIR, fond=None, al="left", va="center", wrap=True,
          bord=True, fmt=None, ital=False):
        x = self.ws.cell(r, c)
        if v is not None:
            x.value = v
        x.font = Font(name="Calibri", size=taille, bold=gras, color=coul, italic=ital)
        x.alignment = Alignment(horizontal=al, vertical=va, wrap_text=wrap)
        if fond:
            x.fill = fond
        if bord:
            x.border = CADRE
        if fmt:
            x.number_format = fmt
        return x

    def zone(self, r, c1, c2, v=None, r2=None, **kw):
        r2 = r2 or r
        for rr in range(r, r2 + 1):
            for cc in range(c1, c2 + 1):
                self.c(rr, cc, **{k: v_ for k, v_ in kw.items() if k in ("fond", "bord", "taille", "gras", "coul",
                                                                          "al", "fmt")})
        if c2 > c1 or r2 > r:
            self.ws.merge_cells(start_row=r, start_column=c1, end_row=r2, end_column=c2)
        return self.c(r, c1, v, **kw)

    def titre(self, r, texte, aide=""):
        self.zone(r, 1, self.n, texte, gras=True, taille=10, coul="FFFFFF", fond=F_TITRE)
        if aide:
            self.ws.cell(r, 1).value = f"{texte}   —   {aide}"
        self.ws.row_dimensions[r].height = 17
        if r > 3 and self.ws.row_dimensions[r - 1].height is None:
            self.ws.row_dimensions[r - 1].height = 8  # respiration entre blocs
        for cc in range(1, self.n + 1):
            self.ws.cell(r, cc).border = Border(bottom=EPAIS)

    def entetes(self, r, cols):
        """cols : [(texte, c1, c2)]"""
        for t, c1, c2 in cols:
            self.zone(r, c1, c2, t, gras=True, fond=F_ENTETE, al="center", taille=8)
        self.ws.row_dimensions[r].height = 26

    def lignes(self, r0, n, cols, hauteur=15):
        """cols : [(c1, c2, fond, fmt, al)] → cases vides (fusionnées) prêtes à remplir."""
        for r in range(r0, r0 + n):
            for c1, c2, fond, fmt, al in cols:
                self.zone(r, c1, c2, fond=fond or F_SAISIE, fmt=fmt, al=al or "left")
            self.ws.row_dimensions[r].height = hauteur

    def liste(self, plage: str, ref: str):
        dv = DataValidation(type="list", formula1=ref, allow_blank=True, showErrorMessage=False)
        self.ws.add_data_validation(dv)
        dv.add(plage)


def _logo(ws, logo: Path | None, ancre="A1", h=46):
    if logo and Path(logo).is_file():
        try:
            im = XLImage(str(logo))
            ratio = im.width / im.height if im.height else 1
            im.height, im.width = h, int(h * ratio)
            ws.add_image(im, ancre)
        except Exception:  # noqa: BLE001
            pass


def _listes(wb, colonnes: dict[str, list]) -> dict[str, str]:
    """Feuille « Listes » (masquée à l'impression) : une colonne par liste ; renvoie nom -> plage absolue."""
    ws = wb.create_sheet("Listes")
    refs = {}
    for j, (nom, vals) in enumerate(colonnes.items(), start=1):
        ws.cell(1, j, nom).font = Font(bold=True)
        for i, v in enumerate(vals, start=2):
            ws.cell(i, j, v)
        col = get_column_letter(j)
        refs[nom] = f"Listes!${col}$2:${col}${max(2, len(vals) + 1)}"
        ws.column_dimensions[col].width = max(12, min(45, max([len(str(v)) for v in vals] + [len(nom)]) + 2))
    return refs


def _pied(ws, texte):
    ws.oddFooter.left.text = texte
    ws.oddFooter.left.size = 7
    ws.oddFooter.right.text = "Page &P / &N"
    ws.oddFooter.right.size = 7


# =========================================================================== 1. journal de chantier
def journal_xlsx(chantier: str = "", code_chantier: str = "", engins: list[dict] | None = None,
                 taches: list[dict] | None = None, personnel: list[str] | None = None,
                 logo: Path | None = None, catalogue: list[dict] | None = None) -> bytes:
    """Journal de chantier journalier (A4 paysage, 2 pages). engins : [{code, designation, unite, norme}] ;
    taches : [{n, designation, unite, qte, cumul}] (DQE du chantier) ; personnel : noms habituels."""
    engins, taches, personnel = engins or [], taches or [], personnel or []
    cat = catalogue or engins  # liste déroulante des codes parc (tout le parc) ; `engins` = lignes pré-remplies
    wb = Workbook()
    ws = wb.active
    ws.title = "Journal"
    N = 17
    F = _Feuille(ws, N)
    larg = [9, 11, 11, 13, 11, 10, 10, 10, 8, 9, 9, 9, 9, 8, 8, 9, 14]
    for i, w in enumerate(larg, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w
    eng_codes = [e["code"] for e in cat]
    refs = _listes(wb, {
        "Météo": METEO, "Présence": PRESENCE, "Statut engin": STATUTS_ENGIN, "Incident": INCIDENTS,
        "Livraison": LIVRAISON, "Unité compteur": ["h", "km"],
        "Code parc": eng_codes or [""], "Engin": [e.get("designation", "") for e in cat] or [""],
        "Unité": [e.get("unite", "h") for e in cat] or [""], "Norme": [e.get("norme") or "" for e in cat] or [""],
        "N° prix": [t["n"] for t in taches] or [""]})
    lst = wb["Listes"]
    lst.sheet_state = "hidden"

    # ---- en-tête
    ws.row_dimensions[1].height = 22
    ws.row_dimensions[2].height = 22
    _logo(ws, logo)
    F.zone(1, 3, 13, "JOURNAL DE CHANTIER", r2=2, gras=True, taille=18, al="center", bord=False)
    F.zone(1, 14, 17, "Rapport journalier · à remplir chaque jour", taille=8, coul=GRIS_T, al="right", bord=False)
    F.zone(2, 14, 17, MARQUE_JOURNAL, taille=7, coul="BBBBBB", al="right", bord=False)
    ws.cell(2, 14).font = Font(size=7, color="BBBBBB")
    F.zone(3, 1, 17, "Remplir à la main ou dans Excel, puis importer le soir : Travaux › 📝 Saisie du jour › 📥 Importer. "
                     "Cases blanches = à remplir ; cases vertes = calculées automatiquement.",
           taille=8, coul=GRIS_T, ital=True, bord=False)

    # ---- 1. données du jour
    r = 5
    F.titre(r, "1. DONNÉES DU JOUR")
    champs = [[("Chantier", 1, 2, 3, 6, f"{code_chantier} · {chantier}".strip(" ·") or None),
               ("Date", 7, 7, 8, 9, None), ("Rédacteur", 10, 11, 12, 14, None), ("Fonction", 15, 15, 16, 17, None)],
              [("Météo", 1, 2, 3, 6, None), ("Début", 7, 7, 8, 9, None), ("Fin", 10, 11, 12, 14, None),
               ("Heures perdues", 15, 15, 16, 17, None)]]
    for i, ligne in enumerate(champs):
        rr = r + 1 + i
        for lab, l1, l2, v1, v2, val in ligne:
            F.zone(rr, l1, l2, lab, gras=True, fond=F_LABEL)
            F.zone(rr, v1, v2, val, fond=F_SAISIE)
        ws.row_dimensions[rr].height = 18
    ws.cell(r + 1, 8).number_format = "DD/MM/YYYY"
    ws.cell(r + 2, 8).number_format = "HH:MM"
    ws.cell(r + 2, 12).number_format = "HH:MM"
    F.liste(f"C{r + 2}", refs["Météo"])

    # ---- 2. personnel PWC (deux colonnes de 12)
    r = 9
    F.titre(r, "2. PERSONNEL PWC", "Présence : P présent · A absent · C congé · M malade / permission")
    blocs = [(1, 2, 4, 6, 7), (9, 10, 12, 14, 15)]  # N°, Nom (2 col), Fonction, Présence, Heures
    hd = []
    for n_, nom, fct, pre, hr in blocs:
        hd += [("N°", n_, n_), ("Nom et prénoms", nom, nom + 1), ("Fonction", fct, fct + 1), ("Présence", pre, pre),
               ("Heures", hr, hr)]
    F.entetes(r + 1, hd)
    NP = 12
    for i in range(NP):
        rr = r + 2 + i
        for k, (n_, nom, fct, pre, hr) in enumerate(blocs):
            num = i + 1 + k * NP
            F.c(rr, n_, num, al="center", fond=F_LABEL, coul=GRIS_T)
            F.zone(rr, nom, nom + 1, personnel[num - 1] if num - 1 < len(personnel) else None)
            F.zone(rr, fct, fct + 1)
            F.c(rr, pre, al="center")
            F.c(rr, hr, al="center", fmt="0.0")
        ws.row_dimensions[rr].height = 17
    for k, (n_, nom, fct, pre, hr) in enumerate(blocs):
        a = get_column_letter(pre)
        F.liste(f"{a}{r + 2}:{a}{r + 1 + NP}", refs["Présence"])
    rt = r + 2 + NP
    pa, pb, ha, hb = (get_column_letter(blocs[0][3]), get_column_letter(blocs[1][3]), get_column_letter(blocs[0][4]),
                      get_column_letter(blocs[1][4]))
    F.zone(rt, 1, 6, "TOTAL PERSONNEL PWC — présents", gras=True, fond=F_TOTAL)
    F.c(rt, 7, f'=COUNTIF({pa}{r + 2}:{pa}{rt - 1},"P")+COUNTIF({pb}{r + 2}:{pb}{rt - 1},"P")', gras=True,
        fond=F_CALC, al="center")
    F.zone(rt, 8, 14, "heures travaillées", gras=True, fond=F_TOTAL, al="right")
    F.zone(rt, 15, 17, f"=SUM({ha}{r + 2}:{ha}{rt - 1})+SUM({hb}{r + 2}:{hb}{rt - 1})", gras=True, fond=F_CALC,
           al="center", fmt="0.0")

    # ---- 3. sous-traitants
    r = rt + 2
    F.titre(r, "3. SOUS-TRAITANTS ET TÂCHERONS")
    F.entetes(r + 1, [("Entreprise", 1, 3), ("Tâche réalisée", 4, 9), ("Effectif", 10, 10), ("Heures", 11, 11),
                      ("Observation", 12, 17)])
    F.lignes(r + 2, 4, [(1, 3, None, None, None), (4, 9, None, None, None), (10, 10, None, "0", "center"),
                        (11, 11, None, "0.0", "center"), (12, 17, None, None, None)], 18)
    rt2 = r + 6
    F.zone(rt2, 1, 9, "TOTAL SOUS-TRAITANTS", gras=True, fond=F_TOTAL)
    F.c(rt2, 10, f"=SUM(J{r + 2}:J{rt2 - 1})", gras=True, fond=F_CALC, al="center")
    F.c(rt2, 11, f"=SUM(K{r + 2}:K{rt2 - 1})", gras=True, fond=F_CALC, al="center", fmt="0.0")
    F.zone(rt2, 12, 15, "EFFECTIF TOTAL SUR SITE", gras=True, fond=F_TOTAL, al="right")
    F.zone(rt2, 16, 17, f"=G{rt}+J{rt2}", gras=True, fond=F_CALC, al="center")
    ws.row_breaks.append(Break(id=rt2))

    # ---- 4. engins
    r = rt2 + 2
    F.titre(r, "4. ENGINS, CAMIONS ET CARBURANT",
            "un engin par ligne · conso réelle = gasoil ÷ heures (L/h) ou ÷ km × 100 (L/100 km)")
    F.entetes(r + 1, [("Code parc", 1, 1), ("Engin / camion", 2, 3), ("Conducteur", 4, 4), ("Statut", 5, 5),
                      ("Compteur départ", 6, 6), ("Compteur arrivée", 7, 7), ("Utilisation", 8, 8), ("Unité", 9, 9),
                      ("Gasoil servi (L)", 10, 10), ("Conso réelle", 11, 11), ("Norme", 12, 12), ("Contrôle", 13, 13),
                      ("Voyages", 14, 14), ("Benne (m³)", 15, 15), ("Volume (m³)", 16, 16),
                      ("Activité / observation", 17, 17)])
    NE = max(14, len(engins))
    r0 = r + 2
    for i in range(NE):
        rr = r0 + i
        e = engins[i] if i < len(engins) else None
        F.c(rr, 1, e["code"] if e else None)
        F.zone(rr, 2, 3, e.get("designation") if e else
               f'=IFERROR(VLOOKUP(A{rr},Listes!$G:$H,2,FALSE),"")')
        F.c(rr, 4)
        F.c(rr, 5, "En activité" if e else None, taille=8)
        F.c(rr, 6, fmt="#,##0.0")
        F.c(rr, 7, fmt="#,##0.0")
        F.c(rr, 8, f'=IF(AND(ISNUMBER(F{rr}),ISNUMBER(G{rr})),G{rr}-F{rr},"")', fond=F_CALC, fmt="#,##0.0",
            al="center")
        F.c(rr, 9, e.get("unite") if e else f'=IFERROR(VLOOKUP(A{rr},Listes!$G:$I,3,FALSE),"")', al="center")
        F.c(rr, 10, fmt="0", al="center")
        F.c(rr, 11, f'=IF(AND(ISNUMBER(H{rr}),H{rr}>0,ISNUMBER(J{rr})),IF(I{rr}="km",J{rr}/H{rr}*100,J{rr}/H{rr}),"")',
            fond=F_CALC, fmt="0.0", al="center")
        F.c(rr, 12, (e.get("norme") or None) if e else f'=IFERROR(VLOOKUP(A{rr},Listes!$G:$J,4,FALSE),"")',
            fmt="0.0", al="center")
        F.c(rr, 13, f'=IF(AND(ISNUMBER(K{rr}),ISNUMBER(L{rr}),L{rr}>0),IF(K{rr}>L{rr}*1.2,"⚠ élevée",'
                    f'IF(K{rr}<L{rr}*0.6,"⚠ basse","OK")),"")', fond=F_CALC, al="center", taille=8)
        F.c(rr, 14, fmt="0", al="center")
        F.c(rr, 15, fmt="0.0", al="center")
        F.c(rr, 16, f'=IF(AND(ISNUMBER(N{rr}),ISNUMBER(O{rr})),N{rr}*O{rr},"")', fond=F_CALC, fmt="0.0",
            al="center")
        F.c(rr, 17, taille=8)
        ws.row_dimensions[rr].height = 18
    re_ = r0 + NE - 1
    F.liste(f"A{r0}:A{re_}", refs["Code parc"])
    F.liste(f"E{r0}:E{re_}", refs["Statut engin"])
    F.liste(f"I{r0}:I{re_}", refs["Unité compteur"])
    rt3 = re_ + 1
    F.zone(rt3, 1, 9, "TOTAL ENGINS", gras=True, fond=F_TOTAL)
    F.c(rt3, 10, f"=SUM(J{r0}:J{re_})", gras=True, fond=F_CALC, al="center", fmt="0")
    F.zone(rt3, 11, 13, "voyages / volume", fond=F_TOTAL, al="right")
    F.c(rt3, 14, f"=SUM(N{r0}:N{re_})", gras=True, fond=F_CALC, al="center")
    F.c(rt3, 15, None, fond=F_TOTAL)
    F.c(rt3, 16, f"=SUM(P{r0}:P{re_})", gras=True, fond=F_CALC, al="center", fmt="0.0")
    F.c(rt3, 17, None, fond=F_TOTAL)

    # ---- 5. gasoil
    r = rt3 + 2
    F.titre(r, "5. GASOIL DU CHANTIER")
    cols5 = [("Stock de la veille (L)", 1, 3), ("Approvisionnement du jour (L)", 4, 6), ("Consommé du jour (L)", 7, 8),
             ("Stock théorique fin (L)", 9, 10), ("Stock mesuré / jauge (L)", 11, 12), ("Écart (L)", 13, 14),
             ("Ratio gasoil (L/m³)", 15, 17)]
    F.entetes(r + 1, cols5)
    rv = r + 2
    for t, c1, c2 in cols5:
        F.zone(rv, c1, c2, fond=F_SAISIE, al="center", fmt="#,##0")
    ws.cell(rv, 7).value = f"=J{rt3}"
    ws.cell(rv, 9).value = f'=IF(ISNUMBER(A{rv}),A{rv}+N(D{rv})-G{rv},"")'
    ws.cell(rv, 13).value = f'=IF(AND(ISNUMBER(K{rv}),ISNUMBER(I{rv})),K{rv}-I{rv},"")'
    ws.cell(rv, 15).value = f'=IF(N(P{rt3})>0,G{rv}/P{rt3},"")'
    ws.cell(rv, 15).number_format = "0.00"
    for c in (7, 9, 13, 15):
        ws.cell(rv, c).fill = F_CALC
    ws.row_dimensions[rv].height = 22

    # ---- 6. matériaux
    r = rv + 2
    F.titre(r, "6. MATÉRIAUX LIVRÉS ET BESOINS")
    F.entetes(r + 1, [("Article", 1, 4), ("Quantité", 5, 5), ("Unité", 6, 6), ("Fournisseur / N° BL", 7, 9),
                      ("Livré / Besoin", 10, 10), ("Observation", 11, 17)])
    F.lignes(r + 2, 4, [(1, 4, None, None, None), (5, 5, None, "#,##0.##", "center"), (6, 6, None, None, "center"),
                        (7, 9, None, None, None), (10, 10, None, None, "center"), (11, 17, None, None, None)], 18)
    F.liste(f"J{r + 2}:J{r + 5}", refs["Livraison"])
    ws.row_breaks.append(Break(id=r + 5))

    # ---- 7. travaux
    r = r + 7
    F.titre(r, "7. SITUATION DES TRAVAUX",
            "n° de prix du DQE si connu · quantité réalisée AUJOURD'HUI dans l'unité du DQE")
    F.entetes(r + 1, [("N° prix", 1, 1), ("Désignation des travaux", 2, 5), ("Unité", 6, 6), ("Qté marché", 7, 7),
                      ("Cumul J-1", 8, 8), ("Prévu jour", 9, 9), ("Réalisé jour", 10, 10), ("Cumul", 11, 11),
                      ("% avanc.", 12, 12), ("PK début", 13, 13), ("PK fin", 14, 14), ("Commentaire", 15, 17)])
    NT = 10
    r0 = r + 2
    for i in range(NT):
        rr = r0 + i
        t = taches[i] if i < len(taches) else None
        F.c(rr, 1, t["n"] if t else None, al="center")
        F.zone(rr, 2, 5, t["designation"] if t else None, taille=8)
        F.c(rr, 6, t.get("unite") if t else None, al="center")
        F.c(rr, 7, t.get("qte") if t else None, fmt="#,##0.##", al="center")
        F.c(rr, 8, t.get("cumul") if t else None, fmt="#,##0.##", al="center")
        F.c(rr, 9, fmt="#,##0.##", al="center")
        F.c(rr, 10, fmt="#,##0.##", al="center")
        F.c(rr, 11, f'=IF(OR(ISNUMBER(H{rr}),ISNUMBER(J{rr})),N(H{rr})+N(J{rr}),"")', fond=F_CALC,
            fmt="#,##0.##", al="center")
        F.c(rr, 12, f'=IF(AND(ISNUMBER(K{rr}),N(G{rr})>0),K{rr}/G{rr},"")', fond=F_CALC, fmt="0%", al="center")
        F.c(rr, 13, al="center")
        F.c(rr, 14, al="center")
        F.zone(rr, 15, 17, taille=8)
        ws.row_dimensions[rr].height = 17
    F.liste(f"A{r0}:A{r0 + NT - 1}", refs["N° prix"])

    # ---- 8. programme J+1
    r = r0 + NT + 1
    F.titre(r, "8. PROGRAMME DU LENDEMAIN (J+1)")
    F.entetes(r + 1, [("Tâche prévue", 1, 8), ("Moyens : équipes, engins, matériaux", 9, 17)])
    F.lignes(r + 2, 3, [(1, 8, None, None, None), (9, 17, None, None, None)], 18)

    # ---- 9. problèmes
    r = r + 6
    F.titre(r, "9. PROBLÈMES RENCONTRÉS ET MESURES CORRECTIVES")
    F.entetes(r + 1, [("Problème rencontré", 1, 8), ("Mesure corrective", 9, 15), ("Responsable", 16, 17)])
    F.lignes(r + 2, 3, [(1, 8, None, None, None), (9, 15, None, None, None), (16, 17, None, None, None)], 18)

    # ---- 10. sécurité
    r = r + 6
    F.titre(r, "10. SÉCURITÉ, INCIDENTS ET ENVIRONNEMENT")
    F.entetes(r + 1, [("Type", 1, 2), ("Description", 3, 11), ("Mesure prise", 12, 17)])
    F.lignes(r + 2, 2, [(1, 2, None, None, None), (3, 11, None, None, None), (12, 17, None, None, None)], 18)
    F.liste(f"A{r + 2}:A{r + 3}", refs["Incident"])

    # ---- 11. observations
    r = r + 5
    F.titre(r, "11. OBSERVATIONS, VISITES ET RECOMMANDATIONS")
    F.zone(r + 1, 1, 17, None, r2=r + 2, fond=F_SAISIE, va="top")
    ws.row_dimensions[r + 1].height = ws.row_dimensions[r + 2].height = 18

    # ---- visas
    r = r + 4
    for (t, c1, c2) in [("Le rédacteur", 1, 5), ("Le conducteur de travaux", 7, 11), ("Le directeur technique", 13, 17)]:
        F.zone(r, c1, c2, t, gras=True, fond=F_LABEL, al="center")
        F.zone(r + 1, c1, c2, "Nom, date et signature", r2=r + 2, taille=7, coul="AAAAAA", va="top")
    ws.row_dimensions[r + 1].height = ws.row_dimensions[r + 2].height = 20
    fin = r + 2

    ws.print_area = f"A1:Q{fin}"
    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.scale = 84  # échelle fixe : les sauts de page (3 pages) sont respectés par Excel
    ws.sheet_properties.pageSetUpPr.fitToPage = False
    ws.page_margins.left = ws.page_margins.right = 0.3
    ws.page_margins.top, ws.page_margins.bottom = 0.35, 0.45
    ws.print_options.horizontalCentered = True
    ws.freeze_panes = None
    ws.sheet_view.showGridLines = False
    ws.sheet_view.zoomScale = 100
    _pied(ws, f"PWC · Journal de chantier {chantier}".strip())

    # ---- mode d'emploi
    me = wb.create_sheet("Mode d'emploi", 1)
    me.sheet_view.showGridLines = False
    me.column_dimensions["A"].width = 4
    me.column_dimensions["B"].width = 110
    textes = [
        ("JOURNAL DE CHANTIER — MODE D'EMPLOI", True),
        ("", False),
        ("Sur papier : imprimez la feuille « Journal » (2 pages A4 paysage), remplissez-la dans la journée, "
         "photographiez-la le soir (bien à plat, toute la page) et importez la photo dans l'application.", False),
        ("Dans Excel : remplissez les cases blanches ; les cases vertes se calculent seules (utilisation des engins, "
         "conso réelle, contrôle par rapport à la norme, volume transporté, stock de gasoil, cumul et % d'avancement).",
         False),
        ("Un jour = un fichier (ou une feuille : clic droit sur l'onglet › Déplacer ou copier › Créer une copie).",
         False),
        ("Le soir : Application › Travaux › 📝 Saisie du jour › 📥 Importer un journal → vérifier → Enregistrer. "
         "Les travaux mettent à jour l'avancement, les engins vont dans Logistique (activité et carburant).", False),
        ("", False),
        ("Conseils pour un import parfait", True),
        ("• Engins : utilisez le code parc (liste déroulante) ; l'unité et la norme de consommation se remplissent.",
         False),
        ("• Travaux : indiquez le n° de prix du DQE quand vous le connaissez ; sinon une désignation claire suffit.",
         False),
        ("• « Réalisé jour » = la quantité faite AUJOURD'HUI, dans l'unité du DQE (m², m³, ml, U…).", False),
        ("• Ne supprimez pas les titres de blocs ni les en-têtes de colonnes : l'import s'appuie dessus. Vous pouvez "
         "ajouter des lignes à l'intérieur d'un tableau.", False),
    ]
    for i, (t, g) in enumerate(textes, start=2):
        x = me.cell(i, 2, t)
        x.font = Font(size=13 if i == 2 else 10, bold=g, color=ORANGE if g else NOIR)
        x.alignment = Alignment(wrap_text=True, vertical="top")
    me.cell(1, 2, MARQUE_JOURNAL).font = Font(size=7, color="BBBBBB")
    wb.active = 0
    bio = io.BytesIO()
    wb.save(bio)
    return bio.getvalue()


# =========================================================================== 2. fiche de sortie véhicule
def sortie_xlsx(vehicules: list[dict] | None = None, prix_gasoil: float = 725.0, logo: Path | None = None) -> bytes:
    """Fiche de sortie véhicule / engin (A4 portrait, imprimable) + « Registre du soir » pour saisir plusieurs
    fiches d'un coup. vehicules : [{code, immat, type, norme}] (norme en L/100 km)."""
    vehicules = vehicules or []
    wb = Workbook()
    ws = wb.active
    ws.title = "Fiche de sortie"
    N = 8
    F = _Feuille(ws, N)
    for i, w in enumerate([15, 14, 12, 13, 15, 14, 12, 13], start=1):
        ws.column_dimensions[get_column_letter(i)].width = w
    refs = _listes(wb, {"Code parc": [v["code"] for v in vehicules] or [""],
                        "Immatriculation": [v.get("immat", "") for v in vehicules] or [""],
                        "Type": [v.get("type", "") for v in vehicules] or [""],
                        "Norme": [v.get("norme") or "" for v in vehicules] or [""],
                        "Objet": OBJETS_MISSION, "Niveau": NIVEAUX, "Oui/Non": ["Oui", "Non"],
                        "Prix gasoil": [prix_gasoil]})
    wb["Listes"].sheet_state = "hidden"
    ws.row_dimensions[1].height = 24
    ws.row_dimensions[2].height = 24
    _logo(ws, logo, h=50)
    F.zone(1, 3, 6, "FICHE DE SORTIE VÉHICULE / ENGIN", r2=2, gras=True, taille=15, al="center", bord=False)
    F.c(1, 7, "N° fiche :", gras=True, al="right", fond=F_LABEL)
    F.c(1, 8, None, fond=F_SAISIE, gras=True, taille=11, al="center")
    F.zone(2, 7, 8, MARQUE_SORTIE, taille=7, coul="BBBBBB", al="right", bord=False)

    def champ(r, lab, c_lab, c_val1, c_val2, val=None, fmt=None, h=27):
        F.c(r, c_lab, lab, gras=True, fond=F_LABEL, taille=9)
        x = F.zone(r, c_val1, c_val2, val, fond=F_SAISIE, fmt=fmt)
        ws.row_dimensions[r].height = h
        return x

    r = 4
    F.titre(r, "1. VÉHICULE")
    champ(5, "Code parc", 1, 2, 2)
    champ(5, "Immatriculation", 3, 4, 4, '=IFERROR(VLOOKUP(B5,Listes!$A:$B,2,FALSE),"")')
    champ(5, "Type engin / benne", 5, 6, 8, '=IFERROR(VLOOKUP(B5,Listes!$A:$C,3,FALSE),"")')
    champ(6, "Km / compteur départ", 1, 2, 2, fmt="#,##0")
    champ(6, "Km / compteur retour", 3, 4, 4, fmt="#,##0")
    champ(6, "Km parcourus", 5, 6, 6, '=IF(AND(ISNUMBER(B6),ISNUMBER(D6)),D6-B6,"")', fmt="#,##0")
    ws.cell(6, 6).fill = F_CALC
    champ(6, "Niveau au départ", 7, 8, 8)
    champ(7, "Conso norme (L/100 km)", 1, 2, 2, '=IFERROR(VLOOKUP(B5,Listes!$A:$D,4,FALSE),"")', fmt="0.0")
    champ(7, "Km prévus", 3, 4, 4, '=IF(SUM(C17:C20)>0,SUM(C17:C20),"")', fmt="#,##0")
    ws.cell(7, 4).fill = F_CALC
    champ(7, "Carburant estimé", 5, 6, 6, '=IF(AND(ISNUMBER(B7),ISNUMBER(D7)),ROUND(D7*B7/100,0),"")', fmt='0" L"')
    ws.cell(7, 6).fill = F_CALC
    champ(7, "Estimation (F CFA)", 7, 8, 8, '=IF(ISNUMBER(F7),F7*Listes!$H$2,"")', fmt="#,##0")
    ws.cell(7, 8).fill = F_CALC
    champ(8, "Carburant servi (L)", 1, 2, 2, fmt="0")
    champ(8, "Conso réelle (L/100)", 3, 4, 4, '=IF(AND(ISNUMBER(B8),N(F6)>0),B8/F6*100,"")', fmt="0.0")
    ws.cell(8, 4).fill = F_CALC
    champ(8, "Niveau au retour", 5, 6, 6)
    champ(8, "Bon carburant n°", 7, 8, 8)
    F.liste("B5", refs["Code parc"])
    F.liste("H6", refs["Niveau"])
    F.liste("F8", refs["Niveau"])

    r = 10
    F.titre(r, "2. MISSION")
    champ(11, "Date de sortie", 1, 2, 2, fmt="DD/MM/YYYY")
    champ(11, "Heure de sortie", 3, 4, 4, fmt="HH:MM")
    champ(11, "Retour prévu le", 5, 6, 6, fmt="DD/MM/YYYY")
    champ(11, "Objet", 7, 8, 8)
    champ(12, "Date de retour", 1, 2, 2, fmt="DD/MM/YYYY")
    champ(12, "Heure de retour", 3, 4, 4, fmt="HH:MM")
    champ(12, "Chantier / imputation", 5, 6, 8)
    F.liste("H11", refs["Objet"])
    F.c(14, 1, "Chauffeur", gras=True, fond=F_LABEL)
    F.zone(14, 2, 4, fond=F_SAISIE)
    F.c(14, 5, "Service", gras=True, fond=F_LABEL)
    F.zone(14, 6, 6, "LOGISTIQUE", fond=F_SAISIE)
    F.c(14, 7, "Téléphone", gras=True, fond=F_LABEL)
    F.zone(14, 8, 8, fond=F_SAISIE)
    ws.row_dimensions[14].height = 27
    F.entetes(16, [("Date", 1, 1), ("Itinéraire (départ → arrivée)", 2, 2), ("Km à parcourir", 3, 3),
                   ("Objet / chargement", 4, 6), ("Passagers / contact", 7, 8)])
    F.lignes(17, 4, [(1, 1, None, "DD/MM/YYYY", "center"), (2, 2, None, None, None), (3, 3, None, "#,##0", "center"),
                     (4, 6, None, None, None), (7, 8, None, None, None)], 34)
    ws.column_dimensions["B"].width = 24

    r = 22
    F.titre(r, "3. ÉTAT AU RETOUR")
    champ(23, "État du véhicule", 1, 2, 4)
    champ(23, "Dommage / panne", 5, 6, 8)
    F.c(24, 1, "Observations", gras=True, fond=F_LABEL)
    F.zone(24, 2, 8, None, r2=25, fond=F_SAISIE, va="top")

    r = 27
    F.titre(r, "4. VISAS")
    for t, c1, c2 in [("Responsable parc auto", 1, 2), ("Logisticien", 3, 4), ("Responsable supply chain", 5, 6),
                      ("Sécurité (poste de garde)", 7, 8)]:
        F.zone(28, c1, c2, t, gras=True, fond=F_LABEL, al="center", taille=8)
        F.zone(29, c1, c2, "Nom, date, signature", r2=32, taille=7, coul="AAAAAA", va="top")
    for rr in range(29, 33):
        ws.row_dimensions[rr].height = 22
    ws.row_dimensions[24].height = ws.row_dimensions[25].height = 24
    ws.row_dimensions[33].height = ws.row_dimensions[34].height = 22
    F.c(33, 7, "Heure sortie", gras=True, fond=F_LABEL, taille=8)
    F.c(33, 8, fmt="HH:MM")
    F.c(34, 7, "Heure retour", gras=True, fond=F_LABEL, taille=8)
    F.c(34, 8, fmt="HH:MM")
    F.zone(33, 1, 6, "Aucun véhicule ne sort sans fiche visée par le parc auto et la logistique. La sécurité note "
                     "l'heure et le compteur à la sortie et au retour.", r2=34, taille=8, coul=GRIS_T, ital=True,
           bord=False)
    ws.print_area = "A1:H34"
    ws.page_setup.orientation = "portrait"
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 1
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_margins.left = ws.page_margins.right = 0.4
    ws.print_options.horizontalCentered = True
    ws.sheet_view.showGridLines = False
    _pied(ws, "PWC · Fiche de sortie véhicule")

    # ---- registre du soir
    rg = wb.create_sheet("Registre du soir", 1)
    G = _Feuille(rg, len(COLS_REGISTRE))
    G.zone(1, 1, 10, "REGISTRE DES SORTIES DE VÉHICULES — une ligne par fiche", gras=True, taille=13, bord=False)
    G.zone(1, 11, len(COLS_REGISTRE), MARQUE_SORTIE, taille=7, coul="BBBBBB", al="right", bord=False)
    G.zone(2, 1, len(COLS_REGISTRE), "Le soir, recopiez ici les fiches papier de la journée (ou importez directement "
                                     "les photos des fiches dans l'application). Cases vertes = calculées.",
           taille=8, coul=GRIS_T, ital=True, bord=False)
    for j, (t, w, fmt) in enumerate(COLS_REGISTRE, start=1):
        G.c(4, j, t, gras=True, fond=F_ENTETE, al="center", taille=8)
        rg.column_dimensions[get_column_letter(j)].width = w
    rg.row_dimensions[4].height = 30
    idx = {t: j for j, (t, w, f) in enumerate(COLS_REGISTRE, start=1)}
    L = lambda t: get_column_letter(idx[t])  # noqa: E731
    for rr in range(5, 65):
        for j, (t, w, fmt) in enumerate(COLS_REGISTRE, start=1):
            G.c(rr, j, fmt=fmt, al="center" if fmt else "left", taille=8)
        rg.cell(rr, idx["Immatriculation"]).value = \
            f'=IF({L("Code parc")}{rr}="","",IFERROR(VLOOKUP({L("Code parc")}{rr},Listes!$A:$B,2,FALSE),""))'
        rg.cell(rr, idx["Km parcourus"]).value = \
            f'=IF(AND(ISNUMBER({L("Km départ")}{rr}),ISNUMBER({L("Km retour")}{rr})),{L("Km retour")}{rr}-{L("Km départ")}{rr},"")'
        for t in ("Immatriculation", "Km parcourus"):
            rg.cell(rr, idx[t]).fill = F_CALC
    G.liste(f"{L('Code parc')}5:{L('Code parc')}64", refs["Code parc"])
    G.liste(f"{L('Objet')}5:{L('Objet')}64", refs["Objet"])
    for t in ("Visa parc auto", "Visa logistique", "Visa supply chain"):
        G.liste(f"{L(t)}5:{L(t)}64", refs["Oui/Non"])
    rg.freeze_panes = "A5"
    rg.sheet_view.showGridLines = False
    rg.page_setup.orientation = "landscape"
    rg.page_setup.fitToWidth, rg.page_setup.fitToHeight = 1, 0
    rg.sheet_properties.pageSetUpPr.fitToPage = True
    wb.active = 0
    bio = io.BytesIO()
    wb.save(bio)
    return bio.getvalue()


COLS_REGISTRE = [("N° fiche", 9, None), ("Date sortie", 11, "DD/MM/YYYY"), ("Heure sortie", 8, "HH:MM"),
                 ("Code parc", 10, None), ("Immatriculation", 12, None), ("Chauffeur", 20, None),
                 ("Service", 12, None), ("Objet", 18, None), ("Itinéraire", 26, None), ("Km départ", 10, "#,##0"),
                 ("Km retour", 10, "#,##0"), ("Km parcourus", 9, "#,##0"), ("Carburant servi (L)", 9, "0"),
                 ("Date retour", 11, "DD/MM/YYYY"), ("Heure retour", 8, "HH:MM"), ("Responsable sécurité", 16, None),
                 ("Visa parc auto", 8, None), ("Visa logistique", 8, None), ("Visa supply chain", 8, None),
                 ("Observations", 28, None)]


# =========================================================================== lecture des fiches remplies (Excel)
def _val(v):
    if isinstance(v, str):
        v = v.strip()
        return v or None
    return v


def _num(v):
    v = _val(v)
    if v is None or isinstance(v, (datetime, date, time)):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = re.sub(r"[^\d,.\-]", "", str(v).replace(" ", "").replace(" ", "")).replace(",", ".")
    try:
        return float(s) if s not in ("", "-", ".") else None
    except ValueError:
        return None


def _date(v):
    v = _val(v)
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    if isinstance(v, (int, float)) and 30000 < v < 80000:
        from datetime import timedelta
        return date(1899, 12, 30) + timedelta(days=int(v))
    if isinstance(v, str):
        m = re.search(r"(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{2,4})", v)
        if m:
            j, mo, a = map(int, m.groups())
            a = a + 2000 if a < 100 else a
            try:
                return date(a, mo, j)
            except ValueError:
                return None
        m = re.search(r"(\d{4})-(\d{2})-(\d{2})", v)
        if m:
            return date(*map(int, m.groups()))
    return None


def _heure(v):
    v = _val(v)
    if isinstance(v, datetime):
        return v.strftime("%H:%M")
    if isinstance(v, time):
        return v.strftime("%H:%M")
    if isinstance(v, (int, float)) and 0 <= v < 1:
        m = round(v * 24 * 60)
        return f"{m // 60:02d}:{m % 60:02d}"
    if isinstance(v, str):
        m = re.search(r"(\d{1,2})\s*[hH:.]\s*(\d{0,2})", v)
        if m:
            return f"{int(m.group(1)):02d}:{int(m.group(2) or 0):02d}"
    return None


def _grille(ws) -> list[list]:
    return [[c for c in row] for row in ws.iter_rows(values_only=True)]


def _sans_num(t: str) -> str:
    return re.sub(r"^\d{1,2}\s+", "", _norm(t))


def _trouve(g, prefixe: str) -> tuple[int, int] | None:
    """Cellule dont le texte commence par `prefixe` (numéro de bloc « 4. » ignoré des deux côtés)."""
    p = _sans_num(prefixe)
    for i, row in enumerate(g):
        for j, v in enumerate(row):
            if isinstance(v, str) and _sans_num(v).startswith(p):
                return i, j
    return None


ETIQUETTES = {_norm(x) for x in (
    "Chantier", "Date", "Rédacteur", "Fonction", "Météo", "Début", "Fin", "Heures perdues", "N° fiche :",
    "Code parc", "Immatriculation", "Type engin / benne", "Km / compteur départ", "Km / compteur retour",
    "Km parcourus", "Niveau au départ", "Conso norme (L/100 km)", "Km prévus", "Carburant estimé",
    "Estimation (F CFA)", "Carburant servi (L)", "Conso réelle (L/100)", "Niveau au retour", "Bon carburant n°",
    "Date de sortie", "Heure de sortie", "Retour prévu le", "Objet", "Date de retour", "Heure de retour",
    "Chantier / imputation", "Chauffeur", "Service", "Téléphone", "État du véhicule", "Dommage / panne",
    "Observations")}


def _champ(g, label: str, decal: int = 1):
    """Valeur à droite d'une étiquette : première cellule non vide avant l'étiquette suivante (les cases calculées
    jamais ouvertes dans Excel sont vides : on ne déborde pas sur le champ voisin)."""
    p = _norm(label)
    for i, row in enumerate(g):
        for j, v in enumerate(row):
            if isinstance(v, str) and _norm(v) == p:
                for k in range(j + decal, min(len(row), j + decal + 3)):
                    x = row[k]
                    if isinstance(x, str) and _norm(x) in ETIQUETTES:
                        return None
                    if _val(x) is not None:
                        return x
                return None
    return None


def _table(g, titre: str) -> list[dict]:
    """Lignes d'un tableau : titre de bloc, puis ligne d'en-têtes, puis données jusqu'au TOTAL ou au bloc suivant."""
    t = _trouve(g, titre)
    if not t:
        return []
    i0 = t[0] + 1
    entetes = {}
    for j, v in enumerate(g[i0]):
        if isinstance(v, str) and v.strip():
            entetes.setdefault(v.strip(), []).append(j)
    out = []
    for row in g[i0 + 1:]:
        premier = next((v for v in row if _val(v) is not None), None)
        if isinstance(premier, str) and (re.match(r"^\d{1,2}\.\s", premier.strip())
                                         or _norm(premier).startswith("TOTAL") or premier.strip().startswith("Le ")):
            break
        d = {}
        for h, cols in entetes.items():
            d[h] = [row[j] if j < len(row) else None for j in cols]
        out.append(d)
    return out


def _vide(*vals) -> bool:
    return all(_val(v) is None for v in vals)


def lire_journal_xlsx(octets: bytes) -> list[dict]:
    """Journaux contenus dans un classeur au modèle PWC (une feuille = un jour). Liste vide si ce n'est pas le
    modèle. Les cellules calculées sont lues avec leur valeur ; si le fichier n'a jamais été ouvert dans Excel (pas
    de valeurs en cache), les calculs sont refaits ici."""
    try:
        wbv = load_workbook(io.BytesIO(octets), data_only=True)
    except Exception:  # noqa: BLE001
        return []
    out = []
    for ws in wbv.worksheets:
        if ws.title in ("Listes", "Mode d'emploi") or ws.sheet_state != "visible":
            continue
        g = _grille(ws)
        if not _trouve(g, "DONNÉES DU JOUR") or not _trouve(g, "SITUATION DES TRAVAUX"):
            continue
        j = {"feuille": ws.title, "chantier": _val(_champ(g, "Chantier")), "date": _date(_champ(g, "Date")),
             "redacteur": _val(_champ(g, "Rédacteur")), "fonction": _val(_champ(g, "Fonction")),
             "meteo": _val(_champ(g, "Météo")), "debut": _heure(_champ(g, "Début")),
             "fin": _heure(_champ(g, "Fin")), "heures_perdues": _num(_champ(g, "Heures perdues"))}
        # personnel : deux colonnes de « Nom et prénoms »
        pers = []
        for d in _table(g, "PERSONNEL PWC"):
            noms, fcts, pres, hrs = (d.get("Nom et prénoms", []), d.get("Fonction", []), d.get("Présence", []),
                                     d.get("Heures", []))
            for k in range(len(noms)):
                nom = _val(noms[k])
                if nom and not isinstance(nom, (int, float)):
                    pres_k = _val(pres[k] if k < len(pres) else None)
                    h = _num(hrs[k] if k < len(hrs) else None)
                    pers.append({"nom": str(nom), "fonction": _val(fcts[k] if k < len(fcts) else None) or "",
                                 "presence": str(pres_k or ("P" if h else "")).upper()[:1], "heures": h})
        j["personnel"] = pers
        st_ = []
        for d in _table(g, "SOUS-TRAITANTS"):
            e, t, n, h, o = (d.get(k, [None])[0] for k in ("Entreprise", "Tâche réalisée", "Effectif", "Heures",
                                                            "Observation"))
            if not _vide(e, t, n):
                st_.append({"entreprise": _val(e) or "", "tache": _val(t) or "", "effectif": _num(n),
                            "heures": _num(h), "observation": _val(o) or ""})
        j["sous_traitants"] = st_
        eng = []
        for d in _table(g, "ENGINS"):
            v = {k: d.get(k, [None])[0] for k in d}
            code, nom = _val(v.get("Code parc")), _val(v.get("Engin / camion"))
            dep, arr, gas = _num(v.get("Compteur départ")), _num(v.get("Compteur arrivée")), _num(v.get("Gasoil servi (L)"))
            voy, ben = _num(v.get("Voyages")), _num(v.get("Benne (m³)"))
            act = _val(v.get("Activité / observation"))
            if not code and not nom:
                continue
            if all(x is None for x in (dep, arr, gas, voy)) and not act and _val(v.get("Conducteur")) is None:
                continue  # engin pré-rempli mais rien saisi ce jour
            unite = str(_val(v.get("Unité")) or "h")
            util = round(arr - dep, 2) if dep is not None and arr is not None else None
            eng.append({"code": str(code or "").upper(), "engin": str(nom or ""),
                        "conducteur": _val(v.get("Conducteur")) or "", "statut": _val(v.get("Statut")) or "",
                        "compteur_debut": dep, "compteur_fin": arr, "unite": unite, "utilisation": util,
                        "carburant_l": gas, "norme": _num(v.get("Norme")), "voyages": voy, "benne_m3": ben,
                        "volume_m3": voy * ben if voy is not None and ben is not None else None,
                        "activite": act or ""})
        j["engins"] = eng
        gs = _table(g, "GASOIL DU CHANTIER")
        gv = {k: v[0] for k, v in gs[0].items()} if gs else {}
        conso = sum(e["carburant_l"] or 0 for e in eng)
        stock_v = _num(gv.get("Stock de la veille (L)"))
        appro = _num(gv.get("Approvisionnement du jour (L)"))
        vol = sum(e["volume_m3"] or 0 for e in eng)
        j["gasoil"] = {"stock_veille": stock_v, "appro": appro, "consomme": conso,
                       "stock_theorique": (stock_v + (appro or 0) - conso) if stock_v is not None else None,
                       "stock_mesure": _num(gv.get("Stock mesuré / jauge (L)")), "volume_m3": vol or None,
                       "ratio_l_m3": round(conso / vol, 2) if vol else None}
        trv = []
        for d in _table(g, "SITUATION DES TRAVAUX"):
            v = {k: d.get(k, [None])[0] for k in d}
            des, n = _val(v.get("Désignation des travaux")), _val(v.get("N° prix"))
            rj = _num(v.get("Réalisé jour"))
            if not des and not n:
                continue
            trv.append({"n_prix": str(n or "").strip(), "designation": str(des or ""), "unite": _val(v.get("Unité")) or "",
                        "qte_marche": _num(v.get("Qté marché")), "cumul_veille": _num(v.get("Cumul J-1")),
                        "prevu": _num(v.get("Prévu jour")), "realise": rj, "pk_debut": _val(v.get("PK début")) or "",
                        "pk_fin": _val(v.get("PK fin")) or "", "commentaire": _val(v.get("Commentaire")) or ""})
        j["travaux"] = trv
        j["programme"] = [{"tache": _val(d["Tâche prévue"][0]) or "",
                           "moyens": _val(d.get("Moyens : équipes, engins, matériaux", [None])[0]) or ""}
                          for d in _table(g, "PROGRAMME") if not _vide(d["Tâche prévue"][0])]
        j["materiaux"] = [{"article": _val(d["Article"][0]), "quantite": _num(d["Quantité"][0]),
                           "unite": _val(d["Unité"][0]) or "", "fournisseur": _val(d["Fournisseur / N° BL"][0]) or "",
                           "type": _val(d["Livré / Besoin"][0]) or "", "observation": _val(d["Observation"][0]) or ""}
                          for d in _table(g, "MATÉRIAUX") if not _vide(d["Article"][0])]
        j["problemes"] = [{"probleme": _val(d["Problème rencontré"][0]) or "",
                           "mesure": _val(d["Mesure corrective"][0]) or "", "responsable": _val(d["Responsable"][0]) or ""}
                          for d in _table(g, "PROBLÈMES") if not _vide(d["Problème rencontré"][0], d["Mesure corrective"][0])]
        j["securite"] = [{"type": _val(d["Type"][0]) or "", "description": _val(d["Description"][0]) or "",
                          "mesure": _val(d["Mesure prise"][0]) or ""}
                         for d in _table(g, "SÉCURITÉ") if not _vide(d["Description"][0], d["Type"][0])]
        t = _trouve(g, "OBSERVATIONS")
        j["observations"] = _val(g[t[0] + 1][0]) if t and t[0] + 1 < len(g) else None
        j["observations"] = j["observations"] if j["observations"] != "Le rédacteur" else None
        if not (j["date"] or pers or eng or trv):
            continue
        out.append(j)
    return out


def lire_sorties_xlsx(octets: bytes) -> list[dict]:
    """Sorties de véhicules d'un classeur au modèle PWC : lignes du « Registre du soir » et fiche remplie."""
    try:
        wb = load_workbook(io.BytesIO(octets), data_only=True)
    except Exception:  # noqa: BLE001
        return []
    out = []
    for ws in wb.worksheets:
        if ws.title == "Listes":
            continue
        g = _grille(ws)
        t = _trouve(g, "REGISTRE DES SORTIES")
        if t:
            ent = None
            for i, row in enumerate(g):
                if any(isinstance(v, str) and _norm(v) == "N FICHE" for v in row):
                    ent = i
                    break
            if ent is None:
                continue
            idx = {str(v).strip(): j for j, v in enumerate(g[ent]) if isinstance(v, str)}
            for row in g[ent + 1:]:
                v = {k: (row[j] if j < len(row) else None) for k, j in idx.items()}
                if _vide(v.get("Code parc"), v.get("Immatriculation"), v.get("Chauffeur"), v.get("Date sortie")):
                    continue
                out.append(_sortie(v, ws.title))
            continue
        if _trouve(g, "FICHE DE SORTIE VÉHICULE") and _trouve(g, "1. VÉHICULE"):
            iti = []
            ti = _trouve(g, "Itinéraire (départ → arrivée)")
            if ti:
                for row in g[ti[0] + 1: ti[0] + 6]:
                    if isinstance(row[0], str) and re.match(r"^\d\.", row[0].strip()):
                        break
                    if not _vide(row[1], row[2], row[3]):
                        iti.append(" ".join(str(x) for x in (_val(row[1]), f"({_num(row[2]):g} km)" if _num(row[2])
                                                              else None, _val(row[3])) if x))
            v = {"N° fiche": _champ(g, "N° fiche :"), "Date sortie": _champ(g, "Date de sortie"),
                 "Heure sortie": _champ(g, "Heure de sortie"), "Code parc": _champ(g, "Code parc"),
                 "Immatriculation": _champ(g, "Immatriculation"), "Type": _champ(g, "Type engin / benne"),
                 "Chauffeur": _champ(g, "Chauffeur"), "Service": _champ(g, "Service"),
                 "Objet": _champ(g, "Objet"), "Itinéraire": " ; ".join(iti),
                 "Km départ": _champ(g, "Km / compteur départ"), "Km retour": _champ(g, "Km / compteur retour"),
                 "Km prévus": _champ(g, "Km prévus"), "Carburant servi (L)": _champ(g, "Carburant servi (L)"),
                 "Carburant estimé (L)": _champ(g, "Carburant estimé"),
                 "Date retour": _champ(g, "Date de retour"), "Heure retour": _champ(g, "Heure de retour"),
                 "Chantier": _champ(g, "Chantier / imputation"), "État retour": _champ(g, "État du véhicule"),
                 "Observations": _champ(g, "Observations")}
            if not _vide(v["Code parc"], v["Immatriculation"], v["Chauffeur"], v["Date sortie"]):
                out.append(_sortie(v, ws.title))
    return out


def _sortie(v: dict, feuille: str) -> dict:
    def oui(x):  # case vide = visa inconnu (None), pas un refus
        t = str(_val(x) or "").strip().lower()
        return None if not t else t in ("oui", "o", "x", "ok", "1", "true", "v", "✓")
    kd, kr = _num(v.get("Km départ")), _num(v.get("Km retour"))
    return {"numero": str(_val(v.get("N° fiche")) or "").replace(".0", ""), "date_sortie": _date(v.get("Date sortie")),
            "heure_sortie": _heure(v.get("Heure sortie")), "code_parc": str(_val(v.get("Code parc")) or "").upper(),
            "immatriculation": str(_val(v.get("Immatriculation")) or ""), "type": str(_val(v.get("Type")) or ""),
            "chauffeur": str(_val(v.get("Chauffeur")) or ""), "service": str(_val(v.get("Service")) or ""),
            "objet": str(_val(v.get("Objet")) or ""), "itineraire": str(_val(v.get("Itinéraire")) or ""),
            "km_depart": kd, "km_retour": kr, "km_prevus": _num(v.get("Km prévus")),
            "carburant_l": _num(v.get("Carburant servi (L)")), "carburant_estime": _num(v.get("Carburant estimé (L)")),
            "date_retour": _date(v.get("Date retour")), "heure_retour": _heure(v.get("Heure retour")),
            "securite": str(_val(v.get("Responsable sécurité")) or ""), "chantier": str(_val(v.get("Chantier")) or ""),
            "visa_parc": oui(v.get("Visa parc auto")), "visa_log": oui(v.get("Visa logistique")),
            "visa_supply": oui(v.get("Visa supply chain")), "etat_retour": str(_val(v.get("État retour")) or ""),
            "observations": str(_val(v.get("Observations")) or ""), "feuille": feuille}
