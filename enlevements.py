"""Logistique : enlèvement chez les fournisseurs des marchandises des bons de commande validés.

Circuit : BC validé → la logistique va chercher la marchandise (enlèvement total, ou partiel article par article)
→ le magasin du chantier réceptionne (onglet Magasin / Réception BL). Chaque passage est tracé dans ENLEVEMENTS
(une ligne par article : quantité enlevée, véhicule, chauffeur, n° de bon d'enlèvement).

Statut d'un bon : À enlever › Partiellement enlevé › Enlevé (en attente de réception) › Réceptionné.
Une quantité déjà réceptionnée au magasin (livraison directe du fournisseur) compte comme enlevée.
"""
from __future__ import annotations

from datetime import date

import pandas as pd
import streamlit as st

import graphs
from logic import as_text, fmt_date, fmt_montant, maintenant, montant_ligne, nouvel_id, to_date, to_num
from schema import LIGNE_BC_RETIREE

STATUTS = ["À enlever", "Partiellement enlevé", "Enlevé", "Réceptionné"]
ICONES = {"À enlever": "⏳ À enlever", "Partiellement enlevé": "🟠 Partiellement enlevé", "Enlevé": "🚚 Enlevé",
          "Réceptionné": "✅ Réceptionné"}
PARAM_DELAI = "Logistique : délai d'enlèvement (jours)"


# =========================================================================== calculs
def donnees(ctx) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """(bons, lignes, enlèvements) des BC validés — calculés une fois par version des données."""
    from logic import version_tables
    bc, li, en = _donnees(version_tables(ctx, "BC", "BC_LIGNES", "ENLEVEMENTS"), ctx)
    return bc.copy(), li.copy(), en.copy()


@st.cache_resource(show_spinner=False, max_entries=2)
def _donnees(version, _ctx) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    ctx = _ctx
    bc = ctx.load("BC")
    bc = bc.loc[bc["Statut"].map(as_text) == "Validé"].copy()
    li = ctx.load("BC_LIGNES")
    li = li.loc[li["ID_BC"].map(as_text).isin(set(bc["ID_BC"].map(as_text)))
                & (li["Statut livraison"].map(as_text) != LIGNE_BC_RETIREE)].copy()
    en = ctx.load("ENLEVEMENTS")
    en = en.loc[en["Statut"].map(as_text) != "Annulé"].copy()
    enl = en.assign(q=en["Qté enlevée"].map(to_num)).groupby(en["ID_LigneBC"].map(as_text))["q"].sum() \
        if len(en) else pd.Series(dtype=float)
    li["_l"] = li["ID_LigneBC"].map(as_text)
    li["Commandé"] = li["Quantité"].map(to_num).astype(float)
    li["Réceptionné"] = li["Qté livrée"].map(to_num).astype(float)
    li["Enlevé"] = li["_l"].map(enl).fillna(0.0).astype(float)
    li["Pris"] = li[["Enlevé", "Réceptionné"]].max(axis=1).clip(upper=li["Commandé"])
    li["Reste"] = (li["Commandé"] - li["Pris"]).clip(lower=0).round(3)
    pu = [montant_ligne(1, p, r) for p, r in zip(li["Prix unitaire HT"], li["Remise %"])] if len(li) else []
    li["PU"] = pu
    li["Reste HT"] = li["Reste"] * li["PU"]

    def statut(g):
        if (g["Réceptionné"] >= g["Commandé"] - 1e-9).all():
            return "Réceptionné"
        if (g["Reste"] <= 1e-9).all():
            return "Enlevé"
        if (g["Pris"] > 0).any():
            return "Partiellement enlevé"
        return "À enlever"
    bc["_id"] = bc["ID_BC"].map(as_text)
    grp = {k: g for k, g in li.groupby(li["ID_BC"].map(as_text))}
    bc["Statut enlèvement"] = [statut(grp[i]) if i in grp else "Réceptionné" for i in bc["_id"]]
    bc["Articles"] = [len(grp[i]) if i in grp else 0 for i in bc["_id"]]
    bc["Articles pris"] = [int((grp[i]["Reste"] <= 1e-9).sum()) if i in grp else 0 for i in bc["_id"]]
    bc["Progression"] = [(grp[i]["Pris"].sum() / grp[i]["Commandé"].sum()) if i in grp and grp[i]["Commandé"].sum()
                         else 1.0 for i in bc["_id"]]
    bc["Reste HT"] = [float(grp[i]["Reste HT"].sum()) if i in grp else 0.0 for i in bc["_id"]]
    ref = [to_date(v) or to_date(d) for v, d in zip(bc["Date validation"], bc["Date BC"])]
    bc["Validé depuis (j)"] = [(date.today() - d).days if d else None for d in ref]
    dern = en.assign(d=en["Date"].map(to_date)).groupby(en["ID_BC"].map(as_text))["d"].max() if len(en) else {}
    bc["Dernier enlèvement"] = bc["_id"].map(dern) if len(en) else None
    return bc, li, en


