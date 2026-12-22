"""Logistique › Sorties de véhicules : fiches de sortie (papier ou Excel) importées le soir.

Circuit : le chauffeur part avec une fiche visée (parc auto, logisticien, supply chain) ; la sécurité note l'heure et
le compteur à la sortie et au retour. Le soir, la logistique importe les fiches du jour :
- photo / scan / PDF de la fiche papier → lu par l'IA ;
- modèle Excel PWC (fiche remplie ou « Registre du soir ») → lu directement.
Une fiche déjà importée « En mission » est complétée quand la fiche revient avec le retour (km, heure, carburant).
Fiche de retour jamais transmise : dès qu'une nouvelle sortie du même véhicule arrive, son compteur de départ devient
le compteur de retour de la course précédente (« Retour déduit »), qui passe « Rentré ». Si la vraie fiche de retour
arrive ensuite, ses valeurs remplacent la déduction et un écart éventuel est signalé.

Contrôles : véhicule toujours dehors, km retour < km départ, km parcourus bien au-delà du prévu, consommation
au-dessus de la norme, compteur de départ différent du dernier retour (km non justifiés), visas manquants.
Rien n'est supprimé : une sortie saisie par erreur est « Annulée ».
"""
from __future__ import annotations

from datetime import date, datetime, timedelta

import pandas as pd
import streamlit as st

import graphs
from logic import as_text, fmt_date, fmt_montant, maintenant, nouvel_id, to_date, to_num
from schema import ROLES_LOG, ROLES_LOG_SAISIE

TABLE = "SORTIES_VEHICULES"
STATUTS = ["En mission", "Rentré", "Annulée"]
OBJETS = ["Récupération de matériel", "Livraison chantier", "Enlèvement fournisseur", "Transport de personnel",
          "Garage / entretien", "Carburant", "Administratif", "Autre"]

_OUTIL = {
    "name": "fiches_sortie_vehicule",
    "description": "Contenu des fiches de sortie de véhicule / engin visibles sur le document (une ou plusieurs).",
    "input_schema": {"type": "object", "properties": {"fiches": {"type": "array", "items": {
        "type": "object", "properties": {
            "numero": {"type": "string", "description": "n° de la fiche s'il est écrit"},
            "immatriculation": {"type": "string", "description": "« Véhicule Imm. » tel qu'écrit, ex. AA-877-JG"},
            "code_parc": {"type": "string", "description": "code parc de la liste fournie si reconnu (par immatriculation "
                                                           "ou type), sinon vide"},
            "type": {"type": "string", "description": "type d'engin / benne"},
            "km_depart": {"type": ["number", "null"]}, "km_retour": {"type": ["number", "null"]},
            "estimation_carburant_f": {"type": ["number", "null"], "description": "estimation carburant en F CFA"},
            "carburant_l": {"type": ["number", "null"], "description": "litres servis si écrits"},
            "conso_norme": {"type": ["number", "null"], "description": "consommation écrite, ex. 40 pour 40L/100KM"},
            "date_sortie": {"type": "string", "description": "AAAA-MM-JJ (« 14/12/2026 » = 2026-12-14)"},
            "date_retour": {"type": "string", "description": "AAAA-MM-JJ ou vide"},
            "heure_sortie": {"type": "string", "description": "HH:MM (« 11H15 » = 11:15)"},
            "heure_retour": {"type": "string"},
            "chauffeur": {"type": "string"}, "service": {"type": "string"},
            "itineraire": {"type": "string", "description": "itinéraire(s) tels qu'écrits, séparés par « ; »"},
            "km_prevus": {"type": ["number", "null"], "description": "km à parcourir s'ils sont écrits"},
            "objet": {"type": "string", "description": "objet de la mission tel qu'écrit"},
            "objet_categorie": {"type": "string", "enum": OBJETS},
            "visa_parc": {"type": "boolean", "description": "visa / signature du responsable parc auto présent"},
            "visa_log": {"type": "boolean", "description": "visa / signature du logisticien présent"},
            "visa_supply": {"type": "boolean", "description": "visa du responsable supply chain présent"},
            "securite": {"type": "string", "description": "nom du responsable sécurité"},
            "observations": {"type": "string"},
            "doute": {"type": "boolean", "description": "true si un chiffre important est difficile à lire"}},
        "required": ["immatriculation"]}}}, "required": ["fiches"]}}


# =========================================================================== données
def charger(ctx) -> pd.DataFrame:
    s = ctx.load(TABLE).copy()
    for c in ("Km départ", "Km retour", "Km parcourus", "Km prévus", "Carburant servi (L)", "Carburant estimé (L)"):
        s[c] = pd.to_numeric(s[c].map(lambda v: None if as_text(v) == "" else to_num(v)), errors="coerce")
    s["ds"] = pd.to_datetime(s["Date sortie"].map(to_date), errors="coerce")
    s["dr"] = pd.to_datetime(s["Date retour"].map(to_date), errors="coerce")
    for c in ("Retour déduit", "Écart retour"):
        if c not in s:
            s[c] = ""
    for c in ("Statut", "Code_Parc", "Chauffeur", "Objet", "N° fiche", "Immatriculation", "Retour déduit"):
        s[c] = s[c].map(as_text)
    return s


