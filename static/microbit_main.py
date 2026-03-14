# ═══════════════════════════════════════════════════════
#  Trueque Apocalíptico — micro:bit v2
#  Flashear con: https://python.microbit.org/v/3
#  o arrastrar el .hex generado a la micro:bit
# ═══════════════════════════════════════════════════════
from microbit import *
import radio
import json

# ── Config ──────────────────────────────────────────────
radio.config(channel=7, power=7, length=251)
radio.on()

# Estado local
pending_trade = None   # trade recibido esperando confirmación
my_user       = ""     # se asigna desde el bridge por serial

# ── Helpers ─────────────────────────────────────────────
def show_scroll(text):
    display.scroll(text, delay=80, wait=False)

def show_icon(name):
    if name == "ok":
        display.show(Image.YES)
    elif name == "no":
        display.show(Image.NO)
    elif name == "send":
        display.show(Image.ARROW_E)
    elif name == "wait":
        display.show(Image.CLOCK1)
    elif name == "heart":
        display.show(Image.HEART)
    else:
        display.clear()

def send_serial(obj):
    """Envía JSON al bridge Python via serial USB."""
    print(json.dumps(obj))

def send_radio(obj):
    """Transmite JSON por radio a otras micro:bits."""
    try:
        radio.send(json.dumps(obj))
    except Exception:
        pass  # mensaje demasiado largo, ignorar

def parse_msg(raw):
    """Intenta parsear JSON, retorna None si falla."""
    try:
        return json.loads(raw)
    except Exception:
        return None

# ── Pantalla de inicio ───────────────────────────────────
display.show(Image.HEART)
sleep(800)
display.scroll("TA v2", delay=80)
display.clear()

# ── Loop principal ───────────────────────────────────────
while True:

    # 1) Leer comandos desde el bridge (serial USB)
    if uart.any():
        raw = uart.readline()
        if raw:
            try:
                line = raw.decode("utf-8").strip()
                msg  = parse_msg(line)
                if msg:
                    cmd = msg.get("cmd", "")

                    # El bridge nos dice quién somos
                    if cmd == "set_user":
                        my_user = msg.get("user", "")
                        show_scroll(my_user)

                    # Bridge nos pide enviar un trade por radio
                    elif cmd == "send_trade":
                        trade_data = {
                            "type":  "trade_offer",
                            "id":    msg.get("id", ""),
                            "from":  msg.get("from", ""),
                            "offer": msg.get("offer", ""),
                            "want":  msg.get("want", ""),
                        }
                        send_radio(trade_data)
                        show_icon("send")
                        sleep(400)
                        display.clear()
                        # Confirmar al bridge que se envió
                        send_serial({"event": "radio_sent", "id": msg.get("id", "")})

                    # Bridge nos pide enviar respuesta de aceptar/rechazar
                    elif cmd == "send_response":
                        resp_data = {
                            "type":     "trade_response",
                            "id":       msg.get("id", ""),
                            "from":     my_user,
                            "accepted": msg.get("accepted", False),
                        }
                        send_radio(resp_data)
                        icon = "ok" if msg.get("accepted") else "no"
                        show_icon(icon)
                        sleep(600)
                        display.clear()

            except Exception:
                pass

    # 2) Leer mensajes de radio de otras micro:bits
    incoming = radio.receive()
    if incoming:
        msg = parse_msg(incoming)
        if msg:
            mtype = msg.get("type", "")

            # Recibimos una oferta de trade
            if mtype == "trade_offer":
                pending_trade = msg
                # Mostrar en LED y notificar al bridge/web
                offer_short = msg.get("offer", "?")[:6]
                show_scroll(offer_short)
                show_icon("wait")
                # Notificar al bridge
                send_serial({
                    "event":  "trade_received",
                    "id":     msg.get("id", ""),
                    "from":   msg.get("from", ""),
                    "offer":  msg.get("offer", ""),
                    "want":   msg.get("want", ""),
                })

            # Recibimos respuesta a un trade que enviamos
            elif mtype == "trade_response":
                accepted = msg.get("accepted", False)
                show_icon("ok" if accepted else "no")
                sleep(1000)
                display.clear()
                pending_trade = None
                send_serial({
                    "event":    "trade_response",
                    "id":       msg.get("id", ""),
                    "from":     msg.get("from", ""),
                    "accepted": accepted,
                })

    # 3) Botones físicos — sólo activos si hay trade pendiente
    if pending_trade:
        if button_a.was_pressed():
            # ACEPTAR
            show_icon("ok")
            sleep(600)
            display.clear()
            resp = {
                "type":     "trade_response",
                "id":       pending_trade.get("id", ""),
                "from":     my_user,
                "accepted": True,
            }
            send_radio(resp)
            send_serial({
                "event":    "trade_confirmed_local",
                "id":       pending_trade.get("id", ""),
                "accepted": True,
            })
            pending_trade = None

        elif button_b.was_pressed():
            # RECHAZAR
            show_icon("no")
            sleep(600)
            display.clear()
            resp = {
                "type":     "trade_response",
                "id":       pending_trade.get("id", ""),
                "from":     my_user,
                "accepted": False,
            }
            send_radio(resp)
            send_serial({
                "event":    "trade_confirmed_local",
                "id":       pending_trade.get("id", ""),
                "accepted": False,
            })
            pending_trade = None

    sleep(50)