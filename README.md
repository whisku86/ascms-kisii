# ASCMS: Automated Student Clearance Management System, Kisii University

Django 5 · MySQL/MariaDB (XAMPP) · Tailwind CSS · HTMX · Alpine.js

> **Test status.** This code has **not yet been run under Django**: Django, pyotp and a MySQL
> driver were not available where it was written. Run the test suite (step 6) before relying on it.
> What was checked: Python files compile; template URL names and includes resolve; the PDF
> signature verifies and fails when the file is altered; page layouts were previewed with a
> stand-in renderer and sample data. HTMX and Alpine behaviour has not been exercised in a browser.

## Setup (Windows with XAMPP)

You need Python 3.10, 3.11 or 3.12, and XAMPP.

1. Start **MySQL** in the XAMPP Control Panel. In phpMyAdmin's SQL tab run:

       CREATE DATABASE ascms_db CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;

2. In the project folder:

       py -3.12 -m venv .venv
       .venv\Scripts\activate
       pip install -r requirements.txt
       copy .env.example .env

   macOS/Linux: `python3 -m venv .venv && source .venv/bin/activate`, and `cp .env.example .env`.

3. Create the tables:

       python manage.py makemigrations clearance
       python manage.py migrate
       python manage.py install_audit_triggers

4. Create the signing key and sample data:

       python manage.py generate_signing_key
       python manage.py seed_ksu_data

   The seed command prints each officer's 2FA secret.

5. Run it, then open http://127.0.0.1:8000/login/

       python manage.py runserver

6. Run the tests (SQLite, so MySQL is not needed). In Command Prompt:

       set USE_SQLITE=True
       python manage.py test clearance
       set USE_SQLITE=

   PowerShell: `$env:USE_SQLITE="True"`. macOS/Linux: `USE_SQLITE=True python manage.py test clearance`.

For your own administrator instead of sample data: `python manage.py createsuperuser`.

## Django version and XAMPP

XAMPP normally ships MariaDB 10.4. Django 5.1 and later need a newer database, so
`requirements.txt` pins **Django 5.0**, which no longer gets security updates. That is acceptable
for development and a class demonstration, not for a live service. Before going live, move to a
supported MariaDB (10.11 LTS, for example) and change the pin to `Django>=5.2,<5.3`.
Do this before real data exists: newer MariaDB versions store UUID columns differently.

## Sample accounts (password `KsuDemo#2026`)

| Sign in as | Who |
|---|---|
| IN16/00019/23 | Student with a KES 4,500 finance hold |
| IN16/00021/23 | Student who is fully cleared (certificate ready) |
| KSU/STF/001 to 006 | Library, Finance, Hostels, Labs, Academic, Exams officers |
| KSU/MGT/001 | Registrar / management |
| KSU/ICT/001 | ICT administrator (`/admin/`) |

All people and records are fictional.

## Walk-through: from hold to certificate

1. Sign in as **KSU/STF/002** (Finance). Get a code from your authenticator app, or run
   `python manage.py totp_code KSU/STF/002` in a second terminal.
2. **CSV sync**: upload `sample_data/finance_register.csv`. Expect 3 valid and 3 quarantined rows.
   Confirm with a code.
3. In the queue, search `00019`, open Brian, choose **Clear student** and confirm.
   Each code works once, so wait for the next one.
4. Sign in as **KSU/STF/006** (Examinations) and clear Brian.
5. Sign in as **IN16/00019/23**, download the certificate, then check its ID at `/verify/`.

## Layout

| Path | Contents |
|---|---|
| `ascms/settings.py` | Configuration, XAMPP MySQL |
| `clearance/models.py` | User, ClearanceApplication, UnitClearance, ImmutableAuditLog and support tables |
| `clearance/views.py`, `urls.py`, `forms.py` | Portals and forms |
| `clearance/services.py` | All state changes: locking, audit, notifications, CSV sync |
| `clearance/totp.py`, `permissions.py` | 2FA and role checks |
| `clearance/pdf.py`, `signing.py` | Certificate layout and digital signature |
| `clearance/reports.py` | Management figures |
| `clearance/management/commands/` | `seed_ksu_data` and helpers |
| `clearance/templates/`, `static/` | Pages and styles |

## Rules the system enforces

- Staff see only their own unit; another unit's record returns "not found".
- Every sign-off, hold and CSV import needs a 6-digit code. Five wrong codes lock 2FA for 5 minutes.
- A record with an outstanding balance cannot be cleared. For Finance and Library, only a CSV
  sync can lower the balance. Other units record the hold again with amount 0, then clear.
- A signed-off record is locked. A page opened before a record changed cannot sign it.
- CSV sync can set or lift a hold but never clears a student.
- The audit log rejects updates and deletes in Django, and in MySQL after `install_audit_triggers`
  (a database administrator can still drop triggers or truncate the table).

## Colours

Royal Blue `#003399` / `#002B7F` / `#001F5C`, Sky `#0099FF` / `#E6F4FF`, Gold `#F4B400` / `#FFF8E1`.
Main text and badge pairs were checked against WCAG AA (4.5:1). Two adjustments were needed:
`#0099FF` is only 3:1 on white, so links use Royal Blue and Sky is used for borders and focus rings;
input borders use `#64748B` because `#E2E8F0` is too faint for form fields.

`static/css/ascms.css` is already built (about 26 KB). To rebuild after editing templates (needs Node):

    npm install --no-save tailwindcss@4
    node tools/build_css.mjs

Tailwind 4 needs a reasonably recent browser (about Chrome 111 or Safari 16.4 and later).
Opera Mini and very old Android browsers may not display it correctly.

HTMX and Alpine load from jsDelivr. For a campus network without internet, download both files
into `clearance/static/js/` and set `HTMX_SRC` and `ALPINE_SRC` in `.env` to `/static/js/...`.

## Not real yet

| Item | Current state |
|---|---|
| Finance ERP and library system | No live connection. The source labels are data; updates come from CSV or officers. |
| SMS and email | Simulated: logged and printed to the console. Replace `notifications.py`. |
| Certificate signature | Real PKCS#7 signature with a **self-signed** key, so PDF readers report an unknown signer. Install a certificate from a recognised authority. |
| Specimen mark | On until `CERTIFICATE_SPECIMEN=False`. |
| Payment portal and contacts | Set `PAYMENT_PORTAL_URL`; confirm the placeholder email addresses. |
| In the wireframes, not built | Encrypted (.gpg) uploads, malware scanning, 2FA recovery codes (ICT resets in `/admin/`), saved drafts, self-service password reset. |

The discrepancy rate is defined here as quarantined CSV rows divided by rows received.
Confirm that definition with the Registrar.

## Before going live

- Set `DJANGO_DEBUG=False`, a long `DJANGO_SECRET_KEY`, real `DJANGO_ALLOWED_HOSTS` and `SITE_URL`.
- Serve over HTTPS behind Apache or Nginx; run `collectstatic` and let the web server serve `/static/`.
- Give MySQL a dedicated user with a password instead of `root`.
- Use a shared cache (Redis or Memcached) so sign-in limits apply across processes.
- Protect `/admin/` (campus network or VPN): it does not ask for 2FA.
- 2FA secrets are stored unencrypted in the database; restrict database access and backups.
- Have ICT review data protection duties under Kenya's Data Protection Act, 2019.