def _parc(ctx) -> dict:
    """Code parc → {immat, type, norme (L/100 km), unité}."""
    import logistique as LG
    p = LG.parc(ctx)
    return {as_text(r["Code_Parc"]): {"immat": as_text(r.get("Immatriculation")),
                                      "type": as_text(r.get("Catégorie")) or as_text(r.get("Désignation engin")),
                                      "norme": float(r.get("Conso eff") or 0), "unite": as_text(r.get("Unité"))}
            for r in p.to_dict("records")} if len(p) else {}


def _code(ctx, code: str, immat: str) -> str:
    import recodage
    pc = _parc(ctx)
    for t in (code, immat):
        c = recodage.resoudre(ctx, t)
        if c in pc:
            return c
    k = "".join(ch for ch in as_text(immat).upper() if ch.isalnum())
    for c, v in pc.items():
        if k and k == "".join(ch for ch in v["immat"].upper() if ch.isalnum()):
            return c
    return as_text(code).upper()


def _objet(t: str) -> str:
    t = as_text(t)
    if t in OBJETS:
        return t
    low = t.lower()
    for mots, o in ((("récup", "recup"), "Récupération de matériel"), (("livr",), "Livraison chantier"),
                    (("enlèv", "enlev", "fournisseur", "achat"), "Enlèvement fournisseur"),
                    (("personnel", "ouvrier", "équipe"), "Transport de personnel"),
                    (("garage", "entretien", "vidange", "répar", "repar"), "Garage / entretien"),
                    (("carbur", "gasoil", "station"), "Carburant"), (("admin", "banque", "dossier", "courrier"),
                                                                    "Administratif")):
        if any(m in low for m in mots):
            return o
    return "Autre" if t else ""


def depuis_lecture(ctx, f: dict, source: str, fichier: str) -> dict:
    """Fiche lue (Excel ou IA) → ligne de SORTIES_VEHICULES (sans identifiant)."""
    pc = _parc(ctx)
    code = _code(ctx, f.get("code_parc"), f.get("immatriculation"))
    eq = pc.get(code, {})
    kd, kr = f.get("km_depart"), f.get("km_retour")
    kd = None if kd is None else float(kd)
    kr = None if kr is None else float(kr)
    ds = to_date(f.get("date_sortie"))
    dr = to_date(f.get("date_retour"))
    norme = to_num(f.get("conso_norme")) or eq.get("norme") or 0
    kp = to_num(f.get("km_prevus")) or None
    est = to_num(f.get("carburant_estime")) or (round(kp * norme / 100) if kp and norme else None)
    obj_txt = as_text(f.get("objet"))
    cat = as_text(f.get("objet_categorie")) or _objet(obj_txt)
    return {"N° fiche": as_text(f.get("numero")), "Date sortie": ds, "Heure sortie": as_text(f.get("heure_sortie")),
            "Code_Parc": code, "Immatriculation": as_text(f.get("immatriculation")) or eq.get("immat", ""),
            "Type": as_text(f.get("type")) or eq.get("type", ""), "Chauffeur": as_text(f.get("chauffeur")).title(),
            "Service": as_text(f.get("service")) or "Logistique",
            "Objet": cat, "Itinéraire": " · ".join(x for x in (as_text(f.get("itineraire")),
                                                              obj_txt if obj_txt and obj_txt != cat else "") if x),
            "Chantier": as_text(f.get("chantier")), "Km départ": kd, "Km retour": kr, "Km prévus": kp,
            "Carburant servi (L)": to_num(f.get("carburant_l")) or None, "Carburant estimé (L)": est,
            "Date retour": dr, "Heure retour": as_text(f.get("heure_retour")),
            "Responsable sécurité": as_text(f.get("securite")),
            "Visa parc auto": _visa(f.get("visa_parc")), "Visa logistique": _visa(f.get("visa_log")),
            "Visa supply chain": _visa(f.get("visa_supply")),
            "État retour": as_text(f.get("etat_retour")), "Observations": as_text(f.get("observations")),
            "Source": source, "Fichier": fichier, "doute": bool(f.get("doute")), "norme": norme}


def _n(v):
    """Nombre ou None (case vide, texte, NaN)."""
    if v is None or as_text(v) == "":
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        x = to_num(v)
    return None if x != x else x


def _visa(v) -> str:
    return "" if v is None else ("Oui" if v else "Non")


