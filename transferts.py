"""Transferts entre magasins : fiche de transfert PDF, historique horodaté, import d'une fiche papier lue par l'IA.

Un transfert = des mouvements de STOCK_MOUVEMENTS qui partagent un ID_Transfert :
- « Sortie transfert » au magasin de départ (Statut « En transit » puis « Reçu ») ;
- « Entrée transfert » au magasin d'arrivée, à la confirmation de réception.
La fiche papier importée crée les mêmes mouvements (Source « Fiche de transfert ») ; si elle porte déjà la réception
(signée par le magasin d'arrivée), l'entrée est créée aussitôt.
"""
from __future__ import annotations

from datetime import date, datetime

import pandas as pd
import streamlit as st

import ia
import magasin as MG
from logic import as_text, fmt_dh, fmt_montant, maintenant, nouvel_id, to_date, to_num

TYPE_DOC = "Fiche de transfert"
SOURCE = "Fiche de transfert (IA)"


# =========================================================================== données
def numero(idt: str, src: str, quand) -> str:
    an = pd.Timestamp(quand).year if pd.notna(pd.Timestamp(quand)) else date.today().year
    return f"TR-{as_text(src)}-{an}-{as_text(idt)[:6].upper()}"


def _quand(d, ts) -> str:
    """Date du mouvement, et heure d'enregistrement : « 05/12/2026 (saisi le 07/12/2026 à 09h59) » quand la pièce
    est enregistrée après coup (fiche papier), sinon « 07/12/2026 à 09h59 »."""
    if pd.notna(d) and pd.notna(ts) and pd.Timestamp(d).date() != pd.Timestamp(ts).date():
        return f"{pd.Timestamp(d):%d/%m/%Y} (saisi le {fmt_dh(ts)})"
    return fmt_dh(ts if pd.notna(ts) else d)


def liste(ctx) -> pd.DataFrame:
    """Un transfert par ligne : départ, arrivée, envoi et réception horodatés, statut, articles, valeur."""
    m = MG.mouvements(ctx)
    cols = ["ID_Transfert", "N° transfert", "Départ", "Arrivée", "Envoyé le", "Envoyé par", "Reçu le", "Reçu par",
            "Statut", "Articles", "Valeur (F)", "Fiche papier", "Origine", "_ts"]
    if not len(m):
        return pd.DataFrame(columns=cols)
    m = m.loc[m["ID_Transfert"].map(as_text) != ""]
    so = m.loc[m["Type"].map(as_text) == "Sortie transfert"]
    en = m.loc[m["Type"].map(as_text) == "Entrée transfert"]
    if not len(so):
        return pd.DataFrame(columns=cols)
    rec = {i: g for i, g in en.groupby(en["ID_Transfert"].map(as_text))}
    out = []
    for idt, g in so.groupby(so["ID_Transfert"].map(as_text)):
        g = g.sort_values("ts")
        r = rec.get(idt)
        transit = g["Statut"].map(as_text).eq("En transit").any()
        out.append({"ID_Transfert": idt, "N° transfert": numero(idt, g["Magasin"].iloc[0], g["ts"].iloc[0]),
                    "Départ": as_text(g["Magasin"].iloc[0]), "Arrivée": as_text(g["Magasin lié"].iloc[0]),
                    "Envoyé le": _quand(g["d"].iloc[0], g["ts"].iloc[0]), "Envoyé par": as_text(g["Saisi par"].iloc[0]),
                    "Reçu le": _quand(r.sort_values("ts")["d"].iloc[-1], r["ts"].max()) if r is not None else "",
                    "Reçu par": as_text(r.sort_values("ts")["Saisi par"].iloc[-1]) if r is not None else "",
                    "Statut": "🚚 En transit" if transit else ("✅ Reçu" if r is not None else "✅ Clos"),
                    "Articles": len(g),
                    "Valeur (F)": float((g["Quantité"].map(to_num) * g["Valeur unitaire"].map(to_num)).sum()),
                    "Fiche papier": as_text(g["N° bon"].iloc[0]),
                    "Origine": "📄 Fiche importée" if as_text(g["Source"].iloc[0]).startswith(TYPE_DOC) else "✍️ Saisie",
                    "_ts": g["ts"].iloc[0]})
    return pd.DataFrame(out, columns=cols).sort_values("_ts", ascending=False)


