
import os
import math
import sqlite3
import logging
from functools import wraps
from contextlib import contextmanager

from flask import (
    Flask, render_template, request, redirect,
    url_for, session, flash, jsonify, abort
)
from werkzeug.security import generate_password_hash, check_password_hash


# ==================================================
# 1. CONFIGURATION
# ==================================================

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
DB_PATH = os.path.join(BASE_DIR, "resilink.db")

app = Flask(
    __name__,
    template_folder=os.path.join(BASE_DIR, "templates"),
    static_folder=os.path.join(BASE_DIR, "static")
)

app.secret_key = os.environ.get(
    "SECRET_KEY",
    "resilink-local-development-key-change-before-deployment"
)

logging.basicConfig(level=logging.INFO)

SOS_RADIUS_KM = 10
SERVICE_SEARCH_RADIUS_KM = 10

AVERAGE_CITY_SPEED_KMH = 25
ETA_BUFFER_MINUTES = 2

EMERGENCY_TYPES = ["Medical", "Fire", "Police", "Accident", "Other"]
STATUSES = ["Pending", "Assigned", "Resolved", "Cancelled"]


# ==================================================
# 2. DATABASE CONNECTION
# ==================================================

@contextmanager
def get_db():
    db = sqlite3.connect(DB_PATH, timeout=15)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")

    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


# ==================================================
# 3. SERVICE TYPE HELPERS
# ==================================================

def normalize_service_type(value):
    value = str(value or "").strip().lower()
    value = " ".join(
        value.replace("_", " ").replace("-", " ").split()
    )

    aliases = {
        "hospital": "hospital",
        "clinic": "clinic",
        "medical": "hospital",
        "ambulance": "ambulance",
        "police": "police",
        "police station": "police",
        "police station service": "police",
        "fire": "fire",
        "fire station": "fire",
        "fire service": "fire"
    }

    return aliases.get(value, value)


SERVICE_MAPPING = {
    "Medical": {"hospital", "clinic", "ambulance"},
    "Police": {"police"},
    "Fire": {"fire"},
    "Accident": {"hospital", "clinic", "ambulance", "police"},
    "Other": None
}


def service_matches(service_type, emergency_type):
    if emergency_type == "Other":
        return True

    allowed = SERVICE_MAPPING.get(emergency_type)

    if allowed is None:
        return True

    return normalize_service_type(service_type) in allowed


# ==================================================
# 4. DATABASE MIGRATION FOR GUEST SOS
# ==================================================

def migrate_guest_emergencies():
    """
    Make emergencies.user_id nullable so a guest can submit SOS.
    Preserve existing emergency IDs and records.
    """

    db = sqlite3.connect(DB_PATH, timeout=15)

    try:
        # Must be changed outside an active transaction.
        db.execute("PRAGMA foreign_keys = OFF")

        columns = db.execute(
            "PRAGMA table_info(emergencies)"
        ).fetchall()

        user_column = next(
            (column for column in columns if column[1] == "user_id"),
            None
        )

        # If user_id does not exist, add it as a nullable column.
        if user_column is None:
            db.execute(
                "ALTER TABLE emergencies ADD COLUMN user_id INTEGER"
            )
            db.commit()
            return

        # PRAGMA table_info: index 3 is the NOT NULL flag.
        if user_column[3] == 0:
            return

        db.execute("BEGIN")

        db.execute("""
            CREATE TABLE emergencies_new (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                emergency_type TEXT NOT NULL DEFAULT 'Other',
                description TEXT NOT NULL DEFAULT 'SOS emergency request',
                latitude REAL NOT NULL,
                longitude REAL NOT NULL,
                priority TEXT NOT NULL DEFAULT 'High',
                status TEXT NOT NULL DEFAULT 'Pending',
                created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(user_id) REFERENCES users(id)
            )
        """)

        db.execute("""
            INSERT INTO emergencies_new (
                id, user_id, emergency_type, description,
                latitude, longitude, priority, status, created_at
            )
            SELECT
                id, user_id, emergency_type, description,
                latitude, longitude, priority, status, created_at
            FROM emergencies
        """)

        db.execute("DROP TABLE emergencies")
        db.execute(
            "ALTER TABLE emergencies_new RENAME TO emergencies"
        )

        db.commit()

        app.logger.info(
            "Guest SOS migration completed successfully."
        )

    except Exception:
        db.rollback()
        app.logger.exception(
            "Guest SOS migration failed. Check the database schema."
        )
        raise

    finally:
        db.close()


