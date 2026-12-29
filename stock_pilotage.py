"""Pilotage du stock : seuils de sécurité, état de chaque article, tableau de bord, réassort.

Seuils de sécurité (table SEUILS_STOCK) :
- une règle par FAMILLE d'articles, héritée automatiquement par tous ses articles, y compris ceux créés plus tard ;
- une EXCEPTION possible pour un article (elle remplace la règle de sa famille) ;
- une règle par DÉFAUT pour les articles sans famille ou d'une famille sans règle.
Deux modes :
- « Jours de couverture » : seuil = consommation moyenne par jour (90 derniers jours, dans CE magasin) × jours,
  jamais sous la quantité mini ; le seuil suit l'activité réelle de chaque magasin ;
- « Quantité fixe » : seuil = quantité mini (articles à faible rotation, pièces de sécurité).
Stock maximal (surstock) : consommation par jour × « Jours max ».
Statuts : 🔴 Rupture · 🟠 Sous le seuil · 🟢 Correct · 🔵 Surstock · ⚪ Dormant (aucune sortie en 90 jours).
"""
from __future__ import annotations

import math
from datetime import date, timedelta

import pandas as pd
import streamlit as st

import graphs
import magasin as MG
from logic import as_text, fmt_date, fmt_montant, maintenant, nouvel_id, to_date, to_num

MODES = ["Jours de couverture", "Quantité fixe"]
DEFAUT = {"Mode": "Jours de couverture", "Jours couverture": 15.0, "Quantité mini": 0.0, "Jours max": 90.0}
STATUTS = ["🔴 Rupture", "🟠 Sous le seuil", "🟢 Correct", "🔵 Surstock", "⚪ Dormant"]
COULEURS_STATUT = {"🔴 Rupture": "#d63c3c", "🟠 Sous le seuil": "#f2a600", "🟢 Correct": "#00b894",
                   "🔵 Surstock": "#257de0", "⚪ Dormant": "#b6b5ae"}
SANS_FAMILLE = "(sans famille)"
FENETRE = 90  # jours d'historique pour la consommation moyenne


# =========================================================================== règles
def _regle(r: dict) -> dict:
    mode = as_text(r.get("Mode")) or DEFAUT["Mode"]
    j = to_num(r.get("Jours couverture"))
    return {"Mode": mode if mode in MODES else DEFAUT["Mode"],
            "Jours couverture": j if j > 0 else DEFAUT["Jours couverture"],
            "Quantité mini": max(0.0, to_num(r.get("Quantité mini"))),
            "Jours max": to_num(r.get("Jours max")) if to_num(r.get("Jours max")) > 0 else DEFAUT["Jours max"]}


def regles(ctx) -> tuple[dict, dict, dict]:
    """(par famille, par code article, défaut)."""
    t = ctx.load("SEUILS_STOCK")
    fam, art, defaut = {}, {}, dict(DEFAUT)
    for r in t.to_dict("records"):
        p, k = as_text(r.get("Portée")), as_text(r.get("Clé"))
        if p == "Défaut":
            defaut = _regle(r)
        elif p == "Famille" and k:
            fam[k.upper()] = _regle(r)
        elif p == "Article" and k:
            art[k.upper()] = _regle(r)
    return fam, art, defaut


def familles(ctx) -> dict:
    """Code article → famille (catalogue)."""
    a = ctx.load("ARTICLES")
    return {as_text(c).upper(): as_text(f) or SANS_FAMILLE for c, f in zip(a["Code Article"], a["Famille"])}


