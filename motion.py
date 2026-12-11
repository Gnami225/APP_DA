"""Motion design de l'app : transitions d'écran, micro-interactions, chiffres animés, confirmations.

Principe : Streamlit redessine la page à chaque clic. Une animation d'entrée n'est donc jouée qu'à l'ARRIVÉE sur
un écran (connexion, accueil, changement de module), jamais à un simple rafraîchissement. Tout est en CSS
(animé par le navigateur, aucun coût serveur), sauf le défilement des chiffres (quelques lignes de JavaScript).
Seules la position et la transparence sont animées (fluide même sur un téléphone d'entrée de gamme), et tout est
coupé si le téléphone demande de « réduire les animations » ou si l'administrateur les désactive.
"""
from __future__ import annotations

import streamlit as st

PARAM = "Interface : animations"
ORANGE = "#F29200"
EASE = "cubic-bezier(.22,.61,.36,1)"  # décélération douce, sans rebond
N_CARTES = 20

# ------------------------------------------------------------------ toujours actif (ne rejoue pas aux rafraîchissements)
CSS_PERMANENT = f"""<style>
/* les blocs techniques (styles, scripts) ne prennent pas de place dans la page */
div[data-testid="stElementContainer"]:has(.pwc-invisible){{display:none!important}}
/* micro-interactions : survol et pression */
.stButton>button,.stDownloadButton>button,.stFormSubmitButton>button{{
  transition:transform .12s {EASE},box-shadow .18s {EASE},background-color .18s,border-color .18s}}
.stButton>button:hover,.stDownloadButton>button:hover,.stFormSubmitButton>button:hover{{
  box-shadow:0 3px 10px rgba(242,146,0,.18);border-color:{ORANGE}}}
.stButton>button:active,.stDownloadButton>button:active,.stFormSubmitButton>button:active{{transform:scale(.97)}}
div[class*="st-key-module-"]{{transition:box-shadow .22s {EASE},transform .22s {EASE},border-color .22s!important}}
div[class*="st-key-module-"]:hover{{transform:translateY(-3px);border-color:{ORANGE}!important;
  box-shadow:0 10px 28px rgba(20,20,20,.09),0 2px 6px rgba(242,146,0,.12)}}
div[class*="st-key-module-"] .pwc-mod .i{{display:inline-block;transition:transform .25s {EASE}}}
div[class*="st-key-module-"]:hover .pwc-mod .i{{transform:scale(1.12) rotate(-4deg)}}
div[data-testid="stMetric"]{{transition:transform .2s {EASE},box-shadow .2s {EASE}}}
div[data-testid="stMetric"]:hover{{transform:translateY(-2px);box-shadow:0 8px 22px rgba(20,20,20,.08)}}
.st-key-nav-module button{{transition:background-color .22s {EASE},color .22s {EASE}}}
.st-key-nav-module button::after{{transition:transform .32s {EASE},opacity .25s {EASE}}}
.st-key-nav-module button:active{{background:#f0eee8!important}}
.st-key-nav-accueil button{{transition:background-color .2s {EASE},color .2s}}
input:focus,textarea:focus{{transition:box-shadow .2s}}
/* confirmations : la coche « surgit », le bandeau glisse en place */
@keyframes pwc-glisse{{from{{opacity:0;transform:translateY(-6px)}}to{{opacity:1;transform:none}}}}
@keyframes pwc-coche{{0%{{transform:scale(0) rotate(-30deg);opacity:0}}60%{{transform:scale(1.25) rotate(4deg);opacity:1}}
  100%{{transform:scale(1) rotate(0)}}}}
div[data-testid="stAlertContentSuccess"]{{animation:pwc-glisse .35s {EASE} both}}
div[data-testid="stAlertContentSuccess"] [data-testid="stAlertDynamicIcon"],
div[data-testid="stAlertContentSuccess"] svg{{animation:pwc-coche .5s {EASE} .1s both}}
div[data-testid="stAlertContentError"],div[data-testid="stAlertContentWarning"]{{animation:pwc-glisse .3s {EASE} both}}
div[data-testid="stToast"]{{animation:pwc-glisse .3s {EASE} both}}
/* le badge « à traiter » pulse deux fois puis se calme */
@keyframes pwc-pulse{{0%{{box-shadow:0 0 0 0 rgba(242,146,0,.55)}}100%{{box-shadow:0 0 0 9px rgba(242,146,0,0)}}}}
.pwc-mbadge{{animation:pwc-pulse 1.2s ease-out .6s 2}}
/* chargement : squelette scintillant à la place du rond qui tourne */
@keyframes pwc-scintille{{0%{{background-position:-300px 0}}100%{{background-position:300px 0}}}}
div[data-testid="stSpinner"]>div{{border-radius:10px;padding:.5rem .8rem;color:#8a8a85;
  background:linear-gradient(90deg,#f4f3ef 0,#fbfaf7 40%,#f4f3ef 80%);background-size:600px 100%;
  animation:pwc-scintille 1.3s linear infinite}}
/* recalcul : la page n'est plus grisée d'un coup. Si le recalcul dure, l'ancien contenu s'estompe légèrement
   après 0,45 s ; une fine barre orange court en haut de l'écran. Un clic rapide ne montre donc rien. */
div[data-testid="stElementContainer"][data-stale="true"]{{opacity:.78!important;transition:opacity .3s ease .45s!important}}
div[data-testid="stElementContainer"][data-stale="false"]{{opacity:1!important;transition:opacity .15s ease!important}}
@keyframes pwc-charge{{0%{{transform:translateX(-100%) scaleX(.35)}}55%{{transform:translateX(30%) scaleX(.55)}}
  100%{{transform:translateX(110%) scaleX(.3)}}}}
.stApp::before{{content:"";position:fixed;top:0;left:0;right:0;height:2px;z-index:999999;pointer-events:none;
  background:linear-gradient(90deg,transparent,{ORANGE} 30%,#ffb54d 70%,transparent);transform-origin:left;
  opacity:0;transition:opacity .25s ease}}
body:has([data-testid="stStatusWidgetRunningIcon"],[data-testid="stStatusWidgetRunningManIcon"],
  [data-testid="stElementContainer"][data-stale="true"]) .stApp::before{{
  opacity:1;transition:opacity .2s ease .15s;animation:pwc-charge 1.1s {EASE} infinite}}
/* tout élément qui APPARAÎT (nouvelle vue, nouveau bloc) entre en fondu court ; ce qui reste en place ne bouge pas */
@keyframes pwc-apparait{{from{{opacity:0}}to{{opacity:1}}}}
div[data-testid="stMainBlockContainer"] div[data-testid="stElementContainer"]{{animation:pwc-apparait .22s ease-out both}}
/* listes déroulantes, menus, fenêtres : ouverture en douceur */
@keyframes pwc-pop{{from{{opacity:0;transform:translateY(-4px) scale(.985)}}to{{opacity:1;transform:none}}}}
div[data-baseweb="popover"]>div{{animation:pwc-pop .16s {EASE} both;transform-origin:top center}}
div[role="dialog"]{{animation:pwc-pop .24s {EASE} both}}
div[data-testid="stDialog"]>div:first-child{{animation:pwc-apparait .2s ease both}}
/* encadrés dépliables : ouverture fluide (navigateurs récents, sinon ouverture normale) */
details{{interpolate-size:allow-keywords}}
details::details-content{{height:0;overflow:clip;transition:height .28s {EASE},content-visibility .28s allow-discrete}}
details[open]::details-content{{height:auto}}
details summary svg{{transition:transform .25s {EASE}}}
/* barres de progression : glissent vers leur nouvelle valeur au lieu de sauter */
div[data-testid="stProgress"] div[role="progressbar"]>div>div>div{{transition:width .5s {EASE}}}
/* indicateur glissant du menu des modules (posé par le script) : remplace le soulignement fixe */
.st-key-nav-module{{position:relative}}
.pwc-nav-ind{{position:absolute;left:0;top:0;height:2px;border-radius:2px;background:{ORANGE};pointer-events:none;
  z-index:2;transition:transform .42s {EASE},width .42s {EASE},opacity .2s}}
.st-key-nav-module.pwc-ind-on button::after{{display:none}}
/* accessibilité : le téléphone demande moins d'animations → on les coupe */
@media (prefers-reduced-motion: reduce){{*,*::before,*::after{{animation:none!important;transition:none!important}}}}
</style><span class="pwc-invisible"></span>"""

