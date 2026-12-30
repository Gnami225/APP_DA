"""Correction d'une ligne d'achat mal saisie (prix, unité, quantité, remise, désignation, référence), en base.

Toutes les lignes d'achat sont concernées : BC émis dans l'application (BC_LIGNES, totaux du BC recalculés) et BC
antérieurs importés (PRIX_HISTORIQUE). Une fois corrigé, le bon prix est repris partout : prix de référence, valeur du
stock, rapport direction, analyses, tarification, contrôle des BC. Chaque correction est tracée (CORRECTIONS_PRIX :
ancien et nouveau prix, motif, auteur, date) et peut être annulée."""
from __future__ import annotations

import pandas as pd
import streamlit as st

import prix
from logic import as_text, fmt_date, fmt_montant, maintenant, montant_ligne, nouvel_id, to_date, to_num, totaux, tva_ligne
from schema import LIGNE_BC_RETIREE

TABLE = "CORRECTIONS_PRIX"
ROLES = {"Admin", "Logistique"}
CHAMPS = ["Désignation", "Référence", "Unité", "Quantité", "PU HT", "Remise %"]  # ce qu'une correction peut changer
SRC_APP, SRC_HIST = "BC de l'application", "BC antérieur (historique)"
# colonnes qui identifient une ligne de l'historique (pas d'identifiant propre dans cette table)
CLE_HIST = ["Date", "N° BC", "Fournisseur", "Désignation", "Référence", "Unité", "Quantité", "PU HT"]


# =========================================================================== lignes d'achat
def lignes(ctx) -> pd.DataFrame:
    """Toutes les lignes d'achat (app + historique), avec le prix médian de l'article pour repérer les écarts."""
    out = []
    bc, bl = ctx.load("BC"), ctx.load("BC_LIGNES")
    if len(bl):
        actifs = bc.loc[bc["Statut"].map(as_text).isin({"Émis", "Validé"}), "ID_BC"].map(as_text)
        b = bl.loc[bl["ID_BC"].map(as_text).isin(set(actifs))
                   & (bl["Statut livraison"].map(as_text) != LIGNE_BC_RETIREE) & (bl["Quantité"].map(to_num) > 0)]
        out.append(pd.DataFrame({
            "Source": SRC_APP, "Ligne": b["ID_LigneBC"].map(as_text), "Date": b["Date BC"].map(to_date),
            "N° BC": b["N° BC"].map(as_text), "Fournisseur": b["Fournisseur"].map(as_text),
            "Chantier": b["Chantier"].map(as_text), "Désignation": b["Désignation"].map(as_text),
            "Référence": b["Référence"].map(as_text), "Unité": b["Unité"].map(as_text),
            "Quantité": b["Quantité"].map(to_num), "PU HT": b["Prix unitaire HT"].map(to_num),
            "Remise %": b["Remise %"].map(to_num)}))
    h = ctx.load("PRIX_HISTORIQUE")
    if len(h):
        out.append(pd.DataFrame({
            "Source": SRC_HIST, "Ligne": "", "Date": h["Date"].map(to_date), "N° BC": h["N° BC"].map(as_text),
            "Fournisseur": h["Fournisseur"].map(as_text), "Chantier": h["Chantier"].map(as_text),
            "Désignation": h["Désignation"].map(as_text), "Référence": h["Référence"].map(as_text),
            "Unité": h["Unité"].map(as_text), "Quantité": h["Quantité"].map(to_num),
            "PU HT": h["PU HT"].map(to_num).where(h["PU HT"].map(to_num) > 0, h["PU net HT"].map(to_num)),
            "Remise %": h["Remise %"].map(to_num),
            "_brut": h[CLE_HIST].to_dict("records")}))
    if not out:
        return pd.DataFrame()
    t = pd.concat(out, ignore_index=True)
    t["PU net"] = (t["PU HT"] * (1 - t["Remise %"] / 100)).round(2)
    t["_cle"] = [prix.cle_texte(d, r) + "|" + prix.unite(u) for d, r, u in zip(t["Désignation"], t["Référence"],
                                                                            t["Unité"])]
    med = t.loc[t["PU net"] > 0].groupby("_cle")["PU net"].agg(["median", "size", "min", "max"])
    t = t.join(med, on="_cle")
    t["Prix médian"] = t["median"].where(t["size"] >= 2)

    def ecart(r):
        if pd.isna(r["size"]) or r["size"] < 2 or r["PU net"] <= 0:
            return ""
        if r["size"] == 2:  # deux achats seulement : impossible de dire lequel est faux, les deux sont signalés
            return "⚠️ 2 prix très différents" if r["max"] > 2 * r["min"] else ""
        x = r["PU net"] / r["median"]
        return f"⚠️ ×{x:.1f}" if x > 2 else f"⚠️ ÷{1 / x:.1f}" if x < 0.5 else ""
    t["Écart"] = t.apply(ecart, axis=1)
    return t.drop(columns=["median", "size", "min", "max"])


