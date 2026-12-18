"""Module Logistique : activité journalière des engins et camions, consommation théorique et réelle de carburant,
facturation interne aux chantiers, compte rendu journalier (IA) et tableau de bord.

Les onglets LOG_JOURNAL, LOG_ETATS et LOG_RAPPORTS sont lus à la demande (seulement à l'ouverture du module).
Rien n'est supprimé : un engin retiré est « inactif », un état de facturation est « annulé »."""
from __future__ import annotations

import html
import io
import json
import re
from datetime import date, datetime, timedelta

import pandas as pd
import streamlit as st

import graphs
import ia
import log_ref
from logic import as_text, fmt_date, fmt_montant, maintenant, nouvel_id, to_date, to_num
from schema import ROLES_ADMIN, ROLES_LOG, ROLES_LOG_SAISIE

STATUTS = log_ref.STATUTS_JOUR
ACTIF = "En activité"
INDISPO = ("En panne", "Au garage")
COLS_NUM = ["Compteur début", "Compteur fin", "Utilisation", "Heures de marche", "Voyages", "Carburant servi (L)",
            "Conso théorique (L)", "Coût carburant théorique (F)", "Quantité facturable", "Tarif (F)",
            "Montant facturable (F)"]


# =========================================================================== données
def _f(v):
    """Nombre ou None (case vide)."""
    if v is None or (isinstance(v, float) and v != v):
        return None
    if isinstance(v, str) and not v.strip():
        return None
    return to_num(v)


def _actif(v) -> bool:
    return as_text(v) == "" or as_text(v).upper() in ("TRUE", "VRAI", "1", "OUI")


def params(ctx) -> dict:
    import achats
    p = achats.params(ctx)
    return {"gasoil": to_num(p.get("Logistique : prix du gasoil (F/L)")) or 725.0,
            "ecart": to_num(p.get("Logistique : écart carburant toléré (%)")) or 20.0,
            "dispo": to_num(p.get("Logistique : mise à disposition facturée (%)")),
            "km_max": to_num(p.get("Logistique : km max par jour")) or 800.0,
            "h_max": to_num(p.get("Logistique : heures max par jour")) or 24.0,
            "prefixe": as_text(p.get("Préfixe état logistique")) or "EFL-", "brut": p}


def categories(ctx) -> pd.DataFrame:
    """Catégories d'équipements (créées avec les valeurs constructeur au premier usage)."""
    c = ctx.load("LOG_CATEGORIES")
    if not len(c) and not st.session_state.get("log-cat-init"):
        st.session_state["log-cat-init"] = True
        ctx.get_store().append("LOG_CATEGORIES", log_ref.categories_defaut())
        ctx.refresh()
        c = pd.DataFrame(log_ref.categories_defaut())
    elif len(c) and not st.session_state.get("log-tarifs-ecrits"):
        # tarifs de référence écrits une fois dans le Sheet (cases vides uniquement)
        st.session_state["log-tarifs-ecrits"] = True
        n, err = appliquer_tarifs_ref(ctx)
        if n:
            st.toast(f"Tarifs du marché enregistrés dans le Sheet : {n} catégorie(s).", icon="💰")
            c = ctx.load("LOG_CATEGORIES")
        elif err:
            st.session_state["log-tarifs-err"] = err
    return _avec_tarifs_ref(c)


def appliquer_tarifs_ref(ctx, tout: bool = False) -> tuple[int, str]:
    """Écrit les tarifs du marché dans LOG_CATEGORIES (cases vides, ou toutes si tout=True).
    Retourne (nombre de catégories écrites, message d'erreur)."""
    c = ctx.load("LOG_CATEGORIES")
    a_ecrire = {}
    for r in c.to_dict("records"):
        if tout or _f(r.get("Tarif de base (F)")) is None:
            t = log_ref.tarif_ref(r.get("Catégorie"), as_text(r.get("Unité tarif")) or "Jour")
            cle = r.get("Catégorie")
            if t and as_text(cle):
                a_ecrire[cle if isinstance(cle, str) else as_text(cle)] = {"Tarif de base (F)": t}
    if not a_ecrire:
        return 0, ""
    store, n, erreurs = ctx.get_store(), 0, []
    try:
        store.update_many("LOG_CATEGORIES", "Catégorie", a_ecrire)
        n = len(a_ecrire)
    except Exception:  # une clé illisible ne doit pas bloquer les autres : écriture une par une
        for k, v in a_ecrire.items():
            try:
                store.update_many("LOG_CATEGORIES", "Catégorie", {k: v})
                n += 1
            except Exception as exc:  # noqa: BLE001
                erreurs.append(f"{k} : {exc}")
    if n:
        ctx.refresh()
    return n, "; ".join(erreurs)[:500]


def _avec_tarifs_ref(c: pd.DataFrame) -> pd.DataFrame:
    """Tarif de base vide = tarif de référence du marché (log_ref.TARIFS_REF) pour l'unité de la catégorie."""
    if not len(c) or "Tarif de base (F)" not in c.columns:
        return c
    c = c.copy()
    vide = c["Tarif de base (F)"].map(lambda x: _f(x) is None)
    if vide.any():
        c["Tarif de base (F)"] = c["Tarif de base (F)"].astype(object)
        c.loc[vide, "Tarif de base (F)"] = [log_ref.tarif_ref(k, as_text(u) or "Jour") or ""
                                            for k, u in zip(c.loc[vide, "Catégorie"], c.loc[vide, "Unité tarif"])]
    return c


@st.cache_resource(show_spinner=False, max_entries=2)
def _parc(version, _ctx) -> pd.DataFrame:
    p = _ctx.load("PARC").copy()
    c = categories(_ctx)
    cat = {as_text(r["Catégorie"]): r for r in c.to_dict("records")}
    p["Code_Parc"] = p["Code_Parc"].map(lambda x: as_text(x).upper())
    p = p.loc[p["Code_Parc"] != ""].drop_duplicates("Code_Parc", keep="last")
    out = []
    for r in p.to_dict("records"):
        k = cat.get(as_text(r.get("Catégorie")), {})
        unite = as_text(r.get("Unité compteur")) or as_text(k.get("Unité compteur")) or "h"
        conso = _f(r.get("Conso théorique"))
        conso = conso if conso is not None else (_f(k.get("Conso théorique")) or 0.0)
        tarif = _f(r.get("Tarif interne (F)"))
        utarif = as_text(r.get("Unité tarif")) or as_text(k.get("Unité tarif")) or ("Heure" if unite == "h" else "Jour")
        out.append({**r, "Unité": unite, "Conso eff": conso,
                    "Unité conso eff": "L/h" if unite == "h" else ("L/100 km" if unite == "km" else "—"),
                    "Tarif eff": tarif if tarif else (_f(k.get("Tarif de base (F)")) or 0.0),
                    "Unité tarif eff": utarif,
                    "Coût fixe eff": _f(r.get("Coût fixe / jour (F)")) or _f(k.get("Coût fixe / jour (F)")) or 0.0,
                    "Famille eff": as_text(r.get("Famille")) or as_text(k.get("Famille")),
                    "Équipement": " ".join(x for x in (as_text(r.get("Catégorie")).title() or
                                                       as_text(r.get("Désignation engin")),
                                                       as_text(r.get("Marque / Modèle")),
                                                       as_text(r.get("Immatriculation"))) if x)[:60],
                    "actif": _actif(r.get("Actif"))})
    return pd.DataFrame(out) if out else pd.DataFrame(columns=list(p.columns) + ["Unité", "Conso eff", "Tarif eff",
                                                                                   "Unité tarif eff", "Équipement",
                                                                                   "actif", "Coût fixe eff",
                                                                                   "Famille eff", "Unité conso eff"])


def parc(ctx) -> pd.DataFrame:
    return _parc(ctx.version(), ctx)


def _attr(ctx, col: str) -> dict:
    """Code parc -> valeur d'un attribut du parc (correspondance rapide pour de gros volumes)."""
    p = parc(ctx)
    return dict(zip(p["Code_Parc"], p[col])) if len(p) else {}


@st.cache_resource(show_spinner=False, max_entries=2)
def _journal(version, _ctx) -> pd.DataFrame:
    j = _ctx.load("LOG_JOURNAL").copy()
    j["d"] = pd.to_datetime(j["Date"].map(to_date), errors="coerce")
    for c in COLS_NUM:
        j[c] = pd.to_numeric(j[c].map(lambda v: _f(v)), errors="coerce")
    for c in ("Code_Parc", "Chantier", "Chantier imputé", "Statut jour", "Statut facturation", "N° état",
              "ID_Activite"):
        j[c] = j[c].map(as_text)
    j["Code_Parc"] = j["Code_Parc"].str.upper()
    return j


def journal(ctx) -> pd.DataFrame:
    lu_le = ctx.load("LOG_JOURNAL").attrs.get("lu_le", 0)  # onglet lu à la demande : son propre horodatage
    return _journal(lu_le, ctx)


def _dernier_compteur(j: pd.DataFrame, avant: date) -> dict:
    """Dernier compteur de fin connu de chaque engin avant une date : code -> (valeur, date)."""
    if not len(j):
        return {}
    x = j.loc[(j["d"] < pd.Timestamp(avant)) & j["Compteur fin"].notna()].sort_values(["d", "Créé le"])
    x = x.drop_duplicates("Code_Parc", keep="last")
    return {c: (v, d.date()) for c, v, d in zip(x["Code_Parc"], x["Compteur fin"], x["d"])}


def _veille(j: pd.DataFrame, avant: date) -> dict:
    """Dernière journée saisie de chaque engin avant une date : code -> statut, activité, conducteur, date."""
    if not len(j):
        return {}
    x = j.loc[j["d"] < pd.Timestamp(avant)].sort_values(["d", "Créé le"]).drop_duplicates("Code_Parc", keep="last")
    return {c: {"Statut jour": as_text(s), "Activité": as_text(a), "Conducteur": as_text(cd), "date": d.date()}
            for c, s, a, cd, d in zip(x["Code_Parc"], x["Statut jour"], x["Activité"], x["Conducteur"], x["d"])}


def _g(x) -> str:
    return f"{x:g}".replace(".", ",")


def calculer(l: dict, eq: dict, p: dict, dernier: tuple | None = None) -> dict:
    """Calcule utilisation, consommation théorique, quantité et montant facturables, alertes d'une ligne."""
    unite = as_text(eq.get("Unité")) or "h"
    deb, fin, hm = _f(l.get("Compteur début")), _f(l.get("Compteur fin")), _f(l.get("Heures de marche"))
    statut = as_text(l.get("Statut jour"))
    alertes, erreurs = [], []
    util = None
    if deb is not None and fin is not None:
        if fin < deb:
            erreurs.append(f"compteur de fin ({_g(fin)}) inférieur au début ({_g(deb)})")
        else:
            util = fin - deb
    if util is None and unite == "h" and hm is not None:
        util = hm
    if dernier and deb is not None and abs(deb - dernier[0]) > 1e-6:
        alertes.append(f"compteur de début {_g(deb)} ≠ dernière fin {_g(dernier[0])} du {dernier[1]:%d/%m}")
    lim = p["km_max"] if unite == "km" else p["h_max"]
    if util is not None and unite in ("h", "km") and util > lim:
        alertes.append(f"utilisation anormale : {_g(util)} {unite} sur la journée (maximum {_g(lim)})")
    if statut == ACTIF and util is None and unite in ("h", "km"):
        alertes.append("en activité sans compteur ni heures")
    if statut in INDISPO and util:
        alertes.append(f"{statut.lower()} mais compteur en hausse de {_g(util)} {unite}")
    conso = 0.0
    if util and unite == "h":
        conso = util * to_num(eq.get("Conso eff"))
    elif util and unite == "km":
        conso = util * to_num(eq.get("Conso eff")) / 100
    utarif = as_text(l.get("Unité tarif")) or as_text(eq.get("Unité tarif eff")) or "Jour"
    tarif = _f(l.get("Tarif (F)")) if _f(l.get("Tarif (F)")) else to_num(eq.get("Tarif eff"))
    qte = _f(l.get("Quantité facturable"))
    if qte is None:  # calcul automatique
        if statut == ACTIF:
            qte = {"Heure": (util if unite == "h" else hm) or 0, "Km": util if unite == "km" else 0,
                   "Forfait": _f(l.get("Voyages")) or 1, "Jour": 1}.get(utarif, 1)
        elif statut == "À disposition" and utarif == "Jour":
            qte = p["dispo"] / 100
        else:
            qte = 0
    montant = round(qte * tarif) if tarif else 0
    if as_text(l.get("N° état")):
        sf = "Facturé"
    elif montant > 0:
        sf = "À facturer"
    elif qte and not tarif:
        sf = "Sans tarif"
        alertes.append("tarif manquant (prestation non valorisée)")
    else:
        sf = "Non facturable"
    return {"Utilisation": util, "Unité compteur": unite, "Conso théorique (L)": round(conso, 1),
            "Coût carburant théorique (F)": round(conso * p["gasoil"]), "Unité tarif": utarif,
            "Quantité facturable": round(qte, 2), "Tarif (F)": tarif or "", "Montant facturable (F)": montant,
            "Statut facturation": sf, "Alertes": " ; ".join(alertes), "_erreurs": erreurs}


def _chantiers(ctx) -> dict:
    ch = ctx.load("CHANTIERS")
    return {as_text(c): as_text(n) or as_text(c) for c, n, a in zip(ch["Code Chantier"], ch["Nom Chantier"],
                                                                     ch["Actif"]) if as_text(c) and _actif(a)}


def _nom_ch(ctx, code) -> str:
    return _chantiers(ctx).get(as_text(code), as_text(code))


# =========================================================================== écran principal
def onglet_logistique(ctx):
    role = ctx.user.get("Rôle")
    vues = []
    if role in ROLES_LOG_SAISIE:
        vues.append("📝 Saisie du jour")
    if role == "Pointeur":
        vues.append("🚐 Sorties véhicules")
    if role != "Pointeur":
        vues += ["🚜 Flotte", "🚐 Sorties véhicules", "🚚 Bons à enlever", "🛡️ Pièces administratives", "🧾 Compte rendu", "⛽ Carburant",
                 "💰 Facturation interne", "📊 Tableau de bord"]
    if role in ROLES_LOG:
        vues.append("⚙️ Parc & tarifs")
    if not len(parc(ctx)) and role in ROLES_LOG:
        st.info("Le parc est vide : commencez par **⚙️ Parc & tarifs › Importer le parc** (fichier "
                "PARC_LOGISTIQUE.xlsx fourni).")
    # la Direction choisit sa vue : rien n'est chargé tant qu'elle n'ouvre pas le module
    defaut = vues[0] if role in ROLES_LOG_SAISIE else None
    vue = st.segmented_control("Logistique", vues, default=None if "log-vue" in st.session_state else defaut,
                               key="log-vue", label_visibility="collapsed")
    if not vue:
        st.caption("Choisissez une vue : compte rendu du jour, carburant, facturation interne ou tableau de bord.")
        return
    import enlevements
    import pieces
    import flotte
    import sorties_vehicules
    {"📝 Saisie du jour": _vue_saisie, "🚜 Flotte": flotte.vue, "🚐 Sorties véhicules": sorties_vehicules.vue, "🚚 Bons à enlever": enlevements.vue_bons, "🛡️ Pièces administratives": pieces.vue, "🧾 Compte rendu": _vue_rapport, "⛽ Carburant": _vue_carburant,
     "💰 Facturation interne": _vue_facturation, "📊 Tableau de bord": _vue_tableau,
     "⚙️ Parc & tarifs": _vue_parc}[vue](ctx)


