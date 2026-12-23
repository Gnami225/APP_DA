"""Assistance par l'IA (Claude, API Anthropic) dans toute l'application.

- DA en langage naturel (texte ou dictée au micro du clavier) -> lignes du catalogue ;
- lecture de documents (photo ou PDF) : devis / proforma -> prix du TCP et du BC, bon de livraison -> réception ;
- aide au catalogage des articles saisis hors catalogue ;
- rédaction (motifs de rejet, relances fournisseurs, commentaire de la période) ;
- assistant d'analyse : questions en français, chiffres calculés par l'application (outils), jamais inventés.

Secrets Streamlit :
    [ia]
    api_key = "sk-ant-…"                 # console.anthropic.com > API keys
    model = "claude-sonnet-5-5"           # facultatif
    model_rapide = "claude-haiku-5-5"     # facultatif (extraction simple)
L'IA est appelée seulement quand l'utilisateur clique sur un bouton « IA » : aucun effet sur la vitesse du reste.
"""
from __future__ import annotations

import base64
import io
import json
import re
import unicodedata

import pandas as pd
import streamlit as st

from logic import as_text

MODELES = ["claude-sonnet-5-5", "claude-sonnet-5", "claude-sonnet-4-6"]
MODELES_RAPIDES = ["claude-haiku-5-5", "claude-haiku-4-5"]
CONTEXTE_PWC = ("Tu assistes PWC (Public Work Contractor), entreprise de BTP et de logistique en Côte d'Ivoire : "
                "chantiers, parc d'engins et de camions, achats (demandes d'achat DA, tableaux comparatifs TCP, bons "
                "de commande BC). Montants en francs CFA (F). Réponds en français, de façon précise et concise.")


class IAErreur(Exception):
    pass


# =========================================================================== appel de l'API
def _conf() -> dict:
    """Section [ia] des secrets ; tolère aussi ANTHROPIC_API_KEY / api_key à la racine, ou une clé « sk-ant-… »
    rangée par erreur dans une autre section (oubli de la ligne [ia], ordre des sections)."""
    c = {}
    try:
        sec = st.secrets
        for nom in ("ia", "IA", "anthropic", "claude"):
            if nom in sec:
                c = {k.lower(): v for k, v in dict(sec[nom]).items()}
                break
        if not as_text(c.get("api_key")):
            for k in ("ANTHROPIC_API_KEY", "anthropic_api_key", "api_key", "API_KEY"):
                if as_text(sec.get(k)).startswith("sk-ant"):
                    c["api_key"] = sec[k]
                    break
        if not as_text(c.get("api_key")):  # clé tombée dans une autre section
            for nom in sec:
                try:
                    for k, v in dict(sec[nom]).items():
                        if as_text(v).strip().startswith("sk-ant"):
                            c["api_key"] = v
                except Exception:
                    continue
    except Exception:
        pass
    if c.get("api_key"):
        c["api_key"] = as_text(c["api_key"]).strip().strip('"').strip("'")
    return c


def diagnostic() -> str:
    """Pour l'administrateur : sections présentes dans les secrets (noms seulement, jamais les valeurs)."""
    try:
        noms = list(st.secrets.keys())
    except Exception:
        return "Secrets illisibles (fichier secrets invalide)."
    return ("Sections / clés trouvées dans les secrets : " + ", ".join(noms[:20])
            + ". Attendu : une section [ia] contenant api_key = \"sk-ant-…\".")


def disponible() -> bool:
    return bool(_conf().get("api_key"))


@st.cache_resource(show_spinner=False)
def _client(cle: str):
    import anthropic
    return anthropic.Anthropic(api_key=cle, max_retries=2, timeout=120)


def _modeles(rapide: bool) -> list[str]:
    c = _conf()
    prefere = as_text(c.get("model_rapide" if rapide else "model"))
    liste = (MODELES_RAPIDES + MODELES) if rapide else MODELES
    return ([prefere] if prefere else []) + [m for m in liste if m != prefere]


def _creer(**kw):
    """Appel Messages API, en essayant les modèles dans l'ordre (un modèle absent passe au suivant)."""
    import anthropic
    c = _conf()
    if not c.get("api_key"):
        raise IAErreur("IA non configurée : ajoutez la clé API dans les secrets (section [ia]).")
    derniere = None
    for m in _modeles(kw.pop("rapide", False)):
        try:
            resp = _client(c["api_key"]).messages.create(model=m, **kw)
            _compter(m, resp)
            return resp
        except anthropic.NotFoundError as e:
            derniere = e
            continue
        except anthropic.AuthenticationError:
            raise IAErreur("Clé API refusée : vérifiez la clé dans les secrets [ia].")
        except anthropic.RateLimitError:
            raise IAErreur("Limite d'utilisation de l'IA atteinte : réessayez dans une minute.")
        except anthropic.APIConnectionError:
            raise IAErreur("IA injoignable : vérifiez la connexion internet.")
        except anthropic.APIStatusError as e:
            msg = _message_api(e)
            if e.status_code == 400 and "web search" in msg.lower() and any(
                    x in msg.lower() for x in ("not enabled", "disabled", "not allowed", "enable")):
                raise IAErreur("Recherche web non activée pour votre organisation : dans la Claude Console "
                               "(platform.claude.com), Settings > Privacy (ou Organisation), activez « Web search », "
                               f"puis relancez. Détail : {msg}")
            if e.status_code == 400 and ("credit" in msg.lower() or "balance" in msg.lower()):
                raise IAErreur(f"Crédits API insuffisants : rechargez dans la Claude Console (Billing). Détail : {msg}")
            raise IAErreur(f"Erreur du service IA ({e.status_code}) : {msg or 'réessayez.'}")
    raise IAErreur(f"Aucun modèle Claude disponible avec cette clé ({derniere}).")


# =========================================================================== consommation (compteur)
# Tarifs indicatifs en $ par million de jetons (entrée, sortie) ; recherche web : 0,01 $ par recherche.
TARIFS = {"claude-sonnet-5-5": (2.0, 10.0), "claude-sonnet-5": (2.0, 10.0), "claude-sonnet-4-6": (3.0, 15.0),
          "claude-haiku-5-5": (0.10, 0.50), "claude-haiku-4-5": (1.0, 5.0)}
PRIX_RECHERCHE = 0.01
FONCTIONS = {
    "chercher_web": "Sourcing Internet", "completer_fiche": "Fiche fournisseur (web)",
    "verifier_doublons_fournisseurs": "Doublons fournisseurs", "cataloguer_auto": "Catalogage automatique",
    "proposer_catalogage": "Catalogage (propositions)", "ui": "Assistant d'analyse", "commentaire": "Commentaire de période",
    "_tour": "DA en conversation", "_aide": "Aide (questions)", "da_par_ia": "DA par l'IA (texte / document)",
    "_bc_ia": "BC par l'IA", "ui_lecture": "Lecture de document",
    "_traiter": "Réception BL (lecture)", "onglet_bl": "Réception BL (lecture)", "_sorties": "Magasin : sortie dictée",
    "_inventaire": "Magasin : inventaire dicté", "_relance": "Relance fournisseur", "_cb": "Reformulation motif",
    "vue_sourcing": "Cotations (sourcing)", "_table_decisions": "Catalogage (propositions)",
    "_catalogage_auto": "Catalogage automatique", "lire_devis": "TCP : lecture des devis",
    "modifier_offres": "TCP : saisie en langage naturel", "recommander_tcp": "TCP : recommandation",
    "motif_tcp": "TCP : rédaction du motif", "lire_fiche_stock": "Magasin : lecture des fiches de stock",
    "lire_pointage": "Logistique : lecture fiche de pointage", "saisie_journal": "Logistique : saisie dictée",
    "rapport_journalier": "Logistique : compte rendu du jour"}
_JOURNAL = {"lignes": [], "depuis": None, "store": None}


def brancher_conso(get_store):
    """L'application fournit l'accès à la base pour enregistrer la consommation (table CONSO_IA)."""
    _JOURNAL["store"] = get_store


def _appelant() -> str:
    """Fonction de l'application à l'origine de l'appel (pour le compteur de consommation)."""
    import inspect
    pile = inspect.stack(0)[2:40]  # sans relire les fichiers source (beaucoup plus rapide)
    for f in pile:
        if f.function in FONCTIONS:
            return FONCTIONS[f.function]
    for f in pile:
        if not f.filename.endswith("/ia.py") and "streamlit" not in f.filename:
            return f"{f.filename.rsplit('/', 1)[-1][:-3]}.{f.function}"
    return "?"


def _compter(modele: str, resp):
    try:
        u = resp.usage
        e, s_ = int(getattr(u, "input_tokens", 0) or 0), int(getattr(u, "output_tokens", 0) or 0)
        e += int(getattr(u, "cache_read_input_tokens", 0) or 0) + int(getattr(u, "cache_creation_input_tokens", 0) or 0)
        stu = getattr(u, "server_tool_use", None)
        rw = int(getattr(stu, "web_search_requests", 0) or 0) if stu else 0
        pe, ps = TARIFS.get(modele, (3.0, 15.0))
        try:
            nom = as_text(st.session_state.get("user", {}).get("Nom"))
        except Exception:
            nom = ""
        from datetime import datetime
        _JOURNAL["lignes"].append({"Date": datetime.now().isoformat(timespec="seconds"), "Utilisateur": nom,
                                   "Fonction": _appelant(), "Modèle": modele, "Jetons entrée": e, "Jetons sortie": s_,
                                   "Recherches web": rw,
                                   "Coût estimé $": round(e / 1e6 * pe + s_ / 1e6 * ps + rw * PRIX_RECHERCHE, 5)})
        _JOURNAL["depuis"] = _JOURNAL["depuis"] or datetime.now()
        if len(_JOURNAL["lignes"]) >= 8 or (datetime.now() - _JOURNAL["depuis"]).seconds > 120:
            vider_conso()
    except Exception:
        pass