# =========================================================================== état du stock
@st.cache_resource(show_spinner=False, max_entries=2)
def _etat(version, _ctx) -> pd.DataFrame:
    t = MG.stock(_ctx)
    m = MG.mouvements(_ctx)
    cols = list(t.columns) + ["Famille", "Conso / jour", "Seuil", "Stock max", "Couverture (j)", "Statut",
                              "À commander", "PU moyen", "Valeur (F)", "Règle", "Sorties 90 j"]
    if not len(t):
        return pd.DataFrame(columns=cols)
    t = t.copy()
    fam_art = familles(_ctx)
    fam, art, defaut = regles(_ctx)
    d0 = pd.Timestamp(date.today() - timedelta(days=FENETRE))
    so = m.loc[(m["Type"].map(as_text) == "Sortie") & (m["d"] >= d0)] if len(m) else m
    s90 = (so.groupby(["Magasin", "cle"])["q"].sum() * -1) if len(so) else pd.Series(dtype=float)
    t["Sorties 90 j"] = [float(s90.get((a, b), 0.0)) for a, b in zip(t["Magasin"], t["cle"])]
    t["Famille"] = [fam_art.get(as_text(c).upper(), SANS_FAMILLE) if as_text(c) else SANS_FAMILLE
                    for c in t["Code Article"]]
    t["Conso / jour"] = t["Sorties 90 j"] / FENETRE
    seuils, maxs, src = [], [], []
    for c, f, cj in zip(t["Code Article"], t["Famille"], t["Conso / jour"]):
        if as_text(c).upper() in art:
            r, s = art[as_text(c).upper()], "Article"
        elif f.upper() in fam:
            r, s = fam[f.upper()], f"Famille {f}"
        else:
            r, s = defaut, "Défaut"
        if r["Mode"] == "Quantité fixe":
            seuil = r["Quantité mini"]
        else:
            seuil = max(r["Quantité mini"], cj * r["Jours couverture"])
        seuils.append(float(math.ceil(seuil - 1e-9)) if seuil else 0.0)  # seuil en unités entières
        maxs.append(cj * r["Jours max"] if cj > 0 else None)
        src.append(s)
    t["Seuil"], t["Stock max"], t["Règle"] = seuils, maxs, src
    t["Couverture (j)"] = [round(s / cj, 0) if cj > 0 and s > 0 else None for s, cj in zip(t["Stock"], t["Conso / jour"])]

    def statut(s, se, mx, s90):
        if s <= 0:
            return "🔴 Rupture"
        if se and s < se:
            return "🟠 Sous le seuil"
        if s90 <= 0:
            return "⚪ Dormant"
        if mx and s > mx:
            return "🔵 Surstock"
        return "🟢 Correct"
    t["Statut"] = [statut(s, se, mx, s9) for s, se, mx, s9 in zip(t["Stock"], t["Seuil"], t["Stock max"],
                                                                 t["Sorties 90 j"])]
    # quantité à commander : remonter au double du seuil (ou au stock max s'il est plus bas), arrondi à l'unité
    cible = [min(2 * se, mx) if mx and mx > se else 2 * se for se, mx in zip(t["Seuil"], t["Stock max"])]
    t["À commander"] = [math.ceil(max(0.0, c - max(s, 0.0))) if st_ in ("🔴 Rupture", "🟠 Sous le seuil") else 0
                        for c, s, st_ in zip(cible, t["Stock"], t["Statut"])]
    pu = {}
    for c, d, r, u in zip(t["Code Article"], t["Désignation"], t["Référence"], t["Unité"]):
        k = (as_text(c), as_text(d), as_text(r), as_text(u))
        if k not in pu:
            pu[k] = MG._valeur_unitaire(_ctx, *k)
    t["PU moyen"] = [pu[(as_text(c), as_text(d), as_text(r), as_text(u))] for c, d, r, u in
                     zip(t["Code Article"], t["Désignation"], t["Référence"], t["Unité"])]
    t["Valeur (F)"] = (t["Stock"].clip(lower=0) * t["PU moyen"]).round(0)
    return t


def etat(ctx, magasin: str | None = None) -> pd.DataFrame:
    from logic import version_tables
    import prix
    t = _etat(version_tables(ctx, "STOCK_MOUVEMENTS", "SEUILS_STOCK", *prix.TABLES_PRIX), ctx)
    return t.loc[t["Magasin"] == magasin].copy() if magasin else t.copy()


def nb_a_traiter(ctx, magasin: str | None = None) -> int:
    t = etat(ctx, magasin)
    return int(t["Statut"].isin(["🔴 Rupture", "🟠 Sous le seuil"]).sum()) if len(t) else 0


# =========================================================================== délais d'approvisionnement
def delais_famille(ctx) -> pd.DataFrame:
    """Délai médian BC → première livraison, par famille (base des seuils proposés)."""
    li, lv = ctx.load("BC_LIGNES"), ctx.load("LIVRAISONS")
    if not len(li) or not len(lv):
        return pd.DataFrame(columns=["Famille", "Délai médian (j)", "Livraisons"])
    prem = lv.assign(d=lv["Date livraison"].map(to_date)).dropna(subset=["d"]).groupby("ID_LigneBC")["d"].min()
    x = li.assign(d0=li["Date BC"].map(to_date))
    x["d1"] = x["ID_LigneBC"].map(prem)
    x = x.dropna(subset=["d0", "d1"])
    if not len(x):
        return pd.DataFrame(columns=["Famille", "Délai médian (j)", "Livraisons"])
    x["délai"] = [(b - a).days for a, b in zip(x["d0"], x["d1"])]
    x = x.loc[x["délai"].between(0, 180)]
    fa = familles(ctx)
    x["Famille"] = x["Code Article"].map(lambda c: fa.get(as_text(c).upper(), SANS_FAMILLE))
    return (x.groupby("Famille").agg(**{"Délai médian (j)": ("délai", "median"), "Livraisons": ("délai", "size")})
            .reset_index())