def nb_a_enlever(ctx) -> tuple[int, int]:
    """(bons à enlever ou partiels, dont en retard)."""
    import achats
    bc, _, _ = donnees(ctx)
    if not len(bc):
        return 0, 0
    delai = to_num(achats.params(ctx).get(PARAM_DELAI)) or 7
    ouverts = bc.loc[bc["Statut enlèvement"].isin(["À enlever", "Partiellement enlevé"])]
    retard = ouverts.loc[(ouverts["Statut enlèvement"] == "À enlever") & (ouverts["Validé depuis (j)"] > delai)]
    return len(ouverts), len(retard)


# =========================================================================== écran
def vue_bons(ctx):
    import achats
    from schema import ROLES_LOG
    peut = ctx.user.get("Rôle") in ROLES_LOG
    noms = ctx.refs()["chantiers"]
    bc, li, en = donnees(ctx)
    if st.session_state.get("enl-msg"):
        st.success(st.session_state.pop("enl-msg"))
    if not len(bc):
        st.info("Aucun bon de commande validé pour l'instant.")
        return
    delai = to_num(achats.params(ctx).get(PARAM_DELAI)) or 7
    n = bc["Statut enlèvement"].value_counts()
    ouverts = bc.loc[bc["Statut enlèvement"].isin(["À enlever", "Partiellement enlevé"])]
    retard = ouverts.loc[(ouverts["Statut enlèvement"] == "À enlever") & (ouverts["Validé depuis (j)"] > delai)]
    graphs.kpis([
        {"label": "⏳ À enlever", "valeur": str(int(n.get("À enlever", 0))), "aide": "BC validés, rien d'enlevé"},
        {"label": "🟠 Partiellement enlevés", "valeur": str(int(n.get("Partiellement enlevé", 0)))},
        {"label": "🚚 Enlevés, à réceptionner", "valeur": str(int(n.get("Enlevé", 0))),
         "aide": "Tout est enlevé ; le magasin du chantier n'a pas encore tout réceptionné"},
        {"label": "Reste à enlever", "valeur": f"{fmt_montant(ouverts['Reste HT'].sum())} F",
         "aide": "Valeur HT des quantités pas encore enlevées"}], par_ligne=4)
    if len(retard):
        st.warning(f"⚠️ **{len(retard)} bon(s) validé(s) depuis plus de {delai:g} jours sans aucun enlèvement** : "
                   + ", ".join(retard.sort_values("Validé depuis (j)", ascending=False)["N° BC"].map(as_text).head(8)))

    c1, c2, c3 = st.columns([2.2, 1.6, 1.6])
    sts = c1.pills("Statut", STATUTS, selection_mode="multi", default=["À enlever", "Partiellement enlevé"],
                   format_func=ICONES.get, key="enl-st", label_visibility="collapsed")
    fo = c2.multiselect("Fournisseur", sorted(set(bc["Fournisseur"].map(as_text)) - {""}), key="enl-fo",
                        placeholder="Tous les fournisseurs", label_visibility="collapsed")
    q = c3.text_input("Recherche", key="enl-q", placeholder="N° BC, chantier, article…",
                      label_visibility="collapsed")
    f = bc
    if sts:
        f = f.loc[f["Statut enlèvement"].isin(sts)]
    if fo:
        f = f.loc[f["Fournisseur"].map(as_text).isin(fo)]
    if q.strip():
        s = q.strip().lower()
        arts = li.groupby(li["ID_BC"].map(as_text))["Désignation"].apply(lambda x: " ".join(map(as_text, x)).lower())
        f = f.loc[[s in f"{as_text(a)} {as_text(b)} {noms.get(as_text(c), as_text(c))} {arts.get(i, '')}".lower()
                   for a, b, c, i in zip(f["N° BC"], f["Fournisseur"], f["Chantier"], f["_id"])]]
    f = f.sort_values(["Validé depuis (j)"], ascending=False)
    if not len(f):
        st.info("Aucun bon pour ces filtres.")
        _historique(ctx, bc, en, peut)
        return
    v = st.session_state.get("enl-v", 0)
    t = pd.DataFrame({"✓": False, "N° BC": f["N° BC"].map(as_text),
                      "Statut": f["Statut enlèvement"].map(ICONES),
                      "Fournisseur": f["Fournisseur"].map(as_text),
                      "Chantier": f["Chantier"].map(lambda c: noms.get(as_text(c), as_text(c))),
                      "Articles": [f"{a} / {b}" for a, b in zip(f["Articles pris"], f["Articles"])],
                      "Progression": f["Progression"].astype(float),
                      "Reste HT": f["Reste HT"].round(0),
                      "Validé depuis": [f"{int(x)} j" + (" ⚠️" if s == "À enlever" and x > delai else "")
                                        if pd.notna(x) else "" for x, s in zip(f["Validé depuis (j)"],
                                                                               f["Statut enlèvement"])],
                      "Dernier enlèvement": f["Dernier enlèvement"].map(lambda d: fmt_date(d) if pd.notna(d) and d
                                                                        else ""),
                      "_id": f["_id"]})
    ed = st.data_editor(t, hide_index=True, width="stretch", key=f"enl-ed-{v}",
                        height=min(38 * (len(t) + 1) + 3, 460),
                        disabled=[c for c in t.columns if c != "✓"] if peut else True,
                        column_config={"_id": None, "✓": st.column_config.CheckboxColumn(width="small"),
                                       "Progression": st.column_config.ProgressColumn(
                                           "Enlevé", format="percent", min_value=0, max_value=1),
                                       "Reste HT": st.column_config.NumberColumn(format="localized")})
    choisis = ed.loc[ed["✓"], "_id"].tolist()
    if peut:
        if choisis:
            _enlever(ctx, bc, li, choisis, v)
        else:
            st.caption("Cochez un ou plusieurs bons pour enregistrer un enlèvement (total ou partiel).")
    _detail(ctx, f, li, en)
    _historique(ctx, bc, en, peut)


