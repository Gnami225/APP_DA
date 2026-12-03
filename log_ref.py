"""Référentiel du module Logistique : catégories d'équipements et consommations théoriques constructeur.

Méthode (engins suivis à l'heure) :
    L/h = puissance constructeur (kW) × facteur de charge moyen × consommation spécifique (220 g/kWh) / 835 g/L
Le facteur de charge « moyen » suit les guides constructeurs (Caterpillar : 50 à 65 % pour un bulldozer en
travail moyen). La consommation spécifique retenue (220 g/kWh) est proche des valeurs publiées (Shantui SD22 :
205 g/kWh au minimum). Camions et véhicules (suivis au km) : L/100 km publiés par le constructeur, sinon valeur
type de la catégorie. Toutes les valeurs restent modifiables par l'administrateur et seront ajustées sur la
consommation réelle (sorties de carburant du magasin, plein à plein).
"""
from __future__ import annotations

import re

SFC_G_KWH = 220.0      # consommation spécifique moyenne d'un diesel de chantier (g/kWh)
DENSITE_G_L = 835.0    # masse volumique du gasoil (g/L)
K_LH = SFC_G_KWH / DENSITE_G_L  # litres par kWh produit

FAMILLES = ["Engin", "Camion", "Véhicule léger", "Équipement", "Remorque / citerne"]
UNITES_COMPTEUR = ["h", "km", "—"]
UNITES_TARIF = ["Heure", "Jour", "Km", "Forfait"]
STATUTS_JOUR = ["En activité", "À disposition", "En panne", "Au garage", "Non affecté"]

SOURCE_METHODE = ("Puissance constructeur × facteur de charge moyen × 220 g/kWh ÷ 835 g/L "
                  "(méthode des guides constructeurs, ex. Caterpillar Performance Handbook)")

# Catégorie : famille, unité compteur, facteur de charge, puissance type (kW) ou L/100 km, unité tarif, source
_C = [
    ("BULLDOZER", "Engin", "h", 0.55, 162, "Heure"),
    ("CHARGEUSE", "Engin", "h", 0.45, 162, "Heure"),
    ("MINI-CHARGEUSE", "Engin", "h", 0.45, 55, "Heure"),
    ("PELLE", "Engin", "h", 0.55, 150, "Heure"),
    ("GRADER", "Engin", "h", 0.45, 125, "Heure"),
    ("COMPACTEUR", "Engin", "h", 0.45, 100, "Heure"),
    ("COMPACTEUR MANUEL", "Engin", "h", 0.50, 8, "Jour"),
    ("FINISHER", "Engin", "h", 0.45, 130, "Heure"),
    ("RECYCLEUSE", "Engin", "h", 0.50, 300, "Heure"),
    ("TRACTOPELLE", "Engin", "h", 0.35, 70, "Heure"),
    ("CHARIOT TÉLESCOPIQUE", "Engin", "h", 0.35, 75, "Heure"),
    ("GRUE", "Engin", "h", 0.30, 200, "Heure"),
    ("POMPE À BÉTON", "Équipement", "h", 0.45, 90, "Heure"),
    ("BÉTONNIÈRE", "Équipement", "h", 0.50, 20, "Jour"),
    ("GROUPE ÉLECTROGÈNE", "Équipement", "h", 0.60, 80, "Jour"),
    ("COMPRESSEUR", "Équipement", "h", 0.60, 60, "Jour"),
    ("TOUR D'ÉCLAIRAGE", "Équipement", "h", 0.60, 8, "Jour"),
    ("CITERNE / REMORQUE", "Remorque / citerne", "—", 0, 0, "Jour"),
]
# camions et véhicules : L/100 km
_K = [
    ("BENNE 10 ROUES", "Camion", 35.0, "Sinotruk HOWO 6x4 ZZ3257N3847A : 35 L/100 km (fiche constructeur)"),
    ("BENNE 12 ROUES", "Camion", 42.6, "Sinotruk HOWO 8x4 ZZ3317 : 42,4 à 42,8 L/100 km déclarés"),
    ("BENNE 16 ROUES", "Camion", 45.0, ""),
    ("CAMION TOUPIE", "Camion", 40.0, ""),
    ("CAMION GRUE", "Camion", 30.0, ""),
    ("CAMION RAVITAILLEUR", "Camion", 25.0, ""),
    ("CITERNE À EAU", "Camion", 35.0, "Base HOWO 6x4 : 35 L/100 km (fiche constructeur)"),
    ("VÉHICULE USAGE SPÉCIAL", "Camion", 30.0, ""),
    ("PORTE-CHARS", "Camion", 50.0, ""),
    ("TRACTEUR ROUTIER", "Camion", 40.0, ""),
    ("PLATEAU", "Camion", 35.0, ""),
    ("CAMIONNETTE", "Véhicule léger", 12.0, ""),
    ("PICK-UP", "Véhicule léger", 11.0, ""),
    ("FOURGONNETTE", "Véhicule léger", 9.0, ""),
    ("VÉHICULE LÉGER", "Véhicule léger", 10.0, ""),
]