# =========================================================================== 1. saisie du jour
COLS_SAISIE = ["ID_Activite", "Code_Parc", "Équipement", "Unité", "Statut jour", "Conducteur", "Activité",
               "Compteur début", "Compteur fin", "Heures de marche", "Voyages", "Charge transportée",
               "Carburant servi (L)", "Chantier imputé", "Quantité facturable", "Difficultés", "Observations"]


def _base_saisie(ctx, jour: date, ch: str, extra: list[str]) -> pd.DataFrame:
    pc = parc(ctx)
    j = journal(ctx)
    eqs = {r["Code_Parc"]: r for r in pc.to_dict("records")}
    dernier = _dernier_compteur(j, jour)
    veille = _veille(j, jour)
    du_jour = j.loc[(j["d"] == pd.Timestamp(jour)) & ((j["Chantier"] == ch) if ch else True)]
    rows, vus = [], set()
    for l in du_jour.sort_values("Code_Parc").to_dict("records"):
        eq = eqs.get(l["Code_Parc"], {})
        vus.add(l["Code_Parc"])
        rows.append({**{c: l.get(c) for c in COLS_SAISIE if c in l}, "Équipement": eq.get("Équipement", ""),
                     "Unité": eq.get("Unité", as_text(l.get("Unité compteur")))})
    affectes = [c for c, e in eqs.items() if e["actif"] and (not ch or as_text(e.get("Chantier")) == ch)]
    for code in affectes + [x for x in extra if x not in affectes]:
        if code in vus or code not in eqs:
            continue
        vus.add(code)
        eq = eqs[code]
        h = veille.get(code, {})
        # reconduction de la veille : activité et conducteur ; une panne ou un passage au garage continue
        rows.append({"ID_Activite": "", "Code_Parc": code, "Équipement": eq["Équipement"], "Unité": eq["Unité"],
                     "Statut jour": h.get("Statut jour") if h.get("Statut jour") in INDISPO else "",
                     "Conducteur": h.get("Conducteur") or as_text(eq.get("Conducteur habituel")),
                     "Activité": h.get("Activité", ""),
                     "Compteur début": dernier.get(code, (None,))[0], "Chantier imputé": ch})
    df = pd.DataFrame(rows, columns=COLS_SAISIE)
    for c in ("Compteur début", "Compteur fin", "Heures de marche", "Voyages", "Carburant servi (L)",
              "Quantité facturable"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    for c in ("ID_Activite", "Code_Parc", "Équipement", "Unité", "Statut jour", "Conducteur", "Activité",
              "Charge transportée", "Chantier imputé", "Difficultés", "Observations"):
        df[c] = df[c].map(as_text)
    return df


def _appliquer_ia(df: pd.DataFrame, res: dict, eqs: dict, ch: str) -> tuple[pd.DataFrame, list[str]]:
    """Fusionne les lignes proposées par l'IA dans le tableau (complète l'engin existant ou ajoute une ligne)."""
    inconnus = []
    df = df.copy()
    for x in res.get("lignes") or []:
        code = as_text(x.get("code_parc")).upper()
        if code not in eqs:
            inconnus.append(as_text(x.get("texte_engin")) or code or "?")
            continue
        val = {"Statut jour": as_text(x.get("statut")), "Conducteur": as_text(x.get("conducteur")),
               "Activité": as_text(x.get("activite")), "Compteur début": x.get("compteur_debut"),
               "Compteur fin": x.get("compteur_fin"), "Heures de marche": x.get("heures"),
               "Voyages": x.get("voyages"), "Charge transportée": as_text(x.get("charge")),
               "Carburant servi (L)": x.get("carburant_l"), "Difficultés": as_text(x.get("difficultes")),
               "Observations": (("⚠ lecture à vérifier. " if x.get("doute") else "") + as_text(x.get("observations")))}
        val = {k: v for k, v in val.items() if v not in (None, "")}
        if code in set(df["Code_Parc"]):
            i = df.index[df["Code_Parc"] == code][0]
            for k, v in val.items():
                df.at[i, k] = v
        else:
            eq = eqs[code]
            df.loc[len(df)] = {**{c: None for c in df.columns}, "ID_Activite": "", "Code_Parc": code,
                               "Équipement": eq["Équipement"], "Unité": eq["Unité"], "Chantier imputé": ch,
                               **val}
    return df, inconnus


AUTO = ["Heures / km", "Carburant théo. (L)", "Qté facturable", "Montant (F)", "Contrôle"]
EDITABLES = ["Statut jour", "Conducteur", "Activité", "Compteur début", "Compteur fin", "Heures camion",
             "Voyages", "Carburant servi (L)", "Chantier imputé", "Difficultés", "Observations", "Charge transportée"]


def _recalculer(df: pd.DataFrame, eqs: dict, p: dict, dernier: dict) -> pd.DataFrame:
    """Colonnes automatiques : heures ou km (fin − début), carburant théorique, quantité et montant facturables,
    contrôle. Un engin dont on saisit le compteur de fin passe « En activité » si son statut est vide."""
    df = df.copy()
    for i, l in df.iterrows():
        if not as_text(l["Statut jour"]) and pd.notna(l["Compteur fin"]):
            df.at[i, "Statut jour"] = ACTIF
            l = df.loc[i]
        if not as_text(l["Statut jour"]):
            for c in AUTO:
                df.at[i, c] = None if c != "Contrôle" else ""
            continue
        eq = eqs.get(l["Code_Parc"], {})
        r = calculer({**l.to_dict(), "Heures de marche": l["Heures camion"], "Quantité facturable": None}, eq, p,
                     dernier.get(l["Code_Parc"]))
        df.at[i, "Heures / km"] = None if r["Utilisation"] is None else round(r["Utilisation"], 1)
        df.at[i, "Carburant théo. (L)"] = r["Conso théorique (L)"] or None
        df.at[i, "Qté facturable"] = r["Quantité facturable"] or None
        df.at[i, "Montant (F)"] = r["Montant facturable (F)"] or None
        msgs = r["_erreurs"] + ([r["Alertes"]] if r["Alertes"] else [])
        df.at[i, "Contrôle"] = ("⛔ " if r["_erreurs"] else "⚠️ ") + " ; ".join(msgs) if msgs else "✅"
    for c in ("Compteur début", "Compteur fin", "Heures camion", "Voyages", "Carburant servi (L)", "Heures / km",
              "Carburant théo. (L)", "Qté facturable", "Montant (F)"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    for c in ("Statut jour", "Conducteur", "Activité", "Chantier imputé", "Difficultés", "Observations",
              "Charge transportée", "Contrôle"):
        df[c] = df[c].map(as_text)
    return df


def _vue_saisie(ctx):
    role = ctx.user.get("Rôle")
    chs = _chantiers(ctx)
    p = params(ctx)
    pc = parc(ctx)
    # seuls les équipements du parc logistique (avec une catégorie) : les anciens codes sans catégorie sont écartés
    pc = pc.loc[pc["Catégorie"].map(as_text) != ""] if len(pc) else pc
    eqs = {r["Code_Parc"]: r for r in pc.to_dict("records")}
    st.markdown('<div class="pwc-etapes"><b>1.</b> Journée et chantier &nbsp;→&nbsp; <b>2.</b> Le compteur du soir '
                'de chaque engin (le reste est repris de la veille ou calculé) &nbsp;→&nbsp; <b>3.</b> Enregistrer.'
                '</div>', unsafe_allow_html=True)
    c1, c2 = st.columns([1, 2])
    jour = c1.date_input("Journée", value=date.today(), max_value=date.today(), format="DD/MM/YYYY", key="log-jour")
    if role == "Pointeur":
        ch = as_text(ctx.user.get("Chantier"))
        c2.markdown(f"**Chantier :** {chs.get(ch, ch) or '—'}")
        if not ch:
            st.error("Aucun chantier n'est associé à votre accès : demandez à l'administrateur de le renseigner.")
            return
    else:
        ch = c2.selectbox("Chantier", list(chs), format_func=lambda c: chs.get(c, c), key="log-ch",
                          index=None, placeholder="Choisir le chantier")
        if not ch:
            st.info("Choisissez le chantier : ses engins s'affichent avec le compteur de la veille déjà reporté.")
            return
    k = f"{jour:%Y%m%d}-{ch}"
    cle_etat, cle_v = f"logs-{k}", f"logs-v-{k}"
    j = journal(ctx)
    dernier = _dernier_compteur(j, jour)
    if cle_etat not in st.session_state:
        base = _base_saisie(ctx, jour, ch, st.session_state.get(f"log-extra-{k}", []))
        base = base.loc[base["Code_Parc"].isin(eqs)].reset_index(drop=True)
        base = base.rename(columns={"Heures de marche": "Heures camion"}).drop(columns=["Quantité facturable"])
        for c in AUTO:
            base[c] = None
        st.session_state[cle_etat] = _recalculer(base, eqs, p, dernier)
    if st.session_state.get(f"log-ia-{k}"):  # propositions de l'IA fusionnées une seule fois
        df, inconnus = _appliquer_ia(st.session_state[cle_etat].rename(columns={"Heures camion": "Heures de marche"}),
                                     st.session_state.pop(f"log-ia-{k}"), eqs, ch)
        st.session_state[cle_etat] = _recalculer(df.rename(columns={"Heures de marche": "Heures camion"}), eqs, p,
                                                 dernier)
        st.session_state[f"log-inconnus-{k}"] = inconnus
    if st.session_state.get(f"log-inconnus-{k}"):
        st.warning("Non reconnus dans le parc (à ajouter ou corriger à la main) : "
                   + ", ".join(st.session_state[f"log-inconnus-{k}"]))
    df = st.session_state[cle_etat]

    # engin venu d'un autre chantier
    with st.expander("➕ Un engin d'un autre chantier a travaillé ici aujourd'hui ?"):
        autres = sorted(c for c, e in eqs.items() if e["actif"] and c not in set(df["Code_Parc"]))
        a1, a2 = st.columns([4, 1])
        choix = a1.selectbox("Engin", autres, index=None, key=f"log-add-{k}", label_visibility="collapsed",
                             format_func=lambda c: f"{c} · {eqs[c]['Équipement']} "
                                                   f"({chs.get(as_text(eqs[c].get('Chantier')), 'non affecté')})",
                             placeholder="Rechercher par code, type ou immatriculation")
        if a2.button("Ajouter", key=f"log-add-go-{k}", disabled=not choix, width="stretch"):
            eq = eqs[choix]
            ligne = {c: None for c in df.columns}
            ligne.update({"ID_Activite": "", "Code_Parc": choix, "Équipement": eq["Équipement"], "Unité": eq["Unité"],
                          "Statut jour": "", "Conducteur": as_text(eq.get("Conducteur habituel")),
                          "Compteur début": dernier.get(choix, (None,))[0], "Chantier imputé": ch, "Contrôle": ""})
            for c in ("Activité", "Charge transportée", "Difficultés", "Observations"):
                ligne[c] = ""
            st.session_state[cle_etat] = pd.concat([df, pd.DataFrame([ligne])], ignore_index=True)
            st.session_state[cle_v] = st.session_state.get(cle_v, 0) + 1
            st.rerun()
    if ia.disponible():
        _saisie_ia(ctx, k, ch, pc, df)
    if not len(df):
        st.info("Aucun engin affecté à ce chantier : affectez-les dans ⚙️ Parc & tarifs, ou ajoutez-en un ci-dessus.")
        return

    v = st.session_state.get(cle_v, 0)
    cle_ed = f"log-ed-{k}-{v}"

    def _maj():  # applique la saisie, recalcule les colonnes automatiques, redessine le tableau
        ed = st.session_state.get(cle_ed) or {}
        d2 = st.session_state[cle_etat].copy()
        for i, chg in (ed.get("edited_rows") or {}).items():
            for c, val in chg.items():
                if c in EDITABLES:
                    d2.at[int(i), c] = val
        st.session_state[cle_etat] = _recalculer(d2, eqs, p, dernier)
        st.session_state[cle_v] = v + 1

    _alerte_pieces(ctx, st.session_state[cle_etat])
    mode = st.segmented_control("Mode de saisie", ["⚡ Saisie rapide", "📋 Tableau complet"],
                                default="⚡ Saisie rapide", key="log-mode", label_visibility="collapsed")
    if mode != "📋 Tableau complet":
        _saisie_rapide(k, df, eqs, dernier, _veille(j, jour), p, cle_etat, cle_v)
        df = st.session_state[cle_etat]
    else:
        # l'essentiel à gauche, les colonnes occasionnelles à droite
        colonnes = ["Code_Parc", "Équipement", "Statut jour", "Compteur début", "Compteur fin", "Heures / km",
                    "Activité", "Conducteur", "Chantier imputé", "Qté facturable", "Montant (F)", "Carburant théo. (L)",
                    "Contrôle", "Difficultés", "Observations", "Voyages", "Carburant servi (L)", "Heures camion",
                    "Charge transportée"]
        st.data_editor(
            df[colonnes], hide_index=True, width="stretch", num_rows="fixed", key=cle_ed, on_change=_maj,
            disabled=["Code_Parc", "Équipement"] + AUTO,
            height=min(38 + 35 * len(df), 620),
            column_config={
                "Code_Parc": st.column_config.TextColumn("Code", width="small", pinned=True),
                "Équipement": st.column_config.TextColumn(width="medium"),
                "Statut jour": st.column_config.SelectboxColumn("Statut", options=STATUTS, width="small"),
                "Compteur début": st.column_config.NumberColumn("Compteur début", format="%g"),
                "Compteur fin": st.column_config.NumberColumn("Compteur fin", format="%g"),
                "Heures / km": st.column_config.NumberColumn("Heures / km ⚙", format="%.1f",
                                                             help="Automatique : compteur de fin − compteur de début "
                                                                  "(heures pour un engin, km pour un camion)"),
                "Activité": st.column_config.TextColumn(width="medium"),
                "Carburant servi (L)": st.column_config.NumberColumn("Gasoil servi hors magasin (L)", format="%g",
                                                                     help="Seulement s'il a été servi en station : les "
                                                                          "sorties du magasin sont déjà comptées"),
                "Chantier imputé": st.column_config.SelectboxColumn("Chantier facturé", options=list(chs),
                                                                    format_func=lambda c: chs.get(c, c),
                                                                    help="Chantier à qui la prestation est imputée"),
                "Qté facturable": st.column_config.NumberColumn("Qté facturable ⚙", format="%g",
                                                                help="Automatique selon le tarif : heures, jour, km ou "
                                                                     "voyages"),
                "Montant (F)": st.column_config.NumberColumn("Montant ⚙ (F)", format="%.0f"),
                "Carburant théo. (L)": st.column_config.NumberColumn("Gasoil théorique ⚙ (L)", format="%.1f"),
                "Contrôle": st.column_config.TextColumn("Contrôle ⚙", width="medium"),
                "Heures camion": st.column_config.NumberColumn("Heures (camion facturé à l'heure)", format="%g"),
                "Voyages": st.column_config.NumberColumn(format="%g")})
        st.caption("⚙ = calculé automatiquement après chaque saisie. Statut vide = engin non concerné (non enregistré) ; "
                   "saisir un compteur de fin met l'engin « En activité ».")

    remplies = df.loc[(df["Statut jour"].map(as_text) != "") | df["ID_Activite"].map(as_text).ne("")]
    calc, erreurs = [], []
    for l in remplies.to_dict("records"):
        eq = eqs.get(l["Code_Parc"], {})
        r = calculer({**l, "Heures de marche": l.get("Heures camion"), "Quantité facturable": None}, eq, p,
                     dernier.get(l["Code_Parc"]))
        if not as_text(l.get("Statut jour")):
            r["_erreurs"].append("statut du jour manquant")
        erreurs += [f"{l['Code_Parc']} : {e}" for e in r["_erreurs"]]
        if as_text(eq.get("Unité")) == "h" and r["Utilisation"] is not None:
            l["Heures de marche"] = r["Utilisation"]  # heures d'un engin = différence des compteurs
        else:
            l["Heures de marche"] = l.get("Heures camion")
        calc.append({**l, **{x: y for x, y in r.items() if x != "_erreurs"}})
    if calc:
        a = pd.DataFrame(calc)
        graphs.kpis([{"label": "Équipements saisis", "valeur": str(len(a))},
                     {"label": "En activité", "valeur": str(int((a["Statut jour"] == ACTIF).sum()))},
                     {"label": "Gasoil théorique", "valeur": f"{fmt_montant(a['Conso théorique (L)'].sum())} L"},
                     {"label": "Montant imputé", "valeur": f"{fmt_montant(a['Montant facturable (F)'].sum())} F"}])
    for e in erreurs:
        st.error(e)
    if st.button(f"💾 Enregistrer la journée ({len(calc)} équipement(s))", type="primary", disabled=not calc,
                 key=f"log-go-{k}"):
        if erreurs:
            st.error("Corrigez les lignes marquées ⛔ avant d'enregistrer.")
            return
        _enregistrer_jour(ctx, jour, ch, calc, j)
        for c in (cle_etat, cle_v, f"log-inconnus-{k}"):
            st.session_state.pop(c, None)
        st.session_state["log-msg"] = f"Journée du {jour:%d/%m/%Y} enregistrée ({len(calc)} équipement(s))."
        st.rerun()
    if st.session_state.get("log-msg"):
        st.success(st.session_state.pop("log-msg"))


LIB_STATUT = {"En activité": "✅ Travaille", "À disposition": "🟡 À dispo", "En panne": "🔧 Panne",
              "Au garage": "🏭 Garage", "Non affecté": "— Non affecté"}


def _alerte_pieces(ctx, df: pd.DataFrame):
    """Saisie du soir : signale discrètement un véhicule en activité dont l'assurance ou la visite technique est
    expirée (pièces administratives)."""
    try:
        import pieces
        pe = pieces.par_engin(ctx)
    except Exception:  # noqa: BLE001 — jamais bloquant pour la saisie
        return
    if not len(df) or not pe:
        return
    act = df.loc[df["Statut jour"].map(as_text) == ACTIF, "Code_Parc"] if "Statut jour" in df else df["Code_Parc"]
    pb = [f"{c} ({', '.join(pe[c]['bloquantes']).lower()})" for c in act if pe.get(c, {}).get("bloquantes")]
    if pb:
        st.caption(f"🛡️ {len(pb)} véhicule(s) en activité avec une pièce expirée : " + ", ".join(pb[:6])
                   + (" …" if len(pb) > 6 else "") + " — voir 🛡️ Pièces administratives.")


def _saisie_rapide(k: str, df: pd.DataFrame, eqs: dict, dernier: dict, veille: dict, p: dict, cle_etat: str,
                   cle_v: str):
    """Une ligne par engin : compteur du soir + statut en un clic. L'activité et le conducteur de la veille sont
    reconduits, une panne continue ; tout le reste se calcule. Le tableau complet garde toutes les colonnes."""
    v = st.session_state.get(cle_v, 0)

    def maj(i: int, col: str, cle: str):
        d2 = st.session_state[cle_etat].copy()
        val = st.session_state.get(cle)
        d2.at[i, col] = (val or "") if col != "Compteur fin" else val
        avant = as_text(d2.at[i, "Statut jour"])
        st.session_state[cle_etat] = _recalculer(d2, eqs, p, dernier)
        if col == "Compteur fin" and not avant and val is not None:  # le compteur met l'engin « En activité »
            st.session_state[f"lr-st-{k}-{i}-{v}"] = ACTIF

    def tous(statut: str):
        d2 = st.session_state[cle_etat].copy()
        vides = d2["Statut jour"].map(as_text) == ""
        d2.loc[vides, "Statut jour"] = statut
        st.session_state[cle_etat] = _recalculer(d2, eqs, p, dernier)
        st.session_state[cle_v] = v + 1

    faits = int((df["Statut jour"].map(as_text) != "").sum())
    h1, h2, h3 = st.columns([2.2, 1.4, 1.4], vertical_alignment="center")
    h1.progress(faits / max(len(df), 1), text=f"**{faits} / {len(df)}** engins renseignés")
    seuls = h2.toggle("Seulement ceux à faire", key=f"lr-afaire-{k}")
    h3.button("🟡 Les autres « À dispo »", key=f"lr-dispo-{k}", on_click=tous, args=("À disposition",),
              disabled=faits == len(df), width="stretch",
              help="Jour de pluie, attente… : tous les engins non renseignés passent « À disposition »")
    st.caption("Tapez le **compteur du soir** : l'engin passe « Travaille » et tout se calcule. Activité et "
               "conducteur sont repris de la veille ; une panne d'hier est reconduite (changez-la d'un clic). "
               "Le mode « 📋 Tableau complet » donne toutes les colonnes (voyages, gasoil servi, difficultés…).")
    with st.container(border=True, key="carte-saisie-rapide"):
        for i, r in df.iterrows():
            statut = as_text(r["Statut jour"])
            if seuls and statut:
                continue
            code, unite = r["Code_Parc"], as_text(r["Unité"]) or "h"
            h = veille.get(code, {})
            deb = r["Compteur début"]
            info = [f"début {_g(deb)} {unite}" if pd.notna(deb) else "pas de compteur connu"]
            if h:
                info.append(f"hier : {h['Statut jour'] or '—'}")
            c0, c1, c2, c3, c4 = st.columns([2.7, 1.5, 3.9, 1.9, 1.2], vertical_alignment="center", gap="small")
            c0.markdown(f'<div class="pwc-engin"><b>{html.escape(code)}</b> · {html.escape(r["Équipement"][:34])}'
                        f'<br><span>{html.escape(" · ".join(info))}</span></div>', unsafe_allow_html=True)
            if unite in ("h", "km"):
                kc = f"lr-cf-{k}-{i}-{v}"
                c1.number_input(f"Compteur du soir ({unite})", value=None if pd.isna(r["Compteur fin"]) else
                                float(r["Compteur fin"]), min_value=0.0, step=1.0, format="%.1f", key=kc,
                                label_visibility="collapsed", placeholder=f"soir ({unite})",
                                on_change=maj, args=(i, "Compteur fin", kc))
            else:
                c1.caption("sans compteur")
            ks = f"lr-st-{k}-{i}-{v}"
            if ks not in st.session_state:
                st.session_state[ks] = statut or None
            c2.pills("Statut", list(LIB_STATUT)[:4], format_func=LIB_STATUT.get, key=ks,
                     label_visibility="collapsed", on_change=maj, args=(i, "Statut jour", ks))
            ka = f"lr-act-{k}-{i}-{v}"
            c3.text_input("Activité", value=as_text(r["Activité"]), key=ka, label_visibility="collapsed",
                          placeholder="activité", on_change=maj, args=(i, "Activité", ka))
            ctl = as_text(r["Contrôle"])
            if ctl.startswith("⛔") or ctl.startswith("⚠️"):
                c4.markdown(ctl[:2], help=ctl[2:].strip())
            elif statut:
                u, m = r["Heures / km"], r["Montant (F)"]
                lignes = ([f"<b>{_g(u)} {unite}</b>"] if pd.notna(u) and u else []) + \
                         ([f"<span>{fmt_montant(m)} F</span>"] if pd.notna(m) and m else [])
                if lignes:
                    c4.markdown(f'<div class="pwc-engin">{"<br>".join(lignes)}</div>', unsafe_allow_html=True)


def _enregistrer_jour(ctx, jour: date, ch: str, calc: list[dict], j: pd.DataFrame):
    store = ctx.get_store()
    nouveaux, changes = [], {}
    deja = {i: r for i, r in zip(j["ID_Activite"], j.to_dict("records"))}
    cols = ["Statut jour", "Conducteur", "Activité", "Compteur début", "Compteur fin", "Heures de marche", "Voyages",
            "Charge transportée", "Carburant servi (L)", "Chantier imputé", "Difficultés", "Observations",
            "Utilisation", "Unité compteur", "Conso théorique (L)", "Coût carburant théorique (F)", "Unité tarif",
            "Quantité facturable", "Tarif (F)", "Montant facturable (F)", "Statut facturation", "Alertes"]
    for l in calc:
        val = {c: ("" if l.get(c) is None or (isinstance(l.get(c), float) and l.get(c) != l.get(c)) else l.get(c))
               for c in cols}
        val["Chantier imputé"] = as_text(val["Chantier imputé"]) or ch
        idx = as_text(l.get("ID_Activite"))
        if idx and idx in deja:
            if as_text(deja[idx].get("N° état")):  # déjà facturée : montant figé
                for c in ("Quantité facturable", "Tarif (F)", "Montant facturable (F)", "Statut facturation",
                          "Chantier imputé"):
                    val.pop(c, None)
            changes[idx] = {**val, "Modifié le": maintenant()}
        else:
            nouveaux.append({"ID_Activite": nouvel_id(10), "Date": jour.isoformat(), "Chantier": ch,
                             "Code_Parc": l["Code_Parc"], "Catégorie": as_text(parc(ctx).set_index("Code_Parc")
                                                                                .get("Catégorie", {})
                                                                                .get(l["Code_Parc"], "")),
                             **val, "Source": "Saisie", "Saisi par": ctx.user.get("Nom", ""),
                             "Créé le": maintenant()})
    with st.spinner("Enregistrement…"):
        if nouveaux:
            store.append("LOG_JOURNAL", nouveaux)
        if changes:
            store.update_many("LOG_JOURNAL", "ID_Activite", changes)
        ctx.refresh(False)


def _saisie_ia(ctx, k: str, ch: str, pc: pd.DataFrame, base: pd.DataFrame):
    with st.expander("🤖 Remplir avec l'IA (photo de la fiche de pointage, dictée ou texte)"):
        mode = st.segmented_control("Source", ["📷 Fiche (photo, PDF, Excel)", "✍️ Texte ou dictée"],
                                    default="📷 Fiche (photo, PDF, Excel)", key=f"log-iam-{k}",
                                    label_visibility="collapsed")
        parc_l = pc.loc[pc["actif"].astype(bool), ["Code_Parc", "Catégorie", "Immatriculation", "Marque / Modèle",
                                                   "Unité"]].rename(columns={"Unité": "Unité compteur"}) \
            .to_dict("records")
        res = None
        if mode == "✍️ Texte ou dictée":
            txt = st.text_area("Décrivez la journée (utilisez le micro du clavier pour dicter)", key=f"log-iat-{k}",
                               placeholder="Ex. : PELL01 avec Koné, terrassement plateforme, compteur 4520 à 4528. "
                                           "BE1003 6 voyages de latérite, 125 430 à 125 610 km. BULL03 en panne "
                                           "(flexible hydraulique).")
            if st.button("Remplir le tableau", key=f"log-iago-{k}", disabled=not txt.strip()):
                with st.spinner("L'IA lit votre texte…"):
                    try:
                        res = ia.saisie_journal(txt, parc_l, base.to_dict("records"), ch)
                    except ia.IAErreur as e:
                        st.error(str(e))
        else:
            f = st.file_uploader("Fiche de pointage / rapport de dispatching", key=f"log-iaf-{k}",
                                 type=["jpg", "jpeg", "png", "pdf", "xlsx", "xls", "csv"])
            if f and st.button("Lire la fiche", key=f"log-iaff-{k}"):
                with st.spinner("L'IA lit la fiche…"):
                    try:
                        res = ia.lire_pointage(f.name, f.getvalue(), parc_l, ch)
                    except ia.IAErreur as e:
                        st.error(str(e))
        if res is not None:
            precedent = st.session_state.get(f"log-ia-{k}") or {"lignes": []}
            st.session_state[f"log-ia-{k}"] = {"lignes": (precedent.get("lignes") or []) + (res.get("lignes") or [])}
            st.session_state[f"logs-v-{k}"] = st.session_state.get(f"logs-v-{k}", 0) + 1
            if as_text(res.get("remarques")):
                st.session_state["log-msg"] = f"Remarque de l'IA : {as_text(res['remarques'])}"
            st.rerun()
        if st.button("Repartir de la saisie enregistrée (annule les modifications non enregistrées)",
                     key=f"log-iax-{k}"):
            for c in (f"logs-{k}", f"log-ia-{k}", f"log-inconnus-{k}"):
                st.session_state.pop(c, None)
            st.session_state[f"logs-v-{k}"] = st.session_state.get(f"logs-v-{k}", 0) + 1
            st.rerun()


# =========================================================================== 2. compte rendu journalier
def _donnees_jour(ctx, jour: date, chs_sel: list[str] | None = None) -> dict:
    p = params(ctx)
    pc = parc(ctx).set_index("Code_Parc")
    j = journal(ctx)
    a = j.loc[j["d"] == pd.Timestamp(jour)]
    if chs_sel:
        a = a.loc[a["Chantier"].isin(chs_sel)]
    a = a.assign(Équipement=a["Code_Parc"].map(_attr(ctx, "Équipement")).fillna(""),
                 Unite=a["Code_Parc"].map(_attr(ctx, "Unité")).fillna(""))
    a["Utilisation txt"] = [f"{u:,.1f}".replace(",", " ").replace(".", ",").replace(",0", "") + f" {un}"
                            if u == u and u is not None else "" for u, un in zip(a["Utilisation"], a["Unite"])]
    noms = _chantiers(ctx)
    h = a.loc[a["Unite"] == "h", "Utilisation"].sum()
    km = a.loc[a["Unite"] == "km", "Utilisation"].sum()
    ind = {"Équipements saisis": len(a), "En activité": int((a["Statut jour"] == ACTIF).sum()),
           "À disposition": int((a["Statut jour"] == "À disposition").sum()),
           "En panne / garage": int(a["Statut jour"].isin(INDISPO).sum()),
           "Heures engins": f"{h:,.1f}".replace(",", " ").replace(".", ","),
           "Km parcourus": f"{km:,.0f}".replace(",", " "),
           "Carburant théorique (L)": f"{a['Conso théorique (L)'].sum():,.0f}".replace(",", " "),
           "Coût carburant théorique (F)": fmt_montant(a["Coût carburant théorique (F)"].sum()),
           "Montant imputé (F)": fmt_montant(a["Montant facturable (F)"].sum())}
    fact = (a.loc[a["Montant facturable (F)"] > 0].groupby("Chantier imputé")
            .agg(Prestations=("ID_Activite", "size"), Montant=("Montant facturable (F)", "sum")).reset_index())
    fact = [{"Chantier": noms.get(c, c), "Prestations": int(n), "Montant": m}
            for c, n, m in zip(fact["Chantier imputé"], fact["Prestations"], fact["Montant"])]
    alertes = [f"{c} : {t}" for c, t in zip(a["Code_Parc"], a["Alertes"].map(as_text)) if t]
    # carburant servi ce jour (magasin + saisie) comparé au théorique de la journée
    reel = _pleins(ctx, jour, jour)
    for code, litres in reel.groupby("Code_Parc")["Litres"].sum().items():
        th = a.loc[a["Code_Parc"] == code, "Conso théorique (L)"].sum()
        if th and abs(litres - th) / th * 100 > p["ecart"] * 2:
            alertes.append(f"{code} : {litres:g} L servis ce jour pour {th:g} L théoriques (à suivre sur le plein "
                           "suivant)")
    lignes = []
    for r in a.sort_values(["Chantier", "Code_Parc"]).to_dict("records"):
        lignes.append({**{k: r.get(k) for k in ("Code_Parc", "Équipement", "Conducteur", "Statut jour",
                                                "Compteur début", "Compteur fin", "Utilisation txt", "Utilisation",
                                                "Conso théorique (L)", "Montant facturable (F)", "Activité",
                                                "Difficultés", "Observations")},
                       "Unité": r.get("Unite"), "Chantier": noms.get(r["Chantier"], r["Chantier"])})
    return {"date": jour.isoformat(), "chantiers": [noms.get(c, c) for c in sorted(set(a["Chantier"]))],
            "indicateurs": ind, "facturation": fact, "alertes": alertes, "engins": lignes}


def _vue_rapport(ctx):
    role = ctx.user.get("Rôle")
    c1, c2 = st.columns([1, 2])
    jour = c1.date_input("Journée", value=date.today(), max_value=date.today(), format="DD/MM/YYYY", key="logr-jour")
    j = journal(ctx)
    noms = _chantiers(ctx)
    du_jour = sorted(set(j.loc[j["d"] == pd.Timestamp(jour), "Chantier"]))
    sel = c2.multiselect("Chantiers", du_jour, default=du_jour, format_func=lambda c: noms.get(c, c),
                         key=f"logr-ch-{jour}")
    d = _donnees_jour(ctx, jour, sel or None)
    if not d["engins"]:
        st.info("Aucune activité saisie pour cette journée.")
    else:
        cols = st.columns(5)
        for i, (lab, val) in enumerate(list(d["indicateurs"].items())[:10]):
            cols[i % 5].metric(lab, val)
        with st.expander(f"Équipements du jour ({len(d['engins'])})"):
            st.dataframe(pd.DataFrame(d["engins"]), hide_index=True, width="stretch")
        if d["alertes"]:
            with st.expander(f"⚠️ Anomalies ({len(d['alertes'])})"):
                for a in d["alertes"]:
                    st.markdown(f"- {a}")
    k = f"logr-{jour}-{'-'.join(sel)}"
    peut = role in ROLES_LOG
    if peut:
        notes = st.text_area("Notes du jour (texte ou dictée avec le micro du clavier)", key=f"{k}-notes",
                             placeholder="Ex. : retard de livraison de latérite sur Gagnoa, pelle PELL02 immobilisée "
                                         "l'après-midi, prévoir la niveleuse demain sur la voie 3…")
        if ia.disponible() and st.button("✨ Rédiger le compte rendu avec l'IA", key=f"{k}-ia",
                                         disabled=not d["engins"] and not notes.strip()):
            with st.spinner("Rédaction du compte rendu…"):
                try:
                    st.session_state[f"{k}-txt"] = ia.rapport_journalier(d, notes)
                except ia.IAErreur as e:
                    st.error(str(e))
        txt = st.text_area("Compte rendu (modifiable)", key=f"{k}-txt", height=380,
                           placeholder="Rédigez le compte rendu, ou laissez l'IA le proposer.")
        if st.button("💾 Enregistrer le compte rendu et générer le PDF", type="primary", key=f"{k}-go",
                     disabled=not txt.strip()):
            rap = {"ID_Rapport": nouvel_id(10), "Date": jour.isoformat(), "Chantiers": ", ".join(d["chantiers"]),
                   "Compte rendu": txt.strip(), "Notes du gestionnaire": notes.strip(),
                   "Données": json.dumps(d, ensure_ascii=False, default=str)[:45000],
                   "Établi par": ctx.user.get("Nom", ""), "Créé le": maintenant(), "ID Drive": ""}
            pdf_b = _pdf_rapport(params(ctx)["brut"], rap)
            try:
                import documents
                if documents.configure():
                    rap["ID Drive"] = documents.envoyer(f"CR_Logistique_{jour:%Y%m%d}.pdf", pdf_b, "application/pdf",
                                                        "Logistique", f"Compte rendu logistique du {jour:%d/%m/%Y}")[0]
            except Exception:  # archivage Drive facultatif
                pass
            ctx.get_store().append("LOG_RAPPORTS", [rap])
            ctx.refresh(False)
            st.session_state["logr-msg"] = (rap["ID_Rapport"], f"Compte rendu du {jour:%d/%m/%Y} enregistré.")
            st.rerun()
    elif not d["engins"]:
        return
    msg = st.session_state.get("logr-msg")
    if msg:
        st.success(msg[1])
    _historique_rapports(ctx)


COULEURS_STATUT = {"En activité": "#0aac23", "À disposition": "#fbb315", "Au garage": "#f18a59",
                   "En panne": "#dc3c3d", "Non affecté": "#a3a29c"}


def graphes_jour(d: dict) -> list[bytes]:
    """Graphiques du compte rendu journalier (images pour le PDF)."""
    import graphes_export as GX
    e = pd.DataFrame(d.get("engins") or [])
    if not len(e):
        return []
    out = []
    stt = e.groupby("Statut jour").size().reset_index(name="Équipements")
    out.append(GX.png_repartition(stt, "Statut jour", "Équipements", "Statut des équipements du jour",
                                  couleurs=COULEURS_STATUT))
    e["Lib"] = e["Code_Parc"].astype(str)
    if "Utilisation" in e and "Unité" in e:
        e["Utilisation"] = pd.to_numeric(e["Utilisation"], errors="coerce").fillna(0)
        h = e.loc[(e["Unité"] == "h") & (e["Utilisation"] > 0)]
        if len(h):
            out.append(GX.png_barres(h, "Lib", "Utilisation", "Heures de travail par engin", "h", top=15))
        k = e.loc[(e["Unité"] == "km") & (e["Utilisation"] > 0)]
        if len(k):
            out.append(GX.png_barres(k, "Lib", "Utilisation", "Kilomètres parcourus par camion", "km", top=15,
                                     couleur=GX.SERIES[2]))
    e["Conso théorique (L)"] = pd.to_numeric(e["Conso théorique (L)"], errors="coerce").fillna(0)
    if e["Conso théorique (L)"].sum():
        out.append(GX.png_barres(e, "Lib", "Conso théorique (L)", "Carburant théorique par équipement", "L", top=15,
                                 couleur=GX.SERIES[1]))
    f = pd.DataFrame(d.get("facturation") or [])
    if len(f) > 1:
        out.append(GX.png_barres(f, "Chantier", "Montant", "Prestations imputées par chantier", "F",
                                 couleur=GX.SERIES[6]))
    return out


def _pdf_rapport(param: dict, rap: dict) -> bytes:
    """PDF du compte rendu (fabriqué au clic : n'utilise que des données déjà préparées)."""
    import pdf
    try:
        d = json.loads(as_text(rap.get("Données")) or "{}")
    except ValueError:
        d = {}
    return pdf.build_rapport_log_pdf(rap, d.get("engins", []), d.get("indicateurs", {}), d.get("facturation", []),
                                     d.get("alertes", []), param, graphes=graphes_jour(d))


def _historique_rapports(ctx):
    r = ctx.load("LOG_RAPPORTS")
    if not len(r):
        return
    st.markdown("##### Comptes rendus enregistrés")
    r = r.assign(_d=r["Date"].map(to_date)).sort_values(["_d", "Créé le"], ascending=False)
    opts = r["ID_Rapport"].map(as_text).tolist()
    lab = {i: f"{fmt_date(d)} · {as_text(c) or '—'} · {as_text(n)}" for i, d, c, n in
           zip(opts, r["Date"], r["Chantiers"], r["Établi par"])}
    defaut = (st.session_state.get("logr-msg") or (None,))[0]
    i = st.selectbox("Ouvrir un compte rendu", opts, format_func=lab.get, key="logr-hist",
                     index=opts.index(defaut) if defaut in opts else 0)
    rap = r.loc[r["ID_Rapport"].map(as_text) == i].iloc[0].to_dict()
    with st.expander("Lire le compte rendu"):
        st.text(as_text(rap.get("Compte rendu")))
    param = params(ctx)["brut"]
    st.download_button("📄 Télécharger / imprimer le PDF", lambda rap=rap: _pdf_rapport(param, rap),
                       file_name=f"CR_Logistique_{as_text(rap.get('Date'))[:10]}.pdf", mime="application/pdf",
                       key=f"logr-pdf-{i}")


# =========================================================================== 3. carburant
def _pleins(ctx, du: date, au: date) -> pd.DataFrame:
    """Carburant réellement servi par engin : sorties du magasin (avec code parc) + saisies hors magasin."""
    import magasin
    from stats_stock import _est_carburant
    codes = set(parc(ctx)["Code_Parc"])
    m = magasin.mouvements(ctx)
    out = []
    if len(m):
        art = ctx.load("ARTICLES")
        fam = dict(zip(art["Code Article"].map(as_text), art["Famille"].map(as_text)))
        x = m.loc[(m["q"] < 0) & m["d"].between(pd.Timestamp(du), pd.Timestamp(au))]
        x = x.loc[x["Code_Parc"].map(lambda c: as_text(c).upper()).isin(codes)]
        x = x.loc[[_est_carburant(d, fam.get(as_text(c), "")) and "HUILE" not in as_text(d).upper()
                   for d, c in zip(x["Désignation"], x["Code Article"])]]
        for r in x.to_dict("records"):
            out.append({"Code_Parc": as_text(r["Code_Parc"]).upper(), "d": r["d"], "Litres": abs(r["q"]),
                        "Source": f"Magasin {as_text(r['Magasin'])}", "Valeur": to_num(r.get("Valeur unitaire"))})
    j = journal(ctx)
    y = j.loc[j["Carburant servi (L)"].fillna(0).gt(0) & j["d"].between(pd.Timestamp(du), pd.Timestamp(au))]
    for r in y.to_dict("records"):
        out.append({"Code_Parc": r["Code_Parc"], "d": r["d"], "Litres": r["Carburant servi (L)"],
                    "Source": "Saisie (hors magasin)", "Valeur": 0.0})
    return pd.DataFrame(out, columns=["Code_Parc", "d", "Litres", "Source", "Valeur"])


def _periode(cle: str, defaut_jours: int = 30) -> tuple[date, date]:
    c1, c2 = st.columns(2)
    du = c1.date_input("Du", value=date.today() - timedelta(days=defaut_jours), format="DD/MM/YYYY", key=f"{cle}-du")
    au = c2.date_input("Au", value=date.today(), format="DD/MM/YYYY", key=f"{cle}-au")
    return du, au


def bilan_carburant(ctx, du: date, au: date) -> pd.DataFrame:
    """Par engin : utilisation, carburant théorique, réel servi, écart, consommation réelle observée."""
    p = params(ctx)
    pc = parc(ctx).set_index("Code_Parc")
    j = journal(ctx)
    a = j.loc[j["d"].between(pd.Timestamp(du), pd.Timestamp(au))]
    th = a.groupby("Code_Parc").agg(Utilisation=("Utilisation", "sum"), Théorique=("Conso théorique (L)", "sum"),
                                    Jours=("ID_Activite", "size"))
    pl = _pleins(ctx, du, au)
    reel = pl.groupby("Code_Parc").agg(Réel=("Litres", "sum"), Pleins=("Litres", "size"))
    b = th.join(reel, how="outer").fillna(0).reset_index().rename(columns={"index": "Code_Parc"})
    if not len(b):
        return b
    b["Équipement"] = b["Code_Parc"].map(_attr(ctx, "Équipement")).fillna("")
    b["Unité"] = b["Code_Parc"].map(_attr(ctx, "Unité")).fillna("")
    b["Conso théorique"] = b["Code_Parc"].map(_attr(ctx, "Conso eff")).fillna(0)
    b["Écart (L)"] = [r - t if r and t else None for r, t in zip(b["Réel"], b["Théorique"])]
    b["Écart %"] = [round((r - t) / t * 100, 1) if r and t else None for r, t in zip(b["Réel"], b["Théorique"])]
    b["Conso réelle observée"] = [round(r / u * (100 if un == "km" else 1), 1) if u and r and pl_ >= 2 else None
                                  for r, u, un, pl_ in zip(b["Réel"], b["Utilisation"], b["Unité"], b["Pleins"])]
    b["Coût réel (F)"] = (b["Réel"] * p["gasoil"]).round()

    def verdict(r):
        if not r["Réel"] or not r["Théorique"]:
            return "Données insuffisantes"
        e = r["Écart %"]
        return ("🔴 Surconsommation" if e > p["ecart"] else "🟠 Sous-consommation (plein non saisi ?)"
                if e < -p["ecart"] else "🟢 Conforme")
    b["Verdict"] = b.apply(verdict, axis=1)
    return b.sort_values(["Écart %", "Théorique"], ascending=False, na_position="last")


def _vue_carburant(ctx):
    p = params(ctx)
    du, au = _periode("logc", 30)
    b = bilan_carburant(ctx, du, au)
    import remontees
    if not len(b):
        st.info("Pas encore de données sur la période (activité saisie ou carburant servi avec code parc).")
        remontees.section_gasoil_chantiers(ctx, du, au)
        return
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Carburant théorique", f"{b['Théorique'].sum():,.0f} L".replace(",", " "))
    k2.metric("Carburant servi (réel)", f"{b['Réel'].sum():,.0f} L".replace(",", " "))
    tot_t = b["Théorique"].sum()
    suivis = b.loc[b["Réel"] > 0]  # écart calculé sur les engins dont le carburant réel est connu
    t_s = suivis["Théorique"].sum()
    k3.metric("Écart (engins suivis)", f"{(suivis['Réel'].sum() - t_s) / t_s * 100:+.1f} %".replace(".", ",") if t_s else "–",
              help=f"Sur les {len(suivis)} engin(s) dont les pleins sont saisis avec leur code parc")
    k4.metric("Engins en surconsommation", int(b["Verdict"].str.startswith("🔴").sum()))
    st.caption(f"Réel = sorties de carburant du magasin saisies avec le code de l'engin, plus les pleins saisis hors "
               f"magasin. Tolérance : ±{p['ecart']:g} %. Comparaison fiable sur une période qui contient au moins "
               "deux pleins (méthode plein à plein).")
    vue = b[["Code_Parc", "Équipement", "Jours", "Utilisation", "Unité", "Théorique", "Réel", "Pleins", "Écart (L)",
             "Écart %", "Conso théorique", "Conso réelle observée", "Coût réel (F)", "Verdict"]]
    st.dataframe(vue, hide_index=True, width="stretch",
                 column_config={"Théorique": st.column_config.NumberColumn("Théorique (L)", format="%.0f"),
                                "Réel": st.column_config.NumberColumn("Réel (L)", format="%.0f"),
                                "Écart (L)": st.column_config.NumberColumn(format="%.0f"),
                                "Utilisation": st.column_config.NumberColumn(format="%.1f"),
                                "Coût réel (F)": st.column_config.NumberColumn(format="%.0f")})
    suivis = b.loc[b["Réel"] > 0]
    if len(suivis):
        cg = pd.concat([suivis.assign(Mesure="Théorique", Litres=suivis["Théorique"]),
                        suivis.assign(Mesure="Réel servi", Litres=suivis["Réel"])])
        graphs.barres_groupees(cg.assign(Engin=cg["Code_Parc"] + " · " + cg["Équipement"].str.slice(0, 26)),
                               "Engin", "Mesure", "Litres", "Carburant théorique et réel servi", "logc-grp",
                               unite="L", ordre_series=["Théorique", "Réel servi"])
    graphs.barres(b.assign(Ecart=b["Écart (L)"]).loc[b["Écart (L)"].fillna(0) > 0], "Code_Parc", "Ecart",
                  "Litres servis au-delà du théorique, par engin", "logc-ecart", infos=["Équipement", "Écart %"],
                  couleur="#dc3c3d", aide="Surconsommation à expliquer (fuite, vol, panne, compteur faux).")
    # détail plein à plein
    code = st.selectbox("Détail plein à plein d'un engin", b["Code_Parc"].tolist(), index=None, key="logc-eng",
                        placeholder="Choisir un engin")
    if code:
        _plein_a_plein(ctx, code, du, au)
    remontees.section_gasoil_chantiers(ctx, du, au)
    if ctx.user.get("Rôle") in ROLES_LOG:
        obs = b.loc[b["Conso réelle observée"].notna()]
        if len(obs):
            with st.expander("Ajuster la consommation théorique sur la consommation réelle observée"):
                st.caption("Pour les engins avec au moins deux pleins sur la période : la consommation réelle "
                           "observée remplace la valeur constructeur (la source est notée dans la fiche de l'engin).")
                choix = st.multiselect("Engins à ajuster", obs["Code_Parc"].tolist(), key="logc-adj",
                                       format_func=lambda c: f"{c} : {obs.set_index('Code_Parc').loc[c, 'Conso théorique']:g}"
                                                             f" → {obs.set_index('Code_Parc').loc[c, 'Conso réelle observée']:g}")
                if st.button("Appliquer", key="logc-adj-go", disabled=not choix):
                    o = obs.set_index("Code_Parc")
                    ctx.get_store().update_many("PARC", "Code_Parc", {
                        c: {"Conso théorique": o.loc[c, "Conso réelle observée"],
                            "Source conso": f"Réel observé du {du:%d/%m/%Y} au {au:%d/%m/%Y} (plein à plein, "
                                            f"{int(o.loc[c, 'Pleins'])} pleins)"} for c in choix})
                    ctx.refresh()
                    st.rerun()


def _plein_a_plein(ctx, code: str, du: date, au: date):
    """Chaque plein est comparé à la consommation théorique depuis le plein précédent."""
    pl = _pleins(ctx, du - timedelta(days=60), au)
    pl = pl.loc[pl["Code_Parc"] == code].sort_values("d")
    j = journal(ctx)
    a = j.loc[j["Code_Parc"] == code]
    if len(pl) < 2:
        st.caption("Il faut au moins deux pleins pour comparer (le premier sert de point de départ).")
        st.dataframe(pl.assign(Date=pl["d"].dt.strftime("%d/%m/%Y"))[["Date", "Litres", "Source"]],
                     hide_index=True)
        return
    rows = []
    prec = None
    for r in pl.to_dict("records"):
        if prec is not None:
            th = a.loc[(a["d"] > prec) & (a["d"] <= r["d"]), "Conso théorique (L)"].sum()
            rows.append({"Du": prec.strftime("%d/%m/%Y"), "Au": r["d"].strftime("%d/%m/%Y"), "Plein (L)": r["Litres"],
                         "Théorique depuis le plein précédent (L)": round(th, 1),
                         "Écart %": round((r["Litres"] - th) / th * 100, 1) if th else None, "Source": r["Source"]})
        prec = r["d"]
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")


# =========================================================================== 4. facturation interne
def _vue_facturation(ctx):
    p = params(ctx)
    role = ctx.user.get("Rôle")
    noms = _chantiers(ctx)
    du, au = _periode("logf", 31)
    j = journal(ctx)
    a = j.loc[j["d"].between(pd.Timestamp(du), pd.Timestamp(au))]
    pc = parc(ctx).set_index("Code_Parc")
    a = a.assign(Équipement=a["Code_Parc"].map(_attr(ctx, "Équipement")).fillna(""))
    afact = a.loc[a["Statut facturation"] == "À facturer"]
    sans = a.loc[a["Statut facturation"] == "Sans tarif"]
    k1, k2, k3 = st.columns(3)
    k1.metric("À facturer", f"{fmt_montant(afact['Montant facturable (F)'].sum())} F")
    k2.metric("Déjà facturé", f"{fmt_montant(a.loc[a['Statut facturation'] == 'Facturé', 'Montant facturable (F)'].sum())} F")
    k3.metric("Prestations sans tarif", len(sans))
    if len(sans):
        st.warning(f"{len(sans)} prestation(s) sans tarif ne sont pas valorisées : renseignez les tarifs dans "
                   "⚙️ Parc & tarifs (administrateur), puis réenregistrez les journées concernées.")
    if len(afact):
        g = (afact.groupby("Chantier imputé").agg(Prestations=("ID_Activite", "size"),
                                                  Montant=("Montant facturable (F)", "sum")).reset_index())
        g["Chantier"] = g["Chantier imputé"].map(lambda c: noms.get(c, c))
        st.dataframe(g[["Chantier", "Prestations", "Montant"]], hide_index=True, width="stretch",
                     column_config={"Montant": st.column_config.NumberColumn("Montant (F)", format="%.0f")})
        if role in ROLES_LOG:
            c1, c2 = st.columns([2, 1])
            ch = c1.selectbox("Établir l'état de facturation pour", g["Chantier imputé"].tolist(),
                              format_func=lambda c: noms.get(c, c), key="logf-ch", index=None,
                              placeholder="Choisir le chantier")
            obs = st.text_input("Observations (facultatif)", key="logf-obs")
            if ch and c2.button("🧾 Établir l'état", type="primary", key="logf-go"):
                _etablir_etat(ctx, ch, du, au, afact.loc[afact["Chantier imputé"] == ch], obs, p)
                st.rerun()
    else:
        st.info("Aucune prestation à facturer sur la période.")
    if st.session_state.get("logf-msg"):
        st.success(st.session_state.pop("logf-msg"))
    _etats(ctx, role, noms)
    with st.expander("Historique détaillé des prestations imputées (période choisie)"):
        chx = st.selectbox("Chantier imputé", sorted(set(a["Chantier imputé"]) - {""}),
                           format_func=lambda c: noms.get(c, c), key="logf-hist", index=None,
                           placeholder="Tous les chantiers")
        h = a.loc[a["Chantier imputé"] == chx] if chx else a
        h = h.loc[h["Montant facturable (F)"].fillna(0) > 0]
        st.dataframe(h.assign(Date=h["d"].dt.strftime("%d/%m/%Y"))[
            ["Date", "Code_Parc", "Équipement", "Statut jour", "Activité", "Quantité facturable", "Unité tarif",
             "Tarif (F)", "Montant facturable (F)", "Statut facturation", "N° état"]], hide_index=True,
            width="stretch")


def _etablir_etat(ctx, ch: str, du: date, au: date, lignes: pd.DataFrame, obs: str, p: dict):
    store = ctx.get_store()
    etats = ctx.load("LOG_ETATS")
    pref = f"{p['prefixe']}{date.today().year}-"
    nums = [int(m.group(1)) for n in etats["N° état"].map(as_text) if (m := re.fullmatch(re.escape(pref) + r"(\d+)", n))]
    numero = f"{pref}{max(nums, default=0) + 1:04d}"
    montant = float(lignes["Montant facturable (F)"].sum())
    with st.spinner("Établissement de l'état…"):
        store.append("LOG_ETATS", [{"N° état": numero, "Date état": date.today().isoformat(), "Chantier imputé": ch,
                                    "Période du": du.isoformat(), "Période au": au.isoformat(),
                                    "Nb prestations": len(lignes), "Montant (F)": montant,
                                    "Établi par": ctx.user.get("Nom", ""), "Statut": "Établi", "Observations": obs,
                                    "Créé le": maintenant()}])
        store.update_many("LOG_JOURNAL", "ID_Activite", {i: {"Statut facturation": "Facturé", "N° état": numero}
                                                         for i in lignes["ID_Activite"]})
        ctx.refresh(False)
    st.session_state["logf-msg"] = f"État {numero} établi : {len(lignes)} prestation(s), {fmt_montant(montant)} F."
    st.session_state["logf-etat"] = numero


def _lignes_etat(ctx, etat: dict) -> list[dict]:
    j = journal(ctx)
    l = j.loc[j["N° état"] == as_text(etat["N° état"])].sort_values(["d", "Code_Parc"])
    return l.assign(Équipement=l["Code_Parc"].map(_attr(ctx, "Équipement")).fillna("")).drop(columns=["d"]) \
        .to_dict("records")


def _pdf_etat(param: dict, etat: dict, lignes: list[dict], nom_ch: str) -> bytes:
    import graphes_export as GX
    import pdf
    g = []
    df = pd.DataFrame(lignes)
    if len(df):
        df["Montant facturable (F)"] = pd.to_numeric(df["Montant facturable (F)"], errors="coerce").fillna(0)
        df["Lib"] = df["Code_Parc"].astype(str) + " · " + df["Équipement"].astype(str).str.slice(0, 26)
        g.append(GX.png_barres(df, "Lib", "Montant facturable (F)", "Montant imputé par équipement", "F", top=12,
                               largeur_cm=24))
    return pdf.build_etat_log_pdf(etat, lignes, param, nom_ch, graphes=g)


def _etats(ctx, role, noms):
    e = ctx.load("LOG_ETATS")
    if not len(e):
        return
    st.markdown("##### États de facturation")
    e = e.sort_values("Créé le", ascending=False)
    vue = e.assign(Chantier=e["Chantier imputé"].map(lambda c: noms.get(as_text(c), as_text(c))),
                   Période=[f"{fmt_date(a)} – {fmt_date(b)}" for a, b in zip(e["Période du"], e["Période au"])])
    st.dataframe(vue[["N° état", "Date état", "Chantier", "Période", "Nb prestations", "Montant (F)", "Statut",
                      "Établi par"]], hide_index=True, width="stretch",
                 column_config={"Montant (F)": st.column_config.NumberColumn(format="%.0f")})
    opts = e["N° état"].map(as_text).tolist()
    defaut = st.session_state.get("logf-etat")
    n = st.selectbox("Ouvrir un état", opts, key="logf-sel", index=opts.index(defaut) if defaut in opts else 0)
    etat = e.loc[e["N° état"].map(as_text) == n].iloc[0].to_dict()
    c1, c2 = st.columns(2)
    param, lignes_e, nom_e = params(ctx)["brut"], _lignes_etat(ctx, etat), _nom_ch(ctx, etat.get("Chantier imputé"))
    c1.download_button("📄 Télécharger / imprimer l'état",
                       lambda: _pdf_etat(param, etat, lignes_e, nom_e),
                       file_name=f"{n}.pdf", mime="application/pdf", key=f"logf-pdf-{n}")
    if role in ROLES_ADMIN and as_text(etat.get("Statut")) != "Annulé":
        if c2.button("Annuler cet état (les prestations redeviennent à facturer)", key=f"logf-ann-{n}"):
            store = ctx.get_store()
            j = journal(ctx)
            ids = j.loc[j["N° état"] == n, "ID_Activite"].tolist()
            store.update("LOG_ETATS", "N° état", n, {"Statut": "Annulé"})
            if ids:
                store.update_many("LOG_JOURNAL", "ID_Activite", {i: {"Statut facturation": "À facturer",
                                                                     "N° état": ""} for i in ids})
            ctx.refresh(False)
            st.rerun()


# =========================================================================== 5. tableau de bord
def _donnees_periode(ctx, du: date, au: date, chs: list[str], fam: list[str]) -> dict | None:
    """Activité, carburant et rentabilité sur une période (écran et rapport de période)."""
    p = params(ctx)
    noms = _chantiers(ctx)
    j = journal(ctx)
    a = j.loc[j["d"].between(pd.Timestamp(du), pd.Timestamp(au))]
    if chs:
        a = a.loc[a["Chantier"].isin(chs)]
    a = a.assign(Famille=a["Code_Parc"].map(_attr(ctx, "Famille eff")).fillna(""),
                 Unite=a["Code_Parc"].map(_attr(ctx, "Unité")).fillna(""),
                 Catégorie=a["Code_Parc"].map(_attr(ctx, "Catégorie")).fillna(""),
                 Équipement=a["Code_Parc"].map(_attr(ctx, "Équipement")).fillna(""))
    if fam:
        a = a.loc[a["Famille"].isin(fam)]
    if not len(a):
        return None
    a = a.assign(Mois=a["d"].dt.strftime("%Y-%m"), ChantierN=a["Chantier"].map(lambda c: noms.get(c, c)),
                 ImputéN=a["Chantier imputé"].map(lambda c: noms.get(c, c) or "—"),
                 Lib=a["Code_Parc"] + " · " + a["Équipement"].str.slice(0, 28))
    b = bilan_carburant(ctx, du, au)
    b = b.loc[b["Code_Parc"].isin(set(a["Code_Parc"]))] if len(b) else b
    cf = _attr(ctx, "Coût fixe eff")
    r = (a.groupby(["Code_Parc", "Lib"]).agg(Jours=("ID_Activite", "size"),
                                              Activité=("Statut jour", lambda s: int((s == ACTIF).sum())),
                                              Affectés=("Statut jour", lambda s: int((s != "Non affecté").sum())),
                                              Utilisation=("Utilisation", "sum"),
                                              Théorique=("Conso théorique (L)", "sum"),
                                              Recettes=("Montant facturable (F)", "sum")).reset_index())
    reel = b.set_index("Code_Parc")["Réel"] if len(b) else pd.Series(dtype=float)
    r["Carburant réel (L)"] = r["Code_Parc"].map(lambda c: float(reel.get(c, 0.0)))
    r["Coût carburant (F)"] = [round((re_ if re_ else th) * p["gasoil"]) for re_, th in
                               zip(r["Carburant réel (L)"], r["Théorique"])]
    r["Coût fixe (F)"] = [round(n * to_num(cf.get(c, 0))) for c, n in zip(r["Code_Parc"], r["Affectés"])]
    r["Marge (F)"] = r["Recettes"] - r["Coût carburant (F)"] - r["Coût fixe (F)"]
    r["Taux d'utilisation"] = [x / n if n else 0 for x, n in zip(r["Activité"], r["Affectés"])]
    r["Unité"] = r["Code_Parc"].map(_attr(ctx, "Unité")).fillna("")
    return {"a": a, "b": b, "r": r, "p": p}


def _vue_tableau(ctx):
    import remontees
    noms = _chantiers(ctx)
    j = journal(ctx)
    if not len(j):
        st.info("Pas encore d'activité d'engins saisie (Saisie du jour ou journal de chantier importé).")
        remontees.section_sorties(ctx, date.today() - timedelta(days=90), date.today(), None, "logt-sv")
        return
    dmax = max(j["d"].max().date(), date.today())
    dmin = min(j["d"].min().date(), dmax - timedelta(days=1))  # un curseur exige deux bornes différentes
    c1, c2, c3 = st.columns([2, 1, 1])
    per = c1.slider("Période", min_value=dmin, max_value=dmax, value=(max(dmin, dmax - timedelta(days=90)), dmax),
                    step=timedelta(days=1), format="DD/MM/YYYY", key="logt-per")
    chs = c2.multiselect("Chantiers", sorted(set(j["Chantier"]) - {""}), format_func=lambda c: noms.get(c, c),
                         key="logt-ch", placeholder="Tous")
    pc = parc(ctx)
    fams = sorted(set(pc["Famille eff"]) - {""}) if len(pc) else []
    fam = c3.multiselect("Famille", fams, key="logt-fam", placeholder="Toutes")
    D = _donnees_periode(ctx, per[0], per[1], chs, fam)
    if D is None:
        st.info("Aucune donnée pour ces filtres.")
        return
    a, b, r, p = D["a"], D["b"], D["r"], D["p"]
    saisis = a.loc[a["Statut jour"] != "Non affecté"]
    act = a.loc[a["Statut jour"] == ACTIF]
    par_mois = a.groupby("Mois")
    graphs.section("Indicateurs", f"Du {per[0]:%d/%m/%Y} au {per[1]:%d/%m/%Y}")
    graphs.kpis(mois_en_cours=per[1] >= date.today().replace(day=1) and date.today().day < 28, items=[
        {"label": "Équipements mobilisés", "valeur": f"{act['Code_Parc'].nunique()}",
         "serie": act.groupby("Mois")["Code_Parc"].nunique().sort_index().tolist()},
        {"label": "Heures engins", "valeur": f"{fmt_montant(a.loc[a['Unite'] == 'h', 'Utilisation'].sum())} h",
         "serie": a.loc[a["Unite"] == "h"].groupby("Mois")["Utilisation"].sum().sort_index().tolist()},
        {"label": "Km parcourus", "valeur": f"{fmt_montant(a.loc[a['Unite'] == 'km', 'Utilisation'].sum())} km",
         "serie": a.loc[a["Unite"] == "km"].groupby("Mois")["Utilisation"].sum().sort_index().tolist()},
        {"label": "Taux d'utilisation", "valeur": f"{len(act) / len(saisis):.0%}" if len(saisis) else "–",
         "aide": "Jours en activité / jours où l'équipement est affecté"},
        {"label": "Carburant théorique", "valeur": f"{fmt_montant(a['Conso théorique (L)'].sum())} L",
         "serie": par_mois["Conso théorique (L)"].sum().sort_index().tolist()},
        {"label": "Carburant réel servi", "valeur": f"{fmt_montant(b['Réel'].sum() if len(b) else 0)} L"},
        {"label": "Prestations imputées", "valeur": f"{fmt_montant(a['Montant facturable (F)'].sum())} F",
         "serie": par_mois["Montant facturable (F)"].sum().sort_index().tolist()},
        {"label": "Disponibilité du parc", "valeur": f"{1 - a['Statut jour'].isin(INDISPO).sum() / len(saisis):.0%}"
         if len(saisis) else "–", "aide": "1 − jours en panne ou au garage / jours affectés"}])
    graphs.repartition(a.groupby("Statut jour").size().reset_index(name="Jours"), "Statut jour", "Jours",
                       "Jours-équipement par statut", "logt-stt", ordre=STATUTS, couleurs=COULEURS_STATUT)

    graphs.section("Par chantier")
    graphs.empile_mois(a.loc[a["Montant facturable (F)"].fillna(0) > 0], "Mois", "ImputéN", "Montant facturable (F)",
                       "Prestations imputées par mois et par chantier", "logt-mois", unite="F")
    c1, c2 = st.columns(2)
    with c1:
        hc = a.loc[a["Unite"] == "h"].groupby("ChantierN", as_index=False)["Utilisation"].sum()
        graphs.barres(hc.rename(columns={"ChantierN": "Chantier", "Utilisation": "Heures"}), "Chantier", "Heures",
                      "Heures engins par chantier", "logt-h-ch", unite="h", fmt=",.1f")
    with c2:
        cc = a.groupby("ChantierN", as_index=False)["Conso théorique (L)"].sum()
        graphs.barres(cc.rename(columns={"ChantierN": "Chantier", "Conso théorique (L)": "Litres"}), "Chantier",
                      "Litres", "Carburant théorique par chantier", "logt-c-ch", unite="L", couleur=graphs.SERIES[1])
    graphs.lignes(a.groupby(["Mois", "ChantierN"], as_index=False)["Conso théorique (L)"].sum()
                  .rename(columns={"ChantierN": "Chantier", "Conso théorique (L)": "Litres"}), "Mois", "Chantier",
                  "Litres", "Évolution du carburant théorique par chantier", "logt-c-evo", unite="L")

    graphs.section("Par équipement")
    c1, c2 = st.columns(2)
    with c1:
        graphs.barres(r.rename(columns={"Lib": "Équipement", "Utilisation": "Heures"})
                      .loc[(r["Unité"] == "h") & (r["Utilisation"] > 0)], "Équipement", "Heures",
                      "Heures de travail par engin", "logt-u-eq", unite="h", fmt=",.1f")
    with c2:
        graphs.barres(r.rename(columns={"Lib": "Équipement", "Utilisation": "Km"})
                      .loc[(r["Unité"] == "km") & (r["Utilisation"] > 0)], "Équipement", "Km",
                      "Kilomètres par camion et véhicule", "logt-km-eq", unite="km", couleur=graphs.SERIES[2])
    c1, c2 = st.columns(2)
    with c1:
        graphs.barres(r.rename(columns={"Lib": "Équipement", "Recettes": "Montant"}).loc[r["Recettes"] > 0],
                      "Équipement", "Montant", "Prestations imputées par équipement", "logt-rec-eq", unite="F",
                      couleur=graphs.SERIES[6])
    with c2:
        graphs.jauge_barres(r.rename(columns={"Lib": "Équipement"}).sort_values("Taux d'utilisation"), "Équipement",
                            "Taux d'utilisation", "Taux d'utilisation (les 15 plus faibles)", "logt-tu-eq", plus_faibles=True)
    cg = pd.concat([r.assign(Mesure="Théorique", Litres=r["Théorique"]),
                    r.assign(Mesure="Réel servi", Litres=r["Carburant réel (L)"])])
    cg = cg.loc[cg["Code_Parc"].isin(set(r.loc[r["Carburant réel (L)"] > 0, "Code_Parc"]) or set(r["Code_Parc"]))]
    graphs.barres_groupees(cg.rename(columns={"Lib": "Équipement"}), "Équipement", "Mesure", "Litres",
                           "Carburant théorique et réel par équipement", "logt-carb-eq", unite="L",
                           ordre_series=["Théorique", "Réel servi"],
                           aide="Engins dont les pleins sont saisis avec leur code parc (sinon : tous, théorique seul).")
    graphs.barres(r.rename(columns={"Lib": "Équipement"}).sort_values("Marge (F)", ascending=False), "Équipement",
                  "Marge (F)", "Marge par équipement", "logt-marge", unite="F",
                  infos=["Recettes", "Coût carburant (F)", "Coût fixe (F)"],
                  aide=f"Recettes imputées − carburant (réel sinon théorique, {p['gasoil']:g} F/L) − coût fixe par "
                       "jour affecté (⚙️ Parc & tarifs).")
    st.dataframe(r[["Code_Parc", "Lib", "Jours", "Activité", "Utilisation", "Théorique", "Carburant réel (L)",
                    "Coût carburant (F)", "Coût fixe (F)", "Recettes", "Marge (F)", "Taux d'utilisation"]]
                 .rename(columns={"Lib": "Équipement"}).sort_values("Marge (F)", ascending=False), hide_index=True,
                 width="stretch",
                 column_config={**{c: st.column_config.NumberColumn(format="%.0f") for c in
                                   ("Théorique", "Carburant réel (L)", "Coût carburant (F)", "Coût fixe (F)",
                                    "Recettes", "Marge (F)")},
                                "Taux d'utilisation": st.column_config.ProgressColumn(format="percent", min_value=0,
                                                                                      max_value=1)})
    remontees.section_sorties(ctx, per[0], per[1], chs, "logt-sv")
    D["sv"] = remontees.sorties(ctx, per[0], per[1], chs)
    D["jr"] = remontees.par_chantier(ctx, per[0], per[1], chs)
    st.divider()
    param = p["brut"]
    lib = ", ".join(noms.get(c, c) for c in chs) if chs else "tous les chantiers"
    c1, c2 = st.columns(2)
    c1.download_button("📄 Rapport de période (PDF avec graphiques)",
                       lambda: rapport_periode_pdf(D, per, lib, param), type="primary",
                       file_name=f"Rapport_logistique_{per[0]:%Y%m%d}_{per[1]:%Y%m%d}.pdf", mime="application/pdf",
                       key="logt-pdf")
    c2.download_button("📊 Statistiques et graphiques (Excel)", lambda: rapport_periode_excel(D),
                       file_name=f"Logistique_{per[0]:%Y%m%d}_{per[1]:%Y%m%d}.xlsx", key="logt-xls")


def rapport_periode_pdf(D: dict, per, lib: str, param: dict) -> bytes:
    import graphes_export as GX
    import pdf
    a, b, r = D["a"], D["b"], D["r"]
    saisis = a.loc[a["Statut jour"] != "Non affecté"]
    act = a.loc[a["Statut jour"] == ACTIF]
    kpis = [("Équipements mobilisés", str(act["Code_Parc"].nunique())),
            ("Heures engins", f"{fmt_montant(a.loc[a['Unite'] == 'h', 'Utilisation'].sum())} h"),
            ("Km parcourus", f"{fmt_montant(a.loc[a['Unite'] == 'km', 'Utilisation'].sum())} km"),
            ("Taux d'utilisation", f"{len(act) / len(saisis):.0%}" if len(saisis) else "–"),
            ("Carburant théorique", f"{fmt_montant(a['Conso théorique (L)'].sum())} L"),
            ("Carburant réel servi", f"{fmt_montant(b['Réel'].sum() if len(b) else 0)} L"),
            ("Prestations imputées", f"{fmt_montant(a['Montant facturable (F)'].sum())} F"),
            ("Marge des équipements", f"{fmt_montant(r['Marge (F)'].sum())} F")]
    s1 = [GX.png_repartition(a.groupby("Statut jour").size().reset_index(name="Jours"), "Statut jour", "Jours",
                             "Jours-équipement par statut", couleurs=COULEURS_STATUT)]
    m = a.loc[a["Montant facturable (F)"].fillna(0) > 0]
    if len(m):
        s1.append(GX.png_empile(m, "Mois", "ImputéN", "Montant facturable (F)",
                                "Prestations imputées par mois et par chantier", "F"))
    s1.append(GX.png_barres(a.groupby("ChantierN", as_index=False)["Conso théorique (L)"].sum(), "ChantierN",
                            "Conso théorique (L)", "Carburant théorique par chantier", "L", couleur=GX.SERIES[1]))
    s2 = []
    h = r.loc[(r["Unité"] == "h") & (r["Utilisation"] > 0)]
    if len(h):
        s2.append(GX.png_barres(h, "Lib", "Utilisation", "Heures de travail par engin", "h", top=15))
    k = r.loc[(r["Unité"] == "km") & (r["Utilisation"] > 0)]
    if len(k):
        s2.append(GX.png_barres(k, "Lib", "Utilisation", "Kilomètres par camion et véhicule", "km", top=15,
                                couleur=GX.SERIES[2]))
    if r["Recettes"].sum():
        s2.append(GX.png_barres(r.loc[r["Recettes"] > 0], "Lib", "Recettes", "Prestations imputées par équipement", "F",
                                top=15, couleur=GX.SERIES[6]))
    cg = pd.concat([r.assign(Mesure="Théorique", L=r["Théorique"]), r.assign(Mesure="Réel servi",
                                                                             L=r["Carburant réel (L)"])])
    suivis = set(r.loc[r["Carburant réel (L)"] > 0, "Code_Parc"])
    if suivis:
        s2.append(GX.png_groupees(cg.loc[cg["Code_Parc"].isin(suivis)], "Lib", "Mesure", "L",
                                  "Carburant théorique et réel (engins suivis)", "L"))
    s2.append(GX.png_barres(r.assign(M=r["Marge (F)"].clip(lower=0)).loc[lambda x: x["M"] > 0], "Lib", "M",
                            "Marge positive par équipement", "F", top=12, couleur=GX.SERIES[5])
              if (r["Marge (F)"] > 0).any() else GX.png_barres(r, "Lib", "Recettes", "Recettes par équipement", "F"))
    return pdf.build_rapport_graphique("RAPPORT LOGISTIQUE DE PÉRIODE",
                                       f"Du {per[0]:%d/%m/%Y} au {per[1]:%d/%m/%Y} — {lib}", kpis,
                                       [("Activité et chantiers", s1), ("Équipements", s2)], param)


def rapport_periode_excel(D: dict) -> bytes:
    import graphes_export as GX
    a, b, r = D["a"], D["b"], D["r"]
    ch = (a.groupby("ImputéN").agg(Prestations=("ID_Activite", "size"), Montant=("Montant facturable (F)", "sum"),
                                   Carburant_L=("Conso théorique (L)", "sum")).reset_index()
          .rename(columns={"ImputéN": "Chantier"}).sort_values("Montant", ascending=False))
    mo = a.pivot_table(index="Mois", columns="ImputéN", values="Montant facturable (F)", aggfunc="sum",
                       fill_value=0).reset_index()
    eq = r.rename(columns={"Lib": "Équipement"}).drop(columns=["Code_Parc"]).sort_values("Marge (F)", ascending=False)
    f = [{"nom": "Par chantier", "df": ch, "graphe": {"type": "barres", "cat": "Chantier", "vals": ["Montant"],
                                                     "titre": "Prestations imputées par chantier"}},
         {"nom": "Par mois", "df": mo, "graphe": {"type": "empile", "cat": "Mois", "vals": list(mo.columns[1:8]),
                                                 "titre": "Prestations par mois"}},
         {"nom": "Par équipement", "df": eq, "graphe": {"type": "barres", "cat": "Équipement",
                                                       "vals": ["Recettes", "Coût carburant (F)"],
                                                       "titre": "Recettes et carburant par équipement"}}]
    if len(b):
        f.append({"nom": "Carburant", "df": b.drop(columns=["Verdict"], errors="ignore"),
                  "graphe": {"type": "barres", "cat": "Code_Parc", "vals": ["Théorique", "Réel"],
                             "titre": "Carburant théorique et réel"}})
    f.append({"nom": "Activité (détail)", "df": a.drop(columns=["d"]).assign(Date=a["d"].dt.strftime("%Y-%m-%d"))})
    sv, jr = D.get("sv"), D.get("jr")
    if sv is not None and len(sv):
        import remontees
        t = remontees.tableau_sorties_excel(sv)
        g = t.groupby("Code parc", as_index=False)["Km parcourus"].sum()
        f.append({"nom": "Sorties véhicules", "df": t})
        f.append({"nom": "Km par véhicule", "df": g, "graphe": {"type": "barres", "cat": "Code parc",
                                                                "vals": ["Km parcourus"], "titre": "Km par véhicule"}})
    if jr is not None and len(jr):
        f.append({"nom": "Gasoil des chantiers", "df": jr.drop(columns=["Code"]).assign(
            **{"Dernier journal": jr["Dernier journal"].astype(str)}),
                  "graphe": {"type": "barres", "cat": "Chantier", "vals": ["Gasoil consommé (L)"],
                             "titre": "Gasoil consommé (journaux de chantier)"}})
    return GX.excel(f)


# =========================================================================== 6. parc et tarifs
LOG_VERSION = "07/12/2026 — pièces administratives de la flotte (ex-VigieFlotte), horodatage, transferts"


def _vue_parc(ctx):
    admin = ctx.user.get("Rôle") in ROLES_ADMIN
    st.caption(f"Version du module : {LOG_VERSION}")
    t1, t2, t3, t4 = st.tabs(["Parc", "Catégories, consommations et tarifs de base", "Importer le parc",
                              "🔁 Codes officiels"])
    with t1:
        _editer_parc(ctx, admin)
    with t2:
        _editer_categories(ctx, admin)
    with t3:
        _importer_parc(ctx, admin)
    with t4:
        import recodage
        recodage.vue(ctx)


def _code_probable(code: str, connus: dict) -> str:
    """Code du parc logistique qui ressemble à un ancien code (zéro en trop ou en moins, espace, tiret…)."""
    def norm(c):
        m = re.match(r"([A-Z]+)0*(\d+)$", re.sub(r"[^A-Z0-9]", "", c.upper()))
        return f"{m.group(1)}{int(m.group(2))}" if m else c.upper()
    cible = norm(code)
    for c in connus:
        if norm(c) == cible:
            return c
    import difflib
    m = difflib.get_close_matches(code.upper(), list(connus), n=1, cutoff=0.85)
    return m[0] if m else ""


def _anciens_codes(ctx, admin: bool):
    """Codes déjà présents dans l'onglet PARC avant le module (sans catégorie) : doublons probables."""
    p = ctx.load("PARC")
    cat = p["Catégorie"].map(as_text)
    anciens = p.loc[(cat == "") & p["Actif"].map(_actif) & (p["Code_Parc"].map(as_text) != "")]
    try:  # les codes officiels sans catégorie ne sont pas de vieux codes : ils se règlent dans « Codes officiels »
        import recodage
        off = set(recodage.officiels()["Code"].str.strip().str.upper())
    except Exception:  # noqa: BLE001
        off = set()
    est_off = [as_text(c).upper() in off for c in anciens["Code_Parc"]]  # liste : sûr même si le tableau est vide
    n_off = sum(est_off)
    anciens = anciens.loc[[not x for x in est_off]]
    if n_off:
        st.info(f"{n_off} code(s) officiel(s) sont dans le parc sans catégorie : ouvrez l'onglet **Codes officiels** "
                "et appliquez-les — chacun sera fusionné avec la fiche du même engin ou intégré au parc.")
    if not len(anciens):
        return
    connus = {as_text(c).upper(): as_text(d) for c, d, k in zip(p["Code_Parc"], p["Désignation engin"], cat) if k}
    t = pd.DataFrame({"Ancien code": anciens["Code_Parc"].map(as_text),
                      "Désignation": anciens["Désignation engin"].map(as_text)})
    t["Code probable du parc"] = t["Ancien code"].map(lambda c: _code_probable(c, connus))
    with st.expander(f"⚠️ {len(t)} ancien(s) code(s) sans catégorie (doublons probables) : à désactiver",
                     expanded=bool(connus)):
        st.caption("Ces codes étaient dans l'onglet PARC avant l'import du parc logistique (ex. BE10001 pour BE1001). "
                   "Ils sont écartés de la saisie du jour. Désactivez-les : ils restent dans l'historique (rien "
                   "n'est supprimé) mais ne sont plus proposés nulle part.")
        st.dataframe(t, hide_index=True, width="stretch")
        if admin or ctx.user.get("Rôle") in ROLES_LOG:
            if st.button(f"Désactiver ces {len(t)} ancien(s) code(s)", key="logp-anciens"):
                ctx.get_store().update_many("PARC", "Code_Parc", {c: {"Actif": "FALSE",
                                                                      "Observations": "Ancien code désactivé"
                                                                      + (f" (doublon de {pr})" if pr else "")}
                                                                  for c, pr in zip(t["Ancien code"],
                                                                                   t["Code probable du parc"])})
                ctx.refresh()
                st.rerun()


def _editer_parc(ctx, admin: bool):
    chs = _chantiers(ctx)
    cats = [as_text(c) for c in categories(ctx)["Catégorie"] if as_text(c)]
    p = ctx.load("PARC").copy()
    _proposer_parc_reference(ctx, p, admin)
    _anciens_codes(ctx, admin)
    # les anciens codes sans catégorie sont traités dans l'encadré ci-dessus : hors du tableau
    p = p.loc[p["Catégorie"].map(as_text) != ""]
    if not len(p):
        st.info("Aucun équipement du parc logistique pour l'instant : chargez le parc ci-dessus.")
    if "N° série" not in p:
        p["N° série"] = ""
    cols = ["Code_Parc", "Catégorie", "Désignation engin", "Marque / Modèle", "Immatriculation", "N° série", "Chantier",
            "Conducteur habituel", "Unité compteur", "Conso théorique", "Source conso", "Tarif interne (F)",
            "Unité tarif", "Coût fixe / jour (F)", "Actif", "Observations"]
    v = p[cols].copy()
    for c in cols:
        v[c] = v[c].map(as_text)
    v["Actif"] = v["Actif"].map(_actif)
    v["Conso théorique"] = pd.to_numeric(v["Conso théorique"].map(_f), errors="coerce")
    for c in ("Tarif interne (F)", "Coût fixe / jour (F)"):
        v[c] = pd.to_numeric(v[c].map(_f), errors="coerce")
    try:  # voyant des pièces administratives (lecture seule)
        import pieces
        pe = pieces.par_engin(ctx)
        v.insert(1, "Pièces", [f"{pe[c]['voyant']} {pe[c]['resume']}" if c in pe else "" for c in v["Code_Parc"]])
    except Exception:  # noqa: BLE001
        pass
    fc0, fc1, fc2 = st.columns([2, 1.3, 1.3])
    f_q = fc0.text_input("Rechercher un équipement", key="logp-q",
                         placeholder="code, immatriculation, châssis, marque… (ex. TRR007, 964JV01)")
    f_ch = fc1.selectbox("Filtrer par chantier", ["(tous)"] + list(chs), format_func=lambda c: chs.get(c, c),
                         key="logp-fch")
    f_cat = fc2.selectbox("Filtrer par catégorie", ["(toutes)"] + cats, key="logp-fcat")
    if f_q.strip():
        t_ = re.sub(r"[^A-Z0-9]", "", f_q.upper())
        txt = (v["Code_Parc"] + v["Immatriculation"] + v["N° série"] + v["Marque / Modèle"] + v["Désignation engin"]
               + v["Catégorie"]).map(lambda x: re.sub(r"[^A-Z0-9]", "", x.upper()))
        v = v.loc[txt.str.contains(t_, regex=False)] if t_ else v
    if f_ch != "(tous)":
        v = v.loc[v["Chantier"] == f_ch]
    if f_cat != "(toutes)":
        v = v.loc[v["Catégorie"] == f_cat]
    st.caption("Affectez chaque équipement à son chantier : il apparaîtra dans la saisie du jour de ce chantier. "
               "Conso théorique vide = valeur de la catégorie. Tarif interne vide = tarif de base de la catégorie "
               + ("" if admin else "(tarifs et coûts : administrateur uniquement)."))
    vv = st.session_state.get("logp-v", 0)
    if not len(v):
        st.info("Aucun équipement ne correspond à la recherche.")
    ed = st.data_editor(v, hide_index=True, width="stretch", num_rows="fixed",
                        key=f"logp-ed-{f_ch}-{f_cat}-{abs(hash(f_q.strip().upper())) % 10**8}-{vv}",
                        disabled=["Code_Parc", "Source conso", "Pièces"] + ([] if admin else ["Tarif interne (F)", "Unité tarif",
                                                                                    "Coût fixe / jour (F)"]),
                        column_config={
                            "Code_Parc": st.column_config.TextColumn("Code", pinned=True),
                            "Pièces": st.column_config.TextColumn("Pièces admin.", width="medium",
                                                                  help="🔴 expirée · 🟠 à renouveler · 🟢 à jour"),
                            "Catégorie": st.column_config.SelectboxColumn(options=cats),
                            "Immatriculation": st.column_config.TextColumn("✏️ Immatriculation"),
                            "N° série": st.column_config.TextColumn("✏️ N° série / châssis"),
                            "Chantier": st.column_config.SelectboxColumn(options=[""] + list(chs)),
                            "Unité compteur": st.column_config.SelectboxColumn(options=[""] + log_ref.UNITES_COMPTEUR),
                            "Unité tarif": st.column_config.SelectboxColumn(options=[""] + log_ref.UNITES_TARIF),
                            "Conso théorique": st.column_config.NumberColumn(format="%g", help="L/h (compteur en h) "
                                                                                              "ou L/100 km"),
                            "Tarif interne (F)": st.column_config.NumberColumn(format="%.0f"),
                            "Coût fixe / jour (F)": st.column_config.NumberColumn(format="%.0f"),
                            "Actif": st.column_config.CheckboxColumn()})
    avant = v.set_index("Code_Parc")
    changes = {}
    for r in ed.to_dict("records"):
        c = r["Code_Parc"]
        diff = {}
        for k in cols[1:]:
            a_, n_ = avant.at[c, k], r[k]
            if k == "Actif":
                if bool(a_) != bool(n_):
                    diff[k] = "TRUE" if n_ else "FALSE"
            elif k in ("Conso théorique", "Tarif interne (F)", "Coût fixe / jour (F)"):
                fa, fn = (None if a_ != a_ else a_), (None if n_ is None or n_ != n_ else n_)
                if fa != fn:
                    diff[k] = "" if fn is None else fn
                    if k == "Conso théorique":
                        diff["Source conso"] = f"Saisie manuelle ({ctx.user.get('Nom', '')}, {date.today():%d/%m/%Y})"
            elif as_text(a_) != as_text(n_):
                diff[k] = as_text(n_)
        if diff:
            changes[c] = diff
    if changes and st.button(f"💾 Enregistrer les modifications ({len(changes)} équipement(s))", type="primary",
                             key="logp-save"):
        ctx.get_store().update_many("PARC", "Code_Parc", changes)
        ctx.refresh()
        st.session_state["logp-v"] = vv + 1
        st.rerun()
    with st.form("logp-ajout", clear_on_submit=True):
        st.markdown("**Ajouter un équipement**")
        a1, a2, a3, a4 = st.columns(4)
        code = a1.text_input("Code parc", placeholder="ex. PELL13")
        cat = a2.selectbox("Catégorie", cats, index=None)
        modele = a3.text_input("Marque / modèle")
        immat = a4.text_input("Immatriculation / n° série")
        a5, a6 = st.columns(2)
        ch = a5.selectbox("Chantier d'affectation", [""] + list(chs), format_func=lambda c: chs.get(c, c) or "—")
        kw = a6.number_input("Puissance constructeur (kW), si connue", min_value=0.0, step=1.0)
        if st.form_submit_button("➕ Ajouter"):
            code = re.sub(r"\s+", "", code.upper())
            existants = set(ctx.load("PARC")["Code_Parc"].map(lambda x: as_text(x).upper()))
            if not code or not cat:
                st.error("Code et catégorie obligatoires.")
            elif code in existants:
                st.error(f"{code} existe déjà.")
            else:
                k = categories(ctx).set_index("Catégorie").loc[cat]
                conso, src = "", ""
                if kw and as_text(k["Unité compteur"]) == "h":
                    conso = log_ref.conso_heure(kw, to_num(k["Facteur de charge"]))
                    src = f"Puissance saisie {kw:g} kW — {log_ref.SOURCE_METHODE}"
                ctx.get_store().append("PARC", [{"Code_Parc": code, "Catégorie": cat, "Désignation engin": cat.title(),
                                                 "Marque / Modèle": modele, "Immatriculation": immat, "Chantier": ch,
                                                 "Famille": as_text(k["Famille"]),
                                                 "Unité compteur": as_text(k["Unité compteur"]),
                                                 "Puissance (kW)": kw or "", "Conso théorique": conso,
                                                 "Source conso": src, "Actif": "TRUE"}])
                ctx.refresh()
                st.rerun()


def _editer_categories(ctx, admin: bool):
    c = categories(ctx).copy()
    cols = ["Catégorie", "Famille", "Unité compteur", "Facteur de charge", "Puissance type (kW)", "Conso théorique",
            "Unité conso", "Unité tarif", "Tarif de base (F)", "Coût fixe / jour (F)", "Actif", "Source conso"]
    v = c[cols].copy()
    for k in ("Facteur de charge", "Puissance type (kW)", "Conso théorique", "Tarif de base (F)",
              "Coût fixe / jour (F)"):
        v[k] = pd.to_numeric(v[k].map(_f), errors="coerce")
    for k in ("Catégorie", "Famille", "Unité compteur", "Unité conso", "Unité tarif", "Source conso"):
        v[k] = v[k].map(as_text)
    v["Actif"] = v["Actif"].map(_actif)
    v["Prix marché (F/jour)"] = v["Catégorie"].map(lambda k: (log_ref._ref_proche(k) or (None,))[0])
    v["Source du tarif"] = v["Catégorie"].map(lambda k: (log_ref._ref_proche(k) or (None, ""))[1])
    manque = v.loc[v["Actif"] & v["Tarif de base (F)"].isna(), "Catégorie"].tolist()
    if manque:
        st.warning(f"{len(manque)} catégorie(s) sans tarif de base : {', '.join(manque)}. Leurs prestations ne sont "
                   "pas valorisées" + (" (à renseigner ci-dessous)." if admin else
                                       " (à renseigner par l'administrateur)."))
    st.caption("Engins : conso théorique en L/h = puissance × facteur de charge × 220 g/kWh ÷ 835 g/L (recalculée "
               "si vous changez la puissance ou le facteur). Camions : L/100 km. Tarif de base = prix interne par "
               "unité de facturation (heure, jour, km ou forfait).")
    st.info(f"Tarifs de base proposés : {log_ref.SOURCE_TARIF}. Valeur retenue = milieu de la fourchette observée ; "
            "engins facturés à l'heure de marche = prix journée (8 h) ÷ 8. Les lignes « à confirmer » sont des "
            "estimations faute de prix publié. Modifiez librement : votre valeur remplace la référence.", icon="💰")
    if st.session_state.get("log-tarifs-err"):
        st.warning("Écriture automatique des tarifs incomplète : " + st.session_state["log-tarifs-err"])
    if admin:
        b1, b2 = st.columns(2)
        if b1.button("💰 Enregistrer les tarifs du marché (cases vides)", key="logk-ref", width="stretch"):
            n, err = appliquer_tarifs_ref(ctx)
            st.session_state["logk-msg"] = (n, err)
            st.session_state["logk-v"] = st.session_state.get("logk-v", 0) + 1
            st.rerun()
        if b2.button("♻️ Remplacer TOUS les tarifs par ceux du marché", key="logk-ref-tout", width="stretch"):
            n, err = appliquer_tarifs_ref(ctx, tout=True)
            st.session_state["logk-msg"] = (n, err)
            st.session_state["logk-v"] = st.session_state.get("logk-v", 0) + 1
            st.rerun()
        if st.session_state.get("logk-msg"):
            n, err = st.session_state.pop("logk-msg")
            (st.error if err else st.success)(f"{n} tarif(s) enregistré(s) dans le Sheet." + (f" Erreurs : {err}"
                                                                                             if err else ""))
    vv = st.session_state.get("logk-v", 0)
    ordre = ["Catégorie", "Famille", "Unité tarif", "Tarif de base (F)", "Prix marché (F/jour)", "Source du tarif",
             "Unité compteur", "Facteur de charge", "Puissance type (kW)", "Conso théorique", "Unité conso",
             "Coût fixe / jour (F)", "Actif", "Source conso"]
    ed = st.data_editor(v, hide_index=True, width="stretch", key=f"logk-ed-{vv}", column_order=ordre,
                        num_rows="dynamic" if admin else "fixed",
                        disabled=not admin or ["Source conso", "Prix marché (F/jour)", "Source du tarif"],
                        column_config={
                            "Famille": st.column_config.SelectboxColumn(options=log_ref.FAMILLES),
                            "Unité compteur": st.column_config.SelectboxColumn(options=log_ref.UNITES_COMPTEUR),
                            "Unité conso": st.column_config.SelectboxColumn(options=["L/h", "L/100 km", "—"]),
                            "Unité tarif": st.column_config.SelectboxColumn(options=log_ref.UNITES_TARIF),
                            "Facteur de charge": st.column_config.NumberColumn(min_value=0.0, max_value=1.0,
                                                                               format="%.2f"),
                            "Tarif de base (F)": st.column_config.NumberColumn("Tarif interne (F)", format="localized",
                                                                               help="Prix facturé par unité de "
                                                                                    "tarif (heure de marche, jour…)"),
                            "Coût fixe / jour (F)": st.column_config.NumberColumn(format="localized"),
                            "Prix marché (F/jour)": st.column_config.NumberColumn("Marché Abidjan (F/jour)",
                                                                                  format="localized"),
                            "Source du tarif": st.column_config.TextColumn(width="large"),
                            "Actif": st.column_config.CheckboxColumn()})
    if not admin:
        return
    avant = {as_text(r["Catégorie"]): r for r in v.to_dict("records")}
    changes, nouvelles = {}, []
    for r in ed.to_dict("records"):
        nom = as_text(r["Catégorie"]).upper()
        if not nom:
            continue
        kw, fc = _f(r["Puissance type (kW)"]), _f(r["Facteur de charge"])
        a = avant.get(as_text(r["Catégorie"]))
        recalcul = (as_text(r["Unité compteur"]) == "h" and kw and fc and
                    (a is None or _f(a["Puissance type (kW)"]) != kw or _f(a["Facteur de charge"]) != fc))
        val = {k: ("TRUE" if r[k] else "FALSE") if k == "Actif" else
               ("" if r[k] is None or (isinstance(r[k], float) and r[k] != r[k]) else r[k]) for k in cols[1:]}
        if recalcul:
            val["Conso théorique"] = log_ref.conso_heure(kw, fc)
            val["Unité conso"] = "L/h"
            val["Source conso"] = f"{kw:g} kW × {fc:.0%} — {log_ref.SOURCE_METHODE}"
        if a is None:
            nouvelles.append({"Catégorie": nom, **val})
            continue
        diff = {k: x for k, x in val.items() if as_text(x) != as_text(
            ("TRUE" if a[k] else "FALSE") if k == "Actif" else ("" if a[k] is None or (isinstance(a[k], float)
                                                                                         and a[k] != a[k]) else a[k]))}
        if diff:
            changes[as_text(r["Catégorie"])] = diff
    if (changes or nouvelles) and st.button(f"💾 Enregistrer ({len(changes)} modifiée(s), {len(nouvelles)} "
                                            "nouvelle(s))", type="primary", key="logk-save"):
        store = ctx.get_store()
        if changes:
            store.update_many("LOG_CATEGORIES", "Catégorie", changes)
        if nouvelles:
            store.append("LOG_CATEGORIES", nouvelles)
        ctx.refresh()
        st.session_state["logk-v"] = vv + 1
        st.rerun()


_COLS_EXPORT_INV = {"Code": "Code_Parc", "Désignation": "Désignation engin", "Tarif interne (F) par unité":
                    "Tarif interne (F)", "Conso théorique (L/h ou L/100 km)": "Conso théorique"}


def _parc_excel(ctx) -> bytes:
    """Parc complet (une ligne par équipement, toutes les caractéristiques) + catégories + chantiers."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.worksheet.datavalidation import DataValidation
    from schema import TABLES
    brut = ctx.load("PARC")
    brut = brut.loc[brut["Catégorie"].map(as_text) != ""]
    eff = parc(ctx).set_index("Code_Parc") if len(brut) else None
    cats = categories(ctx)
    chs = _chantiers(ctx)
    wb = Workbook()
    entete = PatternFill("solid", fgColor="F47230")
    blanc = Font(bold=True, color="FFFFFF")

    def feuille(ws, cols, lignes, larg=16):
        ws.append(cols)
        for c in ws[1]:
            c.fill, c.font = entete, blanc
            c.alignment = Alignment(wrap_text=True, vertical="center")
        for r in lignes:
            ws.append(r)
        for i, _ in enumerate(cols, 1):
            ws.column_dimensions[ws.cell(1, i).column_letter].width = larg
        ws.freeze_panes = "B2"
        ws.auto_filter.ref = ws.dimensions

    ws = wb.active
    ws.title = "PARC"
    cols = TABLES["PARC"]
    lignes = []
    for r in brut.to_dict("records"):
        e = eff.loc[as_text(r["Code_Parc"]).upper()] if eff is not None else {}
        lig = []
        for c in cols:
            v = r.get(c)
            if as_text(v) == "":  # valeurs effectives (catégorie) pour un fichier complet
                v = {"Unité compteur": e.get("Unité"), "Conso théorique": e.get("Conso eff"),
                     "Unité conso": e.get("Unité conso eff"), "Tarif interne (F)": e.get("Tarif eff") or None,
                     "Unité tarif": e.get("Unité tarif eff"), "Famille": e.get("Famille eff"),
                     "Actif": "TRUE"}.get(c, v)
            lig.append(None if as_text(v) == "" else v)
        lignes.append(lig)
    feuille(ws, cols, lignes)
    n = len(lignes) + 1
    for c, opts in (("Chantier", "CHANTIERS!$A$2:$A$500"), ("Catégorie", "CATEGORIES!$A$2:$A$500"),
                    ("Unité tarif", '"' + ",".join(log_ref.UNITES_TARIF) + '"'),
                    ("Unité compteur", '"' + ",".join(log_ref.UNITES_COMPTEUR) + '"')):
        lettre = ws.cell(1, cols.index(c) + 1).column_letter
        dv = DataValidation(type="list", formula1=opts, allow_blank=True)
        ws.add_data_validation(dv)
        dv.add(f"{lettre}2:{lettre}{max(n, 2) + 300}")
    for c in ("Tarif interne (F)", "Coût fixe / jour (F)"):
        lettre = ws.cell(1, cols.index(c) + 1).column_letter
        for cell in ws[lettre][1:]:
            cell.number_format = "#,##0"
    k = wb.create_sheet("CATEGORIES")
    kcols = TABLES["LOG_CATEGORIES"]
    feuille(k, kcols, [[None if as_text(r.get(c)) == "" else r.get(c) for c in kcols]
                       for r in cats.to_dict("records")])
    ch = wb.create_sheet("CHANTIERS")
    feuille(ch, ["Code chantier", "Nom"], [[c, nm] for c, nm in chs.items()], larg=24)
    lm = wb.create_sheet("LISEZ-MOI", 0)
    for t in ["Parc logistique PWC — fichier complet (export de l'application)",
              f"Exporté le {datetime.now():%d/%m/%Y %H:%M} — {len(lignes)} équipement(s).",
              "Une ligne par équipement : catégorie, marque, immatriculation, chantier, compteur, conso théorique, "
              "tarif interne et unité de tarif, coût fixe, conducteur.",
              "Les cases vides ont été remplies avec la valeur de la catégorie (conso, tarif) pour que le fichier soit "
              "complet. Modifiez ce que vous voulez, puis réimportez : Logistique › ⚙️ Parc & tarifs › Importer le parc.",
              "Chantier : choisir dans la liste (code) ou taper le nom du chantier. Nouveaux équipements : ajoutez une "
              "ligne avec un code nouveau.",
              "À l'import : codes existants mis à jour (cases remplies uniquement), nouveaux codes ajoutés, rien n'est "
              "supprimé. L'onglet CATEGORIES (administrateur) met aussi à jour les tarifs de base des catégories."]:
        lm.append([t])
    lm["A1"].font = Font(bold=True, size=13, color="F47230")
    lm.column_dimensions["A"].width = 140
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def _importer_parc(ctx, admin: bool):
    st.markdown("**1. Télécharger le parc complet** — une ligne par équipement avec toutes ses caractéristiques "
                "(catégorie, immatriculation, chantier, conso théorique, tarif…).")
    st.download_button("📤 Télécharger le parc (Excel)", data=_parc_excel(ctx), key="logi-exp", type="secondary",
                       file_name=f"PARC_PWC_{date.today():%Y%m%d}.xlsx",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    st.markdown("**2. Compléter dans Excel puis réimporter** — chantiers, tarifs propres à un engin, nouveaux "
                "équipements… Les codes existants sont mis à jour, les nouveaux ajoutés ; rien n'est supprimé.")
    f = st.file_uploader("Fichier du parc", type=["xlsx"], key="logi-f")
    if not f or not st.button("Importer", type="primary", key="logi-go"):
        return
    from schema import TABLES
    xl = pd.read_excel(io.BytesIO(f.getvalue()), sheet_name=None, dtype=object)
    feuille = next((xl[k] for k in xl if k.strip().upper() == "PARC"), None)
    if feuille is None:
        st.error("Onglet PARC introuvable.")
        return
    feuille = feuille.astype(object).where(feuille.notna(), "")
    feuille.columns = [_COLS_EXPORT_INV.get(as_text(c), as_text(c)) for c in feuille.columns]
    if "Chantier" in feuille.columns:  # code ou nom de chantier acceptés
        chs = _chantiers(ctx)
        par_nom = {n.upper(): c for c, n in chs.items()}
        feuille["Chantier"] = feuille["Chantier"].map(
            lambda x: as_text(x) if as_text(x) in chs else par_nom.get(as_text(x).upper(), as_text(x)))
    store = ctx.get_store()
    with st.spinner("Import du parc…"):
        n_nv, n_maj = _ecrire_parc(ctx, feuille.to_dict("records"))
        n_cat = 0
        k = next((xl[x] for x in xl if x.strip().upper() == "CATEGORIES"), None)
        n_cat_maj = 0
        if admin and k is not None:
            k = k.astype(object).where(k.notna(), "")
            deja = set(ctx.load("LOG_CATEGORIES")["Catégorie"].map(as_text))
            ccols = [c for c in TABLES["LOG_CATEGORIES"] if c in k.columns]
            nv, maj_k = [], {}
            for r in k.to_dict("records"):
                nom = as_text(r.get("Catégorie")).upper()
                if not nom:
                    continue
                val = {c: r[c] for c in ccols if c != "Catégorie" and as_text(r[c]) != ""}
                if nom in deja:
                    if val:
                        maj_k[nom] = val
                else:
                    nv.append({"Catégorie": nom, **{c: r[c] for c in ccols if c != "Catégorie"}})
                    deja.add(nom)
            if nv:
                store.append("LOG_CATEGORIES", nv)
                n_cat = len(nv)
            if maj_k:
                store.update_many("LOG_CATEGORIES", "Catégorie", maj_k)
                n_cat_maj = len(maj_k)
        ctx.refresh()
    st.success(f"Parc importé : {n_nv} équipement(s) ajouté(s), {n_maj} mis à jour"
               + (f" ; catégories : {n_cat} ajoutée(s), {n_cat_maj} mise(s) à jour." if n_cat or n_cat_maj else "."))


def _ecrire_parc(ctx, lignes: list[dict]) -> tuple[int, int]:
    """Ajoute les nouveaux codes et complète les codes existants (cases non vides) ; rien n'est supprimé."""
    from schema import TABLES
    store = ctx.get_store()
    cols = [c for c in TABLES["PARC"] if any(c in r for r in lignes[:1])]
    existants = set(ctx.load("PARC")["Code_Parc"].map(lambda x: as_text(x).upper()))
    nouveaux, maj = [], {}
    for r in lignes:
        code = as_text(r.get("Code_Parc")).upper()
        if not code:
            continue
        val = {c: r.get(c, "") for c in cols if c != "Code_Parc"}
        if code in existants:
            maj[code] = {k: x for k, x in val.items() if as_text(x) != ""}
        else:
            nouveaux.append({"Code_Parc": code, **val})
            existants.add(code)
    for i in range(0, len(nouveaux), 200):
        store.append("PARC", nouveaux[i:i + 200])
    maj = {k: v for k, v in maj.items() if v}
    if maj:
        store.update_many("PARC", "Code_Parc", maj)
    return len(nouveaux), len(maj)


def _parc_reference() -> list[dict]:
    import json
    import os
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "parc_ref.json"), encoding="utf-8") as fh:
        return json.load(fh)


