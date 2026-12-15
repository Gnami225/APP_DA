"""Graphiques des analyses (Altair, livré avec Streamlit : aucune dépendance en plus).

Règles : une couleur par série dans un ordre fixe (jamais recyclée), au-delà de 7 séries regroupement en « Autres »,
barres fines aux bouts arrondis, grille discrète, info-bulle au survol, tableau des valeurs disponible sous chaque
graphique."""
from __future__ import annotations

import html

import altair as alt
import pandas as pd
import streamlit as st

# palette validée (contrôle daltonisme et lisibilité) : l'ordre est fixe, une couleur suit toujours la même série
BLEU = "#0B3D91"
SERIES = ["#0B3D91", "#F29200", "#4F9BD9", "#178060", "#A35A00", "#8FA9D6", "#B42318"]  # thème « plan »
AUTRES = "#B8C4D3"
TEXTE, TEXTE_2, GRILLE = "#5A7090", "#7C8DA8", "#D9E2EE"  # lisibles en clair et en Plan de nuit
MAX_SERIES = 7
# axes compacts à la française : 680k, 1,2M, 3Md
_AXE = "replace(replace(format(datum.value, '~s'), 'G', 'Md'), '.', ',')"
POLICE = "IBM Plex Sans, -apple-system, Segoe UI, sans-serif"


def _sur(x):
    """Noms de colonnes sans apostrophe droite (elle casse les expressions des graphiques)."""
    return x.replace("'", "’") if isinstance(x, str) else x


def carte(f):
    """Chaque graphique s'affiche dans une carte (cadre arrondi, titre, tableau des valeurs)."""
    import functools
    import inspect
    sig = inspect.signature(f)
    params_noms = {"cat", "val", "x", "y", "serie", "mois", "nom", "texte", "infos"}

    @functools.wraps(f)
    def g(*args, **kwargs):
        b = sig.bind_partial(*args, **kwargs)
        cle = str(b.arguments.get("cle", f.__name__))
        for k, v in list(b.arguments.items()):
            if isinstance(v, pd.DataFrame) and any("'" in str(c) for c in v.columns):
                b.arguments[k] = v.rename(columns=_sur)
            elif k in params_noms:
                b.arguments[k] = [_sur(i) for i in v] if isinstance(v, list) else _sur(v)
        with st.container(border=True, key=f"carte-{cle}"):
            return f(*b.args, **b.kwargs)
    return g


def _titre(titre: str, aide: str = ""):
    st.markdown(f"##### {titre}")
    if aide:
        st.caption(aide)


def _survol(nom: str):
    """Survol : la barre visée reste pleine, les autres s'estompent."""
    return alt.selection_point(name=nom, on="pointerover", clear="pointerout", empty=True)


def _fr(v, dec: int = 0) -> str:
    """Nombre au format français (espace pour les milliers)."""
    try:
        x = float(v)
    except (TypeError, ValueError):
        return ""
    if x != x:
        return ""
    t = f"{x:,.{dec}f}".replace(",", " ").replace(".", ",")
    return t.rstrip("0").rstrip(",") if dec else t


def _axe(entier: bool) -> alt.Axis:
    return alt.Axis(labelExpr=_AXE, tickCount=6, tickMinStep=1 if entier else alt.Undefined)


def _base(ch: alt.Chart) -> alt.Chart:
    return (ch.configure(font=POLICE, background="transparent")
            .configure_view(strokeWidth=0)
            .configure_axis(grid=True, gridColor=GRILLE, gridDash=[2, 3], domain=False, ticks=False,
                            labelColor=TEXTE_2, titleColor=TEXTE_2, labelFontSize=11.5, titleFontSize=11.5,
                            titleFontWeight="normal", labelLimit=240, labelPadding=6)
            .configure_axisY(gridOpacity=0.9)
            .configure_legend(orient="bottom", title=None, labelFontSize=11.5, labelColor=TEXTE, symbolType="square",
                              symbolSize=110, labelLimit=220, columnPadding=14)
            .configure_text(color=TEXTE_2))


def _tableau(df: pd.DataFrame, cle: str):
    with st.expander("Voir le tableau"):
        st.dataframe(df, hide_index=True, width="stretch", key=f"tab-{cle}")