# ==================================================
# 5. CREATE TABLES AND SEED DEMO SERVICES
# ==================================================

def init_db():
    with get_db() as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'user',
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS services (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                service_type TEXT NOT NULL,
                phone TEXT DEFAULT '',
                latitude REAL NOT NULL,
                longitude REAL NOT NULL,
                address TEXT DEFAULT '',
                active INTEGER NOT NULL DEFAULT 1
            );

            CREATE TABLE IF NOT EXISTS emergencies (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                emergency_type TEXT NOT NULL DEFAULT 'Other',
                description TEXT NOT NULL DEFAULT 'SOS emergency request',
                latitude REAL NOT NULL,
                longitude REAL NOT NULL,
                priority TEXT NOT NULL DEFAULT 'High',
                status TEXT NOT NULL DEFAULT 'Pending',
                created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY(user_id) REFERENCES users(id)
            );

            CREATE TABLE IF NOT EXISTS service_alerts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                emergency_id INTEGER NOT NULL,
                service_id INTEGER NOT NULL,
                message TEXT NOT NULL,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(emergency_id, service_id),
                FOREIGN KEY(emergency_id) REFERENCES emergencies(id),
                FOREIGN KEY(service_id) REFERENCES services(id)
            );
        """)

        # Add missing columns to older database versions.
        migrations = {
            "users": {
                "role": "TEXT NOT NULL DEFAULT 'user'",
                "created_at": "TEXT"
            },
            "services": {
                "phone": "TEXT DEFAULT ''",
                "address": "TEXT DEFAULT ''",
                "active": "INTEGER NOT NULL DEFAULT 1"
            },
            "emergencies": {
                "user_id": "INTEGER",
                "emergency_type": "TEXT NOT NULL DEFAULT 'Other'",
                "description": "TEXT NOT NULL DEFAULT 'SOS emergency request'",
                "priority": "TEXT NOT NULL DEFAULT 'High'",
                "status": "TEXT NOT NULL DEFAULT 'Pending'",
                "created_at": "TEXT"
            }
        }

        for table, columns in migrations.items():
            existing = {
                row["name"]
                for row in db.execute(
                    f"PRAGMA table_info({table})"
                ).fetchall()
            }

            for column, definition in columns.items():
                if column not in existing:
                    db.execute(
                        f"ALTER TABLE {table} "
                        f"ADD COLUMN {column} {definition}"
                    )

        count = db.execute(
            "SELECT COUNT(*) FROM services"
        ).fetchone()[0]

        if count == 0:
            # Demonstration records only; not verified real services.
            db.executemany("""
                INSERT INTO services (
                    name, service_type, phone,
                    latitude, longitude, address
                )
                VALUES (?, ?, ?, ?, ?, ?)
            """, [
                (
                    "Demo Hospital", "Hospital", "",
                    21.1702, 72.8311, "Demo location - Surat"
                ),
                (
                    "Demo Ambulance", "Ambulance", "",
                    21.1750, 72.8400, "Demo location - Surat"
                ),
                (
                    "Demo Police Station", "Police", "",
                    21.1650, 72.8200, "Demo location - Surat"
                ),
                (
                    "Demo Fire Station", "Fire", "",
                    21.1800, 72.8250, "Demo location - Surat"
                )
            ])

    # Run after the table-creation connection is closed.
    migrate_guest_emergencies()


# ==================================================
# 6. AUTHENTICATION DECORATORS
# ==================================================

def login_required(func):
    @wraps(func)
    def wrapper(*args, **kwargs):
        if "user_id" not in session:
            if request.path.startswith("/api/"):
                return jsonify({
                    "success": False,
                    "error": "Please log in first."
                }), 401

            flash("Please log in to continue.", "error")
            return redirect(url_for("login"))

        return func(*args, **kwargs)

    return wrapper


def admin_required(func):
    @wraps(func)
    def wrapper(*args, **kwargs):
        if "user_id" not in session:
            flash("Please log in first.", "error")
            return redirect(url_for("login"))

        if session.get("role") != "admin":
            abort(403)

        return func(*args, **kwargs)

    return wrapper


# ==================================================
# 7. GPS, DISTANCE AND ETA HELPERS
# ==================================================

def valid_coordinates(lat, lon):
    return (
        math.isfinite(lat)
        and math.isfinite(lon)
        and -90 <= lat <= 90
        and -180 <= lon <= 180
    )


def read_coordinates(data):
    try:
        lat = float(data["latitude"])
        lon = float(data["longitude"])
    except (KeyError, TypeError, ValueError):
        return None

    if not valid_coordinates(lat, lon):
        return None

    return lat, lon


def distance_km(lat1, lon1, lat2, lon2):
    radius = 6371.0

    lat1 = math.radians(lat1)
    lat2 = math.radians(lat2)
    dlat = lat2 - lat1
    dlon = math.radians(lon2 - lon1)

    a = (
        math.sin(dlat / 2) ** 2
        + math.cos(lat1) * math.cos(lat2)
        * math.sin(dlon / 2) ** 2
    )

    a = max(0.0, min(1.0, a))
    return 2 * radius * math.asin(math.sqrt(a))


def estimate_eta_minutes(distance):
    if not math.isfinite(distance) or distance < 0:
        return None

    minutes = (
        distance / AVERAGE_CITY_SPEED_KMH
    ) * 60 + ETA_BUFFER_MINUTES

    return max(1, math.ceil(minutes))


def get_nearby_services(
    lat, lon, radius, emergency_type=None
):
    with get_db() as db:
        services = db.execute("""
            SELECT *
            FROM services
            WHERE active = 1
        """).fetchall()

    results = []

    for service in services:
        try:
            service_lat = float(service["latitude"])
            service_lon = float(service["longitude"])
        except (TypeError, ValueError):
            continue

        if not valid_coordinates(service_lat, service_lon):
            continue

        if emergency_type and not service_matches(
            service["service_type"], emergency_type
        ):
            continue

        distance = distance_km(
            lat, lon, service_lat, service_lon
        )

        if distance <= radius:
            results.append({
                "id": service["id"],
                "name": service["name"],
                "type": service["service_type"],
                "phone": service["phone"],
                "address": service["address"],
                "latitude": service_lat,
                "longitude": service_lon,
                "distance_km": round(distance, 2),
                "estimated_eta_minutes": estimate_eta_minutes(distance),
                "eta_type": "approximate"
            })

    results.sort(key=lambda item: item["distance_km"])
    return results


# ==================================================
# 8. HOME
# ==================================================

@app.route("/")
def index():
    return render_template("index.html")


# ==================================================
# 9. REGISTER
# ==================================================

@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        if not name or not email or len(password) < 8:
            flash(
                "Enter your name and email. Password must contain "
                "at least 8 characters.",
                "error"
            )
            return render_template("register.html")

        try:
            with get_db() as db:
                db.execute("""
                    INSERT INTO users (name, email, password_hash)
                    VALUES (?, ?, ?)
                """, (
                    name, email, generate_password_hash(password)
                ))

            flash(
                "Registration successful. Please log in.",
                "success"
            )
            return redirect(url_for("login"))

        except sqlite3.IntegrityError:
            flash("This email is already registered.", "error")

    return render_template("register.html")


# ==================================================
# 10. LOGIN
# ==================================================

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        with get_db() as db:
            user = db.execute(
                "SELECT * FROM users WHERE email = ?",
                (email,)
            ).fetchone()

        if user and check_password_hash(
            user["password_hash"], password
        ):
            session.clear()
            session["user_id"] = user["id"]
            session["user_name"] = user["name"]
            session["role"] = user["role"]
            session["is_admin"] = (user["role"] == "admin")

            if user["role"] == "admin":
                return redirect(url_for("admin"))

            return redirect(url_for("dashboard"))

        flash("Invalid email or password.", "error")

    return render_template("login.html")


# ==================================================
# 11. LOGOUT
# ==================================================

@app.route("/logout")
def logout():
    session.clear()
    flash("You have logged out successfully.", "success")
    return redirect(url_for("index"))


# ==================================================
# 12. DASHBOARD -- PUBLIC FOR GUESTS
# ==================================================

@app.route("/dashboard")
def dashboard():
    emergencies = []
    user_id = session.get("user_id")

    # Only registered users see their own history.
    if user_id is not None:
        with get_db() as db:
            emergencies = db.execute("""
                SELECT *
                FROM emergencies
                WHERE user_id = ?
                ORDER BY id DESC
            """, (user_id,)).fetchall()

    return render_template(
        "dashboard.html",
        emergencies=emergencies,
        emergency_types=EMERGENCY_TYPES
    )


# ==================================================
# 13. CREATE SOS -- GUEST OR REGISTERED USER
# ==================================================

@app.route("/api/emergency", methods=["POST"])
def create_emergency():
    # Guest requests have user_id = None.
    user_id = session.get("user_id")

    data = request.get_json(silent=True)

    if not isinstance(data, dict):
        return jsonify({
            "success": False,
            "error": "Send JSON containing latitude and longitude."
        }), 400

    coordinates = read_coordinates(data)

    if coordinates is None:
        return jsonify({
            "success": False,
            "error": "GPS location is missing or invalid."
        }), 400

    lat, lon = coordinates
    emergency_type = data.get("emergency_type", "Other")

    if not isinstance(emergency_type, str):
        return jsonify({
            "success": False,
            "error": "Invalid emergency type."
        }), 400

    emergency_type = emergency_type.strip()

    if emergency_type not in EMERGENCY_TYPES:
        return jsonify({
            "success": False,
            "error": "Invalid emergency type."
        }), 400

    map_url = f"https://www.google.com/maps?q={lat},{lon}"

    try:
        nearby = get_nearby_services(
            lat, lon, SOS_RADIUS_KM, emergency_type
        )

        # Save the SOS first.
        with get_db() as db:
            cursor = db.execute("""
                INSERT INTO emergencies (
                    user_id, emergency_type, description,
                    latitude, longitude, priority, status
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (
                user_id,
                emergency_type,
                f"{emergency_type} emergency SOS",
                lat,
                lon,
                "High",
                "Pending"
            ))

            emergency_id = cursor.lastrowid

        alerts_created = 0
        warning = None

        # These are internal demo records, not real dispatch alerts.
        try:
            with get_db() as db:
                for service in nearby:
                    message = (
                        f"ResiLink SOS #{emergency_id}; "
                        f"Type: {emergency_type}; "
                        f"Location: {map_url}"
                    )

                    cursor = db.execute("""
                        INSERT OR IGNORE INTO service_alerts (
                            emergency_id, service_id, message
                        )
                        VALUES (?, ?, ?)
                    """, (
                        emergency_id,
                        service["id"],
                        message
                    ))

                    if cursor.rowcount > 0:
                        alerts_created += 1

        except sqlite3.Error:
            app.logger.exception(
                "SOS saved but demo alert records failed."
            )
            warning = "SOS saved, but demo alert records failed."

        result = {
            "success": True,
            "message": "SOS request saved successfully.",
            "emergency_id": emergency_id,
            "emergency_type": emergency_type,
            "user_type": (
                "registered" if user_id is not None else "guest"
            ),
            "latitude": lat,
            "longitude": lon,
            "map_url": map_url,
            "nearby_services": nearby,
            "radius_km": SOS_RADIUS_KM,
            "alerts_created": alerts_created,
            "status": "Pending",
            "notice": (
                "Demo records only. No real emergency service "
                "was contacted."
            )
        }

        if warning:
            result["warning"] = warning

        return jsonify(result), 201

    except sqlite3.Error:
        app.logger.exception("Database error while saving SOS")
        return jsonify({
            "success": False,
            "error": (
                "Could not save SOS. Check the Flask terminal "
                "for the database error."
            )
        }), 500

    except Exception:
        app.logger.exception("Unexpected error while saving SOS")
        return jsonify({
            "success": False,
            "error": "Unexpected SOS error. Check the Flask terminal."
        }), 500


