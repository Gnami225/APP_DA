# PWC Opérations (ex-« DA Chantier PWC ») — déploiement

Application web Python (Streamlit) : saisie des DA depuis le téléphone, fiche PDF au format
SC/ADM/LOG/QHSE/TECH-PWC-ExB-01, validation Direction / Achats, archivage dans le Google Sheet
`PWC_DA_Chantier_BASE`, export Excel pour les analyses.

## 1. Clé d'accès Google (10 min)

1. Ouvrir https://console.cloud.google.com avec pwcjacques@gmail.com, créer un projet `pwc-da`.
2. APIs et services → Bibliothèque → activer **Google Sheets API**.
3. APIs et services → Identifiants → Créer des identifiants → **Compte de service** (nom : `da-app`).
4. Ouvrir le compte de service → Clés → Ajouter une clé → JSON. Un fichier `.json` se télécharge.
5. Copier l'adresse du compte de service (`da-app@pwc-da.iam.gserviceaccount.com`) et **partager le
   Google Sheet `PWC_DA_Chantier_BASE` avec cette adresse en Éditeur**.

## 2. Code sur GitHub (5 min)

1. Sur https://github.com, créer un dépôt **privé** `pwc-da-chantier`.
2. « Add file → Upload files » → « choose your files » : sélectionner les 8 fichiers
   (app.py, logic.py, pdf.py, schema.py, storage.py, requirements.txt, logo.png,
   README_DEPLOIEMENT.md) → Commit changes. Ne jamais déposer le fichier JSON de la clé.

## 3. Mise en ligne sur Streamlit Community Cloud (10 min, gratuit)

1. https://share.streamlit.io → se connecter avec GitHub → **Create app** → dépôt `pwc-da-chantier`,
   branche `main`, fichier `app.py`.
2. Advanced settings → **Secrets** : coller le contenu de `secrets_exemple.toml`,
   remplacer le bloc `[gcp_service_account]` par les valeurs du fichier JSON, choisir un `ADMIN_PIN`.
3. Deploy. L'adresse obtenue (`https://pwc-da-chantier.streamlit.app` ou similaire) est celle à
   envoyer aux chantiers.

Au premier démarrage, l'app ajoute seule la colonne **PIN** dans l'onglet UTILISATEURS.

## 4. Utilisateurs

Dans le Google Sheet, onglet UTILISATEURS, une ligne par personne :

| Colonne | Exemple | Rôle |
|---|---|---|
| Nom | Yao K. | affiché à la connexion |
| Rôle | Demandeur / Admin | Admin voit en plus « Administration » (modification des DA, statuts Émise / Validée / Rejetée) et « Analyses » ; les autres saisissent et voient leurs propres DA |
| Chantier | TORTIYA | chantier proposé par défaut |
| Service | MAT | service proposé par défaut |
| Actif | TRUE | FALSE pour retirer l'accès |
| PIN | 4 à 6 chiffres | code de connexion personnel |
| Email | facultatif | pour recevoir les notifications |

Compléter aussi CHANTIERS (avec `Email validateur`) et SERVICES (avec `Responsable`).
Les listes ARTICLES et PARC alimentent les suggestions de saisie ; les désignations déjà saisies
sont aussi proposées automatiquement.

## 5. Sur le téléphone

Ouvrir l'adresse dans Chrome (Android) ou Safari (iPhone) → menu → **Ajouter à l'écran d'accueil**.
Après « Soumettre la DA », le bouton « Télécharger / imprimer la fiche PDF » ouvre la fiche :
Partager → Imprimer (imprimante Wi-Fi), ou l'envoyer par WhatsApp/email au bureau.

## Bon à savoir

- Numérotation : `DA-<CHANTIER>-<ANNÉE>-<NNNN>`, séquence par chantier et par année.
- Le PDF n'est pas stocké : il est régénéré à la demande à partir de la base, toujours à jour
  (version validée ou rejetée incluse). Aucune limite de stockage Drive à gérer.
- Il faut du réseau pour soumettre (pas de mode hors ligne, contrairement à AppSheet).
- Sur l'offre gratuite de Streamlit Cloud, l'app se met en veille après 12 heures sans visite
  (donc souvent la nuit) : le premier utilisateur du matin clique sur « Yes, get this app back up »
  et attend environ une minute. Les données ne sont pas touchées : elles sont dans le Google Sheet.
  L'offre gratuite autorise une seule app privée, ce qui suffit ici.
- Emails : facultatifs, à activer avec le bloc `[smtp]` des secrets (mot de passe d'application Gmail).
- Secours sans internet au bureau : `pip install -r requirements.txt` puis `streamlit run app.py`
  sur un PC ; sans secrets, l'app utilise le fichier local `data/PWC_DA_local.xlsx`, accessible
  aux téléphones du même Wi-Fi via l'adresse affichée « Network URL ».

## Volet Achats (BC, TCP)

Fichiers à mettre sur GitHub : `app.py`, `achats.py` (nouveau), `schema.py`, `logic.py`, `pdf.py`,
`storage.py`, `acces.py`. Redémarrer l'app (Manage app → Reboot) : les onglets PARAMETRES,
CONDITIONS_REGLEMENT, FOURNISSEURS, BC, BC_LIGNES, TCP et TCP_OFFRES sont créés automatiquement
dans le Google Sheet, avec les paramètres société par défaut.

Rôles (Administration → Utilisateurs & accès, colonne Rôle) :
- Demandeur : saisit ses DA.
- Acheteur : + onglet Achats (DA à traiter, TCP, bons de commande, fournisseurs).
- Direction : + onglet Validation BC et Analyses.
- Admin : tout, dont Paramètres (société, TVA, numérotation BC, conditions de règlement) et Archivage.

Circuit : DA validée → (TCP facultatif) → BC émis par l'acheteur → validé ou rejeté par la direction.
Un BC rejeté ou annulé libère les quantités de la DA.

Archivage annuel (Administration → Archivage) : télécharger l'archive Excel de l'année, puis
la retirer de la base. Les DA validées encore à commander sont conservées.

## Suivi des livraisons
Achats → Suivi livraisons : cocher des BC puis « Marquer livrés en totalité » à une date, ou ouvrir un BC
pour saisir une réception partielle (quantités reçues, date, N° de BL). Chaque réception est tracée dans
l'onglet LIVRAISONS ; les colonnes Qté livrée / Date livraison / Statut livraison de BC_LIGNES et BC, et le
statut des lignes de DA (Livrée, Livrée partielle) sont recalculés automatiquement.

## Circuit de validation des DA et base de prix (version novembre 2026)

1. Remplacer sur GitHub : `app.py`, `achats.py`, `schema.py`, `logic.py`, `pdf.py` et ajouter `prix.py`.
   Les nouveaux onglets (`VALIDATIONS_DA`, `PRIX_HISTORIQUE`) et colonnes sont créés automatiquement.
2. Désigner un responsable par service : Administration > Utilisateurs & accès, rôle « Chef de service »
   (le service suit le poste ; un seul chef par service).
3. Importer l'historique des prix : Administration > Paramètres > Base de prix, fichier `PRIX_HISTORIQUE_PWC.xlsx`.
4. Paramètres ajoutés : « Seuil alerte prix (%) » (15) et « Familles sans alerte prix ».

Circuit : Émise → visa du responsable de service → validation DG (Direction ou Admin) → achats.
Une DA saisie par un chef pour son service, par la Direction ou par l'Admin passe directement au niveau DG.
Les anciennes DA « Validée » sont lues comme « Validée DG ».

## Articles à cataloguer et modification des DA / BC
- Remplacer `app.py`, `achats.py`, `schema.py`, `logic.py`, `prix.py` et ajouter `catalogage.py`.
- Onglet créé automatiquement : `ARTICLES_A_CATALOGUER`. Traitement : Administration > Articles à cataloguer.
- DA modifiable par son demandeur tant qu'elle n'est pas « Validée DG » (Mes DA > Modifier la DA).
- BC modifiable par les acheteurs tant qu'il est « Émis » ou « Rejeté » (Bons de commande émis > Modifier ce BC).

## Modifications admin et graphiques (20/11/2026)
- Ajouter `graphs.py` (graphiques Altair, déjà inclus dans Streamlit : rien à installer).
- Admin : modifie toute DA (statut inchangé), tout TCP non abandonné, et les BC validés (restent validés).

## Reprise des BC antérieurs (20/11/2026)
- Remplacer `achats.py` et `catalogage.py`.
- Administration > Paramètres > « Reprise de BC antérieurs à l'application » : importer `REPRISE_BC_AVANT_APP.xlsx`.

## Statistiques avancées (20/11/2026)
- Ajouter `stats.py` ; remplacer `app.py` et `graphs.py`. Onglet « Statistiques » visible par le rôle Admin uniquement.


## Assistance IA — Claude (21/11/2026)
Activation : Streamlit Cloud > app > Settings > Secrets, ajouter la section `[ia]` avec `api_key = "sk-ant-…"`
(clé créée sur console.anthropic.com, avec un plafond de dépense mensuel). Ne jamais mettre la clé sur GitHub.
Sans clé, l'application fonctionne comme avant (les boutons IA n'apparaissent pas).