def _vehicules(ctx) -> list[str]:
    import logistique
    try:
        p = logistique.parc(ctx)
    except Exception:  # noqa: BLE001
        return []
    if not len(p):
        return []
    return [f"{c} · {e}" for c, e in zip(p["Code_Parc"], p["Équipement"])]


def _enlever(ctx, bc: pd.DataFrame, li: pd.DataFrame, choisis: list[str], v: int):
    sel = li.loc[li["ID_BC"].map(as_text).isin(choisis) & (li["Reste"] > 1e-9)].copy()
    nums = ", ".join(bc.loc[bc["_id"].isin(choisis), "N° BC"].map(as_text))
    with st.container(border=True, key="carte-enlevement"):
        st.markdown(f"**🚚 Enlèvement — {len(choisis)} bon(s) : {nums}**")
        if not len(sel):
            st.info("Tout est déjà enlevé ou réceptionné pour ce(s) bon(s).")
            return
        mode = st.segmented_control("Mode", ["✅ Tout enlever", "✂️ Partiel (article par article)"],
                                    default="✅ Tout enlever", key=f"enl-mode-{v}", label_visibility="collapsed")
        c1, c2, c3 = st.columns(3)
        jour = c1.date_input("Date", value=date.today(), max_value=date.today(), format="DD/MM/YYYY",
                             key=f"enl-date-{v}")
        veh = c2.selectbox("Véhicule", _vehicules(ctx), index=None, accept_new_options=True, key=f"enl-veh-{v}",
                           placeholder="camion, pick-up… (ou taper)")
        chauf = c3.text_input("Chauffeur", key=f"enl-ch-{v}")
        c4, c5 = st.columns([1, 2])
        num = c4.text_input("N° bon d'enlèvement", key=f"enl-num-{v}",
                            placeholder=f"ENL-{date.today():%Y%m%d}-…", help="Facultatif : numéro attribué sinon")
        obs = c5.text_input("Observation", key=f"enl-obs-{v}", placeholder="colis abîmé, manquant chez le fournisseur…")
        t = pd.DataFrame({"Enlever": True, "N° BC": sel["N° BC"].map(as_text),
                          "Article": (sel["Désignation"].map(as_text) + " " + sel["Référence"].map(as_text)).str.strip(),
                          "Unité": sel["Unité"].map(as_text), "Commandé": sel["Commandé"],
                          "Déjà pris": sel["Pris"], "Reste": sel["Reste"], "Qté enlevée": sel["Reste"],
                          "_l": sel["_l"]})
        if mode == "✂️ Partiel (article par article)":
            st.caption("Décochez ce qui n'est pas enlevé ; pour un enlèvement partiel d'un article, corrigez la "
                       "quantité. Le reste reste à enlever sur le bon.")
            ed = st.data_editor(t, hide_index=True, width="stretch", key=f"enl-l-{v}",
                                height=min(38 * (len(t) + 1) + 3, 420),
                                disabled=["N° BC", "Article", "Unité", "Commandé", "Déjà pris", "Reste"],
                                column_config={"_l": None, "Enlever": st.column_config.CheckboxColumn(width="small"),
                                               "Commandé": st.column_config.NumberColumn(format="%g"),
                                               "Déjà pris": st.column_config.NumberColumn(format="%g"),
                                               "Reste": st.column_config.NumberColumn(format="%g"),
                                               "Qté enlevée": st.column_config.NumberColumn(min_value=0, format="%g")})
        else:
            ed = t
            st.caption(f"{len(t)} article(s) enlevé(s) en totalité (reste de chaque ligne).")
        ed = ed.assign(q=[to_num(x) if e else 0.0 for x, e in zip(ed["Qté enlevée"], ed["Enlever"])])
        trop = ed.loc[ed["q"] > ed["Reste"] + 1e-9]
        if len(trop):
            st.error("Quantité supérieure au reste à enlever : " + ", ".join(trop["Article"].head(5)))
        ok = ed.loc[ed["q"] > 0]
        if st.button(f"Valider l'enlèvement ({len(ok)} article(s))", type="primary", key=f"enl-go-{v}",
                     disabled=not len(ok) or bool(len(trop))):
            num = num.strip() or f"ENL-{jour:%Y%m%d}-{nouvel_id(4).upper()}"
            info = sel.set_index("_l")
            lignes = []
            for r in ok.to_dict("records"):
                s = info.loc[r["_l"]]
                lignes.append({"ID_Enlevement": nouvel_id(10), "N° bon enlèvement": num, "Date": jour.isoformat(),
                               "ID_BC": as_text(s["ID_BC"]), "N° BC": as_text(s["N° BC"]), "ID_LigneBC": r["_l"],
                               "Code Article": as_text(s["Code Article"]), "Désignation": as_text(s["Désignation"]),
                               "Référence": as_text(s["Référence"]), "Unité": as_text(s["Unité"]),
                               "Qté commandée": float(s["Commandé"]), "Qté enlevée": float(r["q"]),
                               "Fournisseur": as_text(s["Fournisseur"]), "Chantier": as_text(s["Chantier"]),
                               "Véhicule": as_text(veh), "Chauffeur": chauf.strip(), "Observation": obs.strip(),
                               "Saisi par": ctx.user["Nom"], "Créé le": maintenant(), "Statut": "Valide"})
            ctx.get_store().append("ENLEVEMENTS", lignes)
            ctx.refresh()
            st.session_state["enl-v"] = v + 1
            st.session_state["enl-msg"] = (f"Enlèvement {num} enregistré : {len(lignes)} article(s) sur "
                                           f"{len({l['N° BC'] for l in lignes})} bon(s).")
            st.rerun()


