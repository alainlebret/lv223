#!/usr/bin/env python3
# LV-223 (Colonization) multi-agent simulation
#
# Copyright (c) 2019–2026 Alain Lebret (ENSICAEN)
#
# SPDX-License-Identifier: MIT
"""Smoke test of the network protocol (doc/protocol-en.md).

Starts the planet server (built beforehand with `mvn package`), connects to it
as the colony and checks the documented answers: a scan, a move, refused
requests, the end of a turn, then the quit request, after which the server
must stop. Exits with 0 if every check passes.

Usage: python scripts/protocol_smoke_test.py [port]   (default port: 12399)
"""

import json
import os
import socket
import subprocess
import sys
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
PLANET = os.path.join(ROOT, "planet")
PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 12399
failures = []


def check(name, condition, detail: object = ""):
    print(("ok    " if condition else "FAIL  ") + name + ("" if condition else f": {detail}"))
    if not condition:
        failures.append(name)


def start_server(log):
    classpath = os.pathsep.join(["target/classes", os.path.join("target", "lib", "*")])
    return subprocess.Popen(
        ["java", "-cp", classpath, "fr.ensicaen.lv223.planet.Main", f"--port={PORT}"],
        cwd=PLANET, stdout=log, stderr=subprocess.STDOUT)


def connect(timeout=30):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            return socket.create_connection(("localhost", PORT), timeout=5)
        except OSError:
            time.sleep(0.5)
    raise SystemExit(f"the server does not listen on port {PORT}")


def main():
    log_path = os.path.join(ROOT, "planet", "target", "protocol_smoke_test.log")
    with open(log_path, "w") as log:
        server = start_server(log)
        try:
            run_checks(connect())
            try:
                server.wait(timeout=15)
                stopped = True
            except subprocess.TimeoutExpired:
                stopped = False
            check("the server stops after quit", stopped)
        finally:
            if server.poll() is None:
                server.kill()
    if failures:
        print(f"\n{len(failures)} check(s) failed; server log: {log_path}")
        with open(log_path) as log:
            print("".join(log.readlines()[-30:]))
        sys.exit(1)
    print("\nall checks passed")


def run_checks(sock):
    stream = sock.makefile("rw", encoding="utf-8", newline="\n")
    stream.write("COLONY_CLIENT\n")
    stream.flush()

    def ask(request):
        line = request if isinstance(request, str) else json.dumps(request)
        stream.write(line + "\n")
        stream.flush()
        answer = stream.readline()
        try:
            return json.loads(answer)
        except json.JSONDecodeError:
            return {"unreadable answer": answer}

    robot = {"robotId": "C1", "robotType": "Cartographer"}

    r = ask({"action": "scan", **robot, "parameters": {"x": 10, "y": 10}})
    cells = r.get("detectedCells", [])
    check("scan succeeds", r.get("status") == "success" and r.get("action") == "scan", r)
    check("scan returns the 9 cells around the robot", len(cells) == 9, len(cells))
    check("a detected cell has type, x, y and units",
          bool(cells) and set(cells[0]) == {"type", "x", "y", "units"}, cells[:1])
    check("success message is empty", r.get("message") == "", r.get("message"))
    check("the robot is in affectedRobots",
          r.get("affectedRobots") == [{"id": "C1", "type": "Cartographer", "injury": 0}],
          r.get("affectedRobots"))

    r = ask({"action": "move", **robot, "parameters": {"x": 10, "y": 10, "newX": 11, "newY": 10}})
    check("move succeeds", r.get("status") == "success" and r.get("detectedCells") == [], r)

    r = ask({"action": "mine", **robot, "parameters": {"x": 11, "y": 10, "units": 1}})
    check("a cartographer cannot mine",
          r.get("status") == "error" and r.get("message") == "Invalid robot type", r)

    r = ask({"action": "scan", **robot, "parameters": {"x": -1, "y": 0}})
    check("a cell outside the grid is refused",
          r.get("status") == "error" and r.get("message") == "Invalid cell", r)

    r = ask({"action": "dance", **robot, "parameters": {}})
    check("an unknown action is refused",
          r == {"status": "error", "message": "Invalid request type"}, r)

    r = ask("not json")
    check("a line that is not JSON is refused",
          r == {"status": "error", "message": "Invalid JSON format"}, r)

    r = ask({"action": "endOfTurn"})
    check("endOfTurn is acknowledged", r == {"status": "success", "action": "endOfTurn"}, r)

    r = ask('{"action": "quit"}')
    check("quit is acknowledged",
          r.get("status") == "success" and r.get("action") == "quit", r)
    sock.close()


if __name__ == "__main__":
    main()