| Où | Ce que fait l'IA |
|---|---|
| Nouvelle DA | « 🎙️ Décrire la demande » : texte libre ou dicté (micro du clavier du téléphone) → articles du catalogue, quantités, engins, usages, à vérifier puis ajouter |
| TCP | « 📷 Lire le devis » par fournisseur (photo ou PDF) → prix unitaires nets pré-remplis |
| Bon de commande | « 📷 Lire le devis / la proforma » → P.U. HT, remise, TVA, quantités pré-remplis |
| Suivi livraisons | « 📷 Lire le bon de livraison » → quantités reçues ; « ✉️ Relance fournisseur » pour le reste à livrer |
| Validations DA / BC | « ✨ Reformuler » le motif de rejet |
| Articles à cataloguer | « ✨ Proposer les décisions » (Rattacher à un code existant / Intégrer avec désignation, référence, famille) |
| Statistiques (admin) | section « 🤖 Assistant IA » (questions en français) + « ✨ Commentaire de la période » |
| Analyses (Direction) | volet « 🤖 Assistant IA » |

Les chiffres de l'assistant sont calculés par l'application (outils pandas) et les tableaux utilisés sont affichés
sous chaque réponse. L'IA propose, l'utilisateur valide : rien n'est enregistré sans clic.
Données envoyées à Anthropic : seulement le texte, le document ou les agrégats concernés par le clic ;
pas d'entraînement sur les données transmises par l'API.

## Sourcing, réception des BL, dossier d'achat (22/11/2026)
**Nouveaux onglets / volets**
- Achats > **📋 À faire** : DA validées en attente (au-delà de « Délai traitement DA (jours) », ou urgentes),
  BC à faire valider, livraisons en retard (au-delà de « Délai livraison attendu (jours) ») ou partielles avec
  relance IA, prospects à qualifier.
- Achats > **🔎 Sourcing** (acheteurs, admin) : pour chaque article de la DA, fournisseurs de la base (prix passés,
  note) puis recherche Internet par Claude (Côte d'Ivoire, Afrique de l'Ouest, international ; lien source pour
  chaque fournisseur, « ⚠ source à vérifier » si la page n'a pas été réellement consultée). Résultats gardés
  30 jours (table SOURCING). Ensuite : ajout des prospects (FOURNISSEURS, statut « Prospect »), lancement du TCP
  pré-rempli, demandes de cotation (FR/EN).
- Achats > **⭐ Notes fournisseurs** : note /100 (service 40 %, délai 30 %, prix 30 %), classes A/B/C.
- **Réception BL** (demandeurs et chefs : BC de leur chantier ou de leurs DA ; acheteurs et admin : tous) : import
  de BL en photo ou PDF, lecture IA, BC le plus probable (score), rapprochement ligne à ligne, écarts (partiel,
  surplus, article hors BC), enregistrement dans LIVRAISONS (N° BL, écart) ; doublons bloqués.
- **📁 Dossier d'achat** (détail d'une DA dans Mes DA / Validation / Administration / Achats) : chronologie
  DA → validations → TCP → BC → livraisons et **liasse PDF** complète.

**Base** : nouvelles tables DOCUMENTS et SOURCING ; colonnes ajoutées à FOURNISSEURS (Statut, Pays, Ville, Site web,
Source, Ajouté le) et LIVRAISONS (N° BL, ID_Document, Écart) — créées automatiquement, rien n'est supprimé.

**Archivage des fichiers (Google Drive, gratuit)** : installer `apps_script_documents.gs` (instructions en tête du
fichier) puis ajouter la section `[drive]` aux secrets. Sans elle, tout fonctionne mais le fichier du BL n'est pas
conservé (seules les données lues sont enregistrées).

**Recherche web** : vérifier dans les paramètres de la console Anthropic que la recherche web est autorisée pour
l'organisation. Coût : 10 $ / 1 000 recherches + tokens ; plafond réglable « Sourcing : recherches web max par
article » (5 par défaut).

## Accès, assistant DA et DA à l'oral (22/11/2026)
- **Saisie des DA** (Nouvelle DA, Mes DA) : administrateurs, chefs de service et demandeurs (N-1). Acheteurs et
  Direction n'en saisissent plus. **Import des BL** : acheteurs et administrateurs uniquement.
- **Civilité** (M. / Mme) : nouvelle colonne de UTILISATEURS, préremplie à « M. » — corriger pour les dames dans
  Administration > Utilisateurs & accès. Écrire le NOM DE FAMILLE EN MAJUSCULES (« KONÉ Ibrahim ») ; sinon le
  dernier mot est pris comme nom de famille.
- **Accueil** en haut de « Nouvelle DA » : « Bonjour M. Koné, bienvenue » (administrateurs, chefs de service),
  « Bonjour Ibrahim » (demandeurs), avec la situation de ses DA ; **❓ Poser une question** (aide) ;
  **💡 conseils** pendant la saisie (article proche du catalogue, doublon, quantité inhabituelle, priorité / date).
- **🎙️ Faire ma DA en conversation** : l'IA pose les questions à voix haute, le demandeur répond (bouton 🎤 ou
  écoute automatique) ou écrit ; la DA se remplit à l'écran ; il vérifie puis clique « Soumettre la DA ».
  Voix = fonctions vocales du navigateur (Chrome Android, Safari iPhone récent ; autoriser le micro) ; Claude est le
  seul modèle d'IA appelé. **Le dossier `voix/` (index.html) doit être envoyé sur GitHub avec les fichiers .py.**
- **Prix passés** : dernier prix, meilleur prix et prix moyen pondéré sur **tout l'historique**, plus le meilleur
  prix des 12 derniers mois et le nombre d'achats depuis la première date.

## Magasin (gestion de stock) — 23/11/2026
- **Rôle Magasinier**, poste « Magasin » (codes MAG-…), **chantier = son magasin** (un magasin par chantier). Il ne
  voit que l'onglet **Magasin** de son chantier. Création : Administration > Utilisateurs & accès, poste « Magasin »,
  code chantier obligatoire.
- **📥 Réception** : photo / PDF du BL → lecture IA → BC du chantier → confirmation → livraison sur le BC et la DA
  + **entrée en stock**. Toute réception saisie ailleurs (acheteur, admin) alimente aussi le stock du chantier.
- **📤 Sortie** : texte libre ou dicté → l'IA retrouve l'article dans le stock et l'engin → vérification →
  enregistrement (sorties libres, tracées ; impossible de sortir plus que le stock).