def _proposer_parc_reference(ctx, p: pd.DataFrame, admin: bool):
    """Parc logistique pas encore chargé : chargement en un clic du parc PWC (fichiers ENGINS et CAMION)."""
    ref = _parc_reference()
    deja = set(p.loc[p["Catégorie"].map(as_text) != "", "Code_Parc"].map(lambda x: as_text(x).upper()))
    if "Ancien code" in p:  # parc déjà passé aux codes officiels : ses anciens codes comptent aussi
        deja |= {as_text(x).upper() for x in p["Ancien code"] if as_text(x)}
    # la liste de référence est aux codes officiels : un parc encore aux anciens codes n'a rien de « manquant »
    manquants = [r for r in ref if as_text(r["Code_Parc"]).upper() not in deja
                 and as_text(r.get("Ancien code")).upper() not in deja]
    if len(manquants) < 10:
        return
    with st.container(border=True, key="carte-parc-ref"):
        st.markdown(f"**📥 Parc logistique PWC à charger : {len(manquants)} équipement(s)**")
        st.caption(f"Le parc de référence ({len(ref)} équipements, issus des fichiers ENGINS et CAMION) est prêt : "
                   "catégorie, marque, immatriculation, unité de compteur, consommation théorique. Les codes "
                   "existants sont complétés, rien n'est supprimé. Ensuite : affectez chaque équipement à son "
                   "chantier dans le tableau.")
        if (admin or ctx.user.get("Rôle") in ROLES_LOG) and st.button(
                f"Charger les {len(manquants)} équipement(s)", type="primary", key="logp-ref"):
            with st.spinner("Chargement du parc…"):
                n_nv, n_maj = _ecrire_parc(ctx, manquants)
                ctx.refresh()
            st.session_state["logp-v"] = st.session_state.get("logp-v", 0) + 1
            st.toast(f"Parc chargé : {n_nv} ajouté(s), {n_maj} complété(s).", icon="✅")
            st.rerun()
