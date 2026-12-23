"""Volet Achats : tableaux comparatifs des prix (TCP), bons de commande (BC), fournisseurs,
validation des BC, paramètres société et archivage annuel.

Les fonctions reçoivent `ctx` (fourni par app.py) : load, refresh, get_store, refs, picker, user.
"""
from __future__ import annotations

import io
import json
from datetime import date, timedelta

import re

import pandas as pd
import streamlit as st

from logic import (as_text, fmt_date, fmt_dh, fmt_montant, maintenant, montant_ligne, next_numero_tcp, nouvel_id,
                   numero_bc, to_date, to_num, totaux, tva_ligne)
from pdf import build_bc_pdf, build_tcp_pdf
from schema import COLISAGES, CONDITIONS_DEFAUT, LIGNE_BC_RETIREE, PARAMETRES_DEFAUT, ROLES_ACHATS, STATUTS_BC, TABLES
import graphs
import ia
import prix

BC_ACTIFS = {"Émis", "Validé"}  # un BC rejeté ou annulé libère les quantités de la DA
DA_OUVERTES = ["Validée DG"]  # seules les DA validées par la DG partent aux achats


# =========================================================================== paramètres
def init_parametres(store):
    """Crée les paramètres et conditions de règlement par défaut s'ils manquent (une fois)."""
    pr = store.read("PARAMETRES")
    presents = set(pr["Paramètre"].map(as_text))
    manquants = [{"Paramètre": k, "Valeur": v} for k, v in PARAMETRES_DEFAUT.items() if k not in presents]
    if manquants:
        store.append("PARAMETRES", manquants)
    if not len(store.read("CONDITIONS_REGLEMENT")):
        store.append("CONDITIONS_REGLEMENT", [{"Condition": c} for c in CONDITIONS_DEFAUT])
    # une fois : anciennes valeurs par défaut du sourcing (5 recherches, 30 jours) -> réglages économes (3, 60)
    if "Migration sourcing économe" not in presents:
        anciens = {"Sourcing : recherches web max par article": ("5", "3"),
                   "Sourcing : validité des résultats (jours)": ("30", "60")}
        val = dict(zip(pr["Paramètre"].map(as_text), pr["Valeur"].map(as_text)))
        for k, (avant, apres) in anciens.items():
            if val.get(k) == avant:
                store.update("PARAMETRES", "Paramètre", k, {"Valeur": apres})
        store.append("PARAMETRES", [{"Paramètre": "Migration sourcing économe", "Valeur": "faite"}])


def params(ctx) -> dict:
    pr = ctx.load("PARAMETRES")
    out = dict(PARAMETRES_DEFAUT)
    out.update({as_text(r["Paramètre"]): as_text(r["Valeur"]) for _, r in pr.iterrows() if as_text(r["Paramètre"])})
    return out


def conditions(ctx) -> list[str]:
    c = [as_text(x) for x in ctx.load("CONDITIONS_REGLEMENT")["Condition"] if as_text(x)]
    return c or list(CONDITIONS_DEFAUT)


def fournisseurs(ctx) -> list[str]:
    f = ctx.load("FOURNISSEURS")
    f = f.loc[f["Actif"].map(lambda v: as_text(v).upper() not in ("FALSE", "FAUX", "0", "NON")).astype(bool)]
    return sorted({as_text(n).upper() for n in f["Nom"] if as_text(n)})


def _ajoute_fournisseurs(ctx, noms: list[str]):
    f = ctx.load("FOURNISSEURS")
    connus = {as_text(n).upper() for n in f["Nom"]}
    codes = [as_text(c) for c in f["Code Fournisseur"]]
    n = max([int(c[1:]) for c in codes if c[1:].isdigit()] + [0])
    rows = []
    for nom in dict.fromkeys(x.strip().upper() for x in noms if x and x.strip()):
        if nom not in connus:
            n += 1
            rows.append({"Code Fournisseur": f"F{n:04d}", "Nom": nom, "Actif": "TRUE"})
            connus.add(nom)
    if rows:
        ctx.get_store().append("FOURNISSEURS", rows)


# =========================================================================== suivi DA -> BC
def suivi_lignes(ctx) -> pd.DataFrame:
    """Lignes de DA avec quantités commandées (BC émis ou validés) et reste à commander."""
    lg = ctx.load("HISTORIQUE_ARTICLES").copy()
    bl, bc = ctx.load("BC_LIGNES"), ctx.load("BC")
    actifs = set(bc.loc[bc["Statut"].map(as_text).isin(BC_ACTIFS).astype(bool), "ID_BC"].map(as_text))
    bl = bl.loc[bl["ID_BC"].map(as_text).isin(actifs).astype(bool)]
    cmd = bl.assign(q=bl["Quantité"].map(to_num)).groupby(bl["ID_Ligne_DA"].map(as_text))["q"].sum()
    nums = bl.groupby(bl["ID_Ligne_DA"].map(as_text))["N° BC"].agg(lambda s: ", ".join(dict.fromkeys(map(as_text, s))))
    lg["_id"] = lg["ID_Ligne"].map(as_text)
    lg["Qté DA"] = lg["Quantité"].map(to_num)
    lg["Qté commandée"] = lg["_id"].map(cmd).fillna(0.0)
    lg["Reste à commander"] = (lg["Qté DA"] - lg["Qté commandée"]).clip(lower=0)
    lg.loc[lg["Statut ligne"].map(as_text) == "Annulée", "Reste à commander"] = 0.0  # article retiré de la DA
    lg["BC"] = lg["_id"].map(nums).fillna("")
    return lg


def da_ouvertes(ctx) -> pd.DataFrame:
    """DA validées ayant encore des quantités à commander."""
    da = ctx.load("DA")
    da = da.loc[da["Statut"].map(as_text).isin(DA_OUVERTES).astype(bool)].copy()
    if not len(da):
        return da
    sl = suivi_lignes(ctx)
    g = sl.groupby(sl["ID_DA"].map(as_text)).agg(lignes=("_id", "size"),
                                                 ouvertes=("Reste à commander", lambda s: int((s > 0).sum())))
    da["_id"] = da["ID_DA"].map(as_text)
    da["Lignes"] = da["_id"].map(g["lignes"]).fillna(0).astype(int)
    da["À commander"] = da["_id"].map(g["ouvertes"]).fillna(0).astype(int)
    return da.loc[da["À commander"] > 0].sort_values("Créé le", ascending=False)


def _choix_da(ctx, key: str, on_change=None) -> dict | None:
    da = da_ouvertes(ctx)
    if not len(da):
        st.info("Aucune DA validée en attente de commande.")
        return None
    r = ctx.refs()["chantiers"]
    lab = {row["_id"]: f"{as_text(row['N° DA'])} · {r.get(as_text(row['Chantier']), as_text(row['Chantier']))} · "
                       f"{as_text(row['Demandeur'])} · {row['À commander']}/{row['Lignes']} ligne(s) à commander"
           for _, row in da.iterrows()}
    id_da = st.selectbox("Demande d'achat (DA validée)", list(lab), format_func=lab.get, index=None,
                         key=key, placeholder="Choisir la DA à commander", on_change=on_change)
    if not id_da:
        return None
    return da.loc[da["_id"] == id_da].iloc[0].to_dict()


def maj_lignes_da(ctx, ids_lignes: set[str]):
    """Recalcule Statut ligne / N° BC / Fournisseur / prix des lignes de DA concernées (lecture directe)."""
    if not ids_lignes:
        return
    store = ctx.get_store()
    bc, bl = store.read("BC"), store.read("BC_LIGNES")
    actifs = set(bc.loc[bc["Statut"].map(as_text).isin(BC_ACTIFS).astype(bool), "ID_BC"].map(as_text))
    bl = bl.loc[bl["ID_BC"].map(as_text).isin(actifs).astype(bool)
                & (bl["Statut livraison"].map(as_text) != LIGNE_BC_RETIREE)]
    lg = store.read("HISTORIQUE_ARTICLES")
    lg = lg.loc[lg["ID_Ligne"].map(as_text).isin(ids_lignes).astype(bool)]
    changes = {}
    for _, l in lg.iterrows():
        idl = as_text(l["ID_Ligne"])
        b = bl.loc[(bl["ID_Ligne_DA"].map(as_text) == idl).astype(bool)]
        q = sum(to_num(x) for x in b["Quantité"])
        ql = sum(to_num(x) for x in b["Qté livrée"])
        qda = to_num(l["Quantité"])
        dates = [as_text(x) for x in b["Date livraison"] if as_text(x)]
        if as_text(l["Statut ligne"]) == "Annulée":
            statut = "Annulée"
        elif ql > 0:
            statut = "Livrée" if ql + 1e-9 >= qda else "Livrée partielle"
        elif q <= 0:
            statut = "À commander"
        elif q + 1e-9 < qda:
            statut = "Commandée partielle"
        else:
            statut = "Commandée"
        last = b.iloc[-1] if len(b) else None
        changes[idl] = {"Statut ligne": statut, "Qté livrée": ql if ql else "",
                        "Date livraison": max(dates) if dates else "",
                        "N° BC": ", ".join(dict.fromkeys(as_text(x) for x in b["N° BC"])),
                        "Fournisseur": as_text(last["Fournisseur"]) if last is not None else "",
                        "Prix unitaire HT": to_num(last["Prix unitaire HT"]) if last is not None else ""}
    store.update_many("HISTORIQUE_ARTICLES", "ID_Ligne", changes)


# =========================================================================== onglet Achats
def onglet_achats(ctx):
    import pilotage
    import sourcing
    vues = {"📋 À faire": pilotage.vue_a_faire, "Demandes d'achat (DA)": _vue_da}
    if ctx.user["Rôle"] == "Admin":  # sourcing (recherche web, le plus coûteux) : administrateurs uniquement
        vues["🔎 Sourcing"] = sourcing.vue_sourcing
    import tarif_ia
    vues["💡 Tarification IA"] = tarif_ia.vue
    vues.update({"Tableaux comparatifs (TCP)": _vue_tcp, "Bons de commande": _vue_bc,
                 "📄 Liste des BC": _vue_liste_bc})
    if ctx.user["Rôle"] != "Acheteur":  # acheteur : DA, TCP et BC
        vues.update({"Suivi livraisons": onglet_livraisons, "Fournisseurs": _vue_fournisseurs})
    vues["⭐ Notes fournisseurs"] = sourcing.vue_notes
    for i, (tab, fn) in enumerate(zip(st.tabs(list(vues)), vues.values())):
        with tab:
            ctx.fragment(lambda fn=fn: fn(ctx), f"achats-{i}")


def _vue_da(ctx):
    da = ctx.load("DA")
    if not len(da):
        st.info("Aucune DA.")
        return
    sl = suivi_lignes(ctx)
    g = sl.groupby(sl["ID_DA"].map(as_text)).agg(
        Lignes=("_id", "size"), Ouvertes=("Reste à commander", lambda s: int((s > 0).sum())),
        Cmd=("Qté commandée", lambda s: int((s > 0).sum())))
    v = da.copy()
    v["_id"] = v["ID_DA"].map(as_text)
    v = v.join(g, on="_id")
    v[["Lignes", "Ouvertes", "Cmd"]] = v[["Lignes", "Ouvertes", "Cmd"]].fillna(0).astype(int)

    def etat(r):
        stt = as_text(r["Statut"])
        if stt in ("Émise", "Validée Resp. service"):
            return "⏳ En validation"
        if stt == "Rejetée":
            return "❌ Rejetée"
        if stt == "Annulée":
            return "🚫 Annulée"
        if stt not in DA_OUVERTES:
            return "—"
        if r["Ouvertes"] == 0:
            return "Commandée"
        return "Partielle" if r["Cmd"] else "À commander"

    def validation(r):
        stt = as_text(r["Statut"])
        if stt == "Émise":
            return "🟡 Attend le visa du service"
        if stt == "Validée Resp. service":
            return f"🟠 Visée par le service ({fmt_dh(r.get('Date visa Resp. service'))}) · attend la DG"
        if stt == "Validée DG":
            return f"🟢 Validée DG ({fmt_dh(as_text(r.get('Validé le')) or r.get('Date validation'))})"
        if stt == "Rejetée":
            return f"🔴 Rejetée — {as_text(r.get('Motif rejet')) or 'motif non précisé'}"
        return stt
    v["Achat"] = v.apply(etat, axis=1)
    v["Validation"] = v.apply(validation, axis=1)
    k1, k2, k3 = st.columns(3)
    k1.metric("DA validées à commander", int((v["Achat"] == "À commander").sum()))
    k2.metric("Partiellement commandées", int((v["Achat"] == "Partielle").sum()))
    k3.metric("DA en attente de validation", int(v["Statut"].isin(["Émise", "Validée Resp. service"]).sum()))
    c1, c2 = st.columns(2)
    choix = c1.multiselect("Situation achat", ["⏳ En validation", "À commander", "Partielle", "Commandée",
                                               "❌ Rejetée", "🚫 Annulée"],
                           default=["⏳ En validation", "À commander", "Partielle"], key="ach-da-f",
                           help="Les DA en validation sont visibles pour anticiper (prix, fournisseurs), mais un TCP "
                                "ou un BC ne peut être lancé qu'une fois la DA validée par la Direction.")
    cherche = c2.text_input("N° DA, chantier ou demandeur", key="ach-da-q")
    if choix:
        v = v.loc[v["Achat"].isin(choix)]
    if cherche.strip():
        q = cherche.strip().lower()
        v = v.loc[v[["N° DA", "Chantier", "Demandeur"]].astype(str).apply(
            lambda r: q in " ".join(r).lower(), axis=1).astype(bool)]
    v = v.sort_values("Créé le", ascending=False).head(300)
    v["Date"] = v["Date DA"].map(fmt_date)
    st.dataframe(v[["N° DA", "Date", "Chantier", "Demandeur", "Priorité", "Validation", "Achat", "Lignes", "Ouvertes"]]
                 .rename(columns={"Ouvertes": "Lignes à commander"}), hide_index=True, width="stretch",
                 column_config={"Validation": st.column_config.TextColumn(width="large")})
    if not len(v):
        return
    lab = {r["_id"]: f"{as_text(r['N° DA'])} · {r['Achat']}" for _, r in v.iterrows()}
    id_da = st.selectbox("Détail d'une DA", list(lab), format_func=lab.get, index=None, key="ach-da-sel",
                         placeholder="Choisir une DA")
    if id_da:
        r0 = v.loc[v["_id"] == id_da].iloc[0]
        if as_text(r0["Statut"]) not in DA_OUVERTES:
            st.warning(f"🔒 **{as_text(r0['N° DA'])} n'est pas encore validée** ({r0['Validation']}). Vous pouvez la "
                       "consulter et préparer la consultation, mais le TCP et le BC ne seront possibles qu'après la "
                       "validation de la Direction.")
            dl = ctx.load("HISTORIQUE_ARTICLES")
            dl = dl.loc[dl["ID_DA"].map(as_text) == id_da]
            st.dataframe(dl[["N° Ligne", "Désignation", "Référence", "Code_Parc", "Colisage", "Quantité",
                             "Statut ligne"]].sort_values("N° Ligne"), hide_index=True, width="stretch")
            return
        l = sl.loc[sl["ID_DA"].map(as_text) == id_da].sort_values("N° Ligne")
        st.dataframe(l[["N° Ligne", "Désignation", "Référence", "Code_Parc", "Colisage", "Qté DA",
                        "Qté commandée", "Reste à commander", "BC", "Statut ligne"]],
                     hide_index=True, width="stretch")
        if ctx.user.get("Rôle") == "Admin" and hasattr(ctx, "modifier_da"):
            da_all = ctx.load("DA")
            d = da_all.loc[da_all["ID_DA"].map(as_text) == id_da]
            if len(d):
                ctx.modifier_da(d.iloc[0].to_dict())
        import dossier
        dossier.vue_dossier(ctx, id_da, "ach")


# --------------------------------------------------------------------------- TCP
def _attendues(lignes: pd.DataFrame, col_id: str, col_q: str, col_u: str) -> list[dict]:
    return [{"id": as_text(i), "designation": as_text(d), "reference": as_text(r), "quantite": float(to_num(q) or 0),
             "unite": as_text(u)} for i, d, r, q, u in zip(lignes[col_id], lignes["Désignation"], lignes["Référence"],
                                                           lignes[col_q], lignes[col_u])]


def _relance(ctx, b, g: pd.DataFrame):
    """Email de relance fournisseur rédigé par l'IA pour le reste à livrer."""
    reste = g.loc[g["Reste"] > 1e-9]
    if not ia.disponible() or reste.empty:
        return
    cle = f"relance-{as_text(b['ID_BC'])}"
    if st.button("✉️ Rédiger une relance fournisseur (IA)", key=f"{cle}-go"):
        with st.spinner("Rédaction…"):
            try:
                st.session_state[cle] = ia.relance_fournisseur(
                    {"numero": as_text(b["N° BC"]), "date": fmt_date(b["Date BC"]),
                     "fournisseur": as_text(b["Fournisseur"]), "chantier": as_text(b.get("Chantier"))},
                    reste[["Désignation", "Référence", "Unité", "Commandé", "Déjà livré", "Reste"]].to_dict("records"),
                    f"{ctx.user['Nom']}, service Achats PWC")
            except ia.IAErreur as e:
                st.error(str(e))
    if st.session_state.get(cle):
        st.text_area("Relance (à copier dans votre messagerie)", st.session_state[cle], height=260, key=f"{cle}-txt")