CSS_COUPE = """<style>div[data-testid="stElementContainer"]:has(.pwc-invisible){display:none!important}*,*::before,*::after{animation:none!important;transition:none!important}</style><span class="pwc-invisible"></span>"""

# ------------------------------------------------------------------ entrée d'écran (seulement au changement d'écran)
_DELAIS = "".join(f'div[class*="st-key-module-{k:02d}-"]{{animation-delay:{.12 + k * .045:.3f}s!important}}'
                  for k in range(N_CARTES))
CSS_ENTREE = f"""<style>
@keyframes pwc-entre{{from{{opacity:0;transform:translateY(12px)}}to{{opacity:1;transform:none}}}}
@keyframes pwc-carte{{from{{opacity:0;transform:translateY(16px) scale(.985)}}to{{opacity:1;transform:none}}}}
@keyframes pwc-remplit{{from{{transform:scaleX(0)}}to{{transform:scaleX(1)}}}}
.pwc-hello{{animation:pwc-entre .45s {EASE} both}}
.pwc-hello .h{{display:inline-block;animation:pwc-entre .5s {EASE} .05s both}}
.st-key-acc-cherche,.st-key-carte-afaire{{animation:pwc-entre .45s {EASE} .08s both}}
div[class*="st-key-module-"]{{animation:pwc-carte .5s {EASE} both}}
{_DELAIS}
.pwc-modtitre,.st-key-nav-module{{animation:pwc-entre .35s {EASE} both}}
div[data-testid="stMainBlockContainer"] div[data-testid="stMetric"]{{animation:pwc-carte .5s {EASE} .1s both}}
div[class*="st-key-carte-"]{{animation:pwc-carte .55s {EASE} .15s both}}
div[data-testid="stTabs"],div[data-testid="stDataFrame"]{{animation:pwc-entre .45s {EASE} .12s both}}
div[data-testid="stProgress"] div[role="progressbar"]>div>div>div{{transform-origin:left;
  animation:pwc-remplit .9s {EASE} .25s both}}
.pwc-section{{animation:pwc-entre .4s {EASE} .1s both}}
</style><span class="pwc-invisible"></span>"""

