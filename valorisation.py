"""Valeur du stock : sur prix réels (avec sa couverture) et valeur complète estimée (tous les articles stockés).

1. Valeur sur prix réels = Σ stock × prix moyen d'achat PWC (même article, même unité ; pondéré par les quantités).
   Couverture affichée : part des articles en stock qui ont un prix d'achat connu.
2. Valeur complète estimée = valeur réelle + estimation des articles sans prix, dans l'ordre de fiabilité :
   a. prix saisi à la main (magasinier, Logistique, administrateur) ;
   b. tarification IA déjà faite pour un BC estimatif (moins de 90 jours) ;
   c. estimation IA de valorisation (analogie avec les achats PWC + prix du marché ivoirien), gardée 90 jours.
   Dès qu'un article est réellement acheté, son prix réel reprend la main.
Les engins et véhicules (pelle hydraulique, compacteur, camion, tractopelle…) ne font jamais partie de la valeur du
stock : ils relèvent de la flotte. Les pièces détachées (« PNEU CAMION », « FILTRE COMPACTEUR ») restent du stock :
seul un article dont la désignation COMMENCE par un engin est écarté. Le petit matériel de chantier (étais, dokas,
brouettes, échafaudages…) est compté à part et peut être exclu.
"""
from __future__ import annotations

import re
from datetime import date, timedelta

import pandas as pd
import streamlit as st

import prix
from logic import as_text, fmt_date, fmt_montant, maintenant, nouvel_id, to_date, to_num

TABLE = "PRIX_VALORISATION"
VALIDITE_IA = 90  # jours
ROLES_IA = {"Admin", "Logistique"}
ROLES_SAISIE = {"Admin", "Logistique", "Magasinier"}
_MATERIEL = re.compile(r"\b(CHATEAU|CHARIOT|BROU[EH]?T+E|VIBREUR|ETAIS?|DOKAS?|"
                       r"ECHELLE|POULIES?|MOULES?|PONDEUSE|BETONNIERE|GROUPE ELECTRO|POSTE A SOUDER|CITERNE|"
                       r"COMPRESSEUR|MARTEAU PIQUEUR|DAMEUSE|PLAQUE VIBRANTE|ECHAFAUDAGE|TREUIL|BROUETTE|MOISE|"
                       r"MONTANT VERTICAL|PLANCHE ACIER|REGLES? METALLIQUES?)\b")
# engins et véhicules : hors stock (flotte), reconnus en DÉBUT de désignation (« PNEU CAMION » reste une pièce).
# « PELLE » seule reste un outil à main.
_ENGIN = re.compile(r"^\W*(TRACTOPELLE|PELLETEUSE|(MINI[- ]?)?PELLE (HYDRAULIQUE|HYD|MECANIQUE|SUR CHENILLES?|SUR PNEUS?)|"
                    r"MINI[- ]?PELLE|CHARGEUSE|NIVELEUSE|BULLDOZER|BULL\b|COMPACTEUR|ROULEAU (COMPRESSEUR|VIBRANT|"
                    r"COMPACTEUR|TANDEM|MONOCYLINDRE)|CAMION|CAMIONNETTE|TRACTEUR|SEMI[- ]?REMORQUE|VEHICULE|"
                    r"PICK[- ]?UP|4X4|GRUE|CHARIOT ELEVATEUR|TELESCOPIQUE|MANITOU|FINISSEUSE|BALAYEUSE|TRICYCLE|"
                    r"MOTO|AUTOBETONNIERE|TOMBEREAU|DUMPER|BACKHOE|EXCAVAT\w*|GRADER|LOADER)\b")
_FAM_MAT = ("MATERIEL", "MATÉRIEL", "OUTILLAGE", "ENGIN", "EQUIPEMENT", "ÉQUIPEMENT")


def _sans_accent(t) -> str:
    import unicodedata
    t = unicodedata.normalize("NFKD", as_text(t).upper())
    return "".join(c for c in t if not unicodedata.combining(c))


def cle(des, ref, unite) -> str:
    return prix.cle_texte(des, ref) + "|" + prix.unite(unite)


