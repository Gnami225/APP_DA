"""Logistique › Pièces administratives de la flotte (intégration de VigieFlotte).

Carte grise, carte de transport, stationnement, visite technique, patente, assurance, papiers de douane et
autorisations porte-chars, rattachés aux engins du parc (PARC) par leur code. Un véhicule immatriculé est un
« camion » (pièces de route), les autres sont des « engins » (assurance, douane).

Tables : PIECES_PARC (état courant, une ligne par véhicule et par pièce), PIECES_HISTO (chaque renouvellement ou
modification : ancienne → nouvelle échéance, montant payé, justificatif, auteur) et PORTE_CHARS (couples).
"""
from __future__ import annotations

import io
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd
import streamlit as st

import pieces_regles as R
from logic import as_text, fmt_date, fmt_dh, fmt_montant, maintenant, nouvel_id, to_date, to_num
from schema import ROLES_PIECES_EDIT

DOSSIER_REPRISE = Path(__file__).resolve().parent / "vigieflotte"
POSS_AFF = {True: "Oui", False: "Non", None: "—"}
POSS_VAL = {"Oui": True, "Non": False, "—": None, "": None, None: None}
ETATS_FILTRE = [R.LIBELLE[c] for c in R.ORDRE]
OUI_NON = (R.POSSESSION, R.ANNUEL_JAN)  # saisies en Oui / Non (échéance au 31 janvier calculée pour les annuelles)


# =========================================================================== données
def _detenue(v):
    t = as_text(v).strip().lower()
    return True if t in ("oui", "true", "1", "ok") else False if t in ("non", "false", "0", "no") else None


def genre(r: dict) -> str:
    """Véhicule immatriculé = camion (pièces de route) ; sinon engin de chantier."""
    return "camion" if as_text(r.get("Immatriculation")).strip() else "engin"


def _version(ctx):
    from logic import version_tables
    return (version_tables(ctx, "PIECES_PARC", "PORTE_CHARS", "PARC"), date.today().isoformat())


@st.cache_resource(show_spinner=False, max_entries=2)
def _donnees(version, _ctx) -> pd.DataFrame:
    import logistique as LG
    p = LG.parc(_ctx)
    pp = _ctx.load("PIECES_PARC")
    cour = {(as_text(c).upper(), as_text(t)): r for c, t, r in
            zip(pp["Code_Parc"], pp["Type pièce"], pp.to_dict("records"))} if len(pp) else {}
    noms = _ctx.refs()["chantiers"]
    jour = date.today()
    out = []
    for e in p.to_dict("records"):
        if not e.get("actif", True):
            continue
        g = genre(e)
        for t in R.types_du_genre(g):
            r = cour.get((e["Code_Parc"], t), {})
            det, ech = _detenue(r.get("Détenue")), to_date(r.get("Échéance"))
            code, ech_eff, j = R.etat(t, det, ech, jour, g)
            out.append({"Code_Parc": e["Code_Parc"], "Immatriculation": as_text(e.get("Immatriculation")),
                        "Équipement": as_text(e.get("Équipement")), "Catégorie": as_text(e.get("Catégorie")),
                        "Chantier": noms.get(as_text(e.get("Chantier")), as_text(e.get("Chantier"))),
                        "Genre": g, "Type": t, "Pièce": R.TYPES[t]["label"], "Détenue": det, "Échéance saisie": ech,
                        "Échéance": ech_eff, "Jours": j, "code": code, "État": R.LIBELLE[code],
                        "N° pièce": as_text(r.get("N° pièce")), "Mis à jour le": as_text(r.get("Mis à jour le")),
                        "Mis à jour par": as_text(r.get("Mis à jour par")), "ID_Piece": as_text(r.get("ID_Piece"))})
    cols = ["Code_Parc", "Immatriculation", "Équipement", "Catégorie", "Chantier", "Genre", "Type", "Pièce", "Détenue",
            "Échéance saisie", "Échéance", "Jours", "code", "État", "N° pièce", "Mis à jour le", "Mis à jour par",
            "ID_Piece"]
    return pd.DataFrame(out, columns=cols)


def donnees(ctx) -> pd.DataFrame:
    return _donnees(_version(ctx), ctx)


def couples(ctx) -> pd.DataFrame:
    c = ctx.load("PORTE_CHARS")
    if not len(c):
        return pd.DataFrame(columns=["ID_Couple", "Véhicule A", "Véhicule B", "Échéance", "Notes", "code", "État",
                                     "Jours", "Mis à jour le", "Mis à jour par"])
    c = c.loc[c["Actif"].map(as_text) != "Non"].copy()
    res = [R.etat("porte_chars", True, to_date(e)) for e in c["Échéance"]]
    c["code"] = [x[0] for x in res]
    c["État"] = c["code"].map(R.LIBELLE)
    c["Jours"] = [x[2] for x in res]
    return c


def resume(ctx, horizon: int = 30) -> dict:
    """Pour l'accueil : pièces expirées, à renouveler sous `horizon` jours, porte-chars en alerte."""
    d = donnees(ctx)
    c = couples(ctx)
    return {"expirees": int((d["code"] == R.EXPIRE).sum()),
            "bientot": int(((d["code"] != R.EXPIRE) & d["Jours"].notna() & (d["Jours"] <= horizon)).sum()),
            "porte_chars": int(c["code"].isin([R.EXPIRE, R.A_RENOUVELER]).sum()) if len(c) else 0}


def par_engin(ctx) -> dict[str, dict]:
    """Code parc → pire état et pièces en défaut (voyant du parc, contrôle de la saisie, recherche)."""
    d = donnees(ctx)
    out = {}
    for code, g in d.groupby("Code_Parc"):
        exp = g.loc[g["code"] == R.EXPIRE, "Pièce"].tolist()
        ren = g.loc[g["code"] == R.A_RENOUVELER, "Pièce"].tolist()
        bloq = g.loc[(g["code"] == R.EXPIRE) & g["Type"].isin(R.BLOQUANTES), "Pièce"].tolist()
        nd = g.loc[g["code"] == R.NON_DETENU, "Pièce"].tolist()
        ar = g.loc[g["code"] == R.A_RENSEIGNER, "Pièce"].tolist()
        voy = "🔴" if exp else "🟠" if ren else "⚫" if nd else "⚪" if ar else "🟢"
        parts = [f"expirée : {', '.join(exp)}"] * bool(exp) + [f"à renouveler : {', '.join(ren)}"] * bool(ren) \
            + [f"non détenue : {', '.join(nd)}"] * bool(nd) + [f"à renseigner : {', '.join(ar)}"] * bool(ar)
        court = ", ".join(x for x in (f"{len(exp)} expirée(s)" * bool(exp), f"{len(ren)} à renouv." * bool(ren),
                                      f"{len(nd)} non détenue(s)" * bool(nd), f"{len(ar)} à renseigner" * bool(ar))
                          if x) or "à jour"
        out[code] = {"voyant": voy, "expirees": exp, "a_renouveler": ren, "bloquantes": bloq, "court": court,
                     "resume": " · ".join(parts) or "pièces à jour"}
    return out


