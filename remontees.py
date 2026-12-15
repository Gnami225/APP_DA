"""Remontée des fiches de terrain importées le soir vers les tableaux de bord.

- Journal de chantier (JOURNAL_CHANTIER) → Travaux (📊 Avancement, vue d'ensemble), Logistique (⛽ Carburant :
  stock de gasoil des chantiers), Supply chain, bandeau « À faire » (journal manquant).
  Les engins du journal vont déjà dans LOG_JOURNAL : tableau de bord Logistique, Flotte (état du jour), carburant.
- Sorties de véhicules (SORTIES_VEHICULES) → Logistique (📊 Tableau de bord, 🚜 Flotte : véhicule en mission),
  Supply chain, bandeau « À faire » (véhicule non rentré).
Chaque fonction est tolérante : une table vide ou absente ne casse jamais le tableau de bord qui l'appelle.
"""
from __future__ import annotations

from datetime import date, timedelta

import pandas as pd
import streamlit as st

import graphs
from logic import as_text, fmt_date, fmt_montant, to_date, to_num


def _num(s: pd.Series) -> pd.Series:
    return pd.to_numeric(s.map(lambda v: None if as_text(v) == "" else to_num(v)), errors="coerce")


# =========================================================================== journaux de chantier
def journaux(ctx, du: date | None = None, au: date | None = None, chs: list[str] | None = None) -> pd.DataFrame:
    try:
        j = ctx.load("JOURNAL_CHANTIER").copy()
    except Exception:  # noqa: BLE001
        return pd.DataFrame()
    if not len(j):
        return j
    j["d"] = pd.to_datetime(j["Date"].map(to_date), errors="coerce")
    j["Chantier"] = j["Chantier"].map(as_text)
    for c in ("Effectif", "Gasoil consommé (L)", "Stock gasoil (L)", "Écart gasoil (L)", "Volume transporté (m3)",
              "Heures travaillées", "Heures perdues"):
        j[c] = _num(j[c]) if c in j else float("nan")
    if du:
        j = j.loc[j["d"] >= pd.Timestamp(du)]
    if au:
        j = j.loc[j["d"] <= pd.Timestamp(au)]
    if chs:
        j = j.loc[j["Chantier"].isin(chs)]
    return j.sort_values("d")


def _jours_ouvres(du: date, au: date) -> int:
    return sum(1 for k in range((au - du).days + 1) if (du + timedelta(days=k)).weekday() < 6)


def par_chantier(ctx, du: date, au: date, chs: list[str] | None = None) -> pd.DataFrame:
    """Une ligne par chantier : journaux reçus, effectif, gasoil, stock, écarts, incidents."""
    j = journaux(ctx, du, au, chs)
    if not len(j):
        return pd.DataFrame()
    noms = ctx.refs()["chantiers"]
    tous = journaux(ctx)
    premier = tous.groupby("Chantier")["d"].min() if len(tous) else {}
    out = []
    for c, x in j.groupby("Chantier"):
        x = x.sort_values("d")
        debut = max(du, premier[c].date()) if c in premier and pd.notna(premier[c]) else du
        attendus = _jours_ouvres(debut, min(au, date.today()))  # depuis le premier journal du chantier
        stk = x["Stock gasoil (L)"].dropna()
        gas, vol = x["Gasoil consommé (L)"].sum(), x["Volume transporté (m3)"].sum()
        out.append({"Code": c, "Chantier": noms.get(c, c), "Journaux": x["d"].nunique(), "Attendus": attendus,
                    "Dernier journal": x["d"].max().date(), "Effectif moyen": round(x["Effectif"].mean(), 0)
                    if x["Effectif"].notna().any() else None,
                    "Heures travaillées": x["Heures travaillées"].sum() or None,
                    "Gasoil consommé (L)": gas or None, "Stock gasoil (L)": stk.iloc[-1] if len(stk) else None,
                    "Écart jauge (L)": x["Écart gasoil (L)"].sum() if x["Écart gasoil (L)"].notna().any() else None,
                    "Terre transportée (m³)": vol or None, "Ratio (L/m³)": round(gas / vol, 2) if vol else None,
                    "Intempéries (j)": int(x["Météo"].map(as_text).str.contains("Pluie|Intempéries").sum()),
                    "Incidents": int(((x["Incidents"].map(as_text) != "") | (x["Sécurité"].map(as_text) != "")).sum()),
                    "Problèmes": int((x["Problèmes"].map(as_text) != "").sum())})
    return pd.DataFrame(out).sort_values("Chantier")


def section_journaux(ctx, du: date, au: date, chs: list[str] | None, cle: str, titre: str = "Journal de chantier"):
    """Indicateurs des journaux de chantier importés (Travaux, Supply chain)."""
    t = par_chantier(ctx, du, au, chs)
    graphs.section(titre, f"Journaux importés le soir, du {du:%d/%m/%Y} au {au:%d/%m/%Y}.")
    if not len(t):
        st.caption("Aucun journal de chantier sur la période (Travaux › 📝 Saisie du jour › 📥 Importer).")
        return
    j = journaux(ctx, du, au, chs)
    gas, vol = t["Gasoil consommé (L)"].sum(), t["Terre transportée (m³)"].sum()
    recus, attendus = int(t["Journaux"].sum()), int(t["Attendus"].sum())
    graphs.kpis([
        {"label": "Journaux reçus", "valeur": f"{recus} / {attendus}",
         "aide": "Journées renseignées / jours ouvrés (lundi à samedi) depuis le premier journal de chaque chantier."},
        {"label": "Effectif moyen", "valeur": f"{j['Effectif'].mean():.0f}" if j["Effectif"].notna().any() else "–"},
        {"label": "Gasoil consommé (journaux)", "valeur": f"{fmt_montant(gas)} L"},
        {"label": "Ratio gasoil / terre", "valeur": f"{gas / vol:.2f} L/m³".replace(".", ",") if vol else "–",
         "aide": "Gasoil servi aux engins ÷ volume transporté (voyages × capacité de benne)."},
        {"label": "Heures travaillées (PWC)", "valeur": fmt_montant(t["Heures travaillées"].sum())},
        {"label": "Jours d'intempéries", "valeur": str(int(t["Intempéries (j)"].sum()))},
        {"label": "Incidents / sécurité", "valeur": str(int(t["Incidents"].sum())), "inverse": True},
        {"label": "Problèmes signalés", "valeur": str(int(t["Problèmes"].sum())), "inverse": True}], par_ligne=4)
    if len(t) > 1:
        c1, c2 = st.columns(2)
        with c1:
            graphs.barres(t.fillna({"Gasoil consommé (L)": 0}), "Chantier", "Gasoil consommé (L)",
                          "Gasoil consommé par chantier (journaux)", f"{cle}-gas", unite="L")
        with c2:
            graphs.barres(t.assign(Taux=t["Journaux"] / t["Attendus"].clip(lower=1) * 100), "Chantier", "Taux",
                          "Journaux reçus (% des jours ouvrés)", f"{cle}-tx", unite="%", fmt=",.0f")
    elif j["Gasoil consommé (L)"].notna().any() or j["Effectif"].notna().any():
        jj = j.assign(Jour=j["d"].dt.strftime("%d/%m"))
        c1, c2 = st.columns(2)
        with c1:
            graphs.barres(jj.fillna({"Gasoil consommé (L)": 0}), "Jour", "Gasoil consommé (L)", "Gasoil par jour",
                          f"{cle}-gj", unite="L", top=31)
        with c2:
            graphs.barres(jj.fillna({"Effectif": 0}), "Jour", "Effectif", "Effectif par jour", f"{cle}-ej",
                          fmt=",.0f", top=31)
    st.dataframe(t.drop(columns=["Code"]), hide_index=True, width="stretch",
                 column_config={"Dernier journal": st.column_config.DateColumn(format="DD/MM/YYYY"),
                                **{c: st.column_config.NumberColumn(format="localized") for c in
                                   ("Gasoil consommé (L)", "Stock gasoil (L)", "Écart jauge (L)",
                                    "Terre transportée (m³)", "Heures travaillées")}})
    der = j.sort_values("d").groupby("Chantier").tail(1)
    for r in der.to_dict("records"):
        prog, pb = as_text(r.get("Programme J+1")), as_text(r.get("Problèmes"))
        if prog or pb:
            st.caption(f"**{ctx.refs()['chantiers'].get(r['Chantier'], r['Chantier'])}** — journal du "
                       f"{fmt_date(r['d'])}" + (f" · 🗓️ demain : {prog[:220]}" if prog else "")
                       + (f" · ⚠️ {pb[:220]}" if pb else ""))


def section_gasoil_chantiers(ctx, du: date, au: date):
    """Logistique › Carburant : stock de gasoil des cuves de chantier tel que déclaré dans les journaux."""
    t = par_chantier(ctx, du, au)
    if not len(t) or t[["Gasoil consommé (L)", "Stock gasoil (L)"]].isna().all().all():
        return
    graphs.section("⛽ Gasoil des chantiers (journaux de chantier)",
                   "Stock de la cuve et consommation déclarés chaque soir dans le journal. L'écart de jauge compare "
                   "le stock mesuré au stock théorique (veille + appro − servi).")
    x = t.loc[t["Gasoil consommé (L)"].notna() | t["Stock gasoil (L)"].notna()]
    graphs.kpis([{"label": "Consommé (journaux)", "valeur": f"{fmt_montant(x['Gasoil consommé (L)'].sum())} L"},
                 {"label": "Stock des cuves (dernier relevé)", "valeur": f"{fmt_montant(x['Stock gasoil (L)'].sum())} L"},
                 {"label": "Écart de jauge cumulé", "valeur": f"{x['Écart jauge (L)'].sum():+,.0f} L".replace(",", " ")
                  if x["Écart jauge (L)"].notna().any() else "–", "neutre": True},
                 {"label": "Ratio gasoil / terre", "valeur": f"{x['Gasoil consommé (L)'].sum() / x['Terre transportée (m³)'].sum():.2f} L/m³".replace(".", ",")
                  if x["Terre transportée (m³)"].sum() else "–"}], par_ligne=4)
    st.dataframe(x[["Chantier", "Dernier journal", "Journaux", "Gasoil consommé (L)", "Stock gasoil (L)",
                    "Écart jauge (L)", "Terre transportée (m³)", "Ratio (L/m³)"]], hide_index=True, width="stretch",
                 column_config={"Dernier journal": st.column_config.DateColumn(format="DD/MM/YYYY")})


def journaux_manquants(ctx, chs: list[str]) -> list[str]:
    """Chantiers (avec DQE) sans journal pour le dernier jour ouvré."""
    jour = date.today() - timedelta(days=1)
    while jour.weekday() == 6:
        jour -= timedelta(days=1)
    try:
        d = ctx.load("DQE")
        avec = set(d["Chantier"].map(as_text)) if len(d) else set()
    except Exception:  # noqa: BLE001
        avec = set()
    j = journaux(ctx, jour, jour)
    faits = set(j["Chantier"]) if len(j) else set()
    return [c for c in chs if c in avec and c not in faits]


# =========================================================================== sorties de véhicules
def sorties(ctx, du: date | None = None, au: date | None = None, chs: list[str] | None = None) -> pd.DataFrame:
    try:
        import sorties_vehicules as SV
        s = SV.charger(ctx)
    except Exception:  # noqa: BLE001
        return pd.DataFrame()
    if not len(s):
        return s
    s = s.loc[s["Statut"] != "Annulée"]
    if du:
        s = s.loc[s["ds"] >= pd.Timestamp(du)]
    if au:
        s = s.loc[s["ds"] <= pd.Timestamp(au)]
    if chs:
        p = ctx.load("PARC")
        ch_parc = dict(zip(p["Code_Parc"].map(lambda x: as_text(x).upper()), p["Chantier"].map(as_text)))
        s = s.loc[s["Chantier"].map(as_text).isin(chs) | s["Code_Parc"].map(ch_parc).isin(chs)]
    return s