def est_engin(des, famille) -> bool:
    f = _sans_accent(famille)
    return f.strip() in ("ENGIN", "ENGINS", "VEHICULE", "VEHICULES", "ENGINS ET VEHICULES") or bool(
        _ENGIN.match(_sans_accent(des)))


def est_materiel(des, famille) -> bool:
    f = _sans_accent(famille)
    return any(m in f for m in ("MATERIEL", "OUTILLAGE", "EQUIPEMENT")) or bool(_MATERIEL.search(_sans_accent(des)))


def _prix_valides(ctx) -> dict[str, dict]:
    """Prix de valorisation retenus par clé : saisi (sans limite de durée) > IA (90 jours)."""
    p = ctx.load(TABLE)
    out = {}
    if len(p):
        p = p.sort_values("Créé le")
        lim = date.today() - timedelta(days=VALIDITE_IA)
        for r in p.to_dict("records"):
            k, src = as_text(r["Clé"]), as_text(r["Source"])
            if src != "Saisi" and (to_date(r["Créé le"]) or date.min) < lim:
                continue
            if src == "Saisi" or out.get(k, {}).get("Source") != "Saisi":
                out[k] = r
    e = ctx.load("ESTIMATIONS")  # BC estimatifs (tarification IA)
    if len(e):
        e = e.loc[e["Créé le"].map(to_date) >= date.today() - timedelta(days=VALIDITE_IA)].sort_values("Créé le")
        for r in e.to_dict("records"):
            k = as_text(r["Clé prix"])
            if k and k not in out and to_num(r["PU estimé HT"]):
                out[k] = {"PU": r["PU estimé HT"], "Bas": r["Prix bas"], "Haut": r["Prix haut"],
                          "Source": "BC estimatif", "Confiance": r["Confiance"], "Détail": r["Détail"],
                          "Créé le": r["Créé le"]}
    return out


def tableau(ctx, magasin: str | None = None) -> pd.DataFrame:
    """Une ligne par article en stock (> 0) : prix réel, prix retenu, source, confiance, valeurs."""
    import stock_pilotage as SP
    e = SP.etat(ctx, magasin)
    if not len(e):
        return pd.DataFrame()
    e = e.loc[e["Stock"] > 0].copy()
    if not len(e):
        return pd.DataFrame()
    # engins et véhicules : jamais dans la valeur du stock (les pièces détachées, elles, restent)
    eng = e.apply(lambda r: est_engin(r["Désignation"], r.get("Famille")), axis=1).astype(bool)
    exclus = e.loc[eng, ["Magasin", "Désignation", "Référence", "Stock", "Unité"]].to_dict("records")
    e = e.loc[~eng]
    if not len(e):
        out = pd.DataFrame()
        out.attrs["engins"] = exclus
        return out
    pv = _prix_valides(ctx)
    rows, cache = [], {}
    for r in e.to_dict("records"):
        des, ref, u = as_text(r["Désignation"]), as_text(r["Référence"]), as_text(r["Unité"])
        kk = (as_text(r["Code Article"]), des, ref, u)
        if kk not in cache:
            s = prix.ref_article(ctx, *kk)
            cache[kk] = float(s["moyenne"]) if s and not s.get("autre_unite") and s["moyenne"] > 0 else 0.0
        reel = cache[kk]
        k = cle(des, ref, u)
        q = float(r["Stock"])
        if reel:
            pu, bas, haut, src, conf, det = reel, reel, reel, "Achat réel", "Élevée", "prix moyen d'achat PWC"
        elif k in pv:
            v = pv[k]
            pu = to_num(v["PU"])
            bas, haut = to_num(v.get("Bas")) or pu * .8, to_num(v.get("Haut")) or pu * 1.2
            src, conf, det = as_text(v["Source"]), as_text(v.get("Confiance")) or "Moyenne", as_text(v.get("Détail"))
            if src == "Saisi":
                bas = haut = pu
        else:
            pu = bas = haut = 0.0
            src, conf, det = "Sans prix", "", ""
        rows.append({"Magasin": r["Magasin"], "Famille": r.get("Famille", ""), "Code Article": kk[0], "Désignation": des,
                     "Référence": ref, "Unité": u, "Stock": q, "Matériel": est_materiel(des, r.get("Famille")),
                     "PU retenu": round(pu, 2), "Source du prix": src, "Confiance": conf,
                     "Valeur réelle": q * reel, "Valeur": q * pu, "Valeur basse": q * bas, "Valeur haute": q * haut,
                     "Détail": det, "Clé": k})
    out = pd.DataFrame(rows)
    out.attrs["engins"] = exclus
    return out


