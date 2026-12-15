"""Suivi des travaux : avancement des chantiers à partir du DQE.

- Import du DQE (Excel) : sections, prix et sous-prix, unités, quantités, prix unitaires ; contrôle du total HT.
- Attachements : quantités réalisées constatées par le conducteur de travaux (PK début / fin, côté, photo).
  Accès réservé aux conducteurs de travaux (leurs chantiers), au directeur technique et aux administrateurs. Forfaits suivis en %, provisions en francs.
- Avancement d'une tâche = quantité réalisée cumulée / quantité du marché (plafonné à 100 %, dépassement signalé).
- Avancement du chantier = montant exécuté / montant du marché (moyenne pondérée par les montants).
- Situations (décomptes) : cumul, précédent, période, retenue de garantie, remboursement d'avance, TVA.
"""
from __future__ import annotations

import io
import json
import re
import unicodedata
from datetime import date, timedelta

import pandas as pd
import streamlit as st

import graphs
from logic import as_text, fmt_date, fmt_montant, maintenant, nouvel_id, to_date, to_num
from schema import ROLES_TRAVAUX_SAISIE, ROLES_TRAVAUX_TOUS, ROLES_TRAVAUX_VALID

TYPES = ["Quantité", "Forfait", "Provision"]
COTES = ["", "Gauche", "Droite", "Axe", "Les deux côtés"]
ETATS = ["Non commencée", "En cours", "Terminée", "Dépassement"]
COULEURS_ETAT = {"Non commencée": "#b6b5ae", "En cours": "#f2a600", "Terminée": "#00b894", "Dépassement": "#d63c3c"}


# =========================================================================== lecture du DQE
def _plat(x) -> str:
    s = unicodedata.normalize("NFKD", as_text(x)).encode("ascii", "ignore").decode().upper()
    return " ".join(s.split())


_CODE = re.compile(r"^\d{1,4}[A-Za-z]{0,2}$")


def _est_code(v) -> bool:
    if isinstance(v, (int, float)) and not isinstance(v, bool) and float(v).is_integer():
        return True
    return bool(_CODE.match(as_text(v).strip()))


def _code(v) -> str:
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return as_text(v).strip()


def type_ligne(unite: str) -> str:
    u = _plat(unite).replace(".", "")
    if u in ("FFT", "FF", "FORFAIT", "ENS", "ENSEMBLE"):
        return "Forfait"
    if u in ("PRV", "PROVISION", "PM"):
        return "Provision"
    return "Quantité"


FORMATS_DQE = ["xlsx", "xlsm", "xls", "ods", "csv", "pdf", "docx", "jpg", "jpeg", "png"]


def _feuilles(nom: str, contenu: bytes) -> list[list[list]]:
    """Tableaux du fichier (une liste de lignes par feuille / tableau), pour les formats lisibles sans IA."""
    ext = nom.lower().rsplit(".", 1)[-1]
    if ext in ("xlsx", "xlsm"):
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(contenu), data_only=True)
        return [[list(r) for r in w.iter_rows(values_only=True)] for w in wb.worksheets]
    if ext in ("xls", "ods"):
        f = pd.read_excel(io.BytesIO(contenu), sheet_name=None, header=None, engine="xlrd" if ext == "xls" else "odf")
        return [[[None if pd.isna(v) else v for v in r] for r in d.itertuples(index=False)] for d in f.values()]
    if ext == "csv":
        d = pd.read_csv(io.BytesIO(contenu), sep=None, engine="python", header=None, dtype=str, encoding_errors="ignore")
        def num(v):
            if v is None or (isinstance(v, float) and pd.isna(v)) or not str(v).strip():
                return None
            s = as_text(v).replace("\u202f", "").replace("\xa0", "").replace(" ", "").replace(",", ".")
            if re.match(r"^-?\d+(\.\d+)?$", s):
                return float(s)
            return str(v).strip()
        return [[[num(v) for v in r] for r in d.itertuples(index=False)]]
    if ext == "docx":
        import docx
        doc = docx.Document(io.BytesIO(contenu))
        rows = []
        for tb in doc.tables:
            for r in tb.rows:
                vals = []
                for c in r.cells:
                    s = c.text.strip()
                    x = s.replace("\u202f", "").replace("\xa0", "").replace(" ", "").replace(",", ".")
                    try:
                        vals.append(float(x) if x and re.match(r"^-?\d+(\.\d+)?$", x) else (s or None))
                    except ValueError:
                        vals.append(s or None)
                rows.append(vals)
        return [rows]
    raise ValueError("format à lire avec l'IA")


def lire_dqe(contenu: bytes, nom: str = "dqe.xlsx") -> dict:
    """Lit un DQE (Excel, CSV, Word) sans IA. Renvoie {lignes, intitule, longueur, total_fichier, total_calcule,
    alertes}. Lève une erreur si le tableau n'est pas reconnu (on passe alors par l'IA)."""
    feuilles = _feuilles(nom, contenu)
    rows = next((f for f in feuilles if any("DESIGNATION" in _plat(c) for r in f[:40] for c in r if c)), feuilles[0])
    # ligne d'en-tête : DESIGNATION + Unité + Quantité
    h = next((i for i, r in enumerate(rows[:60])
              if any("DESIGNATION" in _plat(c) for c in r if c) and any(_plat(c).startswith("UNIT") for c in r if c)
              and any(_plat(c).startswith("QUANTIT") for c in r if c)), None)
    if h is None:
        raise ValueError("En-tête introuvable : il faut une ligne avec « Désignation », « Unité » et « Quantité ».")
    entete = [_plat(c) for c in rows[h]]
    ci = {k: next((j for j, c in enumerate(entete) if c.startswith(p)), None)
          for k, p in (("unite", "UNIT"), ("qte", "QUANTIT"), ("pu", "PRIX UNIT"), ("mt", "MONTANT"))}
    if ci["pu"] is None:
        ci["pu"] = next((j for j, c in enumerate(entete) if "PRIX" in c or c.startswith("PU")), None)
    c_num = 0
    c_txt = list(range(1, ci["unite"]))
    intitule, longueur = "", None
    for r in rows[:h]:
        txt = [as_text(c) for c in r if as_text(c)]
        if txt and not intitule:
            intitule = txt[0]
        for j, c in enumerate(r):
            if "LONGUEUR" in _plat(c):
                longueur = next((to_num(x) for x in r[j + 1:] if isinstance(x, (int, float))), None)
    lignes, alertes = [], []
    section, parent = "", None
    total_fichier = None
    fin = False
    for r in rows[h + 1:]:
        r = list(r) + [None] * (len(entete) - len(r))
        tout = " ".join(_plat(c) for c in r if c is not None)
        if not tout.strip():
            continue
        if "RECAPITULATIF" in tout:
            fin = True
        if fin:
            if re.search(r"TOTAL\s+(HT|HTVA|H\.T)", tout) and total_fichier is None:
                total_fichier = next((to_num(c) for c in r[ci["mt"] or 0:] if isinstance(c, (int, float))), None)
            continue
        if tout.startswith("SECTION") or (_plat(r[c_num]).startswith("SECTION")):
            section = " ".join(as_text(c) for c in r if as_text(c)).strip()
            parent = None
            continue
        if "SOUS TOTAL" in tout or "SOUS-TOTAL" in tout or tout.startswith("TOTAL"):
            continue
        unite = as_text(r[ci["unite"]])
        qte, pu = r[ci["qte"]], r[ci["pu"]] if ci["pu"] is not None else None
        a = r[c_num]
        textes = [r[j] for j in c_txt]
        code_sous = next((t for t in textes if _est_code(t)), None)
        libelles = [as_text(t) for t in textes if as_text(t) and not _est_code(t)]
        libelle = " ".join(libelles).strip()
        if not unite and qte in (None, "") and pu in (None, ""):
            if libelle:  # titre d'un prix découpé en sous-prix
                parent = (_code(a) if a is not None else "", libelle)
            continue
        if code_sous is not None:
            code = _code(code_sous)
            des = (f"{parent[1]} — {libelle}" if parent and libelle and (a is None or _code(a) == parent[0])
                   else libelle or (parent[1] if parent else ""))
        else:
            code = _code(a) if a is not None else ""
            des = libelle
            parent = None
        q, p = to_num(qte), to_num(pu)
        mt_f = r[ci["mt"]] if ci["mt"] is not None else None
        m = q * p
        if isinstance(mt_f, (int, float)) and abs(to_num(mt_f) - m) > max(1.0, 0.001 * m):
            alertes.append(f"Prix {code} : montant du fichier {fmt_montant(mt_f)} ≠ quantité × PU {fmt_montant(m)}")
        lignes.append({"Ordre": len(lignes) + 1, "Section": section, "N° prix": code,
                       "Désignation": " ".join(des.split()), "Unité": unite, "Quantité": q, "PU HT": p,
                       "Montant HT": round(m, 2), "Type": type_ligne(unite), "Actif": "TRUE"})
    total = round(sum(l["Montant HT"] for l in lignes), 2)
    if total_fichier is not None and abs(total - total_fichier) > 1:
        alertes.insert(0, f"Total recalculé {fmt_montant(total)} F ≠ total HT du fichier {fmt_montant(total_fichier)} F")
    return {"lignes": lignes, "intitule": intitule, "longueur": longueur, "total_fichier": total_fichier,
            "total_calcule": total, "alertes": alertes}


