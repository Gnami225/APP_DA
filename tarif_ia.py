"""Achats › Tarification IA : BC estimatif chiffré en FCFA avant toute réponse de fournisseur.

Stratégie, ligne par ligne de la DA :
1. Historique interne (le plus fiable) : prix d'achat de l'article (par code, sinon désignation + référence, dans la
   même unité). Achat de moins d'un an : prix tel quel. Plus ancien : actualisé au taux fixé par l'administrateur
   (2 %/an par défaut, intérêts composés sur l'ancienneté).
2. Sans historique : l'IA estime par analogie avec les achats proches de PWC (même famille, référence voisine)
   et, si l'option est cochée, avec des prix trouvés sur internet en Côte d'Ivoire (FCFA HT, unité convertie,
   sources citées). Un prix web trouvé est réutilisé 30 jours sans nouvelle recherche.
3. Chaque ligne porte : prix retenu, fourchette, source, confiance (élevée / moyenne / faible), justification.
   L'acheteur corrige librement avant de générer.
Le document produit est un BC ESTIMATIF interne (« Prix estimés — non contractuel ») : il sert au budget et à la
préparation ; la commande réelle passe ensuite par le TCP et devient un BC définitif. La précision des estimations
(estimé vs prix réellement commandé) est mesurée et affichée.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta

import pandas as pd
import streamlit as st

import ia
import prix
from logic import as_text, fmt_date, fmt_montant, maintenant, montant_ligne, nouvel_id, to_date, to_num, totaux

TABLE = "ESTIMATIONS"
PARAM_TAUX = "Tarification IA : actualisation des prix (%/an)"
PARAM_CACHE = "Tarification IA : validité d'un prix web (jours)"
CONF = {"eleve": "Élevée", "moyen": "Moyenne", "faible": "Faible"}
LOTS = 8  # lignes par appel à l'IA (réponses courtes, appels en parallèle)


# =========================================================================== 1. historique interne
def actualise(pu: float, d, taux_an: float) -> tuple[float, float]:
    """Prix actualisé si l'achat a plus d'un an : pu × (1 + taux)^(années). Renvoie (prix, années)."""
    d = to_date(d)
    if not d:
        return pu, 0.0
    ans = (date.today() - d).days / 365.25
    if ans <= 1:
        return pu, ans
    return pu * (1 + taux_an / 100) ** ans, ans


def interne(ctx, l: dict, taux_an: float) -> dict | None:
    s = prix.ref_article(ctx, l.get("Code Article"), l.get("Désignation"), l.get("Référence"), l.get("Colisage"))
    if not s:
        return None
    pu, ans = actualise(s["dernier"], s["dernier_date"], taux_an)
    k = pu / s["dernier"] if s["dernier"] else 1
    bas = (s.get("meilleur_12") or s["meilleur"]) * (k if ans > 1 else 1)
    haut = max(s["dernier"], s["moyenne"]) * k
    if s.get("autre_unite"):
        conf, meth = "faible", "historique (autre unité)"
    elif ans <= 1:
        conf, meth = ("eleve" if s["n"] >= 2 else "moyen"), "historique récent"
    else:
        conf, meth = "moyen", "historique actualisé"
    det = (f"Dernier achat {fmt_montant(s['dernier'])} F le {fmt_date(s['dernier_date'])} chez "
           f"{as_text(s['dernier_four'])}" + (f", actualisé +{taux_an:g} %/an sur {ans:.1f} an(s)" if ans > 1 else "")
           + f" · {s['n']} achat(s), moyen {fmt_montant(s['moyenne'])} F"
           + (f" · acheté en {s['unite']}, à vérifier" if s.get("autre_unite") else ""))
    return {"pu": round(pu), "bas": round(min(bas, pu)), "haut": round(max(haut, pu)), "methode": meth,
            "confiance": conf, "detail": det, "fournisseur": as_text(s["dernier_four"]), "liens": []}


@st.cache_resource(show_spinner=False, max_entries=2)
def _base(version, _ctx) -> pd.DataFrame:
    df = prix.base_prix(_ctx).sort_values("date")
    df = df.drop_duplicates(subset=["cle", "u"], keep="last")
    df["_j"] = [set(ia._jetons(d + " " + r)) for d, r in zip(df["des"], df["ref"])]
    return df


def similaires(ctx, l: dict, n: int = 6) -> list[dict]:
    """Achats PWC d'articles proches (mots communs de désignation / référence) : base des estimations par analogie."""
    from logic import version_tables
    df = _base(version_tables(ctx, *prix.TABLES_PRIX), ctx)
    q = set(ia._jetons(as_text(l.get("Désignation")) + " " + as_text(l.get("Référence"))))
    if not q or not len(df):
        return []
    sc = [len(q & j) / len(q | j) if j else 0 for j in df["_j"]]
    x = df.assign(_s=sc)
    x = x.loc[x["_s"] >= .2].nlargest(n, "_s")
    return [{"designation": d, "reference": r, "unite": u, "prix_ht": round(p), "date": str(dt), "fournisseur": f}
            for d, r, u, p, dt, f in zip(x["des"], x["ref"], x["unite"], x["pu"], x["date"], x["four"])]


