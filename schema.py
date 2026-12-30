"""Structure des tables : identique au Google Sheet PWC_DA_Chantier_BASE."""

DA_COLS = [
    "ID_DA", "N° DA", "Date DA", "Chantier", "Code DA", "Service Demandeur",
    "Demandeur", "Email Demandeur", "Responsable", "Priorité", "Date besoin",
    "Observations", "Signature Demandeur", "Statut", "Validé par",
    "Date validation", "Motif rejet", "Créé le", "Visa Resp. service", "Date visa Resp. service",
    "Validé le", "Validé en tant que",
]

LIGNE_COLS = [
    "ID_Ligne", "ID_DA", "N° Ligne", "Code_Parc", "Code Article", "Désignation",
    "Référence", "Colisage", "Quantité", "Usage", "DA_Numero", "DA_Date",
    "DA_Chantier", "DA_Service", "Fournisseur", "N° BC", "Prix unitaire HT",
    "Qté livrée", "Date livraison", "Statut ligne",
]

TABLES = {
    "DA": DA_COLS,
    "HISTORIQUE_ARTICLES": LIGNE_COLS,
    "CHANTIERS": ["Code Chantier", "Nom Chantier", "Localisation", "Chef de chantier",
                  "Email validateur", "Actif"],
    "SERVICES": ["Code Service", "Libellé", "Responsable", "Email responsable"],
    "UTILISATEURS": ["Email", "Nom", "Rôle", "Chantier", "Service", "Actif", "PIN", "Poste", "Civilité"],
    "PARC": ["Code_Parc", "Désignation engin", "Type", "Marque / Modèle", "Chantier",
             # module Logistique
             "Catégorie", "Famille", "Immatriculation", "N° série", "Unité compteur", "Puissance (kW)",
             "Conso théorique", "Unité conso", "Source conso", "Tarif interne (F)", "Unité tarif",
             "Coût fixe / jour (F)", "Conducteur habituel", "Actif", "Observations",
             "Ancien code"],
    "ARTICLES": ["Code Article", "Désignation", "Référence", "Famille", "Colisage", "Sous-famille"],
    # ---- volet Achats
    "PARAMETRES": ["Paramètre", "Valeur"],
    "CONDITIONS_REGLEMENT": ["Condition"],
    "FOURNISSEURS": ["Code Fournisseur", "Nom", "Contact", "Téléphone", "Email", "NCC", "Adresse", "Actif",
                     "Spécialités", "Statut", "Pays", "Ville", "Site web", "Source", "Ajouté le"],
    "CORRECTIONS_PRIX": ["ID", "Date", "Source", "Ligne", "N° BC", "Date BC", "Fournisseur", "Désignation", "Référence",
                         "Ancien PU", "Nouveau PU", "Ancienne unité", "Nouvelle unité", "Ancienne qté", "Nouvelle qté",
                         "Avant", "Après", "Motif", "Par", "Statut", "Annulée le", "Annulée par"],
    "PRIX_VALORISATION": ["ID", "Clé", "Code Article", "Désignation", "Référence", "Unité", "PU", "Bas", "Haut",
                          "Source", "Confiance", "Détail", "Liens", "Créé par", "Créé le"],
    "BROUILLONS_DA": ["ID_Brouillon", "Contenu", "Nb articles", "Modifié le"],
    "ESTIMATIONS": ["ID_Estimation", "N° Estimation", "Date", "ID_DA", "N° DA", "Chantier", "Fournisseur pressenti",
                    "ID_Ligne_DA", "N° Ligne", "Code Article", "Désignation", "Référence", "Unité", "Quantité",
                    "PU estimé HT", "Prix bas", "Prix haut", "TVA %", "Montant HT", "Source", "Confiance", "Détail",
                    "Liens", "Clé prix", "Actualisation %/an", "Total TTC", "Observations", "Créé par", "Créé le"],
    "BC": ["ID_BC", "N° BC", "Date BC", "ID_DA", "N° DA", "Chantier", "Code Parc", "Magasin", "Fournisseur",
           "Condition règlement", "Total HT", "Taux TVA", "Montant TVA", "Total TTC", "Statut", "Acheteur",
           "Validé par", "Date validation", "Motif rejet", "ID_TCP", "N° TCP", "Observations", "Créé le",
           "Statut livraison", "Date livraison", "Modifié le", "Modifié par", "Total HT brut", "Remise globale %",
           "Remise globale (F)", "Validé le", "Validé en tant que"],
    "BC_LIGNES": ["ID_LigneBC", "ID_BC", "N° BC", "N° Ligne", "ID_Ligne_DA", "Code Article", "Désignation",
                  "Référence", "Code_Parc", "Unité", "Quantité", "Prix unitaire HT", "Remise %", "Montant HT",
                  "Fournisseur", "Date BC", "Chantier", "N° DA", "TVA %", "Montant TVA",
                  "Qté livrée", "Date livraison", "Statut livraison", "Prix réf. HT", "Écart prix %"],
    "LIVRAISONS": ["ID_Livraison", "ID_BC", "N° BC", "ID_LigneBC", "ID_Ligne_DA", "Désignation", "Référence",
                   "Unité", "Qté livrée", "Date livraison", "Observation", "Fournisseur", "Chantier", "Saisi par",
                   "Créé le", "N° BL", "ID_Document", "Écart"],
    # documents fournisseurs importés (BL, devis, factures) : le fichier est dans Google Drive, ici sa fiche
    "DOCUMENTS": ["ID_Document", "Type", "N° document", "Date document", "Fournisseur", "ID_BC", "N° BC", "ID_DA",
                  "N° DA", "Chantier", "Nom fichier", "Lien", "ID Drive", "Empreinte", "Lu par IA", "Écarts",
                  "Saisi par", "Créé le", "ID_TCP", "N° TCP"],
    # stock : chaque entrée / sortie / transfert / inventaire ; le stock = somme des mouvements par magasin
    "STOCK_MOUVEMENTS": ["ID_Mouvement", "Date", "Magasin", "Type", "Code Article", "Désignation", "Référence",
                         "Unité", "Quantité", "Code_Parc", "Bénéficiaire", "Motif", "ID_BC", "N° BC", "N° BL",
                         "ID_Livraison", "ID_Transfert", "Magasin lié", "Statut", "Valeur unitaire", "Saisi par",
                         "Créé le", "N° bon", "Historique", "Source", "ID_Document", "Solde fiche"],
    # seuils de sécurité du stock : règle par famille (héritée par tous ses articles, y compris les nouveaux),
    # exception par article, règle par défaut (Portée = Défaut)
    "SEUILS_STOCK": ["ID_Seuil", "Portée", "Clé", "Mode", "Jours couverture", "Quantité mini", "Jours max",
                     "Modifié le", "Modifié par"],
    # enlèvements de marchandise chez le fournisseur par la logistique (une ligne par article et par passage)
    "ENLEVEMENTS": ["ID_Enlevement", "N° bon enlèvement", "Date", "ID_BC", "N° BC", "ID_LigneBC", "Code Article",
                    "Désignation", "Référence", "Unité", "Qté commandée", "Qté enlevée", "Fournisseur", "Chantier",
                    "Véhicule", "Chauffeur", "Observation", "Saisi par", "Créé le", "Statut"],
    # ---- suivi des travaux (avancement des chantiers à partir du DQE)
    # marché d'un chantier : paramètres des situations (retenue de garantie, avance) et longueur pour les PK
    "MARCHES": ["Chantier", "Intitulé", "Maître d'ouvrage", "N° marché", "Longueur (ml)", "Montant HT",
                "Taux TVA %", "Retenue garantie %", "Avance démarrage (F)", "Remboursement avance %",
                "Date début", "Date fin", "Planning", "Importé le", "Importé par", "Fichier DQE"],
    # lignes du DQE (une par prix ou sous-prix) ; Type : Quantité, Forfait (suivi en %), Provision (suivi en F)
    "DQE": ["ID_Ligne", "Chantier", "Ordre", "Section", "N° prix", "Désignation", "Unité", "Quantité", "PU HT",
            "Montant HT", "Type", "Actif"],
    # attachements : quantités réalisées constatées (une ligne par tâche et par saisie)
    "ATTACHEMENTS": ["ID_Attachement", "Chantier", "Date", "ID_Ligne", "N° prix", "Désignation", "Unité",
                     "Quantité", "PK début", "PK fin", "Côté", "Observation", "Photo", "Saisi par", "Créé le",
                     "Statut", "Validé par", "Validé le", "Motif"],
    # situations de travaux (décomptes) mensuelles
    # journal de chantier quotidien (saisi ou importé et lu par l'IA) : conditions du jour, moyens, faits marquants
    "JOURNAL_CHANTIER": ["ID_Journal", "Chantier", "Date", "Météo", "Effectif", "Encadrement", "Matériel",
                         "Travaux", "Incidents", "Observations", "Source", "Fichier", "Lien", "Saisi par",
                         "Créé le", "Rédacteur", "Heure début", "Heure fin", "Heures perdues", "Personnel",
                         "Sous-traitants", "Heures travaillées", "Gasoil consommé (L)", "Stock gasoil (L)",
                         "Écart gasoil (L)", "Volume transporté (m3)", "Ratio gasoil (L/m3)", "Matériaux",
                         "Programme J+1", "Problèmes", "Sécurité", "Analyse IA", "Rapport oral"],
    "SITUATIONS": ["ID_Situation", "Chantier", "N° situation", "Période du", "Période au", "Cumul HT",
                   "Précédent HT", "Montant période HT", "Retenue garantie", "Remboursement avance",
                   "Net HT", "TVA", "Net TTC", "Avancement %", "Établie le", "Établie par", "Statut"],
    # pièces administratives de la flotte (ex-VigieFlotte) : une ligne par véhicule et par type de pièce
    "PIECES_PARC": ["ID_Piece", "Code_Parc", "Type pièce", "Détenue", "Échéance", "N° pièce", "Dernier renouvellement",
                    "Notes", "Mis à jour le", "Mis à jour par"],
    # historique : chaque renouvellement / modification, avec montant payé et justificatif (budget, traçabilité)
    "PIECES_HISTO": ["ID_Histo", "Date", "Code_Parc", "Type pièce", "Action", "Ancienne échéance", "Nouvelle échéance",
                     "Détenue", "Montant (F)", "Date paiement", "ID_Document", "Lien", "Par", "Notes"],
    # autorisations de circulation porte-chars, par couple tracteur + remorque (cycle 6 mois)
    "PORTE_CHARS": ["ID_Couple", "Véhicule A", "Véhicule B", "Échéance", "Notes", "Actif", "Mis à jour le",
                    "Mis à jour par"],
    # consommation de l'API Claude (estimation par appel)
    "CONSO_IA": ["Date", "Utilisateur", "Fonction", "Modèle", "Jetons entrée", "Jetons sortie", "Recherches web",
                 "Coût estimé $"],
    # actions automatiques de l'IA sur les référentiels (catalogue, fournisseurs) : annulables
    "JOURNAL_IA": ["ID_Action", "Date", "Objet", "Action", "Détail", "Confiance", "Annulation", "Statut", "Par"],
    # résultats du sourcing (base interne + recherche web), gardés pour ne pas relancer la même recherche
    "SOURCING": ["ID_Sourcing", "Clé article", "Désignation", "Référence", "Zones", "Date", "Résultats",
                 "Nb recherches", "Par"],
    # articles saisis hors catalogue : à analyser puis intégrer (ou rattacher à un article existant)
    "ARTICLES_A_CATALOGUER": ["ID_Proposition", "Date", "Désignation", "Référence", "Colisage", "Saisi par",
                              "Service", "Chantier", "N° DA", "ID_DA", "ID_Ligne", "Statut", "Désignation retenue",
                              "Référence retenue", "Famille", "Code attribué", "Traité par", "Date traitement",
                              "Commentaire"],
    "VALIDATIONS_DA": ["ID_Validation", "ID_DA", "N° DA", "Niveau", "Décision", "Par", "Rôle", "Date", "Commentaire"],
    "PRIX_HISTORIQUE": ["Date", "N° BC", "Fournisseur", "Chantier", "Code Article", "Désignation", "Référence",
                        "Famille", "Unité", "Quantité", "PU HT", "Remise %", "PU net HT", "Libellé d'origine",
                        "Source"],
    "TCP": ["ID_TCP", "N° TCP", "Date TCP", "ID_DA", "N° DA", "Chantier", "Fournisseurs consultés",
            "Fournisseur retenu", "Montant retenu HT", "Moins-disant", "Montant moins-disant HT",
            "Motif choix", "Conditions offres", "Acheteur", "Statut", "N° BC", "Observations", "Créé le",
            "Profil", "Situation terrain", "Recommandation IA", "Recommandation suivie"],
    "TCP_OFFRES": ["ID_Offre", "ID_TCP", "N° TCP", "N° Ligne", "ID_Ligne_DA", "Code Article", "Désignation",
                   "Référence", "Unité", "Quantité", "Fournisseur", "Prix unitaire HT", "Montant HT",
                   "Retenu", "Date TCP", "N° DA", "Chantier", "Marque", "Conformité", "Qualité",
                   "Libellé devis", "Recommandé"],
    # ---- module Logistique (onglets lus à la demande : voir TABLES_A_LA_DEMANDE)
    "LOG_CATEGORIES": ["Catégorie", "Famille", "Unité compteur", "Facteur de charge", "Puissance type (kW)",
                       "Conso théorique", "Unité conso", "Source conso", "Unité tarif", "Tarif de base (F)",
                       "Coût fixe / jour (F)", "Actif"],
    "LOG_JOURNAL": ["ID_Activite", "Date", "Chantier", "Code_Parc", "Catégorie", "Conducteur", "Statut jour",
                    "Activité", "Compteur début", "Compteur fin", "Unité compteur", "Utilisation", "Heures de marche",
                    "Voyages", "Charge transportée", "Carburant servi (L)", "Conso théorique (L)",
                    "Coût carburant théorique (F)", "Unité tarif", "Quantité facturable", "Tarif (F)",
                    "Montant facturable (F)", "Chantier imputé", "Statut facturation", "N° état", "Difficultés",
                    "Observations", "Alertes", "Source", "Saisi par", "Créé le", "Modifié le"],
    "LOG_ETATS": ["N° état", "Date état", "Chantier imputé", "Période du", "Période au", "Nb prestations",
                  "Montant (F)", "Établi par", "Statut", "Observations", "Créé le"],
    "SORTIES_VEHICULES": ["ID_Sortie", "N° fiche", "Date sortie", "Heure sortie", "Code_Parc", "Immatriculation",
                          "Type", "Chauffeur", "Service", "Objet", "Itinéraire", "Chantier", "Km départ", "Km retour",
                          "Km parcourus", "Km prévus", "Carburant servi (L)", "Carburant estimé (L)", "Date retour",
                          "Heure retour", "Retour déduit", "Écart retour", "Statut", "Responsable sécurité", "Visa parc auto", "Visa logistique",
                          "Visa supply chain", "État retour", "Observations", "Alertes", "Source", "Fichier",
                          "ID_Document", "Saisi par", "Créé le", "Modifié le"],
    "LOG_RAPPORTS": ["ID_Rapport", "Date", "Chantiers", "Compte rendu", "Notes du gestionnaire", "Données",
                     "Établi par", "Créé le", "ID Drive"],
}