# chiffres des indicateurs : défilent de 0 à leur valeur (format français conservé : 1 574 946 F, 12,4 %)
JS_COMPTEURS = """<script>
(function(){
  const w = window.parent && window.parent.document ? window.parent : window, doc = w.document;
  if (w.__pwcMotion) return; w.__pwcMotion = true;          // un seul observateur pour toute la session
  if (w.matchMedia && w.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  if (doc.querySelector('.pwc-anim-off')) return;
  const NB = /-?\\d[\\d\\u00a0\\u202f ]*(?:,\\d+)?/;
  const dernier = w.__pwcValeurs = w.__pwcValeurs || {};    // dernière valeur vue par indicateur (libellé)
  const lire = s => parseFloat(s.replace(/[\\s\\u00a0\\u202f]/g,'').replace(',','.'));
  // --- chiffres : défilent de 0 à la valeur à l'arrivée, puis de l'ancienne à la nouvelle quand elle change
  function anime(boite){
    const el = boite.querySelector('[data-testid="stMetricValue"]'); if (!el || el.__pwcEnCours) return;
    const cible = el.querySelector('div') || el, txt = cible.textContent;
    if (el.dataset.pwcTxt === txt) return;
    const lab = ((boite.querySelector('[data-testid="stMetricLabel"]')||{}).textContent || '').trim();
    el.dataset.pwcTxt = txt;
    const m = txt.match(NB); if (!m) return;
    const brut = m[0].replace(/[\\s\\u00a0\\u202f]+$/, ''), dec = (brut.split(',')[1] || '').length;
    const val = lire(brut); if (!isFinite(val)) return;
    const neuf = !(lab in dernier), de = neuf ? 0 : dernier[lab]; dernier[lab] = val;
    if (de === val || (neuf && Math.abs(val) < 2)) return;
    const orig = [...cible.childNodes], avant = txt.slice(0, m.index), apres = txt.slice(m.index + brut.length);
    const fmt = v => v.toLocaleString('fr-FR',{minimumFractionDigits:dec,maximumFractionDigits:dec}).replace(/\\u202f/g,' ');
    const t0 = performance.now(), d = de === 0 ? 900 : 600;
    el.__pwcEnCours = true;
    function pas(t){
      const p = Math.min(1,(t-t0)/d), e = 1-Math.pow(1-p,3);
      if (p < 1) { cible.textContent = avant + fmt(de + (val-de)*e) + apres; requestAnimationFrame(pas); }
      else { cible.replaceChildren(...orig); el.__pwcEnCours = false; }
    }
    requestAnimationFrame(pas);
  }
  // --- menu des modules : un seul trait orange qui glisse vers l'onglet choisi
  function indicateur(){
    const nav = doc.querySelector('.st-key-nav-module'); if (!nav) return;
    const actif = nav.querySelector('button[aria-checked="true"],button[data-selected="true"],button[data-testid="stBaseButton-pillsActive"]');
    let ind = nav.querySelector(':scope > .pwc-nav-ind');
    if (!actif) { if (ind) ind.style.opacity = 0; return; }
    const r = actif.getBoundingClientRect(), n = nav.getBoundingClientRect();
    if (!r.width) return;
    const x = r.left - n.left + 11, y = r.bottom - n.top - 4, lg = r.width - 22;
    const cle = x.toFixed(1)+'/'+y.toFixed(1)+'/'+lg.toFixed(1);
    if (ind && ind.dataset.cle === cle) return;
    if (!ind) {
      ind = doc.createElement('div'); ind.className = 'pwc-nav-ind'; nav.appendChild(ind); nav.classList.add('pwc-ind-on');
      const p = w.__pwcNavPos;                               // reprend là où il était avant le changement d'écran
      ind.style.transition = 'none';
      ind.style.width = (p ? p.lg : lg) + 'px'; ind.style.transform = `translate(${p ? p.x : x}px,${p ? p.y : y}px)`;
      void ind.offsetWidth; ind.style.transition = '';
    }
    ind.dataset.cle = cle; ind.style.opacity = 1;
    ind.style.width = lg + 'px'; ind.style.transform = `translate(${x}px,${y}px)`;
    w.__pwcNavPos = {x, y, lg};
  }
  let prevu = false;
  function scan(){
    if (prevu) return; prevu = true;
    requestAnimationFrame(() => { prevu = false;
      doc.querySelectorAll('[data-testid="stMetric"]').forEach(anime); indicateur(); });
  }
  scan();
  new MutationObserver(scan).observe(doc.body,{childList:true,subtree:true,characterData:true,
                                               attributes:true,attributeFilter:['aria-checked','data-selected']});
  w.addEventListener('resize', scan);
})();
</script><span class="pwc-invisible"></span>"""