# =========================================================================== écritures
def ecrire(ctx, maj: list[dict], action: str = "Modification", montant: float = 0.0, date_paiement=None,
           id_doc: str = "", lien: str = "", notes: str = "") -> int:
    """maj : [{Code_Parc, Type pièce, Détenue?, Échéance?, N° pièce?}] → met à jour PIECES_PARC (création si
    besoin) et trace chaque changement dans PIECES_HISTO. Renvoie le nombre de pièces modifiées."""
    store = ctx.get_store()
    pp = ctx.load("PIECES_PARC")
    cour = {(as_text(c).upper(), as_text(t)): r for c, t, r in
            zip(pp["Code_Parc"], pp["Type pièce"], pp.to_dict("records"))} if len(pp) else {}
    qui, quand = ctx.user["Nom"], maintenant()
    nouveaux, changes, histo = [], {}, []
    for m in maj:
        k = (as_text(m["Code_Parc"]).upper(), as_text(m["Type pièce"]))
        r = cour.get(k)
        champs = {c: m[c] for c in ("Détenue", "Échéance", "N° pièce", "Dernier renouvellement", "Notes") if c in m}
        if "Échéance" in champs:
            d = to_date(champs["Échéance"])
            champs["Échéance"] = d.isoformat() if d else ""
        avant = {c: as_text((r or {}).get(c)) for c in champs}
        if r is not None and all(as_text(champs[c]) == avant[c] for c in champs) and action != "Renouvellement":
            continue  # rien ne change : ni écriture ni ligne d'historique
        champs.update({"Mis à jour le": quand, "Mis à jour par": qui})
        if r is None:
            nouveaux.append({"ID_Piece": nouvel_id(10), "Code_Parc": k[0], "Type pièce": k[1], **champs})
        else:
            changes[as_text(r["ID_Piece"])] = champs
        histo.append({"ID_Histo": nouvel_id(10), "Date": quand, "Code_Parc": k[0], "Type pièce": k[1],
                      "Action": action, "Ancienne échéance": avant.get("Échéance", ""),
                      "Nouvelle échéance": champs.get("Échéance", avant.get("Échéance", "")),
                      "Détenue": as_text(champs.get("Détenue", avant.get("Détenue", ""))),
                      "Montant (F)": montant or "", "Date paiement": date_paiement.isoformat() if date_paiement else "",
                      "ID_Document": id_doc, "Lien": lien, "Par": qui, "Notes": notes})
    if nouveaux:
        store.append("PIECES_PARC", nouveaux)
    if changes:
        store.update_many("PIECES_PARC", "ID_Piece", changes)
    if histo:
        store.append("PIECES_HISTO", histo)
    if nouveaux or changes:
        ctx.refresh(False)
    return len(histo)


# =========================================================================== écran
def vue(ctx):
    edit = ctx.user.get("Rôle") in ROLES_PIECES_EDIT
    d = donnees(ctx)
    c = couples(ctx)
    pp = ctx.load("PIECES_PARC")
    if not len(pp) and not len(c):
        st.info("Aucune pièce enregistrée pour l'instant."
                + (" Chargez la reprise VigieFlotte dans **📥 Reprise & exports**." if edit else ""))
    import graphs as G
    n = len(d)
    conf = int(d["code"].isin(R.CONFORMES).sum())
    hz = int(to_num(_param(ctx, "Pièces : horizon d'alerte (jours)", "60")) or 60)
    G.kpis([{"label": "Pièces conformes", "valeur": f"{round(100 * conf / n) if n else 0} %",
             "aide": "Pièces à jour ou détenues, sur l'ensemble des pièces suivies."},
            {"label": "🔴 Pièces expirées", "valeur": int((d["code"] == R.EXPIRE).sum())},
            {"label": f"🟠 À renouveler sous {hz} j",
             "valeur": int(((d["code"] != R.EXPIRE) & d["Jours"].notna() & (d["Jours"] <= hz)).sum())},
            {"label": "🔗 Porte-chars en alerte",
             "valeur": int(c["code"].isin([R.EXPIRE, R.A_RENOUVELER]).sum()) if len(c) else 0}])
    vues = {"camion": "🚚 Camions", "engin": "🚜 Engins", "pc": "🔗 Porte-chars", "alertes": "🔔 Alertes",
            "couts": "💰 Coûts & historique", "reprise": "📥 Reprise & exports"}
    v = st.segmented_control("Pièces", list(vues), format_func=vues.get,
                             default=None if "pc-vue" in st.session_state else "alertes", key="pc-vue",
                             label_visibility="collapsed") or "alertes"
    if v in ("camion", "engin"):
        _vue_genre(ctx, d, v, edit)
    elif v == "pc":
        _vue_porte_chars(ctx, c, edit)
    elif v == "alertes":
        _vue_alertes(ctx, d, c, hz, edit)
    elif v == "couts":
        _vue_couts(ctx)
    else:
        _vue_reprise(ctx, d, c, edit)


def _param(ctx, cle: str, defaut: str) -> str:
    from achats import params
    return as_text(params(ctx).get(cle)) or defaut


def _cellule(r) -> str:
    """Contenu d'une case du tableau de consultation : voyant + échéance."""
    ech = r["Échéance"]
    return R.LIBELLE[r["code"]].split(" ", 1)[0] + (f" {ech:%d/%m/%Y}" if isinstance(ech, date) else
                                                    f" {R.LIBELLE[r['code']].split(' ', 1)[1]}")


