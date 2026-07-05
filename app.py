from flask import Flask, jsonify, Response, send_from_directory
import serial
import json
import threading
import cv2
import time
import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

app = Flask(__name__)


# ==========================
# CORS
# ==========================
# The dashboard's HTML/CSS/JS can be hosted elsewhere (e.g. GitHub
# Pages) while this Flask app runs on the Pi and only serves data
# (/telemetry, /video_feed). Browsers block that cross-origin request
# by default, so we explicitly allow it here.

@app.after_request
def add_cors_headers(response):
    response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Access-Control-Allow-Methods"] = "GET, OPTIONS"
    response.headers["Access-Control-Allow-Headers"] = "Content-Type"
    return response

# ==========================
# CAMERA
# ==========================

camera = cv2.VideoCapture(0)


def generate_frames():
    while True:
        success, frame = camera.read()

        if not success:
            time.sleep(0.03)
            continue

        ret, buffer = cv2.imencode(".jpg", frame)

        if not ret:
            continue

        yield (
            b"--frame\r\n"
            b"Content-Type: image/jpeg\r\n\r\n" +
            buffer.tobytes() +
            b"\r\n"
        )


# ==========================
# DEFAULT TELEMETRY
# ==========================

latest = {
    "temperature": 0,
    "humidity": 0,
    "pressure": 0,
    "altitude": 0,
    "latitude": 0,
    "longitude": 0,
    "pitch": 0,
    "roll": 0,
    "yaw": 0,
    "battery": 100,
    "voltage": 4.2,
    "packets": 0,
    "signal": 100,
    "gps_satellites": 0,
    "mission_time": 0,
    "status": "CONNECTED",
}

start_time = time.time()


def first_present(data, *keys):
    for key in keys:
        if key in data and data[key] is not None:
            return data[key]
    return None


def normalize_telemetry(data):
    normalized = dict(data)

    aliases = {
        "temperature": ("temperature", "temp"),
        "humidity": ("humidity", "hum"),
        "pressure": ("pressure", "pres"),
        "altitude": ("altitude", "alt"),
        "latitude": ("latitude", "lat"),
        "longitude": ("longitude", "lon"),
        "gps_satellites": ("gps_satellites", "sats"),
        "packets": ("packets", "packet"),
        "battery": ("battery", "batt"),
        "signal": ("signal", "rssi"),
    }

    for target, keys in aliases.items():
        value = first_present(data, *keys)
        if value is not None:
            normalized[target] = value

    return normalized


# ==========================
# SERIAL READER
# ==========================

SERIAL_PORT = "/dev/ttyUSB0"
SERIAL_BAUD = 115200
SERIAL_RETRY_SECONDS = 3


def serial_reader():
    global latest
    packet_count = 0

    while True:
        ser = None
        try:
            ser = serial.Serial(SERIAL_PORT, SERIAL_BAUD, timeout=1)
            print("ESP32 Connected")
            latest["status"] = "CONNECTED"
        except Exception as e:
            latest["status"] = "SERIAL_ERROR"
            print("Serial Error:", e, "- retrying in", SERIAL_RETRY_SECONDS, "s")
            time.sleep(SERIAL_RETRY_SECONDS)
            continue

        # Inner loop: read while the port stays open. A malformed line
        # is skipped and reading continues; only a genuine serial-level
        # failure (unplugged cable, port disappearing) breaks out to
        # the outer loop, which closes this handle and retries the
        # connection from scratch instead of spinning on a dead port.
        try:
            while True:
                line = ser.readline().decode(errors="ignore").strip()

                if not line:
                    continue

                if line.startswith("{"):
                    try:
                        data = normalize_telemetry(json.loads(line))
                    except Exception as e:
                        print("Malformed packet (skipped):", e)
                        continue
                    packet_count += 1
                    latest.update(data)
                    latest["packets"] = packet_count
                    latest["mission_time"] = int(time.time() - start_time)
                    latest["status"] = "CONNECTED"
        except (serial.SerialException, OSError) as e:
            print("Serial disconnected:", e, "- reconnecting...")
            latest["status"] = "SERIAL_ERROR"
        finally:
            try:
                if ser is not None:
                    ser.close()
            except Exception:
                pass

        time.sleep(SERIAL_RETRY_SECONDS)


# ==========================
# DASHBOARD FILES
# ==========================

def _no_cache(response):
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    return response


@app.route("/")
def home():
    return _no_cache(send_from_directory(BASE_DIR, "index.html"))


@app.route("/styles.css")
def styles():
    return _no_cache(send_from_directory(BASE_DIR, "styles.css"))


@app.route("/script.js")
def script():
    return _no_cache(send_from_directory(BASE_DIR, "script.js"))


@app.route("/map.png")
def map_image():
    return send_from_directory(BASE_DIR, "map.png")


# ==========================
# API ROUTES
# ==========================

@app.route("/telemetry")
def telemetry():
    latest["mission_time"] = int(time.time() - start_time)
    return jsonify(latest)


@app.route("/video_feed")
def video_feed():
    return Response(
        generate_frames(),
        mimetype="multipart/x-mixed-replace; boundary=frame",
    )


# ==========================
# START THREAD
# ==========================

threading.Thread(target=serial_reader, daemon=True).start()


# ==========================
# RUN SERVER
# ==========================

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, threaded=True)
