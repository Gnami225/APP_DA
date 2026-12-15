"""Voix : transcription des messages vocaux (rapport oral du chantier) et lecture à voix haute des questions.

Claude ne lit pas l'audio : la voix est d'abord transcrite par un service de reconnaissance vocale, puis le texte part
à l'IA. Trois fournisseurs au choix (API compatibles OpenAI, une seule clé suffit) :

    [transcription]
    fournisseur = "groq"            # groq (rapide, très bon marché), openai ou mistral
    api_key = "gsk_..."             # clé du fournisseur choisi
    modele = "whisper-large-v3-turbo"   # facultatif

Sans cette section, le bouton micro de l'application n'apparaît pas ; on dicte alors avec le micro 🎤 du clavier du
téléphone (Android / iPhone), qui écrit directement dans la zone de message — gratuit et sans réglage.
La lecture à voix haute utilise la synthèse vocale du navigateur (gratuite, hors ligne sur la plupart des téléphones).
"""
from __future__ import annotations

import json

import streamlit as st

FOURNISSEURS = {
    "groq": ("https://api.groq.com/openai/v1", "whisper-large-v3-turbo"),
    "openai": ("https://api.openai.com/v1", "gpt-4o-mini-transcribe"),
    "mistral": ("https://api.mistral.ai/v1", "voxtral-mini-latest"),
}


def _conf() -> dict:
    try:
        c = dict(st.secrets.get("transcription", {}))
    except Exception:  # noqa: BLE001
        return {}
    c["api_key"] = str(c.get("api_key", "")).strip().strip('"')
    f = str(c.get("fournisseur", "")).strip().lower()
    if not f:  # devine le fournisseur à la forme de la clé
        k = c["api_key"]
        f = "groq" if k.startswith("gsk_") else "openai" if k.startswith("sk-") else "mistral" if k else ""
    c["fournisseur"] = f
    return c


def disponible() -> bool:
    c = _conf()
    return bool(c.get("api_key")) and c.get("fournisseur") in FOURNISSEURS


def transcrire(octets: bytes, nom: str = "audio.wav", mime: str = "audio/wav", vocabulaire: str = "") -> str:
    """Texte prononcé dans l'enregistrement (français). `vocabulaire` : mots du chantier pour aider la
    reconnaissance (codes d'engins, désignations du DQE…)."""
    import requests
    c = _conf()
    base, modele = FOURNISSEURS[c["fournisseur"]]
    data = {"model": c.get("modele") or modele, "language": "fr"}
    if vocabulaire and c["fournisseur"] in ("groq", "openai"):
        data["prompt"] = vocabulaire[:800]
    if c["fournisseur"] in ("groq", "openai"):
        data["response_format"] = "json"
    r = requests.post(f"{c.get('url') or base}/audio/transcriptions",
                      headers={"Authorization": f"Bearer {c['api_key']}"},
                      files={"file": (nom, octets, mime)}, data=data, timeout=90)
    if r.status_code >= 400:
        raise RuntimeError(f"transcription refusée ({r.status_code}) : {r.text[:200]}")
    try:
        return (r.json().get("text") or "").strip()
    except ValueError:
        return r.text.strip()


def lire_a_voix_haute(texte: str, cle: str):
    """Fait lire `texte` par la synthèse vocale du navigateur, une seule fois par `cle`."""
    propre = texte.replace("**", "").replace("•", "").replace("#", "")
    js = f"""<script>
(function(){{
  const w = window.parent && window.parent.speechSynthesis ? window.parent : window;
  if (!w.speechSynthesis || w.__pwcDit === {json.dumps(cle)}) return;
  w.__pwcDit = {json.dumps(cle)};
  const u = new w.SpeechSynthesisUtterance({json.dumps(propre)});
  u.lang = 'fr-FR'; u.rate = 1.03;
  const v = w.speechSynthesis.getVoices().find(x => x.lang && x.lang.startsWith('fr'));
  if (v) u.voice = v;
  w.speechSynthesis.cancel(); w.speechSynthesis.speak(u);
}})();
</script>"""
    st.html(js, unsafe_allow_javascript=True)
