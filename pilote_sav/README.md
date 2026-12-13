# Après · SAV sans dossiers perdus

Trois usages séparés dans ce **checkout**, sans modifier le logiciel ni le tableau de bord Sellbird. Ce module de projet n’est pas livré dans la roue Python de Sellbird.

| Usage | Entrée | Sortie |
|---|---|---|
| Présentation à une marque | `pilote_sav.web` | Page, film de 60 s, simulation fictive et demandes d’échange sur consentement |
| Travail du SAV | `pilote_sav.releve` | Tableau CSV privé, avec compteurs du SAV **ou** notification interne des totaux |
| Prospection du prestataire | `pilote_sav.prospection` | Fiches sourcées et messages en pause dans un espace Sellbird dédié |

**Ne jamais servir la racine du dépôt, le dossier `data/`, les fichiers de configuration ou le tableau de bord Sellbird comme site public.** Aucun appel à un modèle d’IA. Les identifiants de boutique ne sont pas nécessaires pour la présentation ou la prospection. Ne pas lancer les agents Sellbird sur les données des commandes.

## Présenter en une minute

Depuis la racine du dépôt, avec Python 3.11 ou supérieur :

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install -e '.[dev]'
python -m uvicorn pilote_sav.web:app --host 0.0.0.0 --port 8000 --no-access-log
```

Ouvrir le port 8000. Le film se trouve aussi dans `pilote_sav/static/demo.mp4`. Le serveur ne requiert pas de clé. Seuls les fichiers de présentation, les polices, `GET /api/demo` et `POST /api/demandes` sont exposés. En hébergement, exécuter la présentation sous un compte isolé avec son propre dossier `SELLBIRD_HOME`, sans accès aux données du prestataire ni aux secrets d’une boutique.

1. **Avant** : retrouver les trois messages de la commande fictive `#1048`, sa référence Shopify et le dernier scan du transporteur.
2. **Après** : sur cinq commandes, quatre dossiers à vérifier. `#1058` suit son cours. `#1051` n’a pas de suivi, `#1048` n’a pas bougé, `#1042` a un retour ouvert, `#1054` n’est pas expédiée.
3. Dans **Régler les seuils**, passer le départ de 48 à 96 heures : `#1054` sort des alertes. Les demandes répétées restent visibles même si aucune règle logistique ne s’applique.
4. Modifier le brouillon, traiter puis rouvrir un dossier. Ces changements restent dans l’onglet et ne sont pas envoyés au serveur. Le bouton de réinitialisation revient au 29 décembre 2026, 10 h en France métropolitaine.

Le formulaire d’échange demande un accord explicite. `python -m pilote_sav.demandes` affiche le registre local privé (`data/sav/demandes.db` sous `SELLBIRD_HOME`, sinon dans ce checkout). Déduplication par e-mail ; suppression des entrées de plus de 30 jours au prochain accès. Aucune inscription dans Sellbird, aucun envoi, aucune réservation. **Avant toute publication réelle**, renseigner l’identité du responsable, les mentions et moyens d’exercice des droits, définir l’hébergement, la protection anti-abus, les accès, la rétention et la suppression effective. Une prévisualisation n’est pas un hébergement de production.

## Produire le relevé privé

```sh
python -m pilote_sav.releve --exemple
```

L’exemple écrit `data/sav/exemple.csv` avec quatre alertes, sans aucun appel externe. Le mode `--exemple` refuse `--tickets` et `--slack`.

Pour une boutique **après accord, cadrage et validation des accès**, utiliser un environnement privé distinct par client. Autoriser la seule lecture des commandes et des retours (`read_orders`, `read_returns`), pas d’écriture. Injecter le jeton de la boutique dans `SAV_SHOPIFY_TOKEN` via un gestionnaire de secrets, jamais dans l’URL, la page, Git ou les instructions données à un agent. Les exemples suivants requièrent des accès réels, ils ne font pas partie de la démo :

```sh
# Choix 1 : un fichier de comptages issu de l’outil de l’équipe
python -m pilote_sav.releve --boutique nom.myshopify.com \
  --tickets /chemin/prive/compteurs.csv --expedition 48 --suivi 72 --retour 5

# Choix 2 : un résumé des totaux dans le canal interne autorisé
# Injecter également SAV_SLACK_WEBHOOK dans cet environnement privé.
python -m pilote_sav.releve --boutique nom.myshopify.com --slack
```

L’export d’entrée doit être agrégé par **référence exacte de commande**, UTF-8, séparateur `;`, sans nom, adresse, pièce jointe, contenu d’e-mail ni autre colonne :

```csv
commande;demandes
#1048;3
#1051;1
```