# ------------------------------------------------------------------ écran de connexion
CSS_CONNEXION = f"""<style>
div[data-testid="stElementContainer"]:has(.pwc-invisible){{display:none!important}}
@keyframes pwc-logo{{0%{{opacity:0;transform:scale(.8) translateY(8px);filter:blur(4px)}}
  100%{{opacity:1;transform:none;filter:none}}}}
@keyframes pwc-entre{{from{{opacity:0;transform:translateY(12px)}}to{{opacity:1;transform:none}}}}
div[data-testid="stImage"] img{{animation:pwc-logo .8s {EASE} both}}
div[data-testid="stHeading"]{{animation:pwc-entre .55s {EASE} .25s both}}
div[data-testid="stForm"]{{animation:pwc-entre .6s {EASE} .4s both;border-radius:16px;
  box-shadow:0 10px 34px rgba(20,20,20,.07)}}
@media (prefers-reduced-motion: reduce){{*{{animation:none!important}}}}
</style><span class="pwc-invisible"></span>"""


def actives(params: dict | None = None) -> bool:
    """Animations actives sauf si l'administrateur les a coupées (paramètre « Interface : animations »)."""
    v = str((params or {}).get(PARAM, "Oui")).strip().lower()
    return v not in ("non", "no", "0", "false", "faux", "off")


def socle(actif: bool = True):
    """CSS permanent (micro-interactions, confirmations, chargement) et chiffres animés — ou tout couper."""
    st.markdown(CSS_PERMANENT if actif else CSS_COUPE, unsafe_allow_html=True)
    if not actif:
        return
    try:  # même contenu à chaque passage : Streamlit garde l'élément, le script ne s'exécute qu'une fois
        st.html(JS_COMPTEURS, unsafe_allow_javascript=True)
    except TypeError:  # ancienne version de Streamlit : pas de chiffres animés
        pass


def connexion(actif: bool = True):
    if actif:
        st.markdown(CSS_CONNEXION, unsafe_allow_html=True)


def entree(ecran: str, actif: bool = True) -> bool:
    """À appeler une fois par passage, avec le nom de l'écran affiché. Joue l'animation d'entrée seulement
    quand l'écran vient de changer. Renvoie True si l'animation est jouée."""
    neuf = st.session_state.get("_pwc_ecran") != ecran
    st.session_state["_pwc_ecran"] = ecran
    if not (neuf and actif):
        return False
    st.markdown(CSS_ENTREE, unsafe_allow_html=True)
    return True