_OUTIL_DQE = {"name": "dqe", "description": "Contenu du détail quantitatif et estimatif (DQE / BPU-DQE)",
              "input_schema": {"type": "object", "properties": {
                  "intitule": {"type": "string", "description": "intitulé des travaux / du projet"},
                  "maitre_ouvrage": {"type": "string"}, "numero_marche": {"type": "string"},
                  "longueur_ml": {"type": ["number", "null"], "description": "longueur de l'itinéraire en mètres"},
                  "total_ht": {"type": ["number", "null"], "description": "TOTAL HT (HTVA) écrit dans le document"},
                  "lignes": {"type": "array", "items": {"type": "object", "properties": {
                      "section": {"type": "string", "description": "titre de la section / du chapitre, ex. "
                                                                   "« SECTION 300: CHAUSSEE »"},
                      "n_prix": {"type": "string", "description": "n° de prix ou de sous-prix (ex. 310c, 418b)"},
                      "designation": {"type": "string", "description": "désignation complète ; pour un sous-prix, "
                                                                       "« titre du prix — libellé du sous-prix »"},
                      "unite": {"type": "string"}, "quantite": {"type": ["number", "null"]},
                      "pu": {"type": ["number", "null"], "description": "prix unitaire HT"},
                      "montant": {"type": ["number", "null"]}},
                      "required": ["designation"]}}},
                  "required": ["lignes"]}}


def lire_dqe_ia(nom: str, contenu: bytes) -> dict:
    """Lecture d'un DQE par l'IA : PDF, photo, scan, ou tableau Excel / Word de mise en page inhabituelle."""
    import ia
    if nom.lower().endswith(".docx"):
        bloc = {"type": "text", "text": "Contenu du document Word :\n" + "\n".join(
            " ; ".join(as_text(c) for c in r) for f in _feuilles(nom, contenu) for r in f)[:150000]}
    elif nom.lower().endswith((".ods", ".xls")):
        bloc = {"type": "text", "text": "Contenu du tableau :\n" + "\n".join(
            " ; ".join(as_text(c) for c in r) for f in _feuilles(nom, contenu) for r in f)[:150000]}
    else:
        bloc = ia.bloc_fichier(nom, contenu, max_px=2400)
    r = ia.structure(
        "Tu es métreur d'une entreprise de BTP en Côte d'Ivoire. Tu lis un DQE (détail quantitatif et estimatif) "
        "ou un BPU-DQE et tu recopies TOUTES les lignes de prix, dans l'ordre, sans en sauter ni en inventer : "
        "section, n° de prix, désignation, unité, quantité, prix unitaire HT, montant. Ignore les sous-totaux, "
        "le récapitulatif, la TVA et les totaux (mais donne le TOTAL HT dans total_ht). Un prix découpé en "
        "sous-prix (a, b, c…) donne une ligne par sous-prix, avec « titre — libellé ». Quantités et prix tels "
        "qu'écrits (nombres, sans espaces ni « F »). Lignes à quantité 0 incluses.",
        [bloc, {"type": "text", "text": "Lis ce DQE."}], _OUTIL_DQE, max_tokens=32000)
    lignes = []
    section = ""
    for x in r.get("lignes") or []:
        section = as_text(x.get("section")) or section
        q, p, m = to_num(x.get("quantite")), to_num(x.get("pu")), to_num(x.get("montant"))
        if not p and q and m:
            p = m / q
        if not q and not p and m:  # forfait / provision donné en montant seul
            q, p = 1.0, m
        u = as_text(x.get("unite"))
        lignes.append({"Ordre": len(lignes) + 1, "Section": section, "N° prix": as_text(x.get("n_prix")),
                       "Désignation": " ".join(as_text(x.get("designation")).split()), "Unité": u, "Quantité": q,
                       "PU HT": p, "Montant HT": round(q * p, 2), "Type": type_ligne(u), "Actif": "TRUE"})
    total = round(sum(l["Montant HT"] for l in lignes), 2)
    tf = to_num(r.get("total_ht")) or None
    alertes = []
    if tf and abs(total - tf) > max(1.0, 0.0005 * tf):
        alertes.append(f"Total recalculé {fmt_montant(total)} F ≠ total HT lu dans le document {fmt_montant(tf)} F : "
                       "vérifiez les lignes signalées avant d'enregistrer.")
    return {"lignes": lignes, "intitule": as_text(r.get("intitule")), "longueur": r.get("longueur_ml"),
            "total_fichier": tf, "total_calcule": total, "alertes": alertes, "par_ia": True,
            "maitre_ouvrage": as_text(r.get("maitre_ouvrage")), "numero_marche": as_text(r.get("numero_marche"))}


# =========================================================================== données
def marche(ctx, ch: str) -> dict:
    m = ctx.load("MARCHES")
    x = m.loc[m["Chantier"].map(as_text) == ch]
    return x.iloc[-1].to_dict() if len(x) else {}


def dqe(ctx, ch: str) -> pd.DataFrame:
    d = ctx.load("DQE")
    d = d.loc[(d["Chantier"].map(as_text) == ch) & (d["Actif"].map(as_text).str.upper() != "FALSE")].copy()
    for c in ("Quantité", "PU HT", "Montant HT", "Ordre"):
        d[c] = d[c].map(to_num).astype(float)
    d["Type"] = d["Type"].map(lambda t: as_text(t) if as_text(t) in TYPES else "Quantité")
    return d.sort_values("Ordre")


def attachements(ctx, ch: str | None = None) -> pd.DataFrame:
    a = ctx.load("ATTACHEMENTS")
    a = a.loc[a["Statut"].map(as_text) != "Rejeté"].copy()
    if ch:
        a = a.loc[a["Chantier"].map(as_text) == ch]
    a["q"] = a["Quantité"].map(to_num).astype(float)
    a["d"] = a["Date"].map(to_date)
    a["valide"] = a["Statut"].map(as_text) == "Validé"
    return a


def avancement(ctx, ch: str, au: date | None = None, provisoire: bool = False,
               d: pd.DataFrame | None = None, a: pd.DataFrame | None = None) -> pd.DataFrame:
    """Une ligne par prix : réalisé cumulé, avancement (0-1, plafonné), montant exécuté (plafonné), état."""
    d = dqe(ctx, ch) if d is None else d.copy()
    a = attachements(ctx, ch) if a is None else a
    x = a if provisoire else a.loc[a["valide"]]
    if au is not None:
        x = x.loc[x["d"].map(lambda v: v is not None and v <= au)]
    cum = x.groupby(x["ID_Ligne"].map(as_text))["q"].sum()
    d["Réalisé"] = d["ID_Ligne"].map(as_text).map(cum).fillna(0.0)
    d["Avancement"] = [min(1.0, r / q) if q > 0 else 0.0 for r, q in zip(d["Réalisé"], d["Quantité"])]
    d["Exécuté HT"] = d["Avancement"] * d["Montant HT"]
    d["Dépassement"] = [max(0.0, r - q) if q > 0 else 0.0 for r, q in zip(d["Réalisé"], d["Quantité"])]
    d["État"] = ["Dépassement" if dp > 1e-9 else "Terminée" if av >= 1 - 1e-9 else "En cours" if r > 0
                 else "Non commencée" for dp, av, r in zip(d["Dépassement"], d["Avancement"], d["Réalisé"])]
    return d


def taux(av: pd.DataFrame) -> float:
    tot = av["Montant HT"].sum()
    return float(av["Exécuté HT"].sum() / tot) if tot else 0.0


def planning(m: dict) -> dict:
    try:
        return json.loads(as_text(m.get("Planning")) or "{}")
    except (ValueError, TypeError):
        return {}


def prevu(av: pd.DataFrame, plan: dict, au: date) -> float | None:
    """Avancement prévu à une date : chaque section progresse linéairement entre ses dates de début et de fin."""
    if not plan:
        return None
    tot = av["Montant HT"].sum()
    if not tot:
        return None
    s = 0.0
    for sec, mt in av.groupby("Section")["Montant HT"].sum().items():
        p = plan.get(sec) or {}
        d0, d1 = to_date(p.get("début")), to_date(p.get("fin"))
        if not d0 or not d1:
            return None
        f = 0.0 if au < d0 else 1.0 if au >= d1 else (au - d0).days / max(1, (d1 - d0).days)
        s += mt * f
    return s / tot


def pk(v) -> float | None:
    """« 0+350 » → 350 m ; « 1+200,5 » → 1200,5 ; « 350 » → 350."""
    t = as_text(v).replace(" ", "").replace(",", ".")
    if not t:
        return None
    m = re.match(r"^(\d+)\+(\d+(?:\.\d+)?)$", t)
    if m:
        return float(m.group(1)) * 1000 + float(m.group(2))
    try:
        return float(t)
    except ValueError:
        return None


def fmt_pk(v) -> str:
    x = to_num(v)
    if as_text(v) == "":
        return ""
    k, m = divmod(x, 1000)
    return f"{int(k)}+{m:03.0f}"


