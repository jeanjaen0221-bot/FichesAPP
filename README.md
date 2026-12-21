# Restaurant Albert — version 2

Nouvelle version de l'outil, **séparée de l'ancienne** (dépôt `jeanjaen0221-bot/app-cuisine22`, qui reste en service tant que la v2 n'est pas mise en production).
Cahier des charges : [`docs/REFONTE_ANALYSE.md`](docs/REFONTE_ANALYSE.md) et [`docs/REGLES_CHATGPT.md`](docs/REGLES_CHATGPT.md).

## Ce que fait la v2

Parcours : **Client → Fiche → Devis TVA comprise → transmis à la compta** (qui l'envoie au client) **→ événement → Bon pour facturation → transmis à la compta** (qui facture).

| Écran | Rôle |
|---|---|
| Tableau de bord | Fiches des 7 jours, fiches à compléter, devis à mettre à jour, devis sans réponse, bons à faire, prix manquants |
| Fiches | Liste par jour (filtres espace salle / City / Rooftop, statut), formulaire, PDF salle / cuisine / complet, PDF du jour |
| Clients | Une fiche par client, réutilisée ; détection des doublons (« Dupont SA » = « dupont s.a. ») ; contrôle du n° TVA belge |
| Devis | Calculé depuis la fiche aux prix du menu Prix ; brouillon → validé → transmis → envoyé → accepté / refusé ; nouvelle version si le client change d'avis |
| Bons pour facturation | Couverts réels, extras, écart avec le devis ; transmis à la compta, marqué « facturé » |
| Espace compta | « À envoyer », « En attente de réponse », « À facturer », historique (rôle `compta`) |
| Carte | Entrées, plats, desserts et suppléments avec leur prix TVA comprise : modifier, retirer de la carte (les fiches et devis le gardent), supprimer s'il n'a jamais servi ; « Ajouter une liste ou changer de carte » : coller la carte (ou lire un PDF, texte, CSV), aperçu ligne par ligne, et retirer les produits absents de la nouvelle carte |
| Prix | Formules, coupes et privatisations, TVA comprise, avec le filtre « Prix manquants » (toute la carte comprise) et un compteur rouge |
| Formules | Formules repas et boissons : ce qu'on choisit sur une fiche ; le prix vient du menu Prix |
| Salle | Plan de base (tables, zones, réglages) et plan de chaque service : fiches du jour + PDF de réservations, placement automatique ou à la main, PDF du service et PDF annoté ; la table apparaît sur la fiche |
| Plaintes | Rapport rattaché au client et à la fiche, gravité, brouillon (ChatGPT) → ouverte → traitée, PDF |
| Notes | Post-it de l'équipe sur le tableau de bord (auteur, épinglage) |
| Achats | **Inventaire** : stock réel par boisson et par emplacement (Grand bar, Réserve Cota, Réserve niveau -4, Réserve boissons, Frigo salle), import d'inventaire avec aperçu (CSV, PDF, JSON, texte), historique, export PDF/CSV, alertes sous le minimum ; boissons (stock min/max, unité de stock, colisage), fournisseurs et prix d'achat, réassort → un bon de commande par fournisseur, PDF/CSV, suivi envoyé → reçu ; import d'une carte (texte, CSV, PDF) |
| ChatGPT | Adresse du connecteur, connexions actives, bouton « Couper » |
| Journal | Qui a fait quoi, sur le site ou par ChatGPT (admin) |
| Utilisateurs / Paramètres | Rôles admin / équipe / compta, droits « prix » et « chatgpt » ; coordonnées du restaurant, validité des devis ; allergènes ajoutés (avec icône) ; synchronisation Zenchef ; liaison Gmail |

Décisions appliquées : pas de facture dans l'outil, la compta envoie elle-même, **tous les prix TVA comprise**, ni remise ni acompte,
trois privatisations (Semi-privatisation, Privatisation complète, Privatisation City 600 €), City est un espace à part,
Sharing et Brunch sans plats listés, « À la carte » = prix de chaque plat.

Catalogue de départ (créé au premier démarrage, jamais écrasé ensuite) : 1 service 28 €, 2 services 32 €, 3 services 40 €,
Sharing 32 €, Brunch 36 €, formule avec alcool 20 €, sans alcool 10 €, coupe de cava 6 €, coupe de champagne 11 €,
Privatisation City 600 €. **À compléter dans le menu Prix** : planche apéro (prix TVA comprise), semi-privatisation,
privatisation complète, et le prix de chaque plat de la carte pour « À la carte ».

## Organisation du code

```
restaurant-albert-v2/
├── backend/
│   ├── albert/
│   │   ├── domain/      règles pures : saisies tolérantes, règles des fiches, calcul des devis (testées)
│   │   ├── services/    clients, fiches, devis, bons, catalogue, comptes — avec journal et contrôles d'accès
│   │   ├── api/         API du site (/api), session en cookie HttpOnly, en-tête anti-CSRF X-Albert
│   │   ├── mcp/         connecteur ChatGPT (/mcp) : OAuth en base, droits par connexion, consignes
│   │   ├── pdf/         fiche salle/cuisine, devis, bon (texte échappé)
│   │   ├── salle/       plan de salle : géométrie, placement automatique, PDF (repris de l'ancienne version)
│   │   ├── reprise.py   reprise des données de l'ancienne version
│   │   └── main.py
│   ├── alembic/         migrations de la base (alembic upgrade head)
│   └── tests/           79 tests : règles, parcours complet, droits, ChatGPT de bout en bout
├── frontend/            site React (Vite, TypeScript)
└── Dockerfile
```

Les **mêmes services** servent le site et ChatGPT : une règle n'existe qu'à un seul endroit.

## Lancer en local

```bash
# Serveur
cd backend
pip install -r requirements-dev.txt
export SECRET_KEY=dev-un-secret-long-pour-le-developpement DATABASE_URL=sqlite:///./albert_v2.db COOKIE_SECURE=0
alembic upgrade head
uvicorn albert.main:app --reload --port 8000

# Site (autre terminal) : http://localhost:5173
cd frontend
npm install
npm run dev
```

Au premier accès, le site demande de créer le compte administrateur.

Tests : `cd backend && python -m pytest` · Vérification du site : `cd frontend && npm run build`.

## Mettre en production (Railway)

1. Créer un **nouveau service** (et une **nouvelle base PostgreSQL**) : ne pas réutiliser ceux de l'ancienne version.
2. Dossier racine du service : la racine du dépôt (le `Dockerfile` s'y trouve).
3. Variables : voir [`.env.example`](./.env.example) — `APP_ENV=production`, `DATABASE_URL`, `SECRET_KEY`,
   `PUBLIC_BASE_URL` (adresse https du service).
4. Au démarrage, le conteneur applique les migrations puis lance le serveur. Un seul processus.

## Connecter ChatGPT

1. Dans **Utilisateurs**, donner le droit « Connecter ChatGPT » au compte concerné (les admins l'ont déjà).
2. Dans ChatGPT, ajouter un connecteur personnalisé (serveur MCP distant) avec l'adresse `https://<votre-domaine>/mcp`,
   authentification OAuth.
3. ChatGPT ouvre la page de connexion du restaurant : se connecter et cocher les droits accordés
   (`lecture`, `fiches:ecrire`, `devis:preparer`, `plaintes:preparer`, `achats:preparer`, `stock:ecrire`, `gmail:lire`).
   Les droits demandés par ChatGPT sont pré-cochés ; les autres (par ex. un droit ajouté depuis, comme
   `stock:ecrire`) sont proposés décochés et ne sont accordés que si on les coche.
   Une connexion existante se gère dans **ChatGPT › Connexions › Modifier les droits** : retirer un droit est immédiat ;
   en ajouter un demande le mot de passe du propriétaire de la connexion (un administrateur peut seulement en retirer).
   Les droits de la connexion s'appliquent aussitôt aux jetons déjà émis et sont conservés au renouvellement.
4. Les consignes données à ChatGPT sont dans `backend/albert/mcp/consignes.txt` (envoyées automatiquement par le connecteur).

ChatGPT ne peut **jamais** : valider ou transmettre un devis ou un bon, toucher aux prix ou aux formules, supprimer quoi que ce soit,
passer une fiche en « réalisée » ou la confirmer sans preuve (il peut confirmer avec preuve, finaliser après validation
et rouvrir une fiche finale ; l'annulation se fait en deux temps, avec confirmation), écrire au client. Ces refus sont appliqués
par le serveur, pas seulement par les consignes. Chaque action de ChatGPT apparaît dans le journal et l'historique de la fiche.

## Reprendre les données de l'ancienne version

Le script lit l'ancienne base (sans jamais la modifier) et remplit la v2 : comptes (mêmes mots de passe), allergènes
ajoutés dans les Paramètres (avec leur icône), liaison de la boîte Gmail (à condition de garder les mêmes
`GMAIL_CLIENT_ID` / `GMAIL_CLIENT_SECRET` que l'ancienne version), plats et
suppléments (dans le menu Prix, prix à compléter), clients (avec les coordonnées de facturation), fiches (lignes,
allergènes, formules, notes, Rooftop), plaintes, notes, boissons, fournisseurs, prix d'achat, bons de commande, plan de
salle. Il se relance sans créer de doublon.

```bash
cd backend
export DATABASE_URL=<base v2> SECRET_KEY=<secret v2>
alembic upgrade head
python -m albert.reprise --source <adresse de l'ancienne base>            # essai : affiche le rapport, n'écrit rien
python -m albert.reprise --source <adresse de l'ancienne base> --ecrire   # reprise réelle
```

Le rapport liste ce qui est à vérifier (n° TVA illisible, formule inconnue, réservation sans heure…).