@carte
def barres(df: pd.DataFrame, cat: str, val: str, titre: str, cle: str, fmt: str = ",.0f", top: int = 15,
           unite: str = "", table: pd.DataFrame | None = None, infos: list[str] | None = None, aide: str = "",
           couleur: str | None = None):
    """Barres horizontales triées (classement). Au-delà de `top` : regroupement « Autres »."""
    _titre(titre, aide)
    if not len(df):
        st.caption("Pas de données.")
        return
    d = df[[cat, val] + (infos or [])].copy().sort_values(val, ascending=False)
    d[cat] = d[cat].astype(str)
    if len(d) > top:
        reste = d.iloc[top - 1:]
        d = pd.concat([d.iloc[:top - 1], pd.DataFrame({cat: [f"Autres ({len(reste)})"], val: [reste[val].sum()]})],
                      ignore_index=True)
    ordre = d[cat].tolist()
    dec = 0 if fmt.endswith("0f") else 2
    entier = bool((d[val].fillna(0) % 1 == 0).all())
    titre_val = f"{val}{f' ({unite})' if unite and unite not in val else ''}"
    d["_lab"] = d[val].map(lambda x: _fr(x, dec))
    tip = [alt.Tooltip(f"{cat}:N", title=cat), alt.Tooltip("_lab:N", title=titre_val)]
    tip += [alt.Tooltip(c) for c in (infos or []) if c in d.columns]
    sel = _survol("sv")
    b = alt.Chart(d).encode(y=alt.Y(f"{cat}:N", sort=ordre, title=None, scale=alt.Scale(paddingInner=0.38),
                                    axis=alt.Axis(grid=False, labelColor=TEXTE)),
                            x=alt.X(f"{val}:Q", title=titre_val, axis=_axe(entier)), tooltip=tip)
    barres_ = b.mark_bar(cornerRadiusEnd=1, color=couleur or BLEU).encode(
        opacity=alt.condition(sel, alt.value(1), alt.value(0.4))).add_params(sel)
    etiq = b.mark_text(align="left", dx=5, fontSize=11.5, color=TEXTE_2).encode(text="_lab:N")
    st.altair_chart(_base((barres_ + etiq).properties(height=alt.Step(30))), width="stretch")
    _tableau(table if table is not None else df, cle)


def _plie(df: pd.DataFrame, cat: str, val: str) -> tuple[pd.DataFrame, list[str]]:
    """Garde les 6 plus grosses séries + « Autres » (couleur fixe par série, jamais recyclée)."""
    tot = df.groupby(cat)[val].sum().sort_values(ascending=False)
    if len(tot) <= MAX_SERIES:
        return df, tot.index.tolist()
    garde = tot.index[:MAX_SERIES - 1].tolist()
    d = df.copy()
    d[cat] = d[cat].where(d[cat].isin(garde), "Autres")
    return d.groupby([c for c in d.columns if c != val], as_index=False)[val].sum(), garde + ["Autres"]



def _mois_en_cours(d: pd.DataFrame, col: str) -> pd.DataFrame:
    """Le mois en cours (incomplet) est marqué d'un astérisque pour ne pas être lu comme une baisse."""
    from datetime import date
    cle = date.today().strftime("%Y-%m")
    if col in d and (d[col].astype(str) == cle).any():
        d = d.copy()
        d[col] = d[col].astype(str).replace(cle, f"{cle}*")
        st.caption(f"* {cle} : mois en cours, incomplet.")
    return d