# =========================================================================== 2. IA : analogie + web
_OUTIL = {
    "name": "estimer_prix",
    "description": "Prix unitaire HT estimé en FCFA pour chaque article demandé.",
    "input_schema": {"type": "object", "properties": {"estimations": {"type": "array", "items": {
        "type": "object", "properties": {
            "id": {"type": "string"},
            "prix_ht_fcfa": {"type": ["number", "null"], "description": "prix unitaire HT en FCFA dans l'unité demandée ; "
                                                                        "null si aucune base fiable"},
            "prix_bas": {"type": ["number", "null"]}, "prix_haut": {"type": ["number", "null"]},
            "methode": {"type": "string", "enum": ["analogie", "web", "mixte", "aucune"]},
            "confiance": {"type": "string", "enum": ["eleve", "moyen", "faible"]},
            "justification": {"type": "string", "description": "1 à 2 phrases : d'où vient le prix, conversions faites"},
            "sources": {"type": "array", "items": {"type": "string"}, "description": "URL des pages utilisées"}},
        "required": ["id", "prix_ht_fcfa", "methode", "confiance", "justification"]}}},
        "required": ["estimations"]}}

_SYS = (ia.CONTEXTE_PWC + " Tu es acheteur expert du marché ivoirien (BTP, pièces d'engins, quincaillerie, "
        "matériaux, carburant, EPI). Estime le prix unitaire HT en FCFA de chaque article, dans l'unité demandée. "
        "Base-toi d'abord sur les achats similaires de PWC fournis (article voisin, autre dimension : raisonne au "
        "prorata quand c'est pertinent, ex. prix au kg du fer). Si la recherche web est disponible, cherche des prix "
        "pratiqués en Côte d'Ivoire (Abidjan d'abord, puis Afrique de l'Ouest) chez des distributeurs, quincailleries, "
        "sites marchands ; convertis en FCFA (1 EUR = 655,957 FCFA), retire la TVA de 18 % d'un prix TTC, convertis "
        "l'unité (sac de 50 kg, tonne, barre de 12 m, litre, fût…). Ne prends pas de prix hors marché (luxe, détail "
        "au particulier) sans le dire. N'invente aucun prix ni aucune source : sans base fiable, prix null et "
        "methode « aucune ». confiance : eleve = plusieurs sources concordantes ou achat PWC quasi identique ; "
        "moyen = une source ou analogie proche ; faible = ordre de grandeur.")


def _lot_ia(lot: list[dict], web: bool, recherches: int) -> dict:
    consigne = json.dumps({"articles": lot}, ensure_ascii=False, default=str)
    if web:
        res, urls, _nb = ia.recherche_web(_SYS, consigne, _OUTIL, max_recherches=recherches)
        res["_urls"] = urls
        return res
    return ia.structure(_SYS + " Pas de recherche web pour cette estimation : analogie uniquement.", consigne, _OUTIL)