def _detail(ctx, f: pd.DataFrame, li: pd.DataFrame, en: pd.DataFrame):
    with st.expander("🔎 Où en est un bon ? (détail article par article)"):
        ch = st.selectbox("Bon de commande", f["_id"].tolist(), index=None, key="enl-det",
                          format_func=lambda i: " · ".join(as_text(x) for x in f.loc[f["_id"] == i,
                                                           ["N° BC", "Fournisseur"]].iloc[0]),
                          placeholder="Choisir un BC…")
        if not ch:
            return
        l = li.loc[li["ID_BC"].map(as_text) == ch]
        st.dataframe(pd.DataFrame({
            "Article": (l["Désignation"].map(as_text) + " " + l["Référence"].map(as_text)).str.strip(),
            "Unité": l["Unité"], "Commandé": l["Commandé"], "Enlevé": l["Enlevé"], "Réceptionné": l["Réceptionné"],
            "Reste à enlever": l["Reste"],
            "État": ["✅ Réceptionné" if r >= c - 1e-9 else "🚚 Enlevé" if s <= 1e-9 else
                     "🟠 Partiel" if p > 0 else "⏳ À enlever"
                     for r, c, s, p in zip(l["Réceptionné"], l["Commandé"], l["Reste"], l["Pris"])]}),
            hide_index=True, width="stretch",
            column_config={c: st.column_config.NumberColumn(format="%g") for c in
                           ("Commandé", "Enlevé", "Réceptionné", "Reste à enlever")})
        h = en.loc[en["ID_BC"].map(as_text) == ch]
        if len(h):
            st.caption("Passages : " + " · ".join(
                f"{fmt_date(d)} {as_text(n)} ({as_text(vh) or 'véhicule ?'})" for d, n, vh in
                h.drop_duplicates("N° bon enlèvement")[["Date", "N° bon enlèvement", "Véhicule"]].itertuples(index=False)))