TYPE_CATEGORIE = "Valeur type de la catégorie (à confirmer)"


def conso_heure(kw: float, charge: float) -> float:
    return round(float(kw) * float(charge) * K_LH, 1)


def categories_defaut() -> list[dict]:
    out = []
    for nom, fam, unite, charge, kw, tarif in _C:
        out.append({"Catégorie": nom, "Famille": fam, "Unité compteur": unite, "Facteur de charge": charge,
                    "Puissance type (kW)": kw, "Conso théorique": conso_heure(kw, charge) if kw else 0,
                    "Unité conso": "L/h" if unite == "h" else "—", "Source conso": (
                        f"{TYPE_CATEGORIE} : {kw} kW × {int(charge * 100)} % — {SOURCE_METHODE}" if kw else
                        "Sans moteur"), "Unité tarif": tarif, "Tarif de base (F)": tarif_ref(nom, tarif) or "", "Coût fixe / jour (F)": "",
                    "Actif": "TRUE"})
    for nom, fam, l100, src in _K:
        out.append({"Catégorie": nom, "Famille": fam, "Unité compteur": "km", "Facteur de charge": "",
                    "Puissance type (kW)": "", "Conso théorique": l100, "Unité conso": "L/100 km",
                    "Source conso": src or TYPE_CATEGORIE, "Unité tarif": "Jour", "Tarif de base (F)": tarif_ref(nom, "Jour") or "",
                    "Coût fixe / jour (F)": "", "Actif": "TRUE"})
    return out


# Puissances constructeur relevées (motif recherché dans la marque / le modèle) : kW, source
MODELES = [
    (r"\bD6H\b", 123, "Caterpillar D6H Series II : 123 kW nets (tractordata.com)"),
    (r"\bD8[NL]\b", 228, "Référence Caterpillar D8R : 228 kW au volant (fiche Caterpillar) — à confirmer pour ce modèle"),
    (r"\bSD22\b", 162, "Shantui SD22 : 162 kW (brochure Shantui)"),
    (r"\bSD16\b", 120, "Shantui SD16 : 120 kW (fiche Shantui)"),
    (r"\bD85E\b", 168, "Komatsu D85E-21 : 168 kW bruts (constructionequipmentguide.com)"),
    (r"ZL ?50 ?GN", 162, "XCMG ZL50GN : 162 kW (catalogue XCMG)"),
    (r"\bWA ?500\b", 263, "Komatsu WA500 : 263 kW nets (comparatif Komatsu)"),
    (r"\bWA-? ?420\b", 164, "Komatsu WA420-3 : 220 ch bruts, soit 164 kW (ritchiespecs.com)"),
    (r"\bGR ?215\b", 160, "XCMG GR215 : 160 kW (lectura-specs.com)"),
    (r"\bGR ?165\b", 125, "XCMG GR165 : 125 kW (lectura-specs.com)"),
    (r"\bEC ?360", 184, "Volvo EC360BLC : 184 kW (lectura-specs.com)"),
    (r"340 ?LC", 181, "Doosan DX340LCA : 181 kW nets (brochure Doosan)"),
    (r"\bXE ?335", 190.5, "XCMG XE335C : 190,5 kW (fiche XCMG)"),
    (r"\b326\b", 157.8, "Caterpillar 326 : 157,8 kW nets (cat.com)"),
    (r"\b320\s*S?\b", 117, "Caterpillar 320 : 117 kW nets (cat.com)"),
    (r"\bXS ?225", 140, "XCMG XS225 : 140 kW (lectura-specs.com)"),
    (r"\bXS ?223", 138, "XCMG XS223J : 136 à 140 kW (fiche XCMG)"),
    (r"\bXS ?203", 128, "XCMG XS203J : 128 kW (catalogue XCMG)"),
    (r"\bXD ?103\b", 74.9, "XCMG XD103 : 74,9 kW (fiche XCMG)"),
    (r"RP ?803", 142, "XCMG RP803 : 142 kW (lectura-specs.com)"),
    (r"RP ?603", 129, "XCMG RP603 : 129 kW (lectura-specs.com)"),
    (r"\b825", 264, "Référence Caterpillar 825H : 264 kW au volant (fiche Caterpillar) — à confirmer pour ce modèle"),
    (r"\b16G\b", 216, "Référence Caterpillar 16 : 216 kW nets (cat.com) — à confirmer pour le 16G"),
    (r"B877F", 70, "SDLG B877F : 70 kW (fiche SDLG)"),
    (r"XLZ ?2103", 353, "XCMG XLZ2103S : 353 kW (fiche XCMG)"),
]