def _pct(x) -> str:
    return "–" if x is None else f"{x * 100:.1f} %".replace(".", ",")


# =========================================================================== accès
def chantiers_accessibles(ctx) -> list[str]:
    role = ctx.user.get("Rôle")
    tous = list(ctx.refs()["chantiers"])
    if role in ROLES_TRAVAUX_TOUS:  # directeur technique et administrateurs : tous les chantiers
        return tous
    mien = [c.strip() for c in as_text(ctx.user.get("Chantier")).split(",") if c.strip()]
    if role == "Conducteur de travaux" and not mien:
        return tous
    return [c for c in mien if c in tous] or mien


def nb_a_valider(ctx) -> int:
    if ctx.user.get("Rôle") not in ROLES_TRAVAUX_VALID:
        return 0
    a = ctx.load("ATTACHEMENTS")
    chs = set(chantiers_accessibles(ctx))
    return int(((a["Statut"].map(as_text) == "Saisi") & a["Chantier"].map(as_text).isin(chs)).sum())


# =========================================================================== onglet
def onglet_travaux(ctx):
    noms = ctx.refs()["chantiers"]
    role = ctx.user.get("Rôle")
    chs = chantiers_accessibles(ctx)
    if not chs:
        st.warning("Aucun chantier rattaché à votre compte : demandez à l'administrateur de renseigner votre chantier.")
        return
    m_all = ctx.load("MARCHES")
    avec_dqe = set(ctx.load("DQE")["Chantier"].map(as_text))
    options = (["__tous__"] if len(chs) > 1 else []) + sorted(chs, key=lambda c: (c not in avec_dqe,
                                                                                  noms.get(c, c)))
    if st.session_state.get("trv-msg"):
        st.success(st.session_state.pop("trv-msg"))
    if st.session_state.get("trv-msg-log"):
        m = st.session_state.pop("trv-msg-log")
        (st.warning if m.startswith("⚠️") else st.info)(("🚜 " if not m.startswith("⚠️") else "") + m)
    ch = st.selectbox("Chantier", options, key="trv-ch",
                      format_func=lambda c: "🏗️ Vue d'ensemble de tous les chantiers" if c == "__tous__" else
                      (f"{noms.get(c, c)}" + ("" if c in avec_dqe else "  (DQE à importer)")),
                      label_visibility="collapsed")
    if ch == "__tous__":
        vue_ensemble(ctx, [c for c in chs if c in avec_dqe])
        return
    vues = []
    if role in ROLES_TRAVAUX_SAISIE:
        vues.append("📝 Saisie du jour")
    if role in ROLES_TRAVAUX_VALID:  # saisies validées d'office : l'écran n'apparaît que s'il reste des saisies
        a = ctx.load("ATTACHEMENTS")
        n = int(((a["Statut"].map(as_text) == "Saisi") & (a["Chantier"].map(as_text) == ch)).sum())
        if n:
            vues.append(f"✅ Validation ({n})")
    vues += ["📊 Avancement", "📑 Rapport de chantier", "🧾 Situations"]
    if role in ROLES_TRAVAUX_VALID:
        vues.append("⚙️ Marché & DQE")
    if ch not in avec_dqe:
        if role in ROLES_TRAVAUX_VALID:
            st.info("Aucun DQE pour ce chantier : importez-le pour commencer le suivi.")
            vue_marche(ctx, ch)
        else:
            st.info("Le DQE de ce chantier n'est pas encore importé (conducteur de travaux ou administrateur).")
        return
    cle = f"trv-vue-{ch}"
    defaut = vues[0]
    v = st.segmented_control("Vue", vues, default=None if cle in st.session_state else defaut, key=cle,
                             label_visibility="collapsed") or defaut
    if v.startswith("✅") and not any(x == v for x in vues):
        v = next(x for x in vues if x.startswith("✅"))
    import journal_chantier as JC
    if v.startswith("📝"):
        JC.vue_journee(ctx, ch)
    elif v.startswith("📑"):
        JC.vue_rapport(ctx, ch)
    elif v.startswith("✅"):
        vue_validation(ctx, ch)
    elif v.startswith("📊"):
        vue_avancement(ctx, ch)
    elif v.startswith("🧾"):
        vue_situations(ctx, ch)
    else:
        vue_marche(ctx, ch)


# ---------------------------------------------------------------------------- saisie
def _unite_saisie(t: str, u: str) -> str:
    return "% réalisé" if t == "Forfait" else "F CFA" if t == "Provision" else u


def vue_saisie(ctx, ch: str):
    d = dqe(ctx, ch)
    a = attachements(ctx, ch)
    av = avancement(ctx, ch, provisoire=True, d=d, a=a)
    av = av.loc[av["Montant HT"] > 0]
    c1, c2, c3 = st.columns([1.2, 2.6, 1.6], vertical_alignment="bottom")
    jour = c1.date_input("Date des travaux", value=date.today(), max_value=date.today(), format="DD/MM/YYYY",
                         key=f"trv-j-{ch}")
    secs = list(dict.fromkeys(av["Section"]))
    fs = c2.multiselect("Sections", secs, key=f"trv-sec-{ch}", placeholder="Toutes les sections",
                        format_func=lambda s: s[:45])
    recent = set(a.loc[a["d"].map(lambda x: x is not None and x >= jour - timedelta(days=14)), "ID_Ligne"]
                 .map(as_text))
    en_cours = c3.toggle("Tâches en cours seulement", value=bool(recent) or bool((av["Réalisé"] > 0).any()),
                         key=f"trv-enc-{ch}", help="Tâches commencées et pas terminées, ou travaillées ces 14 "
                                                  "derniers jours")
    x = av
    if fs:
        x = x.loc[x["Section"].isin(fs)]
    if en_cours:
        x = x.loc[(x["ID_Ligne"].map(as_text).isin(recent)) | (x["État"] == "En cours")]
        if not len(x):
            st.caption("Aucune tâche en cours : décochez « Tâches en cours seulement » pour voir tout le DQE.")
    deja = a.loc[a["d"].map(lambda z: z == jour)]
    if len(deja):
        st.caption(f"Déjà saisi pour le {jour:%d/%m/%Y} : " + " · ".join(
            f"{as_text(n)} {as_text(dz)[:30]} : {fmt_montant(q, 2)} {as_text(u)} ({as_text(s)})"
            for n, dz, q, u, s in deja[["N° prix", "Désignation", "q", "Unité", "Statut"]].itertuples(index=False)))
    v = st.session_state.get(f"trv-v-{ch}", 0)
    t = pd.DataFrame({"N°": x["N° prix"].map(as_text), "Désignation": x["Désignation"].map(as_text),
                      "Réalisé ce jour": None,
                      "Saisir en": [_unite_saisie(tp, as_text(u)) for tp, u in zip(x["Type"], x["Unité"])],
                      "Avancement": x["Avancement"],
                      "Reste": [max(0.0, q - r) if tp == "Quantité" else (1 - av_) * 100 if tp == "Forfait"
                                else max(0.0, (q - r) * p) for tp, q, r, av_, p in
                                zip(x["Type"], x["Quantité"], x["Réalisé"], x["Avancement"], x["PU HT"])],
                      "PK début": "", "PK fin": "", "Côté": "", "Observation": "",
                      "Section": x["Section"].str.replace(r"^SECTION\s*", "", regex=True).str[:30],
                      "_id": x["ID_Ligne"].map(as_text)})
    t["Réalisé ce jour"] = t["Réalisé ce jour"].astype(float)
    st.caption("Tapez la **quantité réalisée aujourd'hui** sur chaque tâche travaillée (forfait : % du jour ; "
               "provision : montant en F). PK au format 0+350. Les tâches non remplies sont ignorées.")
    ed = st.data_editor(t, hide_index=True, width="stretch", key=f"trv-ed-{ch}-{v}",
                        height=min(38 * (len(t) + 1) + 3, 560),
                        disabled=["Section", "N°", "Désignation", "Saisir en", "Avancement", "Reste"],
                        column_config={"_id": None,
                                       "N°": st.column_config.TextColumn(width="small"),
                                       "Désignation": st.column_config.TextColumn(width="medium"),
                                       "Avancement": st.column_config.ProgressColumn(format="percent", min_value=0,
                                                                                     max_value=1, width="small"),
                                       "Reste": st.column_config.NumberColumn(format="%.2f", width="small"),
                                       "Réalisé ce jour": st.column_config.NumberColumn(
                                           "✏️ Réalisé ce jour", min_value=0, format="%.2f",
                                           help="Quantité réalisée aujourd'hui, dans l'unité « Saisir en »"),
                                       "PK début": st.column_config.TextColumn(width="small"),
                                       "PK fin": st.column_config.TextColumn(width="small"),
                                       "Côté": st.column_config.SelectboxColumn(options=COTES, width="small")})
    photo = st.file_uploader("Photo des travaux (facultatif)", type=["jpg", "jpeg", "png"], key=f"trv-ph-{ch}-{v}")
    ok = ed.loc[ed["Réalisé ce jour"].map(to_num) > 0]
    info = d.set_index(d["ID_Ligne"].map(as_text))
    alertes, lignes = [], []
    for r in ok.to_dict("records"):
        s = info.loc[r["_id"]]
        q = to_num(r["Réalisé ce jour"])
        if s["Type"] == "Forfait":
            q = q / 100 * (s["Quantité"] or 1)
        elif s["Type"] == "Provision":
            q = q / s["PU HT"] if s["PU HT"] else 0
        p0, p1 = pk(r["PK début"]), pk(r["PK fin"])
        if (as_text(r["PK début"]) and p0 is None) or (as_text(r["PK fin"]) and p1 is None):
            alertes.append(f"{r['N°']} : PK illisible (format attendu 0+350)")
        reste = float(av.loc[av["ID_Ligne"].map(as_text) == r["_id"], "Quantité"].iloc[0]
                      - av.loc[av["ID_Ligne"].map(as_text) == r["_id"], "Réalisé"].iloc[0])
        if s["Type"] == "Quantité" and q > reste + 1e-9:
            alertes.append(f"{r['N°']} {as_text(s['Désignation'])[:40]} : dépasse la quantité du marché "
                           f"(reste {fmt_montant(max(reste, 0), 2)} {as_text(s['Unité'])}) — travaux supplémentaires "
                           "à prévoir (avenant)")
        lignes.append({"s": s, "q": q, "p0": p0, "p1": p1, "r": r})
    for al in alertes:
        st.warning(al)
    valide_direct = ctx.user.get("Rôle") in ROLES_TRAVAUX_VALID
    if st.button(f"Enregistrer l'attachement ({len(lignes)} tâche(s))", type="primary", disabled=not lignes,
                 key=f"trv-go-{ch}-{v}"):
        lien = ""
        if photo is not None:
            import documents
            if documents.configure():
                try:
                    nom, octets, mime = documents.preparer(photo.name, photo.getvalue())
                    _, lien = documents.envoyer(f"{ch}_{jour:%Y%m%d}_{nom}", octets, mime, "Travaux",
                                                f"Attachement {ch} du {jour:%d/%m/%Y}")
                except Exception:  # noqa: BLE001
                    lien = ""
        qui, quand = ctx.user["Nom"], maintenant()
        rows = [{"ID_Attachement": nouvel_id(10), "Chantier": ch, "Date": jour.isoformat(),
                 "ID_Ligne": as_text(l["s"]["ID_Ligne"]), "N° prix": as_text(l["s"]["N° prix"]),
                 "Désignation": as_text(l["s"]["Désignation"]), "Unité": as_text(l["s"]["Unité"]),
                 "Quantité": round(l["q"], 4), "PK début": l["p0"] if l["p0"] is not None else "",
                 "PK fin": l["p1"] if l["p1"] is not None else "", "Côté": as_text(l["r"]["Côté"]),
                 "Observation": as_text(l["r"]["Observation"]), "Photo": lien, "Saisi par": qui, "Créé le": quand,
                 "Statut": "Validé" if valide_direct else "Saisi",
                 "Validé par": qui if valide_direct else "", "Validé le": quand if valide_direct else "",
                 "Motif": ""} for l in lignes]
        ctx.get_store().append("ATTACHEMENTS", rows)
        ctx.refresh()
        st.session_state[f"trv-v-{ch}"] = v + 1
        st.session_state["trv-msg"] = (f"Attachement du {jour:%d/%m/%Y} enregistré : {len(rows)} tâche(s)"
                                       + (" (validé)." if valide_direct else ", en attente de validation."))
        st.rerun()


