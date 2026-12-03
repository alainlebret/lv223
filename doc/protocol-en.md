<!--
LV-223 (Colonization) multi-agent simulation

Copyright (c) 2019–2026 Alain Lebret (ENSICAEN)

SPDX-License-Identifier: MIT
-->

# The network protocol of the planet server

This document describes the messages exchanged between the planet server
(`planet`) and its two clients, the colony (`colony`) and the graphical
interface (`planet-gui`), as the server implements them today. It is the
reference for anyone who writes a client in another language, or another
server.

It describes the wire: connections, framing, messages and the turn cycle. The
classes of the colony that build these messages are described in
[Communication flow in the colony module](detailed-communication-flow-en.md).

Each rule cites the code it comes from. The examples of sections 2.3 to 2.5
were checked against the running server. `scripts/protocol_smoke_test.py` checks the main
ones automatically, in the CI of the repository. The section
[Known issues](#8-known-issues) lists the behaviours that are probably not
intended; they are described as they are, not as they should be.

## 1. Overview

- One server, two clients, all on TCP. The server listens on the port of
  `simulation_config.json` (`"port"`, 12345 by default; `Config.DEFAULT_PORT`).
- Each client opens one TCP connection and announces its role in its first
  line: `COLONY_CLIENT` or `GUI_CLIENT` (`ClientType`). Any other first line
  closes the connection (`PlanetServer.handleClient`).
- The two connections use different framings:

| Connection | Client to server | Server to client |
|---|---|---|
| colony | one JSON request per line | one JSON response per line |
| GUI | `ACK` lines | binary frames: a length, then a JSON snapshot |

All text is UTF-8. A line ends with `\n`.

```mermaid
sequenceDiagram
    participant C as colony
    participant S as planet server
    participant G as GUI
    G->>S: GUI_CLIENT
    C->>S: COLONY_CLIENT
    loop each day
        S-->>G: snapshot (length + JSON)
        C->>S: action request (JSON line)
        S-->>C: response (JSON line)
        C->>S: {"action": "endOfTurn"}
        S-->>C: {"status":"success","action":"endOfTurn"}
        Note over S: next turn, after turnDelayMilliseconds
    end
```

## 2. The colony connection

### 2.1 Framing

The colony sends one request per line and reads one response per line
(`PlanetServer.handleColonyClient`, `PlanetServerConnection.sendRequest`).
Exchanges are strictly sequential: the server answers each request before it
reads the next one. A request must therefore fit on one line: JSON with no
newline inside.

### 2.2 Requests

```json
{
  "action": "scan",
  "robotId": "cartographer-1",
  "robotType": "Cartographer",
  "parameters": { "x": 12, "y": 7, "newX": 13, "newY": 7, "units": 0 }
}
```

| Field | Type | Meaning |
|---|---|---|
| `action` | string | `scan`, `move`, `cultivate`, `harvest`, `pipe`, `pump`, `mine` (any case), or a control message (section 2.4) |
| `robotId` | string | name of the robot, chosen by the colony |
| `robotType` | string | `Cartographer`, `Miner`, `Farmer`, `Harvester` or `Pipeliner` (any case; `RobotType.fromString`) |
| `parameters.x`, `parameters.y` | integers | the cell of the action (section 3) |
| `parameters.newX`, `parameters.newY` | integers | destination of a `move` |
| `parameters.units` | integer | quantity for `harvest`, `pump` and `mine` |

Unknown fields are ignored (`JsonUtils`: `FAIL_ON_UNKNOWN_PROPERTIES` is off).
A missing parameter counts as 0 (`ActionParameters`).

### 2.3 Responses

Every action receives a response of this form (`ActionResponse`):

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

| Field | Meaning |
|---|---|
| `status` | `success` or `error` |
| `action` | the action of the request |
| `message` | empty (`""`) on success; on error, the reason (section 2.5) |
| `affectedRobots` | robots affected by the action: `id`, `type`, `injury` (0 to 10) |
| `detectedCells` | cells seen by a `scan`; empty for the other actions |

Cell types are written in capitals, as in `CellType`: `UNKNOWN`, `BASE`,
`STONE`, `FOREST`, `DESERT`, `WATER`, `MINERAL`, `DRY_PRAIRIE`, `PRAIRIE`,
`WET_PRAIRIE`, `IMPENETRABLE`, `FRUITS_AND_VEGETABLES`. (The Javadoc of
`PlanetServer.answerToRequest` shows them in lower case: the code writes the
enumeration names.)

### 2.4 Control messages

| Request | Response | Effect |
|---|---|---|
| `{"action": "endOfTurn"}` | `{"status":"success","action":"endOfTurn"}` | the colony has finished its turn (section 5) |
| `{"action": "quit"}` | `{"status":"success","action":"quit","message":"Server shutting down."}` | stops the server and closes every connection |

The quit request is recognised only when the line is exactly
`{"action": "quit"}`, with one space after the colon (`answerToRequest`). See
[Known issues](#8-known-issues).

### 2.5 Errors

Two forms exist:

1. **Refused action** (`AbstractRequestHandler.createErrorResponse`): the same
   form as a success, with `"status": "error"`, the requesting robot in
   `affectedRobots` (injury 0), an empty `detectedCells`, and a `message`
   among: `Invalid robot type`, `Invalid cell`, `Invalid destination cell`,
   `Invalid quantity`, `Non adjacent cell`, `No pipeline connection`, `Error`
   (`ResponseType`, formatted by `formatResponseMessage`).
2. **Unreadable request** (`PlanetServer.generateErrorResponse`):
   `{"status":"error","message":"..."}` only, with `Invalid JSON format`,
   `Invalid request type` or `Server error`.

## 3. Coordinates and the robot registry

- `x` is the column and `y` the row; `(0, 0)` is the cell at the top left. A
  cell is valid when `0 <= x < width` and `0 <= y < height`
  (`PlanetServer.isInvalidCell`).
- These are the server's coordinates. The colony converts its robots' local
  coordinates before it sends them (`translateToGlobal`).
- The server keeps a registry of the robots (`PlanetServer.robots`). A robot
  enters it at its first successful action, under its `robotId`. After each
  successful action, the server records the robot's position as the cell of
  the request, `x` and `y` (the destination for a `move`). It does not check
  that the robot was there (section 8).
- The registry is used for the robots shown by the GUI and for the injuries
  caused by `mine` and `pump`.

## 4. Actions

Every action first checks the robot type and the cell `x`, `y`
(`AbstractRequestHandler.handleRequest`): `Invalid robot type`, then
`Invalid cell`.

| Action | Robots | Conditions (error if not met) | Effect |
|---|---|---|---|
| `scan` | all | the cell is neither `WATER` nor `IMPENETRABLE`, except for the cartographer (`Invalid cell`) | returns the 9 cells around `x`, `y` (itself included) in `detectedCells`, those out of the grid as `UNKNOWN`; marks the cell visited |
| `move` | all | `newX`, `newY` is in the grid (`Invalid cell`); except for the cartographer, the destination is neither `WATER` nor `IMPENETRABLE` (`Invalid destination cell`) | the robot is at `newX`, `newY`; the cell it leaves is marked visited |
| `cultivate` | `Farmer` | the cell is `DRY_PRAIRIE`, `PRAIRIE` or `WET_PRAIRIE` (`Invalid cell`) | adds 2 units (dry prairie), 10 (wet) or 8 (prairie); at 1000 units, the maximum of `FRUITS_AND_VEGETABLES`, the cell becomes `FRUITS_AND_VEGETABLES` |
| `harvest` | `Harvester` | the cell is `FRUITS_AND_VEGETABLES` (`Invalid cell`); `0 <= units <= 1000` and the cell has them (`Invalid quantity`) | removes `units`; an empty cell becomes `DRY_PRAIRIE` |
| `pipe` | `Pipeliner` | the cell is neither `IMPENETRABLE`, `WATER` nor `UNKNOWN` (`Invalid cell`) | builds a pipeline on the cell |
| `pump` | `Farmer`, `Pipeliner` | the cell is `WATER` (`Invalid cell`); one of its 8 neighbours has a pipeline (`Non adjacent cell`); a chain of pipelines joins it to the `BASE` (`No pipeline connection`); `0 <= units <= 500` and the cell has them (`Invalid quantity`) | removes `units` of water; may transform the cells around (metamorphosis) and injure robots (below) |
| `mine` | `Miner` | the cell is `MINERAL` with units left (`Invalid cell`); `0 <= units <= 100` and the cell has them (`Invalid quantity`) | removes `units` of mineral; metamorphosis and injuries as for `pump` |

**Metamorphosis and injuries** (`pump`, `mine`). The radius is
`1 + units / maximum` (integer division), so 1, or 2 when `units` is the
maximum. Each registered robot within this radius (Euclidean distance) appears
in `affectedRobots` with an injury of `max(0, 10 - 2 × radius)`, unless it
stands on `STONE`, `MINERAL` or `BASE`, or is a cartographer (injury 0).

`affectedRobots` contains the requesting robot for `scan`, `move` and `pump`,
the robots within the radius for `mine` and `pump`, and nobody for `cultivate`,
`harvest` and `pipe`.

## 5. The turn cycle

The simulation runs in a thread of the server (`PlanetServer.runSimulationLoop`):

1. It waits for the colony to connect. In demonstration mode
   (`"scenario"` other than `NONE`), it waits for the GUI instead.
2. For each day of each year (`Planet.DAYS_PER_YEAR` = 364 days,
   `totalNumberOfYears` years, 8 by default):
   1. it sends a snapshot to the GUI (section 6);
   2. it waits for the colony's `endOfTurn`, for 2 s at most
      (`TURN_TIMEOUT_MS`); in demonstration mode, it waits for the GUI's `ACK`
      instead, for 2 s at most;
   3. the planet moves to the next turn (`Planet.nextTurn`);
   4. it waits `turnDelayMilliseconds` (1000 ms by default).
3. At the end of each year, it sends one more snapshot. After the last year,
   the server stops (`stopServer`).

The colony's actions are processed as soon as they arrive, in the turn that is
running at that moment. The server does not limit the number of actions per
robot or per turn.

## 6. The GUI connection

**Server to GUI.** Each snapshot is a frame: its length in bytes as a 4-byte
big-endian integer, then that many bytes of JSON in UTF-8
(`PlanetServer.sendPlanetData`; read by `listen_to_planet_server` in
`planet_gui.py`).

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

- `terrain` lists every cell, row by row. `visited`, `modified` and
  `has_pipeline` are the strings `"true"` or `"false"`.
- `robots` lists the registry (section 3); `type` is written with a capital
  initial, words separated by spaces.
- `health` describes the state of the planet (`HealthStateHandler`); `season`
  is `summer`, `autumn`, `winter` or `spring`.
- `end_simulation` becomes `true` at the last turn.

**GUI to server.** The GUI answers each snapshot with the line `ACK`
(`send_acknowledgment`). The server reads only `ACK` on this connection
(`PlanetServer.handleGuiClient`) and waits for it only in demonstration mode.

## 7. Configuration

`planet/src/main/resources/json/simulation_config.json`, read by `Config`:

| Key | Default | Role in the protocol |
|---|---|---|
| `port` | 12345 | listening port |
| `turnDelayMilliseconds` | 1000 | pause between two turns |
| `totalNumberOfYears` | 8 | number of years, of 364 turns each |
| `scenario` | `NONE` | demonstration mode: the server moves its own robots and waits for the GUI, not for the colony |

## 8. Known issues

These behaviours come from the current code. They matter for a new client or
a new server (for example in Rust), which must either reproduce them or
correct them knowingly.

1. **`endOfTurn` does not say when the next turn starts.** The server answers
   at once, before the turn changes. The colony then waits one second
   (`ColonyManager.runSimulation`), which matches `turnDelayMilliseconds` only
   by convention: with another delay, the colony's actions fall into the wrong
   turn. The colony also plays `2 × 364` turns, whereas the server plays
   `totalNumberOfYears × 364`.
2. **The server trusts the positions sent by the colony.** It takes `x`, `y`
   as the robot's position without checking it, and `move` does not check
   that the destination is next to the robot: a robot can jump anywhere.
   `Non adjacent cell` is used only by `pump`, for the pipeline.
3. **After a `pump`, the robot is recorded on the water cell**, a cell where a
   farmer or a pipeliner cannot move. The requesting robot can also appear
   twice in `affectedRobots`: once within the radius, once as the requester.
4. **Stopping is inconsistent.**
   - The server recognises the quit request only as the exact text
     `{"action": "quit"}`. `{"action":"quit"}`, without the space, gets
     `Invalid request type`.
   - When the server stops, it sends the colony a JSON line with
     `"action":"quit"`, whereas the colony waits for the plain line `quit`
     (`PlanetServerConnection.receiveResponse`).
   - The GUI sends `{"action": "quit"}` on its own connection when it closes,
     where the server reads only `ACK`: the request is ignored.
5. **Injuries decrease with the radius.** `max(0, 10 - 2 × radius)` gives 8 at
   radius 1 and 6 at radius 2. Moreover, the radius can only be 1 or 2.
6. **Two error forms** (section 2.5), and robot types written in three ways:
   as sent by the colony (requesting robot), in capitals (other robots in
   `affectedRobots`), and with a capital initial (GUI).
7. **A missing parameter counts as 0**, so a request without `x` and `y` acts
   on the cell `(0, 0)` instead of being refused.
8. **The GUI reads the 4-byte length with a single `recv(4)`**, which can
   return fewer bytes on a slow network.
