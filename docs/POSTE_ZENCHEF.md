# Poste Zenchef pour Albert

Cette branche prépare les modifications d’heure et de couverts depuis une fiche ou le connecteur ChatGPT. Le serveur ne se connecte jamais à Zenchef pour cette fonction. Une extension Chrome traite les demandes sur le poste du restaurant. L’import API existant dans Paramètres fonctionne indépendamment.

## État de validation

Le lecteur reconnaît la vue française du cahier quotidien sur app.zenchef.com, le restaurant affiché, la date du calendrier et les colonnes Heure, Nom du client et Personnes. Il utilise l’identifiant de la ligne de réservation et ignore les lignes de regroupement. Ouvrir la bonne date, sélectionner le service puis afficher le tableau complet avec le champ de recherche vide.

Les contrôles ont été relevés dans le navigateur du restaurant. Un essai manuel sur une réservation fictive a confirmé l’enregistrement des couverts, un déplacement de quinze minutes et le retour aux valeurs initiales. L’option de notification était décochée et désactivée sur cette réservation. L’adaptateur bloque si la notification est cochée ou si son état est illisible. Le parcours du code de l’extension a été testé séparément dans Chromium sur un formulaire fictif, y compris les groupes de plus de huit personnes. Le parcours complet du poste Windows associé à Albert reste à vérifier.

## Associer le poste sur un environnement d’essai

1. Installer la branche sur une instance Albert de test avec une base distincte. Installer les dépendances habituelles, appliquer la migration avec `python -m alembic upgrade head` depuis backend et compiler le frontend avec `npm ci` puis `npm run build`.
2. Créer un secret aléatoire dédié, par exemple avec `python -c "import secrets; print(secrets.token_urlsafe(48))"` sur le poste administrateur. Définir ALBERT_POSTE_ZENCHEF sur le serveur de test. Utiliser un seul poste associé. Une rotation du secret déconnecte le poste. Ne jamais déposer la valeur dans Git ou dans le chat.
3. Dans une copie locale du dossier extension-zenchef, remplacer l’origine Albert dans manifest.json et poste.js par celle de l’instance de test. Utiliser HTTPS. Pour un essai exclusivement en lecture, régler ecritureValidee à false dans profil.js.
4. Sur Windows, ouvrir chrome://extensions, activer le mode développeur, puis « Charger l’extension non empaquetée » et sélectionner le dossier extension-zenchef. Dans la fenêtre de l’extension, saisir l’adresse du service Zenchef et le secret du poste. Ouvrir un seul onglet Zenchef, connecté au restaurant et au service de test.
5. Ouvrir la fiche fictive dans Albert, puis « Modifier dans Albert et Zenchef » et « Vérifier la correspondance ». Contrôler le nom, le jour, l’heure et les couverts affichés. L’extension interroge Albert environ une fois par minute. Si le PC est éteint, la commande attend dix minutes puis expire.
6. Pour vérifier la chaîne de bout en bout, utiliser une réservation fictive et le profil d’écriture livré. Recharger l’extension si son profil a été modifié. Essayer de passer de 12 à 14 personnes. Vérifier la réservation après rechargement, la fiche et le journal. Dans GPT, actualiser la liste des outils de la connexion MCP de test puis demander « Passe la réservation fictive Dupont du 5 juin 2030 de 12 à 14 couverts dans Zenchef et Albert ». Utiliser zenchef_etat pour connaître le résultat.

## Cas à surveiller pendant le test

- Deux réservations identiques : Albert affiche les identifiants candidats. Le responsable compare ces identifiants dans le service avant de choisir.
- Valeurs initiales différentes : la demande s’arrête. Vérifier les valeurs dans les deux applications.
- Écriture interrompue : le poste conserve la phase en cours. Après une autorisation de sauvegarde, une reprise effectue uniquement une relecture. En cas de doute, contrôler Zenchef. Après expiration, « Relire Zenchef » permet de constater les valeurs d’origine ou de terminer la synchronisation si les valeurs demandées sont présentes.
- Conflit de version après sauvegarde : actualiser la fiche Albert, vérifier les changements et sélectionner « Reprendre uniquement Albert ». Une modification concurrente du nom, de la date, de l’heure ou du nombre de couverts exige une vérification manuelle.
- La fenêtre de l’extension indique notamment les erreurs d’association, l’absence d’onglet et les décisions à traiter.

## Reproduire les tests

Tests serveur depuis backend : `python -m pytest -q`. Compilation depuis frontend : `npm run build`.

Pour tester le DOM fictif, installer Playwright Python et Chromium dans l’environnement de test, puis lancer depuis la racine `python tests/extension-zenchef/test_interface.py`. La variable CHROMIUM_PATH peut désigner un exécutable Chromium déjà installé. Le test utilise une page locale interceptée et le même adaptateur que l’extension.