def alertes(r: dict, hist: pd.DataFrame, norme: float = 0) -> list[str]:
    """Contrôles d'une sortie (hist : sorties déjà enregistrées)."""
    a = []
    kd, kr = _n(r.get("Km départ")), _n(r.get("Km retour"))
    ok = lambda x: x is not None  # noqa: E731
    if ok(kd) and ok(kr):
        if kr < kd:
            a.append("km retour < km départ")
        else:
            km = kr - kd
            kp = _n(r.get("Km prévus"))
            if ok(kp) and kp and km > 1.4 * kp + 20:
                a.append(f"{km:,.0f} km parcourus pour {kp:,.0f} prévus".replace(",", " "))
            cs = _n(r.get("Carburant servi (L)"))
            if ok(cs) and cs and km > 20 and norme and cs / km * 100 > norme * 1.3:
                a.append(f"conso {cs / km * 100:.0f} L/100 km (norme {norme:g})")
    ds, dr = to_date(r.get("Date sortie")), to_date(r.get("Date retour"))
    if ds and not dr and not ok(kr) and (date.today() - ds).days >= 1:
        a.append(f"pas de retour depuis {(date.today() - ds).days} j")
    if ds and dr and dr < ds:
        a.append("date de retour avant la sortie")
    if "Non" in (as_text(r.get("Visa parc auto")), as_text(r.get("Visa logistique"))):
        a.append("visa manquant")
    if as_text(r.get("Retour déduit")).startswith("Oui"):
        a.append("retour déduit du départ suivant (fiche de retour non reçue)")
    ecart = as_text(r.get("Écart retour"))
    if ecart:
        a.append(ecart)
    c = as_text(r.get("Code_Parc"))
    if c and ok(kd) and len(hist):
        h = hist.loc[(hist["Code_Parc"] == c) & (hist["Statut"] != "Annulée")]
        if ds:
            h = h.loc[h["ds"] <= pd.Timestamp(ds)]
        h = h.loc[h["ID_Sortie"] != as_text(r.get("ID_Sortie"))] if "ID_Sortie" in h else h
        h = h.loc[h["Km départ"].isna() | (h["Km départ"] <= kd + 5)] if len(h) else h  # sorties antérieures
        if len(h):
            prec = h.sort_values(["ds", "Km départ", "Créé le"], na_position="first").iloc[-1]
            dern = prec["Km retour"]
            if pd.notna(dern):
                if kd - dern > 5:
                    a.append(f"{kd - dern:,.0f} km non justifiés depuis le dernier retour".replace(",", " "))
                elif dern - kd > 5:
                    a.append(f"compteur de départ inférieur au dernier retour ({dern:,.0f})".replace(",", " "))
            # sortie précédente sans retour : elle est close par ce départ (retour déduit), pas d'écart à signaler
    return a


def _ouverte(r: dict) -> bool:
    return (as_text(r.get("Statut")) != "Annulée" and _n(r.get("Km retour")) is None
            and not to_date(r.get("Date retour")))


def chainer(recs: list[dict]) -> list[tuple[str, str, dict]]:
    """Retours manquants : pour chaque véhicule, une sortie restée ouverte est close par la sortie suivante du même
    véhicule — le compteur de départ de la suivante devient le compteur de retour de la précédente.
    Renvoie [(id sortie close, id sortie suivante, valeurs à écrire)]."""
    par = {}
    for r in recs:
        c = as_text(r.get("Code_Parc")).upper()
        if c and as_text(r.get("Statut")) != "Annulée" and to_date(r.get("Date sortie")):
            par.setdefault(c, []).append(r)
    out = []
    for g in par.values():
        g.sort(key=lambda r: (to_date(r.get("Date sortie")),
                              _n(r.get("Km départ")) if _n(r.get("Km départ")) is not None else 1e12,
                              as_text(r.get("Heure sortie")), as_text(r.get("Créé le"))))
        for a, b in zip(g, g[1:]):
            if not _ouverte(a):
                continue
            ka, kb = _n(a.get("Km départ")), _n(b.get("Km départ"))
            if kb is None or (ka is not None and kb < ka):
                continue  # départ suivant illisible ou compteur incohérent : on laisse la sortie ouverte (alerte)
            if (ka is not None and kb - ka <= 5 and as_text(a.get("N° fiche")) == as_text(b.get("N° fiche"))
                    or ka is not None and kb - ka <= 5 and to_date(a.get("Date sortie")) == to_date(b.get("Date sortie"))):
                continue  # même départ (fiche en double) : rien à déduire
            db = to_date(b.get("Date sortie"))
            n = as_text(b.get("N° fiche"))
            out.append((as_text(a.get("ID_Sortie")), as_text(b.get("ID_Sortie")), {
                "Km retour": kb, "Date retour": db.isoformat(), "Statut": "Rentré",
                "Km parcourus": (kb - ka) if ka is not None else "",
                "Retour déduit": f"Oui : départ suivant du {db:%d/%m/%Y}" + (f" (fiche n° {n})" if n else "")}))
    return out


def _statut(r: dict) -> str:
    if as_text(r.get("Statut")) == "Annulée":
        return "Annulée"
    return "Rentré" if to_date(r.get("Date retour")) or _n(r.get("Km retour")) is not None else "En mission"


def _existante(hist: pd.DataFrame, r: dict) -> str:
    """Sortie déjà enregistrée qui correspond à la fiche lue (même n°, ou même véhicule, jour et km départ)."""
    if not len(hist):
        return ""
    h = hist.loc[hist["Statut"] != "Annulée"]
    n = as_text(r.get("N° fiche"))
    if n:
        x = h.loc[h["N° fiche"] == n]
        if len(x):
            return as_text(x.iloc[-1]["ID_Sortie"])
    ds = to_date(r.get("Date sortie"))
    if ds and as_text(r.get("Code_Parc")):
        x = h.loc[(h["Code_Parc"] == as_text(r["Code_Parc"])) & (h["ds"] == pd.Timestamp(ds))]
        kd = _n(r.get("Km départ"))
        if kd is not None and len(x):
            x = x.loc[(x["Km départ"].isna()) | ((x["Km départ"] - kd).abs() <= 5)]
        if len(x):
            return as_text(x.iloc[-1]["ID_Sortie"])
    return ""


# =========================================================================== écran
def vue(ctx):
    s = charger(ctx)
    dehors = s.loc[s["Statut"] == "En mission"] if len(s) else s
    role = ctx.user.get("Rôle")
    vues = (["📥 Importer les fiches du soir"] if role in ROLES_LOG_SAISIE else []) + \
        [f"🚦 En mission ({len(dehors)})", "📋 Registre", "📊 Analyse", "🖨️ Fiche vierge"]
    cle = "sv-vue"
    v = st.segmented_control("Sorties", vues, key=cle, label_visibility="collapsed",
                             default=None if cle in st.session_state else vues[0]) or vues[0]
    if st.session_state.get("sv-msg"):
        st.success(st.session_state.pop("sv-msg"))
    if v.startswith("📥"):
        _import(ctx, s)
    elif v.startswith("🚦"):
        _en_mission(ctx, s)
    elif v.startswith("📋"):
        _registre(ctx, s)
    elif v.startswith("📊"):
        _analyse(ctx, s)
    else:
        _vierge(ctx)


def fiche_vierge(ctx) -> bytes:
    import logistique as LG
    import modeles_fiches as MF
    from pdf import find_logo
    pc = _parc(ctx)
    veh = [{"code": c, "immat": v["immat"], "type": v["type"], "norme": round(v["norme"], 1) if v["unite"] == "km"
            else None} for c, v in pc.items() if v["unite"] == "km" or v["immat"]]
    return MF.sortie_xlsx(veh, LG.params(ctx)["gasoil"], find_logo())


def _vierge(ctx):
    st.markdown("**Fiche de sortie véhicule / engin** — une page A4 à imprimer en carnet, ou à remplir dans Excel. "
                "Le classeur contient aussi un **Registre du soir** (une ligne par sortie) pour recopier toutes les "
                "fiches de la journée d'un coup. Les véhicules du parc sont en liste déroulante : l'immatriculation, le "
                "type et la norme de consommation se remplissent seuls, ainsi que les km parcourus et le carburant "
                "estimé (litres et F CFA).")
    st.download_button("⬇️ Fiche de sortie véhicule (Excel)", data=lambda: fiche_vierge(ctx),
                       file_name="Fiche_sortie_vehicule_PWC.xlsx", type="primary", key="sv-dl-vierge")


def _lire_fichiers(ctx, fichiers) -> tuple[list[dict], list[str]]:
    import ia
    import modeles_fiches as MF
    import recodage
    lus, erreurs = [], []
    parc_txt = "\n".join(f"{c} : {l}" for c, l in list(recodage.etiquettes(ctx).items())[:400])
    for f in fichiers:
        b = f.getvalue()
        if f.name.lower().endswith((".xlsx", ".xlsm")):
            xs = MF.lire_sorties_xlsx(b)
            if xs:
                lus += [depuis_lecture(ctx, x, "Excel", f.name) for x in xs]
                continue
        if not ia.disponible():
            erreurs.append(f"{f.name} : lecture des photos indisponible (assistant IA non configuré).")
            continue
        try:
            r = ia.structure(ia.CONTEXTE_PWC + " Tu lis les fiches de sortie de véhicule de la logistique (souvent "
                             "manuscrites, photographiées de travers). Recopie les chiffres exactement (km, heures, "
                             "dates) ; « 49101 » reste 49101. Un champ laissé en pointillés est vide. Un visa est "
                             "présent s'il y a une signature, des initiales ou un nom dans le cadre. Si la partie retour "
                             "n'est pas remplie, laisse km_retour, date_retour et heure_retour vides, sans rien "
                             "deviner : l'application déduit le retour du compteur de départ de la sortie suivante.",
                             [ia.bloc_fichier(f.name, b, max_px=2200),
                              {"type": "text", "text": f"Parc (code : description) :\n{parc_txt}\n\nLis la ou les "
                                                       "fiche(s) de sortie."}], _OUTIL, max_tokens=4000)
            docid, lien = _archiver(f.name, b)
            for x in r.get("fiches") or []:
                d = depuis_lecture(ctx, x, "Photo (IA)", f.name)
                d["ID_Document"] = lien or docid
                lus.append(d)
        except Exception as e:  # noqa: BLE001
            erreurs.append(f"{f.name} : {e}")
    return lus, erreurs


def _archiver(nom: str, octets: bytes) -> tuple[str, str]:
    """La photo de la fiche est gardée dans Drive (dossier Logistique) quand il est configuré."""
    try:
        import documents
        if not documents.configure():
            return "", ""
        n, o, m = documents.preparer(nom, octets)
        return documents.envoyer(f"Sortie_{date.today():%Y%m%d}_{n}", o, m, "Logistique", "Fiche de sortie véhicule")
    except Exception:  # noqa: BLE001
        return "", ""


COLS_EDIT = ["✓", "Action", "N° fiche", "Date sortie", "Heure sortie", "Code_Parc", "Immatriculation", "Chauffeur",
             "Objet", "Itinéraire", "Km départ", "Km retour", "Carburant servi (L)", "Date retour", "Heure retour",
             "Visa parc auto", "Visa logistique", "Contrôles", "Fichier"]


def _import(ctx, s: pd.DataFrame):
    S = st.session_state.setdefault("sv-imp", {"lignes": [], "v": 0})
    st.caption("Le soir, importez les **fiches de sortie** de la journée : photos des fiches papier (plusieurs à la "
               "fois), PDF, ou le **modèle Excel PWC** (fiche ou Registre du soir). Une fiche qui revient avec le "
               "retour complète la sortie déjà enregistrée.")
    fs = st.file_uploader("Fiches", type=["jpg", "jpeg", "png", "webp", "pdf", "xlsx", "xlsm"],
                          accept_multiple_files=True, key=f"sv-up-{S['v']}", label_visibility="collapsed")
    if fs and st.button(f"📥 Lire {len(fs)} fichier(s)", type="primary", key="sv-lire"):
        with st.spinner("Lecture des fiches… (10 à 20 s par photo)"):
            lus, err = _lire_fichiers(ctx, fs)
        for e in err:
            st.error(e)
        S["lignes"] += lus
        S["v"] += 1
        st.rerun()
    if not S["lignes"]:
        return
    pc = _parc(ctx)
    rows, vus = [], set()
    exs = [_existante(s, r) for r in S["lignes"]]
    sim = {as_text(r["ID_Sortie"]): r for r in s.to_dict("records")} if len(s) else {}
    for i, (r, ex) in enumerate(zip(S["lignes"], exs)):
        if ex:
            sim[ex] = {**sim[ex], **{k: v for k, v in r.items() if as_text(v) != ""}}
        else:
            sim[f"#{i}"] = {**r, "ID_Sortie": f"#{i}", "Statut": _statut(r)}
    deduits, clos = {}, {}
    for aid, bid, v in chainer(list(sim.values())):
        a = sim[aid]
        if bid.startswith("#"):
            clos[int(bid[1:])] = (f"↩️ clôt la sortie du {fmt_date(to_date(a.get('Date sortie')))} restée sans retour "
                                  f"(retour {v['Km retour']:,.0f} km)").replace(",", " ")
        ia_ = int(aid[1:]) if aid.startswith("#") else (exs.index(aid) if aid in exs else None)
        if ia_ is not None:
            deduits[ia_] = v
    for i, (r, ex) in enumerate(zip(S["lignes"], exs)):
        rc = {**r, **deduits.get(i, {}), "ID_Sortie": ex}  # pour les contrôles ; le retour déduit n'est pas saisi
        kd = _n(r.get("Km départ"))
        cle_d = (r.get("Code_Parc"), to_date(r.get("Date sortie")), round(kd / 10) if kd is not None else None)
        doublon = bool(r.get("Code_Parc")) and cle_d in vus
        vus.add(cle_d)
        al = alertes(rc, s, r.get("norme") or pc.get(r["Code_Parc"], {}).get("norme", 0))
        if i in deduits:
            al[al.index("retour déduit du départ suivant (fiche de retour non reçue)")] = (
                f"↩️ retour déduit du départ suivant : {deduits[i]['Km retour']:,.0f} km".replace(",", " "))
        if r.get("doute"):
            al.insert(0, "⚠️ lecture douteuse")
        if r["Code_Parc"] and r["Code_Parc"] not in pc:
            al.insert(0, "véhicule hors parc")
        if doublon:
            al.insert(0, "⚠️ doublon dans cet import (même véhicule, même jour, même km)")
        if i in clos:
            al.insert(0, clos[i])
        rows.append({"✓": not doublon, "Action": "🔄 Compléter" if ex else "➕ Nouvelle", **{c: r.get(c) for c in COLS_EDIT[2:]
                                                                                      if c != "Contrôles"},
                     "Contrôles": " · ".join(al) or "✅", "_ex": ex})
    t = pd.DataFrame(rows)
    for c in ("Date sortie", "Date retour"):
        t[c] = pd.to_datetime(t[c], errors="coerce")
    ed = st.data_editor(t, hide_index=True, width="stretch", key=f"sv-ed-{S['v']}",
                        disabled=["Action", "Contrôles", "Fichier"],
                        column_config={"_ex": None, "✓": st.column_config.CheckboxColumn(width="small"),
                                       "Date sortie": st.column_config.DateColumn(format="DD/MM/YYYY"),
                                       "Date retour": st.column_config.DateColumn(format="DD/MM/YYYY"),
                                       "Code_Parc": st.column_config.SelectboxColumn("Code parc",
                                                                                     options=sorted(pc) + [""]),
                                       "Objet": st.column_config.SelectboxColumn(options=OBJETS + [""]),
                                       "Visa parc auto": st.column_config.SelectboxColumn(options=["Oui", "Non"]),
                                       "Visa logistique": st.column_config.SelectboxColumn(options=["Oui", "Non"]),
                                       "Itinéraire": st.column_config.TextColumn(width="medium"),
                                       "Contrôles": st.column_config.TextColumn(width="large")})
    sel = ed.loc[ed["✓"].astype(bool)]
    n_new, n_up = int((sel["_ex"] == "").sum()), int((sel["_ex"] != "").sum())
    a, b = st.columns([1.4, 1])
    if a.button(f"✅ Enregistrer ({n_new} nouvelle(s), {n_up} retour(s) complété(s))", type="primary",
                disabled=not len(sel), key="sv-go"):
        enregistrer(ctx, s, [{**S["lignes"][i], **{k: v for k, v in r.items() if k in COLS_EDIT[2:]
                                                     and k not in ("Contrôles", "Fichier")}}
                             for i, r in sel.iterrows()], list(sel["_ex"]))
        st.session_state.pop("sv-imp", None)
        st.session_state["sv-msg"] = f"{n_new} sortie(s) enregistrée(s), {n_up} retour(s) complété(s)."
        st.rerun()
    if b.button("Tout effacer", key="sv-raz"):
        st.session_state.pop("sv-imp", None)
        st.rerun()


def _propre(v):
    if v is None:
        return ""
    if isinstance(v, float) and v != v:
        return ""
    if isinstance(v, (pd.Timestamp, datetime)):
        return v.date().isoformat() if not pd.isna(v) else ""
    if isinstance(v, date):
        return v.isoformat()
    return v