PRIORITES = ["Normale", "Urgente", "Critique"]
COLISAGES = ["Unité", "Paire", "Paquet", "Carton", "Boîte", "Sac", "Rouleau", "Barre", "Botte", "Pot", "Bidon", "Fût",
             "m", "ml", "m²", "m³", "kg", "Tonne", "L", "Voyage", "ha", "Jeu", "Lot", "Jour", "Forfait", "F CFA",
             "Feuille"]
HORS_CATALOGUE = "HORS CATALOGUE"
# circuit DA : Émise -> Validée Resp. service -> Validée DG (part aux achats) ; Rejetée à tout niveau
STATUTS = ["Émise", "Validée Resp. service", "Validée DG", "Rejetée"]
DA_EN_ATTENTE = ["Émise", "Validée Resp. service"]
ANCIENS_STATUTS = {"Soumise": "Émise", "Validée": "Validée DG"}  # DA créées avant le circuit à deux niveaux
STATUTS_LIGNE = ["À commander", "Commandée partielle", "Commandée", "Livrée partielle", "Livrée", "Annulée"]
ROLES_ADMIN = {"Admin"}
ROLES = ["Demandeur", "Chef de service", "Acheteur", "Direction", "Admin", "Magasinier", "Logistique", "Pointeur",
         "Conducteur de travaux", "Directeur technique"]