def modele_connu(texte: str):
    t = str(texte or "").upper()
    for motif, kw, src in MODELES:
        if re.search(motif, t):
            return kw, src
    return None


# Tarifs internes de base : prix de location relevés sur le marché ivoirien (Abidjan, 2026), machine seule,
# carburant non inclus. Valeur retenue = milieu de la fourchette observée. Engins facturés à l'heure de marche :
# prix journée (8 h) ÷ 8, arrondi à 500 F.
SOURCE_TARIF = "Prix de location marché Abidjan 2026 (carburant non inclus)"
TARIFS_REF = {
    # catégorie: (prix marché F/jour, fourchette et sources)
    "BULLDOZER": (300000, "250 000–350 000 F/j : D6R 250 000, D7G 265 000–280 000, D6N 350 000 HT (ngptpci.com, batirici, abidjansolution)"),
    "CHARGEUSE": (200000, "150 000–270 000 F/j : 950C 150 000, 966 170 000, 950G 200 000, chargeuse sur pneus 270 000 HT"),
    "MINI-CHARGEUSE": (90000, "70 000–120 000 F/j (mini-engins, blog Jumli CI)"),
    "PELLE": (280000, "240 000–340 000 F/j : 320 250 000, 325 250 000, EC210/EC300 240 000 HT, DX340 340 000 (toutaloue, forjeron, machini, ngptpci)"),
    "GRADER": (250000, "150 000–350 000 F/j : 120B 150 000, 140H 200 000–220 000, Liugong 4286D 350 000 HT"),
    "COMPACTEUR": (180000, "150 000–200 000 F/j : Bomag BM213 180 000 carburant non inclus (ivoirebulldozers.ci), 160 000–200 000 (toutaloue)"),
    "COMPACTEUR MANUEL": (40000, "30 000–90 000 F/j : plaque vibrante 42 200 (forjeron), plaque/pilonneuse 30 000, sauteuse 90 000"),
    "FINISHER": (650000, "Finisseur Bomag 650 000 F/j (machini.ci) ; 1 200 000 F/j au Bénin"),
    "RECYCLEUSE": (1000000, "Estimation : aucun loueur ivoirien publié (fraiseuse 2 000 000 F/j au Bénin) — à confirmer"),
    "TRACTOPELLE": (160000, "150 000–170 000 F/j (toutaloue, abidjansolution, ngptpci 170 000 HT)"),
    "CHARIOT TÉLESCOPIQUE": (165000, "Manitou 165 000 F/j (batirici)"),
    "GRUE": (320000, "Grue mobile 30 t Terex RC30 315 800 F/j (forjeron.ci)"),
    "POMPE À BÉTON": (250000, "Estimation (aucun prix publié en CI) — à confirmer"),
    "BÉTONNIÈRE": (65000, "65 000 F/j (abidjansolution)"),
    "GROUPE ÉLECTROGÈNE": (130000, "100 kVA 130 000 F/j (loozap) ; petits groupes 15 000–25 000 F/j"),
    "COMPRESSEUR": (75000, "Estimation (aucun prix publié en CI) — à confirmer"),
    "TOUR D'ÉCLAIRAGE": (30000, "Estimation — à confirmer"),
    "CITERNE / REMORQUE": (30000, "Estimation (remorque sans moteur) — à confirmer"),
    "BENNE 10 ROUES": (120000, "100 000–150 000 F/j : 100 000 et 150 000 (toutaloue), 120 000 Abidjan / 140 000 intérieur (abidjansolution), 75 000–110 000 (monbolide)"),
    "BENNE 12 ROUES": (140000, "110 000–150 000 F/j (toutaloue)"),
    "BENNE 16 ROUES": (180000, "Benne 20–40 t : 120 000–200 000 F/j (monbolide 2026)"),
    "CAMION TOUPIE": (200000, "Estimation (aucun prix publié en CI) — à confirmer"),
    "CAMION GRUE": (200000, "Estimation (aucun prix publié en CI) — à confirmer"),
    "CAMION RAVITAILLEUR": (160000, "Camion citerne 160 000 F/j (toutaloue)"),
    "CITERNE À EAU": (160000, "Citerne d'eau 160 000 F/j (toutaloue)"),
    "VÉHICULE USAGE SPÉCIAL": (150000, "Estimation — à confirmer"),
    "PORTE-CHARS": (250000, "Estimation (poids lourd jusqu'à 250 000 F/j, monbolide) — à confirmer"),
    "TRACTEUR ROUTIER": (200000, "Poids lourd 120 000–250 000 F/j (monbolide 2026)"),
    "PLATEAU": (150000, "Estimation camion plateau — à confirmer"),
    "CAMIONNETTE": (45000, "Utilitaire 3,5 t 35 000–55 000 F/j (monbolide 2026)"),
    "PICK-UP": (45000, "Pick-up 45 000 F/j HT (ngptpci.com)"),
    "FOURGONNETTE": (40000, "Fourgon 35 000–45 000 F/j (batirici, monbolide)"),
    "VÉHICULE LÉGER": (35000, "Voiture 35 000 F/j HT (ngptpci.com)"),
}