def _vue_tcp(ctx):
    if st.session_state.get("tcp_ok"):
        ok = st.session_state["tcp_ok"]
        st.success(f"TCP **{ok['numero']}** enregistré — {len(ok['fours'])} fournisseur(s) retenu(s) : "
                   f"{', '.join(ok['fours'])}.")
        c1, c2, c3 = st.columns(3)
        c1.download_button("Télécharger / imprimer le TCP", ok["pdf"], file_name=f"{ok['numero']}.pdf",
                           mime="application/pdf", type="primary", key="tcp-pdf-ok")
        if c2.button("Préparer les BC de ce TCP", key="tcp-to-bc"):
            _prepare_bc(ok["id_da"], ok["id_tcp"])
            st.rerun(scope="app")
        if c3.button("Nouveau TCP", key="tcp-new"):
            del st.session_state["tcp_ok"]
            st.rerun()
        if st.session_state.get("bc_prepare"):
            st.info("C'est prêt : ouvrez l'onglet « Bons de commande ». La DA et le TCP sont sélectionnés ; "
                    "émettez un BC par fournisseur retenu.")
        return
    mode = st.radio("TCP", ["Nouveau TCP", "TCP enregistrés"], horizontal=True, label_visibility="collapsed",
                    key="tcp-mode")
    if mode == "TCP enregistrés":
        _liste_tcp(ctx)
        return

    da = _choix_da(ctx, "tcp-da")
    if not da:
        return
    sl = suivi_lignes(ctx)
    lignes = sl.loc[(sl["ID_DA"].map(as_text) == da["_id"]) & (sl["Reste à commander"] > 0)].sort_values("N° Ligne")
    import tcp_ia
    tcp_ia.ecran(ctx, da, lignes)


def _alerte_prix(ctx, items: list[tuple], quoi: str = "saisi"):
    """Affiche les écarts de prix par rapport au prix moyen passé. items : (désignation, P.U. net, réf)."""
    sp = prix.seuil(params(ctx))
    rouges, oranges = [], []
    for des, pu, s in items:
        e = prix.ecart(to_num(pu), s)
        niv = prix.niveau(e, s, sp)
        if niv == "rouge":
            rouges.append(f"{des} ({e:+.0f} %)")
        elif niv == "orange":
            oranges.append(f"{des} ({e:+.0f} %)")
    if rouges:
        st.error(f"🔴 Prix {quoi} supérieur de plus de {sp:g} % au prix moyen passé : " + ", ".join(rouges))
    if oranges:
        st.warning(f"🟠 Prix {quoi} un peu au-dessus du prix moyen passé : " + ", ".join(oranges))


def _enregistre_tcp(ctx, da, offres, ed, pu, retenus, best, sy, motif, obs, extras: dict | None = None):
    """extras (TCP intelligent) : Recommandation IA, Profil, Situation terrain, Recommandation suivie, details
    {(ID_Ligne_DA, fournisseur): {Marque, Conformité, Qualité, Libellé devis, Recommandé}}, docs (devis à archiver)."""
    extras = extras or {}
    store = ctx.get_store()
    p = params(ctx)
    auj = date.today()
    numero = next_numero_tcp(store.read("TCP"), p.get("Préfixe TCP") or "TCP-", auj.year)
    id_tcp = nouvel_id()
    noms = [o["Nom"] for o in offres]
    n_l = len(ed)
    for o in offres:
        nb = int((pu[o["Nom"]] > 0).sum())
        if nb < n_l:
            o["Observation"] = " ; ".join(x for x in [o["Observation"], f"{n_l - nb} article(s) non chiffré(s)"] if x)
    q = ed["Quantité"].map(to_num)
    total_ret = sum(q[i] * pu.at[i, r] for i, r in enumerate(retenus) if r)
    total_best = sum(q[i] * pu.at[i, b] for i, b in enumerate(best) if b)
    fours_ret = list(dict.fromkeys(r for r in retenus if r))
    row = {"ID_TCP": id_tcp, "N° TCP": numero, "Date TCP": auj.isoformat(), "ID_DA": da["_id"],
           "N° DA": as_text(da["N° DA"]), "Chantier": as_text(da["Chantier"]),
           "Fournisseurs consultés": " | ".join(noms), "Fournisseur retenu": " | ".join(fours_ret),
           "Montant retenu HT": round(total_ret), "Moins-disant": "Meilleur prix par article",
           "Montant moins-disant HT": round(total_best), "Motif choix": motif.strip(),
           "Conditions offres": json.dumps(offres, ensure_ascii=False), "Acheteur": ctx.user["Nom"],
           "Statut": "Établi", "N° BC": "", "Observations": obs.strip(), "Créé le": maintenant(),
           **{c: extras.get(c, "") for c in ("Recommandation IA", "Profil", "Situation terrain",
                                             "Recommandation suivie")}}
    details = extras.get("details") or {}
    hist = ctx.load("HISTORIQUE_ARTICLES")
    codes = dict(zip(hist["ID_Ligne"].map(as_text), hist["Code Article"].map(as_text)))
    lignes_off = []
    for i, l in ed.iterrows():
        for n in noms:
            prix = pu.at[i, n]
            if prix <= 0:
                continue
            lignes_off.append({"ID_Offre": nouvel_id(10), "ID_TCP": id_tcp, "N° TCP": numero, "N° Ligne": i + 1,
                               "ID_Ligne_DA": l["ID"], "Code Article": codes.get(as_text(l["ID"]), ""),
                               "Désignation": l["Désignation"], "Référence": l["Référence"], "Unité": l["Unité"],
                               "Quantité": to_num(l["Quantité"]), "Fournisseur": n, "Prix unitaire HT": prix,
                               "Montant HT": montant_ligne(l["Quantité"], prix),
                               "Retenu": "TRUE" if retenus[i] == n else "FALSE", "Date TCP": auj.isoformat(),
                               "N° DA": row["N° DA"], "Chantier": row["Chantier"],
                               **details.get((as_text(l["ID"]), n), {})})
    with st.spinner("Enregistrement du TCP…"):
        store.append("TCP_OFFRES", lignes_off)
        store.append("TCP", [row])
        _archive_devis(ctx, da, row, extras.get("docs") or [])
        _ajoute_fournisseurs(ctx, noms)
        ctx.refresh()
    pdf = pdf_tcp(ctx, row, lignes_off)
    st.session_state.tcp_ok = {"numero": numero, "pdf": pdf, "id_da": da["_id"], "id_tcp": id_tcp, "fours": fours_ret}
    st.rerun()


def _archive_devis(ctx, da, row: dict, docs: list[dict]):
    """Devis importés dans le TCP : fiche DOCUMENTS (+ fichier dans Google Drive si configuré)."""
    import documents
    if not docs:
        return
    fiches = []
    for d in docs:
        fiche = documents.fiche(ctx, {
            "Type": "Devis / proforma", "N° document": d.get("numero", ""), "Date document": d.get("date", ""),
            "Fournisseur": d.get("fournisseur", ""), "ID_DA": row["ID_DA"], "N° DA": row["N° DA"],
            "Chantier": row["Chantier"], "ID_TCP": row["ID_TCP"], "N° TCP": row["N° TCP"],
            "Nom fichier": d.get("nom", ""), "Empreinte": documents.empreinte(d["octets"]), "Lu par IA": "Oui"})
        if documents.configure():
            try:
                nom, octets, mime = documents.preparer(d["nom"], d["octets"])
                nom = f"Devis {d.get('numero') or 'sans n°'} - {d.get('fournisseur', '')} - {row['N° TCP']} - {nom}"
                fiche["ID Drive"], fiche["Lien"] = documents.envoyer(
                    nom, octets, mime, f"{date.today():%Y}/{date.today():%m}", f"{row['N° TCP']} / DA {row['N° DA']}")
                fiche["Nom fichier"] = nom
            except documents.DocErreur as e:
                st.warning(f"{e} Devis {d.get('nom')} non archivé.")
        fiches.append(fiche)
    ctx.get_store().append("DOCUMENTS", fiches)


def pdf_tcp(ctx, tcp: dict, offres_rows: list[dict] | None = None) -> bytes:
    if offres_rows is None:
        o = ctx.load("TCP_OFFRES")
        offres_rows = o.loc[o["ID_TCP"].map(as_text) == as_text(tcp["ID_TCP"])].to_dict("records")
    try:
        fours = json.loads(as_text(tcp.get("Conditions offres")) or "[]")
    except ValueError:
        fours = []
    if not fours:
        fours = [{"Nom": n} for n in as_text(tcp.get("Fournisseurs consultés")).split(" | ") if n]
    lignes = {}
    for r in sorted(offres_rows, key=lambda r: to_num(r["N° Ligne"])):
        k = as_text(r["ID_Ligne_DA"]) or as_text(r["N° Ligne"])
        l = lignes.setdefault(k, {"Désignation": r["Désignation"], "Référence": r["Référence"], "Unité": r["Unité"],
                                  "Quantité": r["Quantité"], "prix": {}, "retenu": ""})
        if to_num(r["Prix unitaire HT"]) > 0:  # offre retirée lors d'une modification : prix 0
            l["prix"][as_text(r["Fournisseur"])] = to_num(r["Prix unitaire HT"])
        if as_text(r["Retenu"]).upper() in ("TRUE", "1", "VRAI"):
            l["retenu"] = as_text(r["Fournisseur"])
    p = params(ctx)
    ch = as_text(tcp.get("Chantier"))
    return build_tcp_pdf({**tcp, "Taux TVA": p.get("Taux TVA (%)")}, fours, list(lignes.values()), p,
                         ctx.refs()["chantiers"].get(ch, ch))


def fournisseurs_tcp(ctx, id_tcp: str) -> dict[str, dict]:
    """Fournisseurs retenus d'un TCP -> {nom: {ID_Ligne_DA: prix}} et BC déjà émis pour chacun."""
    o = ctx.load("TCP_OFFRES")
    o = o.loc[(o["ID_TCP"].map(as_text) == id_tcp) & o["Retenu"].map(lambda v: as_text(v).upper() in ("TRUE", "1", "VRAI")).astype(bool)]
    out = {}
    for n, g in o.groupby(o["Fournisseur"].map(as_text)):
        out[n] = {"prix": dict(zip(g["ID_Ligne_DA"].map(as_text), g["Prix unitaire HT"].map(to_num))),
                  "montant": g["Montant HT"].map(to_num).sum()}
    bc = ctx.load("BC")
    bc = bc.loc[(bc["ID_TCP"].map(as_text) == id_tcp) & bc["Statut"].map(as_text).isin(BC_ACTIFS).astype(bool)]
    for n in out:
        out[n]["bc"] = ", ".join(bc.loc[bc["Fournisseur"].map(as_text) == n, "N° BC"].map(as_text))
    return out


def _liste_tcp(ctx):
    tcp = ctx.load("TCP")
    if not len(tcp):
        st.info("Aucun TCP.")
        return
    v = tcp.sort_values("Créé le", ascending=False).head(300).copy()
    v["Date"] = v["Date TCP"].map(fmt_date)
    v["Retenu HT"] = v["Montant retenu HT"].map(fmt_montant)
    st.dataframe(v[["N° TCP", "Date", "N° DA", "Chantier", "Fournisseurs consultés", "Fournisseur retenu",
                    "Retenu HT", "Statut", "N° BC", "Acheteur"]].rename(columns={"Fournisseur retenu": "Retenus"}),
                 hide_index=True, width="stretch")
    lab = {as_text(r["ID_TCP"]): f"{as_text(r['N° TCP'])} · {as_text(r['N° DA'])} · {as_text(r['Statut'])}"
           for _, r in v.iterrows()}
    sel = st.selectbox("TCP", list(lab), format_func=lab.get, index=None, key="tcp-sel", placeholder="Choisir un TCP")
    if not sel:
        return
    t = v.loc[v["ID_TCP"].map(as_text) == sel].iloc[0].to_dict()
    fr = fournisseurs_tcp(ctx, sel)
    st.dataframe(pd.DataFrame([{"Fournisseur retenu": n, "Montant HT": fmt_montant(x["montant"]),
                                "BC émis": x["bc"] or "—"} for n, x in fr.items()]), hide_index=True, width="stretch")
    c1, c2, c3 = st.columns(3)
    c1.download_button("Télécharger / imprimer", pdf_tcp(ctx, t), file_name=f"{as_text(t['N° TCP'])}.pdf",
                       mime="application/pdf", type="primary", key="tcp-dl")
    if as_text(t["Statut"]) in ("Établi", "BC partiel"):
        if c2.button("Préparer les BC", key="tcp-bc2"):
            _prepare_bc(as_text(t["ID_DA"]), sel)
            st.rerun(scope="app")
        if c3.button("Abandonner ce TCP", key="tcp-ab"):
            ctx.get_store().update("TCP", "ID_TCP", sel, {"Statut": "Abandonné"})
            ctx.refresh(False)
            st.rerun()
    if st.session_state.get("bc_prepare"):
        st.info("Ouvrez l'onglet « Bons de commande » : la DA et le TCP y sont déjà sélectionnés.")
    admin = ctx.user.get("Rôle") == "Admin"
    if (as_text(t["Statut"]) == "Établi" or admin) and as_text(t["Statut"]) != "Abandonné":
        modifier_tcp(ctx, t, admin)


def _est_retenu(v) -> bool:
    return as_text(v).upper() in ("TRUE", "1", "VRAI")


def modifier_tcp(ctx, t: dict, admin: bool):
    """Modification d'un TCP : prix des fournisseurs, quantités, fournisseur retenu par article, motif.
    Acheteur : tant qu'aucun BC n'est émis (statut « Établi »). Admin : à tout moment (sauf abandonné)."""
    id_tcp = as_text(t["ID_TCP"])
    if st.session_state.get("mtcp_msg"):
        st.success(st.session_state.pop("mtcp_msg"))
    with st.expander("✏️ Modifier ce TCP"):
        if as_text(t["Statut"]) != "Établi":
            st.warning(f"Des BC ont déjà été émis depuis ce TCP ({as_text(t['N° BC'])}) : ils ne sont pas modifiés "
                       "automatiquement. Modifiez-les ou annulez-les si le fournisseur retenu change.")
        o = ctx.load("TCP_OFFRES")
        o = o.loc[o["ID_TCP"].map(as_text) == id_tcp].copy()
        noms = [n for n in as_text(t["Fournisseurs consultés"]).split(" | ") if n]
        noms += [n for n in dict.fromkeys(o["Fournisseur"].map(as_text)) if n and n not in noms]
        o["_k"] = o["ID_Ligne_DA"].map(as_text).where(o["ID_Ligne_DA"].map(as_text) != "", o["N° Ligne"].map(as_text))
        modele = o.sort_values("N° Ligne").drop_duplicates("_k").set_index("_k")
        grille = pd.DataFrame({"_k": modele.index, "N°": modele["N° Ligne"].map(lambda x: int(to_num(x))).values,
                               "Désignation": modele["Désignation"].map(as_text).values,
                               "Référence": modele["Référence"].map(as_text).values,
                               "Unité": modele["Unité"].map(as_text).values,
                               "Quantité": modele["Quantité"].map(to_num).values})
        prix_de = {(k, as_text(f)): to_num(p) for k, f, p in zip(o["_k"], o["Fournisseur"], o["Prix unitaire HT"])}
        for j, n in enumerate(noms):
            grille[f"PU{j}"] = [prix_de.get((k, n)) or None for k in grille["_k"]]
        ret = {k: as_text(f) for k, f, r in zip(o["_k"], o["Fournisseur"], o["Retenu"]) if _est_retenu(r)}
        grille["Retenu"] = [ret.get(k, "") for k in grille["_k"]]
        cfg = {"_k": None, "Quantité": st.column_config.NumberColumn(min_value=0.0, format="%.2f"),
               "Retenu": st.column_config.SelectboxColumn("Fournisseur retenu", options=[""] + noms)}
        for j, n in enumerate(noms):
            cfg[f"PU{j}"] = st.column_config.NumberColumn(n[:22], min_value=0.0, format="%.0f",
                                                         help=f"Prix unitaire HT — {n} (vide = pas d'offre)")
        ed = st.data_editor(grille, hide_index=True, width="stretch", key=f"mtcp-ed-{id_tcp}",
                            disabled=["N°", "Désignation", "Référence", "Unité"], column_config=cfg)
        motif = st.text_input("Motif des choix", value=as_text(t.get("Motif choix")), key=f"mtcp-mot-{id_tcp}")
        obs = st.text_input("Observations", value=as_text(t.get("Observations")), key=f"mtcp-obs-{id_tcp}")
        if not st.button("Enregistrer les modifications du TCP", type="primary", key=f"mtcp-go-{id_tcp}"):
            return
        erreurs = []
        for _, r in ed.iterrows():
            if r["Retenu"]:
                pu = to_num(r[f"PU{noms.index(r['Retenu'])}"])
                if pu <= 0:
                    erreurs.append(f"{r['Désignation']} : le fournisseur retenu ({r['Retenu']}) n'a pas de prix.")
        if erreurs:
            for e in erreurs:
                st.error(e)
            return
        exist = {(k, as_text(f)): as_text(i) for k, f, i in zip(o["_k"], o["Fournisseur"], o["ID_Offre"])}
        changes, nouvelles = {}, []
        total_ret = total_best = 0.0
        for _, r in ed.iterrows():
            k, q = r["_k"], to_num(r["Quantité"])
            prix_l = {n: to_num(r[f"PU{j}"]) for j, n in enumerate(noms)}
            chiffres = {n: p for n, p in prix_l.items() if p > 0}
            if chiffres:
                total_best += q * min(chiffres.values())
            if r["Retenu"]:
                total_ret += q * prix_l[r["Retenu"]]
            m = modele.loc[k]
            for n, p in prix_l.items():
                vals = {"Prix unitaire HT": p, "Quantité": q, "Montant HT": montant_ligne(q, p) if p > 0 else 0,
                        "Retenu": "TRUE" if r["Retenu"] == n and p > 0 else "FALSE"}
                if (k, n) in exist:
                    changes[exist[(k, n)]] = vals
                elif p > 0:
                    nouvelles.append({**{c: m[c] for c in ("ID_TCP", "N° TCP", "N° Ligne", "ID_Ligne_DA",
                                                            "Code Article", "Désignation", "Référence", "Unité",
                                                            "Date TCP", "N° DA", "Chantier")},
                                      "ID_Offre": nouvel_id(10), "Fournisseur": n, **vals})
        fours_ret = list(dict.fromkeys(x for x in ed["Retenu"] if x))
        store = ctx.get_store()
        with st.spinner("Enregistrement…"):
            if changes:
                store.update_many("TCP_OFFRES", "ID_Offre", changes)
            if nouvelles:
                store.append("TCP_OFFRES", nouvelles)
            store.update("TCP", "ID_TCP", id_tcp, {
                "Fournisseur retenu": " | ".join(fours_ret), "Montant retenu HT": round(total_ret),
                "Montant moins-disant HT": round(total_best), "Motif choix": motif.strip(),
                "Observations": obs.strip()})
            maj_statut_tcp(ctx, id_tcp)
            ctx.refresh(False)
        st.session_state["mtcp_msg"] = f"TCP {as_text(t['N° TCP'])} modifié."
        st.rerun()


