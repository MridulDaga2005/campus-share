# Campus Share

Campus Share is a Flask web app for lending and borrowing items on campus. Students can list things they own, request items for a class or project, and use a six-digit code to confirm pickup.

## Features

- Create an account and sign in with an email address and password.
- List an item with a category, description, campus pickup point, and optional JPG, PNG, or WebP photo up to 5 MB. Listing owners can edit the title and description.
- Search by title or description and filter by category. The catalog shows whether an item is available, reserved, or on loan.
- Request an item with a return date. The lender approves or declines the request in **My Activity**. After approval, the borrower shows the pickup code and the lender confirms pickup and return.
- Track overdue loans. Borrowers with overdue items cannot make new requests or receive new approvals until the lender confirms all overdue returns.
- Post an item you need on the **Wanted Board**. It suggests up to three available items in the same category based on shared words in their titles.

## Run locally

You need Python 3.11 or newer. Open a terminal in the repository folder and choose the commands for your platform.

### Windows PowerShell

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
$env:CAMPUS_SHARE_SECRET_KEY = .\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_hex(32))"
.\.venv\Scripts\python.exe -m flask --app app init-db
.\.venv\Scripts\python.exe -m flask --app app run
```

### macOS and Linux

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
export CAMPUS_SHARE_SECRET_KEY="$(.venv/bin/python -c 'import secrets; print(secrets.token_hex(32))')"
.venv/bin/python -m flask --app app init-db
.venv/bin/python -m flask --app app run
```

Open [http://127.0.0.1:5000/](http://127.0.0.1:5000/). The initialization command creates a local SQLite database at `instance/campus_share.sqlite3`. Set `CAMPUS_SHARE_SECRET_KEY` in each new terminal before starting the app. Changing the key invalidates existing login sessions.

## Demo walkthrough

1. Register and sign in as a borrower and a lender in separate browser sessions.
2. As the borrower, post **USB microphone** under **Electronics** on the Wanted Board.
3. As the lender, list a **USB condenser microphone** in the same category.
4. Open the suggested listing from the borrower's Wanted Board, choose a return date, and submit a request.
5. Approve it from the lender's **My Activity** page. The listing now shows **Reserved**.
6. Enter the borrower's six-digit pickup code from **My Activity** in the lender session. The listing now shows **On loan**.
7. Confirm the return from the lender session. The listing becomes **Available** again.

## Project structure

| Path | Purpose |
| --- | --- |
| `app.py` | Flask routes, authentication, loan workflow, and image processing |
| `schema.sql` | SQLite tables and the constraint that prevents double-booking |
| `templates/` | Jinja templates for the catalog, accounts, activity, and Wanted Board |
| `static/` | Stylesheets |
| `requirements.txt` | Python dependencies |
| `instance/` | Local runtime data created by `init-db` and excluded from Git |

Flask-WTF provides CSRF protection for forms. Pillow converts uploaded photos to JPEG and removes upload metadata before the app stores them in SQLite.