def proposition(ctx) -> pd.DataFrame:
    """Règles proposées par famille : délai d'approvisionnement médian + 7 jours de marge (entre 7 et 60 jours)."""
    a = ctx.load("ARTICLES")
    fams = sorted({as_text(f) for f in a["Famille"]} - {""})
    dl = delais_famille(ctx).set_index("Famille")
    lignes = []
    for f in fams:
        d = float(dl["Délai médian (j)"].get(f)) if f in dl.index else None
        j = min(60, max(7, round((d or 8) + 7)))
        lignes.append({"Famille": f, "Mode": "Jours de couverture", "Jours couverture": float(j),
                       "Quantité mini": 1.0, "Jours max": float(max(60, 4 * j)),
                       "Base": (f"délai médian {d:.0f} j ({int(dl['Livraisons'][f])} livraisons) + 7 j"
                                if d is not None else "aucune livraison connue : 15 j par défaut")})
    return pd.DataFrame(lignes)


# =========================================================================== réglage des seuils
def vue_seuils(ctx, admin: bool):
    fam, art, defaut = regles(ctx)
    a = ctx.load("ARTICLES")
    fams = sorted({as_text(f) for f in a["Famille"]} - {""})
    st.caption("Une règle par **famille** s'applique à tous ses articles, **y compris les nouveaux** articles créés "
               "plus tard. Une **exception** par article remplace la règle de sa famille. « Jours de couverture » : "
               "seuil = consommation moyenne/jour du magasin (90 derniers jours) × jours, jamais sous la quantité "
               "mini. « Quantité fixe » : seuil = quantité mini (pièces à faible rotation).")
    if st.session_state.get("seuil-msg"):
        st.success(st.session_state.pop("seuil-msg"))
    v = st.session_state.get("seuil-v", 0)
    base = pd.DataFrame([{"Famille": f, "Mode": (fam.get(f.upper()) or defaut)["Mode"],
                          "Jours couverture": (fam.get(f.upper()) or defaut)["Jours couverture"],
                          "Quantité mini": (fam.get(f.upper()) or defaut)["Quantité mini"],
                          "Jours max": (fam.get(f.upper()) or defaut)["Jours max"],
                          "Règle propre": f.upper() in fam} for f in fams])
    prop = st.session_state.get("seuil-prop")
    if prop is not None and len(base):
        p = prop.set_index("Famille")
        for c in ("Mode", "Jours couverture", "Quantité mini", "Jours max"):
            base[c] = [p[c].get(f, x) for f, x in zip(base["Famille"], base[c])]
        base["Règle propre"] = True
        base["Base de la proposition"] = base["Famille"].map(p["Base"])
    graphs.section("Règles par famille")
    if admin:
        c1, c2 = st.columns(2)
        if c1.button("✨ Proposer des seuils (délais d'approvisionnement réels)", key="seuil-prop-go",
                     width="stretch", help="Pour chaque famille : délai médian entre le BC et la livraison, + 7 jours "
                                           "de marge. Rien n'est enregistré tant que vous ne cliquez pas sur "
                                           "Enregistrer."):
            st.session_state["seuil-prop"] = proposition(ctx)
            st.session_state["seuil-v"] = v + 1
            st.rerun()
        if prop is not None and c2.button("Annuler la proposition", key="seuil-prop-raz", width="stretch"):
            st.session_state.pop("seuil-prop", None)
            st.session_state["seuil-v"] = v + 1
            st.rerun()
    cfg = {"Famille": st.column_config.TextColumn(disabled=True),
           "Mode": st.column_config.SelectboxColumn(options=MODES, required=True),
           "Jours couverture": st.column_config.NumberColumn(min_value=1, max_value=365, format="%d j"),
           "Quantité mini": st.column_config.NumberColumn(min_value=0, format="%g"),
           "Jours max": st.column_config.NumberColumn("Stock max (jours)", min_value=1, max_value=730, format="%d j",
                                                      help="Au-delà : surstock"),
           "Règle propre": st.column_config.CheckboxColumn(help="Décoché : la famille suit la règle par défaut"),
           "Base de la proposition": st.column_config.TextColumn(disabled=True, width="large")}
    if not len(base):
        st.info("Aucune famille dans le catalogue (colonne Famille de ARTICLES).")
        ed_f = base
    else:
        ed_f = st.data_editor(base, hide_index=True, width="stretch", key=f"seuil-fam-{v}", column_config=cfg,
                              disabled=not admin, height=min(38 * (len(base) + 1) + 3, 520))
    graphs.section("Règle par défaut", "Articles sans famille, ou d'une famille sans règle propre.")
    dd = st.data_editor(pd.DataFrame([defaut]), hide_index=True, width="stretch", key=f"seuil-def-{v}",
                        column_config=cfg, disabled=not admin)
    graphs.section("Exceptions par article", "Un article précis qui ne suit pas la règle de sa famille.")
    t = ctx.load("ARTICLES")
    lib = {as_text(c).upper(): f"{as_text(c)} · {as_text(d)} {as_text(r)}".strip() for c, d, r in
           zip(t["Code Article"], t["Désignation"], t["Référence"]) if as_text(c)}
    ex = pd.DataFrame([{"Code Article": k, "Article": lib.get(k, k), **r} for k, r in art.items()],
                      columns=["Code Article", "Article", "Mode", "Jours couverture", "Quantité mini", "Jours max"])
    if admin:
        ajout = st.selectbox("Ajouter une exception", [k for k in lib if k not in art], index=None,
                             format_func=lib.get, key=f"seuil-add-{v}", placeholder="Choisir un article…")
        if ajout:
            ex = pd.concat([ex, pd.DataFrame([{"Code Article": ajout, "Article": lib[ajout], **defaut}])],
                           ignore_index=True)
    ed_a = st.data_editor(ex, hide_index=True, width="stretch", key=f"seuil-art-{v}-{len(ex)}",
                          column_config={**cfg, "Code Article": st.column_config.TextColumn(disabled=True),
                                         "Article": st.column_config.TextColumn(disabled=True, width="large")},
                          num_rows="dynamic" if admin else "fixed", disabled=not admin)
    if not admin:
        return
    if st.button("Enregistrer les seuils", type="primary", key="seuil-save"):
        lignes = []
        qui, quand = ctx.user["Nom"], maintenant()

        def ligne(portee, cle, r):
            return {"ID_Seuil": nouvel_id(8), "Portée": portee, "Clé": cle, "Mode": as_text(r["Mode"]) or DEFAUT["Mode"],
                    "Jours couverture": to_num(r["Jours couverture"]) or DEFAUT["Jours couverture"],
                    "Quantité mini": to_num(r["Quantité mini"]), "Jours max": to_num(r["Jours max"]) or DEFAUT["Jours max"],
                    "Modifié le": quand, "Modifié par": qui}
        lignes.append(ligne("Défaut", "", dd.iloc[0]))
        for r in ed_f.to_dict("records"):
            if r.get("Règle propre"):
                lignes.append(ligne("Famille", r["Famille"], r))
        for r in ed_a.to_dict("records"):
            if as_text(r.get("Code Article")):
                lignes.append(ligne("Article", as_text(r["Code Article"]).upper(), r))
        ctx.get_store().rewrite("SEUILS_STOCK", pd.DataFrame(lignes))
        ctx.refresh()
        st.session_state.pop("seuil-prop", None)
        st.session_state["seuil-v"] = v + 1
        st.session_state["seuil-msg"] = (f"Seuils enregistrés : {sum(1 for x in lignes if x['Portée'] == 'Famille')} "
                                         f"famille(s), {sum(1 for x in lignes if x['Portée'] == 'Article')} exception(s).")
        st.rerun()