def _prepare_bc(id_da: str, id_tcp: str):
    st.session_state["bc-da"] = id_da
    st.session_state["bc-tcp"] = id_tcp
    st.session_state["bc-mode"] = "Nouveau BC"
    st.session_state["bc_prepare"] = True


def maj_statut_tcp(ctx, id_tcp: str):
    """Établi -> BC partiel -> BC émis selon les fournisseurs retenus déjà commandés (lecture directe)."""
    if not id_tcp:
        return
    store = ctx.get_store()
    o, bc = store.read("TCP_OFFRES"), store.read("BC")
    o = o.loc[(o["ID_TCP"].map(as_text) == id_tcp) & o["Retenu"].map(lambda v: as_text(v).upper() in ("TRUE", "1", "VRAI")).astype(bool)]
    ret = set(o["Fournisseur"].map(as_text))
    bc = bc.loc[(bc["ID_TCP"].map(as_text) == id_tcp) & bc["Statut"].map(as_text).isin(BC_ACTIFS).astype(bool)]
    faits = set(bc["Fournisseur"].map(as_text)) & ret
    statut = "Établi" if not faits else ("BC émis" if faits >= ret else "BC partiel")
    store.update("TCP", "ID_TCP", id_tcp, {"Statut": statut, "N° BC": ", ".join(bc["N° BC"].map(as_text))})


# --------------------------------------------------------------------------- BC
def pdf_bc(ctx, bc: dict, lignes: list[dict] | None = None) -> bytes:
    if lignes is None:
        bl = ctx.load("BC_LIGNES")
        lignes = bl.loc[bl["ID_BC"].map(as_text) == as_text(bc["ID_BC"])].to_dict("records")
    ch = as_text(bc.get("Chantier"))
    return build_bc_pdf(bc, lignes, params(ctx), ctx.refs()["chantiers"].get(ch, ch))


def _bc_suivant():
    ok = st.session_state.pop("bc_ok", {}) or {}
    if ok.get("suite"):
        st.session_state["bc-da"], st.session_state["bc-tcp"] = ok["suite"]
    st.session_state["bc-mode"] = "Nouveau BC"


def _remise_globale(cle: str, brut: float, defaut: float = 0) -> float:
    """Remise globale sur le total HT : en % ou en montant (le montant est converti en %)."""
    c1, c2, c3 = st.columns([1, 1, 2])
    pct = c1.number_input("Remise globale (%)", min_value=0.0, max_value=100.0, step=0.5, value=float(defaut or 0),
                          key=f"{cle}-p", help="Remise commerciale sur le total HT (après les remises des lignes)")
    mt = c2.number_input("ou montant (F)", min_value=0.0, step=1000.0, value=0.0, key=f"{cle}-m",
                         help="Saisir le montant de la remise : il est converti en pourcentage du total HT")
    if mt > 0 and brut > 0:
        pct = round(min(mt, brut) / brut * 100, 4)
    if pct > 0:
        c3.caption(f"Remise globale : **{pct:g} %** soit **{fmt_montant(round(brut * pct / 100))} F** sur "
                   f"{fmt_montant(brut)} F HT. La TVA est calculée sur le HT net.")
    return pct


def _afficher_totaux(tot: dict, ancien_ht: float | None = None):
    rem = tot.get("Remise globale (F)", 0)
    cols = st.columns(5 if rem else 3)
    i = 0
    if rem:
        cols[0].metric("Total HT brut", f"{fmt_montant(tot['Total HT brut'])} F")
        cols[1].metric(f"Remise globale ({tot['Remise globale %']:g} %)", f"- {fmt_montant(rem)} F")
        i = 2
    cols[i].metric("Total HT net" if rem else "Total HT", f"{fmt_montant(tot['Total HT'])} F",
                   f"{fmt_montant(tot['Total HT'] - ancien_ht)} F" if ancien_ht is not None and tot["Total HT"] != ancien_ht
                   else None, delta_color="inverse")
    cols[i + 1].metric("TVA", f"{fmt_montant(tot['Montant TVA'])} F")
    cols[i + 2].metric("Total TTC", f"{fmt_montant(tot['Total TTC'])} F")


def _bc_ia(ctx, da, lignes: pd.DataFrame, k: str, fours: list[str], conds: list[str], taux: float) -> dict:
    """« ✨ Remplir le BC avec l'IA » : consigne écrite ou dictée et / ou proforma (photo, PDF).
    Les valeurs des lignes vont dans st.session_state[bc-ia-k] (id -> valeurs), l'en-tête dans bc-ia-k-ent."""
    cle = f"bc-ia-{k}"
    ent = st.session_state.get(f"{cle}-ent") or {}
    if not ia.disponible():
        return ent
    v = st.session_state.get(f"{cle}-in-v", 0)
    with st.expander("✨ Remplir le BC avec l'IA — consigne écrite / dictée ou proforma (photo, PDF)",
                     expanded=not st.session_state.get(cle)):
        txt = st.text_area("Consigne", key=f"{cle}-txt-{v}", height=80, label_visibility="collapsed",
                           placeholder="Ex. : chez SOCOCE, pneus à 185 mille, filtres à 12 500 avec 5 % de remise, "
                                       "pas les bâches, paiement 30 jours fin de mois, livraison au magasin de Tortiya")
        f = st.file_uploader("Proforma / devis (facultatif)", type=["jpg", "jpeg", "png", "webp", "pdf"],
                             key=f"{cle}-f-{v}")
        a, b = st.columns([2, 1])
        if a.button("✨ Remplir le BC", type="primary", key=f"{cle}-go-{v}", disabled=not (txt.strip() or f)):
            attendues = _attendues(lignes, "_id", "Reste à commander", "Colisage")
            valeurs = dict(st.session_state.get(cle) or {})
            nouv = dict(ent)
            from sourcing import meme_fournisseur

            def _four(nom):
                nom = " ".join(as_text(nom).upper().split())
                return next((x for x in fours if meme_fournisseur(x, nom)), nom) if nom else ""

            try:
                with st.spinner("L'IA prépare le bon de commande…"):
                    if f is not None:
                        doc = ia.lire_document(f.name, f.getvalue())
                        for i, l in ia.rapprocher(doc, attendues).items():
                            valeurs[i] = {**valeurs.get(i, {}), **{c: l.get(c) for c in (
                                "prix_unitaire_ht", "remise_pct", "tva_pct", "quantite") if l.get(c) is not None}}
                        if as_text(doc.get("fournisseur")):
                            nouv["fournisseur"] = _four(doc["fournisseur"])
                        if as_text(doc.get("conditions")):
                            nouv["condition"] = as_text(doc["conditions"])
                        if to_num(doc.get("remise_globale_pct")) > 0:
                            nouv["remise_globale"] = to_num(doc["remise_globale_pct"])
                        elif to_num(doc.get("remise_globale_montant")) > 0 and to_num(doc.get("total_ht")) > 0:
                            brut = to_num(doc["total_ht"]) + to_num(doc["remise_globale_montant"])
                            nouv["remise_globale"] = round(to_num(doc["remise_globale_montant"]) / brut * 100, 4)
                        nouv["observations"] = " ".join(x for x in (
                            f"Proforma n° {as_text(doc.get('numero'))}" if as_text(doc.get("numero")) else "",
                            f"du {fmt_date(doc.get('date'))}" if as_text(doc.get("date")) else "") if x)
                        st.session_state[f"{cle}-doc"] = doc
                    if txt.strip():
                        r = ia.remplir_bc(txt.strip(), attendues, fours, conds,
                                          {"entete": nouv, "lignes": valeurs, "tva_par_defaut": taux})
                        ids = {a_["id"] for a_ in attendues}
                        for l in r.get("lignes", []):
                            i = as_text(l.get("id"))
                            if i in ids:
                                valeurs[i] = {**valeurs.get(i, {}), **{c: l.get(c) for c in (
                                    "prix_unitaire_ht", "remise_pct", "tva_pct", "quantite", "inclure")
                                    if l.get(c) is not None}}
                        if as_text(r.get("fournisseur")):
                            nouv["fournisseur"] = _four(r["fournisseur"])
                        if r.get("remise_globale_pct") is not None:
                            nouv["remise_globale"] = to_num(r["remise_globale_pct"])
                        for c_, ch in (("condition", "condition_reglement"), ("magasin", "magasin"),
                                       ("observations", "observations")):
                            if as_text(r.get(ch)):
                                nouv[c_] = as_text(r[ch])
                st.session_state[cle] = valeurs
                st.session_state[f"{cle}-ent"] = nouv
                st.session_state[f"{cle}-v"] = st.session_state.get(f"{cle}-v", 0) + 1
                st.session_state[f"{cle}-ent-v"] = st.session_state.get(f"{cle}-ent-v", 0) + 1
                st.session_state[f"{cle}-in-v"] = v + 1
                st.rerun()
            except ia.IAErreur as e:
                st.error(str(e))
            except Exception as e:
                st.error(f"Impossible de remplir le BC : {e}")
        if st.session_state.get(cle) and b.button("Effacer les propositions", key=f"{cle}-raz-{v}"):
            for x in (cle, f"{cle}-ent", f"{cle}-doc"):
                st.session_state.pop(x, None)
            for x in (f"{cle}-v", f"{cle}-ent-v"):
                st.session_state[x] = st.session_state.get(x, 0) + 1
            st.rerun()
        doc = st.session_state.get(f"{cle}-doc")
        if st.session_state.get(cle):
            st.caption(f"✓ {len(st.session_state[cle])} ligne(s) préremplie(s)"
                       + (f" d'après {as_text(doc.get('type_document'))} {as_text(doc.get('numero'))}" if doc else "")
                       + (f" — total HT lu : {fmt_montant(doc['total_ht'])} F" if doc and doc.get("total_ht") else "")
                       + ". Vérifiez la grille ci-dessous ; vous pouvez ajouter une consigne et relancer.")
    return st.session_state.get(f"{cle}-ent") or {}