def synthese(t: pd.DataFrame, avec_materiel: bool = True) -> dict:
    if not len(t):
        return {}
    x = t if avec_materiel else t.loc[~t["Matériel"]]
    n = len(x)
    n_reel = int((x["Source du prix"] == "Achat réel").sum())
    sans = x.loc[x["Source du prix"] == "Sans prix"]
    v = x["Valeur"].sum()
    return {"n": n, "n_reel": n_reel, "couv": n_reel / n * 100 if n else 0, "v_reel": x["Valeur réelle"].sum(),
            "v": v, "bas": x["Valeur basse"].sum(), "haut": x["Valeur haute"].sum(), "n_sans": len(sans),
            "v_est": v - x["Valeur réelle"].sum(), "part_est": (v - x["Valeur réelle"].sum()) / v * 100 if v else 0,
            "v_mat": t.loc[t["Matériel"], "Valeur"].sum(), "n_mat": int(t["Matériel"].sum())}


# =========================================================================== estimation IA
def estimer(ctx, t: pd.DataFrame, web: bool = True) -> int:
    """Estime par l'IA le prix des articles sans prix ; résultats gardés 90 jours dans PRIX_VALORISATION."""
    import tarif_ia
    sans = t.loc[t["Source du prix"] == "Sans prix"].drop_duplicates(subset=["Clé"])
    if not len(sans):
        return 0
    lignes = [{"id": r["Clé"], "designation": r["Désignation"], "reference": r["Référence"], "unite": r["Unité"],
               "quantite": float(r["Stock"]), "usage": "valorisation d'un stock de chantier (prix d'achat HT)",
               "achats_similaires_pwc": tarif_ia.similaires(ctx, {"Désignation": r["Désignation"],
                                                                  "Référence": r["Référence"]})}
              for r in sans.to_dict("records")]
    est = tarif_ia.estimer_ia(ctx, lignes, web)
    quand, par = maintenant(), ctx.user["Nom"]
    rows = []
    for r in sans.to_dict("records"):
        e = est.get(r["Clé"])
        p = to_num((e or {}).get("prix_ht_fcfa"))
        if not p:
            continue
        rows.append({"ID": nouvel_id(10), "Clé": r["Clé"], "Code Article": r["Code Article"], "Désignation": r["Désignation"],
                     "Référence": r["Référence"], "Unité": r["Unité"], "PU": p, "Bas": to_num(e.get("prix_bas")) or p,
                     "Haut": to_num(e.get("prix_haut")) or p,
                     "Source": {"web": "Estimé IA · web", "mixte": "Estimé IA · web + analogie"}.get(
                         as_text(e.get("methode")), "Estimé IA · analogie"),
                     "Confiance": tarif_ia.CONF.get(as_text(e.get("confiance")), "Faible"),
                     "Détail": as_text(e.get("justification"))[:400],
                     "Liens": " ".join(e.get("sources_verifiees") or e.get("sources") or [])[:1200],
                     "Créé par": par, "Créé le": quand})
    if rows:
        ctx.get_store().append(TABLE, rows)
        ctx.refresh()
    return len(rows)


def saisir(ctx, changements: list[dict]):
    if not changements:
        return
    quand, par = maintenant(), ctx.user["Nom"]
    ctx.get_store().append(TABLE, [{"ID": nouvel_id(10), "Clé": c["Clé"], "Code Article": c["Code Article"],
                                    "Désignation": c["Désignation"], "Référence": c["Référence"], "Unité": c["Unité"],
                                    "PU": c["PU"], "Bas": c["PU"], "Haut": c["PU"], "Source": "Saisi",
                                    "Confiance": "Saisie manuelle", "Détail": f"prix saisi par {par}",
                                    "Liens": "", "Créé par": par, "Créé le": quand} for c in changements])
    ctx.refresh()


