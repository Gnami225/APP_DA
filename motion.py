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
EASE = "cubic-bezier(.165,.84,.44,1)"  # ease-out-quart (jetons détaillés dans CSS_PERMANENT)
N_CARTES = 20

# ------------------------------------------------------------------ toujours actif (ne rejoue pas aux rafraîchissements)
CSS_PERMANENT = f"""<style>
/* ===== jetons de mouvement (guide motion-design) : chaque type d'interaction a sa courbe et sa durée =====
   entrée / sortie → ease-out (réponse immédiate, arrivée calme) ; déplacement à l'écran → ease-in-out ;
   temps / chargement → linéaire ; survol → ease 150 ms ; clavier → aucune animation. Jamais de rebond au clic. */
:root{{--ease-out:cubic-bezier(.165,.84,.44,1);--ease-out-expo:cubic-bezier(.19,1,.22,1);
  --ease-io:cubic-bezier(.645,.045,.355,1);--dur-1:100ms;--dur-2:180ms;--dur-3:240ms;--dur-4:320ms}}
/* les blocs techniques (styles, scripts) ne prennent pas de place dans la page */
div[data-testid="stElementContainer"]:has(.pwc-invisible){{display:none!important}}
/* --- pression : retour immédiat, échelle 0,98 (jamais d'agrandissement au clic) */
.stButton>button,.stDownloadButton>button,.stFormSubmitButton>button{{
  transition:transform var(--dur-1) var(--ease-out),background-color 150ms ease,border-color 150ms ease,color 150ms ease}}
.stButton>button:active,.stDownloadButton>button:active,.stFormSubmitButton>button:active{{transform:scale(.98)}}
/* --- survol : seulement sur un appareil qui survole (pas d'état collé au doigt sur téléphone) */
div[class*="st-key-module-"],div[data-testid="stMetric"]{{transition:border-color 150ms ease,background-color 150ms ease}}
div[class*="st-key-module-"] .pwc-mod .i,div[class*="st-key-module-"] .pwc-go .f{{display:inline-block;
  transition:transform var(--dur-2) var(--ease-out)}}
@media (hover:hover){{
  div[class*="st-key-module-"]:hover .pwc-go .f{{transform:translateX(3px)}}
  div[data-testid="stMetric"]:hover{{border-color:var(--pwc-bleu,#0B3D91)!important}}}}
.st-key-nav-module button{{transition:background-color 150ms ease,color 150ms ease}}
.st-key-nav-module button::after{{transition:transform var(--dur-3) var(--ease-io),opacity var(--dur-2) ease}}
.st-key-nav-accueil button{{transition:background-color 150ms ease,color 150ms ease}}
/* --- clavier : l'anneau de focus apparaît instantanément */
:focus-visible{{transition:none!important}}
/* --- confirmations : la coche apparaît sans rebond, le bandeau glisse en place */
@keyframes pwc-glisse{{from{{opacity:0;transform:translateY(-4px)}}to{{opacity:1;transform:none}}}}
@keyframes pwc-coche{{from{{transform:scale(.6);opacity:0}}to{{transform:none;opacity:1}}}}
div[data-testid="stAlertContentSuccess"]{{animation:pwc-glisse var(--dur-3) var(--ease-out) both}}
div[data-testid="stAlertContentSuccess"] [data-testid="stAlertDynamicIcon"],
div[data-testid="stAlertContentSuccess"] svg{{animation:pwc-coche var(--dur-3) var(--ease-out) 60ms both}}
div[data-testid="stAlertContentError"],div[data-testid="stAlertContentWarning"]{{
  animation:pwc-glisse var(--dur-2) var(--ease-out) both}}
div[data-testid="stToast"]{{animation:pwc-glisse var(--dur-2) var(--ease-out) both}}
/* --- le badge « à traiter » attire l'œil deux fois puis se calme */
@keyframes pwc-pulse{{0%{{box-shadow:0 0 0 0 rgba(242,146,0,.45)}}100%{{box-shadow:0 0 0 6px rgba(242,146,0,0)}}}}
.pwc-mbadge{{animation:pwc-pulse 1.2s ease-out .5s 2}}
/* --- chargement (le temps) : linéaire */
@keyframes pwc-scintille{{0%{{background-position:-300px 0}}100%{{background-position:300px 0}}}}
div[data-testid="stSpinner"]>div{{border-radius:2px;padding:.5rem .8rem;color:var(--pwc-mu,#5A7090);
  background:linear-gradient(90deg,var(--pwc-teinte,#EAF0F8) 0,var(--pwc-carte,#fff) 40%,var(--pwc-teinte,#EAF0F8) 80%);
  background-size:600px 100%;animation:pwc-scintille 1.3s linear infinite}}
/* recalcul : rien pour un clic rapide ; au-delà de 0,45 s l'ancien contenu s'estompe et une barre orange court */
div[data-testid="stElementContainer"][data-stale="true"]{{opacity:.78!important;transition:opacity var(--dur-4) ease .45s!important}}
div[data-testid="stElementContainer"][data-stale="false"]{{opacity:1!important;transition:opacity 120ms ease!important}}
@keyframes pwc-charge{{from{{transform:translateX(-100%)}}to{{transform:translateX(100%)}}}}
.stApp::before{{content:"";position:fixed;top:0;left:0;right:0;height:2px;z-index:999999;pointer-events:none;
  background:linear-gradient(90deg,transparent,{ORANGE} 35%,#ffb54d 65%,transparent);opacity:0;transition:opacity var(--dur-2) ease}}
body:has([data-testid="stStatusWidgetRunningIcon"],[data-testid="stStatusWidgetRunningManIcon"],
  [data-testid="stElementContainer"][data-stale="true"]) .stApp::before{{
  opacity:1;transition:opacity var(--dur-2) ease .15s;animation:pwc-charge 1.1s linear infinite}}
/* --- ce qui APPARAÎT entre en fondu court ; ce qui reste en place ne bouge pas */
@keyframes pwc-apparait{{from{{opacity:0}}to{{opacity:1}}}}
div[data-testid="stMainBlockContainer"] div[data-testid="stElementContainer"]{{animation:pwc-apparait 150ms ease-out both}}
/* --- menus, listes, fenêtres : partent de leur déclencheur, jamais de scale(0) */
@keyframes pwc-pop{{from{{opacity:0;transform:translateY(-6px) scale(.96)}}to{{opacity:1;transform:none}}}}
@keyframes pwc-modal{{from{{opacity:0;transform:translateY(8px) scale(.95)}}to{{opacity:1;transform:none}}}}
div[data-baseweb="popover"]>div{{animation:pwc-pop var(--dur-2) var(--ease-out) both;transform-origin:top center}}
div[role="dialog"]{{animation:pwc-modal var(--dur-3) var(--ease-out) both}}
div[data-testid="stDialog"]>div:first-child{{animation:pwc-apparait var(--dur-2) ease both}}
/* --- déplacements à l'écran (déplier, progresser, indicateur) : ease-in-out */
details{{interpolate-size:allow-keywords}}
details::details-content{{height:0;overflow:clip;transition:height var(--dur-3) var(--ease-io),content-visibility var(--dur-3) allow-discrete}}
details[open]::details-content{{height:auto}}
details summary svg{{transition:transform var(--dur-3) var(--ease-io)}}
div[data-testid="stProgress"] div[role="progressbar"]>div>div>div{{transition:width var(--dur-4) var(--ease-io)}}
.st-key-nav-module{{position:relative}}
.pwc-nav-ind{{position:absolute;left:0;top:0;height:2px;border-radius:2px;background:{ORANGE};pointer-events:none;
  z-index:2;transition:transform var(--dur-3) var(--ease-io),width var(--dur-3) var(--ease-io),opacity var(--dur-2) ease}}
.st-key-nav-module.pwc-ind-on button::after{{display:none}}
/* accessibilité : le téléphone demande moins d'animations → on les coupe */
@media (prefers-reduced-motion: reduce){{*,*::before,*::after{{animation:none!important;transition:none!important}}}}
</style><span class="pwc-invisible"></span>"""