def estimer_ia(ctx, lignes: list[dict], web: bool, recherches_par_lot: int = 4) -> dict[str, dict]:
    """Estimations IA par lots en parallèle. lignes : [{id, designation, reference, unite, quantite, usage,
    achats_similaires, prix_interne?}]. Renvoie {id: estimation}."""
    from concurrent.futures import ThreadPoolExecutor
    try:
        from streamlit.runtime.scriptrunner import add_script_run_ctx, get_script_run_ctx
        sctx = get_script_run_ctx()
    except Exception:  # noqa: BLE001
        add_script_run_ctx, sctx = None, None
    lots = [lignes[i:i + LOTS] for i in range(0, len(lignes), LOTS)]

    def un(lot):
        if add_script_run_ctx and sctx:
            import threading
            add_script_run_ctx(threading.current_thread(), sctx)
        try:
            return _lot_ia(lot, web, recherches_par_lot), None
        except Exception as e:  # noqa: BLE001
            return None, str(e)
    out, erreurs = {}, []
    with ThreadPoolExecutor(max_workers=min(4, len(lots)) or 1) as ex:
        for res, err in ex.map(un, lots):
            if err:
                erreurs.append(err)
                continue
            urls = res.get("_urls") or []
            for e in res.get("estimations") or []:
                srcs = [s for s in (e.get("sources") or []) if as_text(s)]
                e["sources_verifiees"] = [s for s in srcs if any(s.rstrip("/") in u or u.rstrip("/") in s for u in urls)] \
                    if urls else []
                out[as_text(e.get("id"))] = e
    if erreurs:
        st.warning("Une partie de l'estimation IA a échoué : " + erreurs[0])
    return out


# =========================================================================== 3. cache web (30 jours)
def _cle(l: dict) -> str:
    return prix.cle_texte(l.get("Désignation"), l.get("Référence")) + "|" + prix.unite(l.get("Colisage"))


def cache_web(ctx, jours: int) -> dict[str, dict]:
    e = ctx.load(TABLE)
    if not len(e):
        return {}
    e = e.loc[e["Source"].map(as_text).str.contains("web") & (e["Créé le"].map(to_date) >= date.today() - timedelta(days=jours))]
    out = {}
    for r in e.sort_values("Créé le").to_dict("records"):
        out[as_text(r["Clé prix"])] = {"pu": to_num(r["PU estimé HT"]), "bas": to_num(r["Prix bas"]),
                                       "haut": to_num(r["Prix haut"]), "methode": as_text(r["Source"]) + " (réutilisé)",
                                       "confiance": {v: k for k, v in CONF.items()}.get(as_text(r["Confiance"]), "faible"),
                                       "detail": as_text(r["Détail"]) + f" · recherche du {fmt_date(r['Créé le'])}",
                                       "liens": [x for x in as_text(r["Liens"]).split(" ") if x], "fournisseur": ""}
    return out


# =========================================================================== 4. précision des estimations
def precision(ctx) -> pd.DataFrame:
    """Écart entre prix estimé et prix réellement commandé (BC validés), par source."""
    e, bl, bc = ctx.load(TABLE), ctx.load("BC_LIGNES"), ctx.load("BC")
    if not len(e) or not len(bl):
        return pd.DataFrame()
    val = set(bc.loc[bc["Statut"].map(as_text) == "Validé", "ID_BC"].map(as_text))
    bl = bl.loc[bl["ID_BC"].map(as_text).isin(val)]
    reel = {as_text(i): to_num(p) * (1 - to_num(r) / 100) for i, p, r in zip(bl["ID_Ligne_DA"], bl["Prix unitaire HT"], bl["Remise %"])}
    e = e.sort_values("Créé le").drop_duplicates(subset=["ID_Ligne_DA"], keep="last")
    rows = []
    for r in e.to_dict("records"):
        p = reel.get(as_text(r["ID_Ligne_DA"]))
        est = to_num(r["PU estimé HT"])
        if p and est:
            rows.append({"Source": as_text(r["Source"]).split(" (")[0], "Écart %": (est - p) / p * 100})
    if not rows:
        return pd.DataFrame()
    d = pd.DataFrame(rows)
    return d.groupby("Source").agg(Lignes=("Écart %", "size"), **{
        "Écart moyen absolu %": ("Écart %", lambda s: s.abs().mean()),
        "Biais %": ("Écart %", "mean")}).round(1).reset_index()