# ==================================================
# 14. NEARBY SERVICES -- PUBLIC, 10 KM
# ==================================================

@app.route("/api/services", methods=["GET"])
def find_services():
    coordinates = read_coordinates(request.args)

    if coordinates is None:
        return jsonify({
            "success": False,
            "message": "Valid latitude and longitude are required.",
            "services": []
        }), 400

    lat, lon = coordinates
    emergency_type = request.args.get(
        "emergency_type", ""
    ).strip()

    if emergency_type and emergency_type not in EMERGENCY_TYPES:
        return jsonify({
            "success": False,
            "message": "Invalid emergency type.",
            "services": []
        }), 400

    try:
        results = get_nearby_services(
            lat,
            lon,
            SERVICE_SEARCH_RADIUS_KM,
            emergency_type or None
        )

        return jsonify({
            "success": True,
            "emergency_type": emergency_type or "All",
            "services": results,
            "radius_km": SERVICE_SEARCH_RADIUS_KM
        })

    except sqlite3.Error:
        app.logger.exception("Database error searching services")
        return jsonify({
            "success": False,
            "message": "Database error while fetching services.",
            "services": []
        }), 500

    except Exception:
        app.logger.exception("Nearby service search failed")
        return jsonify({
            "success": False,
            "message": "Could not load nearby services.",
            "services": []
        }), 500