def pdf(ctx, idt: str) -> bytes:
    from achats import params
    from pdf import build_transfert_pdf
    noms = ctx.refs()["chantiers"]
    m = MG.mouvements(ctx)
    m = m.loc[m["ID_Transfert"].map(as_text) == as_text(idt)]
    so = m.loc[m["Type"].map(as_text) == "Sortie transfert"].sort_values("ts")
    en = m.loc[m["Type"].map(as_text) == "Entrée transfert"]
    recu = en.groupby("cle")["Quantité"].apply(lambda x: float(x.map(to_num).sum())).to_dict() if len(en) else {}
    src, dst = as_text(so["Magasin"].iloc[0]), as_text(so["Magasin lié"].iloc[0])
    info = {"numero": numero(idt, src, so["ts"].iloc[0]),
            "depart": f"{noms.get(src, src)} ({src})", "arrivee": f"{noms.get(dst, dst)} ({dst})",
            "envoye_le": _quand(so["d"].iloc[0], so["ts"].iloc[0]), "envoye_par": as_text(so["Saisi par"].iloc[0]),
            "recu_le": _quand(en.sort_values("ts")["d"].iloc[-1], en["ts"].max()) if len(en) else "",
            "recu_par": as_text(en.sort_values("ts")["Saisi par"].iloc[-1]) if len(en) else "",
            "statut": "En transit" if so["Statut"].map(as_text).eq("En transit").any() else "Reçu",
            "motif": as_text(so["Motif"].iloc[0]), "fiche": as_text(so["N° bon"].iloc[0]),
            "vehicule": as_text(so["Code_Parc"].iloc[0]), "chauffeur": as_text(so["Bénéficiaire"].iloc[0]),
            "edite_le": fmt_dh(datetime.now())}
    lignes = [{"designation": r["Désignation"], "reference": r["Référence"], "unite": r["Unité"],
               "envoye": to_num(r["Quantité"]), "recu": recu.get(r["cle"]) if len(en) else None,
               "pu": to_num(r["Valeur unitaire"])} for _, r in so.iterrows()]
    return build_transfert_pdf(info, lignes, params(ctx))


def bouton_pdf(ctx, idt: str, key: str, libelle: str = "📄 Fiche de transfert (PDF)", primaire: bool = False):
    t = liste(ctx)
    n = t.loc[t["ID_Transfert"] == idt, "N° transfert"]
    st.download_button(libelle, data=lambda: pdf(ctx, idt), file_name=f"{n.iloc[0] if len(n) else idt}.pdf",
                       mime="application/pdf", key=key, type="primary" if primaire else "secondary")


# =========================================================================== historique
def vue_historique(ctx, mag: str | None = None):
    noms = ctx.refs()["chantiers"]
    t = liste(ctx)
    if mag:
        t = t.loc[(t["Départ"] == mag) | (t["Arrivée"] == mag)]
    if not len(t):
        st.info("Aucun transfert pour l'instant.")
        return
    v = t.copy()
    if mag:
        v.insert(1, "Sens", ["📤 Envoyé" if d == mag else "📥 Reçu" for d in v["Départ"]])
    for c in ("Départ", "Arrivée"):
        v[c] = v[c].map(lambda x: noms.get(x, x))
    st.dataframe(v.drop(columns=["ID_Transfert", "_ts"]), hide_index=True, width="stretch",
                 column_config={"Valeur (F)": st.column_config.NumberColumn(format="localized"),
                                "Envoyé le": st.column_config.TextColumn("Envoyé le (date et heure)"),
                                "Reçu le": st.column_config.TextColumn("Reçu le (date et heure)")})
    lab = {i: f"{n} · {noms.get(d, d)} → {noms.get(a, a)} · {s}" for i, n, d, a, s in
           zip(t["ID_Transfert"], t["N° transfert"], t["Départ"], t["Arrivée"], t["Statut"])}
    sel = st.selectbox("Fiche de transfert à imprimer", list(lab), format_func=lab.get, index=None,
                       key=f"tr-hist-sel-{mag}", placeholder="Choisir un transfert…")
    if sel:
        bouton_pdf(ctx, sel, f"tr-hist-pdf-{mag}-{sel}", primaire=True)