def vider_conso():
    """Écrit les appels mémorisés dans CONSO_IA (par lots : pas d'écriture à chaque appel)."""
    if not _JOURNAL["lignes"] or not _JOURNAL["store"]:
        return
    lignes, _JOURNAL["lignes"], _JOURNAL["depuis"] = _JOURNAL["lignes"], [], None
    try:
        _JOURNAL["store"]().append("CONSO_IA", lignes)
    except Exception:
        _JOURNAL["lignes"] = lignes + _JOURNAL["lignes"]


def _message_api(e) -> str:
    """Message lisible renvoyé par l'API (sans données sensibles)."""
    try:
        b = e.body if isinstance(e.body, dict) else {}
        return as_text((b.get("error") or {}).get("message") or getattr(e, "message", ""))[:300]
    except Exception:
        return as_text(getattr(e, "message", ""))[:300]


def _texte(resp) -> str:
    return "\n".join(b.text for b in resp.content if getattr(b, "type", "") == "text").strip()


def _json_du_texte(t: str):
    m = re.search(r"\{.*\}|\[.*\]", t, re.S)
    if not m:
        raise IAErreur("Réponse de l'IA illisible : réessayez.")
    return json.loads(m.group(0))


def structure(system: str, contenu, outil: dict, rapide: bool = False, max_tokens: int = 8000) -> dict:
    """Réponse structurée : l'IA doit appeler l'outil `outil` (schéma JSON) ; à défaut, JSON dans le texte."""
    resp = _creer(system=system + f"\n\nRéponds uniquement en appelant l'outil « {outil['name']} ».",
                  messages=[{"role": "user", "content": contenu}], tools=[outil], max_tokens=max_tokens,
                  rapide=rapide)
    for b in resp.content:
        if getattr(b, "type", "") == "tool_use" and b.name == outil["name"]:
            return b.input
    return _json_du_texte(_texte(resp))


def texte(system: str, contenu, rapide: bool = False, max_tokens: int = 3000) -> str:
    return _texte(_creer(system=system, messages=[{"role": "user", "content": contenu}], max_tokens=max_tokens,
                         rapide=rapide))


def agent(system: str, messages: list[dict], outils: dict, max_tours: int = 6) -> tuple[str, list[dict]]:
    """Boucle d'outils : l'IA appelle les fonctions de calcul de l'application, puis rédige la réponse.
    outils : nom -> (schéma, fonction(**args) -> (résultat texte/JSON, tableau DataFrame ou None))."""
    msgs = list(messages)
    traces = []
    for _ in range(max_tours):
        resp = _creer(system=system, messages=msgs, tools=[s for s, _f in outils.values()], max_tokens=8000)
        appels = [b for b in resp.content if getattr(b, "type", "") == "tool_use"]
        if not appels:
            return _texte(resp), traces
        msgs.append({"role": "assistant", "content": resp.content})
        res = []
        for b in appels:
            schema, f = outils.get(b.name, (None, None))
            try:
                sortie, table = f(**b.input) if f else (f"Outil inconnu : {b.name}", None)
            except Exception as e:  # paramètre invalide : l'IA corrige au tour suivant
                sortie, table = f"Erreur : {e}", None
            traces.append({"outil": b.name, "parametres": b.input, "table": table})
            res.append({"type": "tool_result", "tool_use_id": b.id, "content": as_text(sortie)[:60000]})
        msgs.append({"role": "user", "content": res})
    return "Analyse trop longue : reformulez la question plus simplement.", traces


# =========================================================================== fichiers (images, PDF)
def bloc_fichier(nom: str, contenu: bytes, max_px: int = 1600) -> dict:
    """Bloc image (réduite à 1 600 px) ou PDF pour l'API ; un Excel / CSV est envoyé sous forme de texte."""
    if nom.lower().endswith((".xlsx", ".xls", ".csv")):
        import pandas as pd
        if nom.lower().endswith(".csv"):
            feuilles = {"CSV": pd.read_csv(io.BytesIO(contenu), sep=None, engine="python", header=None)}
        else:
            feuilles = pd.read_excel(io.BytesIO(contenu), sheet_name=None, header=None)
        txt = "\n\n".join(f"### Feuille {n}\n" + f.dropna(how="all").dropna(axis=1, how="all").head(1500)
                           .to_csv(sep=";", index=False, header=False) for n, f in feuilles.items())
        return {"type": "text", "text": f"Contenu du fichier {nom} :\n{txt[:150000]}"}
    if nom.lower().endswith(".pdf"):
        return {"type": "document", "source": {"type": "base64", "media_type": "application/pdf",
                                               "data": base64.b64encode(contenu).decode()}}
    from PIL import Image, ImageOps
    im = ImageOps.exif_transpose(Image.open(io.BytesIO(contenu))).convert("RGB")
    im.thumbnail((max_px, max_px))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=85)
    return {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                        "data": base64.b64encode(buf.getvalue()).decode()}}


# =========================================================================== recherche locale dans le catalogue
def _plat(t) -> str:
    t = unicodedata.normalize("NFKD", as_text(t).upper())
    return " ".join("".join(c for c in t if not unicodedata.combining(c)).replace(",", ".").split())


def _jetons(t: str) -> list[str]:
    return [x for x in re.split(r"[^A-Z0-9./]+", _plat(t)) if x and x not in {"DE", "DU", "LA", "LE", "LES", "ET",
                                                                              "POUR", "EN", "A", "AU", "AVEC"}]


@st.cache_resource(show_spinner=False, max_entries=8)
def _index_catalogue(version, _art: pd.DataFrame) -> list[tuple]:
    out = []
    for c, d, r, f, u in zip(_art["Code Article"], _art["Désignation"], _art["Référence"], _art["Famille"],
                             _art["Colisage"]):
        if as_text(c):
            out.append((as_text(c), as_text(d), as_text(r), as_text(f), as_text(u), set(_jetons(d)),
                        set(_jetons(r)), _plat(d)))
    return out


def candidats(art: pd.DataFrame, requete: str, n: int = 10, version=0) -> list[dict]:
    """Articles du catalogue les plus proches d'une description (recherche locale, sans IA)."""
    import difflib
    q = _jetons(requete)
    if not q:
        return []
    qs, qp = set(q), _plat(requete)
    res = []
    for code, d, r, f, u, jd, jr, pd_ in _index_catalogue(version, art):
        s = 0.0
        for t in qs:
            if t in jd:
                s += 3
            elif t in jr:
                s += 2
            elif len(t) >= 3 and any(x.startswith(t) or t.startswith(x) for x in jd if len(x) >= 3):
                s += 1.5
            elif len(t) >= 2 and any(t in x for x in jr):
                s += 1
        if s <= 0:
            continue
        s += 2 * difflib.SequenceMatcher(None, qp[:40], pd_[:40]).ratio()
        res.append((s, {"code": code, "designation": d, "reference": r, "famille": f, "colisage": u}))
    res.sort(key=lambda x: -x[0])
    return [x[1] for x in res[:n]]


# =========================================================================== 1. DA en langage naturel
_OUTIL_EXTRAIRE = {
    "name": "extraire_besoins",
    "description": "Liste des articles demandés dans le texte.",
    "input_schema": {"type": "object", "properties": {"articles": {"type": "array", "items": {
        "type": "object", "properties": {
            "texte": {"type": "string", "description": "RECOPIE EXACTE de la ligne telle qu'écrite (désignation "
                                                      "complète, même orthographe, sans la quantité ni le prix)"},
            "designation": {"type": "string", "description": "type d'article, ex. PNEU, FILTRE A GASOIL, CIMENT"},
            "designation_doc": {"type": "string", "description": (
                "NATURE de l'article telle que sur le document, propre : en MAJUSCULES, au singulier, abréviation "
                "de type développée (DPN → DISJONCTEUR PHASE-NEUTRE ; « Prises » → PRISE ; « Paquets de dominos » → "
                "DOMINO), avec le qualificatif qui change l'article (INTERRUPTEUR DIFFERENTIEL, PRISE ETANCHE, GLOBE DE "
                "DOUCHE, SPOT ENCASTRE). Sans calibre, dimension, marque ni quantité.")},
            "reference_doc": {"type": "string", "description": (
                "le RESTE du libellé du document, recopié tel qu'écrit (mêmes mots, même orthographe) : calibre, "
                "dimension, puissance, marque, variante. Ex. « DPN de 20 Ampères LE Grand » → « 20 Ampères LE Grand » ; "
                "« Globes Led de 18 W » → « Led 18 W ». Vide s'il ne reste rien.")},
            "caracteristiques": {"type": "string", "description": "dimensions, référence, marque, norme…"},
            "quantite": {"type": "number"},
            "unite": {"type": "string", "description": "unité dite (sac, tonne, litre, unité…) ou vide"},
            "engin": {"type": "string", "description": "engin ou véhicule concerné, tel que dit (ex. camion 12)"},
            "usage": {"type": "string", "description": "usage ou destination, déduit du texte si possible"}},
        "required": ["texte", "designation", "designation_doc", "reference_doc", "quantite"]}},
        "entete": {"type": "object", "description": "si indiqué (formulaire de DA, liste écrite…)", "properties": {
            "priorite": {"type": "string", "enum": ["Normale", "Urgente", "Critique"]},
            "date_besoin": {"type": "string", "description": "AAAA-MM-JJ"},
            "observations": {"type": "string"}}}},
        "required": ["articles"]}}

