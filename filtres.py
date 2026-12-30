"""Filtres automatiques sur tous les tableaux de consultation de l'app (st.dataframe).

Chaque tableau d'au moins 6 lignes reçoit un bouton « Filtrer » :
- recherche dans tout le tableau ;
- cases à cocher pour les colonnes à valeurs répétées (statut, chantier, fournisseur, type…) ;
- plage de dates et plage de valeurs pour les colonnes de dates et de nombres.
Le nombre de lignes affichées / total et le nombre de filtres actifs restent visibles. Les tableaux de saisie
(st.data_editor) ne sont pas filtrés : filtrer une grille qu'on modifie ferait perdre des lignes à l'enregistrement.
"""
from __future__ import annotations

import hashlib
import os
import sys
from datetime import date, datetime

import pandas as pd
import streamlit as st
from streamlit.delta_generator import DeltaGenerator

SEUIL = 6           # lignes minimum pour proposer des filtres
MAX_COLONNES = 12   # colonnes filtrables proposées (les autres restent couvertes par la recherche)
MAX_MODALITES = 60  # au-delà, une colonne texte n'a pas de cases à cocher (la recherche suffit)
_ORIG = DeltaGenerator.dataframe


def _site() -> str:
    """Endroit du code qui affiche le tableau (fichier:ligne) : identifie le tableau d'une exécution à l'autre."""
    f = sys._getframe(2)
    for _ in range(10):
        if f is None:
            break
        fn = f.f_code.co_filename
        if not fn.endswith(("filtres.py", "theme.py")) and "site-packages" not in fn:
            return f"{os.path.basename(fn)}:{f.f_lineno}"
        f = f.f_back
    return "?"


def _est_date(s: pd.Series) -> bool:
    if pd.api.types.is_datetime64_any_dtype(s):
        return True
    v = s.dropna()
    return len(v) > 0 and isinstance(v.iloc[0], (date, datetime, pd.Timestamp))


def _colonnes(df: pd.DataFrame, cachees: set) -> list[tuple[str, str]]:
    out = []
    for c in df.columns:
        if c in cachees or str(c).startswith("_"):
            continue
        s = df[c]
        try:
            if _est_date(s):
                if s.dropna().nunique() > 1:
                    out.append((c, "date"))
            elif pd.api.types.is_bool_dtype(s):
                out.append((c, "cat"))
            elif pd.api.types.is_numeric_dtype(s):
                v = pd.to_numeric(s, errors="coerce").dropna()
                if v.nunique() > 8:
                    out.append((c, "num"))
                elif v.nunique() > 1:
                    out.append((c, "cat"))
            else:
                n = s.astype(str).replace({"": None, "nan": None, "None": None}).dropna().nunique()
                if 1 < n <= MAX_MODALITES:
                    out.append((c, "cat"))
        except Exception:  # noqa: BLE001  colonne exotique : ignorée
            continue
    return out[:MAX_COLONNES]


def _filtrer(df: pd.DataFrame, k: str, cols: list[tuple[str, str]]) -> tuple[pd.DataFrame, int]:
    x, n = df, 0
    q = st.session_state.get(f"{k}-q", "")
    if q and q.strip():
        mots = q.strip().lower().split()
        txt = x.astype(str).agg(" ".join, axis=1).str.lower()
        for m in mots:
            x, txt = x.loc[txt.str.contains(m, regex=False)], txt.loc[txt.str.contains(m, regex=False)]
        n += 1
    for c, t in cols:
        v = st.session_state.get(f"{k}-{hashlib.md5(str(c).encode()).hexdigest()[:8]}")
        if not v:
            continue
        if t == "cat":
            x = x.loc[x[c].astype(str).isin([str(i) for i in v])]
            n += 1
        elif t == "num" and isinstance(v, (tuple, list)) and len(v) == 2:
            s = pd.to_numeric(x[c], errors="coerce")
            lo, hi = v
            tous = pd.to_numeric(df[c], errors="coerce")
            if lo > tous.min() or hi < tous.max():
                x = x.loc[(s >= lo) & (s <= hi)]
                n += 1
        elif t == "date" and isinstance(v, (tuple, list)) and len(v) == 2:
            s = pd.to_datetime(x[c], errors="coerce")
            x = x.loc[(s >= pd.Timestamp(v[0])) & (s < pd.Timestamp(v[1]) + pd.Timedelta(days=1))]
            n += 1
    return x, n


def _panneau(df: pd.DataFrame, k: str, cols: list[tuple[str, str]]):
    st.text_input("Rechercher dans le tableau", key=f"{k}-q", placeholder="un mot, un n°, un nom…")
    for c, t in cols:
        wk = f"{k}-{hashlib.md5(str(c).encode()).hexdigest()[:8]}"
        s = df[c]
        if t == "cat":
            opts = sorted({str(v) for v in s.dropna() if str(v) not in ("", "nan", "None")})
            st.multiselect(str(c), opts, key=wk, placeholder="Toutes les valeurs")
        elif t == "num":
            v = pd.to_numeric(s, errors="coerce").dropna()
            lo, hi = float(v.min()), float(v.max())
            if lo < hi:
                st.slider(str(c), lo, hi, (lo, hi), key=wk)
        elif t == "date":
            d = pd.to_datetime(s, errors="coerce").dropna()
            if len(d):
                st.date_input(str(c), (d.min().date(), d.max().date()), key=wk, format="DD/MM/YYYY")

    def raz():
        for kk in [kk for kk in st.session_state if str(kk).startswith(k + "-")]:
            del st.session_state[kk]
    st.button("Effacer les filtres", key=f"{k}-raz", on_click=raz)


def dataframe(self, data=None, *args, **kw):
    avec = kw.pop("filtres", True)  # retiré dans tous les cas : Streamlit ne connaît pas ce paramètre
    if (not isinstance(data, pd.DataFrame) or len(data) < SEUIL or avec is False
            or st.session_state.get("_filtres_off")):
        return _ORIG(self, data, *args, **kw)
    cc = kw.get("column_config") or {}
    cachees = {c for c, v in cc.items() if v is None}
    cols = _colonnes(data, cachees)
    sig = hashlib.md5(("|".join(map(str, data.columns)) + _site() + str(kw.get("key") or "")).encode()).hexdigest()[:10]
    k = f"flt-{sig}"
    try:
        x, n = _filtrer(data, k, cols)
        boite = self.container()
        a, b = boite.columns([1.3, 5], vertical_alignment="center")
        lab = f"Filtrer ({n})" if n else "Filtrer"
        with a.popover(lab, icon=":material/filter_list:", width="stretch"):
            _panneau(data, k, cols)
        b.caption(f"{len(x)} / {len(data)} lignes" if n else f"{len(data)} lignes")
        if not len(x):
            boite.info("Aucune ligne ne correspond aux filtres.")
            return None
        return _ORIG(boite, x, *args, **kw)
    except st.errors.StreamlitAPIException:  # clé en double (même tableau deux fois) : tableau sans filtres
        return _ORIG(self, data, *args, **kw)


def installer():
    if getattr(DeltaGenerator.dataframe, "_pwc_filtres", False):
        return
    dataframe._pwc_filtres = True
    DeltaGenerator.dataframe = dataframe
    st.dataframe = st._main.dataframe