# =========================================================================== import d'une fiche papier
def _code_magasin(texte: str, noms: dict) -> str | None:
    """Code du magasin à partir du texte lu : code exact, nom exact, mot du nom (« Gagnoa » → « IPS CGRAE GAGNOA »),
    puis ressemblance."""
    import difflib
    t = ia._plat(texte)
    if not t:
        return None
    mots = {w for w in t.replace("-", " ").split() if len(w) >= 4 or w.isupper()}
    for c, n in noms.items():
        if t in (ia._plat(c), ia._plat(n)) or ia._plat(c) in t.split():
            return c
    score = {c: len(mots & set(ia._plat(n).replace("-", " ").split())) for c, n in noms.items()}
    best = max(score, key=score.get, default=None)
    if best and score[best]:  # un mot en commun : décisif s'il désigne un seul magasin, sinon on laisse choisir
        return best if list(score.values()).count(score[best]) == 1 else None
    best = max(noms, key=lambda c: difflib.SequenceMatcher(None, t, ia._plat(noms[c])).ratio(), default=None)
    return best if best and difflib.SequenceMatcher(None, t, ia._plat(noms[best])).ratio() >= 0.6 else None


def preparer(ctx, mag: str, d: dict, nom: str, octets: bytes, emp: str) -> dict:
    """Fiche lue par l'IA → magasins reconnus et lignes rapprochées du catalogue / du stock du magasin de départ."""
    import fiches_stock as FS
    noms = ctx.refs()["chantiers"]
    src = _code_magasin(as_text(d.get("magasin_depart")), noms)
    dst = _code_magasin(as_text(d.get("magasin_arrivee")), noms)
    if src != mag and dst != mag:  # la fiche concerne forcément le magasin où l'on est
        if src is None:
            src = mag
        elif dst is None:
            dst = mag
    lignes = []
    for l in d.get("lignes") or []:
        a = FS._article(ctx, l.get("designation"), l.get("reference"), l.get("unite"), src or mag)
        rec = l.get("quantite_recue")
        lignes.append({"✓": True, "Désignation": a["Désignation"], "Référence": a["Référence"],
                       "Unité": a["Unité"] or as_text(l.get("unite")),
                       "Envoyé": float(to_num(l.get("quantite"))),
                       "Reçu": float(to_num(rec)) if rec is not None else float(to_num(l.get("quantite"))),
                       "Catalogue": a["Code Article"] or "—",
                       "Remarque": ("⚠️ à vérifier · " if l.get("doute") else "") + as_text(l.get("observation"))})
    return {"d": d, "nom": nom, "octets": octets, "emp": emp, "src": src, "dst": dst, "lignes": lignes}


