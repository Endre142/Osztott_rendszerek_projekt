#!/usr/bin/env python3
"""
Feladat 6 + 7 — Kijelző alkalmazás: raw socket + HTTP + tkinter GUI
======================================================================
- TCP listen + accept loop (port 5002) — Feladat 7 raw socket
- HTTP szerver  (port 5001) — Feladat 6: Node.js RPC (/update végpont)
- Korlátozott TCP kapcsolatok: Semaphore, overflow=reset|wait
- Tkinter GUI ablak — élő szavazat megjelenítő

Irodalom: https://beej.us/guide/bgnet/

Indítás:
  python ui7/display_server.py
  python ui7/display_server.py --port 5002 --http-port 5001 --max-conn 5 --overflow reset
  python ui7/display_server.py --port 5002 --max-conn 3 --overflow wait

TCP protokoll (port 5002):
  JSON sor: {"nev":"Apa","szavazat":"A","kerdes":"Mi a valasz?","tipus":"choice"}
  Válasz: "OK\n" vagy "ERR ...\n"

HTTP protokoll (port 5001, Feladat 6):
  GET /update?nev=...&szavazat=...&kerdes=...&tipus=...
  Válasz: 200 OK
"""

import socket
import threading
import json
import time
import argparse
import tkinter as tk
from tkinter import ttk
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlparse, parse_qs
from datetime import datetime


# ── Parancssori argumentumok ────────────────────────────────────────────────
def parse_args():
    parser = argparse.ArgumentParser(description="Kijelző szerver (Feladat 7)")
    parser.add_argument("--port",      type=int, default=5002,
                        help="TCP figyelő port (alapértelmezett: 5002)")
    parser.add_argument("--http-port", type=int, default=5001,
                        help="HTTP port a Node.js integrációhoz (alapértelmezett: 5001)")
    parser.add_argument("--max-conn",  type=int, default=5,
                        help="Max egyidejű TCP kapcsolatok (alapértelmezett: 5)")
    parser.add_argument("--overflow",  choices=["reset", "wait"], default="reset",
                        help="reset=elutasít, wait=várakozik")
    return parser.parse_args()


# ── Thread-safe állapot ─────────────────────────────────────────────────────
state_lock = threading.Lock()
state = {
    "question":    "",
    "type":        "choice",   # "choice" | "text"
    "counts":      {},         # { opció: db }
    "text_votes":  [],         # [(név, szöveg), ...]
    "total":       0,
    "last_update": None,
}

# ── Kapcsolat-számláló ───────────────────────────────────────────────────────
conn_lock   = threading.Lock()
active_conn = 0

# ── Napló ────────────────────────────────────────────────────────────────────
LOG_LINES = []
LOG_LOCK  = threading.Lock()


def _log(msg: str):
    ts = datetime.now().strftime("%H:%M:%S")
    with LOG_LOCK:
        LOG_LINES.append(f"[{ts}]  {msg}")
        if len(LOG_LINES) > 8:
            LOG_LINES.pop(0)


# ── Szavazat feldolgozás ─────────────────────────────────────────────────────
def _process_vote(msg: dict):
    nev      = msg.get("nev",      "Ismeretlen")
    szavazat = msg.get("szavazat", "")
    kerdes   = msg.get("kerdes",   "")
    tipus    = msg.get("tipus",    "choice")

    if not szavazat:
        return

    with state_lock:
        if kerdes:
            state["question"] = kerdes
        state["type"] = tipus

        if tipus == "choice":
            state["counts"][szavazat] = state["counts"].get(szavazat, 0) + 1
        else:
            state["text_votes"].append((nev, szavazat))
            if len(state["text_votes"]) > 20:
                state["text_votes"].pop(0)

        state["total"]       += 1
        state["last_update"]  = datetime.now().strftime("%H:%M:%S")


