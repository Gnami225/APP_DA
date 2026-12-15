"""Logistique › Flotte : toute la flotte en un coup d'œil — caractéristiques de chaque engin (marque, modèle, n° de
série, immatriculation, chantier, compteur, consommation…), effectifs par catégorie, famille, marque et chantier,
état du jour et des pièces administratives ; exports PDF (paysage) et Excel."""
from __future__ import annotations

import io
from datetime import date, datetime, timedelta

import pandas as pd
import streamlit as st

from logic import as_text, fmt_date, fmt_dh

# marques reconnues dans « Marque / Modèle » ou la désignation (orthographes du terrain → nom usuel)
MARQUES = {"SINOTRUCK": "SINOTRUCK", "SINOTRUK": "SINOTRUCK", "XCMG": "XCMG", "CATEPILAR": "CATERPILLAR",
           "CATERPILLAR": "CATERPILLAR", "CAT": "CATERPILLAR", "KOMATSU": "KOMATSU", "FORD": "FORD",
           "FIAT ALLIS": "FIAT ALLIS", "FIAT": "FIAT", "SHANTUI": "SHANTUI", "JMC": "JMC", "BALMA": "BALMA",
           "VOLVO": "VOLVO", "DOOSAN": "DOOSAN", "MAZDA": "MAZDA", "CAMELWAY": "CAMELWAY", "CAMELMAY": "CAMELWAY",
           "ALTRAD": "ALTRAD", "SITAR": "SITAR", "ENAR": "ENAR", "BOVE": "BOVE", "HAMM": "HAMM", "ENGEEN": "ENGEEN",
           "VOEGEL": "VÖGELE", "VOEGELE": "VÖGELE", "VOGELE": "VÖGELE", "MANISCOPIC": "MANITOU", "MANITOU": "MANITOU",
           "JONH DEERE": "JOHN DEERE", "JOHN DEERE": "JOHN DEERE", "FG WILSON": "FG WILSON", "ASKA": "ASKA",
           "SANY": "SANY", "HITACHI": "HITACHI", "CIMC": "CIMC", "SDLG": "SDLG", "IVECO": "IVECO",
           "MERCEDES": "MERCEDES", "MERCEDEZ": "MERCEDES", "HYUNDAI": "HYUNDAI", "NISSAN": "NISSAN",
           "RENAULT": "RENAULT", "TOYOTA": "TOYOTA", "GEELY": "GEELY", "GMC": "GMC", "LAND ROVER": "LAND ROVER",
           "FUDENG": "FUDENG", "PPM": "PPM", "LOW BED": "LOW BED", "WACKER": "WACKER", "BOMAG": "BOMAG",
           "LIEBHERR": "LIEBHERR", "JCB": "JCB", "HOWO": "HOWO", "SHACMAN": "SHACMAN", "DONGFENG": "DONGFENG",
           "ISUZU": "ISUZU", "MITSUBISHI": "MITSUBISHI", "PERKINS": "PERKINS", "ATLAS COPCO": "ATLAS COPCO"}
ETATS_JOUR = {"En activité": "✅ En activité", "À disposition": "🟡 À disposition", "En panne": "🔧 En panne",
              "Au garage": "🏭 Au garage", "Non affecté": "⚪ Non affecté"}


def marque(r: dict) -> str:
    """Marque d'un engin, lue dans « Marque / Modèle » puis dans la désignation."""
    for champ in ("Marque / Modèle", "Désignation engin"):
        t = " " + " ".join(as_text(r.get(champ)).upper().replace("(", " ").replace(")", " ").split()) + " "
        for k in sorted(MARQUES, key=len, reverse=True):  # « FIAT ALLIS » avant « FIAT »
            if f" {k} " in t:
                return MARQUES[k]
    return "Non renseignée"


FICHIER_CHASSIS = __import__("pathlib").Path(__file__).resolve().parent / "vigieflotte" / "chassis_camions.csv"


def _nid(v) -> str:
    return "".join(c for c in as_text(v).upper() if c.isalnum())


def chassis_ref() -> dict[str, str]:
    """N° de châssis des véhicules immatriculés (liste fournie par la Logistique), par immatriculation."""
    try:
        t = pd.read_csv(FICHIER_CHASSIS, dtype=str).fillna("")
    except Exception:  # noqa: BLE001
        return {}
    return {_nid(i): as_text(c).strip() for i, c in zip(t["Immatriculation"], t["N° châssis"]) if _nid(i) and _nid(c)}