def vue_import(ctx, mag: str):
    import documents
    import fiches_stock as FS
    noms = ctx.refs()["chantiers"]
    cle = f"trf-{mag}"
    S = st.session_state.setdefault(cle, {"v": 0})
    st.caption("Photographiez (ou importez en PDF / Excel) une **fiche de transfert papier**. L'IA lit les articles et "
               "les magasins ; vérifiez puis enregistrez : le stock du magasin de départ baisse, et celui d'arrivée "
               "augmente dès que la réception est confirmée (ou tout de suite si la fiche est déjà signée à "
               "l'arrivée).")
    if not ia.disponible():
        st.info("Lecture automatique indisponible (assistant IA non configuré). Utilisez « 📤 Envoyer ».")
        return
    f = st.file_uploader("Fiche de transfert", type=["jpg", "jpeg", "png", "webp", "pdf", "xlsx", "xls", "csv"],
                         key=f"{cle}-up-{S['v']}", label_visibility="collapsed")
    if f is not None and st.button("🤖 Lire la fiche de transfert", type="primary", key=f"{cle}-lire"):
        octets = f.getvalue()
        emp = documents.empreinte(octets)
        docs = ctx.load("DOCUMENTS")
        deja = docs.loc[(docs["Type"].map(as_text) == TYPE_DOC) & (docs["Empreinte"].map(as_text) == emp)] \
            if len(docs) else docs
        if len(deja):
            st.warning(f"Cette fiche a déjà été importée le {fmt_dh(deja['Créé le'].iloc[0])} par "
                       f"{as_text(deja['Saisi par'].iloc[0])}.")
            return
        with st.spinner("Lecture de la fiche… (10 à 30 s)"):
            try:
                d = ia.lire_fiche_transfert(f.name, octets, [f"{c} : {n}" for c, n in noms.items()])
            except ia.IAErreur as e:
                st.error(str(e))
                return
            except Exception as e:  # noqa: BLE001
                st.error(f"Lecture impossible ({e}).")
                return
        S.update(preparer(ctx, mag, d, f.name, octets, emp))
        S["v"] += 1
        st.rerun()
    d = S.get("d")
    if not d:
        return
    if as_text(d.get("remarques")):
        st.info(f"Remarques de lecture : {as_text(d['remarques'])}")
    codes = list(noms)
    c1, c2, c3 = st.columns(3)
    src = c1.selectbox("Magasin de départ", codes, index=codes.index(S["src"]) if S.get("src") in codes else None,
                       format_func=lambda c: noms.get(c, c), key=f"{cle}-src-{S['v']}",
                       help=f"Lu sur la fiche : « {as_text(d.get('magasin_depart'))} »")
    dst = c2.selectbox("Magasin d'arrivée", codes, index=codes.index(S["dst"]) if S.get("dst") in codes else None,
                       format_func=lambda c: noms.get(c, c), key=f"{cle}-dst-{S['v']}",
                       help=f"Lu sur la fiche : « {as_text(d.get('magasin_arrivee'))} »")
    quand = c3.date_input("Date d'envoi", value=to_date(d.get("date")) or date.today(), format="DD/MM/YYYY",
                          key=f"{cle}-date-{S['v']}")
    c4, c5, c6 = st.columns(3)
    num = c4.text_input("N° de la fiche papier", value=as_text(d.get("numero_fiche")), key=f"{cle}-num-{S['v']}")
    veh = c5.text_input("Véhicule", value=as_text(d.get("vehicule")), key=f"{cle}-veh-{S['v']}")
    chf = c6.text_input("Chauffeur", value=as_text(d.get("chauffeur")), key=f"{cle}-chf-{S['v']}")
    recu = st.toggle("Réception déjà faite : la fiche est signée par le magasin d'arrivée",
                     value=bool(d.get("recu")), key=f"{cle}-recu-{S['v']}",
                     help="Sinon, le transfert part « en transit » et le magasin d'arrivée confirme la réception.")
    t = pd.DataFrame(S["lignes"])
    ed = st.data_editor(t, hide_index=True, width="stretch", key=f"{cle}-ed-{S['v']}",
                        column_order=["✓", "Désignation", "Référence", "Unité", "Envoyé"]
                        + (["Reçu"] if recu else []) + ["Catalogue", "Remarque"],
                        disabled=["Catalogue", "Remarque"],
                        column_config={"✓": st.column_config.CheckboxColumn(width="small"),
                                       "Envoyé": st.column_config.NumberColumn(min_value=0.0, format="%g"),
                                       "Reçu": st.column_config.NumberColumn(min_value=0.0, format="%g")})
    ok = ed.loc[ed["✓"].astype(bool) & (ed["Envoyé"].map(to_num) > 0)]
    erreurs = []
    if not src or not dst:
        erreurs.append("Choisissez le magasin de départ et le magasin d'arrivée.")
    elif src == dst:
        erreurs.append("Le magasin de départ et le magasin d'arrivée doivent être différents.")
    elif mag not in (src, dst) and ctx.user.get("Rôle") != "Admin":
        erreurs.append("Cette fiche ne concerne pas votre magasin.")
    for e in erreurs:
        st.error(e)
    # stock du magasin de départ
    manque = []
    if src and len(ok):
        dispo = MG.stock(ctx, src)
        dispo = dict(zip(dispo["cle"], dispo["Stock"])) if len(dispo) else {}
        for _, r in ok.iterrows():
            code = "" if as_text(r["Catalogue"]) == "—" else as_text(r["Catalogue"])
            k = MG._cle(code, r["Désignation"], r["Référence"])
            if to_num(r["Envoyé"]) > dispo.get(k, 0.0) + 1e-9:
                manque.append(f"{as_text(r['Désignation'])} {as_text(r['Référence'])} "
                              f"(envoyé {to_num(r['Envoyé']):g}, en stock {dispo.get(k, 0.0):g})".strip())
    force = True
    if manque:
        st.warning(f"Stock insuffisant au magasin de départ ({noms.get(src, src)}) pour : " + " ; ".join(manque[:8])
                   + ". La fiche est peut-être antérieure à des mouvements déjà saisis, ou le stock n'est pas à jour.")
        force = st.checkbox("Enregistrer quand même (le stock de départ deviendra négatif)", key=f"{cle}-force-{S['v']}")
    a, b = st.columns([1, 1])
    if a.button(f"✅ Enregistrer le transfert ({len(ok)} article(s))", type="primary",
                disabled=bool(erreurs) or ok.empty or not force, key=f"{cle}-go"):
        idt = _enregistrer(ctx, S, ok, src, dst, quand, num.strip(), veh.strip(), chf.strip(), recu)
        st.session_state.pop(cle, None)
        st.session_state["mag_tr_dernier"] = idt
        st.session_state["mag_msg"] = (f"Fiche de transfert enregistrée : {noms.get(src, src)} → {noms.get(dst, dst)}"
                                       + (" (réception comprise)." if recu else " — en attente de réception."))
        st.rerun()
    if b.button("Annuler", key=f"{cle}-raz"):
        st.session_state.pop(cle, None)
        st.rerun()