# =========================================================================== écran
def _m(v) -> str:
    return f"{fmt_montant(v)} F"


def section(ctx, magasin: str | None = None, cle_ui: str = "val"):
    """Section « Valeur du stock » : valeur sur prix réels (avec couverture) et valeur complète estimée."""
    t = tableau(ctx, magasin)
    exclus = t.attrs.get("engins", [])
    if not len(t):
        if exclus:
            _engins_exclus(ctx, exclus)
        return
    role = ctx.user.get("Rôle")
    st.markdown("##### Valeur du stock")
    mat = st.toggle("Inclure le petit matériel de chantier", value=True, key=f"{cle_ui}-mat",
                    help="Étais, dokas, échafaudages, brouettes, bétonnières… comptés à part des consommables. Les "
                         "engins et véhicules ne sont jamais comptés dans le stock.")
    s = synthese(t, mat)
    a, b = st.columns(2)
    with a.container(border=True):
        st.metric("Valeur sur prix réels", _m(s["v_reel"]))
        st.caption(f"Calculée sur **{s['n_reel']} des {s['n']} articles en stock ({s['couv']:.0f} %)**. "
                   + (f"{s['n_sans'] + (s['n'] - s['n_reel'] - s['n_sans'])} article(s) "
                      f"({100 - s['couv']:.0f} %) n'ont pas de prix d'achat connu." if s["n_reel"] < s["n"] else
                      "Tous les articles ont un prix d'achat connu.")
                   + " Seuls des prix réellement payés : valeur à présenter en comptabilité.")
    with b.container(border=True):
        st.metric("Valeur complète estimée", _m(s["v"]))
        st.caption(f"Dont **{_m(s['v_est'])} estimés ({s['part_est']:.0f} %)** · fourchette {_m(s['bas'])} – "
                   f"{_m(s['haut'])}."
                   + (f" **{s['n_sans']} article(s) encore sans aucun prix** (comptés à 0)." if s["n_sans"] else ""))
    if mat and s["n_mat"]:
        st.caption(f"Dont petit matériel de chantier : {_m(s['v_mat'])} ({s['n_mat']} article(s)).")
    if exclus:
        _engins_exclus(ctx, exclus)
    if s["n_sans"] and role in ROLES_IA:
        c1, c2 = st.columns([1, 2])
        web = c2.toggle("Avec recherche des prix sur internet", value=True, key=f"{cle_ui}-web")
        if c1.button(f"🤖 Estimer les {s['n_sans']} prix manquants", type="primary", key=f"{cle_ui}-ia"):
            import ia
            if not ia.disponible():
                st.error("Assistant IA non configuré.")
            else:
                with st.spinner(f"L'IA estime {s['n_sans']} article(s) (lots de 8, en parallèle)…"):
                    n = estimer(ctx, t, web)
                st.success(f"{n} prix estimé(s), gardés {VALIDITE_IA} jours. Les articles restants peuvent être "
                           "saisis dans le tableau.")
                st.rerun()
    elif s["n_sans"]:
        st.caption("L'estimation IA des prix manquants est lancée par la Logistique ou l'administrateur ; vous pouvez "
                   "saisir un prix dans le tableau.")

    with st.expander("Détail de la valorisation par article", expanded=False):
        vue = st.segmented_control("Afficher", ["Tous", "Sans prix réel", "Sans aucun prix", "Confiance faible"],
                                   default="Tous", key=f"{cle_ui}-vue")
        x = t if mat else t.loc[~t["Matériel"]]
        if vue == "Sans prix réel":
            x = x.loc[x["Source du prix"] != "Achat réel"]
        elif vue == "Sans aucun prix":
            x = x.loc[x["Source du prix"] == "Sans prix"]
        elif vue == "Confiance faible":
            x = x.loc[x["Confiance"].isin(["Faible", ""])]
        q = st.text_input("Rechercher", key=f"{cle_ui}-q", placeholder="article, référence, famille…")
        if q.strip():
            x = x.loc[(x["Désignation"] + " " + x["Référence"] + " " + x["Famille"].map(as_text)).str.contains(
                q.strip(), case=False, regex=False)]
        noms = ctx.refs()["chantiers"]
        g = x.assign(Magasin=x["Magasin"].map(lambda c: noms.get(c, c)), **{"Prix saisi": None})
        g = g.sort_values(["Source du prix", "Valeur"], ascending=[True, False]).reset_index(drop=True)
        modif = role in ROLES_SAISIE
        ed = st.data_editor(
            g[["Magasin", "Famille", "Désignation", "Référence", "Unité", "Stock", "PU retenu", "Prix saisi",
               "Source du prix", "Confiance", "Valeur", "Détail", "Clé", "Code Article"]],
            hide_index=True, width="stretch", key=f"{cle_ui}-ed-{len(g)}-{vue}-{q}",
            disabled=[c for c in g.columns if c != "Prix saisi"] if modif else True,
            column_config={"Clé": None, "Code Article": None,
                           "PU retenu": st.column_config.NumberColumn("P.U. retenu (F)", format="localized"),
                           "Prix saisi": st.column_config.NumberColumn("Saisir un prix (F)", min_value=0.0,
                                                                       format="localized",
                                                                       help="Prix unitaire HT : remplace l'estimation "
                                                                            "(pas un prix d'achat réel)."),
                           "Valeur": st.column_config.NumberColumn("Valeur (F)", format="localized"),
                           "Stock": st.column_config.NumberColumn(format="%g"),
                           "Détail": st.column_config.TextColumn(width="large")})
        ch = [r for r in ed.to_dict("records") if to_num(r.get("Prix saisi")) > 0]
        if modif and ch:
            reels = [r["Désignation"] for r in ch if r["Source du prix"] == "Achat réel"]
            if reels:
                st.warning("Ces articles ont un prix d'achat réel, qui reste utilisé : " + ", ".join(reels[:5]))
            if st.button(f"Enregistrer {len(ch)} prix saisi(s)", key=f"{cle_ui}-save"):
                saisir(ctx, [{**r, "PU": to_num(r["Prix saisi"])} for r in ch if r["Source du prix"] != "Achat réel"])
                st.rerun()
        st.download_button("Exporter la valorisation (Excel)", _excel(t, s), key=f"{cle_ui}-xls",
                           file_name=f"valorisation_stock_{date.today():%Y%m%d}.xlsx")