def completer_chassis(ctx) -> int:
    """Écrit dans le parc les n° de châssis manquants des véhicules immatriculés (rattachement par immatriculation).
    Ne remplace jamais un n° déjà saisi. Renvoie le nombre de véhicules complétés."""
    ref = chassis_ref()
    p = ctx.load("PARC")
    if not ref or not len(p) or "N° série" not in p:
        return 0
    maj = {}
    for code, immat, serie in zip(p["Code_Parc"], p["Immatriculation"], p["N° série"]):
        c = ref.get(_nid(immat))
        if c and not as_text(serie).strip():
            maj[as_text(code)] = {"N° série": c}
    if maj:
        ctx.get_store().update_many("PARC", "Code_Parc", maj)
        ctx.refresh(False)
    return len(maj)


def donnees(ctx) -> pd.DataFrame:
    """Une ligne par équipement du parc, avec ses caractéristiques, son dernier état saisi et ses pièces."""
    import logistique as LG
    p = LG.parc(ctx)
    if not len(p):
        return pd.DataFrame()
    p = p.loc[p["Catégorie"].map(as_text) != ""]
    noms = ctx.refs()["chantiers"]
    j = LG.journal(ctx)
    demain = date.today() + timedelta(days=1)
    der_cpt, veille = LG._dernier_compteur(j, demain), LG._veille(j, demain)
    chassis = chassis_ref()  # affichage complet même avant l'écriture dans le parc
    try:
        import pieces
        pe = pieces.par_engin(ctx)
    except Exception:  # noqa: BLE001
        pe = {}
    out = []
    for r in p.to_dict("records"):
        c = r["Code_Parc"]
        v = veille.get(c, {})
        cpt = der_cpt.get(c)
        out.append({
            "Code": c, "Ancien code": as_text(r.get("Ancien code")), "Catégorie": as_text(r.get("Catégorie")), "Famille": as_text(r.get("Famille eff")) or "Autre",
            "Marque": marque(r), "Modèle / désignation": as_text(r.get("Marque / Modèle")) or as_text(r.get("Désignation engin")),
            "Immatriculation": as_text(r.get("Immatriculation")),
            "N° série / châssis": as_text(r.get("N° série")) or chassis.get(_nid(r.get("Immatriculation")), ""),
            "Chantier": noms.get(as_text(r.get("Chantier")), as_text(r.get("Chantier"))) or "Non affecté",
            "Conducteur": as_text(r.get("Conducteur habituel")),
            "Puissance (kW)": pd.to_numeric(r.get("Puissance (kW)"), errors="coerce"),
            "Compteur": as_text(r.get("Unité")),
            "Dernier compteur": float(cpt[0]) if cpt else None,
            "Conso théorique": r.get("Conso eff"), "Unité conso": as_text(r.get("Unité conso eff")),
            "État du jour": ETATS_JOUR.get(v.get("Statut jour", ""), v.get("Statut jour", "")) or "—",
            "Saisi le": v.get("date"),
            "Pièces": f"{pe[c]['voyant']} {pe[c]['resume']}" if c in pe else "",
            "_pieces_court": pe[c]["court"] if c in pe else "",
            "Actif": "Oui" if r.get("actif", True) else "Non"})
    return pd.DataFrame(out)


def _comptes(d: pd.DataFrame, col: str) -> pd.DataFrame:
    return d.groupby(col).size().reset_index(name="Nombre").sort_values("Nombre", ascending=False)


