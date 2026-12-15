# Après — Un SAV sans dossiers perdus

Deux commandes indépendantes, à lancer depuis le dossier de `run.py`. Elles ne démarrent ni Sellbird, ni ses agents, ni un serveur. Le dossier de prospection est **privé** : ne pas le transmettre à une boutique. Pour une installation client, isoler les sept fichiers du relevé (`config.py`, `mock_recette.py`, `shopify_client.py`, `rules_engine.py`, `exporters.py`, `excel_sav.py`, `run.py`) et la configuration de cette seule boutique.

## Windows PowerShell · Python 3.11 ou plus récent

Fermer les classeurs dans Excel. Ouvrir PowerShell dans le dossier extrait, pas dans l’archive ZIP. La commande `Path` ci-dessous privilégie l’environnement virtuel pour cette fenêtre uniquement, sans modifier la politique d’exécution de Windows.

```powershell
python --version
python -m venv .venv
$env:Path = "$PWD\.venv\Scripts;$env:Path"
python -m pip install -r .\requirements-sav.txt
if (-not (Test-Path .\.env)) { Copy-Item .\.env.example .\.env }
python run.py --mode demo
python prepare_outreach.py
```

Si Windows propose le lanceur `py` plutôt que `python`, utiliser `py -3 --version` puis `py -3 -m venv .venv` pour les deux premières lignes. Dans une nouvelle fenêtre, refaire seulement la ligne `$env:Path` avant les commandes Python. Les trois dépendances directes sont `httpx`, `python-dotenv` et `openpyxl`. Aucune clé n’est nécessaire pour ces deux commandes.

## Recette du 29 décembre 2026 à 10 h, heure française

`demo` utilise des données fictives et une horloge fixe. Ce mode n’ouvre ni boutique, ni export de tickets réel, ni webhook. Avec les seuils fournis, le terminal doit indiquer **5/5** et le fichier `data/sav/demo/releve_sav_20261229_1000.csv` contient quatre lignes de données :

| Commande | Cas | Résultat |
| --- | --- | --- |
| #1054 · Bonnet | Payée, en préparation depuis 72 h | Non expédiée |
| #1051 · Sac | 96 h depuis l’expédition sans numéro | Suivi absent |
| #1048 · Pull | 96 h sans scan, 3 demandes | Suivi sans mouvement |
| #1042 · Écharpe | Retour ouvert il y a 8 jours | Retour ouvert |
| #1058 · Chemise | Scan le matin même | Sans alerte, absente du CSV |

**Ouvrir le fichier `.xlsx` pour le présenter dans Excel.** Il est généré à côté du CSV avec les accents, les filtres et le texte sur plusieurs lignes. Depuis l’invite de commandes Windows dans le dossier du pack :

```cmd
start "" "data\sav\demo\releve_sav_20261229_1000.xlsx"
```

Avec une première version du pack déjà installée, placer le fichier `excel_sav.py` à côté de `run.py`, puis lancer `.venv\Scripts\python.exe excel_sav.py` pour convertir la démo existante, sans nouvelle installation.

Si l’ouverture directe du CSV affiche `RelevÃ©`, fermer **sans enregistrer**. Pour lire le CSV lui-même, partir d’un classeur vide, choisir **Données → À partir du texte** (ou **À partir d’un fichier texte/CSV**), sélectionner **65001 : Unicode (UTF-8)**, le séparateur `;` et la colonne **Commande** en texte. Vérifier la date du relevé. Regrouper les lignes d’une même référence. Le nombre de demandes est répété sur chaque alerte : **ne pas additionner cette colonne**. `Non fourni` n’est pas zéro. Les textes sont des brouillons : vérifier les faits, la dernière réponse et faire valider chaque action par une personne habilitée. Conserver les décisions dans le SAV habituel.

## Prospection privée · lundi 14 décembre 2026

Le script utilise le classeur du 13 décembre `data/sav/Apres-Prospection.xlsx` ou, à défaut, le même fichier à côté de `prepare_outreach.py`. Pour le choisir ailleurs : `python prepare_outreach.py --source "$HOME\Downloads\Apres-Prospection.xlsx"`.