def _vue_genre(ctx, d: pd.DataFrame, g: str, edit: bool):
    d = d.loc[d["Genre"] == g]
    d0 = d
    if not len(d):
        st.info("Aucun véhicule de cette catégorie dans le parc.")
        return
    types = R.types_du_genre(g)
    labels = {t: R.TYPES[t]["label"] for t in types}
    c1, c2, c3 = st.columns([3, 2, 2])
    q = c1.text_input("Rechercher", key=f"pc-q-{g}", placeholder="code, immatriculation, catégorie, chantier…")
    cat = c2.multiselect("Catégorie", sorted(set(d["Catégorie"]) - {""}), key=f"pc-cat-{g}", placeholder="Toutes")
    ch = c3.multiselect("Chantier", sorted(set(d["Chantier"]) - {""}), key=f"pc-ch-{g}", placeholder="Tous")
    fe = st.pills("États", ETATS_FILTRE, selection_mode="multi", key=f"pc-et-{g}", label_visibility="collapsed",
                  help="Véhicules ayant au moins une pièce dans l'un de ces états")
    # ---- filtres par colonne : pièces affichées + état de chaque pièce
    k_aff = f"pc-aff-{g}"
    actifs = len(st.session_state.get(k_aff) or []) + sum(
        1 for t in types if st.session_state.get(f"pc-fp-{g}-{t}"))
    with st.expander("🔎 Filtrer par pièce (colonnes)" + (f" · {actifs} filtre(s) actif(s)" if actifs else ""),
                     expanded=bool(actifs)):
        aff = st.pills("Pièces affichées", list(labels), format_func=labels.get, selection_mode="multi", key=k_aff,
                       help="Ne montrer que ces colonnes (ex. Patente et Visite technique). Rien de choisi = toutes.")
        st.caption("État de chaque pièce : ne garder que les véhicules dont la pièce est dans l'état choisi "
                   "(les filtres se cumulent).")
        grille = st.columns(3)
        filtres_piece = {}
        for i, t in enumerate(aff or types):
            sel = grille[i % 3].multiselect(labels[t], ETATS_FILTRE, key=f"pc-fp-{g}-{t}", placeholder="Tous les états")
            if sel:
                filtres_piece[t] = sel
        if actifs and st.button("Effacer les filtres de pièces", key=f"pc-fraz-{g}"):
            for kk in [k_aff] + [f"pc-fp-{g}-{t}" for t in types]:
                st.session_state.pop(kk, None)
            st.rerun()
    if aff:
        types = [t for t in types if t in aff]
    codes = d.copy()
    if q.strip():
        t = q.strip().lower()
        codes = codes.loc[(codes["Code_Parc"] + " " + codes["Immatriculation"] + " " + codes["Catégorie"] + " "
                           + codes["Équipement"] + " " + codes["Chantier"]).str.lower().str.contains(t, regex=False)]
    if cat:
        codes = codes.loc[codes["Catégorie"].isin(cat)]
    if ch:
        codes = codes.loc[codes["Chantier"].isin(ch)]
    if fe:
        codes = codes.loc[codes["État"].isin(fe) & codes["Type"].isin(types)]
    garder = set(codes["Code_Parc"])
    for t, sel in filtres_piece.items():
        ok = set(d.loc[(d["Type"] == t) & d["État"].isin(sel), "Code_Parc"])
        garder &= ok
    d = d.loc[d["Code_Parc"].isin(garder)]
    if not len(d):
        st.info("Aucun véhicule ne correspond à ces filtres.")
        return
    modif = edit and st.toggle("✏️ Modifier les pièces", key=f"pc-mod-{g}",
                               help="Possession : Oui / Non / —. Les échéances se saisissent au calendrier.")
    ident = d.drop_duplicates("Code_Parc")[["Code_Parc", "Immatriculation", "Catégorie", "Chantier"]] \
        .set_index("Code_Parc")
    if not modif:
        large = d.assign(c=[_cellule(r) for r in d.to_dict("records")]) \
            .pivot(index="Code_Parc", columns="Pièce", values="c")
        large = ident.join(large.reindex(columns=[R.TYPES[t]["label"] for t in types])).reset_index()
        if g == "engin":
            large = large.drop(columns=["Immatriculation"])
        st.caption(f"{len(large)} véhicule(s) · 🟢 à jour / détenue · 🟠 à renouveler · 🔴 expirée · "
                   "⚫ non détenue · ⚪ à renseigner")
        st.dataframe(large, hide_index=True, width="stretch", height=min(38 * len(large) + 40, 620),
                     column_config={"Code_Parc": st.column_config.TextColumn("Code", pinned=True)})
        nb_tot = d0["Code_Parc"].nunique()
        if len(large) < nb_tot or len(types) < len(R.types_du_genre(g)):
            st.download_button("📊 Exporter ce tableau (Excel)",
                               data=lambda large=large: _xls_simple(large.rename(columns={"Code_Parc": "Code"}),
                                                                    "Pièces"),
                               file_name=f"pieces_{g}s_selection_{date.today()}.xlsx", key=f"pc-xls-{g}")
    else:
        base = []
        for code, gg in d.groupby("Code_Parc", sort=True):
            row = {"Code_Parc": code, "Immatriculation": ident.at[code, "Immatriculation"],
                   "Catégorie": ident.at[code, "Catégorie"]}
            for r in gg.to_dict("records"):
                if r["Type"] not in types:  # colonne masquée par le filtre « Pièces affichées »
                    continue
                lab = R.TYPES[r["Type"]]["label"]
                row[lab] = POSS_AFF[r["Détenue"]] if R.nature(r["Type"], g) in OUI_NON else r["Échéance saisie"]
            base.append(row)
        base = pd.DataFrame(base)
        cfg = {"Code_Parc": st.column_config.TextColumn("Code", disabled=True, pinned=True),
               "Immatriculation": st.column_config.TextColumn(disabled=True),
               "Catégorie": st.column_config.TextColumn(disabled=True)}
        for t in types:
            lab = R.TYPES[t]["label"]
            if R.nature(t, g) in OUI_NON:
                cfg[lab] = st.column_config.SelectboxColumn(lab, options=["Oui", "Non", "—"])
            else:
                cfg[lab] = st.column_config.DateColumn(f"{lab} — échéance", format="DD/MM/YYYY")
                base[lab] = pd.to_datetime(base[lab], errors="coerce")  # type date même si la colonne est vide
        st.caption("Modifiez les cases puis enregistrez. Une échéance saisie vaut pièce détenue. Carte de "
                   "stationnement et patente : Oui / Non, l'échéance est le 31 janvier.")
        ed = st.data_editor(base, hide_index=True, width="stretch", key=f"pc-ed-{g}-{len(base)}",
                            column_config=cfg, height=min(38 * len(base) + 40, 620))
        if st.button("💾 Enregistrer les modifications", type="primary", key=f"pc-save-{g}"):
            maj = []
            for (_, a), (_, b) in zip(base.iterrows(), ed.iterrows()):
                for t in types:
                    lab = R.TYPES[t]["label"]
                    va, vb = a[lab], b[lab]
                    if R.nature(t, g) in OUI_NON:
                        if as_text(va) != as_text(vb):
                            maj.append({"Code_Parc": b["Code_Parc"], "Type pièce": t,
                                        "Détenue": {"Oui": "Oui", "Non": "Non"}.get(as_text(vb), "")})
                    else:
                        da, db = to_date(va) if pd.notna(va) else None, to_date(vb) if pd.notna(vb) else None
                        if da != db:
                            maj.append({"Code_Parc": b["Code_Parc"], "Type pièce": t, "Échéance": db or "",
                                        "Détenue": "Oui" if db else ""})
            n = ecrire(ctx, maj)
            st.session_state["pc-msg"] = f"{n} pièce(s) mise(s) à jour." if n else "Aucune modification."
            st.rerun()
    if st.session_state.get("pc-msg"):
        st.success(st.session_state.pop("pc-msg"))
    if edit:
        _renouveler(ctx, d, g)


def _renouveler(ctx, d: pd.DataFrame, g: str):
    with st.container(border=True, key=f"carte-renouv-{g}"):
        st.markdown("**🔄 Renouveler une pièce** — l'échéance suivante est proposée selon la règle de la pièce.")
        eq = d.drop_duplicates("Code_Parc")
        lab = {r["Code_Parc"]: f"{r['Code_Parc']} · {r['Immatriculation'] or r['Catégorie']} · {r['Chantier']}"
               for r in eq.to_dict("records")}
        c1, c2 = st.columns([2, 2])
        code = c1.selectbox("Véhicule", list(lab), format_func=lab.get, index=None, key=f"pc-rn-v-{g}",
                            placeholder="Choisir…")
        types = [t for t in R.types_du_genre(g) if R.nature(t, g) != R.POSSESSION]
        if not types:
            st.caption("Les pièces des engins (assurance, douane) se suivent en Oui / Non : utilisez ✏️ Modifier.")
            return
        if not code:
            return
        cour = {r["Type"]: r for r in d.loc[d["Code_Parc"] == code].to_dict("records")}
        t = c2.selectbox("Pièce", types, format_func=lambda x: f"{R.TYPES[x]['label']} — {cour[x]['État']}"
                         + (f" ({cour[x]['Échéance']:%d/%m/%Y})" if isinstance(cour[x]["Échéance"], date) else ""),
                         key=f"pc-rn-t-{g}")
        # renouvellement anticipé : la nouvelle période part de l'échéance ; pièce expirée : d'aujourd'hui
        base = max(cour[t]["Échéance"], date.today()) if isinstance(cour[t]["Échéance"], date) else date.today()
        c3, c4, c5, c6 = st.columns(4)
        nouv = c3.date_input("Nouvelle échéance", value=R.prochaine_echeance(t, base), format="DD/MM/YYYY",
                             key=f"pc-rn-d-{g}-{code}-{t}")
        num = c4.text_input("N° de la pièce", value=cour[t]["N° pièce"], key=f"pc-rn-n-{g}-{code}-{t}")
        mt = c5.number_input("Montant payé (F)", min_value=0, step=5000, key=f"pc-rn-m-{g}-{code}-{t}")
        dp = c6.date_input("Payé le", value=date.today(), format="DD/MM/YYYY", key=f"pc-rn-p-{g}-{code}-{t}")
        f = st.file_uploader("Justificatif (scan, photo ou PDF — facultatif)", type=["pdf", "jpg", "jpeg", "png"],
                             key=f"pc-rn-f-{g}-{code}-{t}")
        if st.button("✅ Enregistrer le renouvellement", type="primary", key=f"pc-rn-go-{g}"):
            id_doc, lien = _archiver(ctx, f, code, R.TYPES[t]["label"]) if f is not None else ("", "")
            ecrire(ctx, [{"Code_Parc": code, "Type pièce": t, "Détenue": "Oui", "Échéance": nouv, "N° pièce": num,
                          "Dernier renouvellement": date.today().isoformat()}],
                   action="Renouvellement", montant=float(mt), date_paiement=dp, id_doc=id_doc, lien=lien)
            st.session_state["pc-msg"] = (f"{R.TYPES[t]['label']} de {code} renouvelée jusqu'au {nouv:%d/%m/%Y}"
                                          + (f" — {fmt_montant(mt)} F enregistrés." if mt else "."))
            st.rerun()


def _archiver(ctx, f, code: str, piece: str) -> tuple[str, str]:
    """Justificatif archivé comme les BL (Drive) ; renvoie (ID_Document, lien)."""
    import documents
    octets = f.getvalue()
    fd = documents.fiche(ctx, {"Type": "Pièce administrative", "N° document": f"{code} {piece}",
                               "Date document": date.today().isoformat(), "Nom fichier": f.name,
                               "Empreinte": documents.empreinte(octets), "Écarts": code})
    if documents.configure():
        try:
            nom, b, mime = documents.preparer(f.name, octets)
            fd["ID Drive"], fd["Lien"] = documents.envoyer(f"{code} {piece} - {nom}", b, mime,
                                                           f"Pieces flotte/{code}", f"{piece} {code}")
        except documents.DocErreur as e:
            st.warning(f"{e} Justificatif non archivé.")
    else:
        st.caption("Archivage Drive non configuré : le justificatif est noté mais le fichier n'est pas conservé.")
    ctx.get_store().append("DOCUMENTS", [fd])
    return fd["ID_Document"], as_text(fd.get("Lien"))


# ---------------------------------------------------------------- porte-chars
def _vue_porte_chars(ctx, c: pd.DataFrame, edit: bool):
    st.caption("Autorisations de circulation hors gabarit, par couple tracteur + remorque : renouvellement tous les "
               "6 mois, alerte 1 mois avant l'échéance.")
    import logistique as LG
    p = LG.parc(ctx)
    connus = {as_text(x).upper().replace(" ", "").replace("-", "") for x in
              list(p["Immatriculation"]) + list(p["Code_Parc"])} if len(p) else set()
    base = pd.DataFrame({"ID_Couple": c["ID_Couple"].map(as_text) if len(c) else [],
                         "Véhicule A": c["Véhicule A"].map(as_text) if len(c) else [],
                         "Véhicule B": c["Véhicule B"].map(as_text) if len(c) else [],
                         "Échéance": [to_date(x) for x in c["Échéance"]] if len(c) else [],
                         "État": c["État"] if len(c) else [], "Notes": c["Notes"].map(as_text) if len(c) else []})
    # type date garanti, même sans aucun couple ou sans échéance (sinon la colonne est vue comme nombre)
    base["Échéance"] = pd.to_datetime(base["Échéance"], errors="coerce")
    for col in ("ID_Couple", "Véhicule A", "Véhicule B", "État", "Notes"):
        base[col] = base[col].astype("object")
    ed = st.data_editor(base, hide_index=True, width="stretch", key=f"pc-couples-{len(base)}",
                        num_rows="dynamic" if edit else "fixed", disabled=not edit,
                        column_config={"ID_Couple": None, "État": st.column_config.TextColumn(disabled=True),
                                       "Échéance": st.column_config.DateColumn(format="DD/MM/YYYY")})
    inconnus = sorted({v for v in list(ed["Véhicule A"]) + list(ed["Véhicule B"])
                       if as_text(v) and as_text(v).upper().replace(" ", "").replace("-", "") not in connus})
    if inconnus:
        st.warning("Immatriculation(s) absente(s) du parc : " + ", ".join(inconnus) + ". Vérifiez la saisie.")
    if not edit:
        return
    a, b = st.columns([1, 2])
    if a.button("💾 Enregistrer", type="primary", key="pc-couples-save"):
        store, qui, quand = ctx.get_store(), ctx.user["Nom"], maintenant()
        vus, nouveaux, changes = set(), [], {}
        for _, r in ed.iterrows():
            va, vb = as_text(r["Véhicule A"]).upper(), as_text(r["Véhicule B"]).upper()
            ech = to_date(r["Échéance"]) if pd.notna(r["Échéance"]) else None
            champs = {"Véhicule A": va, "Véhicule B": vb, "Échéance": ech.isoformat() if ech else "",
                      "Notes": as_text(r["Notes"]), "Actif": "Oui", "Mis à jour le": quand, "Mis à jour par": qui}
            idc = as_text(r.get("ID_Couple"))
            if idc:
                vus.add(idc)
                av = c.loc[c["ID_Couple"].map(as_text) == idc].iloc[0]
                if any(as_text(av[k]) != champs[k] for k in ("Véhicule A", "Véhicule B", "Échéance", "Notes")):
                    changes[idc] = champs
            elif va and vb:
                nouveaux.append({"ID_Couple": nouvel_id(8), **champs})
        for idc in set(c["ID_Couple"].map(as_text)) - vus if len(c) else []:
            changes[idc] = {"Actif": "Non", "Mis à jour le": quand, "Mis à jour par": qui}  # retiré, pas effacé
        if nouveaux:
            store.append("PORTE_CHARS", nouveaux)
        if changes:
            store.update_many("PORTE_CHARS", "ID_Couple", changes)
        ctx.refresh(False)
        st.session_state["pc-msg"] = f"Porte-chars : {len(nouveaux)} ajouté(s), {len(changes)} modifié(s)."
        st.rerun()
    if len(c):
        lab = {i: f"{x} & {y} — {e}" for i, x, y, e in zip(c["ID_Couple"].map(as_text), c["Véhicule A"],
                                                            c["Véhicule B"], c["État"])}
        sel = b.selectbox("Renouveler (+6 mois)", list(lab), format_func=lab.get, index=None, key="pc-couple-rn",
                          placeholder="Choisir un couple…", label_visibility="collapsed")
        if sel and b.button("🔄 Renouveler ce couple (+6 mois)", key="pc-couple-rn-go"):
            av = c.loc[c["ID_Couple"].map(as_text) == sel].iloc[0]
            base = to_date(av["Échéance"]) or date.today()
            nd = R.prochaine_echeance("porte_chars", max(base, date.today()))
            ctx.get_store().update_many("PORTE_CHARS", "ID_Couple", {sel: {
                "Échéance": nd.isoformat(), "Mis à jour le": maintenant(), "Mis à jour par": ctx.user["Nom"]}})
            ctx.get_store().append("PIECES_HISTO", [{
                "ID_Histo": nouvel_id(10), "Date": maintenant(), "Code_Parc": f"{av['Véhicule A']} & {av['Véhicule B']}",
                "Type pièce": "porte_chars", "Action": "Renouvellement", "Ancienne échéance": as_text(av["Échéance"]),
                "Nouvelle échéance": nd.isoformat(), "Détenue": "Oui", "Par": ctx.user["Nom"]}])
            ctx.refresh(False)
            st.session_state["pc-msg"] = f"Autorisation porte-chars renouvelée jusqu'au {nd:%d/%m/%Y}."
            st.rerun()
    if st.session_state.get("pc-msg"):
        st.success(st.session_state.pop("pc-msg"))


# ---------------------------------------------------------------- alertes
def alertes(ctx, horizon: int) -> pd.DataFrame:
    """Pièces expirées ou dont l'échéance tombe dans `horizon` jours, porte-chars compris (les plus urgentes
    d'abord)."""
    d = donnees(ctx)
    a = d.loc[(d["code"] == R.EXPIRE) | (d["Jours"].notna() & (d["Jours"] <= horizon))]
    t = pd.DataFrame({"Véhicule": a["Code_Parc"], "Immatriculation": a["Immatriculation"],
                      "Catégorie": a["Catégorie"], "Chantier": a["Chantier"], "Pièce": a["Pièce"],
                      "Échéance": a["Échéance"], "Jours": a["Jours"], "État": a["État"]})
    c = couples(ctx)
    if len(c):
        c = c.loc[(c["code"] == R.EXPIRE) | (c["Jours"].notna() & (c["Jours"] <= horizon))]
        t = pd.concat([t, pd.DataFrame({"Véhicule": c["Véhicule A"] + " & " + c["Véhicule B"], "Immatriculation": "",
                                        "Catégorie": "Porte-chars (couple)", "Chantier": "",
                                        "Pièce": R.PORTE_CHARS["label"], "Échéance": c["Échéance"].map(to_date),
                                        "Jours": c["Jours"], "État": c["État"]})], ignore_index=True)
    return t.sort_values("Jours", na_position="last").reset_index(drop=True)