def _engins_exclus(ctx, exclus: list[dict]):
    noms = ctx.refs()["chantiers"]
    with st.expander(f"🚜 {len(exclus)} engin(s) ou véhicule(s) enregistré(s) en stock : exclus de la valeur"):
        st.caption("Les engins et véhicules relèvent de la flotte, pas du stock magasin. Si ce sont des erreurs de "
                   "saisie, sortez-les du stock (mouvement d'ajustement) ; s'il s'agit de pièces détachées mal "
                   "reconnues, signalez-le pour corriger la liste des mots-clés.")
        st.dataframe(pd.DataFrame(exclus).assign(Magasin=lambda x: x["Magasin"].map(lambda c: noms.get(c, c))),
                     hide_index=True, width="stretch", filtres=False)


def _excel(t: pd.DataFrame, s: dict) -> bytes:
    import io
    b = io.BytesIO()
    with pd.ExcelWriter(b, engine="openpyxl") as w:
        pd.DataFrame([("Valeur sur prix réels (F)", round(s["v_reel"])),
                      ("Articles avec prix réel", f"{s['n_reel']} / {s['n']} ({s['couv']:.0f} %)"),
                      ("Valeur complète estimée (F)", round(s["v"])),
                      ("Dont estimé (F)", round(s["v_est"])), ("Fourchette basse (F)", round(s["bas"])),
                      ("Fourchette haute (F)", round(s["haut"])), ("Articles sans aucun prix", s["n_sans"])],
                     columns=["Indicateur", "Valeur"]).to_excel(w, index=False, sheet_name="SYNTHESE")
        t.drop(columns=["Clé"]).to_excel(w, index=False, sheet_name="DETAIL")
    return b.getvalue()