CSS_COUPE = """<style>div[data-testid="stElementContainer"]:has(.pwc-invisible){display:none!important}*,*::before,*::after{animation:none!important;transition:none!important}</style><span class="pwc-invisible"></span>"""

# ------------------------------------------------------------------ entrée d'écran (seulement au changement d'écran)
# cascade courte : 30 ms entre deux cartes, plafonnée à la 8e (toute l'arrivée tient en moins de 0,6 s)
_DELAIS = "".join(f'div[class*="st-key-module-{k:02d}-"]{{animation-delay:{.05 + min(k, 8) * .03:.3f}s!important}}'
                  for k in range(N_CARTES))
CSS_ENTREE = f"""<style>
@keyframes pwc-entre{{from{{opacity:0;transform:translateY(8px)}}to{{opacity:1;transform:none}}}}
@keyframes pwc-carte{{from{{opacity:0;transform:translateY(10px) scale(.98)}}to{{opacity:1;transform:none}}}}
@keyframes pwc-remplit{{from{{transform:scaleX(0)}}to{{transform:scaleX(1)}}}}
.pwc-hello{{animation:pwc-entre var(--dur-4) var(--ease-out) both}}
.st-key-acc-cherche,.st-key-carte-afaire{{animation:pwc-entre var(--dur-4) var(--ease-out) 40ms both}}
div[class*="st-key-module-"]{{animation:pwc-carte var(--dur-4) var(--ease-out) both}}
{_DELAIS}
.pwc-modtitre,.st-key-nav-barre{{animation:pwc-entre var(--dur-3) var(--ease-out) both}}
div[data-testid="stMainBlockContainer"] div[data-testid="stMetric"]{{animation:pwc-carte var(--dur-4) var(--ease-out) 60ms both}}
div[class*="st-key-carte-"]{{animation:pwc-carte var(--dur-4) var(--ease-out) 80ms both}}
div[data-testid="stTabs"],div[data-testid="stDataFrame"]{{animation:pwc-entre var(--dur-4) var(--ease-out) 80ms both}}
div[data-testid="stProgress"] div[role="progressbar"]>div>div>div{{transform-origin:left;
  animation:pwc-remplit 600ms var(--ease-io) 150ms both}}
.pwc-section{{animation:pwc-entre var(--dur-3) var(--ease-out) 60ms both}}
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
    const t0 = performance.now(), d = de === 0 ? 700 : 400;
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
/* écran rare : mouvement un peu plus ample, mais le formulaire est utilisable en moins de 0,5 s */
@keyframes pwc-logo{{from{{opacity:0;transform:scale(.94) translateY(6px)}}to{{opacity:1;transform:none}}}}
@keyframes pwc-entre{{from{{opacity:0;transform:translateY(10px)}}to{{opacity:1;transform:none}}}}
div[data-testid="stImage"] img{{animation:pwc-logo 480ms cubic-bezier(.19,1,.22,1) both}}
div[data-testid="stHeading"]{{animation:pwc-entre 320ms {EASE} 80ms both}}
div[data-testid="stForm"]{{animation:pwc-entre 320ms {EASE} 140ms both;border-radius:3px;background:var(--pwc-carte,#fff)}}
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