# ---------------------------------------------------------------------------- validation
def vue_validation(ctx, ch: str):
    a = ctx.load("ATTACHEMENTS")
    x = a.loc[(a["Statut"].map(as_text) == "Saisi") & (a["Chantier"].map(as_text) == ch)].copy()
    if not len(x):
        st.success("Aucun attachement en attente de validation pour ce chantier. 👍")
        return
    x = x.sort_values(["Date", "Créé le"])
    v = st.session_state.get(f"trv-val-v-{ch}", 0)
    t = pd.DataFrame({"✓": True, "Date": x["Date"].map(fmt_date), "N°": x["N° prix"].map(as_text),
                      "Désignation": x["Désignation"].map(as_text), "Quantité": x["Quantité"].map(to_num),
                      "Unité": x["Unité"].map(as_text),
                      "PK": [f"{fmt_pk(p0)} → {fmt_pk(p1)}" if as_text(p0) or as_text(p1) else "" for p0, p1 in
                             zip(x["PK début"], x["PK fin"])],
                      "Côté": x["Côté"].map(as_text), "Observation": x["Observation"].map(as_text),
                      "Photo": x["Photo"].map(as_text), "Saisi par": x["Saisi par"].map(as_text),
                      "_id": x["ID_Attachement"].map(as_text)})
    st.caption(f"{len(t)} ligne(s) d'attachement à valider. Corrigez une quantité si besoin, décochez ce que vous ne "
               "validez pas, puis validez ou rejetez la sélection.")
    ed = st.data_editor(t, hide_index=True, width="stretch", key=f"trv-val-{ch}-{v}",
                        height=min(38 * (len(t) + 1) + 3, 520),
                        disabled=[c for c in t.columns if c not in ("✓", "Quantité")],
                        column_config={"_id": None, "✓": st.column_config.CheckboxColumn(width="small"),
                                       "Quantité": st.column_config.NumberColumn(min_value=0, format="%.2f"),
                                       "Photo": st.column_config.LinkColumn(display_text="📷 voir"),
                                       "Désignation": st.column_config.TextColumn(width="large")})
    sel = ed.loc[ed["✓"]]
    c1, c2, c3 = st.columns([1.2, 2, 1.2], vertical_alignment="bottom")
    motif = c2.text_input("Motif du rejet", key=f"trv-motif-{ch}-{v}", placeholder="obligatoire pour rejeter")
    qui, quand = ctx.user["Nom"], maintenant()
    if c1.button(f"✅ Valider ({len(sel)})", type="primary", disabled=not len(sel), key=f"trv-ok-{ch}-{v}",
                 width="stretch"):
        avant = dict(zip(t["_id"], t["Quantité"]))
        ch_ = {r["_id"]: {"Statut": "Validé", "Validé par": qui, "Validé le": quand,
                          **({"Quantité": float(r["Quantité"])} if to_num(r["Quantité"]) != to_num(avant[r["_id"]])
                             else {})} for r in sel.to_dict("records")}
        ctx.get_store().update_many("ATTACHEMENTS", "ID_Attachement", ch_)
        ctx.refresh()
        st.session_state[f"trv-val-v-{ch}"] = v + 1
        st.session_state["trv-msg"] = f"{len(ch_)} ligne(s) d'attachement validée(s)."
        st.rerun()
    if c3.button(f"Rejeter ({len(sel)})", disabled=not len(sel) or not motif.strip(), key=f"trv-rej-{ch}-{v}",
                 width="stretch"):
        ctx.get_store().update_many("ATTACHEMENTS", "ID_Attachement",
                                    {i: {"Statut": "Rejeté", "Validé par": qui, "Validé le": quand,
                                         "Motif": motif.strip()} for i in sel["_id"]})
        ctx.refresh()
        st.session_state[f"trv-val-v-{ch}"] = v + 1
        st.session_state["trv-msg"] = f"{len(sel)} ligne(s) rejetée(s)."
        st.rerun()