# ==================================================
# 15. UPDATE LOCATION -- REGISTERED USERS ONLY
# ==================================================

@app.route(
    "/api/emergency/<int:emergency_id>/location",
    methods=["POST"]
)
@login_required
def update_location(emergency_id):
    data = request.get_json(silent=True)

    if not isinstance(data, dict):
        return jsonify({
            "success": False,
            "error": "Invalid JSON request."
        }), 400

    coordinates = read_coordinates(data)

    if coordinates is None:
        return jsonify({
            "success": False,
            "error": "Invalid GPS coordinates."
        }), 400

    lat, lon = coordinates

    try:
        with get_db() as db:
            emergency = db.execute("""
                SELECT id, status
                FROM emergencies
                WHERE id = ? AND user_id = ?
            """, (
                emergency_id,
                session["user_id"]
            )).fetchone()

            if emergency is None:
                return jsonify({
                    "success": False,
                    "error": "Emergency request not found."
                }), 404

            if emergency["status"] in ("Resolved", "Cancelled"):
                return jsonify({
                    "success": False,
                    "error": "This emergency is no longer active."
                }), 409

            db.execute("""
                UPDATE emergencies
                SET latitude = ?, longitude = ?
                WHERE id = ?
            """, (lat, lon, emergency_id))

        return jsonify({
            "success": True,
            "message": "Location updated successfully.",
            "latitude": lat,
            "longitude": lon,
            "map_url": f"https://www.google.com/maps?q={lat},{lon}"
        })

    except sqlite3.Error:
        app.logger.exception("Database error updating location")
        return jsonify({
            "success": False,
            "error": "Could not update location."
        }), 500