_OUTIL_CHOISIR = {
    "name": "choisir_articles",
    "description": "Pour chaque besoin, article du catalogue retenu (ou proposition hors catalogue).",
    "input_schema": {"type": "object", "properties": {"choix": {"type": "array", "items": {
        "type": "object", "properties": {
            "index": {"type": "integer"},
            "code": {"type": ["string", "null"], "description": "code d'un des candidats, ou null si aucun ne "
                                                                 "correspond vraiment"},
            "colisage": {"type": "string", "description": "unité de commande à utiliser"},
            "quantite": {"type": "number", "description": "quantité convertie dans ce colisage si besoin"},
            "code_parc": {"type": "string", "description": "code parc de l'engin s'il est identifiable dans la "
                                                           "liste fournie, sinon vide"},
            "designation_proposee": {"type": "string", "description": "si code null : type d'article standardisé"},
            "reference_proposee": {"type": "string", "description": "si code null : référence standardisée"},
            "confiance": {"type": "string", "enum": ["haute", "moyenne", "faible"]},
            "remarque": {"type": "string", "description": "point à vérifier par le demandeur, sinon vide"}},
        "required": ["index", "code", "colisage", "quantite", "confiance"]}}}, "required": ["choix"]}}


def analyser_besoin(texte_libre: str, art: pd.DataFrame, parc: pd.DataFrame, colisages: list[str],
                    version=0) -> list[dict]:
    """Texte libre -> lignes de DA rattachées au catalogue (2 appels : extraction, puis choix parmi des
    candidats trouvés localement dans le catalogue)."""
    return _analyser(texte_libre, art, parc, colisages, version, rapide=True)[0]


def analyser_document_da(nom: str, contenu: bytes, art: pd.DataFrame, parc: pd.DataFrame, colisages: list[str],
                         version=0, consigne: str = "") -> tuple[list[dict], dict]:
    """Photo / PDF (DA papier, liste manuscrite, devis, capture…) -> (lignes de DA, en-tête lu)."""
    return _analyser([bloc_fichier(nom, contenu),
                      {"type": "text", "text": "Document : demande, devis ou liste de besoins d'un chantier. Lis TOUTES "
                                               "les lignes dans l'ordre (même manuscrites) ; dans « texte », recopie "
                                               "chaque désignation exactement comme écrite ; sépare-la en "
                                               "designation_doc (nature de l'article, propre) et reference_doc "
                                               "(le reste, mot pour mot) ; quantité exacte de la colonne Qté ; "
                                               "unité si écrite (paquet, rouleau, m², sac…)." + (f" Précision : {consigne}" if consigne
                                                                                else "")}],
                     art, parc, colisages, version, rapide=False)


_OUTIL_DECOUPER = {
    "name": "decouper_libelles",
    "description": "Découpage de chaque libellé en nature de l'article + reste du libellé.",
    "input_schema": {"type": "object", "properties": {"lignes": {"type": "array", "items": {
        "type": "object", "properties": {
            "index": {"type": "integer"},
            "designation": {"type": "string", "description": "NATURE de l'article, MAJUSCULES, singulier, sans "
                                                             "accent, abréviation de type développée (DPN → "
                                                             "DISJONCTEUR PHASE-NEUTRE), qualificatif qui change "
                                                             "l'article inclus (INTERRUPTEUR DIFFERENTIEL, PRISE "
                                                             "ETANCHE, GLOBE DE DOUCHE)"},
            "reference": {"type": "string", "description": "le RESTE du libellé, mot pour mot (calibre, dimension, "
                                                           "puissance, marque, variante), sans « de » initial"},
            "unite": {"type": "string", "description": "unité si le libellé l'indique (paquet, rouleau…), sinon vide"}},
        "required": ["index", "designation", "reference"]}}}, "required": ["lignes"]}}

EXEMPLES_DECOUPAGE = """Règles électricité : DPN = disjoncteur phase + neutre → DISJONCTEUR PHASE-NEUTRE ;
« inter différentiel » / « interrupteur différentiel » → INTERRUPTEUR DIFFERENTIEL (ce n'est PAS un disjoncteur) ;
« disjoncteur différentiel » → DISJONCTEUR DIFFERENTIEL ; ne jamais confondre ces trois articles.
Exemples :
« DPN de 20 Ampères LE Grand » → DISJONCTEUR PHASE-NEUTRE | 20 Ampères LE Grand
« DPN inter différentiel de 63 Ampères LE Grand monophasé » → INTERRUPTEUR DIFFERENTIEL | 63 Ampères LE Grand monophasé (DPN)
« Disjoncteur différentiel 40A 30mA » → DISJONCTEUR DIFFERENTIEL | 40A 30mA
« Prises étanches encastrées » → PRISE ETANCHE | encastrées
« Contacts simples V/V » → INTERRUPTEUR SIMPLE VA-ET-VIENT | V/V
« Globes Led de 18 W » → GLOBE | Led 18 W
« Paquets de dominos N°10 LE Grand » → DOMINO | N°10 LE Grand (unité : paquet)
« Barre de bornet de terre » → BARRE DE TERRE | bornet"""


def decouper_libelles(textes: list[str]) -> list[dict]:
    """Libellés bruts -> [{designation, reference, unite}] (même ordre)."""
    if not textes:
        return []
    r = structure(CONTEXTE_PWC + " Découpe chaque libellé d'article : désignation = nature de l'article (propre), "
                  "référence = le reste du libellé recopié mot pour mot. " + EXEMPLES_DECOUPAGE,
                  json.dumps([{"index": i, "libelle": t} for i, t in enumerate(textes)], ensure_ascii=False),
                  _OUTIL_DECOUPER, rapide=True)
    par = {x.get("index"): x for x in r.get("lignes", [])}
    return [par.get(i, {}) for i in range(len(textes))]


def _analyser(contenu, art, parc, colisages, version, rapide) -> tuple[list[dict], dict]:
    ex = structure(CONTEXTE_PWC + " Extrais chaque article demandé, avec sa quantité ; et l'en-tête s'il est "
                   "indiqué (priorité, date de besoin, observations). Pour chaque ligne, remplis designation_doc "
                   "(nature de l'article) et reference_doc (reste du libellé mot pour mot). " + EXEMPLES_DECOUPAGE
                   + " Usage : déduis-le de l'objet du document s'il n'est pas précisé (ex. « Travaux "
                   "d'électricité »).", contenu, _OUTIL_EXTRAIRE, rapide=rapide)
    besoins = ex.get("articles") or []
    entete = ex.get("entete") or {}
    if not besoins:
        return [], entete
    manque = [i for i, b in enumerate(besoins) if not as_text(b.get("designation_doc")) and as_text(b.get("texte"))]
    if manque:  # découpage nature / reste du libellé non fourni : appel dédié
        try:
            for i, d in zip(manque, decouper_libelles([as_text(besoins[i]["texte"]) for i in manque])):
                besoins[i]["designation_doc"] = as_text(d.get("designation"))
                besoins[i]["reference_doc"] = as_text(d.get("reference"))
                if as_text(d.get("unite")) and not as_text(besoins[i].get("unite")):
                    besoins[i]["unite"] = as_text(d["unite"])
        except IAErreur:
            pass
    cand = [candidats(art, f"{b.get('designation', '')} {b.get('caracteristiques', '')}", 12, version)
            for b in besoins]
    parcs = [f"{as_text(c)} = {as_text(d)}" for c, d in zip(parc["Code_Parc"], parc["Désignation engin"])
             if as_text(c)][:400]
    demande = {"besoins": [{"index": i, **b, "candidats": cand[i]} for i, b in enumerate(besoins)],
               "codes_parc": parcs, "colisages_autorises": colisages}
    ch = structure(CONTEXTE_PWC + " Pour chaque besoin, choisis l'article du catalogue qui correspond (même type "
                   "ET mêmes caractéristiques : dimension, référence). Si aucun candidat ne correspond vraiment, "
                   "mets code à null et propose une désignation (type d'article, sans dimension) et une référence "
                   "(dimensions, norme) standardisées en MAJUSCULES, comme au catalogue. Choisis le colisage dans "
                   "la liste autorisée ; garde l'unité du catalogue si elle convient.",
                   json.dumps(demande, ensure_ascii=False), _OUTIL_CHOISIR)
    par_i = {int(c["index"]): c for c in ch.get("choix", []) if "index" in c}
    fiche = {as_text(c): (as_text(d), as_text(r), as_text(u)) for c, d, r, u in
             zip(art["Code Article"], art["Désignation"], art["Référence"], art["Colisage"])}
    lignes = []
    for i, b in enumerate(besoins):
        c = par_i.get(i, {})
        code = as_text(c.get("code"))
        if code and code in fiche:
            des, ref, col = fiche[code]
            statut = "✅ Catalogue"
        else:
            code, des = "", as_text(c.get("designation_proposee") or b.get("designation")).upper()
            ref, col = as_text(c.get("reference_proposee") or b.get("caracteristiques")).upper(), ""
            statut = "🆕 Hors catalogue"
        col = as_text(c.get("colisage")) or col or "Unité"
        lignes.append({"Code Article": code, "Désignation": des, "Référence": ref,
                       "Colisage": col if col in colisages else (col or "Unité"),
                       "Quantité": float(c.get("quantite") or b.get("quantite") or 1),
                       "Code_Parc": as_text(c.get("code_parc")) or as_text(b.get("engin")).upper(),
                       "Usage": as_text(b.get("usage")), "Statut": statut,
                       "Confiance": as_text(c.get("confiance")), "À vérifier": as_text(c.get("remarque")),
                       "Texte": as_text(b.get("texte")),
                       "Désignation doc": " ".join(as_text(b.get("designation_doc")).upper().split()),
                       "Référence doc": " ".join(as_text(b.get("reference_doc")).split()),
                       "Unité doc": as_text(b.get("unite"))})
    return lignes, entete


