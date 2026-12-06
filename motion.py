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
.st-key-nav-module button{{transition:background-color .2s {EASE},color .2s,border-color .2s,transform .12s}}
.st-key-nav-module button:active{{transform:scale(.96)}}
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
  if (w.__pwcCompteurs) return; w.__pwcCompteurs = true;   // un seul observateur pour toute la session
  if (w.matchMedia && w.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  const NB = /-?\\d[\\d\\u00a0\\u202f ]*(?:,\\d+)?/;
  function anime(el){
    if (el.dataset.pwcVu) return; el.dataset.pwcVu = "1";       // chaque indicateur n'est animé qu'une fois
    const cible = el.querySelector('div') || el, txt = cible.textContent, m = txt.match(NB);
    if (!m) return;
    const brut = m[0].replace(/[\\s\\u00a0\\u202f]+$/, ''), dec = (brut.split(',')[1] || '').length;
    const val = parseFloat(brut.replace(/[\\s\\u00a0\\u202f]/g,'').replace(',','.'));
    if (!isFinite(val) || Math.abs(val) < 2) return;
    const orig = [...cible.childNodes];                         // nœuds de Streamlit, remis tels quels à la fin
    const avant = txt.slice(0, m.index), apres = txt.slice(m.index + brut.length);
    const fmt = v => v.toLocaleString('fr-FR',{minimumFractionDigits:dec,maximumFractionDigits:dec}).replace(/\\u202f/g,' ');
    const t0 = performance.now(), d = 900;
    function pas(t){
      const p = Math.min(1,(t-t0)/d), e = 1-Math.pow(1-p,3);
      if (p < 1) { cible.textContent = avant + fmt(val*e) + apres; requestAnimationFrame(pas); }
      else cible.replaceChildren(...orig);
    }
    requestAnimationFrame(pas);
  }
  const scan = () => doc.querySelectorAll('[data-testid="stMetricValue"]').forEach(anime);
  scan(); new MutationObserver(scan).observe(doc.body,{childList:true,subtree:true});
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
