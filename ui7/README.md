# Feladat 7 — Kijelző alkalmazás (raw socket + tkinter GUI)

## Leírás

Raw TCP socket alapú kijelző szerver **tkinter GUI ablakkal** és **Node.js integrációval**:

- `socket.listen()` + `socket.accept()` ciklus
- Minden kapcsolathoz **külön thread** (`threading.Thread`)
- **Korlátozott kapcsolatszám** (`threading.Semaphore`)
- Erőforrás-hiány esetén két viselkedés:
  - **`reset`** — új kapcsolat azonnal lezárul (TCP RST)
  - **`wait`**  — új kapcsolat vár amíg felszabadul egy slot
- **HTTP végpont** (port 5001) — a fő Node.js szerver (`/api/vote`) automatikusan ide küldi a szavazatokat
- **Tkinter GUI** — élő progress bar-os eredménymegjelenítő ablak

Referencia: https://beej.us/guide/bgnet/
 
## Fájlok

| Fájl | Leírás |
|------|--------|
| `display_server.py` | Szerver: TCP listen/accept + HTTP + tkinter GUI |
| `display_client.py` | Tesztelő kliens (szavazat küldés, overflow teszt) |

## Indítás

```bash
# Alapértelmezett (TCP: 5002, HTTP: 5001, max 5 kapcsolat, overflow=reset)
python ui7/display_server.py

# Egyedi beállítások
python ui7/display_server.py --port 5002 --http-port 5001 --max-conn 3 --overflow reset
python ui7/display_server.py --port 5002 --http-port 5001 --max-conn 3 --overflow wait
```

## Tesztelés

```bash
# Egyszeri szavazat (TCP, port 5002)
python ui7/display_client.py --vote A --name "Kiss Béla"

# Kérdés megadásával
python ui7/display_client.py --question "Mi a kedvenc szín?" --vote Kék

# Szöveges válasz
python ui7/display_client.py --vote "Nagyon jó volt" --type text --name "Nagy Anna"

# Overflow teszt: 10 párhuzamos kapcsolat (max-conn=3 esetén látható a viselkedés)
python ui7/display_client.py --spam 10
```

## Protokollok

**TCP (port 5002) — Feladat 7 raw socket:**
```json
{"nev":"Kiss Béla","szavazat":"A","kerdes":"Mi a kedvenc szín?","tipus":"choice"}
```
Szerver válasza: `OK` vagy `ERR <leírás>`

**HTTP (port 5001) — Node.js integráció:**
```
GET /update?nev=Kiss+Béla&szavazat=A&kerdes=Mi+a+kedvenc+szín?&tipus=choice
```
Válasz: `200 OK`

A `server/server.js` automatikusan erre a végpontra küldi a szavazatokat a `notifyDisplay()` függvényen keresztül (konfiguráció: `DISPLAY_URL=http://localhost:5001`).

## Socket implementáció összefoglalója

```
main()
  ├── TCP socket.socket(AF_INET, SOCK_STREAM)
  │     ├── setsockopt(SO_REUSEADDR)
  │     ├── bind("0.0.0.0", 5002)
  │     ├── listen(backlog)
  │     └── accept_loop()  ← daemon thread
  │           └── accept() → conn, addr
  │                 ├── [reset]  sem.acquire(blocking=False) → ha False: close+RST
  │                 └── [wait]   sem.acquire()               → blokkolva vár
  │                       └── handle_client(conn)  ← daemon thread
  │                             ├── recv() → JSON parse → _process_vote()
  │                             ├── send("OK\n")
  │                             └── finally: conn.close() ; sem.release()
  ├── HTTP HTTPServer("0.0.0.0", 5001)  ← daemon thread
  │     └── GET /update?... → _process_vote()
  └── tkinter mainloop()  ← főszál
        └── root.after(1000, _refresh)  ← GUI frissítés
```
