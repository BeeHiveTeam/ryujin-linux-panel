from datetime import datetime
import gzip
import json
import logging
import os
import sqlite3
import tempfile
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl
import cooling
import lcd_power
from telemetry import sensors
from workload import WorkloadSampler
from history_store import DAY, PWM_FIELDS, HistoryStore, default_path, finite_number
from host_inventory import read_host
from openrgb_inventory import ProtocolError, ZoneConflict, change_zone, read_inventory
from hardware import (AURA_ID, LCD_ID, device_status, open_hid, send_report,
                      hid_command, HardwareWritesDisabled, WRITE_BLOCK_REASON)
from validation import validate_lcd, parse_request

PORT = 18765
ALTERNATE_TUNNEL_PORT = 28765
HISTORY = deque(maxlen=360)
LOCK = threading.Lock()
CURRENT_PWM_PERCENT = None
PWM_LIMITS = {}


def latest_sample():
    with LOCK:
        return HISTORY[-1] if HISTORY else None


ARCHIVE = HistoryStore(default_path())
ARCHIVE_ERROR = False
ARCHIVE_EXCEPTIONS = (OSError, sqlite3.Error)
AURA_LOCK = threading.Lock()
LCD_LOCK = threading.RLock()
LCD_METRICS = (
    ("cpu", "CPU", ".1f", "℃"),
    ("liquid", "Coolant", ".1f", "℃"),
    ("pump", "Pump", ".0f", " RPM"),
    ("fan1", "Radiator 1", ".0f", " RPM"),
)
# Display-only commands from the Polylux Ryujin II driver.
# https://github.com/vladulus/polylux/blob/main/polylux/drivers/ryujin_lcd/driver.py
LCD_MONITOR_LAYOUT = bytes.fromhex("ec520003020200000000ffffff00ffffff00ffffff")
LCD_STATE = {"mode": None, "error": None}
PROFILE = Path(__file__).with_name("lcd-profile.json")
LCD_TEXT = "RYUJIN II"

