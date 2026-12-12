#!/usr/bin/env bash
# deploy.sh - set up the CS348 Student Management System on a fresh
# AWS Lightsail Ubuntu 24.04 instance: Gunicorn + Nginx + systemd.
#
# Usage, from the cloned project folder on the server:
#     sudo bash deploy.sh
#
# Running it again deploys updated code. It never deletes or overwrites the
# database or the secret key. See DEPLOYMENT.md for the full walkthrough.
#
# Layout it creates:
#   /opt/cs348/app                 application code (owned by root, read-only to the app)
#   /opt/cs348/venv                Python virtual environment (Flask, Gunicorn)
#   /var/lib/cs348/students.db     persistent SQLite database (owned by the cs348 user)
#   /etc/cs348/cs348.env           SECRET_KEY (readable by root only)
#   /etc/systemd/system/cs348.service
#   /etc/nginx/sites-available/cs348

set -euo pipefail

APP_USER="cs348"
BASE_DIR="/opt/cs348"
APP_DIR="$BASE_DIR/app"
VENV_DIR="$BASE_DIR/venv"
DATA_DIR="/var/lib/cs348"
DB_PATH="$DATA_DIR/students.db"
ENV_DIR="/etc/cs348"
ENV_FILE="$ENV_DIR/cs348.env"
SERVICE_NAME="cs348"
SERVICE_FILE="/etc/systemd/system/$SERVICE_NAME.service"
NGINX_SITE="/etc/nginx/sites-available/cs348"
GUNICORN_BIND="127.0.0.1:8000"
SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [[ $EUID -ne 0 ]]; then
    echo "Please run with sudo: sudo bash deploy.sh" >&2
    exit 1
fi
if [[ "$SRC_DIR" == "$APP_DIR" ]]; then
    echo "Run deploy.sh from your cloned project folder, not from $APP_DIR." >&2
    exit 1
fi
for item in app.py requirements.txt templates static; do
    if [[ ! -e "$SRC_DIR/$item" ]]; then
        echo "Missing $item next to deploy.sh ($SRC_DIR)." >&2
        exit 1
    fi
done

echo "==> 1/7 Installing system packages (Python venv, Nginx, curl)"
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y python3 python3-venv nginx curl

echo "==> 2/7 Creating the non-root service user '$APP_USER'"
# System account: no password, no login shell, cannot be used to SSH in.
if ! id "$APP_USER" >/dev/null 2>&1; then
    useradd --system --user-group --home-dir "$DATA_DIR" --no-create-home \
        --shell /usr/sbin/nologin "$APP_USER"
fi

echo "==> 3/7 Copying application code to $APP_DIR"
# Only the files the app needs are copied. Any local *.db file is never
# copied, so the public site always starts from the fictional sample data.
install -d -m 755 -o root -g root "$BASE_DIR" "$APP_DIR"
rm -rf "$APP_DIR/templates" "$APP_DIR/static"
cp "$SRC_DIR/app.py" "$SRC_DIR/requirements.txt" "$APP_DIR/"
if [[ -f "$SRC_DIR/verify_indexes.py" ]]; then
    cp "$SRC_DIR/verify_indexes.py" "$APP_DIR/"
fi
cp -r "$SRC_DIR/templates" "$SRC_DIR/static" "$APP_DIR/"
# root owns the code; the app user (and Nginx, for /static) can only read it.
chown -R root:root "$APP_DIR"
chmod -R u=rwX,go=rX "$APP_DIR"

echo "==> 4/7 Creating the virtual environment and installing Python packages"
if [[ ! -x "$VENV_DIR/bin/python" ]]; then
    python3 -m venv "$VENV_DIR"
fi
"$VENV_DIR/bin/pip" install --quiet --upgrade pip
"$VENV_DIR/bin/pip" install --quiet -r "$APP_DIR/requirements.txt"

echo "==> 5/7 Preparing the persistent database folder and secret key"
# The database lives outside the code folder, so redeploying code never
# touches it and it survives app restarts and server reboots.
install -d -m 750 -o "$APP_USER" -g "$APP_USER" "$DATA_DIR"
chown -R "$APP_USER:$APP_USER" "$DATA_DIR"
if [[ -f "$DB_PATH" ]]; then
    echo "    Keeping the existing database $DB_PATH"