def _vue_bc(ctx):
    if st.session_state.get("bc_ok"):
        ok = st.session_state["bc_ok"]
        st.success(f"Bon de commande **{ok['numero']}** émis — en attente de validation par la direction.")
        c1, c2 = st.columns(2)
        c1.download_button("Télécharger / imprimer le BC", ok["pdf"], file_name=f"{ok['numero']}.pdf",
                           mime="application/pdf", type="primary", key="bc-pdf-ok")
        if ok.get("suite"):
            st.info("Ce BC vient d'un TCP : cliquez sur « Nouveau BC » pour émettre celui du fournisseur suivant "
                    "(la DA et le TCP restent sélectionnés).")
        c2.button("Nouveau BC", type="primary", key="bc-new", on_click=_bc_suivant)
        return
    st.caption("Nouveau bon de commande. Pour revoir, modifier ou retélécharger les BC déjà émis : onglet "
               "« 📄 Liste des BC ».")
    st.session_state.pop("bc_prepare", None)
    da = _choix_da(ctx, "bc-da")
    if not da:
        return
    sl = suivi_lignes(ctx)
    lignes = sl.loc[(sl["ID_DA"].map(as_text) == da["_id"]) & (sl["Reste à commander"] > 0)].sort_values("N° Ligne")

    # ---- TCP éventuel : un BC par fournisseur retenu
    tcp = ctx.load("TCP")
    tcp = tcp.loc[(tcp["ID_DA"].map(as_text) == da["_id"]) & tcp["Statut"].map(as_text).isin(["Établi", "BC partiel"]).astype(bool)]
    lab_tcp = {"": "Aucun — saisie directe des prix"}
    lab_tcp.update({as_text(r["ID_TCP"]): f"{as_text(r['N° TCP'])} · retenus : {as_text(r['Fournisseur retenu'])}"
                    for _, r in tcp.iterrows()})
    if st.session_state.get("bc-tcp") not in lab_tcp:
        st.session_state["bc-tcp"] = ""
    c1, c2 = st.columns(2)
    id_tcp = c1.selectbox("À partir d'un TCP (facultatif)", list(lab_tcp), format_func=lab_tcp.get, key="bc-tcp")
    t = tcp.loc[tcp["ID_TCP"].map(as_text) == id_tcp].iloc[0].to_dict() if id_tcp else None
    prix_tcp, four_def, cond_def = {}, "", ""
    if t:
        fr = fournisseurs_tcp(ctx, id_tcp)
        noms_fr = sorted(fr, key=lambda n: (bool(fr[n]["bc"]), n))  # ceux sans BC d'abord
        four_def = c2.selectbox("Fournisseur retenu du TCP", noms_fr, key=f"bc-tcpf-{id_tcp}",
                                format_func=lambda n: f"{n} — {fmt_montant(fr[n]['montant'])} F HT"
                                                      + (f" (déjà commandé : {fr[n]['bc']})" if fr[n]["bc"] else ""))
        prix_tcp = fr[four_def]["prix"]
        try:
            cond_def = next((as_text(x.get("Condition")) for x in json.loads(as_text(t["Conditions offres"]))
                             if as_text(x.get("Nom")) == four_def), "")
        except ValueError:
            cond_def = ""

    # ---- en-tête
    p = params(ctx)
    fours, conds = fournisseurs(ctx), conditions(ctx)
    if four_def and four_def not in fours:
        fours = [four_def] + fours
    if cond_def and cond_def not in conds:
        conds = [cond_def] + conds
    k = f"{da['_id']}-{id_tcp}-{four_def}"
    cle_ia = f"bc-ia-{k}"
    taux = to_num(p.get("Taux TVA (%)"))  # taux proposé par défaut sur chaque ligne, modifiable article par article
    ent = _bc_ia(ctx, da, lignes, k, fours, conds, taux)  # IA : texte / dictée / proforma -> valeurs proposées
    if ent.get("fournisseur") and ent["fournisseur"] not in fours:
        fours = [ent["fournisseur"]] + fours
    if ent.get("condition") and ent["condition"] not in conds:
        conds = [ent["condition"]] + conds
    four_v, cond_v = ent.get("fournisseur") or four_def, ent.get("condition") or cond_def
    ev = st.session_state.get(f"{cle_ia}-ent-v", 0)  # renouvelle les champs quand l'IA propose des valeurs
    c1, c2 = st.columns(2)
    four = c1.selectbox("Fournisseur", fours, index=fours.index(four_v) if four_v in fours else None,
                        accept_new_options=True, key=f"bc-four-{k}-{ev}", placeholder="Choisir ou saisir")
    date_bc = c2.date_input("Date du BC", value=date.today(), format="DD/MM/YYYY", key=f"bc-date-{k}")
    c1, c2 = st.columns(2)
    cond = c1.selectbox("Conditions de règlement", conds, index=conds.index(cond_v) if cond_v in conds else None,
                        accept_new_options=True, key=f"bc-cond-{k}-{ev}", placeholder="Choisir ou saisir")
    magasin = c2.text_input("Magasin", value=ent.get("magasin", ""), key=f"bc-mag-{k}-{ev}")
    obs = st.text_input("Observations", value=ent.get("observations", ""), key=f"bc-obs-{k}-{ev}")

    # ---- lignes de la DA
    st.markdown("##### Articles à commander")
    grille = pd.DataFrame({
        "Inclure": True, "ID": lignes["_id"].values, "Code Article": lignes["Code Article"].map(as_text).values,
        "Désignation": lignes["Désignation"].map(as_text).values, "Référence": lignes["Référence"].map(as_text).values,
        "Code parc": lignes["Code_Parc"].map(as_text).values,
        "Unité": lignes["Colisage"].map(as_text).values, "Reste DA": lignes["Reste à commander"].values,
        "Quantité": lignes["Reste à commander"].values,
        "Prix unitaire HT": [prix_tcp.get(i) for i in lignes["_id"]], "Remise %": 0.0, "TVA %": taux})
    lu = st.session_state.get(cle_ia) or {}
    if lu:
        for c, champ in (("Prix unitaire HT", "prix_unitaire_ht"), ("Remise %", "remise_pct"), ("TVA %", "tva_pct"),
                         ("Quantité", "quantite")):
            grille[c] = [to_num(lu[i][champ]) if i in lu and lu[i].get(champ) not in (None, "") else v
                         for i, v in zip(lignes["_id"], grille[c])]
    refs_l = [prix.colonnes_ref(prix.ref_article(ctx, l["Code Article"], l["Désignation"], l["Référence"],
                                                 l["Colisage"])) for _, l in lignes.iterrows()]
    grille.insert(grille.columns.get_loc("Prix unitaire HT"), "Dernier prix", [x["Dernier prix"] for x in refs_l])
    grille.insert(grille.columns.get_loc("Prix unitaire HT"), "Meilleur prix passé", [x["Meilleur prix"] for x in refs_l])
    grille.insert(grille.columns.get_loc("Prix unitaire HT"), "Meilleur 12 mois", [x["Meilleur 12 mois"] for x in refs_l])
    grille.insert(grille.columns.get_loc("Prix unitaire HT"), "Prix moyen passé", [x["Prix moyen"] for x in refs_l])
    est = ctx.load("ESTIMATIONS")  # BC estimatif (tarification IA) de cette DA : repère de négociation
    if len(est):
        est = est.sort_values("Créé le").drop_duplicates(subset=["ID_Ligne_DA"], keep="last")
        pe = dict(zip(est["ID_Ligne_DA"].map(as_text), est["PU estimé HT"].map(to_num)))
        if any(i in pe for i in grille["ID"]):
            grille.insert(grille.columns.get_loc("Prix unitaire HT"), "Estimé IA",
                          [fmt_montant(pe[i]) if pe.get(i) else "" for i in grille["ID"]])
    if t:  # seules les lignes attribuées à ce fournisseur dans le TCP sont cochées
        grille["Inclure"] = grille["ID"].map(lambda i: i in prix_tcp)
    if lu:  # consigne de l'IA : lignes à exclure / à inclure
        grille["Inclure"] = [bool(lu[i]["inclure"]) if i in lu and lu[i].get("inclure") is not None else v
                             for i, v in zip(grille["ID"], grille["Inclure"])]
    ed = st.data_editor(
        grille, hide_index=True, width="stretch", key=f"bc-grille-{k}-{st.session_state.get(cle_ia + '-v', 0)}",
        disabled=["Désignation", "Reste DA", "Dernier prix", "Meilleur prix passé", "Meilleur 12 mois",
                  "Prix moyen passé", "Estimé IA"],
        column_config={"ID": None, "Code Article": None,
                       "Inclure": st.column_config.CheckboxColumn("✓", width="small"),
                       "Unité": st.column_config.SelectboxColumn(options=sorted(set(COLISAGES) | set(grille["Unité"]))),
                       "Reste DA": st.column_config.NumberColumn(format="%.2f"),
                       "Quantité": st.column_config.NumberColumn(min_value=0.0, format="%.2f"),
                       "Prix unitaire HT": st.column_config.NumberColumn("P.U. HT (FCFA)", min_value=0.0, format="%.0f"),
                       "Remise %": st.column_config.NumberColumn(min_value=0.0, max_value=100.0, format="%.1f"),
                       "TVA %": st.column_config.NumberColumn("TVA %", min_value=0.0, max_value=100.0, step=0.5,
                                                              format="%.1f", help="Taux de TVA de l'article (0 si exonéré)")})
    st.caption(f"TVA proposée à {fmt_montant(taux, 1).rstrip('0').rstrip(',')} % sur chaque ligne : modifiez-la "
               "article par article dans la colonne « TVA % » (0 pour un article exonéré).")

    # ---- articles hors DA
    extra_key = f"bc_extra_{k}"
    st.session_state.setdefault(extra_key, [])
    with st.expander(f"Ajouter un article hors DA ({len(st.session_state[extra_key])})"):
        des, ref, code, col_def, cles = ctx.picker(f"bcx-{k}")
        with st.form(f"bcx-form-{k}-{des}-{ref}", clear_on_submit=True):
            a1, a2, a3, a4, a5, a6 = st.columns(6)
            tva_x = a6.number_input("TVA %", min_value=0.0, max_value=100.0, value=float(taux), step=0.5)
            parc_x = a5.text_input("Code parc", placeholder="Facultatif")
            un = a1.selectbox("Unité", COLISAGES, index=COLISAGES.index(col_def) if col_def in COLISAGES else 0)
            q = a2.number_input("Quantité", min_value=0.0, value=1.0, step=1.0)
            pu = a3.number_input("P.U. HT", min_value=0.0, step=100.0)
            rem = a4.number_input("Remise %", min_value=0.0, max_value=100.0, step=1.0)
            if st.form_submit_button("Ajouter au BC"):
                if des and q > 0:
                    st.session_state[extra_key].append({"ID": "", "Code Article": code or "", "Désignation": des,
                                                        "Référence": ref, "Code parc": parc_x.strip().upper(),
                                                        "Unité": un, "Quantité": q,
                                                        "Prix unitaire HT": pu, "Remise %": rem, "TVA %": tva_x})
                    for c in cles:
                        st.session_state.pop(c, None)
                    st.rerun()
                else:
                    st.error("Désignation et quantité obligatoires.")
        for i, x in enumerate(st.session_state[extra_key]):
            a, b = st.columns([6, 1])
            a.write(f"{x['Désignation']} {x['Référence']} — {x['Quantité']:g} {x['Unité']} × "
                    f"{fmt_montant(x['Prix unitaire HT'])}")
            if b.button("✕", key=f"bcx-del-{k}-{i}"):
                st.session_state[extra_key].pop(i)
                st.rerun()

    sel = ed.loc[ed["Inclure"].astype(bool) & (ed["Quantité"].map(to_num) > 0)].to_dict("records")
    tout = sel + st.session_state[extra_key]
    _controle_bc(ctx, tout)
    rg = _remise_globale(f"bc-rg-{k}-{ev}", totaux(tout, taux)["Total HT brut"], to_num(ent.get("remise_globale")))
    tot = totaux(tout, taux, remise_globale=rg)
    _afficher_totaux(tot)
    depasse = [x for x in sel if to_num(x["Quantité"]) > to_num(x["Reste DA"]) + 1e-9]
    ok_dep = True
    if depasse:
        st.warning("Quantité supérieure au reste de la DA pour : " + ", ".join(x["Désignation"] for x in depasse))
        ok_dep = st.checkbox("Je confirme le dépassement (justifier dans Observations)", key=f"bc-dep-{k}")
    if st.button(f"Émettre le BC ({len(tout)} ligne(s))", type="primary", disabled=not tout, key=f"bc-save-{k}"):
        erreurs = []
        if not four:
            erreurs.append("Choisissez ou saisissez le fournisseur.")
        if not cond:
            erreurs.append("Choisissez les conditions de règlement.")
        if not four:
            erreurs.append("Choisissez le fournisseur.")
        sans_prix = [x["Désignation"] for x in tout if to_num(x["Prix unitaire HT"]) <= 0]
        if sans_prix:
            erreurs.append("Prix manquant pour : " + ", ".join(sans_prix))
        if depasse and (not ok_dep or not obs.strip()):
            erreurs.append("Dépassement de quantité : cochez la confirmation et justifiez dans Observations.")
        if erreurs:
            for e in erreurs:
                st.error(e)
            return
        entete = {"da": da, "four": as_text(four).upper(), "date": date_bc, "cond": as_text(cond),
                  "parc": ", ".join(dict.fromkeys(as_text(x.get("Code parc")) for x in tout if as_text(x.get("Code parc")))),
                  "magasin": magasin.strip(), "obs": obs.strip(),
                  "taux": _taux_entete(tout, taux), "tot": tot, "id_tcp": id_tcp, "tcp": t}
        _enregistre_bc(ctx, entete, tout)
        st.session_state.pop(extra_key, None)
        st.rerun()


def _controle_bc(ctx, tout: list[dict]):
    """Écart de chaque prix saisi (net de remise) avec le prix moyen passé de l'article."""
    lignes = [l for l in tout if to_num(l.get("Prix unitaire HT")) > 0]
    if not lignes:
        return
    ctl = prix.controle_lignes(ctx, lignes, prix.seuil(params(ctx)))
    _alerte_prix(ctx, [(r["Désignation"], r["P.U. net saisi"],
                        {"moyenne": r["_ref"], "indicatif": r["_niv"] == "indicatif"} if r["_ref"] else None)
                       for _, r in ctl.iterrows()])
    avec = ctl.loc[ctl["_ref"].notna()]
    if len(avec):
        with st.expander(f"Contrôle des prix : {len(avec)}/{len(ctl)} article(s) avec un prix passé"):
            st.dataframe(avec.assign(**{"P.U. net saisi": avec["P.U. net saisi"].map(fmt_montant)})
                         [["Désignation", "Référence", "P.U. net saisi", "Dernier prix", "Meilleur prix", "Prix moyen",
                           "Achats", "Écart vs moyenne"]], hide_index=True, width="stretch")
            st.caption("🟢 ≤ +5 % · 🟠 +5 à +{0:g} % · 🔴 > +{0:g} % · ⚪ indicatif (transport, frais, réparations, "
                       "locations) · ⚠ un seul achat connu".format(prix.seuil(params(ctx))))


def _taux_entete(lignes: list[dict], defaut: float):
    """Taux affiché en en-tête du BC : le taux commun, ou « Mixte » si les articles ont des taux différents."""
    taux = {to_num(l.get("TVA %", defaut)) for l in lignes}
    return (taux.pop() if len(taux) == 1 else "Mixte") if taux else defaut


def _ref_ligne(ctx, l: dict) -> dict:
    """Prix de référence et écart mémorisés sur la ligne de BC (trace pour la validation et l'audit)."""
    s = prix.ref_article(ctx, l.get("Code Article"), l.get("Désignation"), l.get("Référence"), l.get("Unité"))
    pu = to_num(l.get("Prix unitaire HT")) * (1 - to_num(l.get("Remise %")) / 100)
    e = prix.ecart(pu, s)
    if e is None:
        return {"Prix réf. HT": "", "Écart prix %": ""}
    return {"Prix réf. HT": round(s["moyenne"], 2),
            "Écart prix %": "" if s.get("indicatif") else round(e, 1)}


def _enregistre_bc(ctx, e: dict, lignes: list[dict]):
    store = ctx.get_store()
    with st.spinner("Émission du BC…"):
        pr = store.read("PARAMETRES")  # lecture directe : numéro toujours à jour
        pv = dict(PARAMETRES_DEFAUT)
        pv.update({as_text(r["Paramètre"]): as_text(r["Valeur"]) for _, r in pr.iterrows()})
        num = int(to_num(pv.get("Prochain N° BC")) or 1)
        existants = set(store.read("BC")["N° BC"].map(as_text))
        numero = numero_bc(pv.get("Préfixe BC", "BC-"), num)
        while numero in existants:
            num += 1
            numero = numero_bc(pv.get("Préfixe BC", "BC-"), num)
        store.update("PARAMETRES", "Paramètre", "Prochain N° BC", {"Valeur": str(num + 1)})
        id_bc = nouvel_id()
        da = e["da"]
        d = e["date"].isoformat()
        rows = []
        for i, l in enumerate(lignes, start=1):
            rows.append({"ID_LigneBC": nouvel_id(10), "ID_BC": id_bc, "N° BC": numero, "N° Ligne": i,
                         "ID_Ligne_DA": as_text(l.get("ID")), "Code Article": as_text(l.get("Code Article")),
                         "Désignation": as_text(l["Désignation"]), "Référence": as_text(l.get("Référence")),
                         "Code_Parc": as_text(l.get("Code parc")).upper(), "Unité": as_text(l.get("Unité")), "Quantité": to_num(l["Quantité"]),
                         "Prix unitaire HT": to_num(l["Prix unitaire HT"]), "Remise %": to_num(l.get("Remise %")),
                         "TVA %": to_num(l.get("TVA %")), "Montant TVA": round(tva_ligne(l), 2),
                         "Montant HT": montant_ligne(l["Quantité"], l["Prix unitaire HT"], l.get("Remise %")),
                         "Fournisseur": e["four"], "Date BC": d, "Chantier": as_text(da["Chantier"]),
                         "N° DA": as_text(da["N° DA"]), **_ref_ligne(ctx, l)})
        bc = {"ID_BC": id_bc, "N° BC": numero, "Date BC": d, "ID_DA": da["_id"], "N° DA": as_text(da["N° DA"]),
              "Chantier": as_text(da["Chantier"]), "Code Parc": e["parc"], "Magasin": e["magasin"],
              "Fournisseur": e["four"], "Condition règlement": e["cond"], "Total HT": e["tot"]["Total HT"],
              "Taux TVA": e["taux"], "Montant TVA": e["tot"]["Montant TVA"], "Total TTC": e["tot"]["Total TTC"],
              "Total HT brut": e["tot"].get("Total HT brut", e["tot"]["Total HT"]),
              "Remise globale %": e["tot"].get("Remise globale %", 0),
              "Remise globale (F)": e["tot"].get("Remise globale (F)", 0),
              "Statut": "Émis", "Acheteur": ctx.user["Nom"], "Validé par": "", "Date validation": "",
              "Motif rejet": "", "ID_TCP": e["id_tcp"], "N° TCP": as_text((e["tcp"] or {}).get("N° TCP")),
              "Observations": e["obs"], "Créé le": maintenant()}
        store.append("BC_LIGNES", rows)
        store.append("BC", [bc])
        maj_statut_tcp(ctx, e["id_tcp"])
        _ajoute_fournisseurs(ctx, [e["four"]])
        maj_lignes_da(ctx, {r["ID_Ligne_DA"] for r in rows if r["ID_Ligne_DA"]})
        ctx.refresh()
    st.session_state.bc_ok = {"numero": numero, "pdf": build_bc_pdf(bc, rows, params(ctx),
                                                                    ctx.refs()["chantiers"].get(bc["Chantier"], bc["Chantier"]))}
    if e["id_tcp"]:  # TCP multi-fournisseurs : on reste sur la DA et le TCP pour le BC suivant
        st.session_state.bc_ok["suite"] = (da["_id"], e["id_tcp"])
    for key in ("bc-da", "bc-tcp"):
        st.session_state.pop(key, None)


def _filtre_bc(ctx, bc: pd.DataFrame, key: str, defaut=None) -> pd.DataFrame:
    c1, c2, c3, c4 = st.columns(4)
    sts = c1.multiselect("Statut", STATUTS_BC, default=defaut, key=f"{key}-st", placeholder="Tous")
    noms = ctx.refs()["chantiers"]
    chs = c2.multiselect("Chantier", sorted(set(bc["Chantier"].map(as_text)) - {""},
                                            key=lambda c: noms.get(c, c)),
                         format_func=lambda c: noms.get(c, c), key=f"{key}-ch", placeholder="Tous")
    fo = c3.multiselect("Fournisseur", sorted(set(bc["Fournisseur"].map(as_text)) - {""}), key=f"{key}-fo",
                        placeholder="Tous")
    q = c4.text_input("N° BC, N° DA ou chantier", key=f"{key}-q")
    if sts:
        bc = bc.loc[bc["Statut"].isin(sts)]
    if chs:
        bc = bc.loc[bc["Chantier"].map(as_text).isin(chs)]
    if fo:
        bc = bc.loc[bc["Fournisseur"].map(as_text).isin(fo)]
    if q.strip():
        s = q.strip().lower()
        bc = bc.loc[bc[["N° BC", "N° DA", "Chantier"]].astype(str).apply(
            lambda r: s in " ".join(r).lower(), axis=1).astype(bool)]
    return bc.sort_values("Créé le", ascending=False)


def _ecarts_lignes(ctx, l: pd.DataFrame) -> list[tuple]:
    """(écart %, niveau, prix réf.) de chaque ligne de BC : valeur mémorisée à l'émission, sinon calculée."""
    sp = prix.seuil(params(ctx))
    out = []
    for _, r in l.iterrows():
        e_mem, ref_mem = as_text(r.get("Écart prix %")), to_num(r.get("Prix réf. HT"))
        if e_mem:
            e = to_num(e_mem)
            out.append((e, prix.niveau(e, {}, sp), ref_mem))
            continue
        if ref_mem:  # famille non comparable : prix réf. mémorisé sans écart
            out.append((None, "indicatif", ref_mem))
            continue
        s = prix.ref_article(ctx, r.get("Code Article"), r.get("Désignation"), r.get("Référence"), r.get("Unité"))
        e = prix.ecart(to_num(r.get("Prix unitaire HT")) * (1 - to_num(r.get("Remise %")) / 100), s)
        out.append((e, prix.niveau(e, s, sp), s["moyenne"] if s and not s.get("autre_unite") else None))
    return out


def alertes_bc(ctx, ids: set[str]) -> dict[str, str]:
    """Résumé des écarts de prix par BC : « 🔴 +38 % (2) » = 2 articles au-delà du seuil, écart max +38 %."""
    bl = ctx.load("BC_LIGNES")
    bl = bl.loc[bl["ID_BC"].map(as_text).isin(ids).astype(bool)]
    out = {}
    for i, l in bl.groupby(bl["ID_BC"].map(as_text)):
        ec = [(e, n) for e, n, _ in _ecarts_lignes(ctx, l) if e is not None and n != "indicatif"]
        if not ec:
            out[i] = ""
            continue
        emax = max(e for e, _ in ec)
        nr = sum(1 for _, n in ec if n == "rouge")
        niv = "rouge" if nr else ("orange" if any(n == "orange" for _, n in ec) else "vert")
        out[i] = f"{prix.PASTILLE[niv]} {emax:+.0f} %" + (f" ({nr})" if nr else "")
    return out


def _table_bc(bc: pd.DataFrame) -> pd.DataFrame:
    v = bc.copy()
    v["Date"] = v["Date BC"].map(fmt_date)
    v["Total TTC (F)"] = v["Total TTC"].map(fmt_montant)
    return v


def _liste_bc(ctx, key: str = "lbc"):
    """Liste des BC (tous statuts, y compris en attente de validation) : revoir, télécharger, ZIP de plusieurs BC."""
    if st.session_state.get("lbc_msg"):
        st.success(st.session_state.pop("lbc_msg"))
    bc = ctx.load("BC")
    if not len(bc):
        st.info("Aucun bon de commande.")
        return
    f = _filtre_bc(ctx, bc, key)
    c1, c2 = st.columns([2, 1])
    dates = f["Date BC"].map(to_date)
    valides = [d for d in dates if d]
    if valides:
        per = c1.date_input("Période (date du BC)", value=(min(valides), max(valides)), format="DD/MM/YYYY",
                            key=f"{key}-per")
        if isinstance(per, (list, tuple)) and len(per) == 2:
            f = f.loc[dates.map(lambda d: d is not None and per[0] <= d <= per[1]).astype(bool)]
    f = f.head(500)
    c2.metric("BC affichés", len(f), help=f"Total TTC {fmt_montant(f['Total TTC'].map(to_num).sum())} F")
    v = _table_bc(f)
    st.caption("Cliquez sur une ligne pour revoir le BC et le télécharger (même s'il n'est pas encore validé : le "
               "PDF porte alors la mention « En attente de validation »). Cochez plusieurs lignes pour un ZIP.")
    ev = st.dataframe(v[["N° BC", "Date", "N° DA", "Chantier", "Fournisseur", "Total TTC (F)", "Statut", "Acheteur",
                         "Validé par", "Motif rejet"]], hide_index=True, width="stretch", on_select="rerun",
                      selection_mode="multi-row", key=f"{key}-tab-{len(f)}")
    rows = list(ev.selection.rows) if ev and ev.selection else []
    choisis = f.iloc[rows] if rows else f.iloc[0:0]
    if len(choisis) > 1:
        import zipfile
        bl = ctx.load("BC_LIGNES")
        if st.button(f"📦 Préparer le ZIP des {len(choisis)} BC", key=f"{key}-zipprep"):
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
                for _, r in choisis.iterrows():
                    l = bl.loc[bl["ID_BC"].map(as_text) == as_text(r["ID_BC"])].sort_values("N° Ligne")
                    z.writestr(f"{as_text(r['N° BC'])}{'_ANNULE' if as_text(r['Statut']) == 'Annulé' else ''}.pdf",
                               pdf_bc(ctx, r.to_dict(), l.to_dict("records")))
            st.session_state[f"{key}-zip"] = buf.getvalue()
        if st.session_state.get(f"{key}-zip"):
            st.download_button(f"Télécharger le ZIP ({len(choisis)} BC)", st.session_state[f"{key}-zip"],
                               file_name=f"BC_{date.today():%Y%m%d}.zip", mime="application/zip", type="primary",
                               key=f"{key}-zipdl")
    else:
        st.session_state.pop(f"{key}-zip", None)
    if len(choisis):
        st.divider()
        detail_bc(ctx, choisis.iloc[-1].to_dict(), key, annuler=True)


def _vue_liste_bc(ctx):
    _liste_bc(ctx, "lbc")


def detail_bc(ctx, b: dict, key: str, annuler: bool = False):
    bl = ctx.load("BC_LIGNES")
    l = bl.loc[bl["ID_BC"].map(as_text) == as_text(b["ID_BC"])].sort_values("N° Ligne")
    st.markdown(f"**{as_text(b['N° BC'])}** · {as_text(b['Fournisseur'])} · DA {as_text(b['N° DA'])} · "
                f"**{as_text(b['Statut'])}**")
    st.caption(f"{fmt_date(b['Date BC'])} · {as_text(b['Condition règlement'])} · émis par {as_text(b['Acheteur'])}"
               + (f" · TCP {as_text(b['N° TCP'])}" if as_text(b.get("N° TCP")) else ""))
    v = l[["Désignation", "Référence", "Code_Parc", "Unité", "Quantité", "Prix unitaire HT", "Remise %",
           "Montant HT", "TVA %", "Qté livrée", "Date livraison"]].rename(columns={"Code_Parc": "Code parc"}).copy()
    v["Date livraison"] = v["Date livraison"].map(fmt_date)
    v["Qté livrée"] = v["Qté livrée"].map(lambda x: f"{to_num(x):g}" if as_text(x) else "")
    ec = _ecarts_lignes(ctx, l)
    v.insert(v.columns.get_loc("Montant HT"), "Prix moyen passé", [fmt_montant(r) if r else "" for _, _, r in ec])
    v.insert(v.columns.get_loc("Montant HT"), "Écart prix", [prix.fmt_ecart(e, n) if n != "indicatif" else
                                                              ("⚪ indicatif" if r else "") for e, n, r in ec])
    v["Prix unitaire HT"] = v["Prix unitaire HT"].map(fmt_montant)
    v["Montant HT"] = v["Montant HT"].map(fmt_montant)
    st.dataframe(v, hide_index=True, width="stretch")
    st.caption(f"Total HT {fmt_montant(b['Total HT'])} · TVA {fmt_montant(b['Montant TVA'])} · "
               f"**Total TTC {fmt_montant(b['Total TTC'])} FCFA**")
    if as_text(b.get("Motif rejet")):
        st.warning(f"Motif du rejet : {as_text(b['Motif rejet'])}")
    statut = as_text(b["Statut"])
    nom = f"{as_text(b['N° BC'])}{'_ANNULE' if statut == 'Annulé' else ''}.pdf"
    c1, c2 = st.columns(2)
    c1.download_button("Télécharger / imprimer le BC", pdf_bc(ctx, b, l.to_dict("records")), file_name=nom,
                       mime="application/pdf", type="primary", key=f"{key}-pdf")
    admin = ctx.user.get("Rôle") == "Admin"
    if admin and statut in ("Émis", "Rejeté", "Validé"):  # l'admin modifie tout BC, quel que soit l'émetteur
        modifier_bc(ctx, b, l, suffixe=f"-{key}")
    elif not admin and statut in ("Émis", "Rejeté", "Validé"):
        c2.caption("Modification et annulation des BC : administrateur uniquement.")
    if admin and statut in ("Émis", "Rejeté"):
        if c2.button("Annuler ce BC (libère les quantités de la DA)", key=f"{key}-ann"):
            ctx.get_store().update("BC", "ID_BC", as_text(b["ID_BC"]), {"Statut": "Annulé"})
            maj_lignes_da(ctx, {as_text(x) for x in l["ID_Ligne_DA"] if as_text(x)})
            maj_statut_tcp(ctx, as_text(b.get("ID_TCP")))
            ctx.refresh(False)
            st.rerun()
    if admin and statut == "Validé":
        with c2.popover("↩ Remettre en Émis"):
            st.caption("La validation est effacée : le BC repart dans « Validation BC » et doit être validé à nouveau. "
                       "Impossible si une livraison ou un enlèvement est déjà enregistré.")
            if st.button("Confirmer la remise en Émis", type="primary", key=f"{key}-reemis"):
                err = remettre_emis(ctx, as_text(b["ID_BC"]))
                if err:
                    st.error(err)
                else:
                    msg = f"BC {as_text(b['N° BC'])} remis en « Émis » : il est à valider à nouveau."
                    st.session_state["vbc_msg" if key == "vbc" else "lbc_msg"] = msg
                    st.rerun()


def remettre_emis(ctx, id_bc: str) -> str:
    """Admin : BC validé -> Émis (validation effacée). Contrôles sur la base à jour ; renvoie l'erreur, "" si fait."""
    if ctx.user.get("Rôle") != "Admin":
        return "Action réservée à l'administrateur."
    store = ctx.get_store()
    bc = store.read("BC")
    bc = bc.loc[bc["ID_BC"].map(as_text) == id_bc]
    if not len(bc) or as_text(bc.iloc[0]["Statut"]) != "Validé":
        return "Ce BC n'est plus « Validé » : actualisez la page."
    bl, lv, en = store.read("BC_LIGNES"), store.read("LIVRAISONS"), store.read("ENLEVEMENTS")
    livre = (bl.loc[bl["ID_BC"].map(as_text) == id_bc, "Qté livrée"].map(to_num) > 0).any()
    if livre or (lv["ID_BC"].map(as_text) == id_bc).any():
        return "Livraison déjà enregistrée sur ce BC : il ne peut plus repasser en Émis."
    if ((en["ID_BC"].map(as_text) == id_bc) & (en["Statut"].map(as_text) != "Annulé")).any():
        return "Enlèvement déjà enregistré sur ce BC : il ne peut plus repasser en Émis."
    store.update("BC", "ID_BC", id_bc, {
        "Statut": "Émis", "Validé par": "", "Date validation": "", "Validé le": "", "Validé en tant que": "",
        "Motif rejet": "", "Modifié le": maintenant(), "Modifié par": ctx.user.get("Nom", "")})
    ctx.refresh(False)
    return ""


def modifier_bc(ctx, b: dict, l: pd.DataFrame, suffixe: str = ""):
    """Modification d'un BC (admin, ou correction d'un BC rejeté) : fournisseur, quantités, prix, remises, TVA,
    codes parc, lignes retirées, conditions, magasin, observations. Un BC rejeté repart en validation."""
    id_bc, rejete = as_text(b["ID_BC"]), as_text(b["Statut"]) == "Rejeté"
    valide = as_text(b["Statut"]) == "Validé"  # seul l'admin modifie un BC validé ; il reste validé
    with st.expander("✏️ Corriger et renvoyer le BC en validation" if rejete else
                     "✏️ Modifier ce BC (admin — BC validé)" if valide else "✏️ Modifier ce BC", expanded=rejete):
        if valide:
            st.warning("BC déjà validé : la modification est enregistrée à votre nom, le BC reste validé. "
                       "Les quantités ne peuvent pas descendre sous les quantités déjà livrées.")
        p = params(ctx)
        conds = conditions(ctx)
        four_act = as_text(b.get("Fournisseur")).upper()
        fours = fournisseurs(ctx)
        if four_act and four_act not in fours:
            fours = [four_act] + fours
        c1, c2 = st.columns(2)
        four = c1.selectbox("Fournisseur", fours, index=fours.index(four_act) if four_act in fours else None,
                            accept_new_options=True, placeholder="Choisir ou saisir un nouveau fournisseur",
                            key=f"mbc-four-{id_bc}{suffixe}")
        four = as_text(four).strip().upper()
        if four and four != four_act:
            c1.caption(f"Changement : {four_act or '—'} → **{four}** (BC, lignes et réceptions déjà saisies).")
        cond_act = as_text(b["Condition règlement"])
        opts = conds if cond_act in conds or not cond_act else conds + [cond_act]
        cond = c2.selectbox("Conditions de règlement", opts, index=opts.index(cond_act) if cond_act in opts else None,
                            accept_new_options=True, key=f"mbc-cond-{id_bc}{suffixe}")
        magasin = st.text_input("Magasin", value=as_text(b.get("Magasin")), key=f"mbc-mag-{id_bc}{suffixe}")
        obs = st.text_input("Observations", value=as_text(b.get("Observations")), key=f"mbc-obs-{id_bc}{suffixe}")

        # quantité maximale par ligne de DA : quantité DA - commandé dans les autres BC actifs
        bc_all, bl_all = ctx.load("BC"), ctx.load("BC_LIGNES")
        actifs = set(bc_all.loc[bc_all["Statut"].map(as_text).isin(BC_ACTIFS).astype(bool), "ID_BC"].map(as_text))
        autres = bl_all.loc[bl_all["ID_BC"].map(as_text).isin(actifs - {id_bc}).astype(bool)]
        deja = autres.groupby(autres["ID_Ligne_DA"].map(as_text))["Quantité"].apply(lambda x: sum(map(to_num, x)))
        lgda = ctx.load("HISTORIQUE_ARTICLES")
        qda = dict(zip(lgda["ID_Ligne"].map(as_text), lgda["Quantité"].map(to_num)))
        v = pd.DataFrame({
            "ID_LigneBC": l["ID_LigneBC"].map(as_text).values, "ID_Ligne_DA": l["ID_Ligne_DA"].map(as_text).values,
            "Code Article": l["Code Article"].map(as_text).values,
            "Désignation": l["Désignation"].map(as_text).values, "Référence": l["Référence"].map(as_text).values,
            "Code parc": l["Code_Parc"].map(as_text).values, "Unité": l["Unité"].map(as_text).values,
            "Max DA": [round(qda[i] - deja.get(i, 0), 2) if i in qda else None for i in l["ID_Ligne_DA"].map(as_text)],
            "Quantité": l["Quantité"].map(to_num).values, "Prix unitaire HT": l["Prix unitaire HT"].map(to_num).values,
            "Remise %": l["Remise %"].map(to_num).values, "TVA %": l["TVA %"].map(to_num).values})
        st.caption("Modifiez le tableau. Pour retirer un article : cochez la ligne puis 🗑 (ou quantité 0). "
                   "« Max DA » = reste de la DA non commandé dans les autres BC.")
        ed = st.data_editor(
            v, hide_index=True, width="stretch", key=f"mbc-ed-{id_bc}{suffixe}", num_rows="delete",
            disabled=["Désignation", "Référence", "Max DA"],
            column_config={"ID_LigneBC": None, "ID_Ligne_DA": None, "Code Article": None,
                           "Unité": st.column_config.SelectboxColumn(options=sorted(set(COLISAGES) | set(v["Unité"]))),
                           "Max DA": st.column_config.NumberColumn(format="%.2f"),
                           "Quantité": st.column_config.NumberColumn(min_value=0.0, format="%.2f"),
                           "Prix unitaire HT": st.column_config.NumberColumn("P.U. HT (FCFA)", min_value=0.0,
                                                                             format="%.0f"),
                           "Remise %": st.column_config.NumberColumn(min_value=0.0, max_value=100.0, format="%.1f"),
                           "TVA %": st.column_config.NumberColumn(min_value=0.0, max_value=100.0, format="%.1f")})
        ed = ed.dropna(subset=["ID_LigneBC"])
        gardees = ed.loc[ed["Quantité"].map(to_num) > 0].to_dict("records")
        _controle_bc(ctx, gardees)
        taux = to_num(p.get("Taux TVA (%)"))
        rg = _remise_globale(f"mbc-rg-{id_bc}{suffixe}", totaux(gardees, taux)["Total HT brut"],
                             to_num(b.get("Remise globale %")))
        tot = totaux(gardees, taux, remise_globale=rg)
        _afficher_totaux(tot, to_num(b["Total HT"]))
        depasse = [x["Désignation"] for x in gardees
                   if x["Max DA"] is not None and x["Max DA"] == x["Max DA"] and to_num(x["Quantité"]) > to_num(x["Max DA"]) + 1e-9]
        ok_dep = True
        if depasse:
            st.warning("Quantité supérieure au reste de la DA pour : " + ", ".join(depasse))
            ok_dep = st.checkbox("Je confirme le dépassement (justifier dans Observations)", key=f"mbc-dep-{id_bc}{suffixe}")
        libelle = "Renvoyer le BC corrigé en validation" if rejete else "Enregistrer les modifications du BC"
        if not st.button(libelle, type="primary", key=f"mbc-go-{id_bc}{suffixe}"):
            return
        erreurs = []
        if not gardees:
            erreurs.append("Le BC doit garder au moins un article (sinon, annulez-le).")
        if not cond:
            erreurs.append("Choisissez les conditions de règlement.")
        if not four:
            erreurs.append("Choisissez le fournisseur.")
        sans_prix = [x["Désignation"] for x in gardees if to_num(x["Prix unitaire HT"]) <= 0]
        if sans_prix:
            erreurs.append("Prix manquant pour : " + ", ".join(sans_prix))
        if depasse and (not ok_dep or not obs.strip()):
            erreurs.append("Dépassement de quantité : cochez la confirmation et justifiez dans Observations.")
        store = ctx.get_store()
        frais = store.read("BC")
        frais = frais.loc[frais["ID_BC"].map(as_text) == id_bc]
        livre = dict(zip(l["ID_LigneBC"].map(as_text), l["Qté livrée"].map(to_num)))
        sous_livre = [x["Désignation"] for x in ed.to_dict("records")
                      if to_num(x["Quantité"]) < livre.get(as_text(x["ID_LigneBC"]), 0) - 1e-9]
        sous_livre += [d for i, d in zip(l["ID_LigneBC"].map(as_text), l["Désignation"])
                       if i not in set(ed["ID_LigneBC"]) and livre.get(i, 0) > 0]
        if sous_livre:
            erreurs.append("Quantité inférieure à la quantité déjà livrée : " + ", ".join(map(as_text, sous_livre)))
        permis = ("Émis", "Rejeté", "Validé") if valide else ("Émis", "Rejeté")
        if len(frais) and as_text(frais.iloc[0]["Statut"]) not in permis:
            erreurs.append(f"Ce BC est maintenant « {as_text(frais.iloc[0]['Statut'])} » : il n'est plus modifiable.")
        if erreurs:
            for e in erreurs:
                st.error(e)
            return
        changes = {}
        for x in ed.to_dict("records"):
            ligne = {"Code_Parc": as_text(x["Code parc"]).upper(), "Unité": as_text(x["Unité"]),
                     "Quantité": to_num(x["Quantité"]), "Prix unitaire HT": to_num(x["Prix unitaire HT"]),
                     "Remise %": to_num(x["Remise %"]), "TVA %": to_num(x["TVA %"])}
            if ligne["Quantité"] <= 0:
                changes[x["ID_LigneBC"]] = {"Statut livraison": LIGNE_BC_RETIREE, "Quantité": 0, "Montant HT": 0,
                                            "Montant TVA": 0, "Fournisseur": four}
                continue
            ligne.update({"Montant HT": montant_ligne(x["Quantité"], x["Prix unitaire HT"], x["Remise %"]),
                          "Montant TVA": round(tva_ligne(x), 2), "Fournisseur": four,
                          **_ref_ligne(ctx, x)})
            changes[x["ID_LigneBC"]] = ligne
        for idl in set(v["ID_LigneBC"]) - set(ed["ID_LigneBC"]):  # lignes supprimées du tableau
            changes[idl] = {"Statut livraison": LIGNE_BC_RETIREE, "Quantité": 0, "Montant HT": 0, "Montant TVA": 0}
        with st.spinner("Enregistrement…"):
            store.update_many("BC_LIGNES", "ID_LigneBC", changes)
            if four != four_act:
                _ajoute_fournisseurs(ctx, [four])
                lv = store.read("LIVRAISONS")
                ids_lv = lv.loc[lv["ID_BC"].map(as_text) == id_bc, "ID_Livraison"].map(as_text)
                if len(ids_lv):
                    store.update_many("LIVRAISONS", "ID_Livraison", {i: {"Fournisseur": four} for i in ids_lv})
            store.update("BC", "ID_BC", id_bc, {
                "Fournisseur": four, "Condition règlement": as_text(cond), "Magasin": magasin.strip(), "Observations": obs.strip(),
                "Code Parc": ", ".join(dict.fromkeys(as_text(x["Code parc"]).upper() for x in gardees
                                                     if as_text(x["Code parc"]))),
                "Total HT": tot["Total HT"], "Montant TVA": tot["Montant TVA"], "Total TTC": tot["Total TTC"],
                "Total HT brut": tot["Total HT brut"], "Remise globale %": tot["Remise globale %"],
                "Remise globale (F)": tot["Remise globale (F)"],
                "Taux TVA": _taux_entete(gardees, taux), "Modifié le": maintenant(), "Modifié par": ctx.user.get("Nom", ""),
                **({} if valide else {"Statut": "Émis", "Motif rejet": "", "Validé par": "", "Date validation": "",
                                       "Validé le": "", "Validé en tant que": ""})})
            maj_lignes_da(ctx, {as_text(i) for i in v["ID_Ligne_DA"] if as_text(i)})
            maj_statut_tcp(ctx, as_text(b.get("ID_TCP")))
            if valide:
                maj_livraisons(ctx, {id_bc})
            ctx.refresh(False)
        st.session_state["lbc_msg"] = (f"BC {as_text(b['N° BC'])} modifié" +
                                       (" et renvoyé en validation." if rejete else "."))
        st.rerun()


# =========================================================================== suivi des livraisons
def _statut_liv(cmd: float, liv: float) -> str:
    if liv <= 0:
        return "Non livré"
    return "Livré" if liv + 1e-9 >= cmd else "Partiel"


def maj_livraisons(ctx, ids_bc: set[str]):
    """Recalcule, à partir de l'onglet LIVRAISONS, les quantités livrées et statuts des BC concernés,
    puis le suivi des lignes de DA (lecture directe de la base)."""
    if not ids_bc:
        return
    store = ctx.get_store()
    lv, bl = store.read("LIVRAISONS"), store.read("BC_LIGNES")
    lv = lv.loc[lv["ID_BC"].map(as_text).isin(ids_bc).astype(bool)]
    bl = bl.loc[bl["ID_BC"].map(as_text).isin(ids_bc).astype(bool)
                & (bl["Statut livraison"].map(as_text) != LIGNE_BC_RETIREE)]
    ch_l, ch_b = {}, {}
    for _, l in bl.iterrows():
        g = lv.loc[lv["ID_LigneBC"].map(as_text) == as_text(l["ID_LigneBC"])]
        q = sum(to_num(x) for x in g["Qté livrée"])
        dates = [as_text(x) for x in g["Date livraison"] if as_text(x)]
        ch_l[as_text(l["ID_LigneBC"])] = {"Qté livrée": q if q else "", "Date livraison": max(dates) if dates else "",
                                          "Statut livraison": _statut_liv(to_num(l["Quantité"]), q)}
    for idb in ids_bc:
        lignes = [ch_l[as_text(i)] for i in bl.loc[bl["ID_BC"].map(as_text) == idb, "ID_LigneBC"]]
        sts = {x["Statut livraison"] for x in lignes}
        statut = "Livré" if sts == {"Livré"} else ("Non livré" if sts <= {"Non livré"} else "Partiel")
        dates = [x["Date livraison"] for x in lignes if x["Date livraison"]]
        ch_b[idb] = {"Statut livraison": statut, "Date livraison": max(dates) if dates else ""}
    store.update_many("BC_LIGNES", "ID_LigneBC", ch_l)
    store.update_many("BC", "ID_BC", ch_b)
    maj_lignes_da(ctx, {as_text(x) for x in bl["ID_Ligne_DA"] if as_text(x)})


def _suivi_bc(ctx) -> tuple[pd.DataFrame, pd.DataFrame]:
    """BC actifs avec montants commandés / livrés et reliquats, et leurs lignes."""
    bc, bl = ctx.load("BC"), ctx.load("BC_LIGNES")
    bc = bc.loc[bc["Statut"].map(as_text).isin(BC_ACTIFS).astype(bool)].copy()
    bl = bl.loc[bl["ID_BC"].map(as_text).isin(set(bc["ID_BC"].map(as_text))).astype(bool)].copy()
    bl["Cmd"] = bl["Quantité"].map(to_num).astype(float)  # astype : série vide sans BC actif
    bl["Liv"] = bl["Qté livrée"].map(to_num).astype(float)
    bl["Reste"] = (bl["Cmd"] - bl["Liv"]).clip(lower=0)
    pu = bl.apply(lambda r: montant_ligne(1, r["Prix unitaire HT"], r["Remise %"]), axis=1) if len(bl) else 0
    bl["HT cmd"] = bl["Cmd"] * pu
    bl["HT liv"] = bl[["Liv", "Cmd"]].min(axis=1) * pu
    g = bl.groupby(bl["ID_BC"].map(as_text)).agg(cmd=("HT cmd", "sum"), liv=("HT liv", "sum"))
    bc["_id"] = bc["ID_BC"].map(as_text)
    bc["HT commandé"] = bc["_id"].map(g["cmd"]).fillna(0)
    bc["HT livré"] = bc["_id"].map(g["liv"]).fillna(0)
    bc["Reliquat HT"] = bc["HT commandé"] - bc["HT livré"]
    bc["Livraison"] = bc["Statut livraison"].map(as_text).replace("", "Non livré")
    auj = date.today()
    bc["Âge (j)"] = bc["Date BC"].map(lambda v: (auj - to_date(v)).days if to_date(v) else None)
    return bc, bl


def onglet_livraisons(ctx):
    bc, bl = _suivi_bc(ctx)
    if not len(bc):
        st.info("Aucun bon de commande à suivre.")
        return
    tot = bc["HT commandé"].sum()
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("BC non livrés", int((bc["Livraison"] == "Non livré").sum()))
    k2.metric("BC partiels", int((bc["Livraison"] == "Partiel").sum()))
    k3.metric("Reliquat HT", f"{fmt_montant(bc['Reliquat HT'].sum())} F")
    k4.metric("Taux de service", f"{bc['HT livré'].sum() / tot:.0%}" if tot else "–",
              help="Montant livré / montant commandé (BC émis et validés)")
    if st.session_state.get("liv_msg"):
        st.success(st.session_state.pop("liv_msg"))

    c1, c2, c3 = st.columns(3)
    sts = c1.multiselect("Livraison", ["Non livré", "Partiel", "Livré"], default=["Non livré", "Partiel"], key="liv-st",
                         placeholder="Tous")
    fo = c2.multiselect("Fournisseur", sorted(set(bc["Fournisseur"].map(as_text)) - {""}), key="liv-fo",
                        placeholder="Tous")
    q = c3.text_input("N° BC, N° DA ou chantier", key="liv-q")
    f = bc
    if sts:
        f = f.loc[f["Livraison"].isin(sts)]
    if fo:
        f = f.loc[f["Fournisseur"].map(as_text).isin(fo)]
    if q.strip():
        s = q.strip().lower()
        f = f.loc[f[["N° BC", "N° DA", "Chantier"]].astype(str).apply(lambda r: s in " ".join(r).lower(), axis=1).astype(bool)]
    f = f.sort_values("Date BC").head(300)

    version = st.session_state.get("liv_v", 0)
    import enlevements
    eb, _, _ = enlevements.donnees(ctx)
    enl = dict(zip(eb["_id"], eb["Statut enlèvement"].map(enlevements.ICONES))) if len(eb) else {}
    v = pd.DataFrame({"✓": False, "ID_BC": f["_id"], "N° BC": f["N° BC"].map(as_text),
                      "Enlèvement": f["_id"].map(lambda i: enl.get(i, "")),
                      "Date BC": f["Date BC"].map(fmt_date), "Chantier": f["Chantier"].map(as_text),
                      "Fournisseur": f["Fournisseur"].map(as_text), "Statut BC": f["Statut"].map(as_text),
                      "Livraison": f["Livraison"], "Âge (j)": f["Âge (j)"],
                      "Reliquat HT": f["Reliquat HT"].map(fmt_montant),
                      "Dernière livraison": f["Date livraison"].map(fmt_date)})
    ed = st.data_editor(v, hide_index=True, width="stretch", key=f"liv-ed-{version}",
                        disabled=[c for c in v.columns if c != "✓"],
                        column_config={"ID_BC": None, "✓": st.column_config.CheckboxColumn("✓", width="small")})
    coches = ed.loc[ed["✓"].astype(bool)]
    a1, a2 = st.columns([1, 2])
    d_liv = a1.date_input("Date de livraison", value=date.today(), format="DD/MM/YYYY", key="liv-date-lot")
    if a2.button(f"📦 Marquer livrés en totalité ({len(coches)})", disabled=not len(coches), type="primary",
                 key="liv-lot"):
        rows = []
        for idb in coches["ID_BC"]:
            b = bc.loc[bc["_id"] == idb].iloc[0]
            for _, l in bl.loc[(bl["ID_BC"].map(as_text) == idb) & (bl["Reste"] > 0)].iterrows():
                rows.append(_ligne_livraison(ctx, b, l, l["Reste"], d_liv, "Livraison totale"))
        _enregistre_livraisons(ctx, rows, set(coches["ID_BC"]))
        st.session_state.liv_v = version + 1
        st.session_state.liv_msg = f"{len(coches)} BC marqué(s) livré(s) le {d_liv:%d/%m/%Y}."
        st.rerun()

    st.markdown("##### Réception d'un BC (livraison partielle ou complète)")
    lab = {r["_id"]: f"{as_text(r['N° BC'])} · {as_text(r['Fournisseur'])} · {r['Livraison']}" for _, r in f.iterrows()}
    sel = st.selectbox("Bon de commande", list(lab), format_func=lab.get, index=None, key="liv-sel",
                       placeholder="Choisir le BC reçu")
    if sel:
        _reception_bc(ctx, bc.loc[bc["_id"] == sel].iloc[0], bl.loc[bl["ID_BC"].map(as_text) == sel], version)


def _ligne_livraison(ctx, b, l, qte, d_liv, obs) -> dict:
    return {"ID_Livraison": nouvel_id(10), "ID_BC": as_text(b["ID_BC"]), "N° BC": as_text(b["N° BC"]),
            "ID_LigneBC": as_text(l["ID_LigneBC"]), "ID_Ligne_DA": as_text(l["ID_Ligne_DA"]),
            "Désignation": as_text(l["Désignation"]), "Référence": as_text(l["Référence"]), "Unité": as_text(l["Unité"]),
            "Qté livrée": float(qte), "Date livraison": d_liv.isoformat(), "Observation": obs,
            "Fournisseur": as_text(b["Fournisseur"]), "Chantier": as_text(b["Chantier"]), "Saisi par": ctx.user["Nom"],
            "Créé le": maintenant()}


def _enregistre_livraisons(ctx, rows: list[dict], ids_bc: set[str]):
    with st.spinner("Enregistrement des livraisons…"):
        if rows:
            ctx.get_store().append("LIVRAISONS", rows)
            import magasin
            magasin.entrees_reception(ctx, rows)  # la marchandise reçue entre dans le stock du magasin du chantier
        maj_livraisons(ctx, ids_bc)
        ctx.refresh(False)


def _reception_bc(ctx, b, lignes: pd.DataFrame, version: int):
    idb = as_text(b["ID_BC"])
    st.caption(f"{as_text(b['N° BC'])} du {fmt_date(b['Date BC'])} · {as_text(b['Fournisseur'])} · DA {as_text(b['N° DA'])} · "
               f"statut BC : {as_text(b['Statut'])}")
    remplir = st.toggle("Pré-remplir avec tout le reste à livrer", key=f"liv-tout-{idb}-{version}")
    lg = lignes.sort_values("N° Ligne")
    g = pd.DataFrame({"ID": lg["ID_LigneBC"].map(as_text).values, "Désignation": lg["Désignation"].map(as_text).values,
                      "Référence": lg["Référence"].map(as_text).values, "Unité": lg["Unité"].map(as_text).values,
                      "Commandé": lg["Cmd"].values, "Déjà livré": lg["Liv"].values, "Reste": lg["Reste"].values,
                      "Qté reçue": lg["Reste"].values if remplir else 0.0})
    cle_ia = f"liv-ia-{idb}"
    lu = ia.ui_lecture(cle_ia, [{"id": i, "designation": d, "reference": r, "quantite_restante": float(q), "unite": u}
                                for i, d, r, q, u in zip(g["ID"], g["Désignation"], g["Référence"], g["Reste"],
                                                         g["Unité"])], "le bon de livraison") or {}
    if lu:
        g["Qté reçue"] = [to_num(lu[i].get("quantite")) if i in lu and lu[i].get("quantite") is not None else v
                          for i, v in zip(g["ID"], g["Qté reçue"])]
    ed = st.data_editor(g, hide_index=True, width="stretch",
                        key=f"liv-rec-{idb}-{version}-{remplir}-{st.session_state.get(cle_ia + '-v', 0)}",
                        disabled=["Désignation", "Référence", "Unité", "Commandé", "Déjà livré", "Reste"],
                        column_config={"ID": None,
                                       "Qté reçue": st.column_config.NumberColumn(min_value=0.0, format="%.2f",
                                                                                  help="Quantité reçue lors de cette livraison")})
    c1, c2 = st.columns([1, 2])
    d_liv = c1.date_input("Date de livraison", value=date.today(), format="DD/MM/YYYY", key=f"liv-d-{idb}")
    obs = c2.text_input("Observation (N° BL, réserves…)", key=f"liv-o-{idb}")
    recu = ed.loc[ed["Qté reçue"].map(to_num) > 0]
    trop = recu.loc[recu["Qté reçue"].map(to_num) > recu["Reste"] + 1e-9]
    ok_trop = True
    if len(trop):
        st.warning("Quantité reçue supérieure au reste pour : " + ", ".join(trop["Désignation"]))
        ok_trop = st.checkbox("Je confirme la quantité (sur-livraison)", key=f"liv-trop-{idb}")
    if st.button(f"Enregistrer la réception ({len(recu)} ligne(s))", type="primary", disabled=not len(recu),
                 key=f"liv-save-{idb}"):
        if not ok_trop:
            st.error("Confirmez la sur-livraison ou corrigez les quantités.")
        else:
            idx = lg.set_index(lg["ID_LigneBC"].map(as_text))
            rows = [_ligne_livraison(ctx, b, idx.loc[r["ID"]], to_num(r["Qté reçue"]), d_liv, obs.strip())
                    for _, r in recu.iterrows()]
            _enregistre_livraisons(ctx, rows, {idb})
            st.session_state.liv_v = version + 1
            st.session_state.liv_msg = f"Réception enregistrée sur {as_text(b['N° BC'])} ({len(rows)} ligne(s))."
            st.rerun()

    _relance(ctx, b, g)
    hist = ctx.load("LIVRAISONS")
    hist = hist.loc[hist["ID_BC"].map(as_text) == idb].sort_values("Créé le")
    if len(hist):
        st.markdown("###### Historique des réceptions")
        h = hist.copy()
        h["Date"] = h["Date livraison"].map(fmt_date)
        st.dataframe(h[["Date", "Désignation", "Référence", "Qté livrée", "Unité", "Observation", "Saisi par"]],
                     hide_index=True, width="stretch")
        labh = {as_text(r["ID_Livraison"]): f"{fmt_date(r['Date livraison'])} · {as_text(r['Désignation'])} · "
                                            f"{to_num(r['Qté livrée']):g} {as_text(r['Unité'])}" for _, r in hist.iterrows()}
        c1, c2 = st.columns([3, 1])
        sup = c1.selectbox("Corriger une erreur de saisie", list(labh), format_func=labh.get, index=None,
                           key=f"liv-sup-{idb}", placeholder="Choisir la réception à supprimer")
        if c2.button("Supprimer", disabled=not sup, key=f"liv-supb-{idb}"):
            store = ctx.get_store()
            tout = store.read("LIVRAISONS")
            store.rewrite("LIVRAISONS", tout.loc[tout["ID_Livraison"].map(as_text) != sup])
            maj_livraisons(ctx, {idb})
            ctx.refresh(False)
            st.session_state.liv_v = version + 1
            st.session_state.liv_msg = "Réception supprimée, quantités recalculées."
            st.rerun()


# =========================================================================== validation BC (direction)
def onglet_validation_bc(ctx):
    bc = ctx.load("BC")
    if not len(bc):
        st.info("Aucun bon de commande.")
        return
    emis = bc.loc[bc["Statut"] == "Émis"]
    al_emis = alertes_bc(ctx, set(emis["ID_BC"].map(as_text)))
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("BC à valider", len(emis))
    k2.metric("Montant à valider (TTC)", f"{fmt_montant(emis['Total TTC'].map(to_num).sum())} F")
    k3.metric("BC à valider avec alerte prix", sum(1 for x in al_emis.values() if x.startswith("🔴")),
              help=f"Au moins un article payé plus de {prix.seuil(params(ctx)):g} % au-dessus de son prix moyen passé")
    k4.metric("BC validés", int((bc["Statut"] == "Validé").sum()))
    f = _filtre_bc(ctx, bc, "vbc", defaut=["Émis"]).head(300)
    version = st.session_state.get("vbc_v", 0)
    al = alertes_bc(ctx, set(f["ID_BC"].map(as_text)))
    f = f.assign(**{"Écart prix": f["ID_BC"].map(lambda i: al.get(as_text(i), ""))})
    f = f.iloc[f["Écart prix"].map(lambda x: 0 if x.startswith("🔴") else 1 if x.startswith("🟠") else 2)
               .argsort(kind="stable")]
    v = _table_bc(f)
    v.insert(0, "✓", False)
    tout = st.checkbox("Tout cocher", key=f"vbc-tout-{version}")
    if tout:
        v["✓"] = True
    ed = st.data_editor(v[["✓", "ID_BC", "N° BC", "Date", "N° DA", "Chantier", "Fournisseur", "Total TTC (F)",
                           "Écart prix", "Statut", "Acheteur"]], hide_index=True, width="stretch",
                        key=f"vbc-ed-{version}-{tout}", disabled=["N° BC", "Date", "N° DA", "Chantier", "Fournisseur",
                                                                    "Total TTC (F)", "Écart prix", "Statut", "Acheteur"],
                        column_config={"ID_BC": None, "✓": st.column_config.CheckboxColumn("✓", width="small"),
                                       "Écart prix": st.column_config.TextColumn(
                                           "Écart prix", help="Écart maximal avec le prix moyen passé ; entre "
                                                              "parenthèses, le nombre d'articles au-delà du seuil")})
    coches = ed.loc[ed["✓"].astype(bool)]
    n = len(coches)
    b1, b2, b3 = st.columns([1, 1, 2])
    motif = b3.text_input("Motif", key=f"vbc-motif-{version}", label_visibility="collapsed",
                          placeholder="Motif du rejet (obligatoire pour rejeter)")
    with b3:
        ia.bouton_reformuler(f"vbc-motif-{version}", "Rejet de bons de commande par la direction", "vbc-ref")
    action = None
    if b1.button(f"✅ Valider ({n})", disabled=n == 0, type="primary", key="vbc-ok"):
        action = "Validé"
    if b2.button(f"❌ Rejeter ({n})", disabled=n == 0, key="vbc-ko"):
        action = "Rejeté"
    if action == "Rejeté" and not motif.strip():
        st.error("Indiquez le motif du rejet avant de cliquer sur Rejeter.")
        action = None
    if action:
        non_emis = coches.loc[coches["Statut"] != "Émis", "N° BC"].tolist()
        coches = coches.loc[coches["Statut"] == "Émis"]
        from logic import trace_validation
        trace = trace_validation(ctx.user) if action == "Validé" else {"Validé le": "", "Validé en tant que": ""}
        changes = {as_text(i): {"Statut": action, "Validé par": ctx.user["Nom"],
                                "Date validation": date.today().isoformat(),
                                "Motif rejet": motif.strip() if action == "Rejeté" else "", **trace}
                   for i in coches["ID_BC"]}
        if changes:
            ctx.get_store().update_many("BC", "ID_BC", changes)
            if action == "Rejeté":
                bl = ctx.load("BC_LIGNES")
                ids = set(bl.loc[bl["ID_BC"].map(as_text).isin(changes).astype(bool), "ID_Ligne_DA"].map(as_text)) - {""}
                maj_lignes_da(ctx, ids)
                for it in set(bc.loc[bc["ID_BC"].map(as_text).isin(changes).astype(bool), "ID_TCP"].map(as_text)) - {""}:
                    maj_statut_tcp(ctx, it)
            ctx.refresh(False)
        st.session_state.vbc_v = version + 1
        st.session_state.vbc_msg = (f"{len(changes)} BC passé(s) en « {action} »."
                                    + (f" Ignorés (déjà traités) : {', '.join(non_emis)}." if non_emis else ""))
        st.rerun()
    if st.session_state.get("vbc_msg"):
        st.success(st.session_state.pop("vbc_msg"))
    lab = {as_text(r["ID_BC"]): f"{as_text(r['N° BC'])} · {as_text(r['Fournisseur'])} · {as_text(r['Statut'])}"
           for _, r in f.iterrows()}
    sel = st.selectbox("Voir le détail d'un BC", list(lab), format_func=lab.get, index=None, key="vbc-sel",
                       placeholder="Choisir un BC")
    if sel:
        detail_bc(ctx, f.loc[f["ID_BC"].map(as_text) == sel].iloc[0].to_dict(), "vbc")


# =========================================================================== fournisseurs
def _vue_fournisseurs(ctx):
    f = ctx.load("FOURNISSEURS")
    with st.form("four-add", clear_on_submit=True):
        st.markdown("##### Ajouter un fournisseur")
        c1, c2, c3 = st.columns(3)
        nom = c1.text_input("Nom")
        contact = c2.text_input("Contact")
        tel = c3.text_input("Téléphone")
        c1, c2, c3 = st.columns(3)
        email = c1.text_input("Email")
        ncc = c2.text_input("NCC")
        adr = c3.text_input("Adresse")
        spec = st.text_input("Spécialités (familles d'articles fournies)")
        if st.form_submit_button("Ajouter", type="primary"):
            if not nom.strip():
                st.error("Le nom est obligatoire.")
            elif nom.strip().upper() in {as_text(n).upper() for n in f["Nom"]}:
                st.error("Ce fournisseur existe déjà.")
            else:
                codes = [as_text(c) for c in f["Code Fournisseur"]]
                n = max([int(c[1:]) for c in codes if c[1:].isdigit()] + [0]) + 1
                ctx.get_store().append("FOURNISSEURS", [{
                    "Code Fournisseur": f"F{n:04d}", "Nom": nom.strip().upper(), "Contact": contact.strip(),
                    "Téléphone": tel.strip(), "Email": email.strip(), "NCC": ncc.strip(), "Adresse": adr.strip(),
                    "Actif": "TRUE", "Spécialités": spec.strip()}])
                ctx.refresh()
                st.rerun()
    if not len(f):
        st.caption("Les fournisseurs saisis dans un TCP ou un BC sont aussi ajoutés automatiquement.")
        return
    cols = TABLES["FOURNISSEURS"]
    v = f[cols].copy()
    for c in cols:
        v[c] = v[c].map(as_text)
    v["Actif"] = v["Actif"].map(lambda x: x.upper() not in ("FALSE", "FAUX", "0", "NON"))
    version = st.session_state.get("four_v", 0)
    ed = st.data_editor(v.sort_values("Nom"), hide_index=True, width="stretch", key=f"four-ed-{version}",
                        disabled=["Code Fournisseur"])
    if st.button("Enregistrer les modifications", key="four-save"):
        avant, apres = v.set_index("Code Fournisseur"), ed.set_index("Code Fournisseur")
        changes = {}
        for c in apres.index:
            diff = {col: (("TRUE" if apres.at[c, col] else "FALSE") if col == "Actif" else as_text(apres.at[c, col]))
                    for col in cols[1:] if (bool(apres.at[c, col]) != bool(avant.at[c, col]) if col == "Actif"
                                            else as_text(apres.at[c, col]) != as_text(avant.at[c, col]))}
            if diff:
                changes[c] = diff
        if changes:
            ctx.get_store().update_many("FOURNISSEURS", "Code Fournisseur", changes)
            ctx.refresh()
            st.session_state.four_v = version + 1
            st.rerun()


# =========================================================================== paramètres (admin)
def _chantiers(ctx):
    """Liste des chantiers proposés dans les DA, BC, filtres et profils. Rien n'est supprimé : on désactive."""
    st.markdown("##### Chantiers")
    store = ctx.get_store()
    ch = ctx.load("CHANTIERS").copy()  # données en mémoire (relues après chaque enregistrement)
    for c in ("Code Chantier", "Nom Chantier", "Localisation", "Chef de chantier", "Email validateur"):
        ch[c] = ch[c].map(as_text)
    ch["Actif"] = ch["Actif"].map(lambda v: as_text(v) == "" or as_text(v).upper() in ("TRUE", "VRAI", "1", "OUI"))
    st.caption("Chantiers proposés dans les demandes d'achat, les BC et les filtres. Pour retirer un chantier, "
               "décochez « Actif » (il reste visible dans l'historique).")
    v = st.session_state.get("chx-v", 0)
    ed = st.data_editor(
        ch[["Code Chantier", "Nom Chantier", "Localisation", "Chef de chantier", "Email validateur", "Actif"]],
        hide_index=True, width="stretch", num_rows="fixed", disabled=["Code Chantier"], key=f"chx-ed-{v}",
        column_config={"Actif": st.column_config.CheckboxColumn()})
    with st.form(f"chx-aj-{v}", clear_on_submit=True, border=True):
        st.markdown("**Ajouter un chantier**")
        a1, a2, a3 = st.columns(3)
        code = a1.text_input("Code (court, unique)", placeholder="ex. GARAGE")
        nom = a2.text_input("Nom affiché", placeholder="ex. Garage")
        loc = a3.text_input("Localisation (facultatif)")
        ajout = st.form_submit_button("➕ Ajouter le chantier")
    if ajout:
        code_n = re.sub(r"\s+", "-", code.strip().upper())
        if not code_n:
            st.error("Indiquez le code du chantier.")
            return
        if code_n in set(ch["Code Chantier"].str.upper()):
            st.error(f"Le chantier {code_n} existe déjà.")
            return
        store.append("CHANTIERS", [{"Code Chantier": code_n, "Nom Chantier": nom.strip() or code_n,
                                    "Localisation": loc.strip(), "Actif": "TRUE"}])
        ctx.refresh()
        st.session_state["chx-v"] = v + 1
        st.session_state["chx-msg"] = f"Chantier {code_n} ajouté : il est proposé dès maintenant dans les DA et BC."
        st.rerun()
    if st.session_state.get("chx-msg"):
        st.success(st.session_state.pop("chx-msg"))
    avant = ch.set_index("Code Chantier")
    changes = {}
    for r in ed.to_dict("records"):
        c = r["Code Chantier"]
        nouv = {k: (("TRUE" if r[k] else "FALSE") if k == "Actif" else as_text(r[k]))
                for k in ("Nom Chantier", "Localisation", "Chef de chantier", "Email validateur", "Actif")}
        anc = avant.loc[c] if c in avant.index else None
        if anc is not None and isinstance(anc, pd.DataFrame):
            anc = anc.iloc[0]
        diff = {k: x for k, x in nouv.items() if anc is None or
                (x != ("TRUE" if anc["Actif"] else "FALSE") if k == "Actif" else x != as_text(anc[k]))}
        if diff:
            changes[c] = diff
    if changes and st.button(f"Enregistrer les modifications ({len(changes)} chantier(s))", key="chx-save",
                             type="primary"):
        store.update_many("CHANTIERS", "Code Chantier", changes)
        ctx.refresh()
        st.session_state["chx-v"] = v + 1
        st.session_state["chx-msg"] = "Chantiers mis à jour."
        st.rerun()


def onglet_parametres(ctx):
    p = params(ctx)
    st.markdown("##### Paramètres de l'application")
    st.caption("Ces informations apparaissent sur les bons de commande et les TCP.")
    with st.form("param"):
        vals = {}
        cles = list(PARAMETRES_DEFAUT)
        for i in range(0, len(cles), 2):
            cols = st.columns(2)
            for c, cle in zip(cols, cles[i:i + 2]):
                vals[cle] = c.text_input(cle, value=p.get(cle, ""))
        if st.form_submit_button("Enregistrer les paramètres", type="primary"):
            if not to_num(vals["Prochain N° BC"]) or to_num(vals["Taux TVA (%)"]) < 0:
                st.error("« Prochain N° BC » et « Taux TVA » doivent être des nombres.")
            else:
                store = ctx.get_store()
                pr = store.read("PARAMETRES")
                presents = set(pr["Paramètre"].map(as_text))
                changes = {k: {"Valeur": v.strip()} for k, v in vals.items() if k in presents and v.strip() != p.get(k, "")}
                nouveaux = [{"Paramètre": k, "Valeur": v.strip()} for k, v in vals.items() if k not in presents]
                store.update_many("PARAMETRES", "Paramètre", changes)
                store.append("PARAMETRES", nouveaux)
                ctx.refresh()
                st.success("Paramètres enregistrés.")
                st.rerun()
    _chantiers(ctx)

    st.markdown("##### Conditions de règlement")
    cond = pd.DataFrame({"Condition": conditions(ctx)})
    ed = st.data_editor(cond, num_rows="dynamic", hide_index=True, width="stretch", key="cond-ed")
    if st.button("Enregistrer les conditions", key="cond-save"):
        liste = [as_text(x) for x in ed["Condition"] if as_text(x)]
        ctx.get_store().rewrite("CONDITIONS_REGLEMENT", pd.DataFrame({"Condition": list(dict.fromkeys(liste))}))
        ctx.refresh()
        st.rerun()

    st.markdown("##### Reprise de BC antérieurs à l'application")
    st.caption("Fichier Excel avec deux onglets, BC et BC_LIGNES, aux colonnes de l'application (fichier de reprise "
               "préparé). Les BC dont le numéro existe déjà sont ignorés ; le prochain numéro de BC est relevé si "
               "besoin ; les articles sans code partent dans « Articles à cataloguer ».")
    f_bc = st.file_uploader("Fichier Excel des BC à reprendre", type=["xlsx"], key="rep-bc-up")
    if f_bc is not None and st.button("Importer les BC", type="primary", key="rep-bc-go"):
        with st.spinner("Import des BC…"):
            st.success(importer_bc(ctx, f_bc))

    st.markdown("##### Base de prix (historique des achats)")
    h = ctx.load("PRIX_HISTORIQUE")
    st.caption(f"{len(h)} prix dans l'historique importé, plus les BC validés dans l'application. "
               "Ces prix servent de référence (dernier, meilleur, moyen) dans la validation des DA, les TCP et les BC. "
               "Importer un fichier Excel ayant les colonnes de l'onglet PRIX_HISTORIQUE ; les lignes déjà présentes "
               "sont ignorées.")
    fichier = st.file_uploader("Fichier Excel des prix", type=["xlsx"], key="prix-up")
    if fichier is not None and st.button("Importer les prix", type="primary", key="prix-imp"):
        with st.spinner("Import…"):
            st.success(prix.importer(ctx, fichier))


# =========================================================================== archivage annuel (admin)
_ARCHIVE = {"DA": "Date DA", "HISTORIQUE_ARTICLES": "DA_Date", "TCP": "Date TCP", "TCP_OFFRES": "Date TCP",
            "BC": "Date BC", "BC_LIGNES": "Date BC", "LIVRAISONS": "Date livraison", "VALIDATIONS_DA": "Date"}


def _nouveaux_articles(ctx, xl: dict) -> tuple[dict[str, str], int]:
    """Onglet « NOUVEAUX ARTICLES » du fichier de reprise : crée dans le catalogue les articles absents (code
    définitif attribué ici, selon la famille) et renvoie la table « DÉSIGNATION|RÉFÉRENCE » -> code."""
    import catalogage
    feuille = next((xl[k] for k in xl if k.strip().upper() in ("NOUVEAUX ARTICLES", "ARTICLES_NOUVEAUX")), None)
    art = ctx.get_store().read("ARTICLES")
    index = catalogage.index_catalogue(art)
    if feuille is None or not len(feuille):
        return index, 0
    feuille = feuille.astype(object).where(feuille.notna(), "")
    crees, deja = [], set()
    for _, r in feuille.iterrows():
        des, ref = catalogage._norm(r.get("Désignation")), catalogage._norm(r.get("Référence"))
        cle = f"{des}|{ref}"
        if not des or cle in index:
            continue
        fam = as_text(r.get("Famille")) or "DIVERS"
        code = catalogage.nouveau_code(art, fam, deja)
        deja.add(code)
        index[cle] = code
        crees.append({"Code Article": code, "Désignation": des, "Référence": ref, "Famille": fam,
                      "Colisage": as_text(r.get("Colisage")) or "Unité", "Sous-famille": ""})
    if crees:
        ctx.get_store().append("ARTICLES", crees)
    return index, len(crees)


def _coder_lignes(lignes: list[dict], index: dict[str, str]) -> int:
    """Met le code catalogue sur les lignes de BC qui n'en ont pas (par désignation + référence)."""
    import catalogage
    n = 0
    for r in lignes:
        if not as_text(r.get("Code Article")):
            code = index.get(f"{catalogage._norm(r.get('Désignation'))}|{catalogage._norm(r.get('Référence'))}")
            if code:
                r["Code Article"] = code
                n += 1
    return n


