#!/usr/bin/env python3
"""
Tesztelő kliens a display_server.py-hoz (Feladat 7)

Indítás:
  python ui7/display_client.py --vote A --name "Tesztelő"
  python ui7/display_client.py --vote "Nagyon tetszik" --type text --name "Kiss Béla"
  python ui7/display_client.py --question "Mi a kedvenc szín?" --vote "Kék"
  python ui7/display_client.py --spam 10   # 10 gyors kapcsolat (overflow teszt)
"""

import socket
import json
import argparse
import threading
import time


def parse_args():
    parser = argparse.ArgumentParser(description="Kijelző tesztelő kliens")
    parser.add_argument("--host",     default="127.0.0.1")
    parser.add_argument("--port",     type=int, default=5002)
    parser.add_argument("--name",     default="Tesztelő")
    parser.add_argument("--vote",     default="A", help="Szavazat értéke")
    parser.add_argument("--question", default="", help="Kérdés szövege")
    parser.add_argument("--type",     choices=["choice", "text"], default="choice")
    parser.add_argument("--spam",     type=int, default=0,
                        help="Ennyi párhuzamos kapcsolatot nyit (overflow teszt)")
    return parser.parse_args()


def send_vote(host: str, port: int, payload: dict) -> str:
    try:
        with socket.create_connection((host, port), timeout=5) as s:
            msg = json.dumps(payload, ensure_ascii=False) + "\n"
            s.sendall(msg.encode("utf-8"))
            resp = s.recv(64).decode("utf-8").strip()
            return resp
    except ConnectionRefusedError:
        return "ERR: kapcsolat megtagadva (szerver nem fut?)"
    except OSError as e:
        return f"ERR: {e}"


def spam_test(host: str, port: int, count: int):
    """Párhuzamos kapcsolatok küldése — overflow viselkedés tesztelésére."""
    results = []
    lock    = threading.Lock()

    def worker(idx: int):
        payload = {
            "nev":      f"Spam-{idx}",
            "szavazat": f"Opció-{idx % 3 + 1}",
            "kerdes":   "Overflow teszt",
            "tipus":    "choice",
        }
        r = send_vote(host, port, payload)
        with lock:
            results.append((idx, r))

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(count)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    print(f"\nSpam teszt eredménye ({count} párhuzamos kapcsolat):")
    for idx, res in sorted(results):
        status = "✓" if res == "OK" else "✗"
        print(f"  [{idx:>3}] {status}  {res}")


def main():
    args = parse_args()

    if args.spam > 0:
        spam_test(args.host, args.port, args.spam)
        return

    payload = {
        "nev":      args.name,
        "szavazat": args.vote,
        "kerdes":   args.question,
        "tipus":    args.type,
    }

    print(f"Küldés → {args.host}:{args.port}")
    print(f"  Payload: {json.dumps(payload, ensure_ascii=False)}")
    resp = send_vote(args.host, args.port, payload)
    print(f"  Válasz:  {resp}")


if __name__ == "__main__":
    main()