# ── TCP: Kapcsolat handler ───────────────────────────────────────────────────
def handle_client(conn: socket.socket, addr: tuple, sem: threading.Semaphore):
    """
    Feladat 7: minden accept() után ide kerül a vezérlés egy új thread-ben.
    A Semaphore már le van foglalva a hívás előtt.
    """
    global active_conn
    with conn_lock:
        active_conn += 1

    try:
        conn.settimeout(30.0)
        buf = b""

        while True:
            try:
                chunk = conn.recv(4096)
            except (socket.timeout, ConnectionResetError, OSError):
                break

            if not chunk:
                break

            buf += chunk

            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                line = line.strip()
                if not line:
                    continue

                try:
                    msg = json.loads(line.decode("utf-8"))
                except json.JSONDecodeError as exc:
                    try:
                        conn.sendall(f"ERR invalid JSON: {exc}\n".encode())
                    except OSError:
                        pass
                    continue

                _process_vote(msg)

                try:
                    conn.sendall(b"OK\n")
                except OSError:
                    break

    finally:
        try:
            conn.close()
        except OSError:
            pass
        with conn_lock:
            active_conn -= 1
        sem.release()


# ── TCP: Accept loop ─────────────────────────────────────────────────────────
def accept_loop(srv: socket.socket, sem: threading.Semaphore,
                overflow: str, max_conn: int):
    """
    Feladat 7: listen() socket folyamatos accept() ciklusa.

    overflow='reset': ha nincs szabad slot → conn.close() azonnal (TCP RST)
    overflow='wait':  ha nincs szabad slot → blokkolva vár amíg felszabadul
    """
    while True:
        try:
            conn, addr = srv.accept()
        except OSError:
            break

        if overflow == "wait":
            sem.acquire()
            _spawn_handler(conn, addr, sem)
        else:
            if sem.acquire(blocking=False):
                _spawn_handler(conn, addr, sem)
            else:
                try:
                    conn.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER,
                                    bytes([1, 0, 0, 0, 0, 0, 0, 0]))
                    conn.close()
                except OSError:
                    pass
                _log(f"TCP elutasítva (tele): {addr[0]}:{addr[1]}")


def _spawn_handler(conn: socket.socket, addr: tuple, sem: threading.Semaphore):
    t = threading.Thread(
        target=handle_client, args=(conn, addr, sem),
        daemon=True, name=f"client-{addr[0]}:{addr[1]}"
    )
    t.start()
    _log(f"TCP kapcsolat: {addr[0]}:{addr[1]}")


# ── HTTP: Node.js integráció (Feladat 6, port 5001) ──────────────────────
class DisplayHTTPHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/update":
            params = parse_qs(parsed.query)
            msg = {
                "nev":      params.get("nev",      ["Névtelen"])[0],
                "szavazat": params.get("szavazat", [""])[0],
                "kerdes":   params.get("kerdes",   [""])[0],
                "tipus":    params.get("tipus",    ["choice"])[0],
            }
            if msg["szavazat"]:
                _process_vote(msg)
                _log(f"HTTP: {msg['nev']} → {msg['szavazat']}")
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"OK")
            else:
                self.send_response(400)
                self.end_headers()
                self.wfile.write("ERR: szavazat hiányzik".encode("utf-8"))
        elif parsed.path == "/health":
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"OK")
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, fmt, *args):
        pass  # csendes — a GUI naplóba kerül


def run_http_server(port: int):
    srv = HTTPServer(("0.0.0.0", port), DisplayHTTPHandler)
    _log(f"HTTP szerver indul: port {port}")
    srv.serve_forever()



# ── GUI színpaletta ───────────────────────────────────────────────────────────
BG        = "#1a1a2e"
HEADER_BG = "#16213e"
CARD_BG   = "#0f3460"
ACCENT    = "#e94560"
TEXT      = "#eaeaea"
SUBTEXT   = "#8888aa"
GREEN     = "#06d6a0"
YELLOW    = "#ffd166"
BAR_EMPTY = "#2a2a4a"
BAR_COLORS = ["#00b4d8", "#06d6a0", "#ffd166", "#9b5de5",
              "#e94560", "#f77f00", "#4cc9f0", "#ff6b9d"]