# =========================================================================== 5. écran
def _taux(ctx) -> float:
    from achats import params
    return float(to_num(params(ctx).get(PARAM_TAUX)) or 2.0)


def vue(ctx):
    from achats import _choix_da, params, suivi_lignes
    st.caption("Chiffrez une DA **avant** les réponses des fournisseurs : prix de vos anciens achats (actualisés de "
               f"{_taux(ctx):g} %/an au-delà d'un an), puis estimation par l'IA (achats similaires et prix trouvés sur "
               "internet en Côte d'Ivoire). Vous vérifiez chaque prix, puis générez un **BC estimatif** interne "
               "(« prix estimés, non contractuel ») pour le budget et la préparation de la commande.")
    da = _choix_da(ctx, "tia-da")
    if not da:
        _historique(ctx)
        return
    sl = suivi_lignes(ctx)
    lignes = sl.loc[(sl["ID_DA"].map(as_text) == da["_id"]) & (sl["Reste à commander"] > 0)].sort_values("N° Ligne")
    if not len(lignes):
        st.info("Toutes les lignes de cette DA sont déjà commandées.")
        return
    cle = f"tia-{da['_id']}"
    c1, c2 = st.columns(2)
    web = c1.toggle("Chercher sur internet les articles sans historique", value=True, key=f"{cle}-web",
                    help="Recherche web côté IA (quelques secondes par lot de 8 articles). Un prix trouvé est "
                         "réutilisé 30 jours.")
    verif = c2.toggle("Comparer aussi au marché les articles déjà achetés", value=False, key=f"{cle}-verif",
                      help="Ajoute un prix marché à côté du prix historique pour repérer un fournisseur trop cher.")
    taux = _taux(ctx)
    if st.button(f"🤖 Tarifer les {len(lignes)} ligne(s)", type="primary", key=f"{cle}-go", disabled=not ia.disponible()):
        res = {}
        jours = int(to_num(params(ctx).get(PARAM_CACHE)) or 30)
        cache = cache_web(ctx, jours)
        a_estimer = []
        with st.spinner("Recherche dans l'historique des achats…"):
            for l in lignes.to_dict("records"):
                i = as_text(l["_id"])
                r = interne(ctx, l, taux)
                if r:
                    res[i] = r
                if r is None and _cle(l) in cache:
                    res[i] = dict(cache[_cle(l)])
                    continue
                if r is None or verif:
                    a_estimer.append({"id": i, "designation": as_text(l["Désignation"]), "reference": as_text(l["Référence"]),
                                      "unite": as_text(l["Colisage"]), "quantite": float(to_num(l["Reste à commander"])),
                                      "usage": as_text(l.get("Usage")), "engin": as_text(l.get("Code_Parc")),
                                      "achats_similaires_pwc": similaires(ctx, l),
                                      **({"prix_historique_pwc": r["pu"]} if r else {})})
        if a_estimer:
            with st.spinner(f"L'IA estime {len(a_estimer)} article(s)" + (" avec recherche web…" if web else "…")):
                est = estimer_ia(ctx, a_estimer, web)
            for i, e in est.items():
                p = to_num(e.get("prix_ht_fcfa"))
                liens = e.get("sources_verifiees") or e.get("sources") or []
                meth = {"analogie": "IA · analogie", "web": "IA · web", "mixte": "IA · web + analogie"}.get(
                    as_text(e.get("methode")), "")
                if i in res:  # vérification marché d'un prix historique
                    if p:
                        res[i]["marche"] = p
                        res[i]["detail"] += f" · marché ≈ {fmt_montant(p)} F ({as_text(e.get('justification'))[:140]})"
                        res[i]["liens"] = liens
                    continue
                if p:
                    res[i] = {"pu": round(p), "bas": round(to_num(e.get("prix_bas")) or p),
                              "haut": round(to_num(e.get("prix_haut")) or p), "methode": meth,
                              "confiance": as_text(e.get("confiance")) or "faible",
                              "detail": as_text(e.get("justification")), "liens": liens, "fournisseur": ""}
                else:
                    res[i] = {"pu": 0, "bas": 0, "haut": 0, "methode": "aucune", "confiance": "faible",
                              "detail": as_text(e.get("justification")) or "aucune base fiable : saisir le prix",
                              "liens": [], "fournisseur": ""}
        st.session_state[cle] = res
        st.session_state[f"{cle}-v"] = st.session_state.get(f"{cle}-v", 0) + 1
    res = st.session_state.get(cle)
    if not res:
        if not ia.disponible():
            st.info("Assistant IA non configuré : la tarification IA est indisponible.")
        _historique(ctx)
        return

    # ---- grille de vérification
    p = params(ctx)
    tva = to_num(p.get("Taux TVA (%)"))
    rows = []
    for l in lignes.to_dict("records"):
        r = res.get(as_text(l["_id"])) or {"pu": 0, "bas": 0, "haut": 0, "methode": "aucune", "confiance": "faible",
                                           "detail": "", "liens": [], "fournisseur": ""}
        rows.append({"Inclure": True, "ID": as_text(l["_id"]), "Code Article": as_text(l["Code Article"]),
                     "Désignation": as_text(l["Désignation"]), "Référence": as_text(l["Référence"]),
                     "Code parc": as_text(l["Code_Parc"]), "Unité": as_text(l["Colisage"]),
                     "Quantité": float(to_num(l["Reste à commander"])), "Prix unitaire HT": float(r["pu"] or 0),
                     "Fourchette": f"{fmt_montant(r['bas'])} – {fmt_montant(r['haut'])}" if r["pu"] else "—",
                     "Source": r["methode"], "Confiance": CONF.get(r["confiance"], "Faible"),
                     "Remise %": 0.0, "TVA %": tva, "Justification": r["detail"]})
    g = pd.DataFrame(rows)
    ed = st.data_editor(g, hide_index=True, width="stretch", key=f"{cle}-ed-{st.session_state.get(f'{cle}-v', 0)}",
                        disabled=["Désignation", "Fourchette", "Source", "Confiance", "Justification"],
                        column_config={"ID": None, "Code Article": None, "Remise %": None,
                                       "Inclure": st.column_config.CheckboxColumn("✓", width="small"),
                                       "Prix unitaire HT": st.column_config.NumberColumn("P.U. HT estimé (FCFA)",
                                                                                          min_value=0.0, format="%.0f"),
                                       "Quantité": st.column_config.NumberColumn(min_value=0.0, format="%.2f"),
                                       "TVA %": st.column_config.NumberColumn(min_value=0.0, max_value=100.0, format="%.1f"),
                                       "Justification": st.column_config.TextColumn(width="large")})
    n_c = {k: int((g["Confiance"] == v).sum()) for k, v in CONF.items()}
    st.caption(f"Confiance : {n_c['eleve']} élevée · {n_c['moyen']} moyenne · {n_c['faible']} faible. "
               "Vérifiez en priorité les lignes « Faible » et celles sans prix.")
    liens = [(r["Désignation"], res.get(r["ID"], {}).get("liens") or []) for r in rows]
    if any(x for _, x in liens):
        with st.expander("Sources internet des prix"):
            for d, ls in liens:
                if ls:
                    st.markdown(f"**{d}** · " + " · ".join(f"[{i + 1}]({u})" for i, u in enumerate(ls[:5])))
    fours = [res.get(r["ID"], {}).get("fournisseur") for r in rows]
    fours = [f for f in fours if f]
    from achats import fournisseurs
    lst = fournisseurs(ctx)
    defaut = max(set(fours), key=fours.count) if fours else ""
    c1, c2 = st.columns(2)
    four = c1.selectbox("Fournisseur pressenti", ([defaut] if defaut and defaut not in lst else []) + lst,
                        index=None if not defaut else (([defaut] if defaut not in lst else []) + lst).index(defaut),
                        accept_new_options=True, key=f"{cle}-four", placeholder="À consulter (facultatif)")
    obs = c2.text_input("Observations", key=f"{cle}-obs")
    sel = ed.loc[ed["Inclure"].astype(bool) & (ed["Quantité"].map(to_num) > 0)].to_dict("records")
    tot = totaux(sel, tva)
    sans = [x["Désignation"] for x in sel if to_num(x["Prix unitaire HT"]) <= 0]
    a, b, c = st.columns(3)
    a.metric("Total HT estimé", f"{fmt_montant(tot['Total HT'])} F")
    b.metric("TVA", f"{fmt_montant(tot['Montant TVA'])} F")
    c.metric("Total TTC estimé", f"{fmt_montant(tot['Total TTC'])} F")
    if sans:
        st.warning("Sans prix : " + ", ".join(sans) + ". Saisissez-les ou décochez ces lignes.")
    if st.button("📄 Générer le BC estimatif", type="primary", key=f"{cle}-gen", disabled=not sel or bool(sans)):
        pdf_b, num = enregistrer(ctx, da, sel, res, as_text(four), obs, tva, taux, tot)
        st.session_state[f"{cle}-pdf"] = (num, pdf_b)
    if st.session_state.get(f"{cle}-pdf"):
        num, pdf_b = st.session_state[f"{cle}-pdf"]
        st.success(f"BC estimatif **{num}** enregistré. Il sert de budget ; la commande réelle passe par le TCP.")
        st.download_button("Télécharger le BC estimatif (PDF)", pdf_b, file_name=f"{num}.pdf", mime="application/pdf",
                           key=f"{cle}-dl")
    _historique(ctx)


