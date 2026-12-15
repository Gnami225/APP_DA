"""Graphiques des rapports exportés : images pour les PDF (matplotlib) et graphiques natifs dans les Excel.

Même palette et mêmes règles qu'à l'écran (graphs.py) : couleurs dans un ordre fixe, barres fines aux bouts nets,
grille discrète, valeurs écrites sur les barres, nombres au format français."""
from __future__ import annotations

import io

import pandas as pd

SERIES = ["#0B3D91", "#F29200", "#4F9BD9", "#178060", "#A35A00", "#8FA9D6", "#B42318"]  # thème « plan »
AUTRES = "#B8C4D3"
TEXTE, TEXTE_2, GRILLE = "#5A7090", "#7C8DA8", "#D9E2EE"  # lisibles en clair et en Plan de nuit


def fr(v, dec: int = 0) -> str:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return ""
    if x != x:
        return ""
    return f"{x:,.{dec}f}".replace(",", " ").replace(".", ",")


def compact(v) -> str:
    """1 250 000 -> 1,25 M ; 3 400 -> 3,4 k."""
    x = float(v or 0)
    for s, d in (("Md", 1e9), ("M", 1e6), ("k", 1e3)):
        if abs(x) >= d:
            dec = 1 if abs(x) / d < 100 else 0
            t = fr(x / d, dec)
            return (t.rstrip("0").rstrip(",") if dec else t) + f" {s}"
    return fr(x, 0)


def _plt():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 8.5, "axes.edgecolor": GRILLE,
                         "axes.labelcolor": TEXTE_2, "xtick.color": TEXTE_2, "ytick.color": TEXTE,
                         "axes.titlesize": 10, "axes.titleweight": "bold", "axes.titlecolor": TEXTE,
                         "axes.titlelocation": "left", "axes.titlepad": 10})
    return plt


def _fini(fig, ax, grille_x=True) -> bytes:
    for s in ("top", "right", "left"):
        ax.spines[s].set_visible(False)
    ax.spines["bottom"].set_color(GRILLE)
    ax.tick_params(length=0)
    ax.grid(axis="x" if grille_x else "y", color=GRILLE, linestyle=(0, (2, 3)), linewidth=0.8)
    ax.set_axisbelow(True)
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=200, bbox_inches="tight", facecolor="white")
    _plt().close(fig)
    return buf.getvalue()


def _plie(d: pd.DataFrame, cat: str, val: str, top: int) -> pd.DataFrame:
    d = d.groupby(cat, as_index=False)[val].sum().sort_values(val, ascending=False)
    if len(d) > top:
        reste = d.iloc[top - 1:]
        d = pd.concat([d.iloc[:top - 1], pd.DataFrame({cat: [f"Autres ({len(reste)})"], val: [reste[val].sum()]})])
    return d


def png_barres(df: pd.DataFrame, cat: str, val: str, titre: str, unite: str = "", top: int = 12,
               couleur: str = SERIES[0], largeur_cm: float = 17) -> bytes:
    """Classement en barres horizontales, valeur écrite au bout de chaque barre."""
    plt = _plt()
    d = _plie(df[[cat, val]].copy(), cat, val, top).iloc[::-1]
    h = max(1.6, 0.32 * len(d) + 0.9)
    fig, ax = plt.subplots(figsize=(largeur_cm / 2.54, h))
    ax.barh(d[cat].astype(str).str.slice(0, 38), d[val], color=couleur, height=0.62)
    m = d[val].max() or 1
    for y, v in enumerate(d[val]):
        ax.text(v + m * 0.01, y, compact(v) + (f" {unite}" if unite and len(unite) < 4 else ""), va="center",
                fontsize=7.5, color=TEXTE_2)
    ax.set_xlim(0, m * 1.15)
    ax.xaxis.set_major_formatter(lambda x, _: compact(x))
    ax.set_title(titre)
    return _fini(fig, ax)


def png_empile(df: pd.DataFrame, x: str, serie: str, val: str, titre: str, unite: str = "",
               largeur_cm: float = 17) -> bytes:
    """Colonnes par mois empilées par série (6 séries + « Autres » au plus)."""
    plt = _plt()
    tot = df.groupby(serie)[val].sum().sort_values(ascending=False)
    garde = tot.index[:6].tolist() if len(tot) > 7 else tot.index.tolist()
    d = df.assign(**{serie: df[serie].where(df[serie].isin(garde), "Autres")})
    p = d.pivot_table(index=x, columns=serie, values=val, aggfunc="sum", fill_value=0).sort_index()
    cols = [c for c in garde if c in p.columns] + (["Autres"] if "Autres" in p.columns else [])
    fig, ax = plt.subplots(figsize=(largeur_cm / 2.54, 2.6))
    bas = None
    for i, c in enumerate(cols):
        ax.bar(p.index.astype(str), p[c], bottom=bas, color=AUTRES if c == "Autres" else SERIES[i],
               width=0.62, edgecolor="white", linewidth=0.8, label=str(c)[:28])
        bas = p[c] if bas is None else bas + p[c]
    ax.yaxis.set_major_formatter(lambda y, _: compact(y))
    ax.set_title(titre + (f" ({unite})" if unite else ""))
    if len(cols) > 1:
        ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.12), ncol=min(4, len(cols)), frameon=False,
                  fontsize=7.5)
    plt.setp(ax.get_xticklabels(), rotation=0 if len(p) <= 8 else 45, ha="center" if len(p) <= 8 else "right")
    return _fini(fig, ax, grille_x=False)