# =========================================================================== écran
def vue(ctx):
    import graphs as G
    from schema import ROLES_PIECES_EDIT
    if ctx.user.get("Rôle") in ROLES_PIECES_EDIT and not st.session_state.get("fl-chassis-ok"):
        st.session_state["fl-chassis-ok"] = True  # une fois par session
        try:
            n = completer_chassis(ctx)
            if n:
                st.toast(f"N° de châssis ajouté(s) au parc pour {n} véhicule(s).", icon="✅")
        except Exception as e:  # noqa: BLE001
            st.warning(f"Châssis non écrits dans le parc ({e}). Ils restent affichés ici.")
    d = donnees(ctx)
    if not len(d):
        st.info("Le parc est vide : chargez-le dans ⚙️ Parc & tarifs.")
        return
    try:  # fiches de sortie importées : véhicule actuellement en mission
        import remontees
        em = remontees.en_mission(ctx)
        if len(em):
            depuis = em.sort_values("ds").groupby("Code_Parc")["ds"].first()
            m = d["Code"].isin(depuis.index)
            d.loc[m, "État du jour"] = d.loc[m, "Code"].map(lambda c: f"🚐 En mission depuis le {depuis[c]:%d/%m}"
                                                              if pd.notna(depuis[c]) else "🚐 En mission")
    except Exception:  # noqa: BLE001
        pass
    actifs = st.toggle("Seulement les équipements actifs", value=True, key="fl-actifs")
    if actifs:
        d = d.loc[d["Actif"] == "Oui"]
    d = d.drop(columns=["_pieces_court"]).join(d[["_pieces_court"]].rename(columns={"_pieces_court": "_pc"})) \
        if "_pieces_court" in d else d
    f = G.filtres(d.drop(columns=["Saisi le", "_pc"], errors="ignore"), "fl", colonnes=[
        "Code", "Catégorie", "Famille", "Marque", "Chantier", "Immatriculation", "N° série / châssis",
        "État du jour", "Conducteur"])
    f = d.loc[f.index]
    route = f["Immatriculation"].map(bool)
    G.kpis([{"label": "Équipements", "valeur": len(f), "aide": "Selon les filtres choisis."},
            {"label": "🚚 Immatriculés (route)", "valeur": int(route.sum())},
            {"label": "🚜 Engins de chantier", "valeur": int((~route).sum())},
            {"label": "🚐 En mission (fiche de sortie)", "valeur": int(f["État du jour"].str.startswith("🚐").sum())},
            {"label": "✅ En activité (dernière saisie)", "valeur": int((f["État du jour"] == ETATS_JOUR["En activité"]).sum())},
            {"label": "🔧 En panne / au garage",
             "valeur": int(f["État du jour"].isin([ETATS_JOUR["En panne"], ETATS_JOUR["Au garage"]]).sum())},
            {"label": "Affectés à un chantier", "valeur": int((f["Chantier"] != "Non affecté").sum())},
            {"label": "🔴 Pièce expirée", "valeur": int(f["Pièces"].str.startswith("🔴").sum())}], par_ligne=4)
    a, b = st.columns(2)
    with a:
        G.barres(_comptes(f, "Catégorie"), "Catégorie", "Nombre", "Combien d'équipements par catégorie", "fl-g-cat",
                 fmt=",.0f", top=40, aide="Ex. : nombre de chargeuses, de pelles, de bennes…")
    with b:
        G.barres(_comptes(f, "Marque"), "Marque", "Nombre", "Par marque", "fl-g-marque", fmt=",.0f", top=15)
        G.repartition(_comptes(f, "Famille"), "Famille", "Nombre", "Par famille", "fl-g-fam")
    c1, c2 = st.columns(2)
    with c1:
        G.barres(_comptes(f, "Chantier"), "Chantier", "Nombre", "Par chantier", "fl-g-ch", fmt=",.0f", top=15)
    with c2:
        G.barres(_comptes(f, "État du jour"), "État du jour", "Nombre", "État à la dernière saisie", "fl-g-et",
                 fmt=",.0f", aide="Dernier statut saisi le soir (Saisie du jour).")
    G.section("Toute la flotte", f"{len(f)} équipement(s) — une ligne par équipement, avec ses caractéristiques.")
    st.dataframe(f.drop(columns=["_pc", "Pièces"], errors="ignore").assign(
                     **{"Saisi le": f["Saisi le"].map(lambda x: fmt_date(x) if x else "")}),
                 hide_index=True, width="stretch", height=min(36 * len(f) + 40, 640),
                 column_config={"Code": st.column_config.TextColumn(pinned=True),
                                "Puissance (kW)": st.column_config.NumberColumn(format="%d"),
                                "Dernier compteur": st.column_config.NumberColumn(format="%g"),
                                "Conso théorique": st.column_config.NumberColumn(format="%g")})
    filtre_txt = _filtres_actifs("fl")
    x, y = st.columns(2)
    x.download_button("📄 Fiche flotte (PDF)", data=lambda f=f: pdf(ctx, f, filtre_txt), mime="application/pdf",
                      file_name=f"flotte_PWC_{date.today()}.pdf", key="fl-pdf", type="primary", width="stretch")
    y.download_button("📊 Flotte (Excel)", data=lambda f=f: excel(f), key="fl-xls", width="stretch",
                      file_name=f"flotte_PWC_{date.today()}.xlsx")


def _filtres_actifs(cle: str) -> str:
    morceaux = []
    for k, v in st.session_state.items():
        if isinstance(k, str) and k.startswith(f"{cle}-f-") and v not in (None, [], "", ()):
            morceaux.append(f"{k[len(cle) + 3:]} : {', '.join(map(str, v)) if isinstance(v, (list, tuple)) else v}")
    q = st.session_state.get(f"{cle}-q")
    if q:
        morceaux.append(f"recherche « {q} »")
    return " · ".join(morceaux)


# =========================================================================== exports
def excel(f: pd.DataFrame) -> bytes:
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as xl:
        f.drop(columns=["_pc", "_pieces_court", "Pièces"], errors="ignore").assign(
            **{"Saisi le": f["Saisi le"].map(lambda x: fmt_date(x) if x else "")}).to_excel(
            xl, sheet_name="Flotte", index=False)
        for col in ("Catégorie", "Famille", "Marque", "Chantier"):
            _comptes(f, col).to_excel(xl, sheet_name=f"Par {col.lower()}"[:31], index=False)
        for ws in xl.book.worksheets:
            ws.freeze_panes = "B2"
            for c in ws.columns:
                ws.column_dimensions[c[0].column_letter].width = min(38, max(9, *(len(str(x.value or "")) + 2
                                                                                  for x in c[:300])))
    return buf.getvalue()


def pdf(ctx, f: pd.DataFrame, filtres: str = "") -> bytes:
    import graphes_export as GX
    from achats import params
    from pdf import build_flotte_pdf
    route = f["Immatriculation"].map(bool)
    kpi = [("Équipements", str(len(f))), ("Immatriculés", str(int(route.sum()))),
           ("Engins de chantier", str(int((~route).sum()))), ("Catégories", str(f["Catégorie"].nunique())),
           ("En panne / garage", str(int(f["État du jour"].isin([ETATS_JOUR["En panne"], ETATS_JOUR["Au garage"]]).sum()))),
           ("Pièce expirée", str(int(f["Pièces"].str.startswith("🔴").sum())))]
    cat = _comptes(f, "Catégorie")
    fam = f.groupby(["Famille", "Catégorie"]).size().reset_index(name="n")
    recap = [[r["Catégorie"], fam.loc[fam["Catégorie"] == r["Catégorie"], "Famille"].iloc[0], str(r["Nombre"]),
              str(int(((f["Catégorie"] == r["Catégorie"]) & (f["Chantier"] != "Non affecté")).sum())),
              ", ".join(_comptes(f.loc[f["Catégorie"] == r["Catégorie"]], "Marque")["Marque"].head(4))]
             for r in cat.to_dict("records")]
    graphes = [GX.png_barres(cat, "Catégorie", "Nombre", "Équipements par catégorie (12 premières)", top=12,
                             largeur_cm=13),
               GX.png_barres(_comptes(f, "Marque"), "Marque", "Nombre", "Équipements par marque (12 premières)",
                             top=12, largeur_cm=13)]
    f = f.sort_values(["Famille", "Catégorie", "Code"])
    lignes = [[r["Code"], r["Catégorie"], r["Marque"], r["Modèle / désignation"], r["Immatriculation"],
               r["N° série / châssis"], r["Chantier"],
               "" if pd.isna(r["Puissance (kW)"]) else f"{r['Puissance (kW)']:g}",
               "" if r["Dernier compteur"] is None or pd.isna(r["Dernier compteur"])
               else f"{r['Dernier compteur']:g} {r['Compteur']}",
               r["État du jour"].split(" ", 1)[-1] if r["État du jour"] != "—" else "—"]
              for r in f.to_dict("records")]
    return build_flotte_pdf(params(ctx), kpi, recap, graphes, lignes, filtres, fmt_dh(datetime.now()))