- **📦 Mon stock**, **🔁 Transfert** (confirmé par le magasin destinataire), **📋 Inventaire** (saisi, dicté ou
  importé d'Excel ; le premier = stock de départ), **❓ Aide**.
- **Onglet Stocks** (admin, direction, acheteur) : stocks de tous les magasins, valeur au prix moyen pondéré des
  achats, consommations 90 jours par engin et article, mouvements ; l'admin peut agir sur n'importe quel magasin.
- Liens : conseil « en stock au magasin X » lors de la saisie d'une DA ; assistant d'analyse (outil stocks).
- Table **STOCK_MOUVEMENTS** (créée automatiquement). Un ancien onglet MOUVEMENTS_STOCK (essai Kobo) n'est pas utilisé.

## Saisie DA et BC par l'IA : conversation, photo, PDF (23/11/2026)
- **DA** (Nouvelle DA) : « ✨ Remplir avec l'IA » → ✍️ texte ou dictée, ou 📷 photo / PDF (DA papier, liste
  manuscrite, devis…) : articles rattachés au catalogue, priorité / date de besoin / observations reprises si
  indiquées ; et « 🎙️ Faire ma DA en conversation » (questions de l'IA, réponses à l'oral ou à l'écrit).
- **BC** (Achats > Bons de commande, après le choix de la DA) : « ✨ Remplir le BC avec l'IA » → consigne écrite ou
  dictée (« chez SOCOCE, pneus à 185 mille, 5 % de remise, pas les bâches, paiement 30 jours fin de mois ») et / ou
  proforma en photo / PDF : fournisseur, conditions, magasin, observations (n° de proforma), prix, remises, TVA,
  quantités et lignes à exclure sont préremplis ; consignes successives possibles ; vérification puis « Émettre ».

## IA de fond sur les référentiels (24/11/2026)
- **Catalogage automatique** à chaque soumission / modification de DA : les articles hors catalogue sont rattachés
  ou intégrés par l'IA **seulement si elle est certaine** (confiance haute) ; sinon ils restent dans « Articles à
  cataloguer » avec la colonne « Proposition IA (auto) ». Paramètre « Catalogage automatique IA » (Oui / Non).
- **Administration > 🤖 IA référentiels** : cataloguer tout ce qui est en attente ; fournisseurs (spécialités déduites
  des achats, doublons détectés puis **fusion validée par l'admin**, fiches complétées par recherche web — champs vides
  seulement) ; **Journal IA** avec **annulation** de chaque action.
- Fusion de fournisseurs : fiches doublons « Fusionné » (inactives), BC renommés, historique regroupé dans les analyses.
- Table **JOURNAL_IA** (créée automatiquement). Annuler un « Intégrer » rétablit les lignes et la proposition ; la
  fiche article créée reste au catalogue (rien n'est supprimé).

## Coûts IA, sourcing réservé à l'admin, remise globale BC (24/11/2026)
- **🔎 Sourcing** : administrateurs uniquement. Réglages économes : 3 recherches web par article, résultats gardés
  60 jours, 10 articles max par lancement, estimation du coût affichée avant de lancer (Paramètres « Sourcing : … »).
- **💰 Consommation IA** (Administration > 🤖 IA référentiels) : coût estimé par mois, par fonction et par utilisateur
  (table CONSO_IA, écrite par lots). La facture exacte reste dans la Claude Console (Usage).
- **Remise globale sur le BC** : en % ou en montant, sur le total HT (après remises des lignes) ; TVA sur le HT net ;
  affichée à l'émission, en modification, sur le PDF (Total HT brut / Remise globale / Total HT net / TVA / TTC) ;
  lue sur la proforma ou dictée à l'IA ; prix nets et statistiques tiennent compte de la remise.
  Colonnes BC ajoutées : Total HT brut, Remise globale %, Remise globale (F).

## TCP intelligent (25/11/2026)
Nouveau fichier `tcp_ia.py` (écran « Nouveau TCP ») ; `achats.py`, `ia.py`, `schema.py`, `sourcing.py`, `pdf.py` modifiés.
- **Import de plusieurs devis** (photos / PDF) : une lecture IA par devis → fournisseur reconnu (rapproché de la base),
  délai, conditions, crédit, remise globale, transport, validité, prix nets, marque, **conformité** et **qualité** par
  article. Contrôles : quantité / unité différentes, devis expiré, lignes hors demande, même devis importé deux fois.
- **Langage naturel** : « SOCOCE : délai 2 jours et 5 % de remise », « KANIS ne fait pas le câble »… ; un fait de
  terrain dicté va dans la zone « Situation terrain ».
- **Recommandation dynamique** : profils (Équilibré, Moins cher, Urgence chantier — par défaut si DA urgente —,
  Qualité / conformité, Moins de fournisseurs) et poids ajustables sur 7 critères : prix, délai, conformité, qualité,
  fiabilité (note fournisseur), paiement, regroupement. Une offre non conforme n'est pas recommandée s'il existe une
  offre conforme. Bouton « 🤖 Recommandation IA » : tient compte de la situation terrain et de l'urgence.
- **Choix final par l'acheteur**, article par article (✋ modifié) ou d'un clic (suivre la recommandation, tout au
  moins-disant, tout chez X). Motif **obligatoire** si des articles ne vont pas au moins-disant (bouton « 🤖 Rédiger
  le motif »).
- Enregistré : TCP (+ Profil, Situation terrain, Recommandation IA, Recommandation suivie), TCP_OFFRES (+ Marque,
  Conformité, Qualité, Libellé devis, Recommandé), DOCUMENTS (devis, + ID_TCP / N° TCP, fichier dans Drive si
  configuré). Colonnes ajoutées automatiquement. Le PDF du TCP affiche le profil et la recommandation suivie.
- Sans clé IA : saisie manuelle + recommandation calculée sur les critères (tout fonctionne, sans import ni phrase).

## Fiches de stock lues par l'IA + statistiques stocks et couverture (25/11/2026)
Nouveaux fichiers `fiches_stock.py`, `stats_stock.py` ; `magasin.py`, `stats.py`, `ia.py`, `schema.py` modifiés.
- **Magasin › 📄 Fiches (IA)** (magasinier ; admin via Stocks › Agir sur un magasin) : photos / PDF / Excel des
  fiches de tenue de stock, fiches de flux / bons, fiches d'inventaire, plusieurs à la fois. L'IA lit chaque ligne
  (date, n° de bon, engin, code parc, immatriculation, quantité, solde) ; l'application rapproche l'article du
  catalogue et l'engin du parc, **recalcule les soldes** et les compare à ceux de la fiche (❌ à vérifier), repère les
  mouvements déjà enregistrés et les fiches déjà importées. Tableau modifiable, rien n'est écrit avant validation.
- Mode : **Courant** (met le stock à jour) ou **Historique** (statistiques seulement, colonne Historique = Oui).
  Automatique : article jamais suivi → le report de la fiche devient le stock initial ; article suivi → après le
  dernier inventaire = courant, avant = historique. Fiche d'inventaire → ajustements.
- STOCK_MOUVEMENTS : colonnes N° bon, Historique, Source, ID_Document, Solde fiche (ajoutées automatiquement) ;
  fiches archivées dans DOCUMENTS (type « Fiche de stock », Drive si configuré).
- **Statistiques** : panneau « 🧾 Couverture des données » (période, BC, lignes, montant par source — historique
  importé, reprise de BC, application —, mois sans achat, trous entre sources, lignes non comptées) ; filtre Source
  avec « Reprise BC antérieurs » ; nouvelle section **📦 Stocks & consommations** (consommation valorisée par mois /
  magasin / famille / engin / article, carburant par engin et par mois, achats vs consommation par chantier, articles
  dormants, écarts d'inventaire), historique des fiches compris.

## Reprise complète de l'historique des BC + droits BC (26/11/2026)
- `REPRISE_HISTORIQUE_COMPLETE.xlsx` : tous les BC du suivi commandes / livraisons (janv. 2025 → oct. 2026) + BC de
  novembre hors application, au format de l'application (BC, BC_LIGNES, LIVRAISONS) ; onglet CONTRÔLES (lignes
  exclues, ajoutées, corrigées, à vérifier). Import : Administration › Paramètres › Reprise de BC antérieurs ;
  réimport sans doublon. Les livraisons reprises ne créent pas d'entrée en stock.
- Statistiques et prix : un BC présent dans l'application (créé ou repris) remplace ses lignes de PRIX_HISTORIQUE
  (numéros comparés quel que soit le format : « BC 5357 » = « BC-005357 ») → aucun double compte.
- Le prochain N° de BC n'est relevé que d'après les BC repris de moins de 120 jours (un numéro hors série ne décale
  pas la numérotation).
- « Livraisons à relancer » : BC de moins de 120 jours (paramètre « Relances livraison : BC de moins de (jours) ») ;
  les reliquats plus anciens restent visibles dans Suivi livraisons.
- Seul l'administrateur modifie ou annule un BC (tous statuts) ; l'acheteur voit et retélécharge.
- Filtre Chantier dans Validation BC et Liste des BC.

## Optimisation de la vitesse (01/12/2026)
Aucune fonctionnalité ne change. Ce qui est plus rapide :
- Après un enregistrement, l'app ne retélécharge plus toute la base : seuls les onglets modifiés sont relus
  (le bouton 🔄 relit toujours tout).
- Les calculs lourds ne sont plus refaits à chaque clic : article le plus proche dans « Articles à cataloguer »,
  conversion des dates, exports Excel (fabriqués seulement au clic sur « Exporter » / « Télécharger »).
- Les onglets du module Logistique ne sont lus qu'à l'ouverture du module.
- requirements.txt : streamlit>=1.67 (téléchargements fabriqués au clic).

## Module Logistique (01/12/2026)
Nouvel onglet **Logistique** :
- **📝 Saisie du jour** : une ligne par engin du chantier (compteur de la veille reporté), statut du jour, activité,
  compteurs, conducteur, difficultés ; remplissage par l'IA depuis une photo / un PDF / un Excel de la fiche de
  pointage ou depuis un texte dicté (micro du clavier du téléphone). Contrôles : compteur reculé, compteur de début
  différent de la veille, utilisation anormale, tarif manquant.
- **🧾 Compte rendu** : indicateurs du jour, notes / dictée du gestionnaire, rédaction par l'IA (modifiable),
  PDF imprimable, historique (et archivage Drive s'il est configuré).
- **⛽ Carburant** : consommation théorique (fiches constructeur) comparée au carburant réellement servi (sorties du
  magasin saisies avec le code parc + pleins hors magasin), méthode plein à plein, ajustement des consommations sur
  le réel observé.
- **💰 Facturation interne** : prestations valorisées au tarif (heure, jour, km ou forfait), imputées au chantier
  bénéficiaire ; états de facturation numérotés (EFL-AAAA-NNNN) en PDF ; annulation par l'admin.
- **📊 Tableau de bord** : heures, km, carburant théorique et réel, prestations par chantier et par mois, taux
  d'utilisation, disponibilité, rentabilité par équipement, export Excel.
- **⚙️ Parc & tarifs** : affectation des engins aux chantiers, conducteurs, consommations ; tarifs de base et coûts
  fixes par catégorie (administrateur, catégories ajoutables) ; import du parc.

Profils : **Logistique** (gestionnaire : tout), **Pointeur** (saisie du jour de son chantier uniquement),
**Direction** (consultation), **Admin** (tout + tarifs). Créez les accès dans Administration › Utilisateurs & accès
en choisissant le rôle (et le chantier pour un pointeur).

Mise en route :
1. Remplacer les fichiers sur GitHub, Reboot.
2. Logistique › ⚙️ Parc & tarifs › Importer le parc : fichier **PARC_LOGISTIQUE.xlsx** (142 équipements).
3. Renseigner les tarifs de base et coûts fixes par catégorie (administrateur), puis affecter les engins aux chantiers.
4. Paramètres (Administration › Paramètres) : prix du gasoil (725 F/L), écart toléré (20 %), part facturée des
   mises à disposition (0 %), limites km et heures par jour.

## Graphiques premium, tableau de bord supply chain, rapports avec graphiques (01/12/2026)
- Tous les graphiques de l'app (Statistiques, Analyses, Stocks, Logistique) : cartes encadrées, palette de couleurs
  validée (ordre fixe, lisible par les daltoniens), survol qui met en avant l'élément pointé, valeurs écrites,
  tableau des valeurs sous chaque graphique ; indicateurs en tuiles avec mini-courbe mensuelle.
- Nouvel onglet **Supply chain** (Admin, Direction) : achats, flux DA → BC → livraison, stocks, carburant,
  logistique ; vues **par chantier** et **par équipement** ; rapport **PDF avec graphiques** et **Excel avec
  graphiques**.
- Logistique : graphiques dans le compte rendu du jour (PDF), dans l'état de facturation (PDF), rapport de période
  (PDF) et Excel avec graphiques depuis le tableau de bord ; nouveaux graphiques par chantier et par équipement.
- Statistiques / Analyses : dépense par équipement (code parc), évolution par chantier, matrice chantiers ×
  familles, demandes par équipement et par chantier, achats par chantier et par équipement.
- requirements.txt : ajout de matplotlib (graphiques des PDF).

---

## PostgreSQL + hébergement Render (décembre 2026)

### Ce qui change
- **Base de données : PostgreSQL** (Render Postgres, Francfort). Lecture de toute la base ≈ 0,2 s, au lieu de
  plusieurs secondes avec Google Sheets, et sans limite de quota Google.
- **Hébergement : Render** (service web payant, Francfort) : plus de mise en veille, machine dédiée.
- **Le Google Sheet devient une copie de sauvegarde**, mise à jour automatiquement chaque jour (et à la demande).
  Ne plus saisir dedans.
- Les tableaux de bord lourds (Statistiques, Analyses, Administration) ne sont calculés qu'à l'ouverture de
  leur onglet.
- Aucune fonctionnalité ne change.

### Mise en place (une seule fois)
1. Mettre les fichiers du zip dans le dépôt GitHub `app_da` (à la racine, à la place des anciens) — dont
   `render.yaml`, `.gitignore` et `requirements.txt`.
2. Créer un compte sur render.com (carte bancaire internationale requise) puis
   **New › Blueprint › dépôt app_da**. Render lit `render.yaml` et crée l'app + la base (Francfort).
3. Dans **da-chantier-pwc › Environment › Secret Files**, ajouter un fichier nommé **`secrets.toml`** et y
   coller le contenu des secrets de Streamlit Cloud (Settings › Secrets), tel quel. `DATABASE_URL` est fourni
   automatiquement par Render : ne l'écrivez nulle part.
4. Ouvrir l'adresse Render (https://da-chantier-pwc.onrender.com ou similaire), se connecter en administrateur :
   **Administration › 🗄️ Base de données** :
   - « 🧪 Copier pour essai » : vérifie la copie, onglet par onglet (l'app reste sur le Google Sheet) ;
   - le soir, quand personne ne saisit : cocher la case puis « 🚚 Copier et basculer sur PostgreSQL ».
5. Envoyer la nouvelle adresse aux utilisateurs. L'ancienne adresse Streamlit Cloud affiche automatiquement
   « L'application a déménagé » avec le lien ; vous pouvez ensuite la supprimer (Streamlit Cloud › ⋮ › Delete).

### Sécurité
- Les secrets restent dans le Secret File Render, jamais dans GitHub ni dans un message (`.gitignore` ajouté).
- La base n'est joignable que par l'app (`ipAllowList: []`).
- Retour arrière possible à tout moment : Administration › Base de données › « Revenir au Google Sheet »
  (sauvegarde complète puis bascule, aucune donnée perdue).
- Sauvegarde Excel complète téléchargeable depuis le même écran.

### Coût indicatif (tarifs Render, décembre 2026)
- Service web `standard` (1 CPU, 2 Go) : 25 $/mois — ou `starter` (0,5 CPU, 512 Mo) : 7 $/mois, plus juste en
  mémoire quand plusieurs personnes travaillent en même temps.
- Base `basic-256mb` : 6 $/mois + stockage (5 Go × 0,30 $).

---

## Stock, seuils de sécurité et bons à enlever (03/12/2026)

- **Stocks › 📊 Tableau de bord** (Admin, Direction, Acheteur ; le magasinier a le sien dans Magasin) : valeur,
  ruptures, articles sous le seuil, consommation 12 mois, rotation, stock dormant, couverture ; graphiques ;
  liste « À traiter » avec **DA de réassort** pré-remplie ; export PDF et Excel.
- **Stocks › 🛡️ Seuils de sécurité** (réglage : Admin) : une règle par famille (héritée par les nouveaux
  articles), exceptions par article, règle par défaut. « ✨ Proposer des seuils » part des délais
  d'approvisionnement réels (BC → livraison). Nouvel onglet de base : SEUILS_STOCK.
- **Logistique › 🚚 Bons à enlever** : BC validés, enlèvement total ou partiel article par article, véhicule,
  chauffeur, n° de bon ; statut de chaque bon (À enlever › Partiellement enlevé › Enlevé › Réceptionné),
  détail article par article, historique, annulation d'une saisie erronée, alerte au-delà du délai (paramètre
  « Logistique : délai d'enlèvement (jours) », 7 par défaut). Nouvel onglet de base : ENLEVEMENTS.
- **Bandeau « À faire »** sous l'en-tête, selon le rôle (DA / BC à valider, bons à enlever, articles à
  réapprovisionner, articles à cataloguer) : un clic ouvre le bon écran.
- Achats › Suivi livraisons : colonne « Enlèvement ». Magasin : nombre de BC enlevés en route vers le chantier.

---

## Suivi des travaux (04/12/2026)

Nouvel onglet **Travaux**, réservé aux rôles **Conducteur de travaux** (son ou ses chantiers), **Directeur technique**
et **Admin** (tous les chantiers). Les autres rôles ne voient pas l'onglet.

- **⚙️ Marché & DQE** (conducteur, admin) : import du DQE Excel (sections, prix, sous-prix ; contrôle du total HT
  avec le fichier), paramètres du marché (maître d'ouvrage, n° marché, longueur, TVA, retenue de garantie, avance de
  démarrage et % de remboursement), planning facultatif par section (dates début / fin).
  Réimporter un DQE garde les attachements déjà saisis (lignes reconnues par n° de prix et désignation).
- **📝 Attachement du jour** : quantité réalisée par tâche (forfait en %, provision en F), PK début / fin (0+350),
  côté, observation, photo. Saisie validée directement (conducteur, directeur technique, admin).
- **✅ Validation** (conducteur, admin) : correction des quantités, validation ou rejet motivé.
- **📊 Avancement** : avancement pondéré par les montants, par section et par tâche, prévu / réalisé (si planning),
  dépassements de quantité (avenant), schéma linéaire par PK, export PDF / Excel.
- **🧾 Situations** : décompte de la période (cumul, précédent, période, retenue de garantie, remboursement d'avance,
  TVA, net à payer), PDF de la situation et de l'attachement de la période, Excel ; enregistrement de la situation.
- Vue d'ensemble de tous les chantiers (Admin, Directeur technique, conducteur multi-chantiers).

Comptes : créer les utilisateurs avec le rôle « Conducteur de travaux » (et leur chantier) ou « Directeur technique »
(Administration › Utilisateurs). Conducteur sur plusieurs chantiers : codes séparés par des virgules ; vide = tous.
Nouveaux onglets de base (créés automatiquement) : MARCHES, DQE, ATTACHEMENTS, SITUATIONS.

## Animations (motion design)
- Fichier `motion.py`. Les animations d'entrée (fondu, cartes en cascade, barres qui se remplissent) ne se jouent
  qu'à l'arrivée sur un écran : connexion, accueil, ouverture d'un module. Elles ne se rejouent jamais à un clic.
- Toujours actifs : survol et pression des boutons et des cartes, confirmations animées, badge « à traiter »,
  chargement scintillant, chiffres des indicateurs qui défilent jusqu'à leur valeur à leur apparition.
- Pour tout couper (poste ou téléphone trop lent) : Administration › Paramètres, `Interface : animations` = `Non`.
  Un téléphone réglé pour « réduire les animations » les coupe aussi automatiquement.

## Horodatage, transferts, derniers imports (07/12/2026)
- DA : l'expression, le visa du responsable de service et la validation DG sont enregistrés à la seconde (avant :
  date seule). Le détail d'une DA affiche une « 🕒 Chronologie horodatée » : expression, visas, TCP, BC, validation
  BC, enlèvement fournisseur, livraison / entrée en stock, avec l'auteur de chaque étape. Le PDF de la DA porte
  l'heure des visas. Les DA validées avant cette version gardent leur date sans heure.
- Mouvements de stock : « Enregistré le » (date et heure) dans l'historique ; chaque article porte « Mis à jour le »,
  « Mis à jour par » et « Dernière opération » (Mon stock, Stocks › Stock détaillé).
- Transferts (`transferts.py`) : fiche de transfert PDF (N° TR-<magasin>-<année>-<code>, départ, arrivée,
  quantités envoyées / reçues, véhicule, chauffeur, signatures) ; import d'une fiche papier lue par l'IA, avec
  réception immédiate si la fiche est déjà signée à l'arrivée ; historique horodaté ; vue Stocks › 🔁 Transferts.
- Derniers imports : bandeau en haut de chaque magasin (dernier BL, fiche de tenue de stock, fiche de transfert,
  inventaire) ; Stocks › 🕒 Imports et mises à jour pour tous les magasins (🟠 plus de 7 jours sans mise à jour,
  🔴 plus de 30) ; dernier BL enregistré en tête de la Réception BL.

## Pièces administratives de la flotte (ex-VigieFlotte, 07/12/2026)
- Logistique › 🛡️ Pièces administratives (`pieces.py`, règles dans `pieces_regles.py`) : carte grise, carte de
  transport (2 ans), stationnement et patente (31 janvier), visite technique et assurance (1 an), papiers de
  douane, autorisations porte-chars (6 mois, alerte 1 mois avant). Alerte 2 mois avant pour les autres.
- Un véhicule immatriculé du parc est un « camion » (pièces de route) ; sans immatriculation, c'est un « engin »
  (assurance et douane en Oui / Non).
- Tables : PIECES_PARC (état courant), PIECES_HISTO (chaque modification / renouvellement : ancienne et nouvelle
  échéance, montant, justificatif, auteur — sert aussi au budget), PORTE_CHARS (couples ; retirés, jamais effacés).
- Reprise : Pièces administratives › 📥 Reprise & exports › « Charger » (fichiers du dossier `vigieflotte/`,
  ou version plus récente déposée). Rattachement au parc par immatriculation, puis n° de châssis, puis code.
- Modifient : Logistique et Admin. Consultent : Direction.
- Alerte e-mail automatique : une fois par semaine, à la première ouverture de l'app par la Logistique, la
  Direction ou un admin à partir du lundi (section [smtp] des secrets ; destinataires : e-mails des utilisateurs
  Logistique et Admin, plus « Pièces : destinataires supplémentaires » dans les paramètres). Paramètres
  « Pièces : horizon d'alerte (jours) » et « Pièces : alerte e-mail du lundi » (Oui / Non).
- Ailleurs dans l'app : colonne « Pièces admin. » dans Parc & tarifs, avertissement dans la saisie du soir pour un
  véhicule en activité dont l'assurance ou la visite technique est expirée, ligne 🛡️ dans « Ce qui vous attend »,
  état des pièces dans la recherche rapide.
- Abandonné de VigieFlotte : connexion et rôles propres, base Neon / SQLAlchemy, Plotly / AgGrid, thème olive,
  GitHub Actions, page d'audit séparée, carte de chaleur.

## Flotte (Logistique › 🚜 Flotte, `flotte.py`)
- Toute la flotte du parc, une ligne par équipement : catégorie, famille, marque (reconnue dans « Marque / Modèle »
  puis la désignation, orthographes corrigées : CATEPILAR → CATERPILLAR…), modèle, immatriculation, n° de série,
  chantier, conducteur, puissance, dernier compteur, consommation théorique, état à la dernière saisie, pièces.
- Indicateurs et graphiques : effectifs par catégorie (combien de chargeuses, de pelles…), par marque, par famille,
  par chantier, par état du jour. Filtres sur chaque colonne ; graphiques et exports suivent la sélection.
- Exports : PDF A4 paysage (chiffres clés, 2 graphiques, effectifs par catégorie avec principales marques, liste
  complète) et Excel (flotte + feuilles par catégorie, famille, marque, chantier).

## Codes officiels du parc (`recodage.py`, liste `vigieflotte/codes_officiels.csv`)
- Logistique › ⚙️ Parc & tarifs › 🔁 Codes officiels : correspondance ancien → nouveau code (immatriculation, n° de
  châssis, puis marque et modèle pour les engins sans identifiant), à vérifier puis appliquer. Le code change dans
  PARC, lignes de DA, lignes de BC, journal des engins, mouvements de stock, pièces administratives, enlèvements ;
  l'ancien code est gardé dans PARC (« Ancien code »). Semi-remorques SMR001-004 ajoutées. Les équipements absents
  de la liste (véhicules légers, pick-up, PELL05) gardent leur code.
- DA : « Engin concerné » se cherche par immatriculation, catégorie, marque, modèle, n° de châssis ou code (ancien
  code reconnu) ; le code officiel est enregistré.

## Mise à jour — Travaux (saisie pas à pas, journal, rapport) et achats

- **Achats** : les acheteurs voient toutes les DA émises, avec une colonne « Validation » (attend le visa du service, visée · attend la DG, validée DG, rejetée). Une DA non validée s'ouvre en consultation (🔒) ; TCP et BC restent réservés aux DA validées par la DG.
- **Travaux › 📝 Saisie du jour** (conducteurs de travaux, DT, admin) :
  - 🧭 *Pas à pas* : journal du jour (météo, effectif, encadrement, matériel, incidents, observations) puis tâches une par une — recherche par n° ou mot, marché / réalisé / reste affichés, saisie en quantité du jour ou en % atteint, « tâche terminée » — rapport du jour modifiable, photos, enregistrement.
  - 📥 *Importer un journal de chantier (IA)* : photo, PDF, Word, Excel → la date, les conditions et les travaux sont lus et rattachés au DQE, à ajuster avant l'enregistrement.
  - 📋 *Tableau complet* : l'ancienne saisie, pour les utilisateurs avancés.
- **Travaux › 📑 Rapport de chantier** : période au choix, chiffres clés, progression par section, travaux, journal ; export PDF (visas conducteur / DT) et Excel.
- Nouvelle table **JOURNAL_CHANTIER** (créée automatiquement au démarrage).
- Menu des modules redessiné : barre d'onglets plats, soulignement animé du module actif.

## Mise à jour — fluidité et animations (motion.py)

- Recalcul : la page n'est plus grisée à chaque clic. Une fine barre orange court en haut si le recalcul dépasse 0,15 s ; le contenu ne s'estompe légèrement qu'au-delà de 0,45 s.
- Menu des modules : un trait orange glisse vers le module choisi dès le clic.
- Chiffres clés : défilent à l'arrivée, puis de l'ancienne à la nouvelle valeur quand un filtre les change.
- Nouveaux blocs en fondu court ; listes déroulantes, menus et fenêtres qui s'ouvrent en douceur ; encadrés dépliables et barres de progression animés.
- Toujours coupé si le téléphone demande moins d'animations, ou via Administration › Paramètres « Interface : animations » = Non.

## Mise à jour — fiches de terrain (journal de chantier, sorties de véhicules)

Principe : on travaille sur fiches (papier ou Excel) dans la journée, et on importe le soir.

- **Journal de chantier** (`modeles_fiches.journal_xlsx`) : 3 pages A4 paysage — données du jour, personnel (présence, heures), sous-traitants, engins et carburant (compteurs, gasoil servi, conso réelle contrôlée par rapport à la norme, voyages, volume), stock de gasoil, matériaux, situation des travaux (n° de prix DQE, réalisé du jour, cumul, %), programme J+1, problèmes, sécurité, observations, visas.
  - Téléchargeable dans Travaux › 📝 Saisie du jour › 📥 Importer : pré-rempli avec les engins du chantier, les tâches en cours du DQE et le personnel du dernier journal.
  - Import du soir : modèle Excel lu directement (sans IA) ; photo / PDF / Word / ancien Excel lu par l'IA. Travaux rattachés au DQE, engins enregistrés dans Logistique (LOG_JOURNAL), journal complet dans JOURNAL_CHANTIER (nouvelles colonnes).
  - Travaux › 📑 Rapport de chantier : gasoil, terre transportée, ratio L/m³, problèmes, programme, et **🤖 Analyse de l'évolution** (reprise dans le PDF).
- **Fiche de sortie véhicule** (`modeles_fiches.sortie_xlsx`) : fiche A4 + « Registre du soir ».
  - Logistique › 🚐 Sorties véhicules : import (photo de la fiche lue par l'IA, ou Excel), véhicules en mission, registre, analyse, fiche vierge.
  - Une fiche qui revient avec le retour complète la sortie existante. Contrôles : retour manquant, km incohérents, km non justifiés depuis le dernier retour, conso au-dessus de la norme, visas, doublons.
  - Nouvelle table **SORTIES_VEHICULES** (créée automatiquement).

## Mise à jour — remontée des imports du soir dans les tableaux de bord (remontees.py)

- **Travaux › 📊 Avancement** : bloc « Journal de chantier — 7 derniers jours » (journaux reçus / jours ouvrés, effectif, gasoil, ratio L/m³, intempéries, incidents, problèmes, programme du lendemain). Vue d'ensemble : dernier journal, journaux, effectif et gasoil sur 7 jours par chantier.
- **Logistique › 📊 Tableau de bord** : bloc « Sorties de véhicules » (sorties, km, carburant, véhicules en mission, alertes, visas) ; feuilles Sorties véhicules et Gasoil des chantiers dans l'export Excel. Les engins des journaux y figuraient déjà (activité, carburant, facturation).
- **Logistique › ⛽ Carburant** : bloc « Gasoil des chantiers » (consommé, stock des cuves, écart de jauge, ratio L/m³).
- **Logistique › 🚜 Flotte** : un véhicule sorti et pas encore rentré apparaît « 🚐 En mission depuis le … ».
- **Supply chain** : blocs Journaux de chantier et Sorties de véhicules sur la période et les chantiers choisis.
- **Bandeau « À faire »** : véhicules non rentrés depuis la veille (Logistique) ; journal de la veille manquant (conducteur de travaux, directeur technique).

## Mise à jour — rapport oral (Travaux › 📝 Saisie du jour › 🎙️ Rapport oral)

- Le chef de chantier fait le rapport du jour en conversation avec l'IA : elle pose les questions une par une (météo, personnel, sous-traitants, engins et compteurs, gasoil, travaux et quantités, matériaux, problèmes, sécurité, programme du lendemain), rattache les travaux au DQE et les engins au parc, redemande ce qui est flou, puis récapitule. Panneau « Ce qui est déjà rempli » en direct.
- « Terminer et vérifier » ouvre le rapport du jour habituel (vérification ligne à ligne), puis l'enregistrement met à jour attachements, journal, Logistique et tableaux de bord. La conversation est gardée dans JOURNAL_CHANTIER (colonne « Rapport oral »).
- Voix : sans réglage, micro 🎤 du clavier du téléphone (dictée). Avec la section `[transcription]` des secrets (Groq, OpenAI ou Mistral), un bouton micro apparaît dans l'app (`voix.py`). Les questions de l'IA peuvent être lues à voix haute (synthèse vocale du navigateur).

## Mise à jour — thème « Plan d'ingénieur » (theme.py, .streamlit/config.toml, static/)

- Identité : bandeau bleu nuit, bleu de plan pour la structure, orange PWC réservé au bouton principal et aux alertes, angles nets (3 px), filets fins, aucune ombre.
- Typographie : IBM Plex Sans (texte) et IBM Plex Mono (chiffres, codes, étiquettes en petites capitales). Les polices sont servies par l'app (dossier `static/`, `enableStaticServing = true`) : aucun appel à Google Fonts.
- Icônes : tous les émojis des menus, onglets, boutons, titres et messages sont affichés en icônes Material au trait (conversion à l'affichage dans `theme.py` ; les valeurs internes ne changent pas). Les pastilles d'état deviennent des points de couleur.
- Messages discrets (filet coloré à gauche), indicateurs en police technique, titres de section en étiquette, graphiques et exports Excel à la palette du plan. Les PDF officiels (DA, BC, fiches) restent en noir sur blanc (impression).
- Quadrillage de plan sur la connexion et l'accueil uniquement.
- **Plan de nuit** : version sombre. Elle s'active seule si le téléphone ou le PC est en mode sombre ; chacun peut choisir dans le menu ⋮ (en haut à droite) › Settings › thème « Light » ou « Dark ».
- Le dossier `static/` et `.streamlit/config.toml` doivent être poussés sur GitHub avec le reste.

## Mise à jour — fiches de retour non transmises (sorties de véhicules)
- À l'import, quand une nouvelle sortie arrive pour un véhicule dont la course précédente est restée « En mission », le **compteur de départ de la nouvelle sortie devient le compteur de retour** de la précédente. Celle-ci passe « Rentré » (date de retour = date du départ suivant) avec la mention « ↩️ Retour déduit ».
- L'aperçu de l'import l'annonce : « ↩️ clôt la sortie du … restée sans retour ». Cela fonctionne aussi pour plusieurs fiches du même véhicule dans un même lot.
- Si la vraie fiche de retour arrive plus tard, ses valeurs remplacent la déduction ; un écart avec le départ suivant est signalé en alerte (« km non justifiés »).
- Pas de déduction si le départ suivant est illisible, inférieur au départ précédent (alerte) ou s'il s'agit d'une fiche en double.
- Les sorties déjà enregistrées : « 🚦 En mission » liste celles dont le véhicule est reparti depuis, avec un bouton « Clôturer avec le compteur du départ suivant ».
- L'IA laisse le retour vide quand il n'est pas rempli sur la fiche (elle ne devine rien).
- Deux colonnes ajoutées automatiquement à SORTIES_VEHICULES : « Retour déduit », « Écart retour ».

## Mise à jour — refonte interface et mouvement (guides motion-design + ui-ux-pro-max)
- **Accessibilité** : anneau de focus clavier visible partout (bleu sur clair, orange de nuit) ; texte des boutons principaux passé en brun foncé sur orange (contraste 7,99:1 au lieu de 2,36:1) ; aucun texte sous 12 px.
- **Accueil** : chaque tuile de module est cliquable en entier (les 13 boutons « Ouvrir » disparaissent ; un « Ouvrir → » discret reste en bas à droite).
- **Navigation** : la barre des modules reste en haut de l'écran en faisant défiler les longues pages.
- **Téléphone** : en-tête sur une ligne (logo, actualiser, quitter) ; menu des modules et sous-menus en bandes qui défilent au doigt ; cibles tactiles d'au moins 44 px.
- **Mouvement** : jetons de courbes et de durées par type d'interaction (entrées en ease-out 180–320 ms, déplacements en ease-in-out, chargements linéaires, survol 150 ms sur souris uniquement, aucune animation sur le focus clavier, plus de rebond au clic) ; arrivée sur un module ramenée de 1,5 s à 0,6 s, formulaire de connexion utilisable en 0,46 s au lieu de 1 s. « Réduire les animations » du téléphone reste respecté, et l'administrateur peut toujours tout couper.

## Mise à jour — accueil en poste de pilotage (sans image)
- Nouveau fichier `mosaique.py` (le `pilotage.py` existant n'est pas modifié).
- **Accueil en mosaïque** : grande tuile des DA (avec courbe des 14 derniers jours), tuiles de chiffres selon les droits (BC à valider, gasoil en cuve et autonomie, engins et véhicules en mission, pièces administratives, avancement des chantiers, ruptures de stock). Un clic sur une tuile ouvre le module au bon endroit.
- **Fil de la journée** : les événements du jour, horodatés (DA émises ou validées, BC, réceptions, sorties et retours de véhicules, journaux de chantier). « Ce qui vous attend » est intégré à la mosaïque.
- **Bandeau « en direct »** sous l'en-tête, sur toutes les pages : les derniers événements défilent (pause au survol).
- **Thème de nuit « salle de contrôle »** : coins de visée, chiffres cyan, un balayage lumineux à l'arrivée.
- Mouvement : cascade d'arrivée, chiffres qui défilent, courbes et barres qui se tracent ; tout s'arrête si le téléphone demande de réduire les animations.

## Mise à jour — fiches de stock longues lues en entier
- Un PDF de plusieurs pages est lu **page par page** (chaque page de fiche a son « à reporter »), 4 pages en parallèle ; un Excel / CSV long est lu par tranches de 120 lignes (l'en-tête est répété). Avant, seule la première page était prise (≈ 26 lignes).
- Une page dont le report est illisible reprend le dernier solde de la page précédente ; l'application recalcule les soldes page par page et signale les écarts.
- Une page en erreur est signalée seule ; les autres sont gardées. Chaque page est archivée dans Drive comme une fiche.

## Mise à jour — Achats › 💡 Tarification IA (BC estimatif)
- Nouveau fichier `tarif_ia.py` ; nouvelle table **ESTIMATIONS** (créée automatiquement) ; 2 paramètres dans Administration › Paramètres : « Tarification IA : actualisation des prix (%/an) » (**2** par défaut) et « Tarification IA : validité d'un prix web (jours) » (30).
- Sur une DA validée, chaque ligne reçoit un prix HT en FCFA : historique d'achat PWC (actualisé de 2 %/an au-delà d'un an), sinon estimation IA par analogie avec les achats proches et prix relevés sur internet en Côte d'Ivoire (sources citées, réutilisées 30 jours). Fourchette, source et niveau de confiance par ligne ; l'acheteur corrige avant de générer.
- PDF « BON DE COMMANDE ESTIMATIF » (mention « prix estimés — document interne non contractuel ») avec une annexe d'origine des prix. Il sert au budget ; la commande réelle passe ensuite par le TCP.
- Dans « Bons de commande », une colonne « Estimé IA » rappelle le prix estimé de chaque ligne ; l'onglet Tarification IA mesure la précision des estimations (écart avec les prix réellement commandés).

## Mise à jour — le stock ne descend jamais sous 0 (import des fiches)
- Première apparition d'un article dans un magasin : si la ligne porte un solde écrit, il fixe le stock de départ ; sinon un « Stock initial » égal à la sortie est créé (le stock tombe à 0, pas en dessous).
- Article déjà suivi dont la sortie dépasse le stock connu : « Ajustement inventaire » automatique du manque, avec le motif « Régularisation automatique ».
- L'alerte « Stock négatif après import » est remplacée par une information listant les stocks de départ créés.

## Mise à jour — saisie des DA simplifiée (techniciens de chantier)
- Un seul champ « Article » : on écrit l'article comme on le dit ; l'app propose les articles du catalogue (touchez le bon), sinon l'article est demandé tel qu'écrit. Plus d'option « Ajouter » cachée.
- Plus aucun champ effacé sur une erreur : le message s'affiche sous le champ concerné. Après un ajout, seuls l'article, la quantité, la référence et l'unité se vident ; l'engin et l'usage restent pour enchaîner.
- Usage : boutons rapides (Entretien, Réparation, Travaux chantier, Consommable, Outillage, Sécurité / EPI).
- Confirmation « Article ajouté : … » et liste « Articles de la DA (n) » juste en dessous.
- Brouillon : la DA en cours est enregistrée (table BROUILLONS_DA, créée automatiquement) ; après un rechargement de page, l'app propose « Reprendre ma DA en cours ». Le brouillon est vidé à l'envoi.
- La photo de la fiche de DA papier est proposée en premier.
- Même saisie pour « Ajouter un article » dans la modification d'une DA.
- **Référence obligatoire** pour un article saisi (message sous le champ, rien n'est effacé) ; un article choisi dans le catalogue garde la référence du catalogue.

## Valeur du stock : prix réels + valeur complète estimée

- **Valeur sur prix réels** : stock × prix moyen d'achat pondéré (achats aberrants écartés). La part du stock couverte est affichée, par exemple « calculée sur 2 des 7 articles (29 %) ».
- **Valeur complète estimée** : tous les articles en stock. Pour un article sans historique d'achat, on retient dans l'ordre :
  1. un prix saisi à la main (sans date d'expiration) ;
  2. une estimation IA de moins de 90 jours ;
  3. un prix de BC estimatif de moins de 90 jours.
- Ce qui est affiché :
  - la part estimée, en montant et en pourcentage ;
  - une fourchette basse – haute ;
  - le nombre d'articles encore sans aucun prix (comptés à 0).
- **Inclure le matériel** : un interrupteur pour compter ou non les engins et le matériel durable (tractopelle, château d'eau, dokas, étais…).
- **Estimer les prix manquants par l'IA** (Admin, Logistique) : l'IA utilise les achats similaires et peut chercher les prix sur le web.
- **Prix saisi** à la main (Admin, Logistique, Magasinier) : dans « Détail de la valorisation par article ». Ce détail se filtre (sans prix réel, sans aucun prix, confiance faible) et s'exporte en Excel.
- Nouvel onglet créé automatiquement : `PRIX_VALORISATION`.
- Les tableaux de bord (Supply, Pilotage stock) affichent la valeur sur prix réels, accompagnée de la couverture et de la valeur complète estimée.

## Filtres sur tous les tableaux

- Chaque tableau de consultation d'au moins 6 lignes a un bouton **Filtrer** (fichier `filtres.py`, branché dans `app.py`). Ce bouton propose :
  - une recherche dans tout le tableau (plusieurs mots possibles) ;
  - des cases à choix multiples pour les colonnes à valeurs répétées (statut, chantier, fournisseur, unité…) ;
  - une plage de valeurs pour les colonnes de nombres, une plage de dates pour les colonnes de dates ;
  - le bouton « Effacer les filtres ».
- Le nombre de lignes affichées est indiqué (« 12 / 85 lignes »), ainsi que le nombre de filtres actifs (« Filtrer (2) »).
- Les grilles de **saisie** (tableaux modifiables) ne sont pas filtrées : masquer des lignes pendant une modification risquerait d'en perdre à l'enregistrement. Elles gardent leur recherche et leurs segments existants.

## Analyses : tous les achats, BC antérieurs compris

- **Analyses › Achats** utilise la même base que les Statistiques. Cette base réunit les BC antérieurs (historique importé `PRIX_HISTORIQUE` et reprises) et les BC validés de l'app, sans doublons : un BC repris dans l'app remplace sa ligne d'historique. Les lignes aberrantes sont écartées.
  - Une ligne indique la période et la part de chaque source, par exemple « dont X F de BC antérieurs (n BC) ».
  - Un filtre **Source** propose Tout / BC antérieurs / App.
  - Graphiques concernés : mois et chantier, fournisseurs, familles, chantiers, équipements, prix par article et courbe des prix payés.
- **Équipements** : l'historique n'a pas de colonne code parc. Un achat antérieur est rattaché à un équipement quand un code connu du parc est écrit dans sa désignation ou dans son libellé d'origine (« FILTRE HUILE CHG-001 » → CHG001). Cela vaut pour Analyses › Achats et pour le coût par équipement du tableau de bord Supply.
- **Prospects à qualifier** et **fusion des fournisseurs** : les fournisseurs de l'historique comptent comme déjà utilisés.
- Restent limités à l'app, avec la mention « Circuit dans l'application » : délais DA → BC, part des BC issus d'un TCP, livraisons, taux de service et délais des fournisseurs, onglet Processus. L'historique n'a ni DA, ni TCP, ni dates de livraison.

## Rapport de valorisation du stock pour la direction

- Bouton **📄 Rapport pour la direction**, en haut de l'onglet Stock détaillé. On choisit tous les magasins ou le magasin affiché, avec ou sans le matériel et les engins.
- **Une seule valeur du stock**, sans aucune mention de l'origine des prix (pas de « réel », « estimé », « source » ni « confiance »). Pour chaque article : stock, prix unitaire HT, valeur.
- **Prix manquants complétés automatiquement** quand on prépare le rapport :
  1. estimation IA, gardée 90 jours ;
  2. sinon, médiane des achats similaires de PWC dans la même unité ;
  3. sinon, médiane d'au moins 3 articles de la même famille et de la même unité (jamais pour le matériel).
- Sans aucune base fiable, l'article affiche « — » dans le rapport, et l'écran prévient pour qu'on saisisse son prix. On n'invente jamais un prix.
- **PDF** (A4 paysage, logo). Il contient :
  - les indicateurs : valeur du stock, articles, ruptures, articles sous le seuil et dormants ;
  - un paragraphe de lecture ;
  - la valeur par magasin, avec un graphique ;
  - la valeur par famille et les points d'attention ;
  - les articles qui pèsent le plus ;
  - la méthode en une ligne et les cases de visa ;
  - puis une page par magasin, avec la liste complète de ses articles.
- **Excel** : feuille SYNTHESE, feuille DETAIL, puis une feuille par magasin. Même présentation : prix unitaire et valeur seulement.
- Le détail de l'origine des prix (réel, saisi, estimé) reste visible dans l'écran « Valeur du stock », pour le travail interne.

## Engins et véhicules hors du stock

- Les engins et véhicules ne comptent **jamais** dans la valeur du stock : écran, tableaux de bord et rapport pour la direction. Exemples : tractopelle, pelle hydraulique, mini-pelle, chargeuse, niveleuse, bulldozer, compacteur, rouleau vibrant, camion, tracteur, grue, chariot élévateur, tricycle, moto, véhicule… Ils relèvent de la flotte.
- Seul un article dont la désignation **commence** par un engin est écarté (ou classé en famille « Engins » / « Véhicules »). Les **pièces détachées** restent du stock (« PNEU CAMION », « FILTRE COMPACTEUR », « FILTRE HUILE CHG001 »), tout comme la « PELLE » outil à main.
- S'il en reste dans le stock, l'écran Valeur du stock affiche un encart « 🚜 N engin(s) ou véhicule(s) enregistré(s) en stock : exclus de la valeur » avec leur liste, pour les sortir du stock par un ajustement.
- L'option **« Inclure le petit matériel de chantier »** (étais, dokas, échafaudages, brouettes, bétonnières…) remplace l'ancienne option « matériel et engins ».
- Correction au passage : `st.dataframe(..., filtres=False)` plantait sur les petits tableaux (`filtres.py`).

## Corriger une ligne d'achat mal saisie (Achats › ✏️ Corriger un achat)

- Réservé aux rôles **Admin et Logistique**. Fichier `correction_prix.py`.
- Sert à corriger une ligne de BC mal saisie, que le BC ait été émis dans l'application ou **avant elle** (historique importé `PRIX_HISTORIQUE`).
- Mode d'emploi :
  1. rechercher l'article ou le N° BC, ou cocher « Seulement les prix suspects » ;
  2. cocher la ligne : un formulaire s'ouvre ;
  3. corriger **toute la ligne** : désignation, référence, unité, quantité, prix unitaire HT, remise ;
  4. saisir un motif obligatoire, puis « Enregistrer la correction ».
- L'écran affiche le montant avant et après la correction, et prévient si le montant change. Le bouton « Revenir aux valeurs de la ligne » annule la saisie en cours.
- **Conversion d'unité** : on indique « 1 [ancienne unité] = N [nouvelle unité] ». La quantité est multipliée par N, le prix est divisé par N, et le montant payé ne change pas. Exemple : 10 Paquet à 12 000 F deviennent 100 Unité à 1 200 F.
- Si seules l'unité et la quantité sont fausses (prix unitaire saisi avec une quantité en paquets), il suffit de corriger ces deux champs directement.
- **Prix suspect** : prix plus de 2 fois au-dessus ou en dessous du prix médian du même article. Avec seulement 2 achats, les deux lignes sont signalées (« 2 prix très différents »).
- La correction est faite **dans la base** :
  - BC de l'app : la ligne de BC est mise à jour (désignation, référence, unité, quantité, prix, remise, montant, TVA). La quantité livrée est convertie si l'unité change. Les totaux du BC sont recalculés, sans ajouter de TVA à un BC émis sans TVA. Le suivi des DA et des livraisons est remis à jour, et une note est ajoutée dans les observations du BC ;
  - BC antérieur : la ligne de l'historique est mise à jour (PU net recalculé avec la remise).
- La correction est reprise partout : prix de référence, valeur du stock, rapport direction, analyses, tarification IA, contrôle des écarts de prix.
- **Traçabilité** : onglet `CORRECTIONS_PRIX`, créé automatiquement. Il garde l'état complet de la ligne avant et après (colonnes Avant / Après), le motif, l'auteur et la date. Le volet « Corrections déjà faites » permet d'**annuler** une correction, ce qui remet toute la ligne dans son état d'origine.

## Rapport direction : uniquement la valeur

- Retirés du rapport : les points d'attention, les ruptures, les articles sous le seuil, les dormants et la part du petit matériel.
- Il reste :
  - les indicateurs : valeur du stock, articles, familles, valeur moyenne par article ;
  - la valeur par magasin, avec un graphique ;
  - la valeur par famille ;
  - les principaux articles ;
  - le détail par magasin et les visas.