# ---------------------------------------------------------------------------- avancement
def vue_avancement(ctx, ch: str):
    noms = ctx.refs()["chantiers"]
    m = marche(ctx, ch)
    d = dqe(ctx, ch)
    a = attachements(ctx, ch)
    av = avancement(ctx, ch, d=d, a=a)
    avp = avancement(ctx, ch, provisoire=True, d=d, a=a)
    av = av.loc[av["Montant HT"] > 0]
    avp = avp.loc[avp["Montant HT"] > 0]
    t_val, t_prov = taux(av), taux(avp)
    plan = planning(m)
    t_prev = prevu(av, plan, date.today())
    tot = av["Montant HT"].sum()
    n_att = int((a["Statut"].map(as_text) == "Saisi").sum())
    dern = a["d"].dropna().max() if len(a) else None
    graphs.kpis([
        {"label": "Avancement du chantier", "valeur": _pct(t_val),
         "delta": (f"{(t_val - t_prev) * 100:+.1f} pts / prévu".replace(".", ",") if t_prev is not None else None),
         "aide": "Montant exécuté (attachements validés) / montant du marché : moyenne pondérée par les montants"},
        {"label": "Avec saisies non validées", "valeur": _pct(t_prov),
         "aide": f"{n_att} ligne(s) d'attachement en attente de validation"},
        {"label": "Montant exécuté HT", "valeur": f"{fmt_montant(av['Exécuté HT'].sum())} F",
         "aide": f"Marché : {fmt_montant(tot)} F HT"},
        {"label": "Reste à exécuter HT", "valeur": f"{fmt_montant(tot - av['Exécuté HT'].sum())} F"},
        {"label": "Prévu à ce jour", "valeur": _pct(t_prev),
         "aide": "Selon le planning par section (⚙️ Marché & DQE). Vide si aucun planning."},
        {"label": "Tâches terminées", "valeur": f"{int((av['État'].isin(['Terminée', 'Dépassement'])).sum())} / "
                                                f"{len(av)}"},
        {"label": "Dépassements", "valeur": str(int((av["État"] == "Dépassement").sum())),
         "aide": "Quantité réalisée supérieure au marché : travaux supplémentaires / avenant"},
        {"label": "Dernier attachement", "valeur": fmt_date(dern) if dern else "–"}], par_ligne=4)
    graphs.section("Avancement par section", "Chaque section pèse son montant dans le marché.")
    sec = av.groupby("Section", sort=False).agg(**{"Montant HT": ("Montant HT", "sum"),
                                                   "Exécuté HT": ("Exécuté HT", "sum")}).reset_index()
    sec["Avancement"] = (sec["Exécuté HT"] / sec["Montant HT"]).fillna(0)
    sec["Poids"] = sec["Montant HT"] / tot if tot else 0
    sec["Libellé"] = sec["Section"].str.replace(r"^SECTION\s*", "", regex=True).str.strip()
    c1, c2 = st.columns(2)
    with c1:
        graphs.jauge_barres(sec.rename(columns={"Libellé": "Section ", "Avancement": "Avancement "}), "Section ",
                            "Avancement ", "Avancement par section", f"trv-js-{ch}")
    with c2:
        courbe = _courbe(a, d, plan)
        if len(courbe) > 1:
            graphs.lignes(courbe, "Date", "Série", "Avancement (%)", "Courbe d'avancement" +
                          (" : réalisé / prévu" if plan else " (cumul des attachements validés)"), f"trv-cs-{ch}",
                          unite="%")
        else:
            st.caption("La courbe d'avancement apparaîtra après quelques jours d'attachements validés.")
    st.dataframe(pd.DataFrame({"Section": sec["Libellé"], "Poids": sec["Poids"], "Montant HT": sec["Montant HT"],
                               "Exécuté HT": sec["Exécuté HT"].round(0), "Avancement": sec["Avancement"]}),
                 hide_index=True, width="stretch",
                 column_config={"Poids": st.column_config.ProgressColumn("Poids dans le marché", format="percent",
                                                                         min_value=0, max_value=1),
                                "Avancement": st.column_config.ProgressColumn(format="percent", min_value=0,
                                                                              max_value=1),
                                "Montant HT": st.column_config.NumberColumn(format="localized"),
                                "Exécuté HT": st.column_config.NumberColumn(format="localized")})
    _schema_pk(a, d, m, ch)
    graphs.section("Détail par tâche")
    f1, f2 = st.columns([2, 1.4])
    fe = f1.pills("État", ETATS, selection_mode="multi", key=f"trv-et-{ch}", label_visibility="collapsed")
    q = f2.text_input("Recherche", key=f"trv-q-{ch}", placeholder="N° de prix, désignation…",
                      label_visibility="collapsed")
    x = av
    if fe:
        x = x.loc[x["État"].isin(fe)]
    if q.strip():
        x = x.loc[(x["N° prix"].map(as_text) + " " + x["Désignation"].map(as_text)).str.lower()
                  .str.contains(q.strip().lower(), regex=False)]
    st.dataframe(pd.DataFrame({
        "Section": x["Section"].str.replace(r"^SECTION\s*", "", regex=True).str[:24], "N°": x["N° prix"],
        "Désignation": x["Désignation"], "Unité": x["Unité"], "Marché": x["Quantité"], "Réalisé": x["Réalisé"],
        "Avancement": x["Avancement"], "Poids": x["Montant HT"] / tot if tot else 0, "Montant HT": x["Montant HT"],
        "Exécuté HT": x["Exécuté HT"].round(0), "État": x["État"]}), hide_index=True, width="stretch",
        height=min(38 * (len(x) + 1) + 3, 520),
        column_config={"Marché": st.column_config.NumberColumn(format="%.2f"),
                       "Réalisé": st.column_config.NumberColumn(format="%.2f"),
                       "Avancement": st.column_config.ProgressColumn(format="percent", min_value=0, max_value=1),
                       "Poids": st.column_config.NumberColumn("Poids", format="percent"),
                       "Montant HT": st.column_config.NumberColumn(format="localized"),
                       "Exécuté HT": st.column_config.NumberColumn(format="localized"),
                       "Désignation": st.column_config.TextColumn(width="large")})
    _exports_avancement(ctx, ch, noms.get(ch, ch), m, av, sec, a, d, plan, t_val, t_prov, t_prev)


def _courbe(a: pd.DataFrame, d: pd.DataFrame, plan: dict) -> pd.DataFrame:
    x = a.loc[a["valide"] & a["d"].notna()]
    tot = d.loc[d["Montant HT"] > 0, "Montant HT"].sum()
    if not len(x) or not tot:
        return pd.DataFrame(columns=["Date", "Série", "Avancement (%)"])
    info = d.set_index(d["ID_Ligne"].map(as_text))
    jours = sorted(set(x["d"]))
    if len(jours) > 60:  # une valeur par semaine au-delà de deux mois
        jours = sorted({j - timedelta(days=j.weekday()) for j in jours} | {jours[-1]})
    rows = []
    for j in jours:
        cum = x.loc[x["d"] <= j].groupby(x["ID_Ligne"].map(as_text))["q"].sum()
        ex = 0.0
        for i, c in cum.items():
            if i in info.index:
                q, mt = info.at[i, "Quantité"], info.at[i, "Montant HT"]
                ex += min(1.0, c / q) * mt if q else 0
        rows.append({"Date": j.isoformat(), "Série": "Réalisé", "Avancement (%)": round(ex / tot * 100, 2)})
        if plan:
            av0 = d.loc[d["Montant HT"] > 0].assign(**{"Exécuté HT": 0.0})
            p = prevu(av0, plan, j)
            if p is not None:
                rows.append({"Date": j.isoformat(), "Série": "Prévu", "Avancement (%)": round(p * 100, 2)})
    return pd.DataFrame(rows)


def _schema_pk(a: pd.DataFrame, d: pd.DataFrame, m: dict, ch: str):
    import altair as alt
    x = a.loc[a["valide"]].copy()
    x["p0"], x["p1"] = x["PK début"].map(lambda v: to_num(v) if as_text(v) else None), \
        x["PK fin"].map(lambda v: to_num(v) if as_text(v) else None)
    x = x.dropna(subset=["p0", "p1"])
    if not len(x):
        return
    graphs.section("Schéma linéaire de l'itinéraire",
                   "Tronçons réalisés par tâche, d'après les PK des attachements validés.")
    lg = to_num(m.get("Longueur (ml)")) or float(max(x["p0"].max(), x["p1"].max()))
    x["tache"] = (x["N° prix"].map(as_text) + " " + x["Désignation"].map(as_text).str[:38]).str.strip()
    x["debut"], x["fin"] = x[["p0", "p1"]].min(axis=1), x[["p0", "p1"]].max(axis=1)
    x["cote"] = x["Côté"].map(lambda c: as_text(c) or "—")
    x["troncon"] = [f"{fmt_pk(p0)} → {fmt_pk(p1)}" for p0, p1 in zip(x["debut"], x["fin"])]
    x["jour"] = x["d"].map(fmt_date)
    x = x[["tache", "debut", "fin", "cote", "troncon", "jour", "q"]]
    ordre = list(dict.fromkeys(x.sort_values("debut")["tache"]))
    ch_ = alt.Chart(x).mark_bar(cornerRadius=3, opacity=.88).encode(
        y=alt.Y("tache:N", sort=ordre, title=None, scale=alt.Scale(paddingInner=0.35),
                axis=alt.Axis(labelLimit=300)),
        x=alt.X("debut:Q", scale=alt.Scale(domain=[0, lg]), title="PK (m)"), x2="fin:Q",
        color=alt.Color("cote:N", title=None, legend=alt.Legend(orient="top"),
                        scale=alt.Scale(range=["#257de0", "#f47230", "#00b894", "#6a4ce2", "#b6b5ae"])),
        tooltip=[alt.Tooltip("tache:N", title="Tâche"), alt.Tooltip("troncon:N", title="Tronçon"),
                 alt.Tooltip("cote:N", title="Côté"), alt.Tooltip("jour:N", title="Date"),
                 alt.Tooltip("q:Q", title="Quantité", format=",.2f")])
    st.altair_chart(ch_.properties(height=alt.Step(30)), width="stretch")
    st.caption(f"Itinéraire de 0 à {fmt_pk(lg)} ({fmt_montant(lg)} ml).")