def _enregistrer(ctx, S: dict, ok: pd.DataFrame, src: str, dst: str, quand: date, num: str, veh: str, chf: str,
                 recu: bool) -> str:
    import documents
    store = ctx.get_store()
    fd = documents.fiche(ctx, {"Type": TYPE_DOC, "N° document": num, "Date document": quand.isoformat(),
                               "Chantier": src, "Nom fichier": S["nom"], "Empreinte": S["emp"], "Lu par IA": "Oui",
                               "Écarts": f"{src} → {dst}" + (f" · {as_text(S['d'].get('remarques'))[:250]}"
                                                            if as_text(S["d"].get("remarques")) else "")})
    if documents.configure() and not S["nom"].lower().endswith(".csv"):
        try:
            nom, octets, mime = documents.preparer(S["nom"], S["octets"])
            nom = f"Fiche transfert {src}-{dst} {num} - {nom}".strip()
            fd["ID Drive"], fd["Lien"] = documents.envoyer(nom, octets, mime, f"{date.today():%Y}/{date.today():%m}",
                                                           f"Fiche de transfert {src} vers {dst}")
            fd["Nom fichier"] = nom
        except documents.DocErreur as e:
            st.warning(f"{e} Fiche non archivée dans Drive.")
    idt = nouvel_id(8)
    rows = []
    for _, r in ok.iterrows():
        code = "" if as_text(r["Catalogue"]) == "—" else as_text(r["Catalogue"])
        art = {"Code Article": code, "Désignation": r["Désignation"], "Référence": r["Référence"], "Unité": r["Unité"]}
        pu = MG._valeur_unitaire(ctx, code, r["Désignation"], r["Référence"], r["Unité"])
        commun = {"date": quand, "ID_Transfert": idt, "N° bon": num, "Source": SOURCE, "ID_Document": fd["ID_Document"],
                  "Code_Parc": veh, "Bénéficiaire": chf, "Valeur unitaire": pu}
        rows.append(MG._mvt(ctx, src, "Sortie transfert", art, to_num(r["Envoyé"]),
                            Statut="Reçu" if recu else "En transit",
                            **{**commun, "Magasin lié": dst, "Motif": f"Transfert (fiche {num})" if num else "Transfert"}))
        if recu and to_num(r.get("Reçu")) > 0:
            rows.append(MG._mvt(ctx, dst, "Entrée transfert", art, to_num(r["Reçu"]),
                                **{**commun, "Magasin lié": src, "Motif": "Transfert reçu (fiche signée)"}))
    store.append("DOCUMENTS", [fd])
    store.append("STOCK_MOUVEMENTS", rows)
    ctx.refresh(False)
    return idt