def _historique(ctx, bc: pd.DataFrame, en: pd.DataFrame, peut: bool):
    tout = ctx.load("ENLEVEMENTS")
    if not len(tout):
        return
    with st.expander(f"🗂️ Historique des enlèvements ({tout['N° bon enlèvement'].nunique()} bon(s) d'enlèvement)"):
        g = (tout.assign(q=tout["Qté enlevée"].map(to_num), d=tout["Date"].map(to_date))
             .groupby("N° bon enlèvement")
             .agg(Date=("d", "max"), BC=("N° BC", lambda x: ", ".join(sorted(set(map(as_text, x))))),
                  Articles=("ID_Enlevement", "size"), Véhicule=("Véhicule", "first"), Chauffeur=("Chauffeur", "first"),
                  Par=("Saisi par", "first"), Statut=("Statut", "first"))
             .reset_index().sort_values("Date", ascending=False))
        g["Date"] = g["Date"].map(fmt_date)
        st.dataframe(g, hide_index=True, width="stretch", height=min(38 * (len(g) + 1) + 3, 360))
        if peut:
            a, b = st.columns([2, 1])
            num = a.selectbox("Annuler un bon d'enlèvement saisi par erreur", g.loc[g["Statut"] != "Annulé",
                              "N° bon enlèvement"].tolist(), index=None, key="enl-annul", placeholder="N° de bon…")
            if b.button("Annuler ce bon", key="enl-annul-go", disabled=not num):
                ids = tout.loc[tout["N° bon enlèvement"] == num, "ID_Enlevement"].map(as_text)
                ctx.get_store().update_many("ENLEVEMENTS", "ID_Enlevement", {i: {"Statut": "Annulé"} for i in ids})
                ctx.refresh()
                st.session_state["enl-msg"] = f"Bon d'enlèvement {num} annulé : les quantités sont de nouveau à enlever."
                st.rerun()