# =========================================================================== 2. lecture de documents
_OUTIL_DOC = {
    "name": "lire_document",
    "description": "Contenu structuré du document (devis, proforma, facture, bon de livraison).",
    "input_schema": {"type": "object", "properties": {
        "type_document": {"type": "string", "enum": ["devis", "proforma", "facture", "bon de livraison", "autre"]},
        "fournisseur": {"type": "string"},
        "numero": {"type": "string", "description": "numéro du document lui-même (n° BL, n° devis, n° facture)"},
        "references_commande": {"type": "array", "items": {"type": "string"},
                                "description": "numéros de bon de commande / commande client / DA cités"},
        "chantier": {"type": "string", "description": "chantier ou lieu de livraison s'il est indiqué"},
        "date": {"type": "string", "description": "AAAA-MM-JJ si lisible"},
        "lignes": {"type": "array", "items": {"type": "object", "properties": {
            "designation": {"type": "string"}, "reference": {"type": "string"},
            "quantite": {"type": "number"}, "unite": {"type": "string"},
            "prix_unitaire_ht": {"type": "number"}, "remise_pct": {"type": "number"},
            "tva_pct": {"type": "number"}, "montant_ht": {"type": "number"}},
            "required": ["designation"]}},
        "total_ht": {"type": "number"}, "total_ttc": {"type": "number"},
        "remise_globale_pct": {"type": "number", "description": "remise globale (%) sur le total, si indiquée"},
        "remise_globale_montant": {"type": "number", "description": "remise globale en F, si indiquée en montant"},
        "conditions": {"type": "string", "description": "conditions de paiement / délai si indiqués"},
        "remarques": {"type": "string", "description": "éléments illisibles ou douteux"}},
        "required": ["lignes"]}}

_OUTIL_RAPPROCHER = {
    "name": "rapprocher",
    "description": "Correspondance entre les lignes du document et les lignes attendues.",
    "input_schema": {"type": "object", "properties": {"correspondances": {"type": "array", "items": {
        "type": "object", "properties": {
            "id_attendu": {"type": "string"}, "index_document": {"type": ["integer", "null"]},
            "remarque": {"type": "string"}}, "required": ["id_attendu", "index_document"]}}},
        "required": ["correspondances"]}}


def lire_document(nom: str, contenu: bytes) -> dict:
    return structure(CONTEXTE_PWC + " Lis ce document fournisseur et recopie fidèlement chaque ligne. Les montants "
                     "sont en F CFA : n'invente aucune valeur, laisse vide ce qui est illisible.",
                     [bloc_fichier(nom, contenu), {"type": "text", "text": "Extrais le contenu du document."}],
                     _OUTIL_DOC)


def rapprocher(doc: dict, attendues: list[dict]) -> dict[str, dict]:
    """Associe les lignes lues sur le document aux lignes attendues (DA / BC). Renvoie id -> ligne du document."""
    lignes = doc.get("lignes") or []
    if not lignes or not attendues:
        return {}
    r = structure(CONTEXTE_PWC + " Associe chaque ligne attendue à la ligne du document qui désigne le même "
                  "article (même type et mêmes caractéristiques). index_document = null si absente.",
                  json.dumps({"attendues": attendues, "document": [{"index": i, **l} for i, l in enumerate(lignes)]},
                             ensure_ascii=False), _OUTIL_RAPPROCHER, rapide=True)
    out = {}
    for c in r.get("correspondances", []):
        i = c.get("index_document")
        if isinstance(i, int) and 0 <= i < len(lignes):
            out[as_text(c.get("id_attendu"))] = {**lignes[i], "remarque": as_text(c.get("remarque"))}
    return out


def ui_lecture(cle: str, attendues: list[dict], quoi: str = "le devis ou la proforma") -> dict[str, dict] | None:
    """Bloc d'interface : photo / PDF -> lecture -> rapprochement. Le résultat reste en session sous `cle`."""
    if not disponible():
        return st.session_state.get(cle)
    with st.expander(f"📷 Lire {quoi} avec l'IA (photo ou PDF)"):
        f = st.file_uploader("Document", type=["jpg", "jpeg", "png", "webp", "pdf"], key=f"{cle}-f",
                             label_visibility="collapsed")
        if f is not None and st.button("Lire le document", key=f"{cle}-go", type="primary"):
            with st.spinner("Lecture du document par l'IA…"):
                try:
                    doc = lire_document(f.name, f.getvalue())
                    st.session_state[cle] = rapprocher(doc, attendues)
                    st.session_state[f"{cle}-doc"] = doc
                    st.session_state[f"{cle}-v"] = st.session_state.get(f"{cle}-v", 0) + 1
                except IAErreur as e:
                    st.error(str(e))
                except Exception as e:
                    st.error(f"Lecture impossible : {e}")
        doc = st.session_state.get(f"{cle}-doc")
        if doc:
            m = st.session_state.get(cle) or {}
            ent = " · ".join(x for x in (f"{as_text(doc.get('type_document'))} {as_text(doc.get('numero'))}".strip(),
                                         as_text(doc.get("fournisseur"))) if x)
            st.caption(f"Lu : {ent + ' · ' if ent else ''}{len(doc.get('lignes') or [])} ligne(s), "
                       f"{len(m)}/{len(attendues)} rapprochée(s) avec les articles attendus."
                       + (f" Total HT lu : {doc['total_ht']:,.0f} F".replace(",", " ") if doc.get("total_ht") else "")
                       + (f" ⚠ {doc['remarques']}" if doc.get("remarques") else ""))
            if st.button("Effacer la lecture", key=f"{cle}-raz"):
                for k in (cle, f"{cle}-doc"):
                    st.session_state.pop(k, None)
                st.session_state[f"{cle}-v"] = st.session_state.get(f"{cle}-v", 0) + 1
                st.rerun()
    return st.session_state.get(cle)


# =========================================================================== 2 bis. TCP intelligent
_OUTIL_DEVIS = {
    "name": "lire_devis",
    "description": "Offre d'un fournisseur lue sur son devis / sa proforma, rapprochée des articles demandés.",
    "input_schema": {"type": "object", "properties": {
        "fournisseur": {"type": "string", "description": "raison sociale de l'émetteur du devis (pas PWC)"},
        "numero": {"type": "string"}, "date": {"type": "string", "description": "AAAA-MM-JJ"},
        "validite": {"type": "string", "description": "date limite de validité AAAA-MM-JJ, ou durée telle qu'écrite"},
        "delai_texte": {"type": "string", "description": "délai de livraison tel qu'écrit"},
        "delai_jours": {"type": "number", "description": "délai converti en jours (disponible / immédiat = 0)"},
        "conditions": {"type": "string", "description": "conditions de paiement telles qu'écrites"},
        "credit_jours": {"type": "number", "description": "jours de crédit accordés (comptant / à la commande = 0)"},
        "remise_globale_pct": {"type": "number", "description": "remise sur le total, en % (calculée si en F)"},
        "transport": {"type": "number", "description": "frais de transport / livraison facturés en F HT"},
        "lignes": {"type": "array", "items": {"type": "object", "properties": {
            "id_attendu": {"type": ["string", "null"], "description": "id de l'article demandé correspondant, null si "
                                                                     "la ligne n'a rien à voir avec la demande"},
            "libelle": {"type": "string", "description": "libellé exact du devis"},
            "marque": {"type": "string", "description": "marque / fabricant / origine si indiqué"},
            "quantite": {"type": "number"}, "unite": {"type": "string"},
            "prix_unitaire_ht": {"type": "number", "description": "prix unitaire HT avant remise de ligne"},
            "remise_pct": {"type": "number"},
            "conformite": {"type": "string", "enum": ["Conforme", "Équivalent", "Non conforme", "À vérifier"],
                           "description": "Conforme = même article et mêmes caractéristiques ; Équivalent = autre "
                                          "marque / variante acceptable ; Non conforme = caractéristique différente "
                                          "(calibre, dimension, norme…) ; À vérifier = doute"},
            "qualite": {"type": "string", "enum": ["Haute", "Standard", "Entrée de gamme", "Inconnue"],
                        "description": "gamme de qualité d'après la marque / l'origine connue, Inconnue si rien"},
            "remarque": {"type": "string", "description": "écart de quantité / d'unité, caractéristique différente…"}},
            "required": ["id_attendu", "libelle", "conformite"]}},
        "remarques": {"type": "string", "description": "illisible, douteux, devis expiré, TVA…"}},
        "required": ["fournisseur", "lignes"]}}