# =========================================================================== tableau de bord
def _sorties_valorisees(ctx, mags: list[str] | None, fam_sel: list[str] | None) -> pd.DataFrame:
    m = MG.mouvements(ctx)
    if not len(m):
        return m
    so = m.loc[(m["Type"].map(as_text) == "Sortie") & m["d"].notna()].copy()
    if mags:
        so = so.loc[so["Magasin"].isin(mags)]
    fa = familles(ctx)
    so["Famille"] = so["Code Article"].map(lambda c: fa.get(as_text(c).upper(), SANS_FAMILLE) if as_text(c)
                                           else SANS_FAMILLE)
    if fam_sel:
        so = so.loc[so["Famille"].isin(fam_sel)]
    # numérique même sur un tableau vide (pandas 3 : .map sur vide renvoie du texte)
    pu = pd.to_numeric(so["Valeur unitaire"].map(to_num), errors="coerce").fillna(0.0).astype(float)
    manque = pu <= 0
    if manque.any():
        cache = {}
        vals = []
        for c, d, r, u in zip(*(so.loc[manque, k] for k in ("Code Article", "Désignation", "Référence", "Unité"))):
            k = (as_text(c), as_text(d), as_text(r), as_text(u))
            if k not in cache:
                cache[k] = MG._valeur_unitaire(ctx, *k)
            vals.append(cache[k])
        pu.loc[manque] = vals
    so["Quantité sortie"] = -pd.to_numeric(so["q"], errors="coerce").fillna(0.0).astype(float)
    so["Valeur (F)"] = so["Quantité sortie"] * pu
    so["mois"] = so["d"].dt.strftime("%Y-%m")
    return so