def importer_bc(ctx, fichier) -> str:
    """Reprise de BC émis avant l'application (onglets BC, BC_LIGNES et NOUVEAUX ARTICLES d'un fichier Excel).
    Les BC sont écrits dans les onglets BC / BC_LIGNES comme s'ils avaient été faits dans l'application ; les
    articles absents du catalogue y sont créés. Réimporter le même fichier ne crée pas de doublon : il complète
    seulement le catalogue et les codes des lignes déjà importées."""
    import catalogage
    xl = pd.read_excel(fichier, sheet_name=None, dtype=object)
    if "BC" not in xl or "BC_LIGNES" not in xl:
        return "Le fichier doit contenir les onglets « BC » et « BC_LIGNES »."
    bc = xl["BC"].astype(object).where(xl["BC"].notna(), "")
    bl = xl["BC_LIGNES"].astype(object).where(xl["BC_LIGNES"].notna(), "")
    store = ctx.get_store()
    index, n_art = _nouveaux_articles(ctx, xl)
    existants = set(store.read("BC")["N° BC"].map(as_text))
    deja = sorted(set(bc["N° BC"].map(as_text)) & existants)
    # BC déjà importés : on complète seulement les codes articles de leurs lignes
    n_maj = 0
    if deja:
        bl_ex = store.read("BC_LIGNES")
        bl_ex = bl_ex.loc[bl_ex["N° BC"].map(as_text).isin(deja).astype(bool)]
        recs = bl_ex.to_dict("records")
        avant = {as_text(r["ID_LigneBC"]): as_text(r.get("Code Article")) for r in recs}
        _coder_lignes(recs, index)
        maj = {as_text(r["ID_LigneBC"]): {"Code Article": r["Code Article"]} for r in recs
               if as_text(r["Code Article"]) and not avant[as_text(r["ID_LigneBC"])]}
        if maj:
            store.update_many("BC_LIGNES", "ID_LigneBC", maj)
            n_maj = len(maj)
            # les propositions « à cataloguer » créées lors du premier import sont closes
            pr = store.read("ARTICLES_A_CATALOGUER")
            ids = {catalogage.PREFIXE_BC + i: v["Code Article"] for i, v in maj.items()}
            clos = {as_text(r["ID_Proposition"]): {"Statut": "Intégré", "Code attribué": ids[as_text(r["ID_Ligne"])],
                                                   "Traité par": "Reprise BC", "Date traitement": maintenant()[:10]}
                    for _, r in pr.iterrows() if as_text(r["ID_Ligne"]) in ids
                    and as_text(r["Statut"]) == "À analyser"}
            if clos:
                store.update_many("ARTICLES_A_CATALOGUER", "ID_Proposition", clos)
    bc = bc.loc[~bc["N° BC"].map(as_text).isin(existants)]
    bl = bl.loc[bl["N° BC"].map(as_text).isin(set(bc["N° BC"].map(as_text)))]
    if not len(bc):
        ctx.refresh()
        return ("Aucun nouveau BC : tous les numéros existent déjà."
                + (f" Catalogue : {n_art} article(s) créé(s), {n_maj} ligne(s) de BC codifiée(s)."
                   if n_art or n_maj else ""))
    # chantier : nom -> code de l'onglet CHANTIERS quand il existe
    ch = ctx.load("CHANTIERS")
    plat = lambda t: " ".join(as_text(t).upper().replace("-", " ").split())
    code_de = {plat(n): as_text(c) for c, n in zip(ch["Code Chantier"], ch["Nom Chantier"])}
    code_de.update({plat(c): as_text(c) for c in ch["Code Chantier"]})
    for d in (bc, bl):
        d["Chantier"] = d["Chantier"].map(lambda v: code_de.get(plat(v), as_text(v)))
    for c in ("Date BC", "Date validation"):
        if c in bc.columns:
            bc[c] = bc[c].map(lambda v: to_date(v).isoformat() if to_date(v) else as_text(v))
    bl["Date BC"] = bl["Date BC"].map(lambda v: to_date(v).isoformat() if to_date(v) else as_text(v))
    cols_bc, cols_bl = TABLES["BC"], TABLES["BC_LIGNES"]
    rows_bl = [{c: r.get(c, "") for c in cols_bl} for r in bl.to_dict("records")]
    _coder_lignes(rows_bl, index)
    rows_bc = [{c: r.get(c, "") for c in cols_bc} for r in bc.to_dict("records")]
    for i in range(0, len(rows_bc), 500):
        store.append("BC", rows_bc[i:i + 500])
    for i in range(0, len(rows_bl), 500):
        store.append("BC_LIGNES", rows_bl[i:i + 500])
    # livraisons du suivi (sans entrée en stock : marchandise déjà consommée / sortie du périmètre magasin)
    n_liv = 0
    if "LIVRAISONS" in xl:
        lv = xl["LIVRAISONS"].astype(object).where(xl["LIVRAISONS"].notna(), "")
        lv = lv.loc[lv["N° BC"].map(as_text).isin(set(bc["N° BC"].map(as_text)))]
        ch_bc = dict(zip(bc["N° BC"].map(as_text), bc["Chantier"].map(as_text)))
        lv["Chantier"] = lv["N° BC"].map(lambda n: ch_bc.get(as_text(n), ""))
        rows_lv = [{c: r.get(c, "") for c in TABLES["LIVRAISONS"]} for r in lv.to_dict("records")]
        for i in range(0, len(rows_lv), 500):
            store.append("LIVRAISONS", rows_lv[i:i + 500])
        n_liv = len(rows_lv)
    _ajoute_fournisseurs(ctx, [as_text(f) for f in bc["Fournisseur"] if "PRÉCISER" not in as_text(f)])
    # numérotation : le prochain BC de l'application vient après les BC repris
    p = params(ctx)
    recent = date.today() - timedelta(days=120)  # numéros récents seulement (un n° hors série ne décale rien)
    nums = [int(m.group(1)) for n, d in zip(bc["N° BC"].map(as_text), bc["Date BC"].map(to_date))
            if d and d >= recent and (m := re.fullmatch(r"BC-(\d{6})", n))]
    releve = bool(nums) and max(nums) + 1 > int(to_num(p.get("Prochain N° BC")) or 0)
    if releve:
        store.update("PARAMETRES", "Paramètre", "Prochain N° BC", {"Valeur": str(max(nums) + 1)})
    # filet de sécurité : une ligne encore sans code part dans « Articles à cataloguer »
    hors = [r for r in rows_bl if not as_text(r.get("Code Article"))]
    if hors:
        store.append("ARTICLES_A_CATALOGUER", [{
            "ID_Proposition": nouvel_id(10), "Date": maintenant(), "Désignation": as_text(r["Désignation"]).upper(),
            "Référence": as_text(r["Référence"]).upper(), "Colisage": as_text(r["Unité"]),
            "Saisi par": "Reprise BC", "Service": "", "Chantier": as_text(r["Chantier"]), "N° DA": as_text(r["N° BC"]),
            "ID_DA": "", "ID_Ligne": catalogage.PREFIXE_BC + as_text(r["ID_LigneBC"]), "Statut": "À analyser"}
            for r in hors])
    ctx.refresh()
    return (f"{len(bc)} BC importé(s) dans l'onglet BC ({len(rows_bl)} lignes dans BC_LIGNES"
            + (f", {n_liv} livraison(s) dans LIVRAISONS" if n_liv else "") + "). Catalogue : "
            f"{n_art} nouvel(s) article(s) créé(s)" + (f", {len(hors)} ligne(s) restée(s) sans code (à cataloguer)"
                                                       if hors else ", toutes les lignes ont un code article") + "."
            + (f" Déjà présents (non réimportés) : {len(deja)} BC"
               + (f" ({', '.join(deja[:8])}{'…' if len(deja) > 8 else ''})" if deja else "") + "." if deja else "")
            + (f" Prochain N° BC : {max(nums) + 1}." if releve else ""))


def onglet_archivage(ctx):
    st.markdown("##### Archivage annuel")
    st.caption("Télécharge toutes les données d'une année dans un fichier Excel, puis les retire de la base "
               "pour que l'app reste rapide. Les DA validées pas encore entièrement commandées sont conservées.")
    annees = set()
    for t, col in _ARCHIVE.items():
        annees |= {d.year for d in ctx.load(t)[col].map(to_date) if d}
    annees = sorted(a for a in annees if a < date.today().year)
    if not annees:
        st.info("Rien à archiver : seules les années passées peuvent être archivées.")
        return
    an = st.selectbox("Année à archiver", annees, index=len(annees) - 1, key="arch-an")
    ouvertes = set(da_ouvertes(ctx)["ID_DA"].map(as_text)) if len(ctx.load("DA")) else set()
    parts, restes = {}, {}
    for t, col in _ARCHIVE.items():
        df = ctx.load(t)
        dans = df[col].map(lambda v: (to_date(v) or date(1900, 1, 1)).year == an).astype(bool)
        if t in ("DA", "HISTORIQUE_ARTICLES"):
            dans &= ~df["ID_DA"].map(as_text).isin(ouvertes).astype(bool)
        parts[t], restes[t] = df.loc[dans], df.loc[~dans]
    st.dataframe(pd.DataFrame({"Onglet": list(parts), "Lignes archivées": [len(x) for x in parts.values()],
                               "Lignes conservées": [len(x) for x in restes.values()]}),
                 hide_index=True, width="stretch")
    def _archive() -> bytes:  # fabriqué seulement au clic
        buf = io.BytesIO()
        with pd.ExcelWriter(buf, engine="openpyxl") as xw:
            for t, df in parts.items():
                df.to_excel(xw, sheet_name=t[:31], index=False)
        return buf.getvalue()

    st.download_button(f"1. Télécharger l'archive {an} (Excel)", _archive, file_name=f"Archive_DA_Achats_{an}.xlsx",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", type="primary",
                       key="arch-dl")
    ok = st.checkbox(f"J'ai téléchargé et rangé l'archive {an} en lieu sûr (Drive, serveur…)", key="arch-ok")
    conf = st.text_input(f"Tapez {an} pour confirmer", key="arch-conf")
    if st.button(f"2. Retirer l'année {an} de la base", disabled=not (ok and conf.strip() == str(an)), key="arch-go"):
        with st.spinner("Archivage…"):
            prix.archive_vers_historique(ctx, parts["BC"], parts["BC_LIGNES"])  # les prix restent en référence
            store = ctx.get_store()
            for t, df in restes.items():
                if len(parts[t]):
                    store.rewrite(t, df)
            ctx.refresh()
        st.success(f"Année {an} retirée de la base. Conservez bien le fichier d'archive.")


# =========================================================================== analyses achats
def analyses_achats(ctx):
    _analyses_achats(ctx)


def _analyses_achats(ctx):
    bc, bl, tcp = ctx.load("BC"), ctx.load("BC_LIGNES"), ctx.load("TCP")
    st.markdown("#### Achats")
    if not len(bc):
        st.info("Pas encore de bon de commande.")
        return
    val = bc.loc[bc["Statut"].map(as_text) == "Validé"].copy()
    val["HT"] = val["Total HT"].map(to_num)
    actifs = set(val["ID_BC"].map(as_text))
    blv = bl.loc[bl["ID_BC"].map(as_text).isin(actifs).astype(bool)].copy()
    blv["Montant"] = blv["Montant HT"].map(to_num)
    blv["PU"] = blv["Prix unitaire HT"].map(to_num)
    blv["Qté"] = blv["Quantité"].map(to_num)
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("BC validés", len(val))
    k2.metric("Montant HT validé", f"{fmt_montant(val['HT'].sum())} F")
    k3.metric("BC en attente", int((bc["Statut"] == "Émis").sum()))
    k4.metric("DA validées à commander", len(da_ouvertes(ctx)))

    val["Mois"] = val["Date BC"].map(lambda v: (to_date(v) or date(1900, 1, 1)).strftime("%Y-%m"))
    noms_ch = ctx.refs()["chantiers"]
    mois = (val.assign(Chantier=val["Chantier"].map(lambda c: noms_ch.get(as_text(c), as_text(c))),
                       **{"Montant HT": val["HT"]})
            .groupby(["Mois", "Chantier"], as_index=False)["Montant HT"].sum())
    graphs.empile_mois(mois, "Mois", "Chantier", "Montant HT", "Achats validés par mois et par chantier", "ach-mois",
                       unite="F CFA")
    pf_ = (val.groupby("Fournisseur").agg(**{"Montant HT": ("HT", "sum"), "BC": ("ID_BC", "size")})
           .sort_values("Montant HT", ascending=False).reset_index())
    graphs.barres(pf_, "Fournisseur", "Montant HT", "Principaux fournisseurs (montant HT validé)", "ach-four",
                  unite="F CFA", infos=["BC"])
    if len(blv):
        art = ctx.load("ARTICLES")
        fam = dict(zip(art["Code Article"].map(as_text), art["Famille"].map(as_text)))
        pfam = (blv.assign(Famille=blv["Code Article"].map(lambda c: fam.get(as_text(c)) or "Hors catalogue"))
                .groupby("Famille", as_index=False)["Montant"].sum().rename(columns={"Montant": "Montant HT"}))
        graphs.barres(pfam, "Famille", "Montant HT", "Dépenses par famille d'articles (HT validé)", "ach-fam",
                      unite="F CFA", top=12)
        c1, c2 = st.columns(2)
        with c1:
            pch = (val.assign(Chantier=val["Chantier"].map(lambda c: noms_ch.get(as_text(c), as_text(c)) or "—"))
                   .groupby("Chantier").agg(**{"Montant HT": ("HT", "sum"), "BC": ("ID_BC", "size")}).reset_index())
            graphs.barres(pch, "Chantier", "Montant HT", "Achats validés par chantier", "ach-ch", unite="F CFA",
                          infos=["BC"])
        with c2:
            peq = blv.loc[blv["Code_Parc"].map(as_text) != ""]
            peq = (peq.assign(Équipement=peq["Code_Parc"].map(lambda c: as_text(c).upper()))
                   .groupby("Équipement").agg(**{"Montant HT": ("Montant", "sum"), "Lignes": ("ID_LigneBC", "size")})
                   .reset_index())
            graphs.barres(peq, "Équipement", "Montant HT", "Achats validés par équipement (code parc)", "ach-eq",
                          unite="F CFA", infos=["Lignes"], couleur=graphs.SERIES[2])

    st.markdown("##### Prix par article (BC validés)")
    if len(blv):
        pr = (blv.groupby(["Désignation", "Référence", "Unité"])
              .agg(Commandes=("ID_BC", "nunique"), Qté=("Qté", "sum"), Fournisseurs=("Fournisseur", "nunique"),
                   **{"PU min": ("PU", "min"), "PU moyen": ("PU", "mean"), "PU max": ("PU", "max")}, Montant=("Montant", "sum"))
              .sort_values("Montant", ascending=False).reset_index())
        des = st.selectbox("Filtrer sur une désignation", sorted(pr["Désignation"].unique()), index=None,
                           key="an-ach-des", placeholder="Toutes")
        if des:
            pr = pr.loc[pr["Désignation"] == des]
        aff = pr.copy()
        for c in ("PU min", "PU moyen", "PU max", "Montant"):
            aff[c] = aff[c].map(fmt_montant)
        st.dataframe(aff.head(200), hide_index=True, width="stretch")
        if des:
            hist = blv.loc[blv["Désignation"] == des].sort_values("Date BC")
            h = hist.assign(Date=pd.to_datetime(hist["Date BC"].map(to_date)))
            graphs.courbe(h.rename(columns={"PU": "Prix unitaire HT"}), "Date", "Prix unitaire HT",
                          f"{des} : prix payés", "ach-pu", unite="F CFA",
                          infos=["N° BC", "Fournisseur", "Référence"],
                          table=hist[["Date BC", "N° BC", "Référence", "Fournisseur", "Qté", "Unité", "PU"]]
                          .assign(PU=lambda d: d["PU"].map(fmt_montant)))

    # délai DA validée -> BC
    da = ctx.load("DA")
    dv = dict(zip(da["ID_DA"].map(as_text), da["Date validation"].map(to_date)))
    delais = [(to_date(r["Date BC"]) - dv[as_text(r["ID_DA"])]).days for _, r in val.iterrows()
              if dv.get(as_text(r["ID_DA"])) and to_date(r["Date BC"])]
    tc = tcp.loc[tcp["Statut"].map(as_text) != "Abandonné"]
    c1, c2, c3 = st.columns(3)
    c1.metric("Délai moyen DA validée → BC", f"{sum(delais) / len(delais):.1f} j".replace(".", ",") if delais else "–")
    c2.metric("BC issus d'un TCP", f"{(val['ID_TCP'].map(as_text) != '').mean():.0%}" if len(val) else "–")
    ecart = (tc["Montant retenu HT"].map(to_num) - tc["Montant moins-disant HT"].map(to_num)).sum() if len(tc) else 0
    c3.metric("Surcoût des choix vs meilleur prix par article (TCP)", f"{fmt_montant(ecart)} F",
              help="Montant retenu − somme des prix les plus bas, sur les TCP non abandonnés")

    # livraisons
    sb, sl = _suivi_bc(ctx)
    st.markdown("##### Livraisons")
    if len(sb):
        sl = sl.copy()
        db = dict(zip(sb["_id"], sb["Date BC"].map(to_date)))
        sl["délai"] = [(to_date(d) - db.get(as_text(i))).days if to_date(d) and db.get(as_text(i)) else None
                       for d, i in zip(sl["Date livraison"], sl["ID_BC"])]
        dl = sl["délai"].dropna()
        tot = sb["HT commandé"].sum()
        l1, l2, l3, l4 = st.columns(4)
        l1.metric("Taux de service (HT)", f"{sb['HT livré'].sum() / tot:.0%}" if tot else "–")
        l2.metric("Délai moyen BC → livraison", f"{dl.mean():.1f} j".replace(".", ",") if len(dl) else "–")
        l3.metric("Reliquat HT", f"{fmt_montant(sb['Reliquat HT'].sum())} F")
        l4.metric("BC non livrés > 15 j", int(((sb["Livraison"] != "Livré") & (sb["Âge (j)"].fillna(0) > 15)).sum()))
        pf = sb.groupby("Fournisseur").agg(BC=("_id", "size"), Commandé=("HT commandé", "sum"), Livré=("HT livré", "sum"),
                                           Reliquat=("Reliquat HT", "sum"))
        pf["Taux de service"] = (pf["Livré"] / pf["Commandé"]).map(lambda x: f"{x:.0%}" if x == x else "–")
        dmoy = sl.assign(F=sl["Fournisseur"].map(as_text)).groupby("F")["délai"].mean()
        pf["Délai moyen (j)"] = pf.index.map(lambda n: round(dmoy.get(n), 1) if n in dmoy and dmoy.get(n) == dmoy.get(n) else None)
        pf["Taux"] = (pf["Livré"] / pf["Commandé"]).fillna(0)
        tab = pf.drop(columns=["Taux"]).copy()
        for c in ("Commandé", "Livré", "Reliquat"):
            tab[c] = tab[c].map(fmt_montant)
        jauge = pd.DataFrame({"Fournisseur": pf.index, "Taux de service": pf["Taux"].values,
                              "Commandé": pf["Commandé"].values}).sort_values("Commandé", ascending=False).head(15)
        graphs.jauge_barres(jauge, "Fournisseur", "Taux de service",
                            "Taux de service des fournisseurs (montant livré / commandé, 15 plus gros)", "ach-liv",
                            table=tab.sort_values("BC", ascending=False).reset_index())