def lire_devis(nom: str, contenu: bytes, attendues: list[dict]) -> dict:
    """Une seule lecture par devis : en-tête de l'offre + lignes rapprochées des articles de la DA + conformité."""
    return structure(CONTEXTE_PWC + " Tu lis le devis d'un fournisseur pour un tableau comparatif. Recopie fidèlement "
                     "les prix (F CFA, n'invente rien, laisse vide ce qui est illisible). Associe chaque ligne du devis "
                     "à l'article demandé qui désigne le même besoin, et juge la conformité avec la demande "
                     "(caractéristiques, calibre, dimension, référence). Une ligne non demandée : id_attendu null.",
                     [bloc_fichier(nom, contenu),
                      {"type": "text", "text": "Articles demandés : " + json.dumps(attendues, ensure_ascii=False)}],
                     _OUTIL_DEVIS)


_OUTIL_MODIF = {
    "name": "modifier_offres",
    "description": "Modifications à appliquer au tableau comparatif d'après la phrase de l'acheteur.",
    "input_schema": {"type": "object", "properties": {
        "operations": {"type": "array", "items": {"type": "object", "properties": {
            "action": {"type": "string", "enum": [
                "ajouter_fournisseur", "retirer_fournisseur", "prix", "retirer_prix", "remise_globale",
                "delai", "conditions", "transport", "observation", "conformite", "qualite", "marque", "choisir",
                "situation"]},
            "fournisseur": {"type": "string", "description": "nom exact d'un fournisseur du tableau (ou nouveau)"},
            "article_id": {"type": "string", "description": "id de l'article concerné ; vide = tous ses articles"},
            "nombre": {"type": "number", "description": "prix unitaire HT, % de remise, jours de délai / crédit, F de "
                                                       "transport"},
            "texte": {"type": "string", "description": "valeur texte : délai ou conditions tels que dits, "
                                                      "Conforme / Équivalent / Non conforme / À vérifier, "
                                                      "Haute / Standard / Entrée de gamme, marque, fait de terrain"}},
            "required": ["action"]}},
        "reponse": {"type": "string", "description": "une phrase qui dit ce qui a été changé (ou ce qui manque)"}},
        "required": ["operations", "reponse"]}}


def modifier_offres(phrase: str, etat: dict) -> dict:
    return structure(CONTEXTE_PWC + " Tu tiens le tableau comparatif d'offres (TCP) de l'acheteur. Traduis sa phrase en "
                     "opérations. « 5 % de remise en plus » = remise_globale (nombre = remise totale obtenue). Un prix "
                     "donné pour un article = prix. « Ne fait pas X » = retirer_prix. « Prends Y pour X » = choisir. "
                     "Un fait de terrain (urgence, arrêt de chantier, fournisseur en retard, trésorerie…) = situation. "
                     "N'invente aucun chiffre.",
                     json.dumps({"tableau": etat, "phrase": phrase}, ensure_ascii=False), _OUTIL_MODIF, rapide=True)


_OUTIL_RECO = {
    "name": "recommander",
    "description": "Fournisseur recommandé pour chaque article du tableau comparatif.",
    "input_schema": {"type": "object", "properties": {
        "articles": {"type": "array", "items": {"type": "object", "properties": {
            "id": {"type": "string"}, "fournisseur": {"type": "string", "description": "nom exact, vide si aucun"},
            "raison": {"type": "string", "description": "une phrase courte et chiffrée (prix, délai, conformité…)"}},
            "required": ["id", "fournisseur", "raison"]}},
        "synthese": {"type": "string", "description": "3 phrases max : répartition conseillée, coût vs moins-disant, "
                                                      "points d'attention"},
        "alertes": {"type": "array", "items": {"type": "string"}}},
        "required": ["articles", "synthese"]}}


def recommander_tcp(donnees: dict) -> dict:
    return structure(CONTEXTE_PWC + " Tu es acheteur senior. Recommande pour chaque article le fournisseur à retenir. "
                     "Pars du score calculé (critères pondérés selon le profil choisi) mais tiens compte de la situation "
                     "terrain décrite, de l'urgence de la DA, de la conformité (n'écarte une offre non conforme que si "
                     "une offre conforme existe), de la qualité, du délai, de la fiabilité du fournisseur et de l'intérêt "
                     "de regrouper les commandes. Ne choisis qu'un fournisseur qui a chiffré l'article. Sois factuel.",
                     json.dumps(donnees, ensure_ascii=False, default=str), _OUTIL_RECO)


def motif_tcp(donnees: dict) -> str:
    return texte(CONTEXTE_PWC + " Rédige le motif des choix d'un tableau comparatif d'offres, pour l'audit : 2 à 4 "
                 "phrases professionnelles, factuelles et chiffrées, qui expliquent pourquoi certains articles ne sont "
                 "pas attribués au moins-disant (délai, conformité, qualité, urgence chantier, fiabilité…). Réponds avec "
                 "le motif seul.", json.dumps(donnees, ensure_ascii=False, default=str), rapide=True, max_tokens=600)


# =========================================================================== 2 ter. fiches de stock (magasin)
_OUTIL_FICHE = {
    "name": "lire_fiche_stock",
    "description": "Contenu d'une fiche de magasin (tenue de stock, bon / fiche de flux, inventaire) ligne par ligne.",
    "input_schema": {"type": "object", "properties": {
        "type_fiche": {"type": "string", "enum": ["tenue_de_stock", "flux", "inventaire", "autre"],
                       "description": "tenue_de_stock = UN article, plusieurs dates, colonne stock / solde ; flux = bon "
                                      "ou fiche de sortie / d'entrée avec plusieurs articles ; inventaire = comptage"},
        "magasin": {"type": "string"}, "chantier": {"type": "string"},
        "numero_fiche": {"type": "string", "description": "numéro de page / de fiche écrit en haut"},
        "article": {"type": "object", "description": "en-tête d'une fiche de tenue de stock (sinon vide)",
                    "properties": {"designation": {"type": "string", "description": "nature propre en MAJUSCULES, "
                                                                                    "ex. GASOIL, PNEU, FILTRE A HUILE, "
                                                                                    "CIMENT"},
                                   "reference": {"type": "string"},
                                   "precision": {"type": "string", "description": "fournisseur / marque écrit entre "
                                                                                 "parenthèses, etc."},
                                   "unite": {"type": "string", "description": "unité (L pour le carburant…)"}}},
        "report": {"type": ["number", "null"], "description": "stock « à reporter » / report de la page précédente "
                                                              "écrit avant la première ligne"},
        "lignes": {"type": "array", "items": {"type": "object", "properties": {
            "date": {"type": "string", "description": "AAAA-MM-JJ ; une ligne sans date reprend la date de la ligne "
                                                      "au-dessus"},
            "numero_bon": {"type": "string", "description": "n° de bon (colonne N° BC / N° bon) ; reprend celui du "
                                                            "dessus s'il n'est écrit qu'une fois"},
            "sens": {"type": "string", "enum": ["sortie", "entree", "inventaire"]},
            "designation": {"type": "string", "description": "NATURE de l'article de la ligne (fiche de flux / "
                                                             "inventaire), propre, en MAJUSCULES, au singulier : ex. "
                                                             "FILTRE A HUILE, PNEU, CIMENT, FER A BETON, ROULEMENT, "
                                                             "GASOIL ; vide sur une fiche de tenue de stock"},
            "reference": {"type": "string", "description": "référence fabricant, dimension, calibre, norme telle "
                                                           "qu'écrite : ex. 1R-0762, 315/80 R22.5, CPA 42.5R, HA 12, "
                                                           "6205-2RS"},
            "quantite": {"type": "number", "description": "quantité sortie / entrée / comptée, positive"},
            "unite": {"type": "string"},
            "engin": {"type": "string", "description": "engin ou bénéficiaire tel qu'écrit (ex. Pelle Volvo, "
                                                       "Benne, Chargeuse)"},
            "code_parc": {"type": "string", "description": "code parc s'il est écrit (ex. PEL007, BUL003, BE10004, "
                                                           "CHG001, CPT013)"},
            "immatriculation": {"type": "string", "description": "immatriculation / modèle entre parenthèses "
                                                                 "(ex. AA-266-CK, 966 JV01, DX340)"},
            "provenance": {"type": "string", "description": "fournisseur / magasin d'origine d'une entrée"},
            "solde_ecrit": {"type": ["number", "null"], "description": "valeur de la colonne STOCK / solde de la "
                                                                       "ligne, telle qu'écrite"},
            "observation": {"type": "string"},
            "doute": {"type": "boolean", "description": "true si un chiffre ou un mot est difficile à lire"}},
            "required": ["sens", "quantite"]}},
        "remarques": {"type": "string"}},
        "required": ["type_fiche", "lignes"]}}