def enregistrer(ctx, da: dict, sel: list[dict], res: dict, four: str, obs: str, tva: float, taux: float,
                tot: dict) -> tuple[bytes, str]:
    e = ctx.load(TABLE)
    n = len(set(e["N° Estimation"].map(as_text))) + 1 if len(e) else 1
    num = f"EST-{date.today():%Y%m}-{n:03d}"
    ide, quand = nouvel_id(10), maintenant()
    rows = []
    for k, x in enumerate(sel, 1):
        r = res.get(x["ID"], {})
        modifie = abs(to_num(x["Prix unitaire HT"]) - to_num(r.get("pu"))) > .5
        rows.append({"ID_Estimation": ide, "N° Estimation": num, "Date": date.today().isoformat(), "ID_DA": da["_id"],
                     "N° DA": as_text(da["N° DA"]), "Chantier": as_text(da["Chantier"]), "Fournisseur pressenti": four,
                     "ID_Ligne_DA": x["ID"], "N° Ligne": k, "Code Article": x["Code Article"],
                     "Désignation": x["Désignation"], "Référence": x["Référence"], "Unité": x["Unité"],
                     "Quantité": to_num(x["Quantité"]), "PU estimé HT": to_num(x["Prix unitaire HT"]),
                     "Prix bas": r.get("bas", ""), "Prix haut": r.get("haut", ""), "TVA %": to_num(x["TVA %"]),
                     "Montant HT": montant_ligne(x["Quantité"], x["Prix unitaire HT"]),
                     "Source": ("saisie acheteur" if modifie else as_text(r.get("methode"))),
                     "Confiance": "Saisie manuelle" if modifie else CONF.get(r.get("confiance"), "Faible"),
                     "Détail": (("Prix saisi par l'acheteur · estimation initiale : " if modifie else "")
                                + as_text(x["Justification"]))[:500], "Liens": " ".join(r.get("liens") or [])[:1500],
                     "Clé prix": _cle({"Désignation": x["Désignation"], "Référence": x["Référence"], "Colisage": x["Unité"]}),
                     "Actualisation %/an": taux, "Total TTC": tot["Total TTC"], "Observations": obs,
                     "Créé par": ctx.user["Nom"], "Créé le": quand})
    ctx.get_store().append(TABLE, rows)
    ctx.refresh()
    return pdf_estimation(ctx, rows), num


def pdf_estimation(ctx, rows: list[dict]) -> bytes:
    from achats import params
    from pdf import build_bc_pdf
    r0 = rows[0]
    lignes = [{"N° Ligne": r["N° Ligne"], "Désignation": r["Désignation"], "Référence": r["Référence"],
               "Code_Parc": "", "Quantité": r["Quantité"], "Unité": r["Unité"], "Prix unitaire HT": r["PU estimé HT"],
               "Remise %": 0, "TVA %": r["TVA %"]} for r in rows]
    tot = totaux(lignes, to_num(r0["TVA %"]))
    bc = {"N° BC": r0["N° Estimation"], "Date BC": r0["Date"], "Statut": "Estimatif", "Chantier": r0["Chantier"],
          "Fournisseur": r0["Fournisseur pressenti"] or "À consulter", "N° DA": r0["N° DA"], "Magasin": "",
          "Taux TVA": r0["TVA %"], "Condition règlement": "à définir à la commande",
          "Observations": ("Prix estimés avant consultation des fournisseurs, à confirmer par TCP. "
                           + as_text(r0.get("Observations"))).strip(),
          "Total HT": tot["Total HT"], "Montant TVA": tot["Montant TVA"], "Total TTC": tot["Total TTC"]}
    annexe = [{"Désignation": f"{r['Désignation']} {r['Référence']}".strip(), "Prix": fmt_montant(r["PU estimé HT"]),
               "Fourchette": f"{fmt_montant(r['Prix bas'])} – {fmt_montant(r['Prix haut'])}" if to_num(r["Prix bas"]) else "",
               "Source": r["Source"], "Confiance": r["Confiance"], "Détail": r["Détail"],
               "Liens": r["Liens"]} for r in rows]
    ch = as_text(r0["Chantier"])
    return build_bc_pdf(bc, lignes, params(ctx), ctx.refs()["chantiers"].get(ch, ch), annexe=annexe)