# ==================================================
# 16. ADMIN DASHBOARD
# ==================================================

@app.route("/admin")
@admin_required
def admin():
    with get_db() as db:
        # LEFT JOIN ensures guest requests are included.
        emergencies = db.execute("""
            SELECT
                e.*,
                COALESCE(u.name, 'Guest User') AS user_name,
                COALESCE(u.email, 'No registered email') AS user_email
            FROM emergencies e
            LEFT JOIN users u ON u.id = e.user_id
            ORDER BY e.id DESC
        """).fetchall()

        services = db.execute("""
            SELECT *
            FROM services
            ORDER BY id DESC
        """).fetchall()

        alerts = db.execute("""
            SELECT a.*, s.name AS service_name
            FROM service_alerts a
            JOIN services s ON s.id = a.service_id
            ORDER BY a.id DESC
        """).fetchall()

    return render_template(
        "admin.html",
        emergencies=emergencies,
        services=services,
        alerts=alerts,
        statuses=STATUSES
    )


# ==================================================
# 17. UPDATE EMERGENCY STATUS
# ==================================================

@app.route(
    "/admin/emergency/<int:emergency_id>/status",
    methods=["POST"]
)
@admin_required
def update_status(emergency_id):
    status = request.form.get("status", "")

    if status not in STATUSES:
        abort(400)

    with get_db() as db:
        existing = db.execute(
            "SELECT id FROM emergencies WHERE id = ?",
            (emergency_id,)
        ).fetchone()

        if existing is None:
            abort(404)

        db.execute("""
            UPDATE emergencies
            SET status = ?
            WHERE id = ?
        """, (status, emergency_id))

    flash("Emergency status updated.", "success")
    return redirect(url_for("admin"))