def png_groupees(df: pd.DataFrame, cat: str, serie: str, val: str, titre: str, unite: str = "", top: int = 10,
                 largeur_cm: float = 17) -> bytes:
    """Barres horizontales groupées (2 ou 3 mesures par élément)."""
    plt = _plt()
    tot = df.groupby(cat)[val].sum().sort_values(ascending=False)
    garde = tot.index[:top].tolist()[::-1]
    series = list(dict.fromkeys(df[serie]))
    p = df.pivot_table(index=cat, columns=serie, values=val, aggfunc="sum", fill_value=0).reindex(garde)
    n = len(series)
    h = 0.8 / n
    fig, ax = plt.subplots(figsize=(largeur_cm / 2.54, max(1.8, 0.42 * len(garde) + 1)))
    import numpy as np
    y = np.arange(len(garde))
    for i, s in enumerate(series):
        ax.barh(y + ((n - 1) / 2 - i) * h, p[s] if s in p.columns else 0, height=h * 0.92, color=SERIES[i],
                label=str(s))
    ax.set_yticks(y, [str(g)[:34] for g in garde])
    ax.xaxis.set_major_formatter(lambda x, _: compact(x))
    ax.set_title(titre + (f" ({unite})" if unite else ""))
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.1), ncol=n, frameon=False, fontsize=7.5)
    return _fini(fig, ax)


def png_repartition(df: pd.DataFrame, cat: str, val: str, titre: str, largeur_cm: float = 17,
                    couleurs: dict | None = None) -> bytes:
    """Une barre 100 % segmentée : part de chaque catégorie, légende avec les pourcentages."""
    plt = _plt()
    d = _plie(df[[cat, val]].copy(), cat, val, 7)
    d = d.loc[d[val] > 0]
    tot = d[val].sum() or 1
    fig, ax = plt.subplots(figsize=(largeur_cm / 2.54, 1.25))
    gauche = 0.0
    for i, (c, v) in enumerate(zip(d[cat], d[val])):
        col = (couleurs or {}).get(c) or (AUTRES if str(c).startswith("Autres") else SERIES[i % 7])
        ax.barh([0], [v / tot], left=gauche, color=col, height=0.6, edgecolor="white", linewidth=1.5,
                label=f"{c} · {v / tot:.0%}")
        gauche += v / tot
    ax.set_xlim(0, 1)
    ax.set_yticks([])
    ax.xaxis.set_major_formatter(lambda x, _: f"{x:.0%}")
    ax.set_title(titre)
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.35), ncol=min(4, len(d)), frameon=False, fontsize=7.5)
    return _fini(fig, ax)


def image(png: bytes, largeur_mm: float):
    """Image reportlab à la largeur voulue (proportions conservées)."""
    from PIL import Image as PILImage
    from reportlab.lib.units import mm
    from reportlab.platypus import Image
    with PILImage.open(io.BytesIO(png)) as im:
        w, h = im.size
    return Image(io.BytesIO(png), width=largeur_mm * mm, height=largeur_mm * mm * h / w)


# --------------------------------------------------------------------------- Excel avec graphiques natifs
def excel(feuilles: list[dict]) -> bytes:
    """feuilles : [{nom, df, graphe?: {type: 'barres'|'colonnes'|'empile', cat: col, vals: [cols], titre}}].
    Les graphiques sont de vrais graphiques Excel (modifiables), placés à droite du tableau."""
    from openpyxl import Workbook
    from openpyxl.chart import BarChart, Reference
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    wb = Workbook()
    wb.remove(wb.active)
    for f in feuilles:
        df = f["df"].copy()
        ws = wb.create_sheet(str(f["nom"])[:31])
        ws.append([str(c) for c in df.columns])
        for r in df.itertuples(index=False):
            ws.append([None if (isinstance(v, float) and v != v) else (v.isoformat() if hasattr(v, "isoformat")
                                                                       else v) for v in r])
        for c in ws[1]:
            c.font = Font(bold=True, color="FFFFFF")
            c.fill = PatternFill("solid", fgColor="0B2545")
            c.alignment = Alignment(wrap_text=True, vertical="center")
        for i, col in enumerate(df.columns, 1):
            w = max([len(str(col))] + [len(str(v)) for v in df[col].head(200)])
            ws.column_dimensions[get_column_letter(i)].width = min(max(10, w + 2), 45)
            if pd.api.types.is_numeric_dtype(df[col]):
                for cell in ws.iter_rows(min_row=2, min_col=i, max_col=i):
                    cell[0].number_format = "# ##0" if df[col].abs().max() >= 100 else "0.0"
        ws.freeze_panes = "A2"
        g = f.get("graphe")
        if g and len(df):
            n = min(len(df), g.get("max", 20))
            ch = BarChart()
            ch.type = "bar" if g["type"] == "barres" else "col"
            if g["type"] == "empile":
                ch.grouping, ch.overlap = "stacked", 100
            ch.title = g["titre"]
            ch.style = 10
            ch.height, ch.width = (max(7, 0.55 * n + 3) if ch.type == "bar" else 8), 18
            cat_i = list(df.columns).index(g["cat"]) + 1
            for v in g["vals"]:
                vi = list(df.columns).index(v) + 1
                ch.add_data(Reference(ws, min_col=vi, min_row=1, max_row=n + 1), titles_from_data=True)
            ch.set_categories(Reference(ws, min_col=cat_i, min_row=2, max_row=n + 1))
            for i, s in enumerate(ch.series):
                s.graphicalProperties.solidFill = SERIES[i % 7][1:]
                s.graphicalProperties.line.noFill = True
            if ch.type == "bar":
                ch.y_axis.majorGridlines = None
                ch.x_axis.scaling.orientation = "maxMin"  # le plus grand en haut
            ch.legend.position = "b"
            if len(g["vals"]) == 1:
                ch.legend = None
            ws.add_chart(ch, f"{get_column_letter(len(df.columns) + 2)}2")
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