def _historique(ctx):
    e = ctx.load(TABLE)
    if not len(e):
        return
    st.markdown("##### BC estimatifs")
    g = e.groupby("N° Estimation", sort=False).agg(Date=("Date", "first"), DA=("N° DA", "first"),
                                                     Chantier=("Chantier", "first"), Lignes=("ID_Ligne_DA", "size"),
                                                     TTC=("Total TTC", "first"), Par=("Créé par", "first")).reset_index()
    g = g.iloc[::-1]
    num = st.selectbox("Retélécharger un BC estimatif", g["N° Estimation"], index=None, key="tia-hist",
                       format_func=lambda n: f"{n} · {g.set_index('N° Estimation').at[n, 'DA']} · "
                                             f"{fmt_montant(to_num(g.set_index('N° Estimation').at[n, 'TTC']))} F TTC")
    if num:
        rows = e.loc[e["N° Estimation"].map(as_text) == num].to_dict("records")
        st.download_button("Télécharger", pdf_estimation(ctx, rows), file_name=f"{num}.pdf", mime="application/pdf",
                           key="tia-hist-dl")
    pr = precision(ctx)
    if len(pr):
        st.markdown("##### Précision des estimations")
        st.caption("Écart entre le prix estimé et le prix réellement commandé (BC validés). Biais positif : "
                   "l'estimation était trop haute.")
        st.dataframe(pr, hide_index=True, width="stretch")