def _exports_avancement(ctx, ch, nom_ch, m, av, sec, a, d, plan, t_val, t_prov, t_prev):
    import achats
    param = achats.params(ctx)
    courbe = _courbe(a, d, plan)

    def pdf_() -> bytes:
        import graphes_export as GX
        import pdf
        kp = [("Avancement", _pct(t_val)), ("Avec non validés", _pct(t_prov)), ("Prévu à ce jour", _pct(t_prev)),
              ("Montant exécuté HT", f"{fmt_montant(av['Exécuté HT'].sum())} F"),
              ("Marché HT", f"{fmt_montant(av['Montant HT'].sum())} F"),
              ("Reste HT", f"{fmt_montant(av['Montant HT'].sum() - av['Exécuté HT'].sum())} F"),
              ("Tâches terminées", f"{int(av['État'].isin(['Terminée', 'Dépassement']).sum())} / {len(av)}"),
              ("Dépassements", str(int((av['État'] == 'Dépassement').sum())))]
        g = [GX.png_barres(sec.assign(**{"Avancement (%)": sec["Avancement"] * 100}), "Libellé", "Avancement (%)",
                           "Avancement par section (%)", "%")]
        if len(courbe) > 1:
            g.append(GX.png_empile(courbe.loc[courbe["Série"] == "Réalisé"], "Date", "Série", "Avancement (%)",
                                   "Avancement cumulé (%)", "%"))
        texte = "Tâches en dépassement de quantité (avenant à prévoir) :\n" + "\n".join(
            f"• {as_text(n)} {as_text(ds)} : {fmt_montant(r, 2)} réalisés pour {fmt_montant(q, 2)} {as_text(u)}"
            for n, ds, r, q, u in av.loc[av["État"] == "Dépassement", ["N° prix", "Désignation", "Réalisé",
                                                                       "Quantité", "Unité"]].itertuples(index=False)) \
            if (av["État"] == "Dépassement").any() else ""
        return pdf.build_rapport_graphique("RAPPORT D'AVANCEMENT DES TRAVAUX",
                                           f"{as_text(m.get('Intitulé')) or nom_ch} — situation au "
                                           f"{date.today():%d/%m/%Y}", kp, [("Avancement", g)], param, texte)

    def xls_() -> bytes:
        import graphes_export as GX
        t = pd.DataFrame({"Section": av["Section"], "N° prix": av["N° prix"], "Désignation": av["Désignation"],
                          "Unité": av["Unité"], "Quantité marché": av["Quantité"], "PU HT": av["PU HT"],
                          "Montant HT": av["Montant HT"], "Réalisé": av["Réalisé"],
                          "Avancement %": (av["Avancement"] * 100).round(2), "Exécuté HT": av["Exécuté HT"].round(0),
                          "État": av["État"]})
        s = pd.DataFrame({"Section": sec["Libellé"], "Montant HT": sec["Montant HT"],
                          "Exécuté HT": sec["Exécuté HT"].round(0), "Avancement %": (sec["Avancement"] * 100).round(2)})
        f = [{"nom": "Par section", "df": s, "graphe": {"type": "barres", "cat": "Section", "vals": ["Avancement %"],
                                                        "titre": "Avancement par section (%)"}},
             {"nom": "Par tâche", "df": t}]
        at = a.loc[a["valide"]]
        if len(at):
            f.append({"nom": "Attachements", "df": at[["Date", "N° prix", "Désignation", "Unité", "Quantité",
                                                       "PK début", "PK fin", "Côté", "Observation", "Saisi par",
                                                       "Validé par"]]})
        return GX.excel(f)
    graphs.section("Exporter")
    c1, c2 = st.columns(2)
    c1.download_button("📄 Rapport d'avancement (PDF)", pdf_, file_name=f"avancement_{ch}_{date.today():%Y%m%d}.pdf",
                       mime="application/pdf", key=f"trv-pdf-{ch}", width="stretch")
    c2.download_button("📊 Avancement détaillé (Excel)", xls_, file_name=f"avancement_{ch}_{date.today():%Y%m%d}.xlsx",
                       key=f"trv-xls-{ch}", width="stretch")
    import remontees
    remontees.section_journaux(ctx, date.today() - timedelta(days=6), date.today(), [ch], f"trv-jr-{ch}",
                               "📓 Journal de chantier — 7 derniers jours")


# ---------------------------------------------------------------------------- vue d'ensemble
def vue_ensemble(ctx, chs: list[str]):
    noms = ctx.refs()["chantiers"]
    if not chs:
        st.info("Aucun chantier n'a encore de DQE importé.")
        return
    lignes = []
    a_all = attachements(ctx)
    import remontees
    jr7 = remontees.par_chantier(ctx, date.today() - timedelta(days=6), date.today(), chs)
    for c in chs:
        m = marche(ctx, c)
        a = a_all.loc[a_all["Chantier"].map(as_text) == c]
        av = avancement(ctx, c, a=a)
        av = av.loc[av["Montant HT"] > 0]
        p = prevu(av, planning(m), date.today())
        dern = a["d"].dropna().max() if len(a) else None
        jr = jr7.loc[jr7["Code"] == c] if len(jr7) else jr7
        lignes.append({"Chantier": noms.get(c, c), "Marché HT": av["Montant HT"].sum(),
                       "Exécuté HT": av["Exécuté HT"].sum(), "Avancement": taux(av),
                       "Prévu": p if p is not None else float("nan"),
                       "À valider": int((a["Statut"].map(as_text) == "Saisi").sum()),
                       "Dernier attachement": fmt_date(dern) if dern else "",
                       "Dernier journal": fmt_date(jr["Dernier journal"].iloc[0]) if len(jr) else "",
                       "Journaux 7 j": int(jr["Journaux"].iloc[0]) if len(jr) else 0,
                       "Effectif moyen 7 j": jr["Effectif moyen"].iloc[0] if len(jr) else None,
                       "Gasoil 7 j (L)": jr["Gasoil consommé (L)"].iloc[0] if len(jr) else None})
    t = pd.DataFrame(lignes)
    tot = t["Marché HT"].sum()
    prevu_txt = t["Prévu"].map(lambda x: f"{x * 100:.0f} %" if pd.notna(x) else "—")
    graphs.kpis([{"label": "Chantiers suivis", "valeur": str(len(t))},
                 {"label": "Portefeuille HT", "valeur": f"{fmt_montant(tot)} F"},
                 {"label": "Exécuté HT", "valeur": f"{fmt_montant(t['Exécuté HT'].sum())} F"},
                 {"label": "Avancement global", "valeur": _pct(t["Exécuté HT"].sum() / tot if tot else 0),
                  "aide": "Pondéré par le montant des marchés"}], par_ligne=4)
    graphs.jauge_barres(t, "Chantier", "Avancement", "Avancement par chantier", "trv-ens")
    st.dataframe(t.assign(Prévu=prevu_txt), hide_index=True, width="stretch",
                 column_config={"Avancement": st.column_config.ProgressColumn(format="percent", min_value=0,
                                                                              max_value=1),
                                "Marché HT": st.column_config.NumberColumn(format="localized"),
                                "Exécuté HT": st.column_config.NumberColumn(format="localized"),
                                "Gasoil 7 j (L)": st.column_config.NumberColumn(format="localized")})
    remontees.section_journaux(ctx, date.today() - timedelta(days=6), date.today(), chs, "trv-ens-jr",
                               "📓 Journaux de chantier — 7 derniers jours")


# ---------------------------------------------------------------------------- situations
def _calcul_situation(ctx, ch: str, du: date | None, au: date, m: dict) -> dict:
    d = dqe(ctx, ch)
    a = attachements(ctx, ch)
    cum = avancement(ctx, ch, au=au, d=d, a=a)
    prec = avancement(ctx, ch, au=du - timedelta(days=1), d=d, a=a) if du else cum.assign(
        **{"Réalisé": 0.0, "Avancement": 0.0, "Exécuté HT": 0.0})
    t = cum[["ID_Ligne", "Section", "N° prix", "Désignation", "Unité", "Quantité", "PU HT", "Montant HT",
             "Type"]].copy()
    plaf = lambda r, q: min(r, q) if q > 0 else 0.0  # noqa: E731  (au-delà du marché : avenant)
    t["Qté précédente"] = [plaf(r, q) for r, q in zip(prec["Réalisé"], prec["Quantité"])]
    t["Qté cumulée"] = [plaf(r, q) for r, q in zip(cum["Réalisé"], cum["Quantité"])]
    t["Qté période"] = t["Qté cumulée"] - t["Qté précédente"]
    t["Précédent HT"] = prec["Exécuté HT"].values
    t["Cumul HT"] = cum["Exécuté HT"].values
    t["Période HT"] = t["Cumul HT"] - t["Précédent HT"]
    cumul, precedent = float(t["Cumul HT"].sum()), float(t["Précédent HT"].sum())
    periode = cumul - precedent
    rg = to_num(m.get("Retenue garantie %"))
    avance = to_num(m.get("Avance démarrage (F)"))
    ra = to_num(m.get("Remboursement avance %"))
    s = ctx.load("SITUATIONS")
    deja = s.loc[(s["Chantier"].map(as_text) == ch) & (s["Statut"].map(as_text) != "Annulée"), "Remboursement avance"] \
        .map(to_num).sum()
    remb = min(periode * ra / 100, max(0.0, avance - deja)) if avance and ra else 0.0
    retenue = periode * rg / 100
    tva_taux = to_num(m.get("Taux TVA %")) if as_text(m.get("Taux TVA %")) else 18.0
    tva = (periode - remb) * tva_taux / 100
    net_ht = periode - retenue - remb
    tot = cum.loc[cum["Montant HT"] > 0, "Montant HT"].sum()
    return {"lignes": t, "cumul": cumul, "precedent": precedent, "periode": periode, "retenue": retenue,
            "remb": remb, "tva": tva, "tva_taux": tva_taux, "rg": rg, "ra": ra, "net_ht": net_ht,
            "net_ttc": periode - retenue - remb + tva, "avancement": cumul / tot if tot else 0.0}