def enregistrer(ctx, s: pd.DataFrame, lignes: list[dict], existantes: list[str]):
    store = ctx.get_store()
    pc = _parc(ctx)
    qui, quand = ctx.user.get("Nom", ""), maintenant()
    nouveaux, maj = [], {}
    cols = [c for c in __import__("schema").TABLES[TABLE] if c not in ("ID_Sortie", "Saisi par", "Créé le",
                                                                         "Modifié le", "Statut", "Alertes",
                                                                         "Retour déduit", "Écart retour")]
    for r, ex in zip(lignes, existantes):
        r = {**r, "Code_Parc": as_text(r.get("Code_Parc")).upper()}
        kd, kr = _n(r.get("Km départ")), _n(r.get("Km retour"))
        if kd is not None and kr is not None and kr >= kd:
            r["Km parcourus"] = kr - kd
        val = {c: _propre(r.get(c)) for c in cols}
        if ex:  # retour d'une sortie déjà enregistrée : on complète sans effacer
            old = s.loc[s["ID_Sortie"] == ex].iloc[0].to_dict()
            fus = {c: (val[c] if as_text(val[c]) != "" and as_text(val[c]) != "Non" else old.get(c)) for c in cols}
            fus = {k: _propre(v) for k, v in fus.items()}
            if as_text(old.get("Retour déduit")).startswith("Oui") and _n(r.get("Km retour")) is not None:
                ded, vrai = _n(old.get("Km retour")), _n(r.get("Km retour"))
                fus["Retour déduit"], fus["Écart retour"] = "", ""  # la vraie fiche remplace la déduction
                if ded is not None and abs(vrai - ded) > 5:
                    fus["Écart retour"] = (f"retour réel {vrai:,.0f} km ≠ départ suivant {ded:,.0f} km "
                                           f"({ded - vrai:+,.0f} km non justifiés)").replace(",", " ")
                kd0 = _n(fus.get("Km départ"))
                fus["Km parcourus"] = (vrai - kd0) if kd0 is not None and vrai >= kd0 else fus.get("Km parcourus")
            fus["Statut"] = _statut({**old, **fus, "Statut": old.get("Statut")})
            fus["Alertes"] = " · ".join(alertes({**fus, "ID_Sortie": ex}, s, pc.get(fus["Code_Parc"], {}).get("norme", 0)))
            maj[ex] = {**fus, "Modifié le": quand}
        else:
            val["Statut"] = _statut(val)
            val["Alertes"] = " · ".join(alertes(val, s, r.get("norme") or pc.get(val["Code_Parc"], {}).get("norme", 0)))
            nouveaux.append({"ID_Sortie": nouvel_id(10), **val, "Saisi par": qui, "Créé le": quand, "Modifié le": ""})
    # fiches de retour non transmises : le départ suivant clôt la course précédente
    base = {as_text(r["ID_Sortie"]): {**r, **maj.get(as_text(r["ID_Sortie"]), {})}
            for r in s.to_dict("records")} if len(s) else {}
    base.update({n["ID_Sortie"]: n for n in nouveaux})
    for aid, _bid, v in chainer(list(base.values())):
        rec = {**base[aid], **v}
        rec["Alertes"] = " · ".join(alertes({**rec, "ID_Sortie": aid}, s,
                                            pc.get(as_text(rec.get("Code_Parc")), {}).get("norme", 0)))
        nv = next((n for n in nouveaux if n["ID_Sortie"] == aid), None)
        if nv is not None:
            nv.update({k: _propre(x) for k, x in v.items()}, Alertes=rec["Alertes"])
        else:
            maj[aid] = {**maj.get(aid, {}), **{k: _propre(x) for k, x in v.items()}, "Alertes": rec["Alertes"],
                        "Modifié le": quand}
    if nouveaux:
        store.append(TABLE, nouveaux)
    if maj:
        store.update_many(TABLE, "ID_Sortie", maj)
    ctx.refresh(False)