def tableau_de_bord(ctx, magasin: str | None = None):
    """Vue globale du stock (tous magasins, ou un seul pour le magasinier)."""
    noms = ctx.refs()["chantiers"]
    t = etat(ctx, magasin)
    if not len(t):
        st.info("Aucun mouvement de stock pour l'instant : les magasiniers commencent par l'inventaire de départ.")
        return
    c1, c2 = st.columns(2)
    if magasin:
        mags = [magasin]
    else:
        tous = sorted(set(t["Magasin"]))
        mags = c1.multiselect("Magasins", tous, format_func=lambda c: noms.get(c, c), key="tdb-mag",
                              placeholder="Tous les magasins")
    fams = sorted(set(t["Famille"]))
    fam_sel = (c2 if not magasin else c1).multiselect("Familles", fams, key=f"tdb-fam-{magasin or ''}",
                                                       placeholder="Toutes les familles")
    v = t
    if mags and not magasin:
        v = v.loc[v["Magasin"].isin(mags)]
    if fam_sel:
        v = v.loc[v["Famille"].isin(fam_sel)]
    so = _sorties_valorisees(ctx, mags or None, fam_sel or None)
    d12 = pd.Timestamp(date.today().replace(day=1) - timedelta(days=330)).replace(day=1)
    so12 = so.loc[so["d"] >= d12] if len(so) else so
    mens = (so12.groupby("mois", as_index=False)["Valeur (F)"].sum() if len(so12)
            else pd.DataFrame(columns=["mois", "Valeur (F)"]))
    en_stock = v.loc[v["Stock"] > 0]
    dormant = v.loc[v["Statut"] == "⚪ Dormant", "Valeur (F)"].sum()
    conso_an = so.loc[so["d"] >= pd.Timestamp(date.today() - timedelta(days=365)), "Valeur (F)"].sum() if len(so) else 0
    valeur = v["Valeur (F)"].sum()
    rot = conso_an / valeur if valeur else None
    cov = en_stock["Couverture (j)"].dropna()
    tr = 0
    m = MG.mouvements(ctx)
    if len(m):
        x = m.loc[(m["Type"].map(as_text) == "Sortie transfert") & (m["Statut"].map(as_text) == "En transit")]
        if mags:
            x = x.loc[x["Magasin"].isin(mags) | x["Magasin lié"].map(as_text).isin(mags)]
        tr = x["ID_Transfert"].nunique()
    n_rup = int((v["Statut"] == "🔴 Rupture").sum())
    n_bas = int((v["Statut"] == "🟠 Sous le seuil").sum())
    try:
        import valorisation
        vs = valorisation.synthese(valorisation.tableau(ctx, magasin))
    except Exception:  # noqa: BLE001
        vs = {}
    graphs.kpis([
        {"label": "Valeur du stock (prix réels)", "valeur": f"{fmt_montant(valeur)} F",
         "aide": (f"sur {vs['couv']:.0f} % des articles · complète estimée {fmt_montant(vs['v'])} F" if vs
                  else "Quantité en stock × prix moyen d'achat")},
        {"label": "Articles en stock", "valeur": f"{len(en_stock)}", "aide": f"{len(v)} articles suivis"},
        {"label": "🔴 Ruptures", "valeur": f"{n_rup}", "aide": "Stock à zéro (ou négatif)"},
        {"label": "🟠 Sous le seuil", "valeur": f"{n_bas}", "aide": "Stock positif mais sous le seuil de sécurité"},
        {"label": "Consommation 12 mois", "valeur": f"{fmt_montant(conso_an)} F",
         "serie": mens["Valeur (F)"].tolist() if len(mens) else None, "neutre": True},
        {"label": "Rotation", "valeur": (f"{rot:.1f}".replace(".", ",") + " / an") if rot else "–",
         "aide": "Consommation des 12 derniers mois / valeur du stock : combien de fois le stock « tourne » par an"},
        {"label": "⚪ Stock dormant", "valeur": f"{fmt_montant(dormant)} F",
         "aide": "Valeur des articles sans aucune sortie depuis 90 jours"},
        {"label": "Couverture médiane", "valeur": f"{cov.median():.0f} j" if len(cov) else "–",
         "aide": "Nombre de jours que le stock tient au rythme de consommation actuel (médiane des articles)"}],
        par_ligne=4, mois_en_cours=True)
    if tr:
        st.caption(f"🔁 {tr} transfert(s) entre magasins en cours.")

    _a_traiter(ctx, v, magasin)

    graphs.section("État du stock")
    a, b = st.columns(2)
    with a:
        rs = v.assign(Statut=v["Statut"].str[2:]).groupby("Statut", as_index=False).size() \
            .rename(columns={"size": "Articles"})
        graphs.repartition(rs, "Statut", "Articles", "Articles par statut", f"tdb-st-{magasin}",
                           ordre=[x[2:] for x in STATUTS], couleurs={k[2:]: c for k, c in COULEURS_STATUT.items()})
    with b:
        vf = v.groupby("Famille", as_index=False)["Valeur (F)"].sum()
        graphs.repartition(vf, "Famille", "Valeur (F)", "Valeur du stock par famille", f"tdb-vf-{magasin}", unite="F")
    a, b = st.columns(2)
    with a:
        if not magasin:
            vm = v.assign(Magasin=v["Magasin"].map(lambda c: noms.get(c, c))).groupby("Magasin", as_index=False)[
                "Valeur (F)"].sum()
            graphs.barres(vm, "Magasin", "Valeur (F)", "Valeur du stock par magasin", f"tdb-vm-{magasin}", unite="F")
        else:
            cf = v.loc[v["Couverture (j)"].notna()].groupby("Famille", as_index=False)["Couverture (j)"].median()
            graphs.barres(cf, "Famille", "Couverture (j)", "Couverture médiane par famille (jours)",
                          f"tdb-cf-{magasin}", unite="j")
    with b:
        complets = mens.loc[mens["mois"] < date.today().strftime("%Y-%m")] if len(mens) else mens
        if len(complets):
            graphs.courbe(complets.rename(columns={"mois": "Mois"}), "Mois", "Valeur (F)",
                          "Consommation par mois (valeur des sorties, mois complets)", f"tdb-cm-{magasin}", unite="F")
    graphs.section("Consommations (12 derniers mois)")
    a, b = st.columns(2)
    if len(so12):
        with a:
            ta = so12.assign(Article=(so12["Désignation"].map(as_text) + " " + so12["Référence"].map(as_text))
                             .str.strip().str[:40]).groupby("Article", as_index=False)["Valeur (F)"].sum()
            graphs.barres(ta, "Article", "Valeur (F)", "Articles les plus consommés", f"tdb-ta-{magasin}", unite="F",
                          top=10)
        with b:
            pc = ctx.load("PARC")
            des = {as_text(c).upper(): as_text(d) for c, d in zip(pc["Code_Parc"], pc["Désignation engin"])}
            te = so12.loc[so12["Code_Parc"].map(as_text) != ""]
            te = te.assign(Engin=te["Code_Parc"].map(lambda c: f"{as_text(c)} · {des.get(as_text(c).upper(), '')}"
                                                     .strip(" ·")[:34])).groupby("Engin", as_index=False)[
                "Valeur (F)"].sum()
            graphs.barres(te, "Engin", "Valeur (F)", "Engins qui consomment le plus", f"tdb-te-{magasin}", unite="F",
                          top=10)
        if not magasin:
            cf = v.loc[v["Couverture (j)"].notna()].groupby("Famille", as_index=False)["Couverture (j)"].median()
            graphs.barres(cf, "Famille", "Couverture (j)", "Couverture médiane par famille (jours)",
                          f"tdb-cf2-{magasin}", unite="j")
    else:
        st.caption("Aucune sortie sur les 12 derniers mois.")
    _exports(ctx, v, so12, mens, magasin, mags, fam_sel,
             {"valeur": valeur, "en_stock": len(en_stock), "rup": n_rup, "bas": n_bas, "conso": conso_an, "rot": rot,
              "dormant": dormant, "cov": cov.median() if len(cov) else None})


