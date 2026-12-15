"""Travaux › saisie du jour pas à pas, journal de chantier (saisi ou importé et lu par l'IA) et rapport de chantier.

Saisie pas à pas : on cherche la tâche (n° de prix ou mots de la désignation), on voit où elle en est (marché,
réalisé, reste, avancement), on dit ce qui a été fait — quantité du jour ou avancement atteint — et la tâche
rejoint le « rapport du jour », modifiable jusqu'à l'enregistrement. Le journal du jour (météo, effectif,
matériel, incidents) et les photos sont enregistrés avec.

Import : photo, PDF, Word ou Excel du journal de chantier → l'IA lit la date, les conditions du jour et les
travaux réalisés, rattache chaque travail à une tâche du DQE avec sa quantité, et remplit le rapport du jour :
le conducteur ajuste puis enregistre.
"""
from __future__ import annotations

import io
import json
from datetime import date, datetime, timedelta

import pandas as pd
import streamlit as st

import graphs
from logic import as_text, fmt_date, fmt_dh, fmt_montant, maintenant, nouvel_id, to_date, to_num
from schema import ROLES_TRAVAUX_VALID

METEO = ["☀️ Beau temps", "⛅ Nuageux", "🌦️ Averses", "🌧️ Pluie", "⛈️ Intempéries (arrêt)"]
CHAMPS_JOURNAL = ["Météo", "Effectif", "Encadrement", "Matériel", "Travaux", "Incidents", "Observations"]


def _T():
    import travaux
    return travaux


def _etat(ch: str) -> dict:
    k = f"jr-{ch}"
    if k not in st.session_state:
        st.session_state[k] = {"v": 0, "lignes": [], "journal": {}, "jour": date.today().isoformat(),
                               "non_rattaches": [], "source": "Saisie", "fichier": ""}
    return st.session_state[k]


def journaux(ctx, ch: str | None = None) -> pd.DataFrame:
    j = ctx.load("JOURNAL_CHANTIER")
    if ch and len(j):
        j = j.loc[j["Chantier"].map(as_text) == ch]
    j = j.copy()
    j["d"] = j["Date"].map(to_date) if len(j) else []
    return j


# =========================================================================== écran principal
def vue_journee(ctx, ch: str):
    modes = {"pas": "🧭 Pas à pas", "oral": "🎙️ Rapport oral (IA)", "import": "📥 Importer un journal de chantier",
             "tableau": "📋 Tableau complet"}
    cle = f"jr-mode-{ch}"
    if f"jr-mode-suivant-{ch}" in st.session_state:
        st.session_state[cle] = st.session_state.pop(f"jr-mode-suivant-{ch}")
    m = st.segmented_control("Mode", list(modes), format_func=modes.get, key=cle, label_visibility="collapsed",
                             default=None if cle in st.session_state else "pas") or "pas"
    if m == "tableau":
        st.caption("Mode avancé : toutes les tâches du DQE dans un tableau, une quantité par ligne.")
        _T().vue_saisie(ctx, ch)
        return
    if m == "import":
        _vue_import(ctx, ch)
        return
    if m == "oral":
        vue_oral(ctx, ch)
        return
    _vue_pas_a_pas(ctx, ch)


def _avancement(ctx, ch):
    T = _T()
    d = T.dqe(ctx, ch)
    a = T.attachements(ctx, ch)
    av = T.avancement(ctx, ch, provisoire=True, d=d, a=a)
    return d, a, av.loc[av["Montant HT"] > 0].copy()


def _libelle_tache(r) -> str:
    reste = max(0.0, r["Quantité"] - r["Réalisé"])
    return (f"{as_text(r['N° prix'])} · {as_text(r['Désignation'])[:80]} — {r['Avancement'] * 100:.0f} %"
            + (f" · reste {fmt_montant(reste, 2)} {as_text(r['Unité'])}" if r["Type"] == "Quantité" else ""))


def _vue_pas_a_pas(ctx, ch: str):
    S = _etat(ch)
    v = S["v"]
    d, a, av = _avancement(ctx, ch)
    info = av.set_index(av["ID_Ligne"].map(as_text))
    c1, c2 = st.columns([1, 3], vertical_alignment="bottom")
    jour = c1.date_input("Date des travaux", value=to_date(S["jour"]) or date.today(), max_value=date.today(),
                         format="DD/MM/YYYY", key=f"jr-jour-{ch}-{v}")
    S["jour"] = jour.isoformat()
    deja = a.loc[a["d"].map(lambda z: z == jour)]
    if len(deja):
        c2.caption(f"Déjà enregistré le {jour:%d/%m/%Y} : {len(deja)} tâche(s) — "
                   + ", ".join(f"{as_text(n)} ({fmt_montant(q, 2)} {as_text(u)})"
                               for n, q, u in deja[["N° prix", "q", "Unité"]].itertuples(index=False)))
    if S.get("source") in ("IA", "Excel", "Oral"):
        st.info({"Excel": "📗 Journal Excel", "Oral": "🎙️ Rapport oral"}.get(S["source"], "🤖 Journal lu par l'IA")
                + f" « {S.get('fichier')} » chargé. Vérifiez le journal, les tâches et les engins, puis enregistrez.")
        for t in S.get("non_rattaches") or []:
            st.caption(f"⚠️ Non rattaché au DQE : « {t} » — ajoutez la tâche à la main si besoin.")

    # ---------------------------------------------------------------- 1. journal du jour
    J = S["journal"]
    with st.container(border=True, key=f"carte-journal-{ch}"):
        st.markdown("**📓 Journal du jour**")
        x1, x2, x3 = st.columns([2.2, 1, 1.4])
        met = x1.pills("Météo", METEO, key=f"jr-met-{ch}-{v}", default=J.get("Météo") if J.get("Météo") in METEO
                       else None)
        eff = x2.number_input("Effectif (personnes)", min_value=0, step=1, value=int(to_num(J.get("Effectif")) or 0),
                              key=f"jr-eff-{ch}-{v}")
        enc = x3.text_input("Encadrement", value=as_text(J.get("Encadrement")), key=f"jr-enc-{ch}-{v}",
                            placeholder="chef de chantier, topographe…")
        mat = st.text_input("Matériel sur site", value=as_text(J.get("Matériel")), key=f"jr-mat-{ch}-{v}",
                            placeholder="ex. PEL001, CPT002, 3 bennes, citerne à eau")
        y1, y2 = st.columns(2)
        inc = y1.text_area("Incidents / sécurité", value=as_text(J.get("Incidents")), key=f"jr-inc-{ch}-{v}",
                           height=80, placeholder="accident, presqu'accident, panne, vol, intempérie…")
        pb = y2.text_area("Problèmes rencontrés → mesures", value=as_text(J.get("Problèmes")), key=f"jr-pb-{ch}-{v}",
                          height=80, placeholder="retard de livraison → relance fournisseur…")
        z1, z2 = st.columns(2)
        prog = z1.text_area("Programme du lendemain (J+1)", value=as_text(J.get("Programme J+1")),
                            key=f"jr-prog-{ch}-{v}", height=80, placeholder="tâches prévues, équipes, engins…")
        obs = z2.text_area("Observations", value=as_text(J.get("Observations")), key=f"jr-obs-{ch}-{v}", height=80,
                           placeholder="visite du maître d'ouvrage, consignes, besoins…")
        S["journal"] = {"Météo": met or "", "Effectif": eff, "Encadrement": enc, "Matériel": mat, "Incidents": inc,
                        "Observations": obs, "Travaux": as_text(J.get("Travaux")), "Problèmes": pb,
                        "Programme J+1": prog}
    if S.get("extra"):
        _details_importes(ctx, ch, S)

    # ---------------------------------------------------------------- 2. ajouter une tâche
    with st.container(border=True, key=f"carte-tache-{ch}"):
        st.markdown("**➕ Ajouter une tâche réalisée**")
        secs = ["Toutes les sections"] + list(dict.fromkeys(av["Section"]))
        s1, s2 = st.columns([1.3, 3])
        sec = s1.selectbox("Section", secs, key=f"jr-sec-{ch}", label_visibility="collapsed",
                           format_func=lambda s: s.replace("SECTION", "").strip()[:40] or s)
        x = av if sec == secs[0] else av.loc[av["Section"] == sec]
        x = x.assign(_o=x["État"].map({"En cours": 0, "Non commencée": 1}).fillna(2)).sort_values(["_o", "Ordre"])
        lab = {as_text(r["ID_Ligne"]): _libelle_tache(r) for r in x.to_dict("records")}
        tid = s2.selectbox("Tâche", list(lab), format_func=lab.get, index=None, key=f"jr-t-{ch}-{v}",
                           label_visibility="collapsed",
                           placeholder="Cherchez la tâche : n° de prix ou mots de la désignation (ex. « bordure », "
                                       "« béton », « 3.2 »)…")
        if tid:
            _carte_tache(ch, S, info.loc[tid])

    # ---------------------------------------------------------------- 3. rapport du jour
    _rapport_du_jour(ctx, ch, S, info, jour)