def lire_fiche_stock(nom: str, contenu: bytes, magasin: str = "") -> dict:
    """Lit une fiche manuscrite ou un fichier de magasin et en sort les mouvements ligne par ligne."""
    return structure(CONTEXTE_PWC + " Tu lis les fiches papier tenues par les magasiniers de chantier (souvent "
                     "manuscrites, photographiées) : tout ce qui est stocké — carburants et lubrifiants, pièces "
                     "détachées et consommables mécaniques, pneus, matériaux de BTP (ciment, fer, agglos, granulats…), "
                     "outillage, quincaillerie, électricité, EPI… Lis CHAQUE ligne dans l'ordre, sans en sauter ni en "
                     "inventer. Sépare la nature de l'article (designation) de sa référence / dimension (reference). "
                     + EXEMPLES_DECOUPAGE + " "
                     "Recopie les quantités et les soldes exactement comme écrits (ne les corrige pas : l'application "
                     "contrôle les calculs). Dates au format AAAA-MM-JJ (« 23/11/26 » = 2026-11-23). Sur une fiche de "
                     "tenue de stock, l'article est dans l'en-tête et chaque ligne est un mouvement de cet article ; "
                     "le texte de la ligne est alors l'engin / le bénéficiaire. Marque doute = true quand c'est "
                     "difficile à lire.",
                     [bloc_fichier(nom, contenu, max_px=2200),
                      {"type": "text", "text": f"Magasin attendu : {magasin or 'inconnu'}. Lis la fiche en entier, "
                                               "jusqu'à la dernière ligne (le document peut être une page ou une "
                                               "partie d'une fiche plus longue : lis tout ce qu'il contient)."}],
                     _OUTIL_FICHE, max_tokens=16000)


# --- documents longs : un appel par page (PDF) ou par tranche de lignes (Excel / CSV), en parallèle
LIGNES_PAR_TRANCHE = 120  # assez court pour que la réponse de l'IA ne soit jamais coupée


def decouper(nom: str, contenu: bytes) -> list[tuple[str, str, bytes]]:
    """Découpe un fichier en morceaux lisibles en une fois : [(libellé, nom, octets)].
    PDF : une page = un morceau (chaque page d'une fiche a son propre « à reporter »).
    Excel / CSV : tranches de 120 lignes, l'en-tête (10 premières lignes) étant répété dans chaque tranche.
    Image : le fichier tel quel."""
    bas = nom.lower()
    if bas.endswith(".pdf"):
        try:
            from pypdf import PdfReader, PdfWriter
            r = PdfReader(io.BytesIO(contenu))
            n = len(r.pages)
            if n <= 1:
                return [("", nom, contenu)]
            out = []
            for k, page in enumerate(r.pages, 1):
                w = PdfWriter()
                w.add_page(page)
                b = io.BytesIO()
                w.write(b)
                out.append((f"page {k}/{n}", f"{nom[:-4]}_p{k}.pdf", b.getvalue()))
            return out
        except Exception:  # noqa: BLE001  PDF illisible par pypdf : on l'envoie entier
            return [("", nom, contenu)]
    if bas.endswith((".xlsx", ".xls", ".csv")):
        import pandas as pd
        try:
            if bas.endswith(".csv"):
                feuilles = {"CSV": pd.read_csv(io.BytesIO(contenu), sep=None, engine="python", header=None)}
            else:
                feuilles = pd.read_excel(io.BytesIO(contenu), sheet_name=None, header=None)
        except Exception:  # noqa: BLE001
            return [("", nom, contenu)]
        out = []
        for fn, f in feuilles.items():
            f = f.dropna(how="all").dropna(axis=1, how="all")
            if not len(f):
                continue
            tete, corps = f.iloc[:10], f.iloc[10:]
            if len(corps) <= LIGNES_PAR_TRANCHE:
                morceaux = [f]
            else:
                morceaux = [f.iloc[:10 + LIGNES_PAR_TRANCHE]] + [
                    pd.concat([tete, corps.iloc[i:i + LIGNES_PAR_TRANCHE]])
                    for i in range(LIGNES_PAR_TRANCHE, len(corps), LIGNES_PAR_TRANCHE)]
            for k, m in enumerate(morceaux, 1):
                lib = (f"{fn} · " if len(feuilles) > 1 else "") + (f"partie {k}/{len(morceaux)}" if len(morceaux) > 1 else "")
                out.append((lib.strip(" ·"), f"{nom.rsplit('.', 1)[0]}_{fn}_{k}.csv",
                            m.to_csv(sep=";", index=False, header=False).encode("utf-8")))
        return out or [("", nom, contenu)]
    return [("", nom, contenu)]


def lire_par_morceaux(nom: str, contenu: bytes, lire, *args, en_parallele: int = 4) -> list[dict]:
    """Lit chaque morceau du fichier avec `lire(nom, octets, *args)` (4 lectures en parallèle) et renvoie, dans
    l'ordre : [{"libelle", "nom", "octets", "data"}]. Une page sans « à reporter » reprend le dernier solde de la
    page précédente. Un morceau en erreur est renvoyé avec "erreur" au lieu de "data"."""
    from concurrent.futures import ThreadPoolExecutor
    morceaux = decouper(nom, contenu)
    try:
        from streamlit.runtime.scriptrunner import add_script_run_ctx, get_script_run_ctx
        sctx = get_script_run_ctx()
    except Exception:  # noqa: BLE001
        add_script_run_ctx, sctx = None, None

    def un(m):
        if add_script_run_ctx and sctx:
            import threading
            add_script_run_ctx(threading.current_thread(), sctx)
        lib, n, b = m
        try:
            return {"libelle": lib, "nom": n, "octets": b, "data": lire(n, b, *args)}
        except Exception as e:  # noqa: BLE001
            return {"libelle": lib, "nom": n, "octets": b, "erreur": str(e)}
    if len(morceaux) == 1:
        res = [un(morceaux[0])]
    else:
        with ThreadPoolExecutor(max_workers=min(en_parallele, len(morceaux))) as ex:
            res = list(ex.map(un, morceaux))
    # continuité des soldes d'une page à l'autre
    prec = None
    for r in res:
        d = r.get("data") or {}
        if d.get("report") in (None, "") and prec is not None and r is not res[0]:
            d["report"] = prec
        soldes = [l.get("solde_ecrit") for l in d.get("lignes") or [] if l.get("solde_ecrit") not in (None, "")]
        prec = soldes[-1] if soldes else (d.get("report") if d.get("report") not in (None, "") else prec)
    return res


_OUTIL_TRANSFERT = {
    "name": "lire_fiche_transfert",
    "description": "Contenu d'une fiche / bon de transfert de matériel d'un magasin (chantier) à un autre.",
    "input_schema": {"type": "object", "properties": {
        "numero_fiche": {"type": "string", "description": "n° de la fiche / du bon de transfert"},
        "date": {"type": "string", "description": "date d'envoi AAAA-MM-JJ (« 23/11/26 » = 2026-11-23)"},
        "magasin_depart": {"type": "string", "description": "magasin / chantier qui envoie, tel qu'écrit"},
        "magasin_arrivee": {"type": "string", "description": "magasin / chantier qui reçoit, tel qu'écrit"},
        "vehicule": {"type": "string", "description": "véhicule / immatriculation du transport"},
        "chauffeur": {"type": "string"},
        "recu": {"type": "boolean", "description": "true si la fiche porte la réception par le magasin d'arrivée "
                                                  "(signature, cachet, « reçu le », quantités reçues remplies)"},
        "date_reception": {"type": "string", "description": "AAAA-MM-JJ si écrite"},
        "lignes": {"type": "array", "items": {"type": "object", "properties": {
            "designation": {"type": "string", "description": "NATURE de l'article, propre, en MAJUSCULES, au "
                                                             "singulier : ex. FILTRE A HUILE, PNEU, CIMENT, GASOIL"},
            "reference": {"type": "string", "description": "référence fabricant, dimension, calibre telle qu'écrite"},
            "unite": {"type": "string"},
            "quantite": {"type": "number", "description": "quantité envoyée, positive"},
            "quantite_recue": {"type": ["number", "null"], "description": "quantité reçue si une colonne la donne"},
            "observation": {"type": "string"},
            "doute": {"type": "boolean", "description": "true si un chiffre ou un mot est difficile à lire"}},
            "required": ["designation", "quantite"]}},
        "remarques": {"type": "string", "description": "ce que tu n'as pas pu lire"}},
        "required": ["lignes"]}}


def lire_fiche_transfert(nom: str, contenu: bytes, magasins: list[str]) -> dict:
    """Lit une fiche de transfert entre magasins (photo, PDF, Excel)."""
    return structure(CONTEXTE_PWC + " Tu lis les fiches / bons de transfert de matériel entre deux magasins de "
                     "chantier (souvent manuscrits, photographiés). Lis CHAQUE ligne d'article dans l'ordre, sans en "
                     "sauter ni en inventer. Sépare la nature de l'article (designation) de sa référence / dimension "
                     "(reference). " + EXEMPLES_DECOUPAGE + " Recopie les quantités exactement comme écrites. "
                     "Dates au format AAAA-MM-JJ.",
                     [bloc_fichier(nom, contenu, max_px=2200),
                      {"type": "text", "text": "Magasins de l'entreprise (code : nom) : " + "; ".join(magasins)
                       + ". Lis la fiche de transfert."}],
                     _OUTIL_TRANSFERT, max_tokens=6000)


