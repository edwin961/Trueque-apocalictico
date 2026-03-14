#!/usr/bin/env python3
# ═══════════════════════════════════════════════════════
#  Trueque Apocalíptico — Bridge v2
#
#  Modos:
#    - SIMULADO (sin micro:bit): genera trades falsos automáticamente
#    - REAL     (con micro:bit): conecta por serial USB
#
#  Deploy en Render:
#    - Runtime: Python 3
#    - Build command: pip install -r requirements.txt
#    - Start command: python bridge.py
#    - Variables de entorno: PORT (Render lo pone automático)
#
#  Uso local:
#    python bridge.py                      # modo simulado
#    python bridge.py --port /dev/ttyACM0  # con micro:bit
# ═══════════════════════════════════════════════════════

import asyncio
import json
import os
import argparse
import threading
import time
import random
import string
from datetime import datetime

import websockets

# Importar serial sólo si está disponible
try:
    import serial
    import serial.tools.list_ports
    SERIAL_AVAILABLE = True
except ImportError:
    SERIAL_AVAILABLE = False

# ── Config ──────────────────────────────────────────────
WS_HOST  = "0.0.0.0"                        # escuchar en todas las interfaces
WS_PORT  = int(os.environ.get("PORT", 8765)) # Render inyecta PORT automáticamente
BAUD     = 115200
SIMULATE = True   # se pone False si hay micro:bit conectada

# ── Estado global ────────────────────────────────────────
connected_clients = set()
serial_port       = None
user_map          = {}       # websocket → username
pending_sim_trade = None     # trade simulado esperando respuesta

# ── Datos de simulación ──────────────────────────────────
SIM_USERS  = ["survivor_7", "trader_x", "ghost_22", "nomad_44", "farmer_9"]
SIM_OFFERS = [
    ("Lata combustible 5L",  "Antibióticos ×3"),
    ("Radio portátil",        "Raciones ×10"),
    ("Mapa zona norte",       "Linterna + pilas"),
    ("Agua purificada ×5",   "Semillas ×20"),
    ("Kit primeros auxilios", "Cuerdas 20m"),
    ("Cargador solar",        "Comida enlatada ×8"),
]

def log(msg):
    ts = datetime.now().strftime("%H:%M:%S")
    print(f"[{ts}] {msg}", flush=True)

def gen_id():
    return ''.join(random.choices(string.digits, k=4))

# ── Broadcast a todos los clientes WebSocket ─────────────
async def broadcast(data: dict):
    if not connected_clients:
        return
    msg  = json.dumps(data)
    dead = set()
    for ws in list(connected_clients):
        try:
            await ws.send(msg)
        except Exception:
            dead.add(ws)
    connected_clients.difference_update(dead)

# ── Enviar a la micro:bit por serial ─────────────────────
def serial_send(data: dict):
    global serial_port
    if serial_port and serial_port.is_open:
        try:
            serial_port.write((json.dumps(data) + "\n").encode("utf-8"))
        except Exception as e:
            log(f"Serial write error: {e}")

# ── Hilo: leer serial → broadcast WebSocket ──────────────
def serial_reader(loop):
    while True:
        try:
            if serial_port and serial_port.is_open:
                raw = serial_port.readline()
                if raw:
                    line = raw.decode("utf-8", errors="ignore").strip()
                    if not line:
                        continue
                    try:
                        msg = json.loads(line)
                        log(f"micro:bit → web: {msg}")
                        asyncio.run_coroutine_threadsafe(
                            broadcast({"source": "microbit", **msg}), loop
                        )
                    except json.JSONDecodeError:
                        log(f"micro:bit raw: {line}")
            else:
                time.sleep(1)
        except Exception as e:
            log(f"Serial read error: {e}")
            time.sleep(2)

# ── Simulador de radio trades ─────────────────────────────
async def radio_simulator():
    """
    Cada 20–40 segundos genera un trade simulado de radio
    y lo envía a todos los clientes conectados,
    como si otra micro:bit lo hubiera transmitido.
    """
    await asyncio.sleep(8)   # esperar a que alguien se conecte
    while True:
        wait = random.randint(20, 40)
        await asyncio.sleep(wait)

        if not connected_clients:
            continue

        offer, want  = random.choice(SIM_OFFERS)
        sender       = random.choice(SIM_USERS)
        trade_id     = gen_id()

        sim_event = {
            "source": "microbit",
            "event":  "trade_received",
            "id":     trade_id,
            "from":   sender,
            "offer":  offer,
            "want":   want,
            "_sim":   True,   # marca que es simulado
        }
        log(f"[SIM] Trade radio: {sender} ofrece '{offer}' por '{want}' (id:{trade_id})")
        await broadcast(sim_event)