def en_mission(ctx) -> pd.DataFrame:
    s = sorties(ctx)
    return s.loc[s["Statut"] == "En mission"] if len(s) else s


def section_sorties(ctx, du: date, au: date, chs: list[str] | None, cle: str):
    """Logistique › Tableau de bord, Supply chain : sorties de véhicules importées le soir."""
    s = sorties(ctx, du, au, chs)
    graphs.section("🚐 Sorties de véhicules", f"Fiches de sortie importées, du {du:%d/%m/%Y} au {au:%d/%m/%Y}.")
    if not len(s):
        st.caption("Aucune sortie de véhicule sur la période (Logistique › 🚐 Sorties véhicules › 📥 Importer).")
        return
    km, cs = s["Km parcourus"].sum(), s["Carburant servi (L)"].sum()
    dehors = en_mission(ctx)
    vieux = dehors.loc[dehors["ds"] < pd.Timestamp(date.today())] if len(dehors) else dehors
    graphs.kpis([
        {"label": "Sorties", "valeur": str(len(s)), "aide": f"{s['Code_Parc'].nunique()} véhicule(s)"},
        {"label": "Km parcourus", "valeur": fmt_montant(km)},
        {"label": "Carburant servi (missions)", "valeur": f"{fmt_montant(cs)} L"},
        {"label": "Conso moyenne", "valeur": f"{cs / km * 100:.1f} L/100 km".replace(".", ",") if km and cs else "–"},
        {"label": "En mission maintenant", "valeur": str(len(dehors)),
         "delta": f"{len(vieux)} depuis plus d'un jour" if len(vieux) else None, "inverse": True},
        {"label": "Fiches avec alerte", "valeur": str(int((s["Alertes"].map(as_text) != "").sum())), "inverse": True},
        {"label": "Sans visa complet", "valeur": str(int(s["Alertes"].map(lambda a: "visa" in as_text(a)).sum())),
         "inverse": True},
        {"label": "Chauffeurs", "valeur": str(s.loc[s["Chauffeur"] != "", "Chauffeur"].nunique())}], par_ligne=4)
    c1, c2 = st.columns(2)
    with c1:
        g = s.assign(V=s["Code_Parc"].replace("", "?")).groupby("V", as_index=False)["Km parcourus"].sum()
        graphs.barres(g.rename(columns={"V": "Véhicule"}), "Véhicule", "Km parcourus", "Km parcourus par véhicule",
                      f"{cle}-km", unite="km")
    with c2:
        g = s.assign(O=s["Objet"].replace("", "Non précisé")).groupby("O", as_index=False)["ID_Sortie"].count()
        graphs.barres(g.rename(columns={"O": "Objet", "ID_Sortie": "Sorties"}), "Objet", "Sorties",
                      "Sorties par objet de mission", f"{cle}-obj", fmt=",.0f")


def tableau_sorties_excel(s: pd.DataFrame) -> pd.DataFrame:
    return pd.DataFrame({"N° fiche": s["N° fiche"], "Date sortie": s["ds"].dt.strftime("%Y-%m-%d"),
                         "Code parc": s["Code_Parc"], "Immatriculation": s["Immatriculation"],
                         "Chauffeur": s["Chauffeur"], "Objet": s["Objet"], "Itinéraire": s["Itinéraire"],
                         "Km parcourus": s["Km parcourus"], "Carburant (L)": s["Carburant servi (L)"],
                         "Statut": s["Statut"], "Alertes": s["Alertes"]})