# =========================================================================== 2 bis. logistique (pointage, compte rendu)
_LIGNE_POINTAGE = {"type": "object", "properties": {
    "code_parc": {"type": "string", "description": "code parc de la liste fournie (ex. PELL01, BE1003) ; vide si "
                                                   "l'engin n'est pas reconnu"},
    "texte_engin": {"type": "string", "description": "engin tel qu'écrit / dit (immatriculation, surnom…)"},
    "conducteur": {"type": "string"},
    "statut": {"type": "string", "enum": ["En activité", "À disposition", "En panne", "Au garage", "Non affecté", ""]},
    "activite": {"type": "string", "description": "travaux réalisés, phrase courte"},
    "compteur_debut": {"type": ["number", "null"]}, "compteur_fin": {"type": ["number", "null"]},
    "heures": {"type": ["number", "null"], "description": "heures de marche si écrites (sinon null)"},
    "voyages": {"type": ["number", "null"]}, "charge": {"type": "string", "description": "charge transportée"},
    "carburant_l": {"type": ["number", "null"], "description": "litres de carburant servis ce jour, si notés"},
    "chantier": {"type": "string", "description": "chantier si différent de celui de la fiche"},
    "difficultes": {"type": "string"}, "observations": {"type": "string"},
    "doute": {"type": "boolean"}}}
_OUTIL_POINTAGE = {
    "name": "pointage",
    "description": "Activités du jour par engin / camion (une ligne par équipement).",
    "input_schema": {"type": "object", "properties": {
        "date": {"type": "string", "description": "AAAA-MM-JJ si écrite / dite, sinon vide"},
        "chantier": {"type": "string"}, "lignes": {"type": "array", "items": _LIGNE_POINTAGE},
        "remarques": {"type": "string", "description": "ce que tu n'as pas pu lire ou rattacher"}},
        "required": ["lignes"]}}
_SYS_POINTAGE = (CONTEXTE_PWC + " Tu aides le gestionnaire logistique à saisir l'activité journalière des engins et "
                 "camions : statut du jour, compteurs (kilométrage pour les camions et véhicules, compteur horaire "
                 "pour les engins), activité, conducteur, difficultés. Rattache chaque équipement à un code de la "
                 "liste du parc (code, immatriculation, type, marque) ; si tu ne trouves pas, laisse code_parc vide et "
                 "recopie le texte. Ne devine pas les chiffres : recopie-les tels qu'écrits ou dits ; null s'ils "
                 "manquent. Un engin « en panne », « au garage », « à l'arrêt faute de travail » (= À disposition) "
                 "doit avoir ce statut. Marque doute = true quand c'est difficile à lire.")


def _parc_txt(parc: list[dict]) -> str:
    return "\n".join(f"{p.get('Code_Parc')} | {p.get('Catégorie')} | {p.get('Immatriculation', '')} | "
                     f"{p.get('Marque / Modèle', '')} | {p.get('Unité compteur', '')}" for p in parc)[:60000]


def lire_pointage(nom: str, contenu: bytes, parc: list[dict], chantier: str = "") -> dict:
    """Fiche de pointage / rapport de dispatching (photo, PDF, Excel) -> lignes d'activité."""
    return structure(_SYS_POINTAGE, [bloc_fichier(nom, contenu, max_px=2200), {"type": "text", "text": (
        f"Chantier attendu : {chantier or 'inconnu'}.\nParc (code | catégorie | immatriculation | modèle | "
        f"compteur) :\n{_parc_txt(parc)}\n\nLis la fiche ligne par ligne.")}], _OUTIL_POINTAGE, max_tokens=8000)


def saisie_journal(phrase: str, parc: list[dict], lignes: list[dict], chantier: str = "") -> dict:
    """Texte ou dictée du gestionnaire -> lignes d'activité à ajouter / compléter."""
    deja = [{k: l.get(k) for k in ("Code_Parc", "Statut jour", "Compteur début", "Compteur fin", "Activité")}
            for l in lignes][:200]
    return structure(_SYS_POINTAGE + " Le texte vient d'une dictée : il peut contenir des fautes de transcription "
                     "(« pèle » = pelle, « bène » = benne). Ne renvoie que les équipements cités.",
                     f"Chantier : {chantier or 'inconnu'}.\nParc :\n{_parc_txt(parc)}\n\nDéjà saisi aujourd'hui :\n"
                     f"{json.dumps(deja, ensure_ascii=False, default=str)}\n\nTexte du gestionnaire :\n{phrase}",
                     _OUTIL_POINTAGE, rapide=True, max_tokens=6000)


def rapport_journalier(donnees: dict, notes: str = "") -> str:
    """Compte rendu journalier rédigé à partir des données saisies (et des notes / de la dictée du gestionnaire)."""
    return texte(CONTEXTE_PWC + " Tu rédiges le compte rendu journalier du gestionnaire logistique, en français "
                 "professionnel, sobre et factuel, pour la Direction. Utilise UNIQUEMENT les chiffres fournis (ne "
                 "calcule pas d'autres totaux, n'invente rien). Structure en sections avec des titres courts : "
                 "1. Synthèse de la journée (3 à 5 phrases) ; 2. Activités par chantier ; 3. Équipements mobilisés "
                 "et disponibilité (pannes, garage, mises à disposition) ; 4. Consommation de carburant et anomalies "
                 "(écarts, compteurs incohérents) ; 5. Difficultés rencontrées ; 6. Indicateurs clés ; 7. Points "
                 "d'attention pour demain. Intègre et reformule les notes du gestionnaire. Pas de tableau, pas de "
                 "markdown gras : titres de section sur une ligne commençant par leur numéro.",
                 f"Données du jour (JSON) :\n{json.dumps(donnees, ensure_ascii=False, default=str)[:90000]}\n\n"
                 f"Notes / dictée du gestionnaire :\n{notes or '(aucune)'}", max_tokens=4000)


# =========================================================================== 3. catalogage
_OUTIL_CATALOGUE = {
    "name": "decider",
    "description": "Décision de catalogage pour chaque article saisi hors catalogue.",
    "input_schema": {"type": "object", "properties": {"decisions": {"type": "array", "items": {
        "type": "object", "properties": {
            "index": {"type": "integer"},
            "decision": {"type": "string", "enum": ["Rattacher", "Intégrer"]},
            "code": {"type": "string", "description": "si Rattacher : code du candidat identique"},
            "designation": {"type": "string"}, "reference": {"type": "string"},
            "famille": {"type": "string", "description": "si Intégrer : famille parmi la liste"},
            "colisage": {"type": "string", "description": "unité de commande usuelle"},
            "confiance": {"type": "string", "enum": ["haute", "moyenne", "faible"], "description": (
                "haute UNIQUEMENT si certain : Rattacher = exactement le même article (même type, même calibre / "
                "dimension / référence) ; Intégrer = article clairement nouveau et famille évidente")},
            "justification": {"type": "string"}},
        "required": ["index", "decision", "confiance"]}}}, "required": ["decisions"]}}


def proposer_catalogage(items: list[dict], art: pd.DataFrame, familles: list[str], version=0,
                        lot: int = 12, progression=None) -> list[dict]:
    """items : [{désignation, référence}] -> décisions (Rattacher à un code existant ou Intégrer).
    Traité par lots (une réponse trop longue serait coupée et ne renverrait rien) ; « index » = position dans items."""
    systeme = (CONTEXTE_PWC + " Tu standardises le catalogue articles : DÉSIGNATION = type d'article sans "
               "dimension (ex. PNEU, FILTRE A GASOIL, BETON PRET A L'EMPLOI) ; RÉFÉRENCE = variante (dimension, "
               "norme, référence constructeur). Rattacher seulement si un candidat est exactement le même article "
               "(et donner son code) ; sinon Intégrer avec désignation et référence standardisées en MAJUSCULES et "
               "une famille de la liste. Donne une décision pour CHAQUE article, justification en 10 mots maximum.")
    sortie = []
    for debut in range(0, len(items), lot):
        part = items[debut:debut + lot]
        demande = [{"index": i, "designation_saisie": it["designation"], "reference_saisie": it["reference"],
                    "candidats": candidats(art, f"{it['designation']} {it['reference']}", 6, version)}
                   for i, it in enumerate(part)]
        r = structure(systeme, json.dumps({"articles": demande, "familles": familles}, ensure_ascii=False),
                      _OUTIL_CATALOGUE)
        for d in (r.get("decisions") or []) if isinstance(r, dict) else []:
            try:
                i = int(d.get("index"))
            except (TypeError, ValueError):
                continue
            if 0 <= i < len(part):
                sortie.append({**d, "index": debut + i})
        if progression:
            progression(min(debut + lot, len(items)), len(items))
    return sortie


# =========================================================================== 4. rédaction
def reformuler_motif(brouillon: str, contexte: str) -> str:
    return texte(CONTEXTE_PWC + " Reformule ce motif de rejet en une ou deux phrases professionnelles, claires et "
                 "courtoises, qui disent précisément quoi corriger. Réponds avec le motif seul.",
                 f"Contexte : {contexte}\nBrouillon : {brouillon}", rapide=True, max_tokens=400)


def relance_fournisseur(bc: dict, reste: list[dict], expediteur: str) -> str:
    return texte(CONTEXTE_PWC + " Rédige un email de relance de livraison, ferme et courtois, prêt à envoyer : "
                 "objet sur la première ligne (« Objet : … »), puis le corps. Pas de crochets à compléter.",
                 json.dumps({"bc": bc, "articles_restant_a_livrer": reste, "signataire": expediteur},
                            ensure_ascii=False, default=str), max_tokens=1200)