def _xls_simple(df: pd.DataFrame, feuille: str) -> bytes:
    buf = io.BytesIO()
    df.to_excel(buf, index=False, sheet_name=feuille)
    return buf.getvalue()


def _vue_alertes(ctx, d: pd.DataFrame, c: pd.DataFrame, hz: int, edit: bool):
    h = st.slider("Horizon d'alerte (jours)", 7, 180, hz, step=7, key="pc-hz")
    a = alertes(ctx, h)
    if not len(a):
        st.success(f"Aucune pièce expirée ni à renouveler dans les {h} prochains jours.")
    else:
        import graphs as G
        f = G.filtres(a, "pc-alertes")
        st.caption(f"{len(f)} pièce(s) affichée(s) sur {len(a)} à traiter, la plus urgente en premier. Pour "
                   "renouveler : onglet 🚚 Camions ou 🚜 Engins › 🔄 Renouveler une pièce.")
        st.dataframe(f.assign(Échéance=f["Échéance"].map(fmt_date)), hide_index=True, width="stretch",
                     height=min(36 * len(f) + 40, 560),
                     column_config={"Jours": st.column_config.NumberColumn("Jours restants", format="%d j")})
        if len(f) < len(a):
            st.download_button("📊 Exporter la sélection (Excel)", data=lambda f=f: _xls_simple(f, "Alertes"),
                               file_name=f"alertes_selection_{date.today()}.xlsx", key="pc-xls-sel")
    c1, c2, c3 = st.columns(3)
    c1.download_button("📄 État des pièces (PDF)", data=lambda: pdf(ctx, h), file_name=f"pieces_flotte_{date.today()}.pdf",
                       mime="application/pdf", key="pc-pdf", width="stretch")
    c2.download_button("📊 Export complet (Excel)", data=lambda: excel(ctx, h), key="pc-xls", width="stretch",
                       file_name=f"pieces_flotte_{date.today()}.xlsx")
    if edit and c3.button("✉️ Envoyer l'alerte par e-mail", key="pc-mail", width="stretch"):
        ok, msg = envoyer_alerte(ctx, h)
        (st.success if ok else st.warning)(msg)


# ---------------------------------------------------------------- coûts
def _vue_couts(ctx):
    h = ctx.load("PIECES_HISTO")
    if not len(h):
        st.info("Aucun renouvellement enregistré pour l'instant : les montants saisis lors des renouvellements "
                "alimentent ce suivi.")
        return
    import graphs as G
    h = h.copy()
    h["m"] = h["Montant (F)"].map(to_num)
    h["dp"] = pd.to_datetime([to_date(a) or to_date(b) for a, b in zip(h["Date paiement"], h["Date"])], errors="coerce")
    h["Pièce"] = h["Type pièce"].map(lambda t: R.TYPES.get(t, R.PORTE_CHARS)["label"] if as_text(t) else "—")
    an = date.today().year
    G.kpis([{"label": f"Dépense {an}", "valeur": f"{fmt_montant(h.loc[h['dp'].dt.year == an, 'm'].sum())} F"},
            {"label": "Total enregistré", "valeur": f"{fmt_montant(h['m'].sum())} F"},
            {"label": "Renouvellements", "valeur": int((h["Action"].map(as_text) == "Renouvellement").sum())},
            {"label": "Modifications tracées", "valeur": len(h)}])
    paye = h.loc[h["m"] > 0]
    if len(paye):
        a, b = st.columns(2)
        with a:
            m = paye.groupby(paye["dp"].dt.strftime("%Y-%m"))["m"].sum().reset_index()
            G.barres(m.rename(columns={"dp": "Mois", "m": "Montant"}), "Mois", "Montant", "Dépense par mois", "pc-g1",
                     unite="F")
        with b:
            G.barres(paye.groupby("Pièce")["m"].sum().reset_index().rename(columns={"m": "Montant"}), "Pièce",
                     "Montant", "Dépense par type de pièce", "pc-g2", unite="F")
    st.markdown("###### Historique (qui a changé quoi, et quand)")
    v = h.sort_values("Date", ascending=False)
    st.dataframe(pd.DataFrame({"Date et heure": v["Date"].map(fmt_dh), "Véhicule": v["Code_Parc"], "Pièce": v["Pièce"],
                               "Action": v["Action"], "Ancienne échéance": v["Ancienne échéance"].map(fmt_date),
                               "Nouvelle échéance": v["Nouvelle échéance"].map(fmt_date), "Montant (F)": v["m"],
                               "Par": v["Par"], "Justificatif": v["Lien"].map(as_text), "Notes": v["Notes"]}),
                 hide_index=True, width="stretch", height=420,
                 column_config={"Montant (F)": st.column_config.NumberColumn(format="localized"),
                                "Justificatif": st.column_config.LinkColumn(display_text="ouvrir")})


# ---------------------------------------------------------------- reprise & exports
def _sniff(nom: str, txt: str) -> str | None:
    """Reconnaît un fichier VigieFlotte : ancien format « | » (par son nom) ou export CSV (par ses colonnes)."""
    tete = txt.lstrip("\ufeff").split("\n", 1)[0]
    if "Matricule" in tete and "Douanes" in tete:
        return "engins_csv"
    if "Immat." in tete and "Carte grise" in tete:
        return "camions_csv"
    if "Véhicule A" in tete and "Véhicule B" in tete:
        return "couples_csv"
    n = nom.lower()
    for cle in ("engins", "camions", "couples"):
        if cle in n and "|" in tete:
            return f"{cle}_psv"
    return None


