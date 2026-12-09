# Poste Zenchef pour Albert

Cette branche prépare les modifications d’heure et de couverts depuis une fiche ou le connecteur ChatGPT. Le serveur ne se connecte jamais à Zenchef pour cette fonction. Une extension Chrome traite les demandes sur le poste du restaurant. L’import API existant dans Paramètres fonctionne indépendamment.

## État de validation

Le profil livré dans `extension-zenchef/profil.js` est vide. Avant de le remplir, recueillir sur une réservation **fictive** le HTML anonymisé de la liste complète d’un service et de l’éditeur ouvert, avec le domaine de l’application, le nom du restaurant, le jour, l’identifiant visible de la réservation, le nom, l’heure, les couverts et les boutons. Inclure aussi l’écran de décision si un changement d’heure propose une notification. Les sélecteurs du test sont réservés au simulateur.

L’adaptateur cherche dans le service ouvert sur le poste. Le premier essai exige la bonne date affichée. Un changement automatique de service ou une recherche dans une liste paginée nécessitera l’adaptation au composant Zenchef effectivement utilisé. Si les identifiants ne sont pas affichés, relever un lien visible et stable et adapter la lecture de l’identifiant avant tout essai. Ne pas paramétrer une indexation par position dans la liste.

Le contrat du profil comprend les sélecteurs restaurant, jour, ligne, ouvrir, editeur, decision et enregistrer, le nom exact nomRestaurant et deux groupes de champs liste et formulaire (id, nom, date, heure, couverts). Les sélecteurs de la liste sont relatifs à la ligne, ceux du formulaire relatifs à l’éditeur. Les dates prises en charge sont AAAA-MM-JJ et JJ/MM/AAAA. Les heures sont locales au service de Bruxelles, au format HH:MM. Le bouton d’enregistrement doit avoir été vérifié sur une réservation fictive, y compris les conséquences éventuelles sur les notifications. Conserver ecritureValidee à false jusqu’à cette validation.

## Associer le poste sur un environnement d’essai

1. Installer la branche sur une instance Albert de test avec une base distincte. Installer les dépendances habituelles, appliquer la migration avec `python -m alembic upgrade head` depuis backend et compiler le frontend avec `npm ci` puis `npm run build`.
2. Créer un secret aléatoire dédié, par exemple avec `python -c "import secrets; print(secrets.token_urlsafe(48))"` sur le poste administrateur. Définir ALBERT_POSTE_ZENCHEF sur le serveur de test. Utiliser un seul poste associé. Une rotation du secret déconnecte le poste. Ne jamais déposer la valeur dans Git ou dans le chat.
3. Dans une copie locale du dossier extension-zenchef, remplacer l’origine Albert dans manifest.json et poste.js par celle de l’instance de test. Utiliser HTTPS. Compléter le profil vérifié avec ecritureValidee à false.
4. Sur Windows, ouvrir chrome://extensions, activer le mode développeur, puis « Charger l’extension non empaquetée » et sélectionner le dossier extension-zenchef. Dans la fenêtre de l’extension, saisir l’adresse du service Zenchef et le secret du poste. Ouvrir un seul onglet Zenchef, connecté au restaurant et au service de test.
5. Ouvrir la fiche fictive dans Albert, puis « Modifier dans Albert et Zenchef » et « Vérifier la correspondance ». Contrôler le nom, le jour, l’heure et les couverts affichés. L’extension interroge Albert environ une fois par minute. Si le PC est éteint, la commande attend dix minutes puis expire.
6. Sur un environnement de réservation de test, vérifier le formulaire et les notifications, activer ecritureValidee et recharger l’extension. Essayer de passer de 12 à 14 personnes. Vérifier la réservation après rechargement, la fiche et le journal. Dans GPT, actualiser la liste des outils de la connexion MCP de test puis demander « Passe la réservation fictive Dupont du 5 juin 2030 de 12 à 14 couverts dans Zenchef et Albert ». Utiliser zenchef_etat pour connaître le résultat.

## Cas à surveiller pendant le test

- Deux réservations identiques : Albert affiche les identifiants candidats. Le responsable compare ces identifiants dans le service avant de choisir.
- Valeurs initiales différentes : la demande s’arrête. Vérifier les valeurs dans les deux applications.
- Écriture interrompue : le poste conserve la phase en cours. Après une autorisation de sauvegarde, une reprise effectue uniquement une relecture. En cas de doute, contrôler Zenchef. Après expiration, « Relire Zenchef » permet de constater les valeurs d’origine ou de terminer la synchronisation si les valeurs demandées sont présentes.
- Conflit de version après sauvegarde : actualiser la fiche Albert, vérifier les changements et sélectionner « Reprendre uniquement Albert ». Une modification concurrente du nom, de la date, de l’heure ou du nombre de couverts exige une vérification manuelle.
- La fenêtre de l’extension indique notamment les erreurs d’association, l’absence d’onglet et les décisions à traiter.

## Reproduire les tests

Tests serveur depuis backend : `python -m pytest -q`. Compilation depuis frontend : `npm run build`.

Pour tester le DOM fictif, installer Playwright Python et Chromium dans l’environnement de test, puis lancer depuis la racine `python tests/extension-zenchef/test_interface.py`. La variable CHROMIUM_PATH peut désigner un exécutable Chromium déjà installé. Le test utilise une page locale interceptée et le même adaptateur que l’extension.