- Le relevé s’exécute **à la demande**. Si une fréquence a été convenue, planifier cette commande sur l’infrastructure du client, sans appels concurrents, avec supervision des échecs. Aucun minuteur n’est activé ici. Un succès sans alerte ne produit pas de notification Slack.
- Le fichier de travail `data/sav/<boutique>.csv` est remplacé uniquement après un relevé complet. Une erreur de notification n’annule pas la publication du CSV. Vérifier le code retour et la date de lecture ; ne pas confondre le précédent relevé avec un nouveau succès. Le CSV est un instantané : garder les décisions et les affectations dans l’outil de l’équipe, pas dans ce fichier remplacé.
- Une ligne par exception, potentiellement plusieurs pour une commande. Le nombre de demandes est par commande, **pas** à sommer ligne par ligne. Sans compteur fourni, il est inconnu. Les références sans correspondance ne sont pas rapprochées par approximation. Ne jamais transférer le relevé vers un outil non autorisé.
- Shopify Admin GraphQL `2026-10` : requête de lecture fixe, pagination par date de création sur 60 jours. Aucune donnée de profil, de paiement détaillé, d’adresse, de note ou de texte de ticket demandée. Les références restent des données à protéger. Les numéros et URL de suivi servent uniquement à tester leur présence et ne sont pas exportés. Les commandes tests, annulées, intégralement remboursées, sans expédition ou au paiement annulé ne sont pas traitées.
- Délais **calendaires**, seuil inclus : âge d’une commande `UNFULFILLED`, temps depuis la création de l’envoi sans suivi ou son dernier événement, âge d’un retour `OPEN` ou `REQUESTED`. Vérifier les précommandes et jours de fermeture. Le moteur ne déduit pas la date de dépôt, n’enquête pas auprès du transporteur et n’interroge pas un portail de retour externe. Plus de dix retours sur une commande interrompt la lecture plutôt que de publier un relevé partiel.
- **Recette avant utilisation opérationnelle** : tester le jeton, les statuts réellement remontés, la concordance des références, les doublons et exclusions, la charge et les faux positifs. Le code est testé sur réponses simulées ; pas de boutique connectée ni de résultat garanti. Convenir des droits, de la confidentialité, du traitement des données, de la durée de conservation et de la révocation des accès. Toute réponse ou action sensible nécessite un humain.

## Préparer des pistes dans Sellbird sans envoi

L’importeur prend un tableau JSON privé revu manuellement, il **ne lance ni recherche payante, ni vérification d’e-mail, ni campagne active**. Les sources peuvent être données en URL ou sous forme de référence Markdown numérotée. `marque.example.json` montre le format avec une marque fictive. L’identité de l’expéditeur est délibérément vide dans `campagne.yaml`.

Pour **un nouvel espace isolé**, sans remplacer une configuration existante :

```sh
export SELLBIRD_HOME="$PWD/data/sav/espace-prive"
mkdir -p -m 700 "$SELLBIRD_HOME/pilote_sav"
cp -n pilote_sav/campagne.yaml "$SELLBIRD_HOME/sellbird.local.yaml"
cp -n pilote_sav/regles.md "$SELLBIRD_HOME/pilote_sav/regles.md"
sellbird sending pause
sellbird sending status
# Utiliser un fichier privé, jamais les commandes d’une boutique.
python -m pilote_sav.prospection /chemin/prive/marques.json
sellbird companies --out "$SELLBIRD_HOME/registre.csv"
```

L’import exige la pause manuelle, les canaux e-mail et LinkedIn désactivés et l’approbation obligatoire. Les entreprises, adresses déjà connues et exclusions sont ignorées. Un nouvel import ne met pas à jour les anciens brouillons. Les signaux non confirmés ne sont pas activés. Un nom dans une source est un **interlocuteur à confirmer**, pas le titulaire d’une boîte partagée. Les adresses SAV et boutique sont des références exclues (`lost` sur la boîte seulement, aucun destinataire lié à la campagne). Les autres restent non vérifiées ; rien n’est placé dans l’Outbox.

Avant tout contact : confirmer le rôle et le canal professionnel pertinent, la plateforme, la source récente du détail, les oppositions et la délivrabilité. Compléter identité, coordonnées du prestataire, signature et information sur les données. Relire et autoriser chaque message séparément. Ne jamais solliciter via une adresse dédiée aux consommateurs, au SAV ou à la confidentialité. Respecter les demandes d’opposition dans Sellbird. Les noms, les coordonnées, les liens d’entreprises et les exports restent hors Git et hors de la démo.

**Appel de dix minutes** : nombre de demandes par jour, dossiers rapprochés à la main, minutes par dossier, outil et personne qui valide. Arrêter si le volume est faible ou si tout est déjà couvert. Montrer un cas fictif puis proposer un devis écrit : 1 500 € de prix pilote à valider avec le régime fiscal applicable, 750 € à la signature et 750 € à la livraison, installation en 3 à 5 jours après cadrage, acompte et accès. Mesurer la charge avant/après ; ne pas promettre de résultat commercial.

## Tests

```sh
python -m pytest -q tests/test_pilote_sav.py
```

Tests en répertoires temporaires : règles, GraphQL simulé, confidentialité, relevé atomique, formulaire, import et état des envois. Pour la suite du dépôt, utiliser un checkout sans le `sellbird.local.yaml` spécifique au vendeur : certains tests du tableau de bord supposent que le modèle par défaut contient déjà une adresse expéditrice.