def save_profile():
    # Exclusive creation prevents symlink substitution and starts with mode 0600.
    fd, name = tempfile.mkstemp(prefix=".lcd-profile-", dir=PROFILE.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump({"mode": LCD_STATE["mode"], "text": LCD_TEXT}, stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, PROFILE)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def send_text_slots(fd, entries):
    for slot, (label, value) in enumerate(entries):
        report = bytes((0xEC, 0x53, slot)) + label.encode("ascii").ljust(36, b"\0")
        hid_command(fd, report + value.encode("ascii"))
    hid_command(fd, LCD_MONITOR_LAYOUT)

def send_custom(fd, mode):
    now = datetime.now().astimezone()
    entries = [("Time", now.strftime("%H:%M:%S")), ("Date", now.strftime("%Y-%m-%d")),
               ("Timezone", now.strftime("%z")), ("", "")]
    if mode == "text":
        entries = [("", LCD_TEXT[i:i+24]) for i in range(0, 96, 24)]
    send_text_slots(fd, entries)

UI_FILES = {
    "/": (Path(__file__).with_name("index.html"), "text/html; charset=utf-8"),
    "/panel.css": (Path(__file__).with_name("panel.css"), "text/css; charset=utf-8"),
    "/i18n.js": (Path(__file__).with_name("i18n.js"), "text/javascript; charset=utf-8"),
}
STYLESHEET_LINK = b'<link rel="stylesheet" href="/panel.css">'
LANGUAGE_SCRIPT = b'<script src="/i18n.js"></script>'


def archive_health(error=None):
    global ARCHIVE_ERROR
    with LOCK:
        changed = ARCHIVE_ERROR != (error is not None)
        ARCHIVE_ERROR = error is not None
    if changed:
        if error is not None:
            logging.warning("Telemetry archive unavailable: %s", error)
        else:
            logging.info("Telemetry archive available again")


def restore_history():
    global CURRENT_PWM_PERCENT
    try:
        readings = ARCHIVE.recent(time.time())
    except ARCHIVE_EXCEPTIONS as error:
        archive_health(error)
        return
    with LOCK:
        HISTORY.clear()
        HISTORY.extend(readings)
        CURRENT_PWM_PERCENT = None


def sample():
    global CURRENT_PWM_PERCENT
    pending = deque(maxlen=DAY // 5 + 1)
    workloads = WorkloadSampler()
    retry_at = 0
    while True:
        try:
            reading = sensors()
        except (OSError, ValueError, ArithmeticError):
            logging.exception("Sensor sample unavailable")
            reading = {"time": time.time()}
        duty = reading.pop("pwm_percent", None)
        for channel, column in PWM_FIELDS.items():
            reading[column] = duty.get(channel) if duty else None
        with LOCK:
            CURRENT_PWM_PERCENT = duty
            HISTORY.append(reading)
        record = reading
        try:
            workload = workloads.read(reading["time"])
            if workload is not None:
                # Keep process details out of the frequently polled live-status response.
                payload = json.dumps(workload, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
                record = {**reading, "workload_json": payload}
        except (OSError, ValueError, ArithmeticError, TypeError, RecursionError):
            logging.exception("Workload sample unavailable")
        pending.append(record)
        if time.monotonic() >= retry_at:
            try:
                ARCHIVE.save(pending, time.time())
            except ARCHIVE_EXCEPTIONS as error:
                archive_health(error)
                retry_at = time.monotonic() + 30
            else:
                pending.clear()
                archive_health()
                retry_at = 0
        time.sleep(5)


def set_aura(color):
    off = color == "off"
    rgb = bytes(3) if off else bytes.fromhex(color)
    with AURA_LOCK:
        fd = open_hid(AURA_ID)
        try:
            firmware = hid_command(fd, (0xEC, 0x82), 64)[2:19]
            table = hid_command(fd, (0xEC, 0xB0), 64)[4:]
            led_count = table[0x1B]
            rgb_headers = table[0x1D]
            onboard = led_count - rgb_headers
            if not (1 <= onboard <= led_count <= 20 and table[2] <= 8):
                raise OSError("Неизвестная конфигурация зоны подсветки")
            effect_channel = table[2] if firmware.startswith(b"AULA3-AR32") else 0
            if off:
                # OpenRGB Aura MODE_OFF=0; all discovered effect channels.
                for channel in range(table[2] + 1):
                    send_report(fd, (0xEC, 0x35, channel, 0, 0, 0))
                return
            # Aura USB direct mode, fixed mainboard zone. No flash commit.
            send_report(fd, (0xEC, 0x35, effect_channel, 0, 0, 0xFF))
            send_report(fd, bytes((0xEC, 0x40, 0x84, 0, onboard)) + rgb * onboard)
        finally:
            os.close(fd)


def send_lcd_readings(fd):
    with LOCK:
        reading = HISTORY[-1] if HISTORY else {}
    if time.time() - reading.get("time", 0) > 20:
        raise OSError("Нет свежих показаний датчиков")
    for slot, (key, label, precision, unit) in enumerate(LCD_METRICS):
        value = reading.get(key)
        display = "--" if value is None else format(value, precision) + unit
        report = bytes((0xEC, 0x53, slot)) + label.encode("ascii").ljust(36, b"\0")
        hid_command(fd, report + display.encode("utf-8"))
    hid_command(fd, LCD_MONITOR_LAYOUT)


def set_lcd(selection, text=None):
    global LCD_TEXT
    validate_lcd(selection, LCD_TEXT if text is None else text)
    with LCD_LOCK:
        fd = None
        previous_text = LCD_TEXT
        LCD_STATE.update(mode=None, error=None)
        try:
            fd = open_hid(LCD_ID)
            if text is not None:
                LCD_TEXT = text
            # Ryujin II settings from Polylux USB captures: b6=1 disables
            # display, b8=0 and b12/b13=0 disable display/standby lighting.
            settings = bytearray.fromhex("ec5c0100640000641400000000000000")
            if selection == "off":
                settings[6] = 1
                settings[8] = 0
            hid_command(fd, settings)
            if selection == "off":
                pass
            elif selection in ("monitor", "clock", "text"):
                hid_command(fd, (0xEC, 0x51, 0x21))
                if selection == "monitor":
                    send_lcd_readings(fd)
                else:
                    send_custom(fd, selection)
            else:
                hid_command(fd, (0xEC, 0x5D, 0, 1, 0x14, 0, selection, 5))
                hid_command(fd, (0xEC, 0x51, 0x14, 0, selection))
            LCD_STATE["mode"] = selection
            save_profile()
        except (OSError, ValueError) as error:
            LCD_TEXT = previous_text
            LCD_STATE["mode"] = None
            LCD_STATE["error"] = str(error)
            raise
        finally:
            if fd is not None:
                os.close(fd)


def update_lcd():
    # Do not replay experimental settings on startup. Keep the profile for later.
    if PROFILE.exists():
        with LCD_LOCK:
            LCD_STATE.update(mode=None, error="Сохранённый профиль не применён: " + WRITE_BLOCK_REASON)
    while True:
        time.sleep(5)
        with LCD_LOCK:
            if LCD_STATE["mode"] not in ("monitor", "clock"):
                continue
            try:
                fd = open_hid(LCD_ID)
                try:
                    if LCD_STATE["mode"] == "monitor":
                        send_lcd_readings(fd)
                    else:
                        send_custom(fd, "clock")
                finally:
                    os.close(fd)
            except OSError as error:
                LCD_STATE.update(mode=None, error=str(error))


class BoundedHTTPServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.slots = threading.BoundedSemaphore(8)

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()


def accepts_gzip(header):
    wildcard = False
    for offer in header.lower().split(","):
        coding, *parameters = offer.strip().split(";")
        coding = coding.strip()
        if coding not in ("gzip", "*"):
            continue
        allowed = True
        for parameter in parameters:
            name, _, value = parameter.partition("=")
            if name.strip() == "q":
                try:
                    allowed = 0 < float(value) <= 1
                except ValueError:
                    allowed = False
        if coding == "gzip":
            return allowed
        wildcard = allowed
    return wildcard


def unique_fields(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON field")
    return result


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        # A browser can open the SSH channel before it sends its first HTTP request.
        self.connection.settimeout(20)

    def reply(self, code, body, content_type):
        compressible = self.command == "GET" and code == 200 and len(body) >= 1024
        compressed = compressible and accepts_gzip(self.headers.get("Accept-Encoding", ""))
        if compressed:
            body = gzip.compress(body, compresslevel=1, mtime=0)
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        if compressible:
            self.send_header("Vary", "Accept-Encoding")
        if compressed:
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        self.wfile.write(body)

    def reply_json(self, code, data):
        self.reply(code, json.dumps(data, separators=(",", ":")).encode(), "application/json")

    def live_status(self, query):
        cursor = None
        if query:
            try:
                pairs = parse_qsl(query, strict_parsing=True, max_num_fields=1)
                if len(pairs) != 1 or pairs[0][0] != "after":
                    raise ValueError
                cursor = float(pairs[0][1])
                if not finite_number(cursor) or cursor < 0:
                    raise ValueError
            except ValueError:
                self.reply_json(400, {"error": "Некорректное время последнего замера."})
                return
        with LOCK:
            readings = list(HISTORY)
            archive_error = ARCHIVE_ERROR
            pwm_percent = CURRENT_PWM_PERCENT
        oldest = readings[0]["time"] if readings else None
        matched = None
        if cursor is not None:
            for index, row in enumerate(readings):
                if row["time"] == cursor:
                    matched = cursor
                    readings = readings[index + 1:]
                    break
        with LCD_LOCK:
            lcd_state = dict(LCD_STATE)
        self.reply_json(200, {
            "samples": readings, "after": matched, "oldest": oldest,
            "server_time": time.time(),
            "pwm_limits": PWM_LIMITS,
            "pwm_percent": pwm_percent, "archive_error": archive_error,
            "aura": device_status(AURA_ID), "lcd": {**device_status(LCD_ID), **lcd_state},
        })

    def valid_host(self):
        hosts = self.headers.get_all("Host", [])
        return len(hosts) == 1 and hosts[0] in {
            f"{name}:{port}" for name in ("localhost", "127.0.0.1")
            for port in (PORT, ALTERNATE_TUNNEL_PORT)
        }

    def do_GET(self):
        if not self.valid_host():
            self.send_error(403)
        elif self.path in UI_FILES or self.path in ("/?lang=en", "/?lang=ru"):
            asset = self.path.partition("?")[0]
            path, content_type = UI_FILES[asset]
            try:
                body = path.read_bytes()
                if asset == "/":
                    css = UI_FILES["/panel.css"][0].read_bytes()
                    body = body.replace(STYLESHEET_LINK, b"<style>\n" + css + b"\n</style>", 1)
                    messages = UI_FILES["/i18n.js"][0].read_bytes()
                    body = body.replace(LANGUAGE_SCRIPT, b"<script>\n" + messages + b"\n</script>", 1)
            except OSError:
                self.send_error(503, "Panel asset unavailable")
                return
            self.reply(200, body, content_type)
        elif self.path == "/api/hardware":
            self.reply_json(200, read_host())
        elif self.path == "/api/lcd/power":
            self.reply_json(*lcd_power.call_service("read"))
        elif self.path == "/api/openrgb":
            try:
                devices = read_inventory()
            except OSError:
                self.reply_json(503, {"error": "Нет ответа от локального OpenRGB SDK."})
            except ProtocolError:
                self.reply_json(503, {"error": "Не удалось прочитать список OpenRGB. Обновите его ещё раз."})
            else:
                self.reply_json(200, {"devices": devices})
        elif self.path.partition("?")[0] == "/api/status":
            self.live_status(self.path.partition("?")[2])
        elif self.path in ("/api/history/24h", "/api/history/24h.csv"):
            csv_export = self.path.endswith(".csv")
            try:
                data = ARCHIVE.day_csv(time.time()) if csv_export else ARCHIVE.day(time.time())
            except ARCHIVE_EXCEPTIONS:
                self.reply_json(503, {"error": "Архив показаний временно недоступен."})
            else:
                if csv_export:
                    self.reply(200, data, "text/csv; charset=utf-8")
                else:
                    self.reply_json(200, data)
        elif self.path.partition("?")[0] == "/api/history/peak":
            try:
                pairs = parse_qsl(self.path.partition("?")[2], strict_parsing=True, max_num_fields=1)
                if len(pairs) != 1 or pairs[0][0] != "time":
                    raise ValueError
                stamp = float(pairs[0][1])
                if not finite_number(stamp):
                    raise ValueError
            except ValueError:
                self.reply_json(400, {"error": "Укажите время одного замера."})
                return
            try:
                window = ARCHIVE.peak_window(stamp, time.time())
            except ARCHIVE_EXCEPTIONS:
                self.reply_json(503, {"error": "Архив показаний временно недоступен."})
            else:
                if window is None:
                    self.reply_json(404, {"error": "Этого замера нет в суточном архиве."})
                else:
                    self.reply_json(200, window)
        else:
            self.send_error(404)

    def do_POST(self):
        self.connection.settimeout(5)
        if self.path not in {"/api/aura", "/api/lcd", "/api/openrgb/zone", "/api/openrgb/direct", "/api/cooling"}:
            self.send_error(404)
            return
        if (not self.valid_host() or self.headers.get_all("Origin") != ["http://" + self.headers["Host"]]
                or self.headers.get_all("Content-Type") != ["application/json"]):
            self.send_error(403)
            return
        try:
            if self.headers.get("Transfer-Encoding") or len(self.headers.get_all("Content-Length", [])) != 1:
                raise ValueError
            length = int(self.headers.get("Content-Length", "0"))
            if not 1 <= length <= 1024:
                raise ValueError
            body = self.rfile.read(length)
            if len(body) != length:
                raise ValueError
            data = json.loads(body, object_pairs_hook=unique_fields)
            if not isinstance(data, dict):
                raise ValueError
        except (ValueError, OSError, RecursionError):
            self.reply_json(400, {"error": "Некорректный запрос"})
            return
        if self.path == "/api/cooling":
            self.reply_json(*cooling.apply(data, PWM_LIMITS, latest_sample))
            return
        try:
            value = parse_request(self.path, data)
        except ValueError as error:
            self.reply_json(400, {"error": str(error)})
            return
        try:
            if self.path.startswith("/api/openrgb/"):
                result = change_zone(*value)
                self.reply_json(200, result)
                return
            elif self.path == "/api/lcd":
                if value[0] in ("on", "off"):
                    self.reply_json(*lcd_power.call_service(value[0]))
                    return
                set_lcd(value[0], value[1])
            else:
                set_aura(value)
        except ZoneConflict as error:
            self.reply_json(409, {"error": str(error)})
            return
        except ProtocolError:
            self.reply_json(503, {"error": "Нет подтверждения от OpenRGB. Обновите список зон."})
            return
        except HardwareWritesDisabled as error:
            self.reply_json(503, {"error": str(error)})
            return
        except PermissionError:
            self.reply_json(503, {"error": "Нужно выдать приложению доступ к USB через udev"})
            return
        except OSError as error:
            message = "Связь с OpenRGB прервалась. Обновите список зон." if self.path.startswith("/api/openrgb/") else str(error)
            self.reply_json(503, {"error": message})
            return
        self.reply_json(200, {"sent": True})


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--manual-pwm-min", action="append", default=[], metavar="CHANNEL=PERCENT")
    args = parser.parse_args()
    if args.manual_pwm_min and os.geteuid() == 0:
        parser.error("Do not run PWM control as root")
    PWM_LIMITS = cooling.parse_limits(args.manual_pwm_min)
    restore_history()
    threading.Thread(target=sample, daemon=True).start()
    threading.Thread(target=update_lcd, daemon=True).start()
    server = BoundedHTTPServer(("127.0.0.1", PORT), Handler)
    server.serve_forever()