# ── Tkinter GUI alkalmazás ───────────────────────────────────────────────────
class DisplayApp:
    def __init__(self, root: tk.Tk, tcp_port: int, http_port: int,
                 max_conn: int, overflow: str):
        self.root      = root
        self.tcp_port  = tcp_port
        self.http_port = http_port
        self.max_conn  = max_conn
        self.overflow  = overflow
        self._prev_keys = None

        self._setup_window()
        self._build_ui()
        self._schedule_refresh()

    # ── Ablak konfiguráció ────────────────────────────────────────────────
    def _setup_window(self):
        self.root.title("Szavazó Rendszer — Élő Kijelző")
        self.root.configure(bg=BG)
        self.root.geometry("960x720")
        self.root.minsize(700, 520)

        self.root.update_idletasks()
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        x  = (sw - 960) // 2
        y  = (sh - 720) // 2
        self.root.geometry(f"960x720+{x}+{y}")

    # ── UI felépítése ─────────────────────────────────────────────────────
    def _build_ui(self):
        # ── Header ───────────────────────────────────────────────────────
        header = tk.Frame(self.root, bg=HEADER_BG, pady=16)
        header.pack(fill="x")

        tk.Label(header, text="SZAVAZÓ RENDSZER",
                 bg=HEADER_BG, fg=ACCENT,
                 font=("Segoe UI", 22, "bold")).pack()
        tk.Label(header, text="Élő eredmény kijelző",
                 bg=HEADER_BG, fg=SUBTEXT,
                 font=("Segoe UI", 10)).pack()

        # ── Státuszsor ────────────────────────────────────────────────────
        status = tk.Frame(self.root, bg=CARD_BG, pady=7, padx=16)
        status.pack(fill="x")

        tk.Label(status, text="●", bg=CARD_BG, fg=GREEN,
                 font=("Segoe UI", 10)).pack(side="left")
        self.lbl_tcp = tk.Label(status, bg=CARD_BG, fg=GREEN,
                                font=("Segoe UI", 9))
        self.lbl_tcp.pack(side="left", padx=(2, 18))

        tk.Label(status, text="●", bg=CARD_BG, fg="#00b4d8",
                 font=("Segoe UI", 10)).pack(side="left")
        self.lbl_http = tk.Label(status, bg=CARD_BG, fg="#00b4d8",
                                 font=("Segoe UI", 9))
        self.lbl_http.pack(side="left", padx=(2, 18))

        self.lbl_conn = tk.Label(status, bg=CARD_BG, fg=SUBTEXT,
                                 font=("Segoe UI", 9))
        self.lbl_conn.pack(side="left")

        self.lbl_time = tk.Label(status, bg=CARD_BG, fg=SUBTEXT,
                                 font=("Segoe UI", 9))
        self.lbl_time.pack(side="right")

        # ── Tartalom ──────────────────────────────────────────────────────
        content = tk.Frame(self.root, bg=BG, padx=28, pady=18)
        content.pack(fill="both", expand=True)

        self.lbl_question = tk.Label(
            content, text="Várakozás szavazásra...", wraplength=880,
            bg=BG, fg=SUBTEXT, font=("Segoe UI", 17, "bold"), justify="center"
        )
        self.lbl_question.pack(pady=(0, 6))

        self.lbl_total = tk.Label(
            content, text="", bg=BG, fg=SUBTEXT, font=("Segoe UI", 11)
        )
        self.lbl_total.pack(pady=(0, 14))

        self.votes_outer = tk.Frame(content, bg=BG)
        self.votes_outer.pack(fill="both", expand=True)

        # ── Napló ─────────────────────────────────────────────────────────
        log_frame = tk.Frame(self.root, bg=HEADER_BG, padx=16, pady=8)
        log_frame.pack(fill="x", side="bottom")

        tk.Label(log_frame, text="Napló", bg=HEADER_BG, fg=SUBTEXT,
                 font=("Segoe UI", 8, "bold")).pack(anchor="w")

        self.lbl_log = tk.Label(log_frame, text="", bg=HEADER_BG, fg=SUBTEXT,
                                font=("Courier New", 8), justify="left", anchor="w")
        self.lbl_log.pack(fill="x", anchor="w")

    # ── Szavazat kártyák törlése ──────────────────────────────────────────
    def _clear_votes(self):
        for w in self.votes_outer.winfo_children():
            w.destroy()

    # ── Választásos szavazás megjelenítése ────────────────────────────────
    def _render_choice(self, counts: dict, total: int):
        self._clear_votes()

        if not counts:
            tk.Label(self.votes_outer, text="Még nincs szavazat...",
                     bg=BG, fg=SUBTEXT, font=("Segoe UI", 13)).pack(pady=40)
            return

        canvas = tk.Canvas(self.votes_outer, bg=BG, highlightthickness=0,
                           bd=0)
        sb = ttk.Scrollbar(self.votes_outer, orient="vertical",
                           command=canvas.yview)
        inner = tk.Frame(canvas, bg=BG)
        inner.bind("<Configure>",
                   lambda e: canvas.configure(
                       scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=inner, anchor="nw")
        canvas.configure(yscrollcommand=sb.set)
        canvas.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

        # Scroll egérrel
        canvas.bind_all("<MouseWheel>",
                        lambda e: canvas.yview_scroll(
                            -1 * (e.delta // 120), "units"))

        sorted_opts = sorted(counts.items(), key=lambda x: -x[1])
        for i, (opt, cnt) in enumerate(sorted_opts):
            pct   = round((cnt / total) * 100) if total > 0 else 0
            color = BAR_COLORS[i % len(BAR_COLORS)]
            rel   = (cnt / total) if total > 0 else 0

            card = tk.Frame(inner, bg=CARD_BG, pady=10, padx=14)
            card.pack(fill="x", pady=5, padx=2)

            # Fejsor: opció neve + db (%)
            top = tk.Frame(card, bg=CARD_BG)
            top.pack(fill="x")
            tk.Label(top, text=opt, bg=CARD_BG, fg=TEXT,
                     font=("Segoe UI", 13, "bold"), anchor="w").pack(side="left")
            tk.Label(top, text=f"{cnt} db  ({pct}%)",
                     bg=CARD_BG, fg=color,
                     font=("Segoe UI", 13, "bold")).pack(side="right")

            # Progress sáv (place-alapú, relwidth-del)
            bar_bg = tk.Frame(card, bg=BAR_EMPTY, height=18)
            bar_bg.pack(fill="x", pady=(7, 0))
            bar_bg.pack_propagate(False)
            bar_fill = tk.Frame(bar_bg, bg=color, height=18)
            bar_fill.place(relx=0, rely=0, relwidth=rel, relheight=1.0)

    # ── Szöveges szavazás megjelenítése ───────────────────────────────────
    def _render_text(self, text_votes: list, total: int):
        self._clear_votes()

        if not text_votes:
            tk.Label(self.votes_outer, text="Még nincs szöveges válasz...",
                     bg=BG, fg=SUBTEXT, font=("Segoe UI", 13)).pack(pady=40)
            return

        canvas = tk.Canvas(self.votes_outer, bg=BG, highlightthickness=0)
        sb = ttk.Scrollbar(self.votes_outer, orient="vertical",
                           command=canvas.yview)
        inner = tk.Frame(canvas, bg=BG)
        inner.bind("<Configure>",
                   lambda e: canvas.configure(
                       scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=inner, anchor="nw")
        canvas.configure(yscrollcommand=sb.set)
        canvas.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        canvas.bind_all("<MouseWheel>",
                        lambda e: canvas.yview_scroll(
                            -1 * (e.delta // 120), "units"))

        for i, (nev, szoveg) in enumerate(reversed(text_votes)):
            color = BAR_COLORS[i % len(BAR_COLORS)]
            card  = tk.Frame(inner, bg=CARD_BG, pady=8, padx=14)
            card.pack(fill="x", pady=4, padx=2)
            tk.Label(card, text=f"#{i + 1}   {nev}", bg=CARD_BG, fg=color,
                     font=("Segoe UI", 10, "bold"), anchor="w").pack(fill="x")
            tk.Label(card, text=szoveg, bg=CARD_BG, fg=TEXT,
                     font=("Segoe UI", 11), anchor="w",
                     wraplength=850, justify="left").pack(fill="x")

    # ── Frissítés (1 mp-ként, főszálon) ──────────────────────────────────
    def _refresh(self):
        with state_lock:
            snap = {
                "question":    state["question"],
                "type":        state["type"],
                "counts":      dict(state["counts"]),
                "text_votes":  list(state["text_votes"]),
                "total":       state["total"],
                "last_update": state["last_update"],
            }
        with conn_lock:
            cur = active_conn
        with LOG_LOCK:
            log_snap = list(LOG_LINES)

        # Státuszsor
        self.lbl_tcp.config(
            text=f"TCP :{self.tcp_port}  max={self.max_conn}  overflow={self.overflow}")
        self.lbl_http.config(text=f"HTTP :{self.http_port}  (Node.js)")
        self.lbl_conn.config(text=f"  Aktív: {cur}")
        self.lbl_time.config(text=datetime.now().strftime("%Y-%m-%d  %H:%M:%S"))

        # Kérdés
        if snap["question"]:
            self.lbl_question.config(text=snap["question"], fg=YELLOW)
        else:
            self.lbl_question.config(
                text="Várakozás szavazásra...", fg=SUBTEXT)

        # Összesítő szám
        total = snap["total"]
        if total:
            self.lbl_total.config(text=f"{total} szavazat összesen",
                                  fg=GREEN)
        else:
            self.lbl_total.config(text="", fg=SUBTEXT)

        # Eredmények — csak ha változott (teljesítmény)
        new_keys = (snap["type"],
                    tuple(sorted(snap["counts"].items())),
                    tuple(snap["text_votes"]))
        if new_keys != self._prev_keys:
            self._prev_keys = new_keys
            if snap["type"] == "choice":
                self._render_choice(snap["counts"], total)
            else:
                self._render_text(snap["text_votes"], total)

        # Napló
        if log_snap:
            self.lbl_log.config(text="\n".join(log_snap[-5:]))

    def _schedule_refresh(self):
        try:
            self._refresh()
        except Exception:
            pass
        self.root.after(1000, self._schedule_refresh)


# ── Main ─────────────────────────────────────────────────────────────────────
def main():
    args = parse_args()

    # ── TCP szerver (Feladat 7 — raw socket, semaphore) ──────────────────
    sem = threading.Semaphore(args.max_conn)
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("0.0.0.0", args.port))
    srv.listen(args.max_conn)
    _log(f"TCP: port {args.port}, max {args.max_conn}, overflow={args.overflow}")

    threading.Thread(
        target=accept_loop,
        args=(srv, sem, args.overflow, args.max_conn),
        daemon=True, name="tcp-accept"
    ).start()

    # ── HTTP szerver (Feladat 6 — Node.js integráció) ───────────────────
    threading.Thread(
        target=run_http_server,
        args=(args.http_port,),
        daemon=True, name="http-server"
    ).start()

    # ── Tkinter GUI (főszál) ──────────────────────────────────────────────
    root = tk.Tk()
    DisplayApp(root, args.port, args.http_port, args.max_conn, args.overflow)
    try:
        root.mainloop()
    except KeyboardInterrupt:
        pass
    finally:
        srv.close()


if __name__ == "__main__":
    main()
