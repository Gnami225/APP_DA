"""Tableau de bord supply chain : achats, flux DA → BC → livraison, stocks, carburant, logistique ; vues par chantier et
par équipement ; rapport PDF et Excel avec graphiques. Réservé à l'administration et à la Direction."""
from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pandas as pd
import streamlit as st

import graphes_export as GX
import graphs
from logic import as_text, fmt_montant, to_date, to_num

BC_ACTIFS = {"Émis", "Validé"}


def _f(v) -> str:
    return f"{fmt_montant(v)} F"


def _mois(s: pd.Series) -> pd.Series:
    return pd.to_datetime(s).dt.strftime("%Y-%m")


# =========================================================================== données
def donnees(ctx, du: date, au: date, chantiers: list[str] | None) -> dict:
    """Toutes les mesures du tableau de bord pour la période et les chantiers (noms) choisis."""
    import achats as ach
    import logistique
    import magasin
    import stats
    from stats_stock import _est_carburant

    noms = ctx.refs()["chantiers"]
    nom = lambda c: noms.get(as_text(c), as_text(c)) or "NON RENSEIGNÉ"
    t0, t1 = pd.Timestamp(du), pd.Timestamp(au) + pd.Timedelta(hours=23)
    ok_ch = (lambda s: s.isin(chantiers)) if chantiers else (lambda s: pd.Series(True, index=s.index))
    p = ach.params(ctx)
    prix_gasoil = logistique.params(ctx)["gasoil"]
    out = {}

    # ---- achats (lignes de BC de l'application + historique importé, sans les lignes aberrantes)
    a = stats.base(ctx)
    a = a.loc[~a["aberrant"] & a["date"].between(t0, t1)] if len(a) else a
    a = a.loc[ok_ch(a["chantier"])] if len(a) else a
    out["achats"] = a
    a_prec = stats.base(ctx)
    duree = (t1 - t0)
    a_prec = a_prec.loc[~a_prec["aberrant"] & a_prec["date"].between(t0 - duree, t0 - pd.Timedelta(days=1))]
    a_prec = a_prec.loc[ok_ch(a_prec["chantier"])] if len(a_prec) else a_prec
    out["achats_prec"] = float(a_prec["montant"].sum()) if len(a_prec) else 0.0

    # ---- DA et délais
    da = ctx.load("DA").copy()
    da["d"] = pd.to_datetime(da["Date DA"].map(to_date), errors="coerce")
    da["v"] = pd.to_datetime(da["Date validation"].map(to_date), errors="coerce")
    da["Chantier n"] = da["Chantier"].map(nom)
    da = da.loc[da["d"].between(t0, t1) & ok_ch(da["Chantier n"])]
    out["da"] = da
    bc = ctx.load("BC").copy()
    bc["d"] = pd.to_datetime(bc["Date BC"].map(to_date), errors="coerce")
    bc["Chantier n"] = bc["Chantier"].map(nom)
    bc = bc.loc[bc["Statut"].map(as_text).isin(BC_ACTIFS) & bc["d"].between(t0, t1) & ok_ch(bc["Chantier n"])]
    out["bc"] = bc
    dda = dict(zip(ctx.load("DA")["ID_DA"].map(as_text), pd.to_datetime(ctx.load("DA")["Date DA"].map(to_date),
                                                                          errors="coerce")))
    bc_da = bc.loc[bc["ID_DA"].map(as_text) != ""]
    out["delai_da_bc"] = pd.Series([(d - dda.get(as_text(i))).days for d, i in zip(bc_da["d"], bc_da["ID_DA"])
                                    if dda.get(as_text(i)) is not None and pd.notna(dda.get(as_text(i)))],
                                   dtype=float).clip(lower=0)
    out["delai_validation"] = (da["v"] - da["d"]).dt.days.dropna().clip(lower=0)
    # livraisons des BC validés
    val = bc.loc[bc["Statut"].map(as_text) == "Validé"]
    sl = val["Statut livraison"].map(as_text).replace("", "Non livré")
    attendu = to_num(p.get("Délai livraison attendu (jours)")) or 15
    out["livraison"] = sl.value_counts()
    out["bc_retard"] = int(((sl != "Livré") & (val["d"] < pd.Timestamp(date.today() - timedelta(days=attendu)))).sum())
    # entonnoir
    lg = ctx.load("HISTORIQUE_ARTICLES")
    lg = lg.loc[lg["ID_DA"].map(as_text).isin(set(da["ID_DA"].map(as_text)))]
    st_l = lg["Statut ligne"].map(as_text)
    out["entonnoir"] = pd.DataFrame({
        "Étape": ["DA émises", "DA validées DG", "DA commandées (≥ 1 BC)", "Lignes livrées"],
        "Nombre": [len(da), int((da["Statut"].map(as_text) == "Validée DG").sum()),
                   int(lg.loc[st_l.isin(["Commandée partielle", "Commandée", "Livrée partielle", "Livrée"]),
                              "ID_DA"].nunique()),
                   int(st_l.isin(["Livrée"]).sum())]})

    # ---- stocks (valeur au prix moyen d'achat) et consommations de carburant
    s = magasin.stock(ctx)
    if len(s):
        s["Magasin n"] = s["Magasin"].map(nom)
        s = s.loc[ok_ch(s["Magasin n"])]
        s["PU"] = [magasin._valeur_unitaire(ctx, c, d, r, u) for c, d, r, u in
                   zip(s["Code Article"], s["Désignation"], s["Référence"], s["Unité"])]
        s["Valeur"] = s["Stock"].clip(lower=0) * s["PU"]
    out["stock"] = s
    try:  # valeur complète estimée (articles sans prix d'achat inclus) et couverture des prix réels
        import valorisation
        vt = valorisation.tableau(ctx)
        if len(vt):
            vt = vt.loc[ok_ch(vt["Magasin"].map(nom))]
        out["valo"] = valorisation.synthese(vt) if len(vt) else {}
    except Exception:  # noqa: BLE001
        out["valo"] = {}
    m = magasin.mouvements(ctx)
    art = ctx.load("ARTICLES")
    fam = dict(zip(art["Code Article"].map(as_text), art["Famille"].map(as_text)))
    if len(m):
        m = m.loc[(m["q"] < 0) & (m["Type"].map(as_text) == "Sortie") & m["d"].between(t0, t1)].copy()
        m["Magasin n"] = m["Magasin"].map(nom)
        m = m.loc[ok_ch(m["Magasin n"])]
        m["carbu"] = [(_est_carburant(d, fam.get(as_text(c), "")) and "HUILE" not in as_text(d).upper())
                      for d, c in zip(m["Désignation"], m["Code Article"])]
        m["L"] = -m["q"]
        m["Valeur"] = [(-q) * (to_num(vu) or (prix_gasoil if cb else 0)) for q, vu, cb in
                       zip(m["q"], m.get("Valeur unitaire", pd.Series(0, index=m.index)), m["carbu"])]
        m["Mois"] = m["d"].dt.strftime("%Y-%m")
    out["sorties"] = m

    # ---- logistique (activité des engins, prestations imputées)
    j = logistique.journal(ctx)
    j = j.loc[j["d"].between(t0, t1)].copy()
    j["Chantier n"] = j["Chantier imputé"].map(lambda c: nom(c) if as_text(c) else "NON RENSEIGNÉ")
    j = j.loc[ok_ch(j["Chantier n"])]
    j["Mois"] = j["d"].dt.strftime("%Y-%m")
    out["journal"] = j
    pc = logistique.parc(ctx)
    out["equip"] = dict(zip(pc["Code_Parc"], pc["Équipement"])) if len(pc) else {}
    out["unite"] = dict(zip(pc["Code_Parc"], pc["Unité"])) if len(pc) else {}

    # ---- coût par équipement : achats directs (BC avec code parc) + sorties magasin (pièces, carburant)
    bl = ctx.load("BC_LIGNES")
    ids = set(bc["ID_BC"].map(as_text))
    bl = bl.loc[bl["ID_BC"].map(as_text).isin(ids) & (bl["Code_Parc"].map(as_text) != "")]
    rows = [{"Équipement": as_text(c).upper(), "Poste": "Achats directs (BC)", "Montant": to_num(mt)}
            for c, mt in zip(bl["Code_Parc"], bl["Montant HT"])]
    if len(m):
        mm = m.loc[m["Code_Parc"].map(as_text) != ""]
        rows += [{"Équipement": as_text(c).upper(), "Poste": "Carburant (magasin)" if cb else "Pièces (magasin)",
                  "Montant": v} for c, cb, v in zip(mm["Code_Parc"], mm["carbu"], mm["Valeur"])]
    out["cout_equip"] = pd.DataFrame(rows, columns=["Équipement", "Poste", "Montant"])
    out["prix_gasoil"] = prix_gasoil
    return out


