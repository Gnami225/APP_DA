"""Règles des pièces administratives de la flotte (reprises de VigieFlotte) : types de pièces, état, échéances.
Aucune dépendance à Streamlit ni à la base : testable seul."""
from __future__ import annotations

from datetime import date

from dateutil.relativedelta import relativedelta

POSSESSION, DATE, ANNUEL_JAN = "possession", "date", "annuel_janvier"

# genre : « camion » (véhicule immatriculé, roule sur route) ou « engin » (chantier)
TYPES = {
    "carte_grise": {"label": "Carte grise", "kind": POSSESSION, "genres": ["camion"]},
    "carte_transport": {"label": "Carte de transport", "kind": DATE, "genres": ["camion"], "periode_mois": 24,
                        "alerte_mois": 2},
    "carte_stationnement": {"label": "Carte de stationnement", "kind": ANNUEL_JAN, "genres": ["camion"],
                            "alerte_mois": 2},
    "patente": {"label": "Patente", "kind": ANNUEL_JAN, "genres": ["camion"], "alerte_mois": 2},
    "visite_technique": {"label": "Visite technique", "kind": DATE, "genres": ["camion"], "periode_mois": 12,
                         "alerte_mois": 2},
    "assurance": {"label": "Assurance", "kind": DATE, "genres": ["camion", "engin"], "periode_mois": 12,
                  "alerte_mois": 2},
    "douanes": {"label": "Papiers de douane", "kind": POSSESSION, "genres": ["engin"]},
}
PORTE_CHARS = {"label": "Autorisation porte-chars", "periode_mois": 6, "alerte_mois": 1}
# pièces bloquantes pour rouler : un camion en activité sans elles est signalé à la saisie du soir
BLOQUANTES = ("assurance", "visite_technique")

A_JOUR, A_RENOUVELER, EXPIRE = "a_jour", "a_renouveler", "expire"
DETENU, NON_DETENU, A_RENSEIGNER = "detenu", "non_detenu", "a_renseigner"
LIBELLE = {A_JOUR: "🟢 À jour", A_RENOUVELER: "🟠 À renouveler", EXPIRE: "🔴 Expirée",
           DETENU: "🟢 Détenue", NON_DETENU: "⚫ Non détenue", A_RENSEIGNER: "⚪ À renseigner"}
ORDRE = [EXPIRE, A_RENOUVELER, NON_DETENU, A_RENSEIGNER, A_JOUR, DETENU]
CONFORMES = {A_JOUR, DETENU}


def types_du_genre(genre: str) -> list[str]:
    return [t for t, c in TYPES.items() if genre in c["genres"]]


def _echeance_janvier(jour: date) -> date:
    """Prochaine échéance annuelle fixée au 31 janvier."""
    y = jour.year if jour <= date(jour.year, 1, 31) else jour.year + 1
    return date(y, 1, 31)


def nature(type_piece: str, genre: str = "camion") -> str:
    """Nature de la pièce pour ce genre de véhicule. L'assurance des engins de chantier est suivie en possession
    (détenue oui / non) : les fichiers n'en donnent pas l'échéance."""
    if type_piece == "assurance" and genre == "engin":
        return POSSESSION
    cfg = TYPES.get(type_piece)
    return DATE if cfg is None else cfg["kind"]


def etat(type_piece: str, detenue, echeance: date | None, jour: date | None = None, genre: str = "camion"):
    """(code d'état, échéance effective, jours restants). detenue : True / False / None (à renseigner)."""
    jour = jour or date.today()
    cfg = TYPES.get(type_piece)
    kind = nature(type_piece, genre)
    alerte = PORTE_CHARS["alerte_mois"] if cfg is None else cfg.get("alerte_mois", 2)
    if kind == POSSESSION and echeance is not None and type_piece == "assurance":
        kind = DATE  # une échéance saisie pour un engin est suivie comme une date
    if kind == POSSESSION:
        return (DETENU if detenue is True else NON_DETENU if detenue is False else A_RENSEIGNER), None, None
    ech = echeance
    if ech is None and kind == ANNUEL_JAN and detenue is not False:
        ech = _echeance_janvier(jour)
    if ech is None:
        return (NON_DETENU if detenue is False else A_RENSEIGNER), None, None
    j = (ech - jour).days
    if j < 0:
        return EXPIRE, ech, j
    if jour >= ech - relativedelta(months=alerte):
        return A_RENOUVELER, ech, j
    return A_JOUR, ech, j


def prochaine_echeance(type_piece: str, base: date) -> date:
    """Échéance proposée au renouvellement."""
    cfg = TYPES.get(type_piece)
    if cfg and cfg["kind"] == ANNUEL_JAN:
        return _echeance_janvier(base + relativedelta(days=1))
    return base + relativedelta(months=(cfg or PORTE_CHARS).get("periode_mois", 12))