# =========================================================================== écriture
def _avant(ligne: dict) -> dict:
    return {"Désignation": as_text(ligne["Désignation"]), "Référence": as_text(ligne["Référence"]),
            "Unité": as_text(ligne["Unité"]), "Quantité": float(ligne["Quantité"]), "PU HT": float(ligne["PU HT"]),
            "Remise %": float(ligne["Remise %"] or 0)}


def corriger(ctx, ligne: dict, nouv: dict, motif: str, annulation_de: str = "") -> str:
    """Applique la correction (dict des CHAMPS) dans la base et la journalise. Renvoie un message."""
    import json
    store = ctx.get_store()
    av = _avant(ligne)
    ap = {**av, **{k: v for k, v in nouv.items() if k in CHAMPS}}
    ap["Désignation"] = " ".join(as_text(ap["Désignation"]).upper().split())
    ap["Référence"] = " ".join(as_text(ap["Référence"]).upper().split())
    ap["Unité"] = as_text(ap["Unité"]).strip()
    if not ap["Désignation"] or not ap["Unité"] or ap["Quantité"] <= 0 or ap["PU HT"] <= 0:
        raise ValueError("Désignation, unité, quantité et prix sont obligatoires (quantité et prix > 0).")
    if not 0 <= ap["Remise %"] < 100:
        raise ValueError("La remise doit être comprise entre 0 et 100 %.")
    if ligne["Source"] == SRC_APP:
        _corriger_bc(ctx, ligne, ap)
        ref = ligne["Ligne"]
    else:
        ref = _corriger_historique(ctx, ligne, ap)
    if annulation_de:
        store.update(TABLE, "ID", annulation_de, {"Statut": "Annulée", "Annulée le": maintenant(),
                                                   "Annulée par": ctx.user.get("Nom", "")})
    else:
        store.append(TABLE, [{
            "ID": nouvel_id(), "Date": maintenant(), "Source": ligne["Source"], "Ligne": ref,
            "N° BC": ligne["N° BC"], "Date BC": fmt_date(ligne["Date"]), "Fournisseur": ligne["Fournisseur"],
            "Désignation": ap["Désignation"], "Référence": ap["Référence"], "Ancien PU": av["PU HT"],
            "Nouveau PU": ap["PU HT"], "Ancienne unité": av["Unité"], "Nouvelle unité": ap["Unité"],
            "Ancienne qté": av["Quantité"], "Nouvelle qté": ap["Quantité"],
            "Avant": json.dumps(av, ensure_ascii=False), "Après": json.dumps(ap, ensure_ascii=False),
            "Motif": motif.strip(), "Par": ctx.user.get("Nom", ""), "Statut": "Active"}])
    ctx.refresh(False)
    return f"{ap['Désignation']} (BC {ligne['N° BC'] or '—'}) : " + resume(av, ap)


def resume(av: dict, ap: dict) -> str:
    """« 10 Paquet × 12 000 F → 100 Unité × 1 200 F » (+ autres champs changés)."""
    fq = lambda q: f"{q:g}"
    txt = (f"{fq(av['Quantité'])} {av['Unité']} × {fmt_montant(av['PU HT'])} F → "
           f"{fq(ap['Quantité'])} {ap['Unité']} × {fmt_montant(ap['PU HT'])} F")
    autres = [f"{k.lower()} « {av[k] or '—'} » → « {ap[k] or '—'} »" for k in ("Désignation", "Référence")
              if as_text(av[k]) != as_text(ap[k])]
    if av["Remise %"] != ap["Remise %"]:
        autres.append(f"remise {av['Remise %']:g} % → {ap['Remise %']:g} %")
    return txt + (" · " + " · ".join(autres) if autres else "")