ROLES_VALID_DA = {"Chef de service", "Direction", "Admin"}  # onglet « Validation DA »
ROLES_DG = {"Direction", "Admin"}                            # valident au niveau DG (et peuvent suppléer le chef)
ROLES_ACHATS = {"Acheteur", "Admin"}          # voient l'onglet Achats (DA, TCP, BC, fournisseurs)
ROLES_VALID_BC = {"Direction", "Admin"}       # valident les bons de commande
ROLES_BL = {"Acheteur", "Admin"}              # importent les bons de livraison
ROLES_DA = {"Demandeur", "Chef de service", "Admin"}  # saisissent des DA (assistant IA, DA à l'oral)
CIVILITES = ["M.", "Mme"]
ROLES_STOCK_VUE = {"Admin", "Direction", "Acheteur"}
# module Logistique : gestionnaire logistique (tout), pointeur de chantier (saisie du jour de son chantier),
# direction (compte rendu, tableau de bord)
ROLES_LOG = {"Logistique", "Admin"}
ROLES_LOG_SAISIE = ROLES_LOG | {"Pointeur"}
ROLES_LOG_VUE = ROLES_LOG_SAISIE | {"Direction"}
ROLES_PIECES_EDIT = ROLES_LOG  # pièces administratives : Logistique et Admin modifient, la Direction consulte
TABLES_A_LA_DEMANDE = ("LOG_JOURNAL", "LOG_ETATS", "LOG_RAPPORTS", "SORTIES_VEHICULES", "ESTIMATIONS", "BROUILLONS_DA", "PRIX_VALORISATION",
                       "CORRECTIONS_PRIX")
# suivi des travaux : réservé aux conducteurs de travaux (leur(s) chantier(s)), au directeur technique et aux
# administrateurs (tous les chantiers)
ROLES_TRAVAUX_SAISIE = {"Conducteur de travaux", "Directeur technique", "Admin"}
ROLES_TRAVAUX_VALID = ROLES_TRAVAUX_SAISIE
ROLES_TRAVAUX_VUE = ROLES_TRAVAUX_SAISIE
ROLES_TRAVAUX_TOUS = {"Directeur technique", "Admin"}
ROLES_SC = {"Admin", "Direction"}  # tableau de bord supply chain  # consultent les stocks de tous les magasins
# magasin = chantier (un magasin par chantier) ; le magasinier ne voit que le magasin de son chantier
TYPES_MOUVEMENT = {"Entrée réception": 1, "Entrée": 1, "Entrée transfert": 1, "Stock initial": 1, "Sortie": -1,
                   "Sortie transfert": -1, "Ajustement inventaire": 0}  # 0 : signe porté par la quantité
ZONES_SOURCING = ["Côte d'Ivoire", "Afrique de l'Ouest", "International"]
TYPES_DOCUMENT = ["Bon de livraison", "Devis / proforma", "Facture", "Fiche de stock", "Autre"]

STATUTS_BC = ["Émis", "Validé", "Rejeté", "Annulé"]
STATUTS_CATALOGAGE = ["À analyser", "Intégré", "Rattaché", "Rejeté"]
LIGNE_BC_RETIREE = "Retirée"  # ligne supprimée lors d'une modification du BC (gardée pour la trace)
STATUTS_LIVRAISON = ["Non livré", "Partiel", "Livré"]
STATUTS_TCP = ["Établi", "BC partiel", "BC émis", "Abandonné"]

