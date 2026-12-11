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
    modes = {"pas": "🧭 Pas à pas", "import": "📥 Importer un journal de chantier (IA)", "tableau": "📋 Tableau complet"}
    cle = f"jr-mode-{ch}"
    m = st.segmented_control("Mode", list(modes), format_func=modes.get, key=cle, label_visibility="collapsed",
                             default=None if cle in st.session_state else "pas") or "pas"
    if m == "tableau":
        st.caption("Mode avancé : toutes les tâches du DQE dans un tableau, une quantité par ligne.")
        _T().vue_saisie(ctx, ch)
        return
    if m == "import":
        _vue_import(ctx, ch)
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
    if S.get("source") == "IA":
        st.info(f"🤖 Rapport pré-rempli à partir du journal « {S.get('fichier')} ». Vérifiez chaque ligne et ajustez "
                "les quantités avant d'enregistrer.")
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
        inc = y1.text_area("Incidents / arrêts", value=as_text(J.get("Incidents")), key=f"jr-inc-{ch}-{v}",
                           height=80, placeholder="panne, accident, retard de livraison, intempérie…")
        obs = y2.text_area("Observations", value=as_text(J.get("Observations")), key=f"jr-obs-{ch}-{v}", height=80,
                           placeholder="visite du maître d'ouvrage, consignes, besoins…")
        S["journal"] = {"Météo": met or "", "Effectif": eff, "Encadrement": enc, "Matériel": mat, "Incidents": inc,
                        "Observations": obs, "Travaux": as_text(J.get("Travaux"))}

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
            "Observation": as_text(l.get("obs")), "Origine": "🤖 journal" if l.get("source") == "IA" else "✍️ saisie",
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
    if (lignes or S.get("source") == "IA") and b.button("🗑️ Vider le rapport", key=f"jr-raz-{ch}-{v}", width="stretch"):
        st.session_state.pop(f"jr-{ch}", None)
        st.rerun()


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
              "Source": "Journal importé (IA)" if S.get("source") == "IA" else "Saisie",
              "Fichier": as_text(S.get("fichier")), "Lien": lien, "Saisi par": qui, "Créé le": quand}
    jx = journaux(ctx, ch)
    exist = jx.loc[jx["d"] == jour] if len(jx) else jx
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


# =========================================================================== import d'un journal (IA)
_OUTIL_JOURNAL = {
    "name": "journal_chantier",
    "description": "Contenu d'un journal de chantier (rapport journalier) et rattachement des travaux au DQE.",
    "input_schema": {"type": "object", "properties": {
        "date": {"type": "string", "description": "date du journal AAAA-MM-JJ"},
        "meteo": {"type": "string", "enum": METEO + [""]},
        "effectif": {"type": ["integer", "null"], "description": "nombre total de personnes sur le chantier"},
        "encadrement": {"type": "string"},
        "materiel": {"type": "string", "description": "engins et matériel présents, tels qu'écrits"},
        "travaux_texte": {"type": "string", "description": "résumé fidèle des travaux décrits"},
        "incidents": {"type": "string"},
        "observations": {"type": "string"},
        "taches": {"type": "array", "items": {"type": "object", "properties": {
            "id_ligne": {"type": "string", "description": "ID de la tâche du DQE (colonne ID de la liste fournie)"},
            "quantite": {"type": "number", "description": "quantité réalisée CE JOUR, dans l'unité du DQE"},
            "pk_debut": {"type": "string"}, "pk_fin": {"type": "string"},
            "cote": {"type": "string", "enum": ["", "Gauche", "Droite", "Axe", "Les deux côtés"]},
            "extrait": {"type": "string", "description": "phrase du journal qui justifie cette ligne"},
            "confiance": {"type": "string", "enum": ["haute", "moyenne", "basse"]}},
            "required": ["id_ligne", "quantite", "extrait"]}},
        "non_rattaches": {"type": "array", "items": {"type": "string"},
                          "description": "travaux décrits qu'aucune tâche du DQE ne couvre"}},
        "required": ["taches"]}}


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
    return ia.bloc_fichier(nom, octets, max_px=2200)


def lire_journal(fichiers: list[tuple[str, bytes]], av: pd.DataFrame, jour_defaut: date) -> dict:
    import ia
    taches = "\n".join(
        f"{as_text(r['ID_Ligne'])} | {as_text(r['N° prix'])} | {as_text(r['Section'])[:30]} | "
        f"{as_text(r['Désignation'])[:110]} | {as_text(r['Unité'])} | marché {r['Quantité']:g} | "
        f"réalisé {r['Réalisé']:g} | {r['Type']}" for r in av.to_dict("records"))[:90000]
    contenu = [_contenu_fichier(n, b) for n, b in fichiers] + [{"type": "text", "text": (
        "Tâches du DQE de ce chantier (ID | N° prix | section | désignation | unité | quantité du marché | déjà "
        f"réalisé | type) :\n{taches}\n\nLis le journal de chantier. Pour chaque travail réalisé CE JOUR, trouve la "
        "tâche du DQE qui correspond et donne la quantité dans l'unité du DQE (convertis si besoin : 1 km = 1000 ml, "
        "m² = longueur × largeur si les deux sont écrits). Forfait : quantité = fraction du forfait réalisée ce jour "
        "(ex. 0,25). N'invente aucune quantité : si le journal ne donne pas de chiffre, mets 0 et explique dans "
        f"l'extrait. Date par défaut si absente : {jour_defaut.isoformat()}.")}]
    return ia.structure(ia.CONTEXTE_PWC + " Tu es conducteur de travaux routiers et VRD. Tu lis les journaux de "
                        "chantier journaliers (souvent manuscrits) et tu les rattaches au DQE du marché.",
                        contenu, _OUTIL_JOURNAL, max_tokens=8000)


def _vue_import(ctx, ch: str):
    import ia
    S = _etat(ch)
    st.caption("Déposez le **journal de chantier** du jour : photo (une ou plusieurs pages), PDF, Word ou Excel. "
               "L'IA lit la date, la météo, l'effectif, le matériel, les incidents et les travaux réalisés, puis "
               "rattache chaque travail à une tâche du DQE avec sa quantité. Vous vérifiez et ajustez avant "
               "d'enregistrer.")
    if not ia.disponible():
        st.info("Lecture automatique indisponible (assistant IA non configuré). Utilisez le mode 🧭 Pas à pas.")
        return
    fs = st.file_uploader("Journal de chantier", type=["jpg", "jpeg", "png", "webp", "pdf", "docx", "xlsx", "xls",
                                                       "csv", "txt"], accept_multiple_files=True,
                          key=f"jr-imp-{ch}-{S['v']}", label_visibility="collapsed")
    if fs and st.button(f"🤖 Lire le journal ({len(fs)} fichier(s))", type="primary", key=f"jr-lire-{ch}"):
        d, a, av = _avancement(ctx, ch)
        with st.spinner("Lecture du journal et rattachement au DQE… (20 à 60 s)"):
            try:
                r = lire_journal([(f.name, f.getvalue()) for f in fs], av, date.today())
            except Exception as e:  # noqa: BLE001
                st.error(f"Lecture impossible : {e}")
                return
        ids = set(av["ID_Ligne"].map(as_text))
        lignes = [{"id": as_text(t.get("id_ligne")), "q": float(to_num(t.get("quantite"))),
                   "p0": as_text(t.get("pk_debut")), "p1": as_text(t.get("pk_fin")), "cote": as_text(t.get("cote")),
                   "obs": (("⚠️ à vérifier · " if t.get("confiance") == "basse" else "") + as_text(t.get("extrait")))[:250],
                   "source": "IA"} for t in r.get("taches") or [] if as_text(t.get("id_ligne")) in ids]
        jour = to_date(r.get("date")) or date.today()
        st.session_state[f"jr-{ch}"] = {
            "v": S["v"] + 1, "lignes": lignes, "jour": min(jour, date.today()).isoformat(), "source": "IA",
            "fichier": ", ".join(f.name for f in fs), "non_rattaches": r.get("non_rattaches") or [],
            "journal": {"Météo": as_text(r.get("meteo")), "Effectif": r.get("effectif") or 0,
                        "Encadrement": as_text(r.get("encadrement")), "Matériel": as_text(r.get("materiel")),
                        "Travaux": as_text(r.get("travaux_texte")), "Incidents": as_text(r.get("incidents")),
                        "Observations": as_text(r.get("observations"))}}
        st.session_state[f"jr-mode-{ch}"] = "pas"
        st.session_state["trv-msg"] = (f"Journal lu : {len(lignes)} tâche(s) rattachée(s) au DQE. Vérifiez puis "
                                       "enregistrez la journée.")
        st.rerun()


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
        st.dataframe(pd.DataFrame({"Date": j["d"].map(fmt_date), "Météo": j["Météo"], "Effectif": j["Effectif"],
                                   "Matériel": j["Matériel"], "Incidents": j["Incidents"],
                                   "Observations": j["Observations"]}),
                     hide_index=True, width="stretch")
    else:
        st.caption("Aucun journal sur la période : il se remplit avec la saisie du jour (📝) ou l'import d'un journal.")
    nom = as_text(R["m"].get("Intitulé")) or noms.get(ch, ch)
    x1, x2 = st.columns(2)
    x1.download_button("📄 Rapport de chantier (PDF)", data=lambda: pdf_rapport(ctx, ch, nom, du, au, R),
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


def pdf_rapport(ctx, ch: str, nom: str, du: date, au: date, R: dict) -> bytes:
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
    return build_rapport_chantier_pdf(achats.params(ctx), info, kpi, g, t_sec, t_trv, t_jr, alertes)