def lire_reprise(dossier: Path = DOSSIER_REPRISE, fichiers: dict | None = None) -> dict:
    """Fichiers VigieFlotte → lignes à écrire. Accepte les exports CSV de VigieFlotte (engins, camions, couples
    porte-chars) et l'ancien format « | » (engins.psv, camions.psv, couples.psv). Sans fichier déposé : ceux du
    dossier vigieflotte/ fournis avec l'app (le CSV, plus récent, prime sur le « | »)."""
    if not fichiers:
        fichiers = {f.name: f.read_text(encoding="utf-8-sig") for f in sorted(dossier.glob("*"))
                    if f.suffix.lower() in (".csv", ".psv", ".txt")} if dossier.exists() else {}
    sources = {}
    for nom, txt in fichiers.items():
        k = _sniff(nom, txt)
        if k:
            sources[k] = txt
    for cle in ("engins", "camions", "couples"):  # un CSV remplace l'ancien format pour le même contenu
        if f"{cle}_csv" in sources:
            sources.pop(f"{cle}_psv", None)

    def psv(txt):
        return [[c.strip() for c in l.split("|")] for l in txt.splitlines() if l.strip()]

    def csv(txt):
        return pd.read_csv(io.StringIO(txt.lstrip("\ufeff")), dtype=str).fillna("").to_dict("records")

    def poss(v):
        s = as_text(v).strip().upper()
        return "Oui" if s in ("OK", "OUI", "TRUE", "1") else "Non" if s in ("NO", "NON", "FALSE", "0") else ""

    def dt(v):
        s = as_text(v).strip()
        for f in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y"):
            try:
                return datetime.strptime(s[:10], f).date()
            except ValueError:
                pass
        return None

    def iso(v):
        d = dt(v)
        return d.isoformat() if d else ""
    pieces, vehicules, cps = [], [], []

    def engin(code, chassis, douane, assur, fichier):
        serie = _norm_id(chassis) if _norm_id(chassis) not in ("NA", "EFFACE", "EFFACÉ") else ""
        vehicules.append({"code": code.upper(), "immat": "", "serie": serie, "genre": "engin", "fichier": fichier})
        pieces.extend([{"code": code.upper(), "immat": "", "serie": serie, "Type pièce": "douanes",
                        "Détenue": poss(douane)},
                       {"code": code.upper(), "immat": "", "serie": serie, "Type pièce": "assurance",
                        "Détenue": poss(assur)}])

    def camion(code, immat, chassis, valeurs, fichier):
        code, immat = code.upper(), _norm_id(immat)
        vehicules.append({"code": code, "immat": immat, "serie": _norm_id(chassis), "genre": "camion",
                          "fichier": fichier})
        for t, pv, ech in valeurs:
            d = {"code": code, "immat": immat, "serie": _norm_id(chassis), "Type pièce": t}
            if R.TYPES[t]["kind"] == R.DATE:
                d.update({"Échéance": iso(ech), "Détenue": "Oui" if iso(ech) else poss(pv)})
            else:
                d["Détenue"] = poss(pv)
            pieces.append(d)

    if "engins_csv" in sources:
        for r in csv(sources["engins_csv"]):
            engin(r.get("Matricule", ""), r.get("N° châssis", ""), r.get("Douanes"), r.get("Assurance"), "engins")
    elif "engins_psv" in sources:
        for r in psv(sources["engins_psv"]):
            r = (r + [""] * 7)[:7]
            engin(r[0], r[1], r[5], r[6], "engins")
    if "camions_csv" in sources:
        for r in csv(sources["camions_csv"]):
            camion(r.get("Code", ""), r.get("Immat.", ""), r.get("N° châssis", ""), [
                ("carte_grise", r.get("Carte grise"), None),
                ("carte_transport", "", r.get("Transport — échéance")),
                ("carte_stationnement", r.get("Stationnement"), None),
                ("visite_technique", "", r.get("Visite tech. — échéance")),
                ("patente", r.get("Patente"), None),
                ("assurance", "", r.get("Assurance — échéance"))], "camions")
    elif "camions_psv" in sources:
        for r in psv(sources["camions_psv"]):
            r = (r + [""] * 22)[:22]
            camion(r[0], r[1], r[18], [("carte_grise", r[11], None), ("carte_transport", r[12], r[20]),
                                       ("carte_stationnement", r[13], None), ("visite_technique", r[14], r[21]),
                                       ("patente", r[15], None), ("assurance", r[16], r[19])], "camions")
    if "couples_csv" in sources:
        for r in csv(sources["couples_csv"]):
            cps.append({"Véhicule A": as_text(r.get("Véhicule A")).strip().upper(),
                        "Véhicule B": as_text(r.get("Véhicule B")).strip().upper(), "Échéance": iso(r.get("Échéance"))})
    elif "couples_psv" in sources:
        for r in psv(sources["couples_psv"]):
            r = (r + [""] * 2)[:2]
            sep = "&" if "&" in r[0] else ("/" if "/" in r[0] else None)
            a, b = (r[0].split(sep, 1) if sep else (r[0], ""))
            cps.append({"Véhicule A": a.strip().upper(), "Véhicule B": b.strip().upper(), "Échéance": iso(r[1])})
    return {"pieces": pieces, "vehicules": vehicules, "couples": cps, "sources": sorted(sources)}


def _norm_id(v) -> str:
    return "".join(ch for ch in as_text(v).upper() if ch.isalnum())


def rapprocher(ctx, rep: dict) -> tuple[list[dict], dict]:
    """Rattache chaque pièce lue à un engin du parc : immatriculation, puis n° de châssis, puis code.

    La plaque et le châssis identifient le véhicule physique (une carte grise suit la plaque) : un code différent
    dans VigieFlotte (ancien code, faute de frappe, code réutilisé dans un autre fichier) est donc corrigé sans
    alerte. Seuls restent « à vérifier » les cas où les identifiants se contredisent vraiment : deux codes inversés
    (le code A pointe sur le véhicule B et inversement) ou deux véhicules du fichier qui tombent sur le même engin.
    Renvoie (pièces, {"resolus": [...], "a_verifier": [...], "introuvables": [...]}).
    """
    import logistique as LG
    from collections import defaultdict
    p = LG.parc(ctx)
    codes_parc = {as_text(c).upper() for c in p["Code_Parc"]}
    par_code = {c: c for c in codes_parc}
    if "Ancien code" in p:  # après le passage aux codes officiels, les fichiers VigieFlotte gardent les anciens codes
        par_code.update({as_text(a).upper(): as_text(c).upper() for c, a in zip(p["Code_Parc"], p["Ancien code"])
                         if as_text(a)})
    par_immat = {_norm_id(i): as_text(c).upper() for c, i in zip(p["Code_Parc"], p["Immatriculation"]) if _norm_id(i)}
    par_serie = {_norm_id(i): as_text(c).upper() for c, i in zip(p["Code_Parc"], p["N° série"])
                 if len(_norm_id(i)) >= 5} if "N° série" in p else {}

    def resoudre(v):
        if v.get("immat") and par_immat.get(v["immat"]):
            return par_immat[v["immat"]], f"immatriculation {v['immat']}"
        if v.get("serie") and par_serie.get(v["serie"]):
            return par_serie[v["serie"]], f"n° de châssis {v['serie']}"
        if par_code.get(v.get("code")):
            return par_code[v["code"]], "code"
        return None, ""

    # 1. chaque véhicule du fichier → engin du parc
    vus = {}
    for v in rep["vehicules"]:
        cle = (v["fichier"], v["code"], v["immat"], v["serie"])
        vus[cle] = (*resoudre(v), v)
    reclame = defaultdict(set)  # engin du parc → codes du fichier qui y aboutissent
    for (f, code, im, se), (cible, par, v) in vus.items():
        if cible:
            reclame[cible].add(code)
    resolus, a_verifier, introuvables = [], [], []
    deja = set()
    for (f, code, im, se), (cible, par, v) in vus.items():
        if not cible:
            lib = f"{code or im or se} ({f}) : absent du parc — ses pièces ne sont pas chargées. Ajoutez l'engin dans " \
                  "Parc & tarifs (avec son immatriculation ou son n° de châssis) puis relancez la reprise."
            if lib not in deja:
                introuvables.append(lib)
                deja.add(lib)
            continue
        if not code:
            resolus.append(f"Véhicule sans code ({f}) → {cible}, reconnu par {par}.")
            continue
        if code == cible or par == "code":
            continue
        inverse = code in codes_parc and any(c != code for c in reclame.get(code, set())) \
            and cible in {c for c in reclame.get(code, set())}
        if inverse:
            k = tuple(sorted((code, cible)))
            if k not in deja:
                deja.add(k)
                a_verifier.append(
                    f"**{k[0]} et {k[1]} semblent inversés** : VigieFlotte et le parc n'associent pas les mêmes "
                    f"immatriculations à ces deux codes. Les pièces suivent la plaque (elles sont justes) ; vérifiez sur "
                    f"le terrain quel tracteur porte quel code, puis corrigez la source fautive.")
            continue
        motif = ("ancien code ou code renommé" if code not in codes_parc
                 else "code déjà porté par un autre véhicule du parc")
        if _norm_id(code).replace("O", "0") == _norm_id(cible).replace("O", "0"):
            motif = "faute de frappe (lettre O / chiffre 0)"
        lib = f"{code} → {cible} ({motif}, reconnu par {par})."
        if lib not in deja:
            resolus.append(lib)
            deja.add(lib)
    # deux véhicules distincts du fichier sur le même engin du parc
    for cible, codes in reclame.items():
        lignes = [v for (cible2, par, v) in vus.values() if cible2 == cible]
        ids = {(v["immat"], v["serie"]) for v in lignes if v["immat"] or v["serie"]}
        if len(ids) > 1 and len({v["immat"] for v in lignes if v["immat"]}) > 1:
            a_verifier.append(f"**{cible}** reçoit {len(ids)} véhicules différents du fichier ({', '.join(sorted(codes))}) :"
                              " vérifiez les immatriculations dans le parc.")
    from collections import Counter
    for (fichier, code), n in Counter((v["fichier"], v["code"]) for v in rep["vehicules"]).items():
        if n > 1 and code:
            cibles = {vus[(v["fichier"], v["code"], v["immat"], v["serie"])][0] for v in rep["vehicules"]
                      if v["fichier"] == fichier and v["code"] == code}
            if len(cibles) == n and None not in cibles:
                resolus.append(f"Code {code} présent {n} fois dans le fichier {fichier} → chaque véhicule reconnu par "
                               f"sa plaque ({', '.join(sorted(cibles))}).")
            else:
                a_verifier.append(f"**Code {code} présent {n} fois** dans le fichier {fichier} sans pouvoir distinguer "
                                  "les véhicules : renseignez leurs immatriculations.")

    # 2. pièces → engin du parc
    out = []
    for x in rep["pieces"]:
        code, _ = resoudre(x)
        if code:
            out.append({"Code_Parc": code, "Type pièce": x["Type pièce"], "Détenue": x["Détenue"],
                        **({"Échéance": x["Échéance"]} if "Échéance" in x else {})})
    # un même engin ne garde qu'une ligne par pièce (la dernière lue)
    out = list({(o["Code_Parc"], o["Type pièce"]): o for o in out}.values())
    return out, {"resolus": resolus, "a_verifier": a_verifier, "introuvables": introuvables}