def _sans_accent(s: str) -> str:
    import unicodedata
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().upper()
    return " ".join(s.replace("-", " ").replace("/", " ").split()).rstrip("S")


def _ref_proche(categorie: str):
    """Référence de prix de la catégorie, tolérante aux accents, pluriels et petites variantes d'écriture."""
    nom = str(categorie or "").strip().upper()
    if nom in TARIFS_REF:
        return TARIFS_REF[nom]
    alias = {"NIVELEUSE": "GRADER", "PELLETEUSE": "PELLE", "PELLE HYDRAULIQUE": "PELLE", "DOZER": "BULLDOZER",
             "BULL": "BULLDOZER", "ROULEAU": "COMPACTEUR", "ROULEAU COMPACTEUR": "COMPACTEUR",
             "CAMION BENNE": "BENNE 10 ROUES", "BENNE": "BENNE 10 ROUES", "CHARGEUR": "CHARGEUSE",
             "FINISSEUR": "FINISHER", "MANITOU": "CHARIOT TÉLESCOPIQUE", "VOITURE": "VÉHICULE LÉGER",
             "4X4": "VÉHICULE LÉGER", "GROUPE ELECTROGENE": "GROUPE ÉLECTROGÈNE", "TOUPIE": "CAMION TOUPIE",
             "MALAXEUR": "CAMION TOUPIE", "CAMION CITERNE": "CAMION RAVITAILLEUR", "PORTE CHAR": "PORTE-CHARS",
             "SEMI REMORQUE": "TRACTEUR ROUTIER", "TRACTEUR": "TRACTEUR ROUTIER", "FOURGON": "FOURGONNETTE"}
    a = _sans_accent(nom)
    for k, cible in alias.items():
        if a == _sans_accent(k):
            return TARIFS_REF[cible]
    import difflib
    index = {_sans_accent(k): v for k, v in TARIFS_REF.items()}
    m = difflib.get_close_matches(_sans_accent(nom), list(index), n=1, cutoff=0.8)
    return index[m[0]] if m else None


def tarif_ref(categorie: str, unite_tarif: str):
    """Tarif interne de référence pour l'unité de facturation de la catégorie, ou None."""
    r = _ref_proche(categorie)
    if not r:
        return None
    jour = r[0]
    return {"Heure": round(jour / 8 / 500) * 500, "Jour": jour}.get(unite_tarif or "Jour")
