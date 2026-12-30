"""Correction d'un prix d'achat mal saisi, directement dans la base.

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
def corriger(ctx, ligne: dict, nouveau_pu: float, nouvelle_unite: str, motif: str, annulation_de: str = "") -> str:
    """Applique la correction dans la base et la journalise. Renvoie un message."""
    store = ctx.get_store()
    ancien_pu, ancienne_u = float(ligne["PU HT"]), as_text(ligne["Unité"])
    if ligne["Source"] == SRC_APP:
        _corriger_bc(ctx, ligne, nouveau_pu, nouvelle_unite)
        ref = ligne["Ligne"]
    else:
        ref = _corriger_historique(ctx, ligne, nouveau_pu, nouvelle_unite)
    if annulation_de:
        store.update(TABLE, "ID", annulation_de, {"Statut": "Annulée", "Annulée le": maintenant(),
                                                   "Annulée par": ctx.user.get("Nom", "")})
    else:
        store.append(TABLE, [{
            "ID": nouvel_id(), "Date": maintenant(), "Source": ligne["Source"], "Ligne": ref,
            "N° BC": ligne["N° BC"], "Date BC": fmt_date(ligne["Date"]), "Fournisseur": ligne["Fournisseur"],
            "Désignation": ligne["Désignation"], "Référence": ligne["Référence"], "Ancien PU": ancien_pu,
            "Nouveau PU": nouveau_pu, "Ancienne unité": ancienne_u, "Nouvelle unité": nouvelle_unite,
            "Motif": motif.strip(), "Par": ctx.user.get("Nom", ""), "Statut": "Active"}])
    ctx.refresh(False)
    return (f"{ligne['Désignation']} (BC {ligne['N° BC'] or '—'}) : {fmt_montant(ancien_pu)} → "
            f"{fmt_montant(nouveau_pu)} F" + (f", unité {ancienne_u} → {nouvelle_unite}"
                                              if nouvelle_unite != ancienne_u else ""))


def _corriger_bc(ctx, ligne: dict, pu: float, unite: str):
    store = ctx.get_store()
    import achats
    bl = store.read("BC_LIGNES")
    x = bl.loc[bl["ID_LigneBC"].map(as_text) == ligne["Ligne"]]
    if not len(x):
        raise ValueError("Ligne de BC introuvable (supprimée entre-temps ?).")
    r = x.iloc[0].to_dict()
    r.update({"Prix unitaire HT": pu, "Unité": unite})
    store.update("BC_LIGNES", "ID_LigneBC", ligne["Ligne"], {
        "Prix unitaire HT": pu, "Unité": unite,
        "Montant HT": montant_ligne(r["Quantité"], pu, r["Remise %"]), "Montant TVA": round(tva_ligne(r), 2)})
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
    note = f"Prix corrigé le {pd.Timestamp.now():%d/%m/%Y} ({as_text(r['Désignation'])})"
    store.update("BC", "ID_BC", id_bc, {
        "Total HT brut": tot["Total HT brut"], "Remise globale (F)": tot["Remise globale (F)"],
        "Total HT": tot["Total HT"], "Montant TVA": tot["Montant TVA"], "Total TTC": tot["Total TTC"],
        "Modifié le": maintenant(), "Modifié par": ctx.user.get("Nom", ""),
        "Observations": (obs + " · " if obs else "") + note})


def _corriger_historique(ctx, ligne: dict, pu: float, unite: str) -> str:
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
    rem = h.loc[masque, "Remise %"].map(to_num)
    h.loc[masque, "PU HT"] = pu
    h.loc[masque, "PU net HT"] = (pu * (1 - rem / 100)).round(2)
    h.loc[masque, "Unité"] = unite
    store.rewrite("PRIX_HISTORIQUE", h)
    return f"{as_text(brut['N° BC'])} | {as_text(brut['Désignation'])} | {fmt_date(to_date(brut['Date']))}"


# =========================================================================== écran
def vue(ctx):
    st.markdown("#### ✏️ Corriger un prix d'achat")
    st.caption("Pour un prix mal saisi sur un bon de commande, dans l'application ou avant elle (historique importé). "
               "La correction est faite dans la base : prix de référence, valeur du stock, rapports et analyses "
               "reprennent aussitôt le bon prix. Chaque correction est tracée et peut être annulée.")
    if ctx.user.get("Rôle") not in ROLES:
        st.info("Correction des prix d'achat : Admin et Logistique.")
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
    with st.container(border=True):
        st.markdown(f"**{ligne['Désignation']}** · {ligne['Référence'] or 'sans référence'} · BC "
                    f"{ligne['N° BC'] or '—'} du {fmt_date(ligne['Date'])} · {ligne['Fournisseur'] or '—'} · "
                    f"{ligne['Source']}")
        a, b, c = st.columns([2, 2, 3])
        pu = a.number_input("Prix unitaire HT correct (F)", min_value=0.0, value=float(ligne["PU HT"]), step=50.0,
                            format="%.0f", key=f"cp-pu-{ligne['N° BC']}-{rows[0]}")
        unites = sorted({as_text(u) for u in t["Unité"] if as_text(u)} | {as_text(ligne["Unité"])})
        u = b.selectbox("Unité", unites, index=unites.index(as_text(ligne["Unité"])) if as_text(ligne["Unité"]) in
                        unites else 0, accept_new_options=True, key=f"cp-u-{ligne['N° BC']}-{rows[0]}")
        motif = c.text_input("Motif de la correction (obligatoire)", key=f"cp-m-{ligne['N° BC']}-{rows[0]}",
                             placeholder="ex. zéro en trop, prix par carton saisi par unité…")
        q_ = float(ligne["Quantité"])
        avant = montant_ligne(q_, ligne["PU HT"], ligne["Remise %"])
        apres = montant_ligne(q_, pu, ligne["Remise %"])
        st.caption(f"Montant de la ligne : {fmt_montant(avant)} F → **{fmt_montant(apres)} F** "
                   f"({q_:g} {as_text(u)})" + (f" · prix médian de l'article : {fmt_montant(ligne['Prix médian'])} F"
                                                if pd.notna(ligne["Prix médian"]) else "")
                   + (" · les totaux du BC seront recalculés." if ligne["Source"] == SRC_APP else ""))
        change = pu != float(ligne["PU HT"]) or as_text(u) != as_text(ligne["Unité"])
        if st.button("Enregistrer la correction", type="primary", disabled=not (change and pu > 0 and motif.strip()),
                     key=f"cp-go-{ligne['N° BC']}-{rows[0]}"):
            try:
                with st.spinner("Correction dans la base…"):
                    st.session_state["cp-msg"] = "Prix corrigé : " + corriger(ctx, ligne, pu, as_text(u), motif)
                st.rerun()
            except ValueError as e:
                st.error(str(e))
    _journal(ctx)


def _journal(ctx):
    j = ctx.load(TABLE)
    if not len(j):
        return
    j = j.sort_values("Date", ascending=False)
    with st.expander(f"Corrections déjà faites ({len(j)})"):
        v = pd.DataFrame({"Corrigé le": j["Date"].map(lambda d: as_text(d)[:16]), "N° BC": j["N° BC"],
                          "Désignation": j["Désignation"], "Ancien PU": j["Ancien PU"].map(fmt_montant),
                          "Nouveau PU": j["Nouveau PU"].map(fmt_montant),
                          "Unité": [a if a == n else f"{a} → {n}" for a, n in zip(j["Ancienne unité"].map(as_text),
                                                                                j["Nouvelle unité"].map(as_text))],
                          "Motif": j["Motif"], "Par": j["Par"], "Statut": j["Statut"]})
        st.dataframe(v, hide_index=True, width="stretch")
        actives = j.loc[j["Statut"].map(as_text) == "Active"]
        if not len(actives):
            return
        lab = {as_text(r["ID"]): f"{as_text(r['N° BC'])} · {as_text(r['Désignation'])} · "
                                 f"{fmt_montant(r['Nouveau PU'])} → revenir à {fmt_montant(r['Ancien PU'])} F"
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
    t = lignes(ctx)
    if as_text(r["Source"]) == SRC_APP:
        c = t.loc[(t["Source"] == SRC_APP) & (t["Ligne"] == as_text(r["Ligne"]))]
    else:
        c = t.loc[(t["Source"] == SRC_HIST) & (t["N° BC"] == as_text(r["N° BC"]))
                  & (t["Désignation"] == as_text(r["Désignation"]))
                  & ((t["PU HT"] - to_num(r["Nouveau PU"])).abs() < 1e-6) & (t["Unité"] == as_text(r["Nouvelle unité"]))]
    if not len(c):
        raise ValueError("Ligne introuvable : elle a été modifiée depuis la correction.")
    return corriger(ctx, c.iloc[0].to_dict(), to_num(r["Ancien PU"]), as_text(r["Ancienne unité"]), "Annulation",
                    annulation_de=id_correction)