@st.cache_resource(show_spinner=False, max_entries=4)
def _donnees_cache(version, lu_le, du, au, chs, _ctx) -> dict:
    return donnees(_ctx, du, au, list(chs) or None)


def _serie_mensuelle(df: pd.DataFrame, col_date: str, col_val: str | None, n: int = 8) -> list[float]:
    if not len(df):
        return []
    s = df.groupby(_mois(df[col_date]))[col_val].sum() if col_val else df.groupby(_mois(df[col_date])).size()
    return s.sort_index().tail(n).tolist()


# =========================================================================== écran
def onglet_supply(ctx):
    # rien n'est calculé tant que le tableau de bord n'est pas ouvert (les onglets sont tous dessinés à chaque clic)
    if not st.session_state.get("sc-ouvert"):
        st.caption("Achats, flux DA → BC → livraison, stocks, carburant et logistique : par chantier et par équipement, "
                   "avec rapport PDF et Excel.")
        if st.button("📈 Ouvrir le tableau de bord supply chain", type="primary", key="sc-ouvrir"):
            st.session_state["sc-ouvert"] = True
            st.rerun()
        return
    import stats
    a_all = stats.base(ctx)
    dmin = (a_all["date"].min().date() if len(a_all) else date.today() - timedelta(days=365))
    dmax = date.today()
    dmin = min(dmin, dmax - timedelta(days=1))  # un curseur exige deux bornes différentes
    noms = sorted(set(ctx.refs()["chantiers"].values()))
    c1, c2 = st.columns([3, 2])
    per = c1.slider("Période", min_value=dmin, max_value=dmax, value=(max(dmin, dmax - timedelta(days=180)), dmax),
                    step=timedelta(days=1), format="DD/MM/YYYY", key="sc-per")
    chs = c2.multiselect("Chantiers", noms, key="sc-ch", placeholder="Tous les chantiers")
    with st.spinner("Calcul du tableau de bord…"):
        d = _donnees_cache(ctx.version(), ctx.load("LOG_JOURNAL").attrs.get("lu_le", 0), per[0], per[1],
                           tuple(chs), ctx)
    a, da, bc, j, m, s = d["achats"], d["da"], d["bc"], d["journal"], d["sorties"], d["stock"]
    tot = float(a["montant"].sum()) if len(a) else 0.0
    var = (tot / d["achats_prec"] - 1) if d["achats_prec"] else None
    carbu = m.loc[m["carbu"]] if len(m) else m
    livre = d["livraison"]
    n_val = int(livre.sum()) if len(livre) else 0

    graphs.section("Vue d'ensemble", f"Du {per[0]:%d/%m/%Y} au {per[1]:%d/%m/%Y}"
                   + (f" · {', '.join(chs)}" if chs else " · tous les chantiers"))
    graphs.kpis(mois_en_cours=per[1] >= date.today().replace(day=1) and date.today().day < 28, items=[
        {"label": "Dépense d'achats HT", "valeur": _f(tot), "serie": _serie_mensuelle(a, "date", "montant"),
         "delta": f"{var:+.0%} vs période précédente" if var is not None else None, "neutre": True},
        {"label": "Bons de commande", "valeur": f"{a['bc'].nunique() if len(a) else 0}",
         "serie": _serie_mensuelle(a.drop_duplicates("bc") if len(a) else a, "date", None)},
        {"label": "Demandes d'achat", "valeur": f"{len(da)}", "serie": _serie_mensuelle(da, "d", None),
         "aide": f"{int(da['Statut'].map(as_text).isin(['Émise', 'Validée Resp. service']).sum())} en attente "
                 "de validation"},
        {"label": "Délai DA → BC (médian)", "valeur": f"{d['delai_da_bc'].median():.0f} j"
         if len(d["delai_da_bc"]) else "–", "aide": "Jours entre la date de la DA et celle de son BC"},
        {"label": "BC validés entièrement livrés", "valeur": f"{livre.get('Livré', 0) / n_val:.0%}"
         if n_val else "–", "aide": f"{livre.get('Livré', 0)} sur {n_val} BC validés"},
        {"label": "BC en retard de livraison", "valeur": f"{d['bc_retard']}", "inverse": True,
         "aide": "BC validés non entièrement livrés au-delà du délai attendu (paramètre)"},
        {"label": "Valeur du stock (prix réels)", "valeur": _f(s["Valeur"].sum()) if len(s) else "–",
         "aide": (f"sur {d['valo']['couv']:.0f} % des articles · complète estimée {_f(d['valo']['v'])}"
                  if d.get("valo") else f"{int((s['Stock'] <= 0).sum()) if len(s) else 0} article(s) en rupture")},
        {"label": "Carburant servi", "valeur": f"{fmt_montant(carbu['L'].sum() if len(carbu) else 0)} L",
         "serie": carbu.groupby("Mois")["L"].sum().sort_index().tail(8).tolist() if len(carbu) else [],
         "aide": f"Valeur ≈ {_f(carbu['Valeur'].sum() if len(carbu) else 0)}"},
    ])
    if len(j):
        h = j.loc[j["Code_Parc"].map(d["unite"]).eq("h"), "Utilisation"].sum()
        graphs.kpis(mois_en_cours=per[1] >= date.today().replace(day=1) and date.today().day < 28, items=[
            {"label": "Équipements mobilisés", "valeur": f"{j.loc[j['Statut jour'] == 'En activité', 'Code_Parc'].nunique()}"},
            {"label": "Heures engins", "valeur": f"{fmt_montant(h)} h",
             "serie": j.groupby("Mois")["Utilisation"].sum().sort_index().tail(8).tolist()},
            {"label": "Prestations logistiques imputées", "valeur": _f(j["Montant facturable (F)"].sum()),
             "serie": j.groupby("Mois")["Montant facturable (F)"].sum().sort_index().tail(8).tolist()},
            {"label": "Disponibilité du parc", "valeur": f"{1 - j['Statut jour'].isin(['En panne', 'Au garage']).mean():.0%}",
             "aide": "Part des jours-équipement hors panne et garage"}])

    # ---------------------------------------------------------------- par chantier
    graphs.section("Par chantier")
    if len(a):
        graphs.empile_mois(a.rename(columns={"mois": "Mois", "chantier": "Chantier", "montant": "Dépense HT"}),
                           "Mois", "Chantier", "Dépense HT", "Dépense d'achats par mois et par chantier", "sc-m-ch",
                           unite="F CFA")
    cout = []
    if len(a):
        cout += [{"Chantier": c, "Poste": "Achats (BC)", "Montant": v}
                 for c, v in a.groupby("chantier")["montant"].sum().items()]
    if len(j):
        cout += [{"Chantier": c, "Poste": "Prestations logistiques", "Montant": v}
                 for c, v in j.groupby("Chantier n")["Montant facturable (F)"].sum().items() if v]
    if len(m):
        cout += [{"Chantier": c, "Poste": "Sorties de stock", "Montant": v}
                 for c, v in m.groupby("Magasin n")["Valeur"].sum().items() if v]
    cout = pd.DataFrame(cout, columns=["Chantier", "Poste", "Montant"])
    c1, c2 = st.columns(2)
    with c1:
        graphs.barres_groupees(cout, "Chantier", "Poste", "Montant", "Coûts par chantier", "sc-cout-ch", unite="F",
                               ordre_series=["Achats (BC)", "Sorties de stock", "Prestations logistiques"],
                               aide="Achats : BC du chantier ; sorties de stock valorisées ; prestations des engins "
                                    "imputées au chantier.")
    with c2:
        dch = da.groupby("Chantier n").size().reset_index(name="DA") if len(da) else pd.DataFrame(columns=["Chantier n", "DA"])
        graphs.barres(dch.rename(columns={"Chantier n": "Chantier"}), "Chantier", "DA", "Demandes d'achat par chantier",
                      "sc-da-ch", fmt=",.0f")
    if len(carbu):
        graphs.lignes(carbu.groupby(["Mois", "Magasin n"], as_index=False)["L"].sum()
                      .rename(columns={"Magasin n": "Chantier", "L": "Litres"}),
                      "Mois", "Chantier", "Litres", "Carburant servi par chantier", "sc-carb-ch", unite="L")

    # ---------------------------------------------------------------- par équipement
    graphs.section("Par équipement", "Coût direct de chaque engin ou camion : pièces et achats avec son code parc, "
                                     "carburant servi par le magasin.")
    ce = d["cout_equip"]
    if len(ce):
        ce = ce.assign(Équipement=ce["Équipement"].map(lambda c: f"{c} · {d['equip'].get(c, '')}"[:42]))
        graphs.barres_groupees(ce, "Équipement", "Poste", "Montant", "Coût par équipement (15 premiers)",
                               "sc-cout-eq", unite="F", top=15,
                               ordre_series=["Carburant (magasin)", "Pièces (magasin)", "Achats directs (BC)"])
    else:
        st.caption("Aucun achat ni sortie de stock rattaché à un code parc sur la période.")
    if len(j):
        c1, c2 = st.columns(2)
        with c1:
            u = j.loc[j["Code_Parc"].map(d["unite"]).eq("h")].groupby("Code_Parc", as_index=False)["Utilisation"].sum()
            u["Équipement"] = u["Code_Parc"].map(lambda c: f"{c} · {d['equip'].get(c, '')}"[:40])
            graphs.barres(u, "Équipement", "Utilisation", "Heures de travail par engin", "sc-h-eq", unite="h",
                          fmt=",.1f")
        with c2:
            t = (j.groupby("Code_Parc").agg(jours=("ID_Activite", "size"),
                                            act=("Statut jour", lambda x: (x == "En activité").sum())).reset_index())
            t = t.loc[t["jours"] >= 3]
            t["Taux d'utilisation"] = t["act"] / t["jours"]
            t["Équipement"] = t["Code_Parc"].map(lambda c: f"{c} · {d['equip'].get(c, '')}"[:40])
            graphs.jauge_barres(t.sort_values("Taux d'utilisation"), "Équipement", "Taux d'utilisation",
                                "Taux d'utilisation (les 15 plus faibles)", "sc-tu-eq", plus_faibles=True)

    # ---------------------------------------------------------------- flux et fournisseurs
    graphs.section("Flux d'approvisionnement et fournisseurs")
    c1, c2 = st.columns(2)
    with c1:
        graphs.barres(d["entonnoir"], "Étape", "Nombre", "Du besoin à la livraison", "sc-funnel", top=10,
                      aide="DA de la période et suite donnée (lignes livrées)")
    with c2:
        graphs.histogramme(d["delai_da_bc"], "Délai DA → bon de commande", "sc-del", unite="jours", pas=2,
                           repere=float(d["delai_da_bc"].median()) if len(d["delai_da_bc"]) else None,
                           repere_txt="médiane")
    if len(livre):
        graphs.repartition(livre.rename_axis("Statut").reset_index(name="BC"), "Statut", "BC",
                           "Livraison des BC validés", "sc-liv", ordre=["Livré", "Partiel", "Non livré"],
                           couleurs={"Livré": "#0aac23", "Partiel": "#fbb315", "Non livré": "#dc3c3d"})
    c1, c2 = st.columns(2)
    with c1:
        if len(a):
            f = a.groupby("four", as_index=False)["montant"].sum().rename(columns={"four": "Fournisseur",
                                                                                     "montant": "Dépense HT"})
            graphs.barres(f, "Fournisseur", "Dépense HT", "Principaux fournisseurs", "sc-four", unite="F CFA", top=10)
    with c2:
        if len(a):
            graphs.repartition(a.groupby("famille", as_index=False)["montant"].sum(), "famille", "montant",
                               "Dépense par famille d'articles", "sc-fam", unite="F")
        if len(s):
            v = s.groupby("Magasin n", as_index=False)["Valeur"].sum().rename(columns={"Magasin n": "Magasin"})
            graphs.barres(v, "Magasin", "Valeur", "Valeur du stock par magasin", "sc-stock", unite="F")

    # ---------------------------------------------------------------- fiches de terrain importées le soir
    import remontees
    codes = [c for c, n in ctx.refs()["chantiers"].items() if n in chs] or None
    remontees.section_journaux(ctx, per[0], per[1], codes, "sc-jr", "📓 Journaux de chantier")
    remontees.section_sorties(ctx, per[0], per[1], codes, "sc-sv")

    # ---------------------------------------------------------------- export
    st.divider()
    c1, c2 = st.columns(2)
    import achats as ach
    param = ach.params(ctx)  # lu ici : le fichier est fabriqué au clic, hors de l'affichage
    c1.download_button("📄 Rapport supply chain (PDF avec graphiques)", lambda: rapport_pdf(param, d, per, chs, cout),
                       file_name=f"Rapport_supply_chain_{per[0]:%Y%m%d}_{per[1]:%Y%m%d}.pdf", mime="application/pdf",
                       key="sc-pdf", type="primary")
    c2.download_button("📊 Données et graphiques (Excel)", lambda: rapport_excel(d, cout),
                       file_name=f"Supply_chain_{per[0]:%Y%m%d}_{per[1]:%Y%m%d}.xlsx", key="sc-xls")


# =========================================================================== exports
def rapport_pdf(param: dict, d: dict, per, chs, cout: pd.DataFrame) -> bytes:
    import pdf
    a, j, m = d["achats"], d["journal"], d["sorties"]
    carbu = m.loc[m["carbu"]] if len(m) else m
    livre = d["livraison"]
    n_val = int(livre.sum()) if len(livre) else 0
    kpis = [("Dépense d'achats HT", _f(a["montant"].sum() if len(a) else 0)),
            ("Bons de commande", str(a["bc"].nunique() if len(a) else 0)), ("Demandes d'achat", str(len(d["da"]))),
            ("Délai DA → BC (médian)", f"{d['delai_da_bc'].median():.0f} j" if len(d["delai_da_bc"]) else "–"),
            ("BC livrés", f"{livre.get('Livré', 0) / n_val:.0%}" if n_val else "–"),
            ("BC en retard", str(d["bc_retard"])),
            ("Valeur du stock", _f(d["stock"]["Valeur"].sum()) if len(d["stock"]) else "–"),
            ("Carburant servi", f"{fmt_montant(carbu['L'].sum() if len(carbu) else 0)} L")]
    sections = []
    g = []
    if len(a):
        g.append(GX.png_empile(a, "mois", "chantier", "montant", "Dépense d'achats par mois et par chantier", "F"))
    if len(cout):
        g.append(GX.png_groupees(cout, "Chantier", "Poste", "Montant", "Coûts par chantier", "F"))
    sections.append(("Par chantier", g))
    g = []
    ce = d["cout_equip"]
    if len(ce):
        ce = ce.assign(Équipement=ce["Équipement"].map(lambda c: f"{c} · {d['equip'].get(c, '')}"[:34]))
        g.append(GX.png_groupees(ce, "Équipement", "Poste", "Montant", "Coût par équipement (12 premiers)", "F",
                                 top=12))
    if len(j):
        u = j.loc[j["Code_Parc"].map(d["unite"]).eq("h")].groupby("Code_Parc", as_index=False)["Utilisation"].sum()
        u["Équipement"] = u["Code_Parc"].map(lambda c: f"{c} · {d['equip'].get(c, '')}"[:34])
        if len(u):
            g.append(GX.png_barres(u, "Équipement", "Utilisation", "Heures de travail par engin", "h"))
    sections.append(("Par équipement", g))
    g = [GX.png_barres(d["entonnoir"], "Étape", "Nombre", "Du besoin à la livraison", couleur=GX.SERIES[0])]
    if len(livre):
        g.append(GX.png_repartition(livre.rename_axis("Statut").reset_index(name="BC"), "Statut", "BC",
                                    "Livraison des BC validés",
                                    couleurs={"Livré": "#0aac23", "Partiel": "#fbb315", "Non livré": "#dc3c3d"}))
    if len(a):
        g.append(GX.png_barres(a.groupby("four", as_index=False)["montant"].sum(), "four", "montant",
                               "Principaux fournisseurs", "F", top=10))
    if len(carbu):
        g.append(GX.png_empile(carbu, "Mois", "Magasin n", "L", "Carburant servi par chantier", "L"))
    sections.append(("Flux, fournisseurs et carburant", g))
    titre = "RAPPORT SUPPLY CHAIN"
    sous = f"Période du {per[0]:%d/%m/%Y} au {per[1]:%d/%m/%Y} — " + (", ".join(chs) if chs else "tous les chantiers")
    return pdf.build_rapport_graphique(titre, sous, kpis, sections, param)


def rapport_excel(d: dict, cout: pd.DataFrame) -> bytes:
    a, j = d["achats"], d["journal"]
    f = []
    if len(a):
        ch = a.groupby("chantier", as_index=False)["montant"].sum().sort_values("montant", ascending=False) \
            .rename(columns={"chantier": "Chantier", "montant": "Dépense HT"})
        f.append({"nom": "Achats par chantier", "df": ch,
                  "graphe": {"type": "barres", "cat": "Chantier", "vals": ["Dépense HT"], "titre": "Dépense par chantier"}})
        pm = a.pivot_table(index="mois", columns="chantier", values="montant", aggfunc="sum", fill_value=0) \
            .reset_index().rename(columns={"mois": "Mois"})
        f.append({"nom": "Achats par mois", "df": pm,
                  "graphe": {"type": "empile", "cat": "Mois", "vals": list(pm.columns[1:8]), "titre": "Dépense par mois"}})
        fo = a.groupby("four", as_index=False)["montant"].sum().sort_values("montant", ascending=False) \
            .rename(columns={"four": "Fournisseur", "montant": "Dépense HT"})
        f.append({"nom": "Fournisseurs", "df": fo, "graphe": {"type": "barres", "cat": "Fournisseur",
                                                              "vals": ["Dépense HT"], "titre": "Principaux fournisseurs"}})
    if len(cout):
        pc = cout.pivot_table(index="Chantier", columns="Poste", values="Montant", aggfunc="sum", fill_value=0).reset_index()
        f.append({"nom": "Coûts par chantier", "df": pc, "graphe": {"type": "barres", "cat": "Chantier",
                                                                    "vals": list(pc.columns[1:]), "titre": "Coûts par chantier"}})
    ce = d["cout_equip"]
    if len(ce):
        pe = ce.pivot_table(index="Équipement", columns="Poste", values="Montant", aggfunc="sum", fill_value=0)
        pe = pe.assign(Total=pe.sum(axis=1)).sort_values("Total", ascending=False).reset_index()
        pe.insert(1, "Désignation", pe["Équipement"].map(d["equip"]))
        f.append({"nom": "Coûts par équipement", "df": pe, "graphe": {"type": "barres", "cat": "Équipement",
                                                                      "vals": ["Total"], "titre": "Coût par équipement"}})
    if len(j):
        lj = j.groupby("Code_Parc").agg(Jours=("ID_Activite", "size"), Utilisation=("Utilisation", "sum"),
                                        Carburant_théorique_L=("Conso théorique (L)", "sum"),
                                        Prestations_F=("Montant facturable (F)", "sum")).reset_index()
        lj.insert(1, "Désignation", lj["Code_Parc"].map(d["equip"]))
        f.append({"nom": "Logistique par engin", "df": lj.sort_values("Prestations_F", ascending=False),
                  "graphe": {"type": "barres", "cat": "Code_Parc", "vals": ["Prestations_F"], "titre": "Prestations imputées"}})
    f.append({"nom": "Flux", "df": d["entonnoir"], "graphe": {"type": "barres", "cat": "Étape", "vals": ["Nombre"],
                                                             "titre": "Du besoin à la livraison"}})
    return GX.excel(f)