def _en_mission(ctx, s: pd.DataFrame):
    d = s.loc[s["Statut"] == "En mission"].copy() if len(s) else s
    if not len(d):
        st.success("Tous les véhicules sortis sont rentrés.")
        return
    ch_ = chainer(s.to_dict("records"))
    if ch_:
        idx = s.set_index("ID_Sortie")
        st.warning(f"**{len(ch_)} sortie(s) sans fiche de retour** alors que le véhicule est reparti depuis : le "
                   "compteur de départ suivant donne le retour.", icon="↩️")
        st.dataframe(pd.DataFrame([{
            "Code parc": idx.at[a, "Code_Parc"], "Sortie du": idx.at[a, "ds"], "Km départ": idx.at[a, "Km départ"],
            "Retour déduit (km)": v["Km retour"], "Km parcourus": v["Km parcourus"],
            "Reparti le": to_date(v["Date retour"])} for a, _b, v in ch_]), hide_index=True, width="stretch",
            column_config={"Sortie du": st.column_config.DateColumn(format="DD/MM/YYYY"),
                           "Reparti le": st.column_config.DateColumn(format="DD/MM/YYYY")})
        if ctx.user.get("Rôle") in ROLES_LOG_SAISIE and st.button(
                f"↩️ Clôturer ces {len(ch_)} sortie(s) avec le compteur du départ suivant", key="sv-chain"):
            enregistrer(ctx, s, [], [])
            st.session_state["sv-msg"] = f"{len(ch_)} sortie(s) clôturée(s) par le départ suivant."
            st.rerun()
        d = d.loc[~d["ID_Sortie"].isin([a for a, _b, _v in ch_])]
        if not len(d):
            return
    d["Jours dehors"] = d["ds"].map(lambda x: (date.today() - x.date()).days if pd.notna(x) else None)
    graphs.kpis([{"label": "Véhicules en mission", "valeur": str(len(d))},
                 {"label": "Dehors depuis plus d'un jour", "valeur": str(int((d["Jours dehors"] >= 1).sum()))},
                 {"label": "Le plus ancien", "valeur": f"{int(d['Jours dehors'].max() or 0)} j"}], par_ligne=3)
    st.caption("Complétez le retour ici (ou importez la fiche revenue) : la sortie passe « Rentré ».")
    t = d[["ID_Sortie", "N° fiche", "Code_Parc", "Immatriculation", "Chauffeur", "Objet", "Itinéraire", "Date sortie",
           "Heure sortie", "Jours dehors", "Km départ", "Km retour", "Carburant servi (L)", "Date retour",
           "Heure retour"]].copy()
    t["Date sortie"] = d["ds"]
    t["Date retour"] = pd.to_datetime(t["Date retour"].map(to_date), errors="coerce")
    t = t.sort_values("Jours dehors", ascending=False)
    ed = st.data_editor(t, hide_index=True, width="stretch", key="sv-mission",
                        disabled=["N° fiche", "Code_Parc", "Immatriculation", "Chauffeur", "Objet", "Itinéraire",
                                  "Date sortie", "Heure sortie", "Jours dehors", "Km départ"],
                        column_config={"ID_Sortie": None,
                                       "Date sortie": st.column_config.DateColumn(format="DD/MM/YYYY"),
                                       "Date retour": st.column_config.DateColumn("✏️ Date retour", format="DD/MM/YYYY"),
                                       "Km retour": st.column_config.NumberColumn("✏️ Km retour", format="%d"),
                                       "Heure retour": st.column_config.TextColumn("✏️ Heure retour"),
                                       "Carburant servi (L)": st.column_config.NumberColumn("✏️ Carburant (L)"),
                                       "Jours dehors": st.column_config.NumberColumn(format="%d j")})
    ch = ed.loc[ed["Km retour"].notna() | ed["Date retour"].notna()]
    if ctx.user.get("Rôle") in ROLES_LOG_SAISIE and st.button(f"💾 Enregistrer {len(ch)} retour(s)", type="primary",
                                                              disabled=not len(ch), key="sv-ret"):
        lignes = [{**s.loc[s["ID_Sortie"] == r["ID_Sortie"]].iloc[0].to_dict(),
                   "Km retour": r["Km retour"], "Date retour": r["Date retour"] if pd.notna(r["Date retour"]) else date.today(),
                   "Heure retour": r["Heure retour"], "Carburant servi (L)": r["Carburant servi (L)"]}
                  for r in ch.to_dict("records")]
        enregistrer(ctx, s, lignes, list(ch["ID_Sortie"]))
        st.session_state["sv-msg"] = f"{len(ch)} retour(s) enregistré(s)."
        st.rerun()


def _periode(cle: str) -> tuple[date, date]:
    c1, c2 = st.columns([2, 2], vertical_alignment="bottom")
    p = c1.pills("Période", ["7 jours", "Ce mois-ci", "30 jours", "Mois précédent", "Tout"], default="30 jours",
                 key=f"{cle}-p", label_visibility="collapsed") or "30 jours"
    auj = date.today()
    if p == "7 jours":
        return auj - timedelta(days=6), auj
    if p == "Ce mois-ci":
        return auj.replace(day=1), auj
    if p == "Mois précédent":
        f = auj.replace(day=1) - timedelta(days=1)
        return f.replace(day=1), f
    if p == "Tout":
        return date(2000, 1, 1), auj
    return auj - timedelta(days=29), auj


def _dans(s: pd.DataFrame, du: date, au: date) -> pd.DataFrame:
    if not len(s):
        return s
    return s.loc[(s["Statut"] != "Annulée") & (s["ds"] >= pd.Timestamp(du)) & (s["ds"] <= pd.Timestamp(au))]


def _table_registre(x: pd.DataFrame) -> pd.DataFrame:
    return pd.DataFrame({"N° fiche": x["N° fiche"], "Date sortie": x["ds"].dt.date, "Heure": x["Heure sortie"],
                         "Code parc": x["Code_Parc"], "Immatriculation": x["Immatriculation"],
                         "Chauffeur": x["Chauffeur"], "Objet": x["Objet"], "Itinéraire": x["Itinéraire"],
                         "Km départ": x["Km départ"], "Km retour": x["Km retour"], "Km parcourus": x["Km parcourus"],
                         "Carburant (L)": x["Carburant servi (L)"], "Estimé (L)": x["Carburant estimé (L)"],
                         "Retour": x["dr"].dt.date,
                         "Retour déduit": x["Retour déduit"].map(lambda v: "↩️ déduit" if as_text(v).startswith("Oui") else ""),
                         "Statut": x["Statut"], "Alertes": x["Alertes"],
                         "Fiche": x["ID_Document"]})