def apercu(ctx, pcs: list[dict]) -> dict:
    """Ce que la reprise changerait dans l'app (avant de cliquer)."""
    pp = ctx.load("PIECES_PARC")
    cour = {(as_text(c).upper(), as_text(t)): r for c, t, r in
            zip(pp["Code_Parc"], pp["Type pièce"], pp.to_dict("records"))} if len(pp) else {}
    n = {"nouvelles": 0, "modifiees": 0, "identiques": 0, "dates_effacees": 0}
    for x in pcs:
        r = cour.get((x["Code_Parc"], x["Type pièce"]))
        if r is None:
            n["nouvelles"] += 1
            continue
        diff = [c for c in ("Détenue", "Échéance") if c in x and as_text(x[c]) != as_text(r.get(c))]
        if diff:
            n["modifiees"] += 1
            n["dates_effacees"] += int("Échéance" in diff and not x["Échéance"])
        else:
            n["identiques"] += 1
    return n


def _vue_reprise(ctx, d: pd.DataFrame, c: pd.DataFrame, edit: bool):
    h = 60
    st.markdown("##### 📤 Exports")
    a, b = st.columns(2)
    a.download_button("📄 État des pièces administratives (PDF)", data=lambda: pdf(ctx, h), mime="application/pdf",
                      file_name=f"pieces_flotte_{date.today()}.pdf", key="pc-pdf2", width="stretch")
    b.download_button("📊 Export complet (Excel)", data=lambda: excel(ctx, h), key="pc-xls2", width="stretch",
                      file_name=f"pieces_flotte_{date.today()}.xlsx")
    if not edit:
        return
    st.markdown("##### 📥 Reprise des données VigieFlotte")
    st.caption("Met à jour les pièces à partir des exports de VigieFlotte (CSV engins, camions et porte-chars — ou "
               "l'ancien format « | »). Sans fichier déposé, ce sont les exports fournis avec l'app qui sont utilisés. "
               "Chaque pièce est rattachée à l'engin du parc par son immatriculation, son n° de châssis ou son code ; "
               "seules les pièces qui changent sont réécrites, et chaque changement est tracé dans l'historique.")
    up = st.file_uploader("Exports VigieFlotte plus récents (facultatif)", type=["csv", "psv", "txt"],
                          accept_multiple_files=True, key="pc-rep-up")
    fichiers = {f.name: f.getvalue().decode("utf-8-sig", errors="replace") for f in up or []}
    rep = lire_reprise(fichiers=fichiers or None)
    if fichiers and not rep["sources"]:
        st.warning("Fichiers non reconnus : déposez les exports VigieFlotte (engins, camions, porte-chars).")
    pcs, anomalies = rapprocher(ctx, rep)
    ap = apercu(ctx, pcs)
    st.caption(f"Lu : {len(rep['vehicules'])} véhicule(s), {len(pcs)} pièce(s) rattachée(s) au parc, "
               f"{len(rep['couples'])} couple(s) porte-chars. Par rapport à l'app : **{ap['nouvelles']}** nouvelle(s), "
               f"**{ap['modifiees']}** modifiée(s) dont {ap['dates_effacees']} échéance(s) vidée(s), "
               f"{ap['identiques']} identique(s).")
    if anomalies["a_verifier"]:
        with st.expander(f"⚠️ {len(anomalies['a_verifier'])} point(s) à vérifier", expanded=True):
            st.markdown("\n".join(f"- {x}" for x in anomalies["a_verifier"]))
    if anomalies["introuvables"]:
        with st.expander(f"🚫 {len(anomalies['introuvables'])} véhicule(s) absent(s) du parc", expanded=False):
            st.markdown("\n".join(f"- {x}" for x in anomalies["introuvables"]))
    if anomalies["resolus"]:
        with st.expander(f"✅ {len(anomalies['resolus'])} écart(s) de code corrigé(s) automatiquement "
                         "(la plaque ou le châssis fait foi)", expanded=False):
            st.markdown("\n".join(f"- {x}" for x in anomalies["resolus"]))
    if st.button(f"📥 Mettre à jour ({ap['nouvelles'] + ap['modifiees']} pièce(s), {len(rep['couples'])} couple(s))",
                 type="primary", key="pc-rep-go", disabled=not pcs):
        n = ecrire(ctx, pcs, action="Reprise VigieFlotte")
        quand, qui = maintenant(), ctx.user["Nom"]
        cour = {(as_text(x).upper(), as_text(y).upper()): (as_text(i), as_text(e)) for i, x, y, e in
                zip(c["ID_Couple"], c["Véhicule A"], c["Véhicule B"], c["Échéance"])} if len(c) else {}
        nv, maj = [], {}
        for x in rep["couples"]:
            k = (x["Véhicule A"], x["Véhicule B"])
            if not x["Véhicule A"]:
                continue
            if k in cour:
                if cour[k][1] != x["Échéance"]:
                    maj[cour[k][0]] = {"Échéance": x["Échéance"], "Mis à jour le": quand, "Mis à jour par": qui}
            else:
                nv.append({"ID_Couple": nouvel_id(8), **x, "Notes": "", "Actif": "Oui", "Mis à jour le": quand,
                           "Mis à jour par": qui})
        if nv:
            ctx.get_store().append("PORTE_CHARS", nv)
        if maj:
            ctx.get_store().update_many("PORTE_CHARS", "ID_Couple", maj)
        if nv or maj:
            ctx.refresh(False)
        st.session_state["pc-msg"] = (f"Mise à jour terminée : {n} pièce(s) modifiée(s) ou créée(s), {len(nv)} couple(s) "
                                      f"ajouté(s), {len(maj)} échéance(s) porte-chars mise(s) à jour.")
        st.rerun()
    if st.session_state.get("pc-msg"):
        st.success(st.session_state.pop("pc-msg"))