PARAMETRES_DEFAUT = {  # valeurs initiales, modifiables dans Administration > Paramètres
    "Tarification IA : actualisation des prix (%/an)": "2",
    "Tarification IA : validité d'un prix web (jours)": "30",
    "Nom Société": "PUBLIC WORK CONTRACTOR (PWC)",
    "Adresse": "2 Plateaux Vallon - Rue des Jardins, 26 BP 263 Abidjan 26",
    "Téléphone": "27 22 46 44 41 / 01 40 70 64 06",
    "Email": "info@pwcci.com",
    "Reg. Commerce": "CI-ABJ-2014-B-19296",
    "N° CC": "14 35 841 J",
    "Taux TVA (%)": "18",
    "Prochain N° BC": "5944",
    "Préfixe BC": "BC-",
    "Préfixe TCP": "TCP-",
    "Seuil alerte prix (%)": "15",
    "Catalogage automatique IA": "Oui",
    "Délai traitement DA (jours)": "3",
    "Délai livraison attendu (jours)": "15",
    "Relances livraison : BC de moins de (jours)": "120",
    "Sourcing : recherches web max par article": "3",
    "Sourcing : validité des résultats (jours)": "60",
    "Sourcing : articles max par lancement": "10",
    "Logistique : prix du gasoil (F/L)": "725",
    "Logistique : écart carburant toléré (%)": "20",
    "Logistique : mise à disposition facturée (%)": "0",
    "Logistique : km max par jour": "800",
    "Logistique : heures max par jour": "24",
    "Préfixe état logistique": "EFL-",
    "Logistique : délai d'enlèvement (jours)": "7",
    "Interface : animations": "Oui",  # « Non » coupe les animations (poste ou téléphone trop lent)
    "Pièces : horizon d'alerte (jours)": "60",
    "Pièces : alerte e-mail du lundi": "Oui",
    "Pièces : destinataires supplémentaires": "",  # adresses séparées par des virgules, en plus de Logistique et Admin
    "Familles sans alerte prix": "TRANSPORT & LOGISTIQUE; FRAIS ADMIN. VÉHICULES; RÉPARATIONS & ENTRETIEN ENGINS; "
                                 "LOCATION ENGINS & MATÉRIEL",
}
CONDITIONS_DEFAUT = [
    "30 jours, date dépôt facture",
    "Comptant à la livraison",
    "50% à la commande, solde à la livraison",
    "30 jours fin de mois",
    "60 jours, date de facture",
    "3 semaines, date de facture",
]