# ── Manejador WebSocket por cliente ──────────────────────
async def ws_handler(websocket):
    connected_clients.add(websocket)
    addr = websocket.remote_address
    log(f"Cliente conectado: {addr}")

    # Estado inicial
    mb_status = "connected" if (not SIMULATE and serial_port and serial_port.is_open) else (
        "simulated" if SIMULATE else "disconnected"
    )
    await websocket.send(json.dumps({
        "source":   "bridge",
        "event":    "status",
        "microbit": mb_status,
        "simulate": SIMULATE,
    }))

    try:
        async for raw in websocket:
            try:
                msg = json.loads(raw)
                cmd = msg.get("cmd", "")
                log(f"web → bridge ({cmd}): {msg}")

                if cmd == "identify":
                    user_map[websocket] = msg.get("user", "?")
                    if not SIMULATE:
                        serial_send({"cmd": "set_user", "user": msg.get("user", "")})
                    log(f"Usuario: {user_map[websocket]}")

                elif cmd == "send_trade":
                    if SIMULATE:
                        # Simular que el trade se envió y llega a otro dispositivo
                        await asyncio.sleep(1.5)
                        await broadcast({
                            "source": "microbit",
                            "event":  "radio_sent",
                            "id":     msg.get("id", ""),
                            "_sim":   True,
                        })
                        # Simular respuesta aleatoria después de unos segundos
                        asyncio.create_task(simulate_trade_response(
                            msg.get("id", ""), msg.get("from", "?")
                        ))
                    else:
                        serial_send({
                            "cmd":   "send_trade",
                            "id":    msg.get("id", ""),
                            "from":  msg.get("from", ""),
                            "offer": msg.get("offer", ""),
                            "want":  msg.get("want", ""),
                        })

                elif cmd == "respond_trade":
                    if SIMULATE:
                        accepted = msg.get("accepted", False)
                        await asyncio.sleep(0.5)
                        await broadcast({
                            "source":   "microbit",
                            "event":    "trade_confirmed_local",
                            "id":       msg.get("id", ""),
                            "accepted": accepted,
                            "_sim":     True,
                        })
                    else:
                        serial_send({
                            "cmd":      "send_response",
                            "id":       msg.get("id", ""),
                            "accepted": msg.get("accepted", False),
                        })

                elif cmd == "broadcast":
                    await broadcast({
                        "source":  "web",
                        "event":   "broadcast",
                        "from":    user_map.get(websocket, "?"),
                        "payload": msg.get("payload", {}),
                    })

            except json.JSONDecodeError:
                log(f"JSON inválido: {raw}")

    except websockets.exceptions.ConnectionClosed:
        pass
    finally:
        connected_clients.discard(websocket)
        user_map.pop(websocket, None)
        log(f"Cliente desconectado: {addr}")

async def simulate_trade_response(trade_id, original_sender):
    """Simula que otro nodo responde al trade enviado."""
    await asyncio.sleep(random.randint(5, 12))
    accepted  = random.random() > 0.35   # 65% aceptación
    responder = random.choice(SIM_USERS)
    await broadcast({
        "source":   "microbit",
        "event":    "trade_response",
        "id":       trade_id,
        "from":     responder,
        "accepted": accepted,
        "_sim":     True,
    })
    log(f"[SIM] Respuesta de {responder}: {'ACEPTADO' if accepted else 'RECHAZADO'} (id:{trade_id})")

# ── Auto-detectar micro:bit ──────────────────────────────
def find_microbit_port():
    if not SERIAL_AVAILABLE:
        return None
    ports = serial.tools.list_ports.comports()
    for p in ports:
        desc = (p.description or "").lower()
        mfr  = (p.manufacturer or "").lower()
        if "microbit" in desc or "micro:bit" in desc or "arm" in mfr or "mbed" in mfr:
            return p.device
        if getattr(p, 'vid', None) == 0x0D28 and getattr(p, 'pid', None) == 0x0204:
            return p.device
    return None

# ── Main ─────────────────────────────────────────────────
async def main(port):
    global serial_port, SIMULATE

    if port and SERIAL_AVAILABLE:
        try:
            serial_port = serial.Serial(port, BAUD, timeout=1)
            SIMULATE    = False
            log(f"✓ micro:bit conectada en {port} — modo REAL")
        except Exception as e:
            log(f"No se pudo abrir {port}: {e} — modo SIMULADO")
            SIMULATE = True
    else:
        if not SERIAL_AVAILABLE:
            log("pyserial no instalado — modo SIMULADO")
        else:
            log("No se encontró micro:bit — modo SIMULADO")
        SIMULATE = True

    if SIMULATE:
        log("★ MODO SIMULADO: trades de radio generados automáticamente cada 20–40s")

    # Hilo serial (sólo en modo real)
    if not SIMULATE and serial_port:
        loop = asyncio.get_event_loop()
        threading.Thread(target=serial_reader, args=(loop,), daemon=True).start()

    # Simulador de radio (sólo en modo sim)
    if SIMULATE:
        asyncio.create_task(radio_simulator())

    log(f"WebSocket escuchando en ws://0.0.0.0:{WS_PORT}")
    if SIMULATE:
        log("Abre home.html y conecta. Recibirás trades simulados automáticamente.")

    async with websockets.serve(ws_handler, WS_HOST, WS_PORT):
        await asyncio.Future()

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Trueque Apocalíptico — Bridge")
    parser.add_argument("--port", default=None,
                        help="Puerto serial de la micro:bit (ej: COM3, /dev/ttyACM0)")
    args   = parser.parse_args()
    port   = args.port or find_microbit_port()

    try:
        asyncio.run(main(port))
    except KeyboardInterrupt:
        log("Bridge detenido.")
        if serial_port and serial_port.is_open:
            serial_port.close()