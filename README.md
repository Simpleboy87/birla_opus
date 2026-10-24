# Opus Stock — Birla Opus Smart Stock Management

Inventory-only web app: categories → optional groups → products → base codes → pack sizes → cans.
Flask · SQLAlchemy · Flask-Migrate · Flask-Login · CSRF · Bootstrap 5 · Chart.js · AI Stock Assistant.

## 1. Run locally (SQLite)

```bash
python -m venv venv && source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                                   # leave DATABASE_URL empty -> SQLite at instance/stock.db
export FLASK_APP=wsgi.py
flask db upgrade                                       # creates tables (or: flask init-db)
flask seed                                             # pack sizes + category/group/product NAMES + first admin from .env
flask run                                              # http://127.0.0.1:5000
```
`flask seed` creates **no stock and no base codes**. Add real base codes, tick the pack sizes that exist,
and enter opening stock (Stock IN, or Correct stock after a count) in the app.
No `ADMIN_PASSWORD` in `.env`? Run `flask create-admin`.

## 2. Switch between SQLite and PostgreSQL

Only `DATABASE_URL` changes; the code is identical.

| Database | `.env` |
|---|---|
| SQLite (local, default) | `DATABASE_URL=` (empty) |
| PostgreSQL | `DATABASE_URL=postgresql://user:password@host:5432/dbname` (`postgres://` also works) |

After switching run `flask db upgrade && flask seed` once against the new database.
(SQLite data is not copied automatically; export with Admin › Import / export and import it again.)

## 3. How stock changes stay correct

* One function, `services/stock.py → apply_movement`, is the only way stock changes (manual screens **and** AI).
* **PostgreSQL:** `SELECT … FOR UPDATE` on the variant's inventory row inside one transaction.
* **SQLite:** every transaction starts with `BEGIN IMMEDIATE` (`db_compat.py`), so writers queue up on the write lock
  and always read the latest quantity.
* Both: inventory update + ledger row commit together; `CHECK (quantity >= 0)` is a last line of defence;
  a unique `reference_id` (idempotency key) makes a repeated submit/confirm apply once.
* History rows are never edited or deleted; corrections are new `ADJUST` rows.

## 4. AI Stock Assistant

English/Hinglish → structured command → validated against configured variants → preview → **Confirm** → executed by
`apply_movement`. The model never sees or writes the database and cannot run SQL; the confirmed parameters come from the
server-side log, not from the browser. Unknown base code, missing/unconfigured pack size, missing quantity, or the same
code in two products → it asks instead of guessing. Every command is stored in `ai_command_logs`.

* With `ANTHROPIC_API_KEY` set, the model does the language understanding using tool calling (`AI_MODEL`, default `claude-sonnet-5-5`).
* Without a key, or if the API is down, a built-in rule parser handles the same commands. Manual Stock IN/OUT never depends on AI.

## 5. Tests

```bash
pytest                                  # all tests, SQLite
python -m unittest tests.test_parser    # parser only, no dependencies
```
The suite covers IN/OUT arithmetic, no negative stock, idempotency, 12 concurrent OUTs on 5 cans, auth on every route,
CSRF, dashboard litres maths, product rename safety, CSV import, and the full AI confirm flow.

## 6. Deploy on Render (PostgreSQL)

1. Push this folder to a GitHub repo.
2. Render › **New › Blueprint** › pick the repo (`render.yaml` creates the web service and the PostgreSQL database).
   Check Render's current plan terms for databases (some free tiers expire) and pick a plan you will keep.
3. In the service's **Environment**, set `ADMIN_PASSWORD` (and optionally `ANTHROPIC_API_KEY`). `SECRET_KEY` is generated for you.
4. Deploy. The build runs `flask db upgrade && flask seed`. Open the URL and sign in as `ADMIN_USERNAME`.
5. Change the password (sidebar › Change password), then set up base codes under Admin › Products.

Without the blueprint: create a PostgreSQL instance and a Web Service; build command
`pip install -r requirements.txt && flask --app wsgi db upgrade && flask --app wsgi seed`, start command
`gunicorn wsgi:app --workers 3 --bind 0.0.0.0:$PORT`, and set `APP_ENV=production`, `SECRET_KEY`, `DATABASE_URL`.

## 7. Prove two devices see the same stock (run against production)

In the app create a scratch base code (e.g. `ZZTEST`, 1 L) and note its variant id (it is in the page URL when you
click *Stock IN* from the product page: `/stock/in?variant=ID`). Then:

```bash
python scripts/verify_two_devices.py --url https://YOUR-APP.onrender.com --username admin --password '…' --variant-id ID
```
It logs in twice (two independent sessions, like phone + laptop), changes stock from each, checks the other sees it
immediately, repeats one confirmation from both devices (applies once), fires simultaneous OUTs from both
(no overselling), and restores the original quantity. Every step stays in History as an audited entry.

## 8. Changing the database later

Edit `app/models.py`, then `flask db migrate -m "describe change"` and `flask db upgrade`.
(`0001_initial` builds the first schema straight from the models.)
