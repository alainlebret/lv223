<!--
LV-223 (Colonization) multi-agent simulation

Copyright (c) 2019–2026 Alain Lebret (ENSICAEN)

SPDX-License-Identifier: MIT
-->

# Le protocole réseau du serveur de la planète

Ce document décrit les messages échangés entre le serveur de la planète
(`planet`) et ses deux clients, la colonie (`colony`) et l'interface graphique
(`planet-gui`), tels que le serveur les met en œuvre aujourd'hui. Il sert de
référence à quiconque écrit un client dans un autre langage, ou un autre
serveur.

Il décrit ce qui circule sur le réseau : les connexions, la délimitation des
messages, les messages eux-mêmes et le cycle des tours. Les classes de la
colonie qui construisent ces messages sont décrites dans
[Flux de communication dans le module `colony`](detailed-communication-flow-fr.md).

Chaque règle indique le code dont elle provient. Les exemples des sections 2.3
à 2.5 ont été vérifiés sur le serveur en fonctionnement, et le script
`scripts/protocol_smoke_test.py` vérifie automatiquement les principaux d'entre
eux dans l'intégration continue du dépôt. La section
[Anomalies connues](#8-anomalies-connues) recense les comportements qui ne
sont probablement pas voulus ; ils y sont décrits tels qu'ils sont, et non tels
qu'ils devraient être.

## 1. Vue d'ensemble

- Un serveur et deux clients communiquent par TCP. Le serveur écoute sur le
  port indiqué dans `simulation_config.json` (clé `"port"`, 12345 par défaut ;
  `Config.DEFAULT_PORT`).
- Chaque client ouvre une seule connexion TCP et annonce son rôle dans sa
  première ligne : `COLONY_CLIENT` ou `GUI_CLIENT` (`ClientType`). Toute autre
  première ligne entraîne la fermeture de la connexion
  (`PlanetServer.handleClient`).
- Les deux connexions ne délimitent pas leurs messages de la même façon :

| Connexion | Du client vers le serveur | Du serveur vers le client |
|---|---|---|
| colonie | une requête JSON par ligne | une réponse JSON par ligne |
| interface graphique | des lignes `ACK` | des trames binaires : une longueur, puis un instantané JSON |

Tous les textes sont encodés en UTF-8, et une ligne se termine par `\n`.

```mermaid
sequenceDiagram
    participant C as colonie
    participant S as serveur de la planète
    participant G as interface graphique
    G->>S: GUI_CLIENT
    C->>S: COLONY_CLIENT
    loop chaque jour
        S-->>G: instantané (longueur + JSON)
        C->>S: requête d'action (ligne JSON)
        S-->>C: réponse (ligne JSON)
        C->>S: {"action": "endOfTurn"}
        S-->>C: {"status":"success","action":"endOfTurn"}
        Note over S: tour suivant, après turnDelayMilliseconds
    end
```

## 2. La connexion de la colonie

### 2.1 Délimitation des messages

La colonie envoie une requête par ligne et lit une réponse par ligne
(`PlanetServer.handleColonyClient`, `PlanetServerConnection.sendRequest`). Les
échanges sont strictement séquentiels : le serveur répond à chaque requête
avant de lire la suivante. Une requête doit donc tenir sur une seule ligne,
c'est-à-dire être un texte JSON sans retour à la ligne.

### 2.2 Requêtes

```json
{
  "action": "scan",
  "robotId": "cartographer-1",
  "robotType": "Cartographer",
  "parameters": { "x": 12, "y": 7, "newX": 13, "newY": 7, "units": 0 }
}
```

| Champ | Type | Signification |
|---|---|---|
| `action` | chaîne | `scan`, `move`, `cultivate`, `harvest`, `pipe`, `pump`, `mine` (en majuscules ou en minuscules), ou un message de contrôle (section 2.4) |
| `robotId` | chaîne | nom du robot, choisi par la colonie |
| `robotType` | chaîne | `Cartographer`, `Miner`, `Farmer`, `Harvester` ou `Pipeliner` (en majuscules ou en minuscules ; `RobotType.fromString`) |
| `parameters.x`, `parameters.y` | entiers | la cellule visée par l'action (section 3) |
| `parameters.newX`, `parameters.newY` | entiers | la destination d'un `move` |
| `parameters.units` | entier | la quantité pour `harvest`, `pump` et `mine` |

Les champs inconnus sont ignorés (`JsonUtils` désactive
`FAIL_ON_UNKNOWN_PROPERTIES`). Un paramètre absent vaut 0 (`ActionParameters`).

### 2.3 Réponses

Chaque action reçoit une réponse de la forme suivante (`ActionResponse`) :

```json
{
  "status": "success",
  "action": "scan",
  "message": "",
  "affectedRobots": [
    { "id": "cartographer-1", "type": "Cartographer", "injury": 0 }
  ],
  "detectedCells": [
    { "type": "PRAIRIE", "x": 11, "y": 6, "units": 0 },
    { "type": "WATER", "x": 12, "y": 6, "units": 350 }
  ]
}
```

| Champ | Signification |
|---|---|
| `status` | `success` ou `error` |
| `action` | l'action de la requête |
| `message` | vide (`""`) en cas de succès ; en cas d'erreur, la raison (section 2.5) |
| `affectedRobots` | les robots concernés par l'action : `id`, `type`, `injury` (blessure, de 0 à 10) |
| `detectedCells` | les cellules observées par un `scan` ; vide pour les autres actions |

Les types de cellules sont écrits en majuscules, comme dans `CellType` :
`UNKNOWN`, `BASE`, `STONE`, `FOREST`, `DESERT`, `WATER`, `MINERAL`,
`DRY_PRAIRIE`, `PRAIRIE`, `WET_PRAIRIE`, `IMPENETRABLE`,
`FRUITS_AND_VEGETABLES`. La Javadoc de `PlanetServer.answerToRequest` les
présente en minuscules, mais le code écrit les noms de l'énumération.

### 2.4 Messages de contrôle

| Requête | Réponse | Effet |
|---|---|---|
| `{"action": "endOfTurn"}` | `{"status":"success","action":"endOfTurn"}` | la colonie a terminé son tour (section 5) |
| `{"action": "quit"}` | `{"status":"success","action":"quit","message":"Server shutting down."}` | arrête le serveur et ferme toutes les connexions |

La demande d'arrêt n'est reconnue que si la ligne est exactement
`{"action": "quit"}`, avec une espace après les deux-points
(`answerToRequest`). Voir la section [Anomalies connues](#8-anomalies-connues).

### 2.5 Erreurs

Les erreurs prennent deux formes :

1. **Action refusée** (`AbstractRequestHandler.createErrorResponse`) : la
   réponse a la même forme qu'un succès, avec `"status": "error"`, le robot
   demandeur dans `affectedRobots` (blessure 0), une liste `detectedCells`
   vide, et l'un des messages suivants : `Invalid robot type`, `Invalid cell`,
   `Invalid destination cell`, `Invalid quantity`, `Non adjacent cell`,
   `No pipeline connection`, `Error` (valeurs de `ResponseType`, mises en
   forme par `formatResponseMessage`).
2. **Requête illisible** (`PlanetServer.generateErrorResponse`) : la réponse se
   limite à `{"status":"error","message":"..."}`, avec `Invalid JSON format`,
   `Invalid request type` ou `Server error`.

## 3. Les coordonnées et le registre des robots

- `x` désigne la colonne et `y` la ligne ; `(0, 0)` est la cellule située en
  haut à gauche. Une cellule est valide lorsque `0 <= x < width` et
  `0 <= y < height` (`PlanetServer.isInvalidCell`).
- Ce sont les coordonnées du serveur. La colonie convertit les coordonnées
  locales de ses robots avant de les envoyer (`translateToGlobal`).
- Le serveur tient un registre des robots (`PlanetServer.robots`). Un robot y
  entre lors de sa première action réussie, sous son `robotId`. Après chaque
  action réussie, le serveur enregistre comme position du robot la cellule de
  la requête, `x` et `y` (la destination dans le cas d'un `move`). Il ne
  vérifie pas que le robot s'y trouvait (section 8).
- Ce registre sert à afficher les robots dans l'interface graphique et à
  calculer les blessures causées par `mine` et `pump`.

## 4. Les actions

Chaque action vérifie d'abord le type du robot, puis la cellule `x`, `y`
(`AbstractRequestHandler.handleRequest`) : une erreur sur le type donne
`Invalid robot type`, une erreur sur la cellule `Invalid cell`.

| Action | Robots | Conditions (erreur si elles ne sont pas remplies) | Effet |
|---|---|---|---|
| `scan` | tous | la cellule n'est ni `WATER` ni `IMPENETRABLE`, sauf pour le cartographe (`Invalid cell`) | renvoie dans `detectedCells` les 9 cellules autour de `x`, `y` (celle-ci comprise), celles qui sortent de la grille avec le type `UNKNOWN` ; marque la cellule comme visitée |
| `move` | tous | `newX`, `newY` est dans la grille (`Invalid cell`) ; sauf pour le cartographe, la destination n'est ni `WATER` ni `IMPENETRABLE` (`Invalid destination cell`) | le robot se trouve en `newX`, `newY` ; la cellule qu'il quitte est marquée comme visitée |
| `cultivate` | `Farmer` | la cellule est `DRY_PRAIRIE`, `PRAIRIE` ou `WET_PRAIRIE` (`Invalid cell`) | ajoute 2 unités (prairie sèche), 10 (prairie humide) ou 8 (prairie) ; à 1000 unités, le maximum de `FRUITS_AND_VEGETABLES`, la cellule devient `FRUITS_AND_VEGETABLES` |
| `harvest` | `Harvester` | la cellule est `FRUITS_AND_VEGETABLES` (`Invalid cell`) ; `0 <= units <= 1000`, et la cellule contient ces unités (`Invalid quantity`) | retire `units` ; une cellule vidée devient `DRY_PRAIRIE` |
| `pipe` | `Pipeliner` | la cellule n'est ni `IMPENETRABLE`, ni `WATER`, ni `UNKNOWN` (`Invalid cell`) | construit un pipeline sur la cellule |
| `pump` | `Farmer`, `Pipeliner` | la cellule est `WATER` (`Invalid cell`) ; l'une de ses 8 voisines porte un pipeline (`Non adjacent cell`) ; une chaîne de pipelines la relie à la `BASE` (`No pipeline connection`) ; `0 <= units <= 500`, et la cellule contient ces unités (`Invalid quantity`) | retire `units` d'eau ; peut transformer les cellules voisines (métamorphose) et blesser des robots (voir ci-après) |
| `mine` | `Miner` | la cellule est `MINERAL` et contient encore des unités (`Invalid cell`) ; `0 <= units <= 100`, et la cellule contient ces unités (`Invalid quantity`) | retire `units` de minerai ; métamorphose et blessures comme pour `pump` |

**Métamorphose et blessures** (`pump`, `mine`). Le rayon vaut
`1 + units / maximum` (division entière) : il vaut donc 1, ou 2 lorsque `units`
atteint le maximum. Chaque robot du registre situé dans ce rayon (distance
euclidienne) figure dans `affectedRobots` avec une blessure de
`max(0, 10 - 2 × rayon)`, sauf s'il se trouve sur une cellule `STONE`,
`MINERAL` ou `BASE`, ou s'il s'agit d'un cartographe : sa blessure vaut alors 0.

`affectedRobots` contient le robot demandeur pour `scan`, `move` et `pump`, les
robots situés dans le rayon pour `mine` et `pump`, et aucun robot pour
`cultivate`, `harvest` et `pipe`.

## 5. Le cycle des tours

La simulation s'exécute dans un thread du serveur
(`PlanetServer.runSimulationLoop`) :

1. Elle attend la connexion de la colonie. En mode démonstration (lorsque
   `"scenario"` est différent de `NONE`), elle attend plutôt celle de
   l'interface graphique.
2. Pour chaque jour de chaque année (`Planet.DAYS_PER_YEAR` = 364 jours, pendant
   `totalNumberOfYears` années, 8 par défaut) :
   1. elle envoie un instantané à l'interface graphique (section 6) ;
   2. elle attend le `endOfTurn` de la colonie, pendant 2 s au plus
      (`TURN_TIMEOUT_MS`) ; en mode démonstration, elle attend plutôt le `ACK`
      de l'interface graphique, pendant 2 s au plus ;
   3. la planète passe au tour suivant (`Planet.nextTurn`) ;
   4. elle attend `turnDelayMilliseconds` (1000 ms par défaut).
3. À la fin de chaque année, elle envoie un instantané supplémentaire. Après la
   dernière année, le serveur s'arrête (`stopServer`).

Les actions de la colonie sont traitées dès leur arrivée, pendant le tour en
cours à ce moment-là. Le serveur ne limite le nombre d'actions ni par robot ni
par tour.

## 6. La connexion de l'interface graphique

**Du serveur vers l'interface graphique.** Chaque instantané est envoyé dans
une trame : sa longueur en octets, sous la forme d'un entier de 4 octets en
ordre gros-boutiste (*big-endian*), puis ce nombre d'octets de JSON encodé en
UTF-8 (`PlanetServer.sendPlanetData` ; la lecture est faite par
`listen_to_planet_server`, dans `planet_gui.py`).

```json
{
  "version": "1.4",
  "timestamp": 1764759600000,
  "terrain": [
    { "x": 0, "y": 0, "type": "STONE", "quantity": 0,
      "visited": "false", "modified": "false", "has_pipeline": "false" }
  ],
  "robots": [
    { "id": "cartographer-1", "type": "Cartographer", "position": { "x": 12, "y": 7 } }
  ],
  "health": "...",
  "season": "summer",
  "turns": 42,
  "end_simulation": false
}
```

- `terrain` énumère toutes les cellules, ligne par ligne. `visited`,
  `modified` et `has_pipeline` sont les chaînes `"true"` ou `"false"`.
- `robots` reprend le registre des robots (section 3) ; `type` y est écrit avec
  une majuscule initiale, les mots étant séparés par des espaces.
- `health` décrit l'état de santé de la planète (`HealthStateHandler`) ;
  `season` vaut `summer`, `autumn`, `winter` ou `spring`.
- `end_simulation` passe à `true` au dernier tour.

**De l'interface graphique vers le serveur.** L'interface graphique répond à
chaque instantané par la ligne `ACK` (`send_acknowledgment`). Sur cette
connexion, le serveur ne lit que les lignes `ACK`
(`PlanetServer.handleGuiClient`), et il ne les attend qu'en mode
démonstration.

## 7. Configuration

Le fichier `planet/src/main/resources/json/simulation_config.json`, lu par
`Config`, contient les paramètres suivants :

| Clé | Valeur par défaut | Rôle dans le protocole |
|---|---|---|
| `port` | 12345 | port d'écoute du serveur |
| `turnDelayMilliseconds` | 1000 | pause entre deux tours |
| `totalNumberOfYears` | 8 | nombre d'années, de 364 tours chacune |
| `scenario` | `NONE` | mode démonstration : le serveur déplace ses propres robots et attend l'interface graphique, et non la colonie |

## 8. Anomalies connues

Ces comportements proviennent du code actuel. Ils comptent pour tout nouveau
client ou tout nouveau serveur, écrit par exemple en Rust : celui-ci doit soit
les reproduire, soit les corriger en connaissance de cause.

1. **`endOfTurn` n'indique pas quand le tour suivant commence.** Le serveur
   répond immédiatement, avant le changement de tour. La colonie attend
   ensuite une seconde (`ColonyManager.runSimulation`), ce qui ne correspond à
   `turnDelayMilliseconds` que par convention : avec un autre délai, les
   actions de la colonie tombent dans le mauvais tour. De plus, la colonie
   joue `2 × 364` tours, alors que le serveur en joue
   `totalNumberOfYears × 364`.
2. **Le serveur fait confiance aux positions envoyées par la colonie.** Il
   prend `x`, `y` comme position du robot sans la vérifier, et `move` ne
   vérifie pas que la destination est voisine du robot : un robot peut sauter
   n'importe où. `Non adjacent cell` n'est utilisé que par `pump`, pour le
   pipeline.
3. **Après un `pump`, le robot est enregistré sur la cellule d'eau**,
   c'est-à-dire sur une cellule où un `Farmer` ou un `Pipeliner` ne peut pas
   se déplacer. Le robot demandeur peut en outre figurer deux fois dans
   `affectedRobots` : une fois parce qu'il se trouve dans le rayon, une fois en
   tant que demandeur.
4. **L'arrêt est incohérent.**
   - Le serveur ne reconnaît la demande d'arrêt que sous la forme exacte
     `{"action": "quit"}`. Sans l'espace, `{"action":"quit"}` reçoit la
     réponse `Invalid request type`.
   - Lorsqu'il s'arrête, le serveur envoie à la colonie une ligne JSON
     contenant `"action":"quit"`, alors que la colonie attend la simple ligne
     `quit` (`PlanetServerConnection.receiveResponse`).
   - En se fermant, l'interface graphique envoie `{"action": "quit"}` sur sa
     propre connexion, sur laquelle le serveur ne lit que `ACK` : la demande
     est ignorée.
5. **Les blessures diminuent quand le rayon augmente.**
   `max(0, 10 - 2 × rayon)` donne 8 pour un rayon de 1 et 6 pour un rayon de 2.
   De plus, le rayon ne peut valoir que 1 ou 2.
6. **Les erreurs prennent deux formes** (section 2.5), et les types de robots
   s'écrivent de trois façons : tels que la colonie les envoie (robot
   demandeur), en majuscules (autres robots de `affectedRobots`), et avec une
   majuscule initiale (interface graphique).
7. **Un paramètre absent vaut 0** : une requête sans `x` ni `y` agit donc sur
   la cellule `(0, 0)` au lieu d'être refusée.
8. **L'interface graphique lit la longueur sur 4 octets par un seul appel à
   `recv(4)`**, qui peut renvoyer moins d'octets sur un réseau lent.
