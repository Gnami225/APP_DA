"""Codes officiels du parc PWC : passage des anciens codes (BULL01, PELL01, BE1001…) aux codes officiels
(BUL001, PEL001, BE10001…), et recherche d'un engin par ses caractéristiques.

- Rapprochement : immatriculation, puis n° de châssis / série, puis correspondance établie (engins sans
  identifiant lisible : groupes électrogènes, bétonnières…). Les équipements absents de la liste officielle
  (véhicules légers, pick-up…) gardent leur code.
- Application : le code change partout (parc, lignes de DA, lignes de BC, journal des engins, mouvements de stock,
  pièces administratives, enlèvements) ; l'ancien code est conservé dans le parc (« Ancien code ») et reste reconnu.
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd
import streamlit as st

from logic import as_text

FICHIER = Path(__file__).resolve().parent / "vigieflotte" / "codes_officiels.csv"
# engins sans identifiant utilisable (« ?? », « Na », vide) : ancien code → code officiel, vérifié sur la marque et
# le modèle (liste officielle et parc)
CORRESPONDANCE = {"BETON01": "PAB001", "BETON02": "BET001", "BETON03": "BET002", "BETON04": "BET003",
                  "PUMPB01": "BET004", "PUMPB02": "PAB002", "CITE02": "CIT002", "BULL08": "BUL007",
                  "ECLR01": "ECL001", "GRAD08": "GRD008", "GRELCT01": "GE001", "GRELCT02": "GE002",
                  "GRELCT03": "GE003", "GRELCT04": "GE004"}
# tables et colonnes qui portent un code d'équipement
REFERENCES = {"PARC": ["Code_Parc"], "HISTORIQUE_ARTICLES": ["Code_Parc"], "BC_LIGNES": ["Code_Parc"],
              "LOG_JOURNAL": ["Code_Parc"], "STOCK_MOUVEMENTS": ["Code_Parc"], "PIECES_PARC": ["Code_Parc"],
              "PIECES_HISTO": ["Code_Parc"], "ENLEVEMENTS": ["Véhicule"]}
INUTILES = {"", "NA", "EFFACE", "EFFACÉ"}


def _nid(v) -> str:
    return "".join(c for c in as_text(v).upper() if c.isalnum())


def officiels() -> pd.DataFrame:
    try:
        return pd.read_csv(FICHIER, dtype=str).fillna("")
    except Exception:  # noqa: BLE001
        return pd.DataFrame(columns=["N°", "Code", "ID", "Marque", "Modèle / distinction"])


def _a_categorie(p: pd.DataFrame) -> pd.Series:
    return p["Catégorie"].map(as_text) != "" if "Catégorie" in p else pd.Series(True, index=p.index)


def correspondance(ctx) -> tuple[pd.DataFrame, list[dict]]:
    """(tableau des codes officiels avec l'équipement du parc retrouvé, équipements du parc absents de la liste).

    Seules les fiches du parc logistique (avec catégorie) sont rapprochées. Une ligne SANS catégorie qui porte déjà
    un code officiel (reste de l'ancien onglet PARC des DA) n'est qu'un doublon vide : elle est fusionnée dans la
    fiche retrouvée, ou complétée et intégrée au parc si l'équipement n'y figure pas encore (ex. semi-remorques).
    """
    o = officiels()
    p0 = ctx.load("PARC")
    p0 = p0.loc[p0["Code_Parc"].map(as_text) != ""]
    p = p0.loc[_a_categorie(p0)]
    vides = {as_text(c).strip().upper() for c in p0.loc[~_a_categorie(p0), "Code_Parc"]}
    codes = {as_text(c).strip().upper() for c in p["Code_Parc"]}
    par_imm = {_nid(i): as_text(c).upper() for c, i in zip(p["Code_Parc"], p["Immatriculation"]) if _nid(i)}
    series: dict[str, list[str]] = {}
    for c, s_ in zip(p["Code_Parc"], p["N° série"]):
        if _nid(s_) not in INUTILES:
            series.setdefault(_nid(s_), []).append(as_text(c).upper())
    anciens_codes = {}
    if "Ancien code" in p:
        anciens_codes = {as_text(a).upper(): as_text(c).upper() for c, a in zip(p["Code_Parc"], p["Ancien code"])
                         if as_text(a)}
    inverse = {v: k for k, v in CORRESPONDANCE.items()}
    lignes, pris = [], set()
    for r in o.to_dict("records"):
        nouveau, ident = r["Code"].strip().upper(), _nid(r["ID"])
        ancien, base = "", ""
        if nouveau in codes:
            ancien, base = nouveau, "✅ déjà au code officiel"
        elif ident and ident in par_imm and par_imm[ident] not in pris:
            ancien, base = par_imm[ident], "immatriculation"
        elif ident not in INUTILES and len(series.get(ident, [])) == 1 and series[ident][0] not in pris:
            ancien, base = series[ident][0], "n° de châssis / série"
        elif inverse.get(nouveau, "") in codes and inverse[nouveau] not in pris:
            ancien, base = inverse[nouveau], "marque et modèle (correspondance établie)"
        elif nouveau in vides:
            base = "➕ à intégrer au parc (fiche sans catégorie complétée)"
        else:
            base = "🆕 nouvel équipement (ajouté au parc)"
        if ancien:
            pris.add(ancien)
        lignes.append({"Code officiel": nouveau, "Ancien code": ancien if ancien != nouveau else "",
                       "Rapproché par": base, "Doublon vide fusionné": "oui" if nouveau in vides and ancien else "",
                       "Identifiant (liste)": r["ID"], "Marque": r["Marque"],
                       "Modèle / distinction": r["Modèle / distinction"], "_ancien": ancien,
                       "_vide": nouveau in vides})
    restes = [{"Code": as_text(c), "Catégorie": as_text(k), "Immatriculation": as_text(i)}
              for c, k, i in zip(p["Code_Parc"], p["Catégorie"], p["Immatriculation"])
              if as_text(c).upper() not in pris]
    return pd.DataFrame(lignes), restes


def _categorie_officielle(code: str, modele: str, par_prefixe: dict) -> tuple[str, str]:
    """Catégorie et famille d'un équipement de la liste officielle absent du parc logistique : celles des engins
    du parc de la même famille de codes (PEL → PELLE…), sinon le modèle de la liste."""
    import re
    pre = re.match(r"[A-Z]+", code).group() if re.match(r"[A-Z]+", code) else code
    if pre in par_prefixe:
        return par_prefixe[pre]
    m = modele.upper().strip()
    if "REMORQUE" in m:
        return "SEMI-REMORQUE", "Remorque / citerne"
    return m or pre, ""


def appliquer(ctx, corr: pd.DataFrame) -> dict[str, int]:
    """Change les codes dans toutes les tables. Renvoie le nombre de lignes modifiées par table."""
    store = ctx.get_store()
    a_changer = corr.loc[(corr["_ancien"] != "") & (corr["Ancien code"] != "")]
    m = dict(zip(a_changer["_ancien"].str.upper(), a_changer["Code officiel"]))
    off = officiels().set_index("Code")
    bilan = {}
    for table, cols in REFERENCES.items():
        try:
            df = store.read(table)
        except Exception:  # noqa: BLE001 — table absente : rien à changer
            continue
        if not len(df):
            continue
        n = 0
        if table == "PARC":
            df = df.fillna("")
            if "Ancien code" not in df:
                df["Ancien code"] = ""
            cat = df["Catégorie"].map(as_text) != ""
            # 1. doublons vides (ancien onglet PARC) d'un engin retrouvé : leurs infos complètent la fiche, puis
            #    la ligne vide disparaît (même engin, deux lignes)
            fusion = set(a_changer["Code officiel"]) | set(corr.loc[corr["Rapproché par"].str.startswith("✅"),
                                                                     "Code officiel"])
            for nouveau in fusion:
                vide = df.index[(df["Code_Parc"].map(as_text).str.upper() == nouveau) & ~cat]
                if not len(vide):
                    continue
                anc = next((a for a, nv in m.items() if nv == nouveau), nouveau)
                cible = df.index[(df["Code_Parc"].map(as_text).str.upper() == anc) & cat]
                if len(cible):
                    for col in df.columns:
                        if col in ("Code_Parc", "Actif"):
                            continue
                        if as_text(df.at[cible[0], col]) == "" and as_text(df.at[vide[0], col]) != "":
                            df.at[cible[0], col] = df.at[vide[0], col]
                    df = df.drop(index=vide)
                    cat = df["Catégorie"].map(as_text) != ""
                    n += len(vide)
        for col in cols:
            if col not in df:
                continue
            avant = df[col].map(as_text)
            apres = avant.map(lambda v: m.get(v.strip().upper(), v))
            n += int((apres != avant).sum())
            df[col] = apres
        if table == "PARC":
            for nouveau, ancien in zip(a_changer["Code officiel"], a_changer["_ancien"]):
                k = df["Code_Parc"] == nouveau
                df.loc[k, "Ancien code"] = ancien
                mq, mo = off.at[nouveau, "Marque"], off.at[nouveau, "Modèle / distinction"]
                if mq.strip():  # marque / modèle propres de la liste officielle (engins)
                    df.loc[k, "Marque / Modèle"] = f"{mq} {mo}".strip()
            # 2. équipements de la liste absents du parc logistique : fiche complétée (ligne vide existante) ou créée
            import re
            cat = df["Catégorie"].map(as_text) != ""
            par_prefixe = {}
            for c, k_, f_ in zip(df.loc[cat, "Code_Parc"], df.loc[cat, "Catégorie"], df.loc[cat, "Famille"]
                                 if "Famille" in df else [""] * int(cat.sum())):
                mm = re.match(r"[A-Z]+", as_text(c).upper())
                if mm and as_text(c).upper() in set(off.index):
                    par_prefixe.setdefault(mm.group(), (as_text(k_), as_text(f_)))
            nouveaux = corr.loc[corr["_ancien"] == ""]
            ajout = []
            for r in nouveaux.to_dict("records"):
                code = r["Code officiel"]
                k_, f_ = _categorie_officielle(code, r["Modèle / distinction"], par_prefixe)
                fiche = {"Désignation engin": r["Modèle / distinction"].title() or k_.title(),
                         "Type": r["Modèle / distinction"], "Catégorie": k_, "Famille": f_,
                         "Immatriculation": "" if _nid(r["Identifiant (liste)"]) in INUTILES | {"??"}
                         else r["Identifiant (liste)"],
                         "Marque / Modèle": f"{r['Marque']} {r['Modèle / distinction']}".strip(), "Actif": "TRUE",
                         "Observations": "Complété depuis la liste officielle"}
                ligne = df.index[df["Code_Parc"].map(as_text).str.upper() == code]
                if len(ligne):
                    for col, v in fiche.items():
                        if col in df and (as_text(df.at[ligne[0], col]) == "" or col in ("Catégorie", "Actif")):
                            df.at[ligne[0], col] = v
                    n += 1
                else:
                    ajout.append({"Code_Parc": code, **fiche})
            if ajout:
                df = pd.concat([df, pd.DataFrame(ajout)], ignore_index=True).fillna("")
                n += len(ajout)
        if n:
            store.rewrite(table, df)
            bilan[table] = n
    try:
        ctx.refresh(True, complet=True)  # tout relire : les codes ont changé dans plusieurs tables
    except TypeError:
        ctx.refresh(True)
    return bilan


def vue(ctx):
    """Parc & tarifs › Codes officiels (Logistique, Admin)."""
    corr, restes = correspondance(ctx)
    if not len(corr):
        st.info("Liste des codes officiels introuvable.")
        return
    a_faire = corr.loc[(corr["Ancien code"] != "") | (corr["_ancien"] == "") | (corr["Doublon vide fusionné"] != "")]
    st.caption("Passage aux **codes officiels PWC** (130 équipements). Le code change partout : parc, DA, BC, journal "
               "des engins, mouvements de stock, pièces administratives et enlèvements. L'ancien code reste noté "
               "dans le parc et continue d'être reconnu à la saisie.")
    if not len(a_faire):
        st.success("✅ Le parc utilise déjà les codes officiels.")
    filtre = st.pills("Afficher", ["À changer", "Tout"], default="À changer", key="rc-filtre",
                      label_visibility="collapsed")
    v = a_faire if filtre != "Tout" else corr
    nv = int(corr["_vide"].sum())
    if nv:
        st.info(f"{nv} code(s) officiel(s) existent déjà dans l'onglet PARC **sans catégorie** (reste de l'ancienne app "
                "des DA). Ce ne sont pas de vieux codes : à l'application, chacun est fusionné dans la fiche du parc "
                "logistique retrouvée (même engin), ou complété et intégré au parc s'il n'y figure pas encore "
                "(ex. semi-remorques SMR).")
    st.dataframe(v.drop(columns=["_ancien", "_vide"]), hide_index=True, width="stretch",
                 height=min(36 * len(v) + 40, 520))
    if restes:
        with st.expander(f"{len(restes)} équipement(s) du parc absent(s) de la liste officielle — ils gardent leur code"):
            st.dataframe(pd.DataFrame(restes), hide_index=True, width="stretch")
    if len(a_faire):
        n_ch = int((a_faire["Ancien code"] != "").sum())
        n_new = int((a_faire["_ancien"] == "").sum())
        n_fu = int((a_faire["Doublon vide fusionné"] != "").sum())
        ok = st.checkbox(f"J'ai vérifié la correspondance : changer {n_ch} code(s), fusionner {n_fu} doublon(s) vide(s) "
                         f"et intégrer {n_new} équipement(s) au parc", key="rc-ok")
        if st.button("🔁 Appliquer les codes officiels", type="primary", disabled=not ok, key="rc-go"):
            with st.spinner("Changement des codes dans toutes les tables…"):
                bilan = appliquer(ctx, corr)
            st.session_state["rc-msg"] = "Codes officiels appliqués : " + (", ".join(
                f"{t} {n} ligne(s)" for t, n in bilan.items()) or "rien à changer") + "."
            st.rerun()
    if st.session_state.get("rc-msg"):
        st.success(st.session_state.pop("rc-msg"))


# =========================================================================== choisir un engin à la saisie
def etiquettes(ctx) -> dict[str, str]:
    """Code → libellé de recherche « CODE · catégorie · marque modèle · immat. · châssis · (ancien code) »."""
    p = ctx.load("PARC") if hasattr(ctx, "load") else ctx("PARC")
    out = {}
    for r in p.to_dict("records"):
        c = as_text(r.get("Code_Parc")).strip().upper()
        if not c or as_text(r.get("Actif")).strip().lower() in ("non", "false", "0", "faux"):
            continue
        morceaux = [as_text(r.get("Catégorie")), as_text(r.get("Marque / Modèle")) or as_text(r.get("Désignation engin")),
                    as_text(r.get("Immatriculation")), as_text(r.get("N° série"))]
        anc = as_text(r.get("Ancien code"))
        out[c] = f"{c} · " + " · ".join(x for x in morceaux if x) + (f" · ex-{anc}" if anc else "")
    return dict(sorted(out.items()))


def resoudre(ctx, texte: str) -> str:
    """Code officiel d'un engin à partir de ce qui a été saisi : code, ancien code, immatriculation, n° de série ou
    libellé de la liste. Renvoie le texte tel quel (en majuscules) s'il n'est pas reconnu."""
    t = as_text(texte).strip()
    if not t:
        return ""
    if " · " in t:
        t = t.split(" · ", 1)[0]
    p = ctx.load("PARC") if hasattr(ctx, "load") else ctx("PARC")
    k = _nid(t)
    for col in ("Code_Parc", "Ancien code", "Immatriculation", "N° série"):
        if col not in p:
            continue
        hit = p.loc[p[col].map(_nid) == k, "Code_Parc"]
        if len(hit) and k not in INUTILES:
            return as_text(hit.iloc[0]).upper()
    return t.upper()