def _a_traiter(ctx, v: pd.DataFrame, magasin: str | None):
    noms = ctx.refs()["chantiers"]
    x = v.loc[v["Statut"].isin(["🔴 Rupture", "🟠 Sous le seuil"])].copy()
    graphs.section(f"À traiter : {len(x)} article(s) en rupture ou sous le seuil",
                   "Triés par urgence. Cochez les articles puis préparez une DA de réassort (quantités proposées : "
                   "de quoi remonter à deux fois le seuil).")
    if not len(x):
        st.success("Aucun article en rupture ni sous son seuil de sécurité. 👍")
        return
    x["_o"] = x["Statut"].map({"🔴 Rupture": 0, "🟠 Sous le seuil": 1})
    x["_c"] = x["Couverture (j)"].fillna(-1)
    x = x.sort_values(["_o", "Conso / jour", "_c"], ascending=[True, False, True])
    vv = st.session_state.get(f"tdb-at-v-{magasin}", 0)
    t = pd.DataFrame({"✓": False, "Statut": x["Statut"], "Magasin": x["Magasin"].map(lambda c: noms.get(c, c)),
                      "Article": (x["Désignation"].map(as_text) + " " + x["Référence"].map(as_text)).str.strip(),
                      "Famille": x["Famille"], "Stock": x["Stock"], "Seuil": x["Seuil"], "Unité": x["Unité"],
                      "Conso / mois": (x["Conso / jour"] * 30).round(1), "À commander": x["À commander"],
                      "Règle": x["Règle"], "_i": x.index})
    if magasin:
        t = t.drop(columns=["Magasin"])
    ed = st.data_editor(t, hide_index=True, width="stretch", key=f"tdb-at-{magasin}-{vv}",
                        height=min(38 * (len(t) + 1) + 3, 420),
                        disabled=[c for c in t.columns if c not in ("✓", "À commander")],
                        column_config={"_i": None, "✓": st.column_config.CheckboxColumn(width="small"),
                                       "Stock": st.column_config.NumberColumn(format="%g"),
                                       "Seuil": st.column_config.NumberColumn(format="%g"),
                                       "À commander": st.column_config.NumberColumn(min_value=0, format="%g")})
    sel = ed.loc[ed["✓"]]
    a, b = st.columns(2)
    import schema
    peut_da = ctx.user.get("Rôle") in schema.ROLES_DA
    if peut_da and a.button(f"🛒 Préparer une DA de réassort ({len(sel)} article(s))", type="primary",
                            disabled=not len(sel), key=f"tdb-da-{magasin}", width="stretch"):
        lignes = st.session_state.setdefault("lignes", [])
        mags = set()
        for r in sel.to_dict("records"):
            s = v.loc[r["_i"]]
            mags.add(s["Magasin"])
            lignes.append({"Code Article": as_text(s["Code Article"]), "Désignation": as_text(s["Désignation"]),
                           "Référence": as_text(s["Référence"]), "Code_Parc": "",
                           "Colisage": as_text(s["Unité"]) or "Unité", "Quantité": float(r["À commander"] or 1),
                           "Usage": f"Réassort stock {noms.get(s['Magasin'], s['Magasin'])} ({s['Statut'][2:]})"})
        if len(mags) == 1:
            st.session_state["da-ch"] = next(iter(mags))
        st.session_state[f"tdb-at-v-{magasin}"] = vv + 1
        st.session_state["tdb-da-msg"] = (f"{len(sel)} article(s) ajouté(s) à la DA en cours : ouvrez l'onglet "
                                          "« Nouvelle DA » pour vérifier et envoyer."
                                          + ("" if len(mags) == 1 else " Plusieurs magasins : choisissez le chantier "
                                                                         "de la DA."))
        st.rerun()
    if st.session_state.get("tdb-da-msg"):
        st.success(st.session_state.pop("tdb-da-msg"))

    def xls(sel=sel, t=t) -> bytes:
        import graphes_export as GX
        d = (sel if len(sel) else t).drop(columns=["✓", "_i"])
        return GX.excel([{"nom": "Réassort", "df": d}])
    b.download_button("⬇️ Liste de réassort (Excel)", xls, file_name=f"reassort_{date.today():%Y%m%d}.xlsx",
                      key=f"tdb-xls-{magasin}", width="stretch",
                      help="Les articles cochés, sinon toute la liste" + ("" if peut_da else
                                                                         " — à transmettre au demandeur de la DA"))


def _exports(ctx, v, so12, mens, magasin, mags, fam_sel, k):
    import achats
    noms = ctx.refs()["chantiers"]
    perimetre = (noms.get(magasin, magasin) if magasin else
                 (", ".join(noms.get(m, m) for m in mags) if mags else "tous les magasins"))
    if fam_sel:
        perimetre += " · familles : " + ", ".join(fam_sel)
    param = achats.params(ctx)

    def pdf_() -> bytes:
        import graphes_export as GX
        import pdf
        kp = [("Valeur du stock", f"{fmt_montant(k['valeur'])} F"), ("Articles en stock", str(k["en_stock"])),
              ("Ruptures", str(k["rup"])), ("Sous le seuil", str(k["bas"])),
              ("Consommation 12 mois", f"{fmt_montant(k['conso'])} F"),
              ("Rotation", (f"{k['rot']:.1f}".replace(".", ",") + " / an") if k["rot"] else "–"),
              ("Stock dormant", f"{fmt_montant(k['dormant'])} F"),
              ("Couverture médiane", f"{k['cov']:.0f} j" if k["cov"] is not None else "–")]
        g1 = []
        vf = v.groupby("Famille", as_index=False)["Valeur (F)"].sum()
        if len(vf):
            g1.append(GX.png_repartition(vf, "Famille", "Valeur (F)", "Valeur du stock par famille"))
        if not magasin:
            vm = v.assign(Magasin=v["Magasin"].map(lambda c: noms.get(c, c))).groupby("Magasin", as_index=False)[
                "Valeur (F)"].sum()
            if len(vm):
                g1.append(GX.png_barres(vm, "Magasin", "Valeur (F)", "Valeur du stock par magasin", "F"))
        g2 = []
        cm = mens.loc[mens["mois"] < date.today().strftime("%Y-%m")] if len(mens) else mens
        if len(cm):
            g2.append(GX.png_empile(cm.assign(S="Consommation"), "mois", "S", "Valeur (F)",
                                    "Consommation par mois (mois complets)", "F"))
        if len(so12):
            ta = so12.assign(Article=(so12["Désignation"].map(as_text) + " " + so12["Référence"].map(as_text))
                             .str.strip().str[:34]).groupby("Article", as_index=False)["Valeur (F)"].sum()
            g2.append(GX.png_barres(ta, "Article", "Valeur (F)", "Articles les plus consommés", "F", top=10))
        rs = v.assign(Statut=v["Statut"].str[2:]).groupby("Statut", as_index=False).size() \
            .rename(columns={"size": "Articles"})
        g0 = [GX.png_repartition(rs, "Statut", "Articles", "Articles par statut")] if len(rs) else []
        x = v.loc[v["Statut"].isin(["🔴 Rupture", "🟠 Sous le seuil"])]
        texte = ""
        if len(x):
            texte = "Articles à traiter (les 25 plus urgents) :\n" + "\n".join(
                f"• {s[2:]} — {as_text(d)} {as_text(r)} ({noms.get(m, m)}) : stock {fmt_montant(q, 1)} / seuil "
                f"{fmt_montant(se, 1)}, à commander {fmt_montant(c)}"
                for s, d, r, m, q, se, c in x.head(25)[["Statut", "Désignation", "Référence", "Magasin", "Stock",
                                                        "Seuil", "À commander"]].itertuples(index=False))
        return pdf.build_rapport_graphique("TABLEAU DE BORD DU STOCK",
                                           f"Périmètre : {perimetre} — situation au {date.today():%d/%m/%Y}", kp,
                                           [("État du stock", g0 + g1), ("Consommations", g2)], param, texte)

    def xls_() -> bytes:
        import graphes_export as GX
        d = v.assign(Magasin=v["Magasin"].map(lambda c: noms.get(c, c)))[
            ["Magasin", "Statut", "Famille", "Désignation", "Référence", "Unité", "Stock", "Seuil", "Stock max",
             "Couverture (j)", "Conso / jour", "À commander", "PU moyen", "Valeur (F)", "Règle", "Code Article"]]
        f = [{"nom": "Stock", "df": d.sort_values(["Magasin", "Famille", "Désignation"])}]
        vf = v.groupby("Famille", as_index=False)["Valeur (F)"].sum().sort_values("Valeur (F)", ascending=False)
        f.append({"nom": "Par famille", "df": vf, "graphe": {"type": "barres", "cat": "Famille", "vals": ["Valeur (F)"],
                                                              "titre": "Valeur du stock par famille"}})
        if len(mens):
            f.append({"nom": "Consommation mensuelle", "df": mens.rename(columns={"mois": "Mois"}).sort_values("Mois"),
                      "graphe": {"type": "colonnes", "cat": "Mois", "vals": ["Valeur (F)"],
                                 "titre": "Consommation par mois"}})
        x = d.loc[d["Statut"].isin(["🔴 Rupture", "🟠 Sous le seuil"])]
        f.append({"nom": "À traiter", "df": x})
        return GX.excel(f)
    graphs.section("Exporter")
    a, b = st.columns(2)
    a.download_button("📄 Tableau de bord (PDF)", pdf_, file_name=f"tableau_bord_stock_{date.today():%Y%m%d}.pdf",
                      mime="application/pdf", key=f"tdb-pdf-{magasin}", width="stretch")
    b.download_button("📊 Tableau de bord (Excel)", xls_, file_name=f"tableau_bord_stock_{date.today():%Y%m%d}.xlsx",
                      key=f"tdb-xlsx-{magasin}", width="stretch")