def commentaire_periode(indicateurs: dict) -> str:
    return texte(CONTEXTE_PWC + " Rédige le commentaire de la direction achats sur la période : 5 à 8 puces "
                 "(faits marquants, tendances, risques, actions recommandées), en t'appuyant uniquement sur les "
                 "chiffres fournis.", json.dumps(indicateurs, ensure_ascii=False, default=str), max_tokens=1500)


def bouton_reformuler(cle_texte: str, contexte: str, cle: str):
    """Bouton « ✨ Reformuler » sous un champ texte : remplace le brouillon par une formulation propre."""
    if not disponible():
        return

    def _cb():
        b = as_text(st.session_state.get(cle_texte))
        if not b:
            st.session_state[f"{cle}-err"] = "Écrivez d'abord quelques mots."
            return
        try:
            st.session_state[cle_texte] = reformuler_motif(b, contexte)
        except IAErreur as e:
            st.session_state[f"{cle}-err"] = str(e)

    st.button("✨ Reformuler avec l'IA", key=cle, on_click=_cb, help="Améliore la rédaction du motif")
    if st.session_state.get(f"{cle}-err"):
        st.caption(st.session_state.pop(f"{cle}-err"))


# =========================================================================== 5. recherche web (sourcing)
LIEU_PWC = {"type": "approximate", "city": "Abidjan", "country": "CI", "timezone": "Africa/Abidjan"}


def recherche_web(system: str, consigne: str, outil: dict, max_recherches: int = 5,
                  max_tokens: int = 12000) -> tuple[dict, list[str], int]:
    """Recherche web côté Anthropic puis réponse structurée via `outil`.
    Renvoie (résultat, URLs réellement consultées, nombre de recherches)."""
    derniere = None
    for version in ("web_search_20250305", "web_search_20260318", "web_search_20260209"):
        # pas de « user_location » : le code pays CI n'est pas accepté par l'API ; la priorité Côte d'Ivoire /
        # Afrique de l'Ouest est donnée dans la consigne de recherche
        outil_web = {"type": version, "name": "web_search", "max_uses": int(max_recherches)}
        if version != "web_search_20250305":
            outil_web["allowed_callers"] = ["direct"]  # recherche appelée directement (pas via exécution de code)
        try:
            return _recherche(system, consigne, outil, [outil_web, outil], max_tokens)
        except IAErreur as e:  # version d'outil refusée par le modèle : on essaie la suivante
            derniere = e
            if "(400)" not in str(e):
                raise
    raise derniere


def _recherche(system, consigne, outil, tools, max_tokens):
    msgs = [{"role": "user", "content": consigne}]
    urls, nb = [], 0
    for _ in range(4):  # « pause_turn » : l'API rend la main pendant une longue recherche, on relance
        resp = _creer(system=system + f"\n\nCherche sur le web, puis réponds en appelant l'outil « {outil['name']} ».",
                      messages=msgs, tools=tools, max_tokens=max_tokens)
        for b in resp.content:
            t = getattr(b, "type", "")
            if t == "server_tool_use":
                nb += 1
            elif t == "web_search_tool_result":
                c = getattr(b, "content", None)
                if isinstance(c, list):
                    urls += [getattr(r, "url", "") for r in c if getattr(r, "url", "")]
            elif t == "tool_use" and b.name == outil["name"]:
                return b.input, urls, nb
        if getattr(resp, "stop_reason", "") != "pause_turn":
            break
        msgs = msgs + [{"role": "assistant", "content": resp.content}]
    try:
        return _json_du_texte(_texte(resp)), urls, nb
    except IAErreur:
        raise IAErreur("La recherche web n'a pas abouti : réessayez ou précisez l'article.")


_OUTIL_COTATION = {
    "name": "rediger_cotations",
    "description": "Un email de demande de prix par fournisseur.",
    "input_schema": {"type": "object", "properties": {"emails": {"type": "array", "items": {
        "type": "object", "properties": {"fournisseur": {"type": "string"},
                                         "langue": {"type": "string", "enum": ["fr", "en"]},
                                         "objet": {"type": "string"}, "corps": {"type": "string"}},
        "required": ["fournisseur", "objet", "corps"]}}}, "required": ["emails"]}}


def demandes_cotation(fournisseurs: list[dict], articles: list[dict], infos: dict) -> list[dict]:
    """fournisseurs : [{nom, pays}] ; articles : [{designation, reference, quantite, unite}]."""
    r = structure(CONTEXTE_PWC + " Rédige pour chaque fournisseur une demande de cotation (demande de prix) "
                  "professionnelle, prête à envoyer : liste des articles avec quantités, demande de prix unitaire HT, "
                  "délai de livraison, conditions de paiement, validité de l'offre, et pour un fournisseur hors Côte "
                  "d'Ivoire : incoterm (CIF/CFR Abidjan ou FOB), devise et délai de transport. En français, en "
                  "anglais si le fournisseur est dans un pays non francophone. Pas de crochets à compléter.",
                  json.dumps({"fournisseurs": fournisseurs, "articles": articles, "acheteur": infos},
                             ensure_ascii=False, default=str), _OUTIL_COTATION, max_tokens=8000)
    return r.get("emails", [])


def discuter(system: str, messages: list[dict], rapide: bool = True, max_tokens: int = 1500) -> str:
    """Conversation simple (sans outil) : messages = [{"role": "user"|"assistant", "content": texte}]."""
    msgs = [m for m in messages if as_text(m.get("content"))]
    while msgs and msgs[0]["role"] != "user":
        msgs.pop(0)
    return _texte(_creer(system=system, messages=msgs, max_tokens=max_tokens, rapide=rapide))


_OUTIL_BC = {
    "name": "remplir_bc",
    "description": "Valeurs du bon de commande d'après la demande de l'acheteur.",
    "input_schema": {"type": "object", "properties": {
        "fournisseur": {"type": "string", "description": "nom du fournisseur (de préférence tel que dans la liste)"},
        "condition_reglement": {"type": "string"}, "magasin": {"type": "string"}, "observations": {"type": "string"},
        "remise_globale_pct": {"type": "number", "description": "remise globale en % sur le total HT, si demandée "
                                                                "(une remise globale en montant : convertis-la en % du "
                                                                "total HT des lignes)"},
        "lignes": {"type": "array", "items": {"type": "object", "properties": {
            "id": {"type": "string", "description": "id de la ligne de la DA concernée"},
            "inclure": {"type": "boolean", "description": "false si l'acheteur dit de ne pas commander la ligne"},
            "quantite": {"type": "number"}, "prix_unitaire_ht": {"type": "number"},
            "remise_pct": {"type": "number"}, "tva_pct": {"type": "number"}}, "required": ["id"]}}},
        "required": ["lignes"]}}


def remplir_bc(consigne: str, lignes: list[dict], fournisseurs: list[str], conditions: list[str],
               actuel: dict) -> dict:
    """Consigne de l'acheteur (écrite ou dictée) -> valeurs du BC (en-tête + lignes par id)."""
    return structure(CONTEXTE_PWC + " Tu prépares un bon de commande pour un acheteur. Applique sa consigne aux "
                     "lignes de la DA (id fournis) : prix unitaires HT en F CFA (« 185 mille » = 185000), remises, "
                     "TVA (0 si exonéré), quantités, lignes à exclure ; fournisseur et conditions de règlement : "
                     "reprends l'orthographe de la liste si possible. Ne renvoie que ce que la consigne indique.",
                     json.dumps({"consigne": consigne, "lignes_da": lignes, "fournisseurs_connus": fournisseurs[:400],
                                 "conditions_connues": conditions, "valeurs_actuelles": actuel},
                                ensure_ascii=False, default=str), _OUTIL_BC)


_OUTIL_FOURN = {
    "name": "fusions_fournisseurs",
    "description": "Groupes de noms qui désignent la MÊME société.",
    "input_schema": {"type": "object", "properties": {"groupes": {"type": "array", "items": {
        "type": "object", "properties": {
            "index": {"type": "integer"},
            "meme_societe": {"type": "boolean"},
            "noms": {"type": "array", "items": {"type": "string"}, "description": "noms du groupe qui sont la même "
                                                                                  "société (sous-ensemble)"},
            "nom_retenu": {"type": "string", "description": "nom officiel propre, en MAJUSCULES, forme juridique à la fin"},
            "justification": {"type": "string"}}, "required": ["index", "meme_societe"]}}},
        "required": ["groupes"]}}


def verifier_doublons_fournisseurs(groupes: list[list[dict]]) -> list[dict]:
    """groupes : [[{nom, achats, telephone, email}…]…] candidats proches -> verdict de l'IA par groupe."""
    r = structure(CONTEXTE_PWC + " Pour chaque groupe de fournisseurs aux noms proches, dis s'il s'agit de la même "
                  "société (fautes de frappe, forme juridique, abréviation, sigle). Deux sociétés différentes au nom "
                  "voisin ne doivent PAS être regroupées. Propose le nom officiel à retenir.",
                  json.dumps([{"index": i, "fournisseurs": g} for i, g in enumerate(groupes)], ensure_ascii=False,
                             default=str), _OUTIL_FOURN)
    return r.get("groupes", [])