# ==================================================
# 18. CREATE ADMIN ACCOUNT
# ==================================================

@app.cli.command("create-admin")
def create_admin():
    name = input("Admin name: ").strip()
    email = input("Admin email: ").strip().lower()
    password = input("Admin password (minimum 8 characters): ")

    if not name or not email or len(password) < 8:
        print(
            "Name and email are required; password must be "
            "at least 8 characters."
        )
        return

    try:
        with get_db() as db:
            db.execute("""
                INSERT INTO users (
                    name, email, password_hash, role
                )
                VALUES (?, ?, ?, 'admin')
            """, (
                name,
                email,
                generate_password_hash(password)
            ))

        print("Admin account created successfully.")

    except sqlite3.IntegrityError:
        print("This email is already registered.")


# ==================================================
# 19. ERROR HANDLERS
# ==================================================

@app.errorhandler(403)
def forbidden(error):
    if request.path.startswith("/api/"):
        return jsonify({
            "success": False,
            "error": "Access denied."
        }), 403

    return render_template(
        "error.html",
        code=403,
        message="You do not have permission to access this page."
    ), 403


@app.errorhandler(404)
def not_found(error):
    if request.path.startswith("/api/"):
        return jsonify({
            "success": False,
            "error": "API endpoint not found."
        }), 404

    return render_template(
        "error.html",
        code=404,
        message="The requested page was not found."
    ), 404


# ==================================================
# 20. INITIALIZE AND RUN
# ==================================================

init_db()


if __name__ == "__main__":
    print("Database:", DB_PATH)
    print("SOS radius:", SOS_RADIUS_KM, "km")
    print("Service search radius:", SERVICE_SEARCH_RADIUS_KM, "km")
    print("Guest SOS: enabled")
    print("Open http://127.0.0.1:5000")

    app.run(
        host="127.0.0.1",
        port=5000,
        debug=True
    )