@carte
def empile_mois(df: pd.DataFrame, mois: str, cat: str, val: str, titre: str, cle: str, fmt: str = ",.0f",
                unite: str = "", table: pd.DataFrame | None = None, aide: str = ""):
    """Barres verticales par mois, empilées par catégorie (chantier…)."""
    _titre(titre, aide)
    if not len(df):
        st.caption("Pas de données.")
        return
    d, ordre = _plie(df[[mois, cat, val]].copy(), cat, val)
    d = _mois_en_cours(d, mois)
    d[cat] = d[cat].astype(str)
    couleurs = [AUTRES if c == "Autres" else SERIES[i] for i, c in enumerate(ordre)]
    titre_val = f"{val}{f' ({unite})' if unite and unite not in val else ''}"
    entier = bool((d[val].fillna(0) % 1 == 0).all())
    sel = alt.selection_point(name="sm", fields=[cat], on="pointerover", clear="pointerout", empty=True)
    ch = alt.Chart(d).mark_bar(cornerRadiusTopLeft=1, cornerRadiusTopRight=1, stroke="white", strokeWidth=1.5).encode(
        opacity=alt.condition(sel, alt.value(1), alt.value(0.35)),
        x=alt.X(f"{mois}:O", title=None, axis=alt.Axis(labelAngle=0), scale=alt.Scale(paddingInner=0.3)),
        y=alt.Y(f"sum({val}):Q", title=titre_val, axis=_axe(entier)),
        color=alt.Color(f"{cat}:N", scale=alt.Scale(domain=ordre, range=couleurs), sort=ordre,
                        legend=alt.Legend(columns=4) if len(ordre) > 1 else None),
        order=alt.Order("rang:Q"),
        tooltip=[alt.Tooltip(f"{mois}:O", title="Mois"), alt.Tooltip(f"{cat}:N"),
                 alt.Tooltip(f"sum({val}):Q", title=titre_val, format=fmt.replace(",", ""))],
    ).transform_calculate(rang=f"indexof({ordre!r}, datum['{cat}'])").add_params(sel)
    n_mois = d[mois].nunique()
    if n_mois <= 12:  # peu de mois : barres de largeur fixe plutôt qu'un bloc pleine largeur
        st.altair_chart(_base(ch.properties(height=280, width=alt.Step(min(90, max(48, 600 // n_mois))))),
                        width="content")
    else:
        st.altair_chart(_base(ch.properties(height=280)), width="stretch")
    _tableau(table if table is not None else d.pivot_table(index=cat, columns=mois, values=val, aggfunc="sum",
                                                           fill_value=0).reset_index(), cle)


@carte
def courbe(df: pd.DataFrame, x: str, y: str, titre: str, cle: str, fmt: str = ",.0f", unite: str = "",
           infos: list[str] | None = None, table: pd.DataFrame | None = None):
    """Évolution dans le temps : ligne fine + points, info-bulle au survol."""
    st.markdown(f"##### {titre}")
    if not len(df):
        st.caption("Pas de données.")
        return
    titre_y = f"{y}{f' ({unite})' if unite else ''}"
    df = df.assign(_lab=df[y].map(_fr))
    tip = [alt.Tooltip(f"{x}:T", title="Date", format="%d/%m/%Y"), alt.Tooltip("_lab:N", title=titre_y)]
    tip += [alt.Tooltip(c) for c in (infos or [])]
    base = alt.Chart(df).encode(x=alt.X(f"{x}:T", title=None, axis=alt.Axis(format="%m/%Y", tickCount="month")),
                                y=alt.Y(f"{y}:Q", title=titre_y, axis=_axe(False), scale=alt.Scale(zero=False)),
                                tooltip=tip)
    ch = (base.mark_area(color=BLEU, opacity=0.08) + base.mark_line(color=BLEU, strokeWidth=2.2)
          + base.mark_circle(color=BLEU, size=64, opacity=1, stroke="white", strokeWidth=1.5))
    st.altair_chart(_base(ch.properties(height=260)), width="stretch")
    if table is not None:
        _tableau(table, cle)


@carte
def jauge_barres(df: pd.DataFrame, cat: str, val: str, titre: str, cle: str, table: pd.DataFrame | None = None,
                 plus_faibles: bool = False):
    """Pourcentages (0–100 %) par catégorie, ex. taux de service par fournisseur (15 plus forts, ou plus faibles)."""
    st.markdown(f"##### {titre}")
    if not len(df):
        st.caption("Pas de données.")
        return
    d = df[[cat, val]].copy().sort_values(val, ascending=plus_faibles).head(15)
    ordre = d[cat].astype(str).tolist()
    b = alt.Chart(d).encode(y=alt.Y(f"{cat}:N", sort=ordre, title=None, scale=alt.Scale(paddingInner=0.38),
                                    axis=alt.Axis(grid=False, labelColor=TEXTE)),
                            x=alt.X(f"{val}:Q", title=val, scale=alt.Scale(domain=[0, 1]), axis=alt.Axis(format="%", tickCount=5)),
                            tooltip=[alt.Tooltip(f"{cat}:N"), alt.Tooltip(f"{val}:Q", format=".0%")])
    ch = (b.mark_bar(color=BLEU, cornerRadiusEnd=1)
          + b.mark_text(align="left", dx=4, fontSize=11, color=TEXTE_2).encode(text=alt.Text(f"{val}:Q",
                                                                                               format=".0%")))
    st.altair_chart(_base(ch.properties(height=alt.Step(30))), width="stretch")
    if table is not None:
        _tableau(table, cle)


# --------------------------------------------------------------------------- statistiques avancées
CLASSES = {"A": "#257de0", "B": "#f2a600", "C": "#a3a29c"}


@carte
def pareto(df: pd.DataFrame, titre: str, cle: str, entite: str):
    """Courbe de Pareto : % cumulé de la dépense selon le % des éléments classés, colorée par classe ABC.
    df : colonnes rang_pct, cum_pct, classe, nom, montant."""
    st.markdown(f"##### {titre}")
    if not len(df):
        st.caption("Pas de données.")
        return
    d = df.copy()
    d["_lab"] = d["montant"].map(_fr)
    dom = [k for k in CLASSES if k in set(d["classe"])]
    base = alt.Chart(d).encode(
        x=alt.X("rang_pct:Q", title=f"% des {entite} (classés par dépense décroissante)",
                scale=alt.Scale(domain=[0, 1]), axis=alt.Axis(format="%", tickCount=10)),
        y=alt.Y("cum_pct:Q", title="% cumulé de la dépense", scale=alt.Scale(domain=[0, 1]),
                axis=alt.Axis(format="%", tickCount=10)))
    aire = base.mark_area(opacity=0.18, interpolate="step-after").encode(
        color=alt.Color("classe:N", scale=alt.Scale(domain=dom, range=[CLASSES[k] for k in dom]),
                        legend=alt.Legend(title=None, labelExpr="'Classe ' + datum.label")))
    ligne = base.mark_line(color=TEXTE, strokeWidth=2, interpolate="step-after")
    pts = base.mark_circle(size=60, opacity=0).encode(
        tooltip=[alt.Tooltip("nom:N", title=entite.capitalize()), alt.Tooltip("_lab:N", title="Dépense HT (F)"),
                 alt.Tooltip("cum_pct:Q", title="% cumulé", format=".1%"), alt.Tooltip("classe:N", title="Classe")])
    seuils = alt.Chart(pd.DataFrame({"y": [0.8, 0.95], "t": ["80 % (A)", "95 % (B)"]})).encode(y="y:Q")
    regles = seuils.mark_rule(strokeDash=[4, 4], color="#8a8984") + seuils.mark_text(
        align="left", x=6, dy=-6, fontSize=11, color=TEXTE_2).encode(text="t:N")
    st.altair_chart(_base((aire + ligne + pts + regles).properties(height=320)), width="stretch")


@carte
def carte_chaleur(df: pd.DataFrame, x: str, y: str, val: str, texte: str, titre: str, cle: str,
                  ordre_x: list | None = None, ordre_y: list | None = None, fmt: str = ".0%"):
    """Matrice (ex. ABC × XYZ) : intensité séquentielle d'un seul bleu, valeur écrite dans la case."""
    st.markdown(f"##### {titre}")
    if not len(df):
        st.caption("Pas de données.")
        return
    base = alt.Chart(df).encode(x=alt.X(f"{x}:N", sort=ordre_x, title=None, axis=alt.Axis(labelAngle=0, orient="top")),
                                y=alt.Y(f"{y}:N", sort=ordre_y, title=None))
    cases = base.mark_rect(cornerRadius=6, stroke="white", strokeWidth=3).encode(
        color=alt.Color(f"{val}:Q", scale=alt.Scale(range=["#EAF0F8", "#0B3D91"]), legend=None),
        tooltip=[alt.Tooltip(f"{x}:N"), alt.Tooltip(f"{y}:N"), alt.Tooltip(f"{val}:Q", format=fmt),
                 alt.Tooltip(f"{texte}:N", title="Détail")])
    lab = base.mark_text(fontSize=12, lineBreak="\n").encode(
        text=f"{texte}:N",
        color=alt.condition(f"datum['{val}'] > 0.25", alt.value("white"), alt.value(TEXTE)))
    st.altair_chart(_base((cases + lab).properties(height=alt.Step(70), width=alt.Step(150))), width="content")


@carte
def histogramme(valeurs: pd.Series, titre: str, cle: str, unite: str = "", pas: float | None = None,
                repere: float | None = None, repere_txt: str = ""):
    """Distribution d'une mesure (délais, écarts…), avec un repère vertical optionnel (médiane, objectif)."""
    st.markdown(f"##### {titre}")
    v = pd.to_numeric(valeurs, errors="coerce").dropna()
    if not len(v):
        st.caption("Pas de données.")
        return
    d = pd.DataFrame({"v": v})
    binning = alt.Bin(step=pas) if pas else alt.Bin(maxbins=25)
    h = alt.Chart(d).mark_bar(color=BLEU, cornerRadiusTopLeft=1, cornerRadiusTopRight=1).encode(
        x=alt.X("v:Q", bin=binning, title=unite or None),
        y=alt.Y("count():Q", title="Nombre", axis=alt.Axis(tickMinStep=1)),
        tooltip=[alt.Tooltip("v:Q", bin=binning, title=unite or "Classe"), alt.Tooltip("count():Q", title="Nombre")])
    ch = h
    if repere is not None:
        r = alt.Chart(pd.DataFrame({"x": [repere], "t": [repere_txt]})).encode(x="x:Q")
        ch = h + r.mark_rule(color=SERIES[1], strokeWidth=2) + r.mark_text(
            align="left", dx=5, y=8, color=SERIES[1], fontSize=11).encode(text="t:N")
    st.altair_chart(_base(ch.properties(height=240)), width="stretch")


@carte
def benford(df: pd.DataFrame, titre: str, cle: str):
    """Loi de Benford : fréquence observée du 1er chiffre (barres) et fréquence théorique (points)."""
    st.markdown(f"##### {titre}")
    d = df.copy()
    d["Chiffre"] = d["chiffre"].astype(str)
    base = alt.Chart(d).encode(x=alt.X("Chiffre:N", title="Premier chiffre du montant", axis=alt.Axis(labelAngle=0)))
    tip = [alt.Tooltip("Chiffre:N"), alt.Tooltip("observe:Q", title="Observé", format=".1%"),
           alt.Tooltip("attendu:Q", title="Benford", format=".1%"), alt.Tooltip("n:Q", title="Montants")]
    barres_ = base.mark_bar(color=BLEU, cornerRadiusTopLeft=1, cornerRadiusTopRight=1).encode(
        y=alt.Y("observe:Q", title="Fréquence", axis=alt.Axis(format="%")), tooltip=tip)
    theo = base.mark_line(color=SERIES[1], strokeWidth=2, point=alt.OverlayMarkDef(color=SERIES[1], size=60)).encode(
        y="attendu:Q", tooltip=tip)
    st.altair_chart(_base((barres_ + theo).properties(height=260)), width="stretch")
    st.caption("Barres bleues : fréquences observées · ligne orange : fréquences attendues selon la loi de Benford.")


@carte
def nuage(df: pd.DataFrame, x: str, y: str, nom: str, titre: str, cle: str, titre_x: str, titre_y: str,
          log_x: bool = True, fmt_y: str = ".0%", repere_y: float | None = None, infos: list[str] | None = None):
    """Nuage de points (ex. dépense × volatilité des prix) avec un seuil horizontal optionnel."""
    st.markdown(f"##### {titre}")
    if not len(df):
        st.caption("Pas de données.")
        return
    d = df.copy()
    d["_x"] = d[x].map(_fr)
    tip = [alt.Tooltip(f"{nom}:N"), alt.Tooltip("_x:N", title=titre_x), alt.Tooltip(f"{y}:Q", title=titre_y,
                                                                                     format=fmt_y)]
    tip += [alt.Tooltip(c) for c in (infos or [])]
    pts = alt.Chart(d).mark_circle(size=70, color=BLEU, opacity=0.7, stroke="white", strokeWidth=1).encode(
        x=alt.X(f"{x}:Q", title=titre_x, scale=alt.Scale(type="log") if log_x else alt.Undefined,
                axis=alt.Axis(labelExpr=_AXE, tickCount=6)),
        y=alt.Y(f"{y}:Q", title=titre_y, axis=alt.Axis(format=fmt_y)), tooltip=tip)
    ch = pts
    if repere_y is not None:
        ch = pts + alt.Chart(pd.DataFrame({"y": [repere_y]})).mark_rule(strokeDash=[4, 4], color="#8a8984").encode(
            y="y:Q")
    st.altair_chart(_base(ch.properties(height=320)), width="stretch")


@carte
def indice(df: pd.DataFrame, x: str, y: str, titre: str, cle: str, titre_y: str = "Indice (base 100)"):
    """Indice de prix mensuel (base 100) avec la ligne de référence 100."""
    st.markdown(f"##### {titre}")
    if not len(df):
        st.caption("Pas de données.")
        return
    d = df.assign(_lab=df[y].map(lambda v: _fr(v, 1)))
    base = alt.Chart(d).encode(x=alt.X(f"{x}:T", title=None, axis=alt.Axis(format="%m/%Y", tickCount="month")),
                               y=alt.Y(f"{y}:Q", title=titre_y, scale=alt.Scale(zero=False),
                                       axis=alt.Axis(labelExpr=_AXE, tickCount=6)),
                               tooltip=[alt.Tooltip(f"{x}:T", title="Mois", format="%m/%Y"),
                                        alt.Tooltip("_lab:N", title=titre_y)])
    ref = alt.Chart(pd.DataFrame({"y": [100]})).mark_rule(color="#8a8984", strokeDash=[4, 4]).encode(y="y:Q")
    ch = ref + base.mark_line(color=BLEU, strokeWidth=2.2) + base.mark_circle(color=BLEU, size=60, stroke="white",
                                                                              strokeWidth=1.5)
    st.altair_chart(_base(ch.properties(height=260)), width="stretch")


# --------------------------------------------------------------------------- tableaux de bord
def section(titre: str, aide: str = ""):
    """Titre de section d'un tableau de bord."""
    import theme
    st.markdown(f'<div class="pwc-section">{theme.conv(titre, False)}</div>', unsafe_allow_html=True)
    if aide:
        st.caption(aide)


def kpis(items: list[dict], par_ligne: int = 4, mois_en_cours: bool = False):
    """Tuiles d'indicateurs : {label, valeur, delta?, aide?, serie? (valeurs mensuelles → mini-courbe),
    inverse? (une hausse est une mauvaise nouvelle)}. mois_en_cours : le dernier mois est incomplet, il n'est pas
    tracé (sinon la courbe chute à tort)."""
    for i in range(0, len(items), par_ligne):
        cols = st.columns(par_ligne)
        for c, it in zip(cols, items[i:i + par_ligne]):
            serie = [float(x) for x in (it.get("serie") or []) if x == x]
            if mois_en_cours and len(serie) > 2:
                serie = serie[:-1]
            c.metric(it["label"], it["valeur"], it.get("delta"), help=it.get("aide"), border=True,
                     height="stretch" if any(x.get("serie") for x in items[i:i + par_ligne]) else "content",
                     delta_color="inverse" if it.get("inverse") else ("off" if it.get("neutre") else "normal"),
                     chart_data=serie if len(serie) >= 2 else None, chart_type="area")


@carte
def barres_groupees(df: pd.DataFrame, cat: str, serie: str, val: str, titre: str, cle: str, unite: str = "",
                    top: int = 12, aide: str = "", ordre_series: list[str] | None = None):
    """Barres horizontales groupées : comparer 2 ou 3 mesures par élément (ex. théorique / réel par engin)."""
    _titre(titre, aide)
    if not len(df):
        st.caption("Pas de données.")
        return
    d = df[[cat, serie, val]].copy()
    d[cat] = d[cat].astype(str)
    d = d.groupby([cat, serie], as_index=False)[val].sum()  # une barre par élément et par mesure
    tot = d.groupby(cat)[val].sum().sort_values(ascending=False)
    garde = tot.index[:top].tolist()
    d = d.loc[d[cat].isin(garde)]
    series = ordre_series or list(dict.fromkeys(d[serie]))
    d["_lab"] = d[val].map(_fr)
    titre_val = f"{val}{f' ({unite})' if unite and unite not in val else ''}"
    sel = alt.selection_point(name="sg", fields=[serie], bind="legend")
    ch = alt.Chart(d).mark_bar(cornerRadiusEnd=4).encode(
        y=alt.Y(f"{cat}:N", sort=garde, title=None, scale=alt.Scale(paddingInner=0.25),
                axis=alt.Axis(grid=False, labelColor=TEXTE)),
        yOffset=alt.YOffset(f"{serie}:N", sort=series, scale=alt.Scale(paddingInner=0.08)),
        x=alt.X(f"{val}:Q", title=titre_val, axis=_axe(False)),
        color=alt.Color(f"{serie}:N", scale=alt.Scale(domain=series, range=SERIES[:len(series)]), sort=series),
        opacity=alt.condition(sel, alt.value(1), alt.value(0.25)),
        tooltip=[alt.Tooltip(f"{cat}:N"), alt.Tooltip(f"{serie}:N"), alt.Tooltip("_lab:N", title=titre_val)],
    ).add_params(sel)
    st.altair_chart(_base(ch.properties(height=alt.Step(13))), width="stretch")  # pas = une barre
    _tableau(d.pivot_table(index=cat, columns=serie, values=val, aggfunc="sum").reset_index(), cle)


@carte
def lignes(df: pd.DataFrame, x: str, serie: str, val: str, titre: str, cle: str, unite: str = "", aide: str = ""):
    """Évolution mensuelle de plusieurs séries (≤ 7, sinon « Autres »), légende cliquable."""
    _titre(titre, aide)
    if not len(df):
        st.caption("Pas de données.")
        return
    d, ordre = _plie(df[[x, serie, val]].copy(), serie, val)
    d = _mois_en_cours(d, x)
    d[serie] = d[serie].astype(str)
    couleurs = [AUTRES if c == "Autres" else SERIES[i] for i, c in enumerate(ordre)]
    d["_lab"] = d[val].map(_fr)
    titre_val = f"{val}{f' ({unite})' if unite and unite not in val else ''}"
    sel = alt.selection_point(name="sl", fields=[serie], bind="legend")
    base = alt.Chart(d).encode(
        x=alt.X(f"{x}:O", title=None, axis=alt.Axis(labelAngle=0, grid=False)),
        y=alt.Y(f"{val}:Q", title=titre_val, axis=_axe(False)),
        color=alt.Color(f"{serie}:N", scale=alt.Scale(domain=ordre, range=couleurs), sort=ordre),
        opacity=alt.condition(sel, alt.value(1), alt.value(0.15)),
        tooltip=[alt.Tooltip(f"{x}:O"), alt.Tooltip(f"{serie}:N"), alt.Tooltip("_lab:N", title=titre_val)])
    ch = (base.mark_line(strokeWidth=2.2, interpolate="monotone")
          + base.mark_circle(size=55, stroke="white", strokeWidth=1.5)).add_params(sel)
    st.altair_chart(_base(ch.properties(height=280)), width="stretch")
    _tableau(d.pivot_table(index=serie, columns=x, values=val, aggfunc="sum", fill_value=0).reset_index(), cle)


@carte
def repartition(df: pd.DataFrame, cat: str, val: str, titre: str, cle: str, unite: str = "", aide: str = "",
                ordre: list[str] | None = None, couleurs: dict | None = None):
    """Part de chaque catégorie dans un total : une barre 100 % segmentée, parts écrites dans la légende."""
    _titre(titre, aide)
    d = df[[cat, val]].copy()
    d = d.loc[d[val] > 0]
    if not len(d):
        st.caption("Pas de données.")
        return
    d[cat] = d[cat].astype(str)
    d, dom = _plie(d, cat, val)
    if ordre:
        dom = [o for o in ordre if o in set(d[cat])] + [o for o in dom if o not in ordre]
    tot = d[val].sum()
    d["part"] = d[val] / tot
    d["_leg"] = [f"{c} · {p:.0%}" for c, p in zip(d[cat], d["part"])]
    leg = {c: l for c, l in zip(d[cat], d["_leg"])}
    rng = [(couleurs or {}).get(c) or (AUTRES if c == "Autres" else SERIES[i % len(SERIES)]) for i, c in enumerate(dom)]
    d["_lab"] = d[val].map(_fr)
    ch = alt.Chart(d).mark_bar(height=34, stroke="white", strokeWidth=2).encode(
        x=alt.X(f"sum({val}):Q", stack="normalize", axis=alt.Axis(format="%", tickCount=5, grid=False), title=None),
        color=alt.Color("_leg:N", scale=alt.Scale(domain=[leg[c] for c in dom], range=rng),
                        sort=[leg[c] for c in dom], legend=None),
        order=alt.Order("rang:Q"),
        tooltip=[alt.Tooltip(f"{cat}:N"), alt.Tooltip("_lab:N", title=f"{val}{f' ({unite})' if unite else ''}"),
                 alt.Tooltip("part:Q", title="Part", format=".1%")],
    ).transform_calculate(rang=f"indexof({dom!r}, datum['{cat}'])")
    st.altair_chart(_base(ch.properties(height=46)), width="stretch")
    puces = "".join(f'<span style="display:inline-flex;align-items:center;margin:0 1.1rem .2rem 0;font-size:.86rem;'
                    f'color:{TEXTE}"><span style="width:.7rem;height:.7rem;border-radius:50%;background:{col};'
                    f'display:inline-block;margin-right:.4rem"></span>{html.escape(leg[c])}</span>' for c, col in zip(dom, rng))
    st.markdown(f'<div style="margin:-.2rem 0 .4rem">{puces}</div>', unsafe_allow_html=True)


def filtres(df: pd.DataFrame, cle: str, colonnes: list[str] | None = None, ouvert: bool = False) -> pd.DataFrame:
    """Filtres sur toutes les colonnes d'un tableau, dans un volet repliable : liste à cocher pour les colonnes
    à peu de valeurs, plage pour les nombres et les dates, recherche de texte pour le reste. Renvoie les lignes
    retenues."""
    import datetime as _dt
    if not len(df):
        return df
    cols = colonnes or list(df.columns)
    actifs = sum(1 for c in cols if st.session_state.get(f"{cle}-f-{c}") not in (None, [], ""))
    with st.expander("🔎 Filtrer les colonnes" + (f" ({actifs} filtre(s) actif(s))" if actifs else ""),
                     expanded=ouvert or bool(actifs)):
        q = st.text_input("Rechercher partout", key=f"{cle}-q", placeholder="un mot, un code, une immatriculation…")
        grille = st.columns(3)
        out = df
        for i, c in enumerate(cols):
            s = df[c]
            zone = grille[i % 3]
            num = pd.api.types.is_numeric_dtype(s) and not pd.api.types.is_bool_dtype(s)
            dates = s.dropna().map(lambda v: isinstance(v, (_dt.date, pd.Timestamp))).all() and s.notna().any()
            if num and s.nunique() > 12:
                v = s.dropna()
                lo, hi = float(v.min()), float(v.max())
                if lo < hi:
                    entier = bool((v == v.round()).all())
                    if entier:
                        lo, hi = int(lo), int(hi)
                    r = zone.slider(c, lo, hi, (lo, hi), key=f"{cle}-f-{c}", format="%d" if entier else None)
                    if r != (lo, hi):
                        out = out.loc[out[c].between(r[0], r[1])]
            elif dates:
                v = pd.to_datetime(s.dropna())
                lo, hi = v.min().date(), v.max().date()
                r = zone.date_input(c, value=(), min_value=lo, max_value=hi, format="DD/MM/YYYY", key=f"{cle}-f-{c}")
                if isinstance(r, tuple) and len(r) == 2:
                    d = pd.to_datetime(out[c], errors="coerce")
                    out = out.loc[(d >= pd.Timestamp(r[0])) & (d <= pd.Timestamp(r[1]))]
            elif s.astype(str).nunique() <= 60:
                opts = sorted(s.map(lambda x: "" if x is None or (isinstance(x, float) and x != x) else str(x)).unique())
                sel = zone.multiselect(c, opts, key=f"{cle}-f-{c}", placeholder="Tout")
                if sel:
                    out = out.loc[out[c].map(lambda x: "" if x is None or (isinstance(x, float) and x != x)
                                             else str(x)).isin(sel)]
            else:
                t = zone.text_input(c, key=f"{cle}-f-{c}", placeholder="contient…")
                if t.strip():
                    out = out.loc[out[c].astype(str).str.contains(t.strip(), case=False, regex=False)]
        if q.strip() and len(out):
            txt = out.astype(str).agg(" ".join, axis=1)
            out = out.loc[txt.str.contains(q.strip(), case=False, regex=False)]
    return out