else
    echo "    No database yet: app.py will create and seed $DB_PATH on first start"
fi

install -d -m 755 -o root -g root "$ENV_DIR"
if [[ -s "$ENV_FILE" ]]; then
    echo "    Keeping the existing SECRET_KEY in $ENV_FILE"
else
    (
        umask 077
        printf 'SECRET_KEY=%s\n' "$(python3 -c 'import secrets; print(secrets.token_hex(32))')" > "$ENV_FILE"
    )
    echo "    Generated a new SECRET_KEY in $ENV_FILE"
fi
chown root:root "$ENV_FILE"
chmod 600 "$ENV_FILE"

echo "==> 6/7 Installing the systemd service '$SERVICE_NAME' (Gunicorn)"
cat > "$SERVICE_FILE" <<EOF
[Unit]
Description=CS348 Student Management System (Gunicorn)
After=network.target

[Service]
User=$APP_USER
Group=$APP_USER
WorkingDirectory=$APP_DIR
Environment=STUDENTS_DB=$DB_PATH
EnvironmentFile=$ENV_FILE
# Gunicorn listens on localhost only; Nginx is the only public entry point.
# FLASK_DEBUG is never set here, and Gunicorn does not use app.run(), so the
# Flask debugger cannot be enabled.
ExecStart=$VENV_DIR/bin/gunicorn --workers 2 --bind $GUNICORN_BIND --no-control-socket --access-logfile - app:app
# Restart automatically if Gunicorn ever stops or crashes.
Restart=always
RestartSec=3
# Hardening: the service can write only to its database folder, and files it
# creates (the database and its journal) are private to the cs348 user.
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
ReadWritePaths=$DATA_DIR
UMask=0077

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable "$SERVICE_NAME"
systemctl restart "$SERVICE_NAME"

echo "==> 7/7 Configuring Nginx as a reverse proxy on port 80"
cat > "$NGINX_SITE" <<EOF
server {
    listen 80 default_server;
    listen [::]:80 default_server;
    server_name _;

    server_tokens off;
    client_max_body_size 1m;

    # Only the static/ folder (CSS) is served from disk. The database lives in
    # $DATA_DIR, which Nginx never serves.
    location /static/ {
        alias $APP_DIR/static/;
        expires 1h;
    }

    location / {
        proxy_pass http://$GUNICORN_BIND;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_read_timeout 30s;
    }
}
EOF
ln -sf "$NGINX_SITE" /etc/nginx/sites-enabled/cs348
rm -f /etc/nginx/sites-enabled/default
nginx -t
systemctl enable nginx
systemctl restart nginx

echo "==> Checking the deployment"
ok=true
for _ in $(seq 1 15); do
    if curl -fsS -o /dev/null "http://$GUNICORN_BIND/" 2>/dev/null; then break; fi
    sleep 1
done
if curl -fsS -o /dev/null "http://127.0.0.1/"; then
    echo "    OK   Nginx -> Gunicorn -> Flask responds on port 80"
else
    echo "    FAIL the site did not respond on port 80"; ok=false
fi
db_status=$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1/students.db")
if [[ "$db_status" == "404" ]]; then
    echo "    OK   /students.db is not downloadable (HTTP $db_status)"
else
    echo "    FAIL /students.db returned HTTP $db_status (expected 404)"; ok=false
fi
if [[ -f "$DB_PATH" ]]; then
    count=$(sudo -u "$APP_USER" "$VENV_DIR/bin/python" -c \
        "import sqlite3; c = sqlite3.connect('file:$DB_PATH?mode=ro', uri=True); print(c.execute('SELECT COUNT(*) FROM Students').fetchone()[0])")
    echo "    OK   $DB_PATH exists with $count students"
else
    echo "    FAIL $DB_PATH was not created"; ok=false
fi

if $ok; then
    echo
    echo "Deployment finished. Open http://<your Lightsail static IP>/ in a browser."
else
    echo
    echo "Something failed. Inspect the logs with:"
    echo "    sudo journalctl -u $SERVICE_NAME -n 50 --no-pager"
    echo "    sudo nginx -t && sudo tail -n 50 /var/log/nginx/error.log"
    exit 1
fi