def _carte_tache(ch: str, S: dict, r):
    v = S["v"]
    tp, u = r["Type"], as_text(r["Unité"])
    q_m, real, avc = float(r["Quantité"]), float(r["Réalisé"]), float(r["Avancement"])
    dans_panier = sum(to_num(l["q"]) for l in S["lignes"] if l["id"] == as_text(r["ID_Ligne"]))
    reste = max(0.0, q_m - real - dans_panier)
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Marché", f"{fmt_montant(q_m, 2)} {u}")
    k2.metric("Déjà réalisé", f"{fmt_montant(real, 2)} {u}")
    k3.metric("Reste", f"{fmt_montant(reste, 2)} {u}")
    k4.metric("Avancement", f"{avc * 100:.0f} %")
    st.progress(min(1.0, avc), text=f"{as_text(r['N° prix'])} · {as_text(r['Désignation'])[:90]}")
    if dans_panier:
        st.caption(f"Déjà dans le rapport du jour : {fmt_montant(dans_panier, 2)} {u}.")
    if tp == "Quantité":
        mode = st.segmented_control("Comment saisir ?", ["Quantité faite aujourd'hui", "Avancement atteint (%)"],
                                    key=f"jr-mode-q-{ch}-{v}", default="Quantité faite aujourd'hui")
        if mode == "Avancement atteint (%)":
            base = (real + dans_panier) / q_m * 100 if q_m else 0
            pct = st.slider("Avancement de la tâche atteint ce soir", 0, 100, int(min(100, round(base))),
                            key=f"jr-pct-{ch}-{v}", format="%d %%")
            q = max(0.0, pct / 100 * q_m - real - dans_panier)
            st.caption(f"Soit **{fmt_montant(q, 2)} {u}** réalisés aujourd'hui.")
        else:
            c1, c2 = st.columns([2, 1], vertical_alignment="bottom")
            q = c1.number_input(f"Quantité réalisée aujourd'hui ({u})", min_value=0.0, step=1.0, format="%.2f",
                                key=f"jr-q-{ch}-{v}")
            if c2.checkbox("✅ Tâche terminée", key=f"jr-fin-{ch}-{v}", help="Prend tout le reste de la tâche"):
                q = reste
    elif tp == "Forfait":
        p = st.slider("Part du forfait réalisée aujourd'hui", 0, 100, 0, key=f"jr-pf-{ch}-{v}", format="%d %%")
        q = p / 100 * (q_m or 1)
    else:
        mt = st.number_input("Montant de la provision consommé aujourd'hui (F)", min_value=0.0, step=10000.0,
                             key=f"jr-pv-{ch}-{v}")
        q = mt / float(r["PU HT"]) if float(r["PU HT"] or 0) else 0.0
    p1, p2, p3 = st.columns(3)
    pk0 = p1.text_input("PK début", key=f"jr-pk0-{ch}-{v}", placeholder="0+350")
    pk1 = p2.text_input("PK fin", key=f"jr-pk1-{ch}-{v}", placeholder="0+420")
    cote = p3.selectbox("Côté", _T().COTES, key=f"jr-cote-{ch}-{v}")
    obs = st.text_input("Observation (facultatif)", key=f"jr-o-{ch}-{v}")
    apres = min(1.0, (real + dans_panier + q) / q_m) if q_m else 0
    if q > 0:
        st.caption(f"Avancement de la tâche : {avc * 100:.0f} % → **{apres * 100:.0f} %**"
                   + (" · ⚠️ dépasse la quantité du marché (avenant à prévoir)" if real + dans_panier + q > q_m + 1e-9
                      and tp == "Quantité" else ""))
    if st.button("➕ Ajouter au rapport du jour", type="primary", disabled=q <= 0, key=f"jr-add-{ch}-{v}"):
        S["lignes"].append({"id": as_text(r["ID_Ligne"]), "q": round(q, 4), "p0": pk0, "p1": pk1, "cote": cote,
                            "obs": obs, "source": "Saisie"})
        S["v"] += 1  # réinitialise le formulaire de tâche
        st.rerun()


def _rapport_du_jour(ctx, ch: str, S: dict, info: pd.DataFrame, jour: date):
    T = _T()
    v = S["v"]
    lignes = [l for l in S["lignes"] if l["id"] in info.index]
    st.markdown(f"#### 📋 Rapport du {jour:%d/%m/%Y} — {len(lignes)} tâche(s)")
    if lignes:
        t = pd.DataFrame([{
            "✓": True, "N°": as_text(info.at[l["id"], "N° prix"]), "Désignation": as_text(info.at[l["id"], "Désignation"]),
            "Quantité": float(l["q"]), "Unité": as_text(info.at[l["id"], "Unité"]),
            "Avancement avant": float(info.at[l["id"], "Avancement"]),
            "PK début": as_text(l.get("p0")), "PK fin": as_text(l.get("p1")), "Côté": as_text(l.get("cote")),
            "Observation": as_text(l.get("obs")), "Origine": {"IA": "🤖 journal (IA)", "Excel": "📗 journal Excel", "Oral": "🎙️ rapport oral"}.get(
                l.get("source"), "✍️ saisie"),
            "_id": l["id"]} for l in lignes])
        ed = st.data_editor(t, hide_index=True, width="stretch", key=f"jr-panier-{ch}-{v}",
                            disabled=["N°", "Désignation", "Unité", "Avancement avant", "Origine"],
                            column_config={"_id": None, "✓": st.column_config.CheckboxColumn(width="small",
                                                                                           help="Décocher pour retirer"),
                                           "Désignation": st.column_config.TextColumn(width="large"),
                                           "Quantité": st.column_config.NumberColumn("✏️ Quantité", min_value=0.0,
                                                                                     format="%.2f"),
                                           "Avancement avant": st.column_config.ProgressColumn(
                                               format="percent", min_value=0, max_value=1),
                                           "Côté": st.column_config.SelectboxColumn(options=T.COTES)})
        garder = ed.loc[ed["✓"].astype(bool) & (ed["Quantité"].map(to_num) > 0)]
        mt = sum(to_num(q) * float(info.at[i, "PU HT"]) for q, i in zip(garder["Quantité"], garder["_id"]))
        st.caption(f"{len(garder)} tâche(s) retenue(s) · valeur des travaux du jour ≈ **{fmt_montant(mt)} F HT**")
    else:
        garder = pd.DataFrame()
        st.caption("Ajoutez les tâches réalisées ci-dessus, ou importez le journal de chantier (mode 📥).")
    photos = st.file_uploader("Photos de la journée (facultatif)", type=["jpg", "jpeg", "png"],
                              accept_multiple_files=True, key=f"jr-ph-{ch}-{v}")
    J = S["journal"]
    a, b = st.columns([1.6, 1])
    rien = not len(garder) and not any(as_text(J.get(c)) and as_text(J.get(c)) != "0" for c in CHAMPS_JOURNAL)
    if a.button(f"💾 Enregistrer la journée ({len(garder)} tâche(s) + journal)", type="primary", disabled=rien,
                key=f"jr-save-{ch}-{v}", width="stretch"):
        n = _enregistrer(ctx, ch, S, garder, info, jour, photos)
        st.session_state.pop(f"jr-{ch}", None)
        st.session_state["trv-msg"] = (f"Journée du {jour:%d/%m/%Y} enregistrée : {n} tâche(s)"
                                       + (" validée(s)." if ctx.user.get("Rôle") in ROLES_TRAVAUX_VALID
                                          else ", en attente de validation.") + " Journal de chantier mis à jour.")
        st.rerun()
    if (lignes or S.get("source") in ("IA", "Excel", "Oral")) and b.button("🗑️ Vider le rapport", key=f"jr-raz-{ch}-{v}", width="stretch"):
        st.session_state.pop(f"jr-{ch}", None)
        st.rerun()


def _champs_extra(X: dict) -> dict:
    """Colonnes supplémentaires de JOURNAL_CHANTIER à partir d'un journal importé."""
    if not X:
        return {}
    pers = X.get("personnel") or []
    pres = [p for p in pers if as_text(p.get("presence")).upper() == "P"]
    g = X.get("gasoil") or {}
    eng = X.get("engins") or []
    conso = to_num(g.get("consomme")) or sum(to_num(e.get("carburant_l")) for e in eng)
    vol = to_num(g.get("volume_m3")) or sum(to_num(e.get("voyages")) * to_num(e.get("benne_m3")) for e in eng)
    ec = (to_num(g.get("stock_mesure")) - to_num(g.get("stock_theorique"))) \
        if g.get("stock_mesure") is not None and g.get("stock_theorique") is not None else ""
    return {"Rédacteur": as_text(X.get("redacteur")), "Heure début": as_text(X.get("debut")),
            "Heure fin": as_text(X.get("fin")), "Heures perdues": X.get("heures_perdues") or "",
            "Personnel": "; ".join(f"{as_text(p.get('nom'))} ({as_text(p.get('presence'))}"
                                   + (f", {to_num(p.get('heures')):g} h" if p.get("heures") else "") + ")"
                                   for p in pers)[:3000],
            "Sous-traitants": "; ".join(f"{as_text(x.get('entreprise'))} : {to_num(x.get('effectif')):g} pers."
                                        + (f" — {as_text(x.get('tache'))}" if as_text(x.get("tache")) else "")
                                        for x in X.get("sous_traitants") or []),
            "Heures travaillées": round(sum(to_num(p.get("heures")) for p in pres), 1) or "",
            "Gasoil consommé (L)": round(conso, 1) or "",
            "Stock gasoil (L)": g.get("stock_mesure") if g.get("stock_mesure") is not None
            else (g.get("stock_theorique") if g.get("stock_theorique") is not None else ""),
            "Écart gasoil (L)": round(ec, 1) if ec != "" else "",
            "Volume transporté (m3)": round(vol, 1) or "",
            "Ratio gasoil (L/m3)": round(conso / vol, 2) if vol else "",
            "Matériaux": "; ".join(f"{as_text(m.get('type'))} {as_text(m.get('article'))} {to_num(m.get('quantite')):g} "
                                   f"{as_text(m.get('unite'))} {as_text(m.get('fournisseur'))}".strip()
                                   for m in X.get("materiaux") or [])[:2000],
            "Sécurité": "; ".join(f"{as_text(x.get('type'))} : {as_text(x.get('description'))}"
                                  for x in X.get("securite") or [] if as_text(x.get("description")))[:2000]}


def _envoyer_photos(ch: str, jour: date, photos) -> str:
    if not photos:
        return ""
    import documents
    if not documents.configure():
        return ""
    liens = []
    for f in photos:
        try:
            nom, octets, mime = documents.preparer(f.name, f.getvalue())
            _, lien = documents.envoyer(f"{ch}_{jour:%Y%m%d}_{nom}", octets, mime, "Travaux",
                                        f"Journal {ch} du {jour:%d/%m/%Y}")
            liens.append(lien)
        except Exception:  # noqa: BLE001
            continue
    return " ; ".join(x for x in liens if x)


def _enregistrer(ctx, ch: str, S: dict, garder: pd.DataFrame, info: pd.DataFrame, jour: date, photos) -> int:
    T = _T()
    store = ctx.get_store()
    qui, quand = ctx.user["Nom"], maintenant()
    valide = ctx.user.get("Rôle") in ROLES_TRAVAUX_VALID
    lien = _envoyer_photos(ch, jour, photos)
    rows = []
    for r in garder.to_dict("records") if len(garder) else []:
        s = info.loc[r["_id"]]
        p0, p1 = T.pk(r["PK début"]), T.pk(r["PK fin"])
        rows.append({"ID_Attachement": nouvel_id(10), "Chantier": ch, "Date": jour.isoformat(), "ID_Ligne": r["_id"],
                     "N° prix": as_text(s["N° prix"]), "Désignation": as_text(s["Désignation"]),
                     "Unité": as_text(s["Unité"]), "Quantité": round(to_num(r["Quantité"]), 4),
                     "PK début": p0 if p0 is not None else "", "PK fin": p1 if p1 is not None else "",
                     "Côté": as_text(r["Côté"]), "Observation": as_text(r["Observation"]), "Photo": lien,
                     "Saisi par": qui, "Créé le": quand, "Statut": "Validé" if valide else "Saisi",
                     "Validé par": qui if valide else "", "Validé le": quand if valide else "", "Motif": ""})
    if rows:
        store.append("ATTACHEMENTS", rows)
    J = S["journal"]
    resume = "; ".join(f"{as_text(info.at[r['_id'], 'N° prix'])} {as_text(info.at[r['_id'], 'Désignation'])[:50]} : "
                       f"{fmt_montant(to_num(r['Quantité']), 2)} {as_text(info.at[r['_id'], 'Unité'])}"
                       for r in (garder.to_dict("records") if len(garder) else []))
    champs = {"Météo": as_text(J.get("Météo")), "Effectif": J.get("Effectif") or "",
              "Encadrement": as_text(J.get("Encadrement")), "Matériel": as_text(J.get("Matériel")),
              "Travaux": (as_text(J.get("Travaux")) + (" | " if as_text(J.get("Travaux")) and resume else "") + resume)[:3000],
              "Incidents": as_text(J.get("Incidents")), "Observations": as_text(J.get("Observations")),
              "Problèmes": as_text(J.get("Problèmes")), "Programme J+1": as_text(J.get("Programme J+1")),
              "Rapport oral": as_text(S.get("conversation"))[:8000],
              **_champs_extra(S.get("extra") or {}),
              "Source": {"IA": "Journal importé (IA)", "Excel": "Journal Excel (modèle PWC)",
                         "Oral": "Rapport oral (IA)"}.get(S.get("source"), "Saisie"),
              "Fichier": as_text(S.get("fichier")), "Lien": lien, "Saisi par": qui, "Créé le": quand}
    jx = journaux(ctx, ch)
    exist = jx.loc[jx["d"] == jour] if len(jx) else jx
    X = S.get("extra") or {}
    if X.get("engins") and X.get("vers_log", True):
        try:
            n_log = engins_vers_logistique(ctx, ch, jour, X["engins"])
            if n_log:
                st.session_state["trv-msg-log"] = f"{n_log} engin(s) enregistré(s) dans Logistique."
        except Exception as e:  # noqa: BLE001
            st.session_state["trv-msg-log"] = f"⚠️ Engins non envoyés dans Logistique : {e}"
    if len(exist):  # un journal par jour et par chantier : il est complété
        e = exist.iloc[-1]
        maj = {k: (val if k not in ("Travaux", "Incidents", "Observations", "Lien") or not as_text(e.get(k))
                   else (as_text(e.get(k)) + " | " + as_text(val) if as_text(val) else as_text(e.get(k))))
               for k, val in champs.items() if as_text(val) or k in ("Saisi par", "Créé le")}
        store.update_many("JOURNAL_CHANTIER", "ID_Journal", {as_text(e["ID_Journal"]): maj})
    else:
        store.append("JOURNAL_CHANTIER", [{"ID_Journal": nouvel_id(10), "Chantier": ch, "Date": jour.isoformat(),
                                           **champs}])
    ctx.refresh()
    return len(rows)


# =========================================================================== import d'un journal (Excel modèle ou IA)
_TACHE_IA = {"type": "object", "properties": {
    "id_ligne": {"type": "string", "description": "ID de la tâche du DQE (liste fournie) ; vide si aucune ne correspond"},
    "n_prix": {"type": "string"}, "designation": {"type": "string", "description": "travail tel qu'écrit"},
    "unite": {"type": "string"},
    "realise": {"type": ["number", "null"], "description": "quantité réalisée CE JOUR, dans l'unité du DQE"},
    "prevu": {"type": ["number", "null"]}, "pk_debut": {"type": "string"}, "pk_fin": {"type": "string"},
    "commentaire": {"type": "string"}, "confiance": {"type": "string", "enum": ["haute", "moyenne", "basse"]}},
    "required": ["designation"]}
_OUTIL_JOURNAL = {
    "name": "journal_chantier",
    "description": "Contenu complet d'un journal de chantier journalier et rattachement des travaux au DQE.",
    "input_schema": {"type": "object", "properties": {
        "date": {"type": "string", "description": "date du journal AAAA-MM-JJ"},
        "redacteur": {"type": "string"}, "meteo": {"type": "string", "enum": [m.split(" ", 1)[1] for m in METEO] + [""]},
        "debut": {"type": "string", "description": "heure de début HH:MM"}, "fin": {"type": "string"},
        "personnel": {"type": "array", "items": {"type": "object", "properties": {
            "nom": {"type": "string"}, "fonction": {"type": "string"},
            "presence": {"type": "string", "enum": ["P", "A", "C", "M", ""]}, "heures": {"type": ["number", "null"]}}}},
        "sous_traitants": {"type": "array", "items": {"type": "object", "properties": {
            "entreprise": {"type": "string"}, "tache": {"type": "string"}, "effectif": {"type": ["number", "null"]},
            "heures": {"type": ["number", "null"]}}}},
        "engins": {"type": "array", "items": {"type": "object", "properties": {
            "code": {"type": "string", "description": "code parc de la liste fournie si reconnu, sinon vide"},
            "engin": {"type": "string", "description": "engin tel qu'écrit"}, "conducteur": {"type": "string"},
            "statut": {"type": "string", "enum": ["En activité", "À disposition", "En panne", "Au garage", ""]},
            "compteur_debut": {"type": ["number", "null"]}, "compteur_fin": {"type": ["number", "null"]},
            "carburant_l": {"type": ["number", "null"]}, "voyages": {"type": ["number", "null"]},
            "benne_m3": {"type": ["number", "null"]}, "activite": {"type": "string"}}}},
        "gasoil": {"type": "object", "properties": {"stock_veille": {"type": ["number", "null"]},
                                                     "appro": {"type": ["number", "null"]},
                                                     "stock_mesure": {"type": ["number", "null"]}}},
        "travaux": {"type": "array", "items": _TACHE_IA},
        "programme": {"type": "array", "items": {"type": "object", "properties": {"tache": {"type": "string"},
                                                                                  "moyens": {"type": "string"}}}},
        "materiaux": {"type": "array", "items": {"type": "object", "properties": {
            "article": {"type": "string"}, "quantite": {"type": ["number", "null"]}, "unite": {"type": "string"},
            "fournisseur": {"type": "string"}, "type": {"type": "string", "enum": ["Livré", "Besoin", ""]}}}},
        "problemes": {"type": "array", "items": {"type": "object", "properties": {
            "probleme": {"type": "string"}, "mesure": {"type": "string"}}}},
        "securite": {"type": "array", "items": {"type": "object", "properties": {
            "type": {"type": "string"}, "description": {"type": "string"}, "mesure": {"type": "string"}}}},
        "observations": {"type": "string"}},
        "required": ["travaux"]}}


def _contenu_fichier(nom: str, octets: bytes) -> dict:
    import ia
    n = nom.lower()
    if n.endswith(".docx"):
        import docx
        doc = docx.Document(io.BytesIO(octets))
        txt = "\n".join(p.text for p in doc.paragraphs if p.text.strip())
        for t in doc.tables:
            txt += "\n" + "\n".join(" | ".join(c.text.strip() for c in row.cells) for row in t.rows)
        return {"type": "text", "text": f"Journal {nom} :\n{txt[:60000]}"}
    if n.endswith(".txt"):
        return {"type": "text", "text": f"Journal {nom} :\n{octets.decode('utf-8', errors='replace')[:60000]}"}
    return ia.bloc_fichier(nom, octets, max_px=2400)


def _liste_dqe(av: pd.DataFrame) -> str:
    return "\n".join(f"{as_text(r['ID_Ligne'])} | {as_text(r['N° prix'])} | {as_text(r['Section'])[:30]} | "
                     f"{as_text(r['Désignation'])[:110]} | {as_text(r['Unité'])} | marché {r['Quantité']:g} | "
                     f"réalisé {r['Réalisé']:g} | {r['Type']}" for r in av.to_dict("records"))[:90000]


def lire_journal(fichiers: list[tuple[str, bytes]], av: pd.DataFrame, parc_txt: str, jour_defaut: date) -> dict:
    """Journal photographié / scanné / ancien format : l'IA lit tout le journal et rattache les travaux au DQE."""
    import ia
    contenu = [_contenu_fichier(n, b) for n, b in fichiers] + [{"type": "text", "text": (
        f"Tâches du DQE (ID | N° prix | section | désignation | unité | quantité marché | déjà réalisé | type) :\n"
        f"{_liste_dqe(av)}\n\nEngins du parc (code : description) :\n{parc_txt}\n\n"
        "Lis TOUT le journal de chantier : personnel (une ligne par personne, P si présent), sous-traitants, engins "
        "(compteurs, gasoil servi, voyages), gasoil du chantier, travaux, programme du lendemain, matériaux, "
        "problèmes, sécurité, observations. Pour chaque travail réalisé CE JOUR, trouve la tâche du DQE qui "
        "correspond (id_ligne) et donne la quantité dans l'unité du DQE (1 km = 1000 ml ; m² = longueur × largeur si "
        "les deux sont écrits ; Forfait = fraction du forfait réalisée ce jour, ex. 0,25). N'invente aucune "
        "quantité : si le journal n'en donne pas, mets null. Recopie les compteurs tels qu'écrits. "
        f"Date par défaut si absente : {jour_defaut.isoformat()}.")}]
    return ia.structure(ia.CONTEXTE_PWC + " Tu es conducteur de travaux routiers, VRD et ouvrages d'art. Tu lis les "
                        "journaux de chantier journaliers (souvent manuscrits ou en Excel libre) et tu les rattaches au "
                        "DQE du marché et au parc d'engins.", contenu, _OUTIL_JOURNAL, max_tokens=12000)


def _norm_txt(t) -> str:
    import unicodedata
    t = unicodedata.normalize("NFKD", as_text(t)).encode("ascii", "ignore").decode().lower()
    return " ".join("".join(c if c.isalnum() else " " for c in t).split())


def rattacher(travaux: list[dict], av: pd.DataFrame, source: str = "IA") -> tuple[list[dict], list[str]]:
    """Travaux du journal → lignes du rapport du jour (tâche DQE + quantité). Par n° de prix, puis par désignation
    proche ; le reste est listé « non rattaché »."""
    import difflib
    par_n = {}
    for i, n in zip(av["ID_Ligne"].map(as_text), av["N° prix"].map(lambda x: _norm_txt(x).replace(" ", ""))):
        par_n.setdefault(n, i)
    des = {i: _norm_txt(d) for i, d in zip(av["ID_Ligne"].map(as_text), av["Désignation"])}
    ids = set(des)
    lignes, hors = [], []
    for t in travaux:
        q = to_num(t.get("realise"))
        lib = as_text(t.get("designation")) or as_text(t.get("n_prix"))
        if not q or q <= 0:
            continue
        i = as_text(t.get("id_ligne"))
        if i not in ids:
            i = par_n.get(_norm_txt(t.get("n_prix")).replace(" ", ""), "")
        if not i and des:
            d = _norm_txt(t.get("designation"))
            best = max(des, key=lambda k: difflib.SequenceMatcher(None, d, des[k]).ratio())
            if d and difflib.SequenceMatcher(None, d, des[best]).ratio() >= 0.72:
                i = best
        if not i:
            hors.append(f"{lib} : {q:g} {as_text(t.get('unite'))}".strip())
            continue
        obs = " · ".join(x for x in (as_text(t.get("commentaire")),
                                     "⚠️ à vérifier" if t.get("confiance") == "basse" else "") if x)
        lignes.append({"id": i, "q": round(float(q), 4), "p0": as_text(t.get("pk_debut")), "p1": as_text(t.get("pk_fin")),
                       "cote": "", "obs": obs[:250], "source": source})
    return lignes, hors


def _parc_txt(ctx) -> str:
    import recodage
    return "\n".join(f"{c} : {l}" for c, l in list(recodage.etiquettes(ctx).items())[:400])


def charger_journal(ctx, ch: str, j: dict, fichier: str, av: pd.DataFrame, source: str):
    """Met un journal lu (Excel ou IA) dans le rapport du jour, prêt à vérifier."""
    import recodage
    S = _etat(ch)
    lignes, hors = rattacher(j.get("travaux") or [], av, source)
    pers = j.get("personnel") or []
    sst = j.get("sous_traitants") or []
    presents = sum(1 for p in pers if as_text(p.get("presence")).upper() == "P")
    eff = presents + int(sum(to_num(s.get("effectif")) for s in sst))
    engins = []
    for e in j.get("engins") or []:
        code = recodage.resoudre(ctx, as_text(e.get("code")) or as_text(e.get("engin")))
        engins.append({**e, "code": code})
    sec = j.get("securite") or []
    inc = " | ".join(f"{as_text(s.get('type'))} : {as_text(s.get('description'))}"
                     + (f" → {as_text(s.get('mesure'))}" if as_text(s.get("mesure")) else "") for s in sec
                     if as_text(s.get("description")) or as_text(s.get("type")) not in ("", "RAS"))
    pb = " | ".join(f"{as_text(p.get('probleme'))}" + (f" → {as_text(p.get('mesure'))}" if as_text(p.get("mesure")) else "")
                    for p in j.get("problemes") or [] if as_text(p.get("probleme")))
    prog = " | ".join(f"{as_text(p.get('tache'))}" + (f" ({as_text(p.get('moyens'))})" if as_text(p.get("moyens")) else "")
                      for p in j.get("programme") or [] if as_text(p.get("tache")))
    met = as_text(j.get("meteo"))
    met = next((m for m in METEO if met and m.split(" ", 1)[1].lower().startswith(met.lower()[:5])), "")
    jour = to_date(j.get("date")) or date.today()
    st.session_state[f"jr-{ch}"] = {
        "v": S["v"] + 1, "lignes": lignes, "jour": min(jour, date.today()).isoformat(), "source": source,
        "fichier": fichier, "non_rattaches": hors,
        "journal": {"Météo": met, "Effectif": eff, "Encadrement": as_text(j.get("redacteur")),
                    "Matériel": ", ".join(e["code"] or as_text(e.get("engin")) for e in engins),
                    "Travaux": "; ".join(f"{as_text(t.get('designation'))} {to_num(t.get('realise')):g} {as_text(t.get('unite'))}"
                                         for t in j.get("travaux") or [] if to_num(t.get("realise"))),
                    "Incidents": inc, "Observations": as_text(j.get("observations")),
                    "Programme J+1": prog, "Problèmes": pb},
        "extra": {"personnel": pers, "sous_traitants": sst, "engins": engins, "gasoil": j.get("gasoil") or {},
                  "materiaux": j.get("materiaux") or [], "debut": as_text(j.get("debut")), "fin": as_text(j.get("fin")),
                  "heures_perdues": j.get("heures_perdues"), "redacteur": as_text(j.get("redacteur")),
                  "securite": sec, "vers_log": True}}
    st.session_state[f"jr-mode-suivant-{ch}"] = "pas"  # appliqué avant le sélecteur, au prochain affichage


def journal_vierge(ctx, ch: str) -> bytes:
    """Journal Excel du chantier : engins du chantier, tâches en cours du DQE, personnel du dernier journal."""
    import logistique as LG
    import modeles_fiches as MF
    from pdf import find_logo
    noms = ctx.refs()["chantiers"]
    p = LG.parc(ctx)
    fiche = lambda r: {"code": as_text(r["Code_Parc"]), "designation": as_text(r["Équipement"])[:40],  # noqa: E731
                       "unite": as_text(r["Unité"]) or "h", "norme": round(float(r["Conso eff"]), 1) or None}
    catalogue, engins = [], []
    if len(p):
        p = p.loc[p["actif"]]
        catalogue = [fiche(r) for r in p.to_dict("records")]
        engins = [fiche(r) for r in p.loc[p["Chantier"].map(as_text) == ch].head(25).to_dict("records")]
    try:
        d, a, av = _avancement(ctx, ch)
        enc = av.loc[av["État"] == "En cours"].sort_values("Ordre")
        taches = [{"n": as_text(r["N° prix"]), "designation": as_text(r["Désignation"])[:70],
                   "unite": as_text(r["Unité"]), "qte": r["Quantité"], "cumul": round(r["Réalisé"], 2)}
                  for r in enc.head(10).to_dict("records")]
    except Exception:  # noqa: BLE001
        taches = []
    j = journaux(ctx, ch)
    pers = []
    if len(j) and "Personnel" in j:
        der = j.sort_values("Date").iloc[-1]
        pers = [x.split(" (")[0].strip() for x in as_text(der.get("Personnel")).split(";") if x.strip()][:24]
    return MF.journal_xlsx(noms.get(ch, ch), ch, engins, taches, pers, find_logo(), catalogue=catalogue)


def _vue_import(ctx, ch: str):
    import ia
    import modeles_fiches as MF
    S = _etat(ch)
    a, b = st.columns([3, 1.3], vertical_alignment="center")
    a.caption("Le soir, importez le **journal de chantier** du jour : le **modèle Excel PWC** rempli (lu directement, "
              "sans IA), ou une **photo / un scan** de la fiche papier, un PDF, un Word, un ancien Excel (lu par l'IA). "
              "Les travaux sont rattachés au DQE, les engins vont dans Logistique ; vous vérifiez avant d'enregistrer.")
    b.download_button("⬇️ Journal vierge du chantier (Excel)", data=lambda: journal_vierge(ctx, ch),
                      file_name=f"Journal_chantier_{ch}.xlsx", key=f"jr-vierge-{ch}", width="stretch",
                      help="Pré-rempli avec les engins du chantier, les tâches en cours du DQE et le personnel. "
                           "À imprimer (3 pages A4) ou à remplir dans Excel.")
    fs = st.file_uploader("Journal de chantier", type=["xlsx", "xlsm", "jpg", "jpeg", "png", "webp", "pdf", "docx",
                                                       "xls", "csv", "txt"], accept_multiple_files=True,
                          key=f"jr-imp-{ch}-{S['v']}", label_visibility="collapsed")
    if not fs:
        return
    modeles = []
    for f in fs:
        if f.name.lower().endswith((".xlsx", ".xlsm")):
            for j in MF.lire_journal_xlsx(f.getvalue()):
                modeles.append((f.name, j))
    autres = [f for f in fs if not any(n == f.name for n, _ in modeles)]
    if modeles:
        lib = {i: f"{fmt_date(j['date']) if j.get('date') else 'date ?'} · {n} › {j['feuille']} · "
                  f"{len(j['travaux'])} travaux · {len(j['engins'])} engins · "
                  f"{sum(1 for p in j['personnel'] if p.get('presence') == 'P')} présents"
               for i, (n, j) in enumerate(modeles)}
        st.success(f"📗 Modèle PWC reconnu : {len(modeles)} journée(s) lue(s) directement.")
        k = st.selectbox("Journée à importer", list(lib), format_func=lib.get, key=f"jr-modsel-{ch}") \
            if len(modeles) > 1 else 0
        n, j = modeles[k]
        ch_f = as_text(j.get("chantier"))
        if ch_f and ch.lower() not in ch_f.lower():
            st.warning(f"Ce journal indique le chantier « {ch_f} » : vérifiez que c'est bien {ch}.")
        if st.button("📥 Charger ce journal", type="primary", key=f"jr-charger-{ch}"):
            d, a_, av = _avancement(ctx, ch)
            charger_journal(ctx, ch, j, n, av, "Excel")
            st.session_state["trv-msg"] = "Journal chargé : vérifiez le rapport du jour puis enregistrez."
            st.rerun()
    if autres:
        if not ia.disponible():
            st.info("Lecture des photos indisponible (assistant IA non configuré) : utilisez le modèle Excel.")
            return
        if st.button(f"🤖 Lire {len(autres)} fichier(s) avec l'IA", type="primary" if not modeles else "secondary",
                     key=f"jr-lire-{ch}"):
            d, a_, av = _avancement(ctx, ch)
            with st.spinner("Lecture du journal et rattachement au DQE… (20 à 60 s)"):
                try:
                    r = lire_journal([(f.name, f.getvalue()) for f in autres], av, _parc_txt(ctx), date.today())
                except Exception as e:  # noqa: BLE001
                    st.error(f"Lecture impossible : {e}")
                    return
            charger_journal(ctx, ch, r, ", ".join(f.name for f in autres), av, "IA")
            st.session_state["trv-msg"] = "Journal lu par l'IA : vérifiez chaque ligne puis enregistrez."
            st.rerun()


def _details_importes(ctx, ch: str, S: dict):
    """Personnel, engins, gasoil et matériaux venus du journal importé (modifiables avant l'enregistrement)."""
    X = S.get("extra") or {}
    v = S["v"]
    pers, eng, g = X.get("personnel") or [], X.get("engins") or [], X.get("gasoil") or {}
    pres = sum(1 for p in pers if as_text(p.get("presence")).upper() == "P")
    hrs = sum(to_num(p.get("heures")) for p in pers if as_text(p.get("presence")).upper() == "P")
    with st.expander(f"📎 Détails du journal importé — {pres} présent(s) · {len(eng)} engin(s) · "
                     f"gasoil {fmt_montant(to_num(g.get('consomme')) or sum(to_num(e.get('carburant_l')) for e in eng))} L",
                     expanded=bool(eng)):
        t1, t2, t3 = st.tabs(["🚜 Engins → Logistique", "👷 Personnel", "⛽ Gasoil & matériaux"])
        with t1:
            if eng:
                df = pd.DataFrame([{"Code parc": e.get("code"), "Engin": as_text(e.get("engin")),
                                    "Conducteur": as_text(e.get("conducteur")), "Statut": as_text(e.get("statut")) or "En activité",
                                    "Compteur début": e.get("compteur_debut"), "Compteur fin": e.get("compteur_fin"),
                                    "Gasoil (L)": e.get("carburant_l"), "Voyages": e.get("voyages"),
                                    "Activité": as_text(e.get("activite"))} for e in eng])
                ed = st.data_editor(df, hide_index=True, width="stretch", key=f"jr-eng-{ch}-{v}",
                                    column_config={"Statut": st.column_config.SelectboxColumn(
                                        options=["En activité", "À disposition", "En panne", "Au garage", "Non affecté"])})
                X["engins"] = [{**e, "code": as_text(r["Code parc"]).upper(), "conducteur": as_text(r["Conducteur"]),
                                "statut": as_text(r["Statut"]), "compteur_debut": _f(r["Compteur début"]),
                                "compteur_fin": _f(r["Compteur fin"]), "carburant_l": _f(r["Gasoil (L)"]),
                                "voyages": _f(r["Voyages"]), "activite": as_text(r["Activité"])}
                               for e, r in zip(eng, ed.to_dict("records"))]
                connus = set(ctx.load("PARC")["Code_Parc"].map(lambda x: as_text(x).upper()))
                inconnus = [e["code"] or as_text(e.get("engin")) for e in X["engins"] if e["code"] not in connus]
                if inconnus:
                    st.warning("Code parc non reconnu (corrigez-le ou la ligne sera ignorée dans Logistique) : "
                               + ", ".join(inconnus))
                X["vers_log"] = st.checkbox("Enregistrer aussi l'activité des engins dans Logistique (compteurs, "
                                            "gasoil, voyages, facturation interne)", value=X.get("vers_log", True),
                                            key=f"jr-vlog-{ch}-{v}")
            else:
                st.caption("Aucun engin dans ce journal.")
        with t2:
            if pers:
                st.caption(f"{pres} présent(s) sur {len(pers)} · {hrs:g} h travaillées")
                st.dataframe(pd.DataFrame(pers).rename(columns={"nom": "Nom", "fonction": "Fonction",
                                                                "presence": "Présence", "heures": "Heures"}),
                             hide_index=True, width="stretch", height=min(35 * len(pers) + 38, 300))
            for s_ in X.get("sous_traitants") or []:
                st.caption(f"🏗️ {as_text(s_.get('entreprise'))} : {to_num(s_.get('effectif')):g} pers. — "
                           f"{as_text(s_.get('tache'))}")
        with t3:
            if g:
                k = st.columns(4)
                k[0].metric("Stock veille", f"{fmt_montant(to_num(g.get('stock_veille')))} L")
                k[1].metric("Consommé", f"{fmt_montant(to_num(g.get('consomme')))} L")
                k[2].metric("Stock théorique", f"{fmt_montant(to_num(g.get('stock_theorique')))} L")
                ec = (to_num(g.get("stock_mesure")) - to_num(g.get("stock_theorique"))) \
                    if g.get("stock_mesure") is not None and g.get("stock_theorique") is not None else None
                k[3].metric("Écart jauge", f"{ec:+,.0f} L".replace(",", " ") if ec is not None else "–")
                if g.get("ratio_l_m3"):
                    st.caption(f"Ratio gasoil / terre transportée : **{g['ratio_l_m3']:g} L/m³** "
                               f"({fmt_montant(to_num(g.get('volume_m3')))} m³).")
            for m in X.get("materiaux") or []:
                st.caption(f"{'📦' if as_text(m.get('type')) == 'Livré' else '🛒'} {as_text(m.get('type'))} : "
                           f"{as_text(m.get('article'))} {to_num(m.get('quantite')):g} {as_text(m.get('unite'))} "
                           f"{as_text(m.get('fournisseur'))}")


def _f(v):
    try:
        x = float(v)
        return None if x != x else x
    except (TypeError, ValueError):
        return None


def engins_vers_logistique(ctx, ch: str, jour: date, engins: list[dict]) -> int:
    """Activité des engins du journal → LOG_JOURNAL (une ligne par engin et par jour ; mise à jour si elle existe)."""
    import logistique as LG
    p = LG.parc(ctx)
    if not len(p):
        return 0
    eqs = {c: r for c, r in zip(p["Code_Parc"], p.to_dict("records"))}
    prm = LG.params(ctx)
    j = LG.journal(ctx)
    jj = j.loc[j["d"] == pd.Timestamp(jour)] if len(j) else j
    existant = dict(zip(jj["Code_Parc"], jj["ID_Activite"])) if len(jj) else {}
    dernier = LG._dernier_compteur(j, jour)
    calc = []
    for e in engins:
        c = as_text(e.get("code")).upper()
        if c not in eqs:
            continue
        unite = as_text(eqs[c].get("Unité")) or "h"
        l = {"Code_Parc": c, "ID_Activite": existant.get(c, ""), "Statut jour": as_text(e.get("statut")) or LG.ACTIF,
             "Conducteur": as_text(e.get("conducteur")), "Activité": as_text(e.get("activite"))[:200],
             "Compteur début": e.get("compteur_debut"), "Compteur fin": e.get("compteur_fin"),
             "Heures de marche": None, "Voyages": e.get("voyages"),
             "Charge transportée": (f"{to_num(e.get('benne_m3')):g} m³" if e.get("benne_m3") else ""),
             "Carburant servi (L)": e.get("carburant_l"), "Chantier imputé": ch, "Difficultés": "",
             "Observations": "Journal de chantier"}
        r = LG.calculer(l, eqs[c], prm, dernier.get(c))
        if isinstance(r.get("Utilisation"), float):
            r["Utilisation"] = round(r["Utilisation"], 2)
        calc.append({**l, **{k: v for k, v in r.items() if not k.startswith("_")}})
    if calc:
        LG._enregistrer_jour(ctx, jour, ch, calc, j)
    return len(calc)


# =========================================================================== rapport de chantier
PERIODES = ["7 derniers jours", "Ce mois-ci", "Mois précédent", "Depuis le début", "Personnalisée"]


def _bornes(p: str, a: pd.DataFrame) -> tuple[date, date]:
    auj = date.today()
    if p == "7 derniers jours":
        return auj - timedelta(days=6), auj
    if p == "Ce mois-ci":
        return auj.replace(day=1), auj
    if p == "Mois précédent":
        fin = auj.replace(day=1) - timedelta(days=1)
        return fin.replace(day=1), fin
    d0 = a["d"].dropna().min() if len(a) else None
    return (d0 or auj), auj


def donnees_rapport(ctx, ch: str, du: date, au: date) -> dict:
    T = _T()
    m = T.marche(ctx, ch)
    d = T.dqe(ctx, ch)
    a = T.attachements(ctx, ch)
    av1 = T.avancement(ctx, ch, au=au, d=d, a=a)
    av0 = T.avancement(ctx, ch, au=du - timedelta(days=1), d=d, a=a)
    av1, av0 = av1.loc[av1["Montant HT"] > 0], av0.loc[av0["Montant HT"] > 0]
    tot = av1["Montant HT"].sum()
    sec = av1.groupby("Section", sort=False).agg(**{"Montant HT": ("Montant HT", "sum"),
                                                    "Exécuté fin": ("Exécuté HT", "sum")}).reset_index()
    sec["Exécuté début"] = sec["Section"].map(av0.groupby("Section")["Exécuté HT"].sum()).fillna(0)
    sec["Avancement début"] = (sec["Exécuté début"] / sec["Montant HT"]).fillna(0)
    sec["Avancement fin"] = (sec["Exécuté fin"] / sec["Montant HT"]).fillna(0)
    sec["Exécuté période"] = sec["Exécuté fin"] - sec["Exécuté début"]
    sec["Libellé"] = sec["Section"].str.replace(r"^SECTION\s*", "", regex=True).str.strip()
    per = a.loc[a["valide"] & a["d"].map(lambda x: x is not None and du <= x <= au)].copy()
    pu = d.set_index(d["ID_Ligne"].map(as_text))["PU HT"]
    per["Valeur HT"] = per["q"] * per["ID_Ligne"].map(as_text).map(pu).fillna(0)
    j = journaux(ctx, ch)
    j = j.loc[j["d"].map(lambda x: x is not None and du <= x <= au)].sort_values("Date") if len(j) else j
    plan = T.planning(m)
    return {"m": m, "d": d, "a": a, "av": av1, "av0": av0, "sec": sec, "per": per, "j": j, "plan": plan,
            "t1": T.taux(av1), "t0": T.taux(av0), "prev": T.prevu(av1, plan, au), "tot": tot,
            "nsaisis": int(((a["Statut"].map(as_text) == "Saisi") & a["d"].map(lambda x: x is not None and du <= x <= au)).sum())}


def vue_rapport(ctx, ch: str):
    T = _T()
    noms = ctx.refs()["chantiers"]
    a = T.attachements(ctx, ch)
    c1, c2 = st.columns([2.4, 1.6], vertical_alignment="bottom")
    p = c1.pills("Période", PERIODES, key=f"rc-p-{ch}", default="Ce mois-ci", label_visibility="collapsed") \
        or "Ce mois-ci"
    du, au = _bornes(p, a)
    if p == "Personnalisée":
        r = c2.date_input("Du … au …", value=(du, au), format="DD/MM/YYYY", key=f"rc-d-{ch}")
        if isinstance(r, tuple) and len(r) == 2:
            du, au = r
    else:
        c2.caption(f"Du **{du:%d/%m/%Y}** au **{au:%d/%m/%Y}**")
    R = donnees_rapport(ctx, ch, du, au)
    per, j, sec = R["per"], R["j"], R["sec"]
    meteo = j["Météo"].map(as_text) if len(j) else pd.Series(dtype=str)
    eff = pd.to_numeric(j["Effectif"], errors="coerce") if len(j) else pd.Series(dtype=float)
    graphs.kpis([
        {"label": "Avancement au " + f"{au:%d/%m}", "valeur": T._pct(R["t1"]),
         "delta": f"{(R['t1'] - R['t0']) * 100:+.1f} pts sur la période".replace(".", ",")},
        {"label": "Prévu à cette date", "valeur": T._pct(R["prev"]),
         "aide": "Selon le planning par section (⚙️ Marché & DQE)"},
        {"label": "Travaux exécutés sur la période", "valeur": f"{fmt_montant(per['Valeur HT'].sum())} F HT"},
        {"label": "Jours travaillés", "valeur": str(per["d"].nunique()),
         "aide": "Jours avec au moins un attachement validé"},
        {"label": "Jours d'intempéries", "valeur": str(int(meteo.str.contains("Intempéries|Pluie", regex=True).sum()))},
        {"label": "Effectif moyen", "valeur": f"{eff[eff > 0].mean():.0f}" if (eff > 0).any() else "–"},
        {"label": "Incidents signalés", "valeur": str(int((j["Incidents"].map(as_text) != "").sum()) if len(j) else 0)},
        {"label": "Saisies à valider", "valeur": str(R["nsaisis"])}], par_ligne=4)
    graphs.section("Progression par section", "Avancement en début et en fin de période.")
    st.dataframe(pd.DataFrame({"Section": sec["Libellé"], "Début": sec["Avancement début"],
                               "Fin": sec["Avancement fin"], "Exécuté sur la période (F HT)": sec["Exécuté période"].round(0)}),
                 hide_index=True, width="stretch",
                 column_config={"Début": st.column_config.ProgressColumn(format="percent", min_value=0, max_value=1),
                                "Fin": st.column_config.ProgressColumn(format="percent", min_value=0, max_value=1),
                                "Exécuté sur la période (F HT)": st.column_config.NumberColumn(format="localized")})
    graphs.section("Travaux réalisés sur la période", f"{len(per)} ligne(s) d'attachement validées.")
    if len(per):
        st.dataframe(pd.DataFrame({"Date": per["d"].map(fmt_date), "N°": per["N° prix"], "Désignation": per["Désignation"],
                                   "Quantité": per["q"], "Unité": per["Unité"],
                                   "PK": [f"{T.fmt_pk(x)} → {T.fmt_pk(y)}" if as_text(x) else "" for x, y in
                                          zip(per["PK début"], per["PK fin"])],
                                   "Valeur HT": per["Valeur HT"].round(0)}).sort_values("Date"),
                     hide_index=True, width="stretch", height=min(36 * len(per) + 40, 400),
                     column_config={"Valeur HT": st.column_config.NumberColumn(format="localized"),
                                    "Quantité": st.column_config.NumberColumn(format="%.2f")})
    graphs.section("Journal de chantier", f"{len(j)} journée(s) renseignée(s).")
    if len(j):
        gas = pd.to_numeric(j["Gasoil consommé (L)"], errors="coerce")
        vol = pd.to_numeric(j["Volume transporté (m3)"], errors="coerce")
        hrs = pd.to_numeric(j["Heures travaillées"], errors="coerce")
        if gas.notna().any() or hrs.notna().any():
            k = st.columns(4)
            k[0].metric("Gasoil consommé", f"{fmt_montant(gas.sum())} L")
            k[1].metric("Terre transportée", f"{fmt_montant(vol.sum())} m³")
            k[2].metric("Ratio gasoil / terre", f"{gas.sum() / vol.sum():.2f} L/m³".replace(".", ",")
                        if vol.sum() else "–")
            k[3].metric("Heures travaillées (PWC)", fmt_montant(hrs.sum()))
        st.dataframe(pd.DataFrame({"Date": j["d"].map(fmt_date), "Météo": j["Météo"], "Effectif": j["Effectif"],
                                   "Gasoil (L)": gas, "Matériel": j["Matériel"], "Incidents": j["Incidents"],
                                   "Problèmes": j["Problèmes"], "Programme J+1": j["Programme J+1"],
                                   "Observations": j["Observations"]}),
                     hide_index=True, width="stretch")
    else:
        st.caption("Aucun journal sur la période : il se remplit avec la saisie du jour (📝) ou l'import d'un journal.")
    nom = as_text(R["m"].get("Intitulé")) or noms.get(ch, ch)
    _analyse_ia(ctx, ch, nom, du, au, R)
    x1, x2 = st.columns(2)
    x1.download_button("📄 Rapport de chantier (PDF)",
                       data=lambda: pdf_rapport(ctx, ch, nom, du, au, R,
                                                st.session_state.get(f"rc-ia-{ch}-{du}-{au}", "")),
                       file_name=f"rapport_chantier_{ch}_{du:%Y%m%d}_{au:%Y%m%d}.pdf", mime="application/pdf",
                       key=f"rc-pdf-{ch}", type="primary", width="stretch")
    x2.download_button("📊 Rapport de chantier (Excel)", data=lambda: excel_rapport(R),
                       file_name=f"rapport_chantier_{ch}_{du:%Y%m%d}_{au:%Y%m%d}.xlsx", key=f"rc-xls-{ch}",
                       width="stretch")


def excel_rapport(R: dict) -> bytes:
    import graphes_export as GX
    T = _T()
    sec, per, j = R["sec"], R["per"], R["j"]
    f = [{"nom": "Sections", "df": pd.DataFrame({
        "Section": sec["Libellé"], "Montant HT": sec["Montant HT"],
        "Avancement début %": (sec["Avancement début"] * 100).round(2),
        "Avancement fin %": (sec["Avancement fin"] * 100).round(2), "Exécuté période HT": sec["Exécuté période"].round(0)})},
         {"nom": "Travaux période", "df": pd.DataFrame({
             "Date": per["d"].map(fmt_date), "N° prix": per["N° prix"], "Désignation": per["Désignation"],
             "Quantité": per["q"], "Unité": per["Unité"], "PK début": per["PK début"].map(T.fmt_pk),
             "PK fin": per["PK fin"].map(T.fmt_pk), "Côté": per["Côté"], "Observation": per["Observation"],
             "Valeur HT": per["Valeur HT"].round(0), "Saisi par": per["Saisi par"]})}]
    if len(j):
        f.append({"nom": "Journal", "df": j[["Date", "Météo", "Effectif", "Encadrement", "Matériel", "Travaux",
                                             "Incidents", "Observations", "Saisi par"]]})
    av = R["av"]
    f.append({"nom": "Tâches", "df": pd.DataFrame({
        "N° prix": av["N° prix"], "Désignation": av["Désignation"], "Unité": av["Unité"], "Marché": av["Quantité"],
        "Réalisé": av["Réalisé"], "Avancement %": (av["Avancement"] * 100).round(1), "État": av["État"]})})
    return GX.excel(f)


def pdf_rapport(ctx, ch: str, nom: str, du: date, au: date, R: dict, analyse: str = "") -> bytes:
    import achats
    import graphes_export as GX
    from pdf import build_rapport_chantier_pdf
    T = _T()
    sec, per, j, av = R["sec"], R["per"], R["j"], R["av"]
    meteo = j["Météo"].map(as_text) if len(j) else pd.Series(dtype=str)
    eff = pd.to_numeric(j["Effectif"], errors="coerce") if len(j) else pd.Series(dtype=float)
    kpi = [("Avancement fin de période", T._pct(R["t1"])), ("Progression", f"{(R['t1'] - R['t0']) * 100:+.1f} pts".replace(".", ",")),
           ("Prévu à cette date", T._pct(R["prev"])), ("Exécuté période HT", f"{fmt_montant(per['Valeur HT'].sum())} F"),
           ("Jours travaillés", str(per["d"].nunique())),
           ("Jours d'intempéries", str(int(meteo.str.contains("Intempéries|Pluie", regex=True).sum()))),
           ("Effectif moyen", f"{eff[eff > 0].mean():.0f}" if (eff > 0).any() else "–"),
           ("Marché HT", f"{fmt_montant(R['tot'])} F")]
    g = [GX.png_barres(sec.assign(**{"Avancement (%)": sec["Avancement fin"] * 100}), "Libellé", "Avancement (%)",
                       "Avancement par section à la fin de la période (%)", "%")]
    courbe = T._courbe(R["a"], R["d"], R["plan"])
    if len(courbe) > 1:
        g.append(GX.png_empile(courbe.loc[courbe["Série"] == "Réalisé"], "Date", "Série", "Avancement (%)",
                               "Avancement cumulé (%)", "%"))
    t_sec = [[s, f"{a0 * 100:.1f} %", f"{a1 * 100:.1f} %", f"{(a1 - a0) * 100:+.1f} pts", fmt_montant(e)]
             for s, a0, a1, e in zip(sec["Libellé"], sec["Avancement début"], sec["Avancement fin"], sec["Exécuté période"])]
    t_trv = [[fmt_date(r["d"]), as_text(r["N° prix"]), as_text(r["Désignation"]), f"{r['q']:,.2f}".replace(",", " "),
              as_text(r["Unité"]), (f"{T.fmt_pk(r['PK début'])} → {T.fmt_pk(r['PK fin'])}" if as_text(r["PK début"]) else ""),
              fmt_montant(r["Valeur HT"])] for r in per.sort_values("Date").to_dict("records")]
    t_jr = [[fmt_date(r["d"]), as_text(r["Météo"]).split(" ", 1)[-1], as_text(r["Effectif"]), as_text(r["Matériel"]),
             as_text(r["Incidents"]), as_text(r["Observations"])] for r in j.to_dict("records")] if len(j) else []
    alertes = [f"{as_text(n)} {as_text(ds)[:70]} : {fmt_montant(r, 2)} réalisés pour {fmt_montant(q, 2)} {as_text(u)} "
               "au marché (avenant à prévoir)" for n, ds, r, q, u in
               av.loc[av["État"] == "Dépassement", ["N° prix", "Désignation", "Réalisé", "Quantité", "Unité"]]
               .itertuples(index=False)]
    if R["prev"] is not None and R["t1"] < R["prev"] - 0.05:
        alertes.insert(0, f"Retard sur le planning : {T._pct(R['t1'])} réalisé pour {T._pct(R['prev'])} prévu.")
    if R["nsaisis"]:
        alertes.append(f"{R['nsaisis']} ligne(s) d'attachement de la période en attente de validation (non comptées).")
    m = R["m"]
    info = {"chantier": nom, "periode": f"du {du:%d/%m/%Y} au {au:%d/%m/%Y}",
            "marche": as_text(m.get("N° marché")), "mo": as_text(m.get("Maître d'ouvrage")),
            "edite": f"{fmt_dh(datetime.now())} par {ctx.user.get('Nom', '')}"}
    return build_rapport_chantier_pdf(achats.params(ctx), info, kpi, g, t_sec, t_trv, t_jr, alertes, analyse)


# =========================================================================== analyse IA de l'évolution
def donnees_analyse(ctx, ch: str, nom: str, du: date, au: date, R: dict) -> str:
    """Résumé chiffré de la période pour l'IA (avancement, retards, travaux, journal, engins)."""
    T = _T()
    sec, per, j, av = R["sec"], R["per"], R["j"], R["av"]
    l = [f"Chantier : {nom} ({ch}). Période du {du:%d/%m/%Y} au {au:%d/%m/%Y}.",
         f"Avancement global : {T._pct(R['t0'])} → {T._pct(R['t1'])} ; prévu au planning : {T._pct(R['prev'])}.",
         f"Travaux exécutés sur la période : {fmt_montant(per['Valeur HT'].sum())} F HT, {per['d'].nunique()} jour(s) "
         f"travaillé(s). Marché : {fmt_montant(R['tot'])} F HT.", "", "Avancement par section (début → fin) :"]
    l += [f"- {s_} : {a0 * 100:.1f} % → {a1 * 100:.1f} %" for s_, a0, a1 in
          zip(sec["Libellé"], sec["Avancement début"], sec["Avancement fin"])]
    if len(per):
        g = per.groupby(["N° prix", "Désignation", "Unité"], as_index=False)["q"].sum()
        l += ["", "Quantités réalisées sur la période :"]
        l += [f"- {as_text(n)} {as_text(d)[:60]} : {q:g} {as_text(u)}" for n, d, u, q in g.itertuples(index=False)]
    dep = av.loc[av["État"] == "Dépassement"]
    if len(dep):
        l += ["", "Dépassements de quantités du marché : " + ", ".join(as_text(x) for x in dep["N° prix"])]
    if len(j):
        l += ["", "Journal de chantier, jour par jour :"]
        for r in j.to_dict("records"):
            morceaux = [as_text(r.get("Météo")), f"effectif {as_text(r.get('Effectif'))}" if as_text(r.get("Effectif")) else "",
                        f"gasoil {as_text(r.get('Gasoil consommé (L)'))} L" if as_text(r.get("Gasoil consommé (L)")) else "",
                        f"ratio {as_text(r.get('Ratio gasoil (L/m3)'))} L/m³" if as_text(r.get("Ratio gasoil (L/m3)")) else "",
                        f"incidents : {as_text(r.get('Incidents'))}" if as_text(r.get("Incidents")) else "",
                        f"problèmes : {as_text(r.get('Problèmes'))}" if as_text(r.get("Problèmes")) else "",
                        f"programme : {as_text(r.get('Programme J+1'))}" if as_text(r.get("Programme J+1")) else "",
                        f"obs. : {as_text(r.get('Observations'))}" if as_text(r.get("Observations")) else ""]
            l.append(f"- {fmt_date(r['d'])} : " + " ; ".join(x for x in morceaux if x)[:600])
    try:
        import logistique as LG
        lj = LG.journal(ctx)
        lj = lj.loc[(lj["Chantier"] == ch) & (lj["d"] >= pd.Timestamp(du)) & (lj["d"] <= pd.Timestamp(au))]
        if len(lj):
            g = lj.groupby("Code_Parc").agg(jours=("d", "nunique"), util=("Utilisation", "sum"),
                                            gas=("Carburant servi (L)", "sum"), theo=("Conso théorique (L)", "sum"))
            l += ["", "Engins (jours, utilisation, gasoil servi, conso théorique) :"]
            l += [f"- {c} : {r.jours} j, {r.util:g}, {r.gas:g} L servis, {r.theo:g} L théoriques"
                  for c, r in g.iterrows()]
            al = lj.loc[lj["Alertes"].map(as_text) != "", ["Code_Parc", "Alertes"]].head(15)
            if len(al):
                l += ["Alertes engins : " + " | ".join(f"{c} : {a}" for c, a in al.itertuples(index=False))]
    except Exception:  # noqa: BLE001
        pass
    return "\n".join(l)[:30000]


def _analyse_ia(ctx, ch: str, nom: str, du: date, au: date, R: dict):
    import ia
    cle = f"rc-ia-{ch}-{du}-{au}"
    graphs.section("🤖 Analyse de l'évolution", "Lecture du chantier par l'IA à partir des attachements, du journal "
                                                "et des engins. Reprise dans le PDF.")
    if not ia.disponible():
        st.caption("Assistant IA non configuré.")
        return
    if st.session_state.get(cle):
        with st.container(border=True):
            st.markdown(st.session_state[cle])
    if st.button("🔄 Refaire l'analyse" if st.session_state.get(cle) else "🤖 Analyser l'évolution du chantier",
                 key=f"rc-ia-btn-{ch}", type="secondary" if st.session_state.get(cle) else "primary"):
        with st.spinner("Analyse en cours… (15 à 40 s)"):
            try:
                st.session_state[cle] = ia.texte(
                    ia.CONTEXTE_PWC + " Tu es directeur technique d'une entreprise de BTP. Tu analyses l'évolution "
                    "d'un chantier pour la direction : factuel, chiffré, sans phrases creuses. Réponds en français, en "
                    "markdown simple, avec exactement ces rubriques en gras : **Synthèse** (2-3 phrases), "
                    "**Avancement et délais** (rythme, écart au planning, sections en retard), **Production** (tâches "
                    "qui avancent, tâches à l'arrêt), **Moyens** (effectif, engins, gasoil, ratios anormaux), "
                    "**Problèmes et sécurité** (récurrences), **Recommandations** (3 à 5 actions concrètes et "
                    "datées si possible). N'invente aucun chiffre absent des données.",
                    [{"type": "text", "text": donnees_analyse(ctx, ch, nom, du, au, R)}], max_tokens=1800)
            except Exception as e:  # noqa: BLE001
                st.error(f"Analyse impossible : {e}")
                return
        st.rerun()


# =========================================================================== rapport oral (conversation avec l'IA)
RUBRIQUES = ["Météo et horaires", "Personnel", "Sous-traitants", "Engins", "Gasoil", "Travaux réalisés", "Matériaux",
             "Problèmes", "Sécurité", "Programme de demain"]


def _outil_oral() -> dict:
    return {"name": "rapport_oral",
            "description": "Ta réplique au chef de chantier et le brouillon COMPLET du journal du jour mis à jour.",
            "input_schema": {"type": "object", "properties": {
                "reponse": {"type": "string", "description": "ce que tu dis maintenant : court, oral, une ou deux "
                                                             "questions au plus, en reprenant ce que tu as compris"},
                "journal": _OUTIL_JOURNAL["input_schema"],
                "rubriques_faites": {"type": "array", "items": {"type": "string", "enum": RUBRIQUES},
                                     "description": "rubriques déjà renseignées (ou déclarées sans objet : RAS)"},
                "termine": {"type": "boolean", "description": "true quand tout est couvert et récapitulé"}},
                "required": ["reponse", "journal", "rubriques_faites", "termine"]}}


def _contexte_oral(ctx, ch: str, av: pd.DataFrame) -> str:
    import logistique as LG
    noms = ctx.refs()["chantiers"]
    a_faire = av.loc[av["Avancement"] < 1].sort_values("Ordre")
    taches = _liste_dqe(a_faire if len(a_faire) else av)[:25000]
    p = LG.parc(ctx)
    eng = p.loc[p["Chantier"].map(as_text) == ch] if len(p) else p
    if not len(eng) and len(p):
        eng = p
    parc = "\n".join(f"{as_text(r['Code_Parc'])} : {as_text(r['Équipement'])[:40]} (compteur en {as_text(r['Unité']) or 'h'})"
                     for r in eng.head(150).to_dict("records"))
    j = journaux(ctx, ch)
    veille = ""
    if len(j):
        d = j.sort_values("Date").iloc[-1]
        veille = (f"Dernier journal ({fmt_date(d['d'])}) : personnel {as_text(d.get('Personnel'))[:600]} ; "
                  f"matériel {as_text(d.get('Matériel'))[:300]} ; stock gasoil {as_text(d.get('Stock gasoil (L)'))} L ; "
                  f"programme prévu pour le lendemain : {as_text(d.get('Programme J+1'))[:400]}")
    return (f"Chantier : {noms.get(ch, ch)} ({ch}). Date du jour : {date.today():%d/%m/%Y}.\n{veille}\n\n"
            f"Tâches du DQE (ID | N° prix | section | désignation | unité | qté marché | déjà réalisé | type) :\n{taches}"
            f"\n\nEngins du chantier (code : description) :\n{parc}")


_SYS_ORAL = (
    "Tu es l'assistant du conducteur de travaux de PWC (BTP, Côte d'Ivoire). Le soir, tu fais le rapport du jour "
    "AVEC le chef de chantier, par la conversation (il parle souvent au micro : le texte peut contenir des fautes de "
    "transcription, des chiffres en lettres, du français de chantier ivoirien ; interprète avec bon sens). "
    "Ton but : remplir le journal de chantier complet, sans rien inventer.\n"
    "Méthode :\n"
    "- Une ou deux questions à la fois, phrases courtes, ton simple et respectueux (vouvoiement). Pas de jargon "
    "informatique, pas de listes longues.\n"
    "- S'il raconte toute sa journée d'un coup, prends tout, puis ne demande que ce qui manque.\n"
    "- Ordre conseillé : météo et horaires → personnel présent (noms si possible, sinon nombre) → sous-traitants → "
    "engins utilisés (code ou nom, compteurs début/fin, gasoil servi, voyages) → gasoil du chantier (stock, appro) → "
    "travaux réalisés (quoi, combien, où : PK) → matériaux livrés ou besoins → problèmes → sécurité → programme de "
    "demain.\n"
    "- Travaux : rattache chaque travail à une tâche du DQE (id_ligne) et convertis dans l'unité du DQE ; si la "
    "quantité ou l'unité est floue, redemande (« 120 mètres linéaires de bordure, c'est bien ça ? »). S'il ne sait "
    "pas, laisse null.\n"
    "- Engins : utilise le code parc de la liste quand tu reconnais l'engin. Compteurs et litres : recopie exactement.\n"
    "- Une rubrique sans objet (« rien à signaler ») compte comme faite.\n"
    "- Quand tout est couvert : fais un récapitulatif bref (chiffres clés) et dis-lui d'appuyer sur « Terminer et "
    "vérifier ». termine = true.\n"
    "- Le champ journal est le brouillon COMPLET à jour (reprends tout ce qui est déjà acquis + les nouveautés).")


def _tour_oral(ctx, ch: str, O: dict, message: str, av: pd.DataFrame):
    import ia
    conv = "\n".join(("IA : " if m["role"] == "assistant" else "Chef : ") + m["content"] for m in O["messages"][-30:])
    contenu = [{"type": "text", "text": f"{_contexte_oral(ctx, ch, av)}\n\nBrouillon actuel du journal (JSON) :\n"
                                        f"{json.dumps(O['brouillon'], ensure_ascii=False, default=str)[:20000]}\n\n"
                                        f"Conversation jusqu'ici :\n{conv}\n\nNouveau message du chef : {message}"}]
    r = ia.structure(_SYS_ORAL, contenu, _outil_oral(), max_tokens=7000)
    O["brouillon"] = r.get("journal") or O["brouillon"]
    O["faites"] = [x for x in r.get("rubriques_faites") or [] if x in RUBRIQUES]
    O["termine"] = bool(r.get("termine"))
    O["messages"].append({"role": "assistant", "content": as_text(r.get("reponse")) or "Bien noté. Autre chose ?"})


def _vocabulaire(av: pd.DataFrame) -> str:
    mots = " ".join(as_text(d)[:40] for d in av["Désignation"].head(40))
    return f"Journal de chantier BTP, Côte d'Ivoire. PK, gasoil, compteur, bull, pelle, chargeuse, benne, niveleuse. {mots}"


def vue_oral(ctx, ch: str):
    import ia
    import voix
    noms = ctx.refs()["chantiers"]
    k = f"oral-{ch}"
    if k not in st.session_state:
        st.session_state[k] = {"messages": [{"role": "assistant", "content": (
            f"Bonsoir ! On fait ensemble le rapport du {date.today():%d/%m/%Y} pour {noms.get(ch, ch)}. "
            "Vous pouvez tout me raconter d'un coup, ou je vous pose les questions. Pour commencer : quel temps "
            "a-t-il fait, et à quelle heure avez-vous démarré et arrêté ?")}], "brouillon": {}, "faites": [],
            "termine": False, "n": 0}
    O = st.session_state[k]
    if not ia.disponible():
        st.info("Le rapport oral demande l'assistant IA (section [ia] des secrets).")
        return
    micro = voix.disponible()
    a, b, c = st.columns([3, 1.2, 1], vertical_alignment="center")
    a.caption("Racontez la journée à l'IA : elle pose les questions et remplit le journal (personnel, engins, gasoil, "
              "travaux, problèmes, sécurité, programme). "
              + ("Appuyez sur 🎙️ pour parler, ou écrivez." if micro else
                 "Pour parler, touchez le **micro 🎤 du clavier** de votre téléphone dans la zone de message."))
    tts = b.toggle("🔊 Lire à voix haute", value=st.session_state.get("oral-tts", True), key="oral-tts")
    if c.button("🔄 Recommencer", key=f"oral-raz-{ch}", width="stretch"):
        st.session_state.pop(k, None)
        st.rerun()
    g, d_ = st.columns([1.7, 1])
    with g:
        boite = st.container(height=460, key=f"oral-fil-{ch}")
        for m in O["messages"]:
            boite.chat_message("assistant" if m["role"] == "assistant" else "user",
                               avatar="🦺" if m["role"] == "user" else "🤖").markdown(m["content"])
    with d_:
        _brouillon_oral(O)
        fin = st.button("✅ Terminer et vérifier le rapport", type="primary" if O["termine"] else "secondary",
                        key=f"oral-fin-{ch}", width="stretch", disabled=not O["brouillon"])
        st.caption("Vous vérifiez ensuite chaque ligne (tâches, quantités, engins) avant d'enregistrer.")
    if fin:
        d, a_, av = _avancement(ctx, ch)
        conv = "\n".join(("IA : " if m["role"] == "assistant" else "Chef : ") + m["content"] for m in O["messages"])
        brouillon = {**O["brouillon"], "date": O["brouillon"].get("date") or date.today().isoformat()}
        charger_journal(ctx, ch, brouillon, f"rapport oral ({len(O['messages'])} échanges)", av, "Oral")
        st.session_state[f"jr-{ch}"]["conversation"] = conv
        st.session_state.pop(k, None)
        st.session_state["trv-msg"] = "Rapport oral chargé : vérifiez puis enregistrez la journée."
        st.rerun()
    if tts and O["messages"][-1]["role"] == "assistant":
        voix.lire_a_voix_haute(O["messages"][-1]["content"], f"{ch}-{len(O['messages'])}")
    v = st.chat_input("Votre réponse… (🎤 du clavier pour dicter)", key=f"oral-in-{ch}-{O['n']}",
                      accept_audio=micro)
    if v:
        texte = v if isinstance(v, str) else (v.text or "")
        audio = None if isinstance(v, str) else getattr(v, "audio", None)
        d, a_, av = _avancement(ctx, ch)
        if audio is not None:
            with st.spinner("Transcription de votre message vocal…"):
                try:
                    dit = voix.transcrire(audio.getvalue(), audio.name or "audio.wav", audio.type or "audio/wav",
                                          _vocabulaire(av))
                except Exception as e:  # noqa: BLE001
                    st.error(f"Message vocal non compris : {e}")
                    dit = ""
            texte = (texte + " " + dit).strip()
            if dit:
                texte = "🎙️ " + texte
        if texte:
            O["messages"].append({"role": "user", "content": texte})
            with st.spinner("L'IA note et prépare la suite…"):
                try:
                    _tour_oral(ctx, ch, O, texte.removeprefix("🎙️ "), av)
                except Exception as e:  # noqa: BLE001
                    O["messages"].append({"role": "assistant", "content": f"⚠️ Je n'ai pas pu traiter ce message ({e}). "
                                                                           "Pouvez-vous le redire ?"})
        O["n"] += 1
        st.rerun()


def _brouillon_oral(O: dict):
    b = O["brouillon"] or {}
    with st.container(border=True, key="oral-brouillon"):
        st.markdown("**📋 Ce qui est déjà rempli**")
        faites = set(O.get("faites") or [])
        st.progress(len(faites) / len(RUBRIQUES), text=f"{len(faites)} / {len(RUBRIQUES)} rubriques")
        pres = sum(1 for p in b.get("personnel") or [] if as_text(p.get("presence")).upper() in ("P", ""))
        details = {"Météo et horaires": " · ".join(x for x in (as_text(b.get("meteo")), as_text(b.get("debut")),
                                                                as_text(b.get("fin"))) if x),
                   "Personnel": f"{pres} présent(s)" if b.get("personnel") else "",
                   "Sous-traitants": f"{len(b.get('sous_traitants') or [])} entreprise(s)" if b.get("sous_traitants") else "",
                   "Engins": f"{len(b.get('engins') or [])} engin(s)" if b.get("engins") else "",
                   "Gasoil": f"stock {fmt_montant(to_num((b.get('gasoil') or {}).get('stock_veille')))} L"
                   if (b.get("gasoil") or {}).get("stock_veille") else "",
                   "Travaux réalisés": f"{len(b.get('travaux') or [])} tâche(s)" if b.get("travaux") else "",
                   "Matériaux": f"{len(b.get('materiaux') or [])} ligne(s)" if b.get("materiaux") else "",
                   "Problèmes": f"{len(b.get('problemes') or [])}" if b.get("problemes") else "",
                   "Sécurité": f"{len(b.get('securite') or [])}" if b.get("securite") else "",
                   "Programme de demain": f"{len(b.get('programme') or [])} tâche(s)" if b.get("programme") else ""}
        st.markdown("  \n".join(f"{'✅' if r in faites else '⬜'} {r}" + (f" — *{details[r]}*" if details.get(r) else "")
                              for r in RUBRIQUES))
        for t in (b.get("travaux") or [])[:8]:
            q = t.get("realise")
            st.caption(f"🏗️ {as_text(t.get('designation'))[:60]} : "
                       + (f"**{to_num(q):g} {as_text(t.get('unite'))}**" if q is not None else "quantité ?"))