def vue_situations(ctx, ch: str):
    import achats
    noms = ctx.refs()["chantiers"]
    m = marche(ctx, ch)
    s = ctx.load("SITUATIONS")
    s = s.loc[(s["Chantier"].map(as_text) == ch) & (s["Statut"].map(as_text) != "Annulée")].copy()
    s["_au"] = s["Période au"].map(to_date)
    s = s.sort_values("_au")
    dern = s["_au"].dropna().max() if len(s) else None
    n = len(s) + 1
    c1, c2, c3 = st.columns(3)
    debut_def = (dern + timedelta(days=1)) if dern else (to_date(m.get("Date début")) or None)
    au_def = date.today()
    du = c1.date_input("Période du", value=debut_def, format="DD/MM/YYYY", key=f"trv-s-du-{ch}",
                       help="Vide : depuis le début des travaux") if debut_def else None
    if not debut_def:
        c1.caption("Période du : début des travaux (1ʳᵉ situation)")
    au = c2.date_input("Période au", value=au_def, max_value=date.today(), format="DD/MM/YYYY",
                       key=f"trv-s-au-{ch}")
    r = _calcul_situation(ctx, ch, du, au, m)
    c3.metric(f"Situation N° {n} — avancement cumulé", _pct(r["avancement"]))
    graphs.kpis([{"label": "Cumul exécuté HT", "valeur": f"{fmt_montant(r['cumul'])} F"},
                 {"label": "Situations précédentes HT", "valeur": f"{fmt_montant(r['precedent'])} F"},
                 {"label": "Travaux de la période HT", "valeur": f"{fmt_montant(r['periode'])} F"},
                 {"label": "Net à payer TTC", "valeur": f"{fmt_montant(r['net_ttc'])} F"}], par_ligne=4)
    rec = pd.DataFrame([
        ("Travaux de la période HT", r["periode"]),
        (f"Retenue de garantie ({r['rg']:g} %)", -r["retenue"]),
        (f"Remboursement de l'avance ({r['ra']:g} %)", -r["remb"]),
        ("Net HT", r["net_ht"]),
        (f"TVA {r['tva_taux']:g} % (sur période − remboursement d'avance)", r["tva"]),
        ("NET À PAYER TTC", r["net_ttc"])], columns=["Décompte", "Montant (F)"])
    st.dataframe(rec, hide_index=True, width="stretch",
                 column_config={"Montant (F)": st.column_config.NumberColumn(format="localized")})
    st.caption("Taux réglables dans ⚙️ Marché & DQE. Les quantités au-delà du marché ne sont pas payées en "
               "situation (avenant nécessaire).")
    lig = r["lignes"]
    vis = lig.loc[(lig["Qté cumulée"] > 0)]
    with st.expander(f"Détail des {len(vis)} prix exécutés"):
        st.dataframe(vis[["N° prix", "Désignation", "Unité", "Quantité", "PU HT", "Qté précédente", "Qté période",
                          "Qté cumulée", "Précédent HT", "Période HT", "Cumul HT"]], hide_index=True, width="stretch",
                     column_config={c: st.column_config.NumberColumn(format="localized") for c in
                                    ("PU HT", "Précédent HT", "Période HT", "Cumul HT")})
    param = achats.params(ctx)
    nom_ch = noms.get(ch, ch)
    num = f"SIT-{ch}-{n:02d}"
    info = {"N° situation": num, "Période du": du.isoformat() if du else "", "Période au": au.isoformat(),
            "Chantier": nom_ch, "Intitulé": as_text(m.get("Intitulé")), "Maître d'ouvrage": as_text(m.get(
                "Maître d'ouvrage")), "N° marché": as_text(m.get("N° marché")), "Établie par": ctx.user["Nom"]}

    def pdf_sit() -> bytes:
        import pdf
        return pdf.build_situation_pdf(info, r, param)

    def pdf_att() -> bytes:
        import pdf
        a = attachements(ctx, ch)
        x = a.loc[a["valide"] & a["d"].map(lambda v: v is not None and v <= au and (du is None or v >= du))]
        return pdf.build_attachement_pdf(info, x.sort_values(["Date", "N° prix"]).to_dict("records"), param)

    def xls_() -> bytes:
        import graphes_export as GX
        return GX.excel([{"nom": "Décompte", "df": rec},
                         {"nom": "Détail", "df": vis.drop(columns=["ID_Ligne"])}])
    c1, c2, c3, c4 = st.columns(4)
    c1.download_button("📄 Situation (PDF)", pdf_sit, file_name=f"{num}.pdf", mime="application/pdf",
                       key=f"trv-s-pdf-{ch}", width="stretch")
    c2.download_button("📄 Attachement de la période (PDF)", pdf_att, file_name=f"attachement_{num}.pdf",
                       mime="application/pdf", key=f"trv-a-pdf-{ch}", width="stretch")
    c3.download_button("📊 Situation (Excel)", xls_, file_name=f"{num}.xlsx", key=f"trv-s-xls-{ch}", width="stretch")
    if ctx.user.get("Rôle") in ROLES_TRAVAUX_VALID and c4.button(
            f"Enregistrer la situation N° {n}", type="primary", key=f"trv-s-go-{ch}", width="stretch",
            disabled=r["periode"] <= 0, help="Fige la situation : la suivante partira du lendemain de « Période au »"):
        ctx.get_store().append("SITUATIONS", [{
            "ID_Situation": nouvel_id(10), "Chantier": ch, "N° situation": num,
            "Période du": du.isoformat() if du else "", "Période au": au.isoformat(),
            "Cumul HT": round(r["cumul"]), "Précédent HT": round(r["precedent"]), "Montant période HT": round(r["periode"]),
            "Retenue garantie": round(r["retenue"]), "Remboursement avance": round(r["remb"]),
            "Net HT": round(r["net_ht"]), "TVA": round(r["tva"]), "Net TTC": round(r["net_ttc"]),
            "Avancement %": round(r["avancement"] * 100, 2), "Établie le": maintenant(),
            "Établie par": ctx.user["Nom"], "Statut": "Établie"}])
        ctx.refresh()
        st.session_state["trv-msg"] = f"Situation {num} enregistrée."
        st.rerun()
    if len(s):
        graphs.section("Situations établies")
        st.dataframe(s[["N° situation", "Période du", "Période au", "Montant période HT", "Retenue garantie",
                        "Remboursement avance", "Net TTC", "Avancement %", "Établie par"]]
                     .assign(**{"Période du": s["Période du"].map(fmt_date), "Période au": s["Période au"].map(fmt_date)}),
                     hide_index=True, width="stretch",
                     column_config={c: st.column_config.NumberColumn(format="localized") for c in
                                    ("Montant période HT", "Retenue garantie", "Remboursement avance", "Net TTC")})