def _corriger_bc(ctx, ligne: dict, ap: dict):
    store = ctx.get_store()
    import achats
    bl = store.read("BC_LIGNES")
    x = bl.loc[bl["ID_LigneBC"].map(as_text) == ligne["Ligne"]]
    if not len(x):
        raise ValueError("Ligne de BC introuvable (supprimée entre-temps ?).")
    r = x.iloc[0].to_dict()
    livre = to_num(r.get("Qté livrée"))
    if livre and ap["Unité"] == as_text(r["Unité"]) and ap["Quantité"] < livre:
        raise ValueError(f"Quantité inférieure à la quantité déjà livrée ({livre:g} {ap['Unité']}).")
    r.update({"Désignation": ap["Désignation"], "Référence": ap["Référence"], "Unité": ap["Unité"],
              "Quantité": ap["Quantité"], "Prix unitaire HT": ap["PU HT"], "Remise %": ap["Remise %"]})
    maj = {k: r[k] for k in ("Désignation", "Référence", "Unité", "Quantité", "Prix unitaire HT", "Remise %")}
    if ap["Unité"] != as_text(x.iloc[0]["Unité"]) and livre:  # quantité livrée convertie dans la nouvelle unité
        maj["Qté livrée"] = round(livre * ap["Quantité"] / max(to_num(x.iloc[0]["Quantité"]), 1e-9), 3)
    maj.update({"Montant HT": montant_ligne(ap["Quantité"], ap["PU HT"], ap["Remise %"]),
                "Montant TVA": round(tva_ligne(r), 2)})
    store.update("BC_LIGNES", "ID_LigneBC", ligne["Ligne"], maj)
    # totaux du BC recalculés sur ses lignes actives
    id_bc = as_text(r["ID_BC"])
    bl = store.read("BC_LIGNES")
    g = bl.loc[(bl["ID_BC"].map(as_text) == id_bc) & (bl["Statut livraison"].map(as_text) != LIGNE_BC_RETIREE)
               & (bl["Quantité"].map(to_num) > 0)].to_dict("records")
    b = ctx.load("BC")
    b = b.loc[b["ID_BC"].map(as_text) == id_bc].iloc[0].to_dict()
    avec_tva = to_num(b.get("Montant TVA")) > 0  # un BC émis sans TVA le reste
    tot = totaux(g, to_num(achats.params(ctx).get("Taux TVA (%)")), appliquer_tva=avec_tva,
                 remise_globale=to_num(b.get("Remise globale %")))
    obs = as_text(b.get("Observations"))
    note = f"Ligne corrigée le {pd.Timestamp.now():%d/%m/%Y} ({ap['Désignation']})"
    store.update("BC", "ID_BC", id_bc, {
        "Total HT brut": tot["Total HT brut"], "Remise globale (F)": tot["Remise globale (F)"],
        "Total HT": tot["Total HT"], "Montant TVA": tot["Montant TVA"], "Total TTC": tot["Total TTC"],
        "Modifié le": maintenant(), "Modifié par": ctx.user.get("Nom", ""),
        "Observations": (obs + " · " if obs else "") + note})
    # quantités commandées des DA et statut de livraison du BC remis à jour
    try:
        if as_text(r.get("ID_Ligne_DA")):
            achats.maj_lignes_da(ctx, {as_text(r["ID_Ligne_DA"])})
        if as_text(b.get("Statut")) == "Validé":
            achats.maj_livraisons(ctx, {id_bc})
    except Exception:  # noqa: BLE001  la correction elle-même est faite ; les suivis se recalculent au prochain passage
        pass


def _corriger_historique(ctx, ligne: dict, ap: dict) -> str:
    """Historique : pas d'identifiant ; la ligne est retrouvée par ses valeurs, puis la table est réécrite."""
    store = ctx.get_store()
    h = store.read("PRIX_HISTORIQUE")
    brut = ligne["_brut"]
    masque = pd.Series(True, index=h.index)
    for c in CLE_HIST:
        if c in ("Quantité", "PU HT"):
            masque &= (h[c].map(to_num) - to_num(brut[c])).abs() < 1e-6
        else:
            masque &= h[c].map(as_text) == as_text(brut[c])
    if not masque.any():
        raise ValueError("Ligne de l'historique introuvable (modifiée entre-temps ?). Rechargez la page.")
    h.loc[masque, "Désignation"] = ap["Désignation"]
    h.loc[masque, "Référence"] = ap["Référence"]
    h.loc[masque, "Unité"] = ap["Unité"]
    h.loc[masque, "Quantité"] = ap["Quantité"]
    h.loc[masque, "PU HT"] = ap["PU HT"]
    h.loc[masque, "Remise %"] = ap["Remise %"]
    h.loc[masque, "PU net HT"] = round(ap["PU HT"] * (1 - ap["Remise %"] / 100), 2)
    store.rewrite("PRIX_HISTORIQUE", h)
    return f"{as_text(brut['N° BC'])} | {ap['Désignation']} | {fmt_date(to_date(brut['Date']))}"


# =========================================================================== écran
def vue(ctx):
    st.markdown("#### ✏️ Corriger une ligne d'achat")
    st.caption("Pour une ligne mal saisie sur un bon de commande, dans l'application ou avant elle (historique "
               "importé) : prix, unité, quantité, remise, désignation ou référence. La correction est faite dans la "
               "base : prix de référence, valeur du stock, rapports et analyses en tiennent compte aussitôt. Chaque "
               "correction est tracée et peut être annulée.")
    if ctx.user.get("Rôle") not in ROLES:
        st.info("Correction des lignes d'achat : Admin et Logistique.")
        return
    msg = st.session_state.pop("cp-msg", None)
    if msg:
        st.success(msg)
    t = lignes(ctx)
    if not len(t):
        st.info("Aucune ligne d'achat.")
        return
    c1, c2, c3 = st.columns([3, 2, 2])
    q = c1.text_input("Article", key="cp-q", placeholder="Désignation ou référence : ciment, HA 10, filtre…")
    nbc = c2.text_input("N° BC", key="cp-bc", placeholder="facultatif")
    seuls = c3.toggle("Seulement les prix suspects", key="cp-sus",
                      help="Prix plus de 2 fois au-dessus ou en dessous du prix médian du même article")
    x = t
    for mot in as_text(q).upper().split():
        x = x.loc[(x["Désignation"].str.upper().str.contains(mot, regex=False))
                  | (x["Référence"].str.upper().str.contains(mot, regex=False))]
    if nbc.strip():
        x = x.loc[x["N° BC"].str.upper().str.contains(nbc.strip().upper(), regex=False)]
    if seuls:
        x = x.loc[x["Écart"] != ""]
    if not (q.strip() or nbc.strip() or seuls):
        n_sus = int((t["Écart"] != "").sum())
        st.info(f"Recherchez l'article ou le BC à corriger. {n_sus} prix suspect(s) repéré(s) dans tous les achats."
                if n_sus else "Recherchez l'article ou le BC à corriger.")
        _journal(ctx)
        return
    x = x.sort_values("Date", ascending=False).head(300)
    if not len(x):
        st.warning("Aucune ligne d'achat ne correspond.")
        _journal(ctx)
        return
    v = pd.DataFrame({
        "Écart": x["Écart"], "Date": x["Date"].map(fmt_date), "N° BC": x["N° BC"], "Source": x["Source"],
        "Fournisseur": x["Fournisseur"], "Désignation": x["Désignation"], "Référence": x["Référence"],
        "Qté": x["Quantité"], "Unité": x["Unité"], "PU HT": x["PU HT"].map(fmt_montant),
        "Remise %": x["Remise %"].map(lambda r: f"{r:g}" if r else ""),
        "Prix médian": x["Prix médian"].map(lambda p: fmt_montant(p) if pd.notna(p) else "")})
    st.caption(f"{len(x)} ligne(s) · cliquez sur la ligne à corriger")
    sel = st.dataframe(v, hide_index=True, width="stretch", on_select="rerun", selection_mode="single-row",
                       key=f"cp-tab-{q}-{nbc}-{seuls}", filtres=False)
    rows = sel.selection.rows if sel else []
    if not rows:
        _journal(ctx)
        return
    ligne = x.iloc[rows[0]].to_dict()
    av = _avant(ligne)
    k = f"cp-{ligne['Source'][:6]}-{ligne['N° BC']}-{ligne['Ligne'] or rows[0]}"
    for c in CHAMPS:  # valeurs de départ = la ligne choisie
        st.session_state.setdefault(f"{k}-{c}", av[c])
    with st.container(border=True):
        st.markdown(f"**Corriger la ligne** · BC {ligne['N° BC'] or '—'} du {fmt_date(ligne['Date'])} · "
                    f"{ligne['Fournisseur'] or '—'} · {ligne['Source']}")
        a, b = st.columns([3, 2])
        a.text_input("Désignation", key=f"{k}-Désignation")
        b.text_input("Référence", key=f"{k}-Référence")
        a, b, c, d = st.columns(4)
        unites = sorted({as_text(u) for u in t["Unité"] if as_text(u)} | {av["Unité"]})
        a.selectbox("Unité", unites, key=f"{k}-Unité", accept_new_options=True)
        b.number_input("Quantité", min_value=0.0, step=1.0, format="%g", key=f"{k}-Quantité")
        c.number_input("Prix unitaire HT (F)", min_value=0.0, step=50.0, format="%.0f", key=f"{k}-PU HT")
        d.number_input("Remise %", min_value=0.0, max_value=99.9, step=1.0, format="%g", key=f"{k}-Remise %")

        with st.expander("🔁 Conversion d'unité (le montant payé ne change pas)"):
            st.caption("Ex. la ligne dit « 10 Paquet à 12 000 F » mais il faut « 100 Unité à 1 200 F » : "
                       "1 Paquet = 10 Unité.")
            e, f, g, h_ = st.columns([1, 2, 2, 2], vertical_alignment="bottom")
            e.markdown(f"1 **{av['Unité'] or '?'}** =")
            n = f.number_input("Nombre", min_value=0.0, value=0.0, step=1.0, format="%g", key=f"{k}-conv-n")
            vers = g.selectbox("Nouvelle unité", unites, index=None, accept_new_options=True, key=f"{k}-conv-u",
                               placeholder="ex. Unité")

            def convertir():
                st.session_state[f"{k}-Unité"] = as_text(st.session_state[f"{k}-conv-u"])
                st.session_state[f"{k}-Quantité"] = round(av["Quantité"] * st.session_state[f"{k}-conv-n"], 3)
                st.session_state[f"{k}-PU HT"] = round(av["PU HT"] / st.session_state[f"{k}-conv-n"], 2)
            h_.button("Appliquer la conversion", key=f"{k}-conv-go", on_click=convertir, disabled=not (n > 0 and vers),
                      width="stretch")

        ap = {c: st.session_state[f"{k}-{c}"] for c in CHAMPS}
        ap["Unité"] = as_text(ap["Unité"])
        m_av = montant_ligne(av["Quantité"], av["PU HT"], av["Remise %"])
        m_ap = montant_ligne(ap["Quantité"], ap["PU HT"], ap["Remise %"])
        st.markdown(f"**Avant :** {resume(av, av).split(' → ')[0]} = {fmt_montant(m_av)} F  \n"
                    f"**Après :** {resume(av, ap).split(' → ')[1]} = **{fmt_montant(m_ap)} F**"
                    + (f" (écart {fmt_montant(m_ap - m_av)} F)" if round(m_ap) != round(m_av) else
                       " · montant inchangé"))
        if pd.notna(ligne["Prix médian"]):
            st.caption(f"Prix médian de cet article dans l'unité « {av['Unité']} » : "
                       f"{fmt_montant(ligne['Prix médian'])} F")
        if ligne["Source"] == SRC_APP:
            st.caption("BC de l'application : totaux du BC et suivi des DA recalculés.")
        motif = st.text_input("Motif de la correction (obligatoire)", key=f"{k}-motif",
                              placeholder="ex. saisi en paquet au lieu d'unité, zéro en trop…")
        change = any((as_text(ap[c]) != as_text(av[c])) if c in ("Désignation", "Référence", "Unité")
                     else abs(float(ap[c]) - float(av[c])) > 1e-9 for c in CHAMPS)
        b1, b2 = st.columns([2, 1])
        if b1.button("Enregistrer la correction", type="primary", disabled=not (change and motif.strip()),
                     key=f"{k}-go", width="stretch"):
            try:
                with st.spinner("Correction dans la base…"):
                    st.session_state["cp-msg"] = "Ligne corrigée : " + corriger(ctx, ligne, ap, motif)
                for c in CHAMPS + ["motif", "conv-n", "conv-u"]:
                    st.session_state.pop(f"{k}-{c}", None)
                st.rerun()
            except ValueError as e:
                st.error(str(e))

        def reinit():
            for c in CHAMPS:
                st.session_state[f"{k}-{c}"] = av[c]
        b2.button("Revenir aux valeurs de la ligne", key=f"{k}-raz", on_click=reinit, width="stretch")
    _journal(ctx)


