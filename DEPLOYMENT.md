# Deploying to AWS Lightsail (Ubuntu 24.04, Gunicorn, Nginx, systemd)

This guide puts the Student Management System on a public AWS Lightsail server.

```
Browser ──HTTP :80──> Nginx ──> Gunicorn (2 workers, 127.0.0.1:8000) ──> app.py ──> /var/lib/cs348/students.db
```

- **Nginx** is the only program reachable from the internet (port 80). It serves
  `static/` directly and forwards every other request to Gunicorn.
- **Gunicorn** runs the Flask app (`app:app`) with 2 worker processes. It
  listens only on `127.0.0.1`, so it cannot be reached from outside the server.
- **systemd** starts Gunicorn at boot and restarts it automatically if it stops.
- **SQLite** stores the data in `/var/lib/cs348/students.db`, outside the code
  folder, so it survives app restarts, server reboots and code updates.

`deploy.sh` performs every server step below. Read it before running it: each
step is commented.

## 1. Push the project to GitHub (on your Windows PC)

`.gitignore` already excludes `students.db`, caches, virtual environments,
`.env` files, `*.pem` keys and backups, so only source files are committed.
The server creates its own database from the fictional sample data in `app.py`.

```powershell
cd C:\Users\nisha\Downloads\CS348-Project
git init
git add .
git status          # check: no students.db, no .pem, no __pycache__
git commit -m "CS348 Stage 3 with Lightsail deployment files"
git branch -M main
git remote add origin https://github.com/<your-username>/<your-repo>.git
git push -u origin main
```

## 2. Create the Lightsail instance (AWS console)

1. Lightsail → **Create instance** → platform **Linux/Unix** → blueprint
   **OS Only → Ubuntu 24.04 LTS**.
2. Pick an SSH key pair: use the default, or download a new `.pem` key. Keep the
   `.pem` file private and **never** put it in the project folder or on GitHub.
3. Choose a plan (the smallest plan is enough for this app), name the
   instance, and click **Create instance**.
4. **Networking** tab → **Create static IP** and attach it to the instance.
   Without a static IP, the public address changes when the instance is
   stopped and started.
5. In the instance's **Networking** tab, check that the IPv4 firewall allows
   **SSH (22)** and **HTTP (80)**. Both are open by default. Do **not** open
   port 8000.

## 3. Connect and run the setup script (on the server)

Connect with the **Connect using SSH** button in the Lightsail console, or from
PowerShell:

```powershell
ssh -i C:\path\to\your-key.pem ubuntu@<STATIC_IP>
```

Then, on the server:

```bash
git clone https://github.com/<your-username>/<your-repo>.git cs348-project
cd cs348-project
less deploy.sh            # review the script (press q to quit)
sudo bash deploy.sh
```

For a **private** repository, `git clone` asks for your GitHub username and a
personal access token (not your password) instead.

The script ends with a self-check. If everything succeeded, it prints:

```
    OK   Nginx -> Gunicorn -> Flask responds on port 80
    OK   /students.db is not downloadable (HTTP 404)
    OK   /var/lib/cs348/students.db exists with 8 students
```

Open `http://<STATIC_IP>/` in a browser. It uses `http://`, not `https://`
(see the HTTPS note at the end).

## 4. What `deploy.sh` does

| Step | What happens |
|------|--------------|
| 1 | `apt-get install python3 python3-venv nginx curl` |
| 2 | Creates the system user `cs348`. It has no password and no login shell; Gunicorn runs as this user, never as root. |
| 3 | Copies `app.py`, `requirements.txt`, `verify_indexes.py`, `templates/` and `static/` to `/opt/cs348/app`. Root owns these files, so the app can read but not change its own code. Local `.db` files are never copied. |
| 4 | Creates the virtual environment `/opt/cs348/venv` and installs `requirements.txt` (Flask, Gunicorn). |
| 5 | Creates `/var/lib/cs348` for the database. On the first run only, generates a random 64-character `SECRET_KEY` and saves it in `/etc/cs348/cs348.env`, which only root can read. |
| 6 | Writes and enables the systemd service `cs348` (Gunicorn), then starts it. |
| 7 | Writes the Nginx site `cs348` (reverse proxy on port 80), disables the default Nginx page, checks the config with `nginx -t`, then restarts Nginx. |

Running `sudo bash deploy.sh` again is safe. It updates the code and packages,
keeps the existing database and secret key, and restarts the service.

## 5. How the requirements are met

**First start creates the database; an existing database is never overwritten.**
When Gunicorn starts, each worker imports `app.py`, which calls `init_db()`:

- `CREATE TABLE IF NOT EXISTS` and `CREATE INDEX IF NOT EXISTS` do nothing if
  the tables or indexes already exist.
- The fictional sample courses and students are inserted **only if the tables
  are empty**.
- `init_db()` runs inside `BEGIN IMMEDIATE ... COMMIT`, so when both workers
  start at the same moment, one creates and seeds the database and the other
  waits, then finds it already seeded. Data is never duplicated.
- `deploy.sh` never writes, copies or deletes `students.db`.

**The database persists.** It is a normal file on the instance's disk in
`/var/lib/cs348/`:

- It survives `systemctl restart cs348`, server reboots, and code updates,
  because those only touch `/opt/cs348`.
- It is lost only if the instance itself is deleted. Lightsail snapshots (see
  below) protect against that.

**Automatic restart and startup.**
- `Restart=always` in the service restarts Gunicorn 3 seconds after any crash.
- `systemctl enable` starts both `cs348` and `nginx` at every boot.

**The Flask debugger is never exposed.**
- Gunicorn does not run the `if __name__ == "__main__": app.run(...)` block.
- `app.run` only turns on debug mode when `FLASK_DEBUG=1`, and the service never
  sets it.

**The database file is not downloadable.** Nginx serves files only from
`/opt/cs348/app/static/`. Every other path goes to Flask, which has no route for
it, so `/students.db` returns 404. The database file itself is readable only by
the `cs348` user (mode 600).

**Secret key.**
- Flask signs the session cookie that carries flash messages with
  `SECRET_KEY`.
- All Gunicorn workers read the same key from `/etc/cs348/cs348.env`, so a
  message created by one worker is shown correctly by the other.
- Without it, each worker would generate a different random key and messages
  would sometimes disappear.

**Hardening in the service.** These settings stop the app process from writing
anywhere except `/var/lib/cs348`:

- `NoNewPrivileges`
- `ProtectSystem=strict`
- `ProtectHome`
- `PrivateTmp`
- `ReadWritePaths=/var/lib/cs348`

`UMask=0077` keeps the files it creates private to the `cs348` user.

## 6. Everyday commands (on the server)

```bash
sudo systemctl status cs348            # is Gunicorn running?
sudo journalctl -u cs348 -f            # live app/Gunicorn log (Ctrl+C to stop)
sudo systemctl restart cs348           # restart the app (data is kept)
sudo tail -n 50 /var/log/nginx/error.log

# Deploy new code after pushing it to GitHub:
cd ~/cs348-project && git pull && sudo bash deploy.sh

# Show the query plans for the deployed database (read-only):
sudo -u cs348 /opt/cs348/venv/bin/python /opt/cs348/app/verify_indexes.py /var/lib/cs348/students.db
```

**Check persistence:** add a student in the browser, run `sudo reboot`, wait
about a minute, then reload the page. The student is still there.

**Run the exact Gunicorn command by hand** (for example to demonstrate it):

```bash
sudo systemctl stop cs348
cd /opt/cs348/app
sudo -u cs348 env STUDENTS_DB=/var/lib/cs348/students.db SECRET_KEY=manual-test \
    /opt/cs348/venv/bin/gunicorn -w 2 -b 127.0.0.1:8000 app:app
# In a second SSH window: curl -I http://127.0.0.1:8000/   -> HTTP/1.1 200 OK
# Press Ctrl+C in the first window, then:
sudo systemctl start cs348
```

Since Gunicorn 25.1, this plain command also opens a Gunicorn "control socket"
in the user's home folder (here `/var/lib/cs348/.gunicorn/`). The service runs
with `--no-control-socket` because systemd already manages the process.

**Back up the database:**

```bash
sudo systemctl stop cs348
sudo cp /var/lib/cs348/students.db ~/students-backup-$(date +%F).db
sudo systemctl start cs348
```

You can also take a whole-server snapshot in the Lightsail console
(**Snapshots** tab).

**Reset the demo data** (this deletes all data and restores the sample data):

```bash
sudo systemctl stop cs348
sudo rm -f /var/lib/cs348/students.db /var/lib/cs348/students.db-journal
sudo systemctl start cs348
```

## 7. Troubleshooting

| Symptom | Likely cause and fix |
|---------|----------------------|
| Browser cannot connect at all | The Lightsail firewall does not allow HTTP (80), or you typed `https://`. Use `http://<STATIC_IP>/`. |
| `502 Bad Gateway` | Gunicorn is not running. Check `sudo journalctl -u cs348 -n 50`. |
| Default "Welcome to nginx" page | The default site is still enabled. Re-run `sudo bash deploy.sh`. |
| `bash: $'\r': command not found` | `deploy.sh` has Windows line endings. `.gitattributes` prevents this when the file comes from Git; if you copied it another way, run `sed -i 's/\r$//' deploy.sh`. |
| "database is busy" message | Another request held the database lock for more than 5 seconds. Try again. Normal use never comes close. |

## 8. HTTPS and cost notes

- The site uses plain HTTP, which is fine for a course demo that holds only
  fictional data. For HTTPS you need a domain name pointing at the static IP.
  Then run `sudo apt install certbot python3-certbot-nginx` and
  `sudo certbot --nginx -d <your-domain>`. This is optional and not done by
  `deploy.sh`.
- Lightsail bills the instance while it exists, even when it is stopped. A static
  IP is free only while it is attached to an instance. Delete the instance and
  the static IP when you no longer need them.