- La copie `Apres-Prospection-Pret.xlsx` est créée à côté de l’original. Une nouvelle exécution **remplace la copie**, pas la source : enregistrer ailleurs toute modification manuelle de la copie.
- `Brouillons` conserve la colonne D d’origine ; G contient les 30 premiers messages sans prix, H les 20 notes de moins de 300 caractères. Une note vide signifie qu’aucun profil n’est fourni.
- `Priorite_Lundi` est une **liste de revue**, pas un calendrier d’envoi. Les 15 dossiers gardent leur ordre. Un profil peut être un autre relais que le décideur ; ne pas attribuer une boîte partagée à une personne. Les liens viennent du classeur, aucune adresse n’est déduite. Les exclusions connues sont reportées par identifiant pour cette édition uniquement.
- **STOP : aucun contact, quel que soit le canal.** Ne pas utiliser les boîtes SAV ou boutique. Avant tout autre contact, revalider la source, le poste, le canal professionnel, les oppositions, les doublons et la délivrabilité ; ajouter identité, signature et information sur les données. Aucun brouillon externe, envoi ou changement de campagne n’est effectué par ce script.

## Lecture Shopify · uniquement après accord écrit de la boutique

Convenir du périmètre, du fuseau, des accès, des rôles RGPD, de l’hébergement, des destinataires, de la conservation, de la suppression et de la révocation. Utiliser un dossier privé distinct par boutique. Ne jamais mettre de jeton dans les commandes, dans Git ou dans un message. Injecter les secrets par un gestionnaire de secrets. Les variables d’environnement priment sur `.env`, et `--mode` prime sur `MODE` (défaut `demo`).

1. Définir `SHOPIFY_SHOP_DOMAIN` (hôte de la boutique en `.myshopify.com`, sans protocole ni chemin), `SHOPIFY_ACCESS_TOKEN` (strictement `read_orders`, `read_returns`) et `LOOKBACK_DAYS` (1 à 60). Le contrôle des autorisations précède la lecture des commandes.
2. Les seuils sont calendaires, **inclus**. `THRESHOLD_UNFULFILLED_HOURS=48` depuis la création d’une commande payée non expédiée, sauf tags entiers `EXCLUDED_TAGS=precommande,preorder` (casse et accents ignorés). `THRESHOLD_MISSING_TRACKING_HOURS=72` depuis l’expédition Shopify sans numéro. `THRESHOLD_STALLED_TRACKING_HOURS=72` depuis le dernier événement logistique d’un envoi suivi, ou son expédition si aucun scan ne remonte. Une mise à jour administrative ne relance pas le compteur. `THRESHOLD_OPEN_RETURN_DAYS=5` depuis la création d’un retour demandé ou ouvert, non clôturé et sans remboursement associé ; jamais depuis sa réception.
3. En complément du relevé privé, choisir **au plus un** outil : `TICKETS_CSV_PATH` vers un export de comptes agrégés, ou `SLACK_WEBHOOK_URL` pour l’heure et les quatre compteurs d’alertes uniquement. Les laisser vides pour le CSV seul. Les chemins relatifs sont résolus à côté de `.env`.
4. Exécuter `python run.py --mode live`. Le relevé complet est écrit dans `data/sav/live/releve_sav_YYYYMMDD_HHMM.csv`, à l’heure locale de l’ordinateur. Par défaut aucune copie Excel des données réelles n’est conservée. Si une copie privée est autorisée, utiliser `python run.py --mode live --excel` : le fichier `.xlsx` est soumis aux mêmes restrictions que le CSV. Fermer le classeur avant une nouvelle exécution. Ne pas lancer plusieurs lectures simultanément. En cas d’échec de lecture, pas de nouveau fichier ni de notification ; une notification en échec n’efface pas le fichier déjà produit. Contrôler le code de sortie `$LASTEXITCODE` (0 : succès).

Le fichier de comptes est en UTF-8, une ligne par référence exacte, sans autre colonne. Exemple fictif :

```csv
commande;demandes
#1048;3
#1051;0
```

Admin `2026-01` : `GET /admin/api/2026-01/orders.json?status=any&limit=250` avec fenêtre temporelle et sélection de champs ; pagination `Link`. Les opérations GraphQL complémentaires sont des requêtes de lecture fixes (transport HTTP POST, aucune mutation). Elles servent à lire uniquement les articles physiques, les expéditions, les événements et les retours utiles sans demander les objets REST imbriqués complets. Les tests, annulations, commandes intégralement remboursées, paiements annulés et commandes non physiques sont exclus. Les titres d’articles sont ceux des lignes physiques de la commande. Les références de suivi ne sont pas exportées.

La couverture dépend de ce qui remonte dans Shopify : pas de suivi direct chez le transporteur, de portail non synchronisé, de tickets bruts ni d’historique étendu. Un silence ne prouve ni perte ni réception. Aucune donnée n’est envoyée à un modèle d’IA. Aucun e-mail, remboursement, avoir ou annulation automatique. Avant exploitation, vérifier l’accès et les cas sur une boutique de test autorisée.