def excel(ctx, horizon: int = 60) -> bytes:
    d = donnees(ctx)
    a = alertes(ctx, horizon)
    n = len(d)
    conf = int(d["code"].isin(R.CONFORMES).sum())
    syn = pd.DataFrame([["Édité le", fmt_dh(datetime.now())], ["Véhicules suivis", d["Code_Parc"].nunique()],
                        ["Pièces suivies", n], ["Taux de conformité (%)", round(100 * conf / n, 1) if n else 0],
                        ["Pièces expirées", int((d["code"] == R.EXPIRE).sum())],
                        ["À renouveler", int((d["code"] == R.A_RENOUVELER).sum())],
                        ["À renseigner", int((d["code"] == R.A_RENSEIGNER).sum())]], columns=["Indicateur", "Valeur"])
    pieces = d[["Code_Parc", "Immatriculation", "Catégorie", "Chantier", "Genre", "Pièce", "État", "Échéance", "Jours",
                "N° pièce", "Mis à jour le", "Mis à jour par"]].assign(État=d["État"].str[2:])
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as xl:
        syn.to_excel(xl, sheet_name="Synthèse", index=False)
        a.assign(État=a["État"].str[2:]).to_excel(xl, sheet_name=f"Alertes {horizon} j", index=False)
        pieces.to_excel(xl, sheet_name="Pièces", index=False)
        c = couples(ctx)
        if len(c):
            c[["Véhicule A", "Véhicule B", "Échéance", "Jours", "État", "Notes"]].assign(État=c["État"].str[2:]) \
                .to_excel(xl, sheet_name="Porte-chars", index=False)
        h = ctx.load("PIECES_HISTO")
        if len(h):
            h.drop(columns=["ID_Histo"]).to_excel(xl, sheet_name="Historique & coûts", index=False)
        for ws in xl.book.worksheets:
            for col in ws.columns:
                ws.column_dimensions[col[0].column_letter].width = min(40, max(10, *(len(str(x.value or "")) + 2
                                                                                     for x in col[:200])))
    return buf.getvalue()


def pdf(ctx, horizon: int = 60) -> bytes:
    from achats import params
    from pdf import build_pieces_pdf
    d = donnees(ctx)
    a = alertes(ctx, horizon)
    n = len(d)
    conf = int(d["code"].isin(R.CONFORMES).sum())
    kpi = [("Véhicules suivis", str(d["Code_Parc"].nunique())), ("Pièces suivies", str(n)),
           ("Taux de conformité", f"{round(100 * conf / n) if n else 0} %"),
           ("Pièces expirées", str(int((d["code"] == R.EXPIRE).sum()))),
           (f"À renouveler sous {horizon} j", str(int(((d["code"] != R.EXPIRE) & d["Jours"].notna()
                                                       & (d["Jours"] <= horizon)).sum()))),
           ("À renseigner", str(int((d["code"] == R.A_RENSEIGNER).sum())))]
    lignes = [[r["Véhicule"], r["Immatriculation"], r["Chantier"], r["Pièce"], fmt_date(r["Échéance"]),
               "" if pd.isna(r["Jours"]) else f"{int(r['Jours'])}", r["État"][2:]] for r in a.to_dict("records")]
    return build_pieces_pdf(params(ctx), kpi, lignes, horizon, fmt_dh(datetime.now()))


# ---------------------------------------------------------------- alerte e-mail
def destinataires(ctx) -> list[str]:
    u = ctx.load("UTILISATEURS")
    act = u["Actif"].map(lambda x: as_text(x).lower() not in ("non", "false", "0")) if "Actif" in u else True
    mails = [as_text(e) for e, r in zip(u["Email"], u["Rôle"].map(as_text)) if r in ROLES_PIECES_EDIT] \
        if len(u) else []
    if len(u) and "Actif" in u:
        mails = [as_text(e) for e, r, a in zip(u["Email"], u["Rôle"].map(as_text), act) if r in ROLES_PIECES_EDIT and a]
    mails += [x.strip() for x in _param(ctx, "Pièces : destinataires supplémentaires", "").split(",")]
    return list(dict.fromkeys(m for m in mails if "@" in m))


def envoyer_alerte(ctx, horizon: int | None = None, smtp: dict | None = None) -> tuple[bool, str]:
    from logic import send_email
    horizon = horizon or int(to_num(_param(ctx, "Pièces : horizon d'alerte (jours)", "60")) or 60)
    if smtp is None:
        try:
            smtp = st.secrets["smtp"]
        except Exception:  # noqa: BLE001
            smtp = None
    dest = destinataires(ctx)
    if not smtp:
        return False, "E-mail non configuré (section [smtp] des secrets)."
    if not dest:
        return False, "Aucun destinataire : renseignez l'e-mail des utilisateurs Logistique / Admin."
    a = alertes(ctx, horizon)
    exp = a.loc[a["État"].str.contains("Expir")]
    corps = [f"Pièces administratives de la flotte PWC — situation au {fmt_dh(datetime.now())}", "",
             f"{len(exp)} pièce(s) expirée(s) et {len(a) - len(exp)} à renouveler dans les {horizon} jours.", ""]
    for r in a.head(60).to_dict("records"):
        corps.append(f"- {r['État'][2:]:<14} {r['Véhicule']:<12} {r['Immatriculation']:<11} {r['Pièce']:<28} "
                     f"échéance {fmt_date(r['Échéance']) or '—'}"
                     + ("" if pd.isna(r["Jours"]) else f" ({int(r['Jours'])} j)"))
    if len(a) > 60:
        corps.append(f"… et {len(a) - 60} autre(s) : voir le PDF joint.")
    corps += ["", "Détail et renouvellements : application PWC Opérations › Logistique › 🛡️ Pièces administratives."]
    try:
        ok = send_email(smtp, dest, f"[PWC Flotte] {len(exp)} pièce(s) expirée(s), {len(a) - len(exp)} à renouveler",
                        "\n".join(corps), pdf_bytes=pdf(ctx, horizon), pdf_name=f"pieces_flotte_{date.today()}.pdf")
    except Exception as e:  # noqa: BLE001
        return False, f"Échec de l'envoi : {e}"
    return (True, f"Alerte envoyée à {', '.join(dest)} ({len(a)} pièce(s)).") if ok else \
        (False, "E-mail non envoyé (configuration incomplète).")


def alerte_hebdo(ctx) -> str | None:
    """Alerte e-mail automatique, une fois par semaine (à la première ouverture de l'app à partir du lundi) :
    aucune tâche planifiée à installer. La semaine déjà traitée est notée dans PIECES_HISTO (« Alerte e-mail »),
    ce qui évite un second envoi après un redémarrage du serveur."""
    semaine = f"{date.today():%G-S%V}"
    return _alerte_hebdo(semaine, ctx)


@st.cache_resource(show_spinner=False, max_entries=4)
def _alerte_hebdo(semaine: str, _ctx) -> str | None:
    try:
        if _param(_ctx, "Pièces : alerte e-mail du lundi", "Oui").lower() not in ("oui", "yes", "1", "true"):
            return None
        try:
            smtp = st.secrets["smtp"]
        except Exception:  # noqa: BLE001
            return None
        if not smtp or not len(_ctx.load("PIECES_PARC")):
            return None
        h = _ctx.load("PIECES_HISTO")
        if len(h) and ((h["Action"].map(as_text) == "Alerte e-mail")
                       & (h["Notes"].map(as_text) == semaine)).any():
            return "déjà envoyée"
        horizon = int(to_num(_param(_ctx, "Pièces : horizon d'alerte (jours)", "60")) or 60)
        if not len(alertes(_ctx, horizon)):
            return "rien à signaler"
        ok, msg = envoyer_alerte(_ctx, horizon, smtp)
        if ok:
            _ctx.get_store().append("PIECES_HISTO", [{
                "ID_Histo": nouvel_id(10), "Date": maintenant(), "Action": "Alerte e-mail", "Par": "Automatique",
                "Notes": semaine, "Code_Parc": "", "Type pièce": ""}])
        return msg
    except Exception as e:  # noqa: BLE001 — l'alerte ne doit jamais gêner l'ouverture de l'app
        return f"erreur : {e}"