def _registre(ctx, s: pd.DataFrame):
    du, au = _periode("sv-reg")
    x = _dans(s, du, au)
    if not len(x):
        st.info("Aucune sortie sur la période.")
        return
    x = x.sort_values(["ds", "Heure sortie"], ascending=False)
    t = graphs.filtres(_table_registre(x), "sv-reg-f", ["Code parc", "Chauffeur", "Objet", "Statut"])
    st.dataframe(t, hide_index=True, width="stretch",
                 column_config={"Date sortie": st.column_config.DateColumn(format="DD/MM/YYYY"),
                                "Retour": st.column_config.DateColumn(format="DD/MM/YYYY"),
                                "Fiche": st.column_config.LinkColumn(display_text="📎"),
                                "Alertes": st.column_config.TextColumn(width="large")})
    import graphes_export as GX
    st.download_button("📊 Registre (Excel)", data=lambda: GX.excel([{"nom": "Sorties", "df": t}]),
                       file_name=f"registre_sorties_{du:%Y%m%d}_{au:%Y%m%d}.xlsx", key="sv-reg-xls")
    if ctx.user.get("Rôle") in ROLES_LOG:
        with st.expander("🚫 Annuler une sortie saisie par erreur"):
            lib = {r["ID_Sortie"]: f"{fmt_date(r['ds'])} · {r['Code_Parc']} · {r['Chauffeur']} · {r['Objet']}"
                   for r in x.to_dict("records")}
            k = st.selectbox("Sortie", list(lib), format_func=lib.get, index=None, key="sv-annul")
            if k and st.button("Annuler cette sortie", key="sv-annul-go"):
                ctx.get_store().update_many(TABLE, "ID_Sortie", {k: {"Statut": "Annulée", "Modifié le": maintenant()}})
                ctx.refresh(False)
                st.session_state["sv-msg"] = "Sortie annulée."
                st.rerun()


def _analyse(ctx, s: pd.DataFrame):
    du, au = _periode("sv-an")
    x = _dans(s, du, au)
    if not len(x):
        st.info("Aucune sortie sur la période.")
        return
    km = x["Km parcourus"].sum()
    cs = x["Carburant servi (L)"].sum()
    est = x["Carburant estimé (L)"].sum()
    al = x.loc[x["Alertes"].map(as_text) != ""]
    sans_visa = x["Alertes"].map(lambda a: "visa manquant" in as_text(a)).sum()
    graphs.kpis([
        {"label": "Sorties", "valeur": str(len(x)), "aide": f"{x['Code_Parc'].nunique()} véhicule(s)"},
        {"label": "Km parcourus", "valeur": fmt_montant(km)},
        {"label": "Carburant servi", "valeur": f"{fmt_montant(cs)} L",
         "delta": f"estimé {fmt_montant(est)} L" if est else None, "neutre": True},
        {"label": "Conso moyenne", "valeur": f"{cs / km * 100:.1f} L/100 km".replace(".", ",") if km and cs else "–"},
        {"label": "En mission", "valeur": str(int((x["Statut"] == "En mission").sum()))},
        {"label": "Sorties sans visa complet", "valeur": str(int(sans_visa)), "inverse": True},
        {"label": "Fiches avec alerte", "valeur": str(len(al)), "inverse": True},
        {"label": "Chauffeurs", "valeur": str(x.loc[x["Chauffeur"] != "", "Chauffeur"].nunique())}], par_ligne=4)
    c1, c2 = st.columns(2)
    with c1:
        g = x.groupby("Code_Parc", as_index=False).agg(km=("Km parcourus", "sum"), n=("ID_Sortie", "count"))
        g["Véhicule"] = g["Code_Parc"].replace("", "?")
        graphs.barres(g, "Véhicule", "km", "Km parcourus par véhicule", "sv-g1", unite="km")
    with c2:
        g = x.assign(Objet=x["Objet"].replace("", "Non précisé")).groupby("Objet", as_index=False)["ID_Sortie"].count()
        graphs.barres(g.rename(columns={"ID_Sortie": "Sorties"}), "Objet", "Sorties", "Sorties par objet de mission",
                      "sv-g2", fmt=",.0f")
    c3, c4 = st.columns(2)
    with c3:
        g = x.assign(Chauffeur=x["Chauffeur"].replace("", "?")).groupby("Chauffeur", as_index=False).agg(
            Sorties=("ID_Sortie", "count"), km=("Km parcourus", "sum"))
        graphs.barres(g, "Chauffeur", "Sorties", "Sorties par chauffeur", "sv-g3", fmt=",.0f")
    with c4:
        g = x.groupby(x["ds"].dt.date, as_index=False)["ID_Sortie"].count()
        g.columns = ["Jour", "Sorties"]
        g["Jour"] = g["Jour"].map(lambda d: f"{d:%d/%m}")
        graphs.barres(g, "Jour", "Sorties", "Sorties par jour", "sv-g4", fmt=",.0f", top=31)
    if len(al):
        graphs.section("Fiches à contrôler", f"{len(al)} sortie(s) avec au moins une alerte.")
        st.dataframe(_table_registre(al)[["N° fiche", "Date sortie", "Code parc", "Chauffeur", "Objet", "Km parcourus",
                                          "Carburant (L)", "Statut", "Alertes"]],
                     hide_index=True, width="stretch",
                     column_config={"Date sortie": st.column_config.DateColumn(format="DD/MM/YYYY"),
                                    "Alertes": st.column_config.TextColumn(width="large")})