def _journal(ctx):
    j = ctx.load(TABLE)
    if not len(j):
        return
    j = j.sort_values("Date", ascending=False)
    with st.expander(f"Corrections déjà faites ({len(j)})"):
        def chg(r):
            import json
            try:
                return resume(json.loads(as_text(r["Avant"])), json.loads(as_text(r["Après"])))
            except (ValueError, KeyError):
                return f"{fmt_montant(r['Ancien PU'])} → {fmt_montant(r['Nouveau PU'])} F"
        v = pd.DataFrame({"Corrigé le": j["Date"].map(lambda d: as_text(d)[:16]), "N° BC": j["N° BC"],
                          "Désignation": j["Désignation"], "Correction": [chg(r) for _, r in j.iterrows()],
                          "Motif": j["Motif"], "Par": j["Par"], "Statut": j["Statut"]})
        st.dataframe(v, hide_index=True, width="stretch")
        actives = j.loc[j["Statut"].map(as_text) == "Active"]
        if not len(actives):
            return
        lab = {as_text(r["ID"]): f"{as_text(r['N° BC'])} · {as_text(r['Désignation'])} · corrigé le "
                                 f"{as_text(r['Date'])[:10]} : revenir aux valeurs d'origine"
               for _, r in actives.iterrows()}
        c1, c2 = st.columns([4, 1], vertical_alignment="bottom")
        choix = c1.selectbox("Annuler une correction", list(lab), format_func=lab.get, index=None,
                             key="cp-ann", placeholder="Choisir la correction à annuler")
        if c2.button("Annuler", disabled=not choix, key="cp-ann-go", width="stretch"):
            try:
                st.session_state["cp-msg"] = "Correction annulée : " + annuler(ctx, choix)
                st.rerun()
            except ValueError as e:
                st.error(str(e))


def annuler(ctx, id_correction: str) -> str:
    """Remet l'ancien prix (et l'ancienne unité) de la correction."""
    j = ctx.load(TABLE)
    r = j.loc[j["ID"].map(as_text) == id_correction]
    if not len(r) or as_text(r.iloc[0]["Statut"]) != "Active":
        raise ValueError("Correction introuvable ou déjà annulée.")
    r = r.iloc[0]
    import json
    try:
        av, ap = json.loads(as_text(r["Avant"])), json.loads(as_text(r["Après"]))
    except ValueError:  # ancienne correction (prix et unité seulement)
        av = ap = None
    t = lignes(ctx)
    if as_text(r["Source"]) == SRC_APP:
        c = t.loc[(t["Source"] == SRC_APP) & (t["Ligne"] == as_text(r["Ligne"]))]
    else:
        des = ap["Désignation"] if ap else as_text(r["Désignation"])
        pu = ap["PU HT"] if ap else to_num(r["Nouveau PU"])
        u = ap["Unité"] if ap else as_text(r["Nouvelle unité"])
        c = t.loc[(t["Source"] == SRC_HIST) & (t["N° BC"] == as_text(r["N° BC"])) & (t["Désignation"] == des)
                  & ((t["PU HT"] - pu).abs() < 1e-6) & (t["Unité"] == u)]
        if ap:
            c = c.loc[(c["Quantité"] - ap["Quantité"]).abs() < 1e-6]
    if not len(c):
        raise ValueError("Ligne introuvable : elle a été modifiée depuis la correction.")
    retour = av or {"PU HT": to_num(r["Ancien PU"]), "Unité": as_text(r["Ancienne unité"])}
    return corriger(ctx, c.iloc[0].to_dict(), retour, "Annulation", annulation_de=id_correction)