# ---------------------------------------------------------------------------- marché & DQE
def vue_marche(ctx, ch: str):
    noms = ctx.refs()["chantiers"]
    m = marche(ctx, ch)
    graphs.section("Importer le DQE", "Excel (.xlsx, .xls), LibreOffice (.ods), CSV, Word, PDF ou photo / scan. "
                                      "Les tableaux standards sont lus directement ; les autres documents sont lus "
                                      "par l'IA, qui renseigne aussi l'intitulé, le maître d'ouvrage et le n° de "
                                      "marché.")
    f = st.file_uploader("DQE", type=FORMATS_DQE, key=f"trv-dqe-{ch}", label_visibility="collapsed")
    if f is not None:
        import ia
        sig = (f.name, getattr(f, "size", 0))
        if st.session_state.get(f"trv-dqe-sig-{ch}") != sig:  # nouveau fichier : lecture
            st.session_state.pop(f"trv-dqe-res-{ch}", None)
            res, err = None, ""
            try:
                res = lire_dqe(f.getvalue(), f.name)
                if len(res["lignes"]) < 3 or res["alertes"][:1] and res["alertes"][0].startswith("Total recalculé"):
                    err, res = "tableau incomplet ou total différent", None if ia.disponible() else res
            except Exception as exc:  # noqa: BLE001
                err = str(exc)
            if res is None:
                if ia.disponible():
                    with st.spinner("Lecture du DQE par l'IA (1 à 2 minutes pour un gros document)…"):
                        try:
                            res = lire_dqe_ia(f.name, f.getvalue())
                        except Exception as exc:  # noqa: BLE001
                            st.error(f"Lecture par l'IA impossible : {exc}")
                else:
                    st.error(f"Lecture impossible ({err}) et IA non configurée : importez le DQE au format Excel.")
            st.session_state[f"trv-dqe-sig-{ch}"] = sig
            if res:
                st.session_state[f"trv-dqe-res-{ch}"] = res
        res = st.session_state.get(f"trv-dqe-res-{ch}")
        if res:
            lg = pd.DataFrame(res["lignes"])
            actives = lg.loc[lg["Montant HT"] > 0] if len(lg) else lg
            ok_total = res["total_fichier"] is None or abs(res["total_calcule"] - res["total_fichier"]) <= max(
                1.0, 0.0005 * (res["total_fichier"] or 0))
            graphs.kpis([{"label": "Prix lus", "valeur": str(len(lg)), "aide": f"dont {len(actives)} avec un montant"},
                         {"label": "Lecture", "valeur": "🤖 IA" if res.get("par_ia") else "📄 directe"},
                         {"label": "Total recalculé HT", "valeur": f"{fmt_montant(res['total_calcule'])} F"},
                         {"label": "Contrôle du total", "valeur": "✅ conforme" if ok_total else "⚠️ écart",
                          "aide": (f"Total HT du document : {fmt_montant(res['total_fichier'])} F"
                                   if res["total_fichier"] is not None else "Total HT du document non trouvé")}],
                        par_ligne=4)
            for al in res["alertes"][:8]:
                st.warning(al)
            if res.get("par_ia"):
                st.caption("Lu par l'IA : vérifiez et corrigez directement dans le tableau (quantités, prix, unités) "
                           "avant d'enregistrer.")
            ed = st.data_editor(lg[["Section", "N° prix", "Désignation", "Unité", "Quantité", "PU HT", "Type"]],
                                hide_index=True, width="stretch", height=340,
                                key=f"trv-dqe-ed-{ch}-{abs(hash((f.name, getattr(f, 'size', 0), bool(res.get('par_ia')))))}",
                                num_rows="dynamic",
                                column_config={"PU HT": st.column_config.NumberColumn(format="localized"),
                                               "Quantité": st.column_config.NumberColumn(format="%.3f"),
                                               "Type": st.column_config.SelectboxColumn(options=TYPES, required=True),
                                               "Désignation": st.column_config.TextColumn(width="large")})
            corr = []
            for i, x in enumerate(ed.to_dict("records")):
                q, p = to_num(x.get("Quantité")), to_num(x.get("PU HT"))
                corr.append({"Ordre": i + 1, "Section": as_text(x.get("Section")), "N° prix": as_text(x.get("N° prix")),
                             "Désignation": as_text(x.get("Désignation")), "Unité": as_text(x.get("Unité")),
                             "Quantité": q, "PU HT": p, "Montant HT": round(q * p, 2),
                             "Type": as_text(x.get("Type")) or type_ligne(x.get("Unité")), "Actif": "TRUE"})
            res = {**res, "lignes": [c for c in corr if c["Désignation"]],
                   "total_calcule": round(sum(c["Montant HT"] for c in corr), 2)}
            st.session_state[f"trv-dqe-final-{ch}"] = res
            if not res.get("par_ia") and ia.disponible() and st.button("🤖 Relire avec l'IA", key=f"trv-dqe-ia-{ch}",
                                                                        help="Si la lecture directe est incomplète"):
                with st.spinner("Lecture du DQE par l'IA…"):
                    st.session_state[f"trv-dqe-res-{ch}"] = lire_dqe_ia(f.name, f.getvalue())
                st.rerun()
    else:
        st.session_state.pop(f"trv-dqe-sig-{ch}", None)
        st.session_state.pop(f"trv-dqe-res-{ch}", None)
        st.session_state.pop(f"trv-dqe-final-{ch}", None)
    res = st.session_state.get(f"trv-dqe-final-{ch}") if f is not None else None
    graphs.section("Marché")
    with st.form(f"trv-marche-{ch}"):
        c1, c2 = st.columns(2)
        intitule = c1.text_input("Intitulé", value=as_text(m.get("Intitulé")) or (res or {}).get("intitule", "")
                                 or noms.get(ch, ch))
        mo = c2.text_input("Maître d'ouvrage", value=as_text(m.get("Maître d'ouvrage")) or (res or {}).get(
            "maitre_ouvrage", ""))
        c1, c2, c3 = st.columns(3)
        nm = c1.text_input("N° marché", value=as_text(m.get("N° marché")) or (res or {}).get("numero_marche", ""))
        lg_ = c2.number_input("Longueur de l'itinéraire (ml)", min_value=0.0,
                              value=float(to_num(m.get("Longueur (ml)")) or to_num((res or {}).get("longueur")) or 0))
        tva = c3.number_input("Taux TVA (%)", min_value=0.0, max_value=100.0,
                              value=float(to_num(m.get("Taux TVA %")) if as_text(m.get("Taux TVA %")) else 18.0))
        c1, c2, c3 = st.columns(3)
        rg = c1.number_input("Retenue de garantie (%)", min_value=0.0, max_value=100.0,
                             value=float(to_num(m.get("Retenue garantie %")) if as_text(m.get("Retenue garantie %"))
                                         else 5.0))
        av_ = c2.number_input("Avance de démarrage (F)", min_value=0.0, value=float(to_num(m.get("Avance démarrage (F)"))),
                              step=1_000_000.0)
        ra = c3.number_input("Remboursement de l'avance (% de chaque situation)", min_value=0.0, max_value=100.0,
                             value=float(to_num(m.get("Remboursement avance %"))))
        c1, c2 = st.columns(2)
        d0 = c1.date_input("Date de début des travaux", value=to_date(m.get("Date début")), format="DD/MM/YYYY")
        d1 = c2.date_input("Date de fin prévue", value=to_date(m.get("Date fin")), format="DD/MM/YYYY")
        lib = "Enregistrer le marché" + (" et le DQE importé" if res else "")
        go = st.form_submit_button(lib, type="primary")
    if go:
        store = ctx.get_store()
        qui, quand = ctx.user["Nom"], maintenant()
        if res:
            tout = ctx.load("DQE")
            anciens = tout.loc[tout["Chantier"].map(as_text) == ch]
            cle = {(as_text(n), _plat(dz)): as_text(i) for n, dz, i in
                   zip(anciens["N° prix"], anciens["Désignation"], anciens["ID_Ligne"])}
            nouv = []
            for l in res["lignes"]:
                i = cle.pop((as_text(l["N° prix"]), _plat(l["Désignation"])), None) or nouvel_id(10)
                nouv.append({"ID_Ligne": i, "Chantier": ch, **l})
            # lignes disparues du nouveau DQE : gardées inactives (leurs attachements restent consultables)
            garde = anciens.loc[anciens["ID_Ligne"].map(as_text).isin(set(cle.values()))].assign(Actif="FALSE")
            reste = tout.loc[tout["Chantier"].map(as_text) != ch]
            store.rewrite("DQE", pd.concat([reste, garde, pd.DataFrame(nouv)], ignore_index=True))
        val = {"Intitulé": intitule.strip(), "Maître d'ouvrage": mo.strip(), "N° marché": nm.strip(),
               "Longueur (ml)": lg_, "Taux TVA %": tva, "Retenue garantie %": rg, "Avance démarrage (F)": av_,
               "Remboursement avance %": ra, "Date début": d0.isoformat() if d0 else "",
               "Date fin": d1.isoformat() if d1 else "",
               "Montant HT": (res["total_calcule"] if res else to_num(m.get("Montant HT")))}
        if res:
            val.update({"Importé le": quand, "Importé par": qui, "Fichier DQE": f.name if f is not None else ""})
        if m:
            store.update_many("MARCHES", "Chantier", {ch: val})
        else:
            store.append("MARCHES", [{"Chantier": ch, "Planning": "", **val}])
        ctx.refresh()
        for k_ in ("res", "final", "sig"):
            st.session_state.pop(f"trv-dqe-{k_}-{ch}", None)
        st.session_state["trv-msg"] = ("Marché enregistré" + (f" et DQE importé ({len(res['lignes'])} prix)." if res
                                                              else "."))
        st.rerun()
    d = dqe(ctx, ch)
    if not len(d):
        return
    graphs.section("Planning prévisionnel (facultatif)",
                   "Dates de début et de fin par section : l'app en déduit l'avancement prévu et la courbe "
                   "prévu / réalisé.")
    plan = planning(m)
    secs = list(dict.fromkeys(d.loc[d["Montant HT"] > 0, "Section"]))
    t = pd.DataFrame({"Section": secs, "Début": [to_date((plan.get(s) or {}).get("début")) for s in secs],
                      "Fin": [to_date((plan.get(s) or {}).get("fin")) for s in secs]})
    ed = st.data_editor(t, hide_index=True, width="stretch", key=f"trv-plan-{ch}",
                        disabled=["Section"],
                        column_config={"Début": st.column_config.DateColumn(format="DD/MM/YYYY"),
                                       "Fin": st.column_config.DateColumn(format="DD/MM/YYYY")})
    if st.button("Enregistrer le planning", key=f"trv-plan-go-{ch}"):
        iso = lambda x: pd.Timestamp(x).date().isoformat() if x is not None and pd.notna(x) else ""  # noqa: E731
        p = {r["Section"]: {"début": iso(r["Début"]), "fin": iso(r["Fin"])} for r in ed.to_dict("records")}
        if m:
            ctx.get_store().update_many("MARCHES", "Chantier", {ch: {"Planning": json.dumps(p, ensure_ascii=False)}})
        else:
            ctx.get_store().append("MARCHES", [{"Chantier": ch, "Planning": json.dumps(p, ensure_ascii=False)}])
        ctx.refresh()
        st.session_state["trv-msg"] = "Planning enregistré."
        st.rerun()
