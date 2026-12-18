# Shelf Confidence

One correct stock count for your Products and Supplies, kept up to date from Faire.

This is **Version 1 (V1)**, built from the design document. It runs on your own computer with **sample Faire orders**, so you can try everything before Faire approves Shelf Confidence as an app.

---

## Try it on your Mac (about 10 minutes, once)

You'll type commands into **Terminal**. To open it, press `Command + Space`, type `Terminal`, and press Return.

Copy each grey box below into Terminal and press Return. Wait for each one to finish before the next.

### 1. Check you have Python 3.11 or newer

```
python3 --version
```

If it says 3.11, 3.12 or 3.13, go to step 2. If it says something older (like 3.9) or "command not found", download Python from [python.org/downloads](https://www.python.org/downloads/), install it, close Terminal, open it again, and repeat this step.

### 2. Go to the project folder

```
cd ~/Desktop/"Shelf Confidence"
```

The quotes matter, because the folder name has a space in it.

### 3. Make a private toolbox for this project (only the first time)

```
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

After `source ...`, you'll see `(.venv)` at the start of the line. That means the toolbox is switched on. **Every time you open a new Terminal window**, do step 2 and then `source .venv/bin/activate` again.

### 4. Set up the database and the demo company (only the first time)

```
python manage.py migrate
python manage.py load_demo
```

It prints a password for the demo users (shown once). To choose your own, run `DEMO_PASSWORD=your-password python manage.py load_demo` instead.

### 5. Start the app ("front counter")

```
python manage.py runserver
```

Leave this window open. Open your web browser and go to **http://127.0.0.1:8000**

Sign in with the password `load_demo` printed:
- **owner** (an Owner: can do everything)
- **employee** (an Employee: can view, add and edit Products, and record restocks)

### 6. Start the background worker ("back office")

Open a **second** Terminal window (`Command + N`), then:

```
cd ~/Desktop/"Shelf Confidence"
source .venv/bin/activate
python manage.py run_worker
```

The worker reads the sample Faire orders, updates the counts, makes Low-Stock Lists and "sends" Reminder emails. Until an email service is set up, **the emails are printed in this Terminal window** instead of being sent.

Refresh the Dashboard and you'll see the counts change.

To stop either window, click it and press `Control + C`.

---

## Put the online demo on Render

The app is set up to run online as a demo: the website and the background worker run together, and the demo company (users owner and employee) is created automatically. Render asks you for a DEMO_PASSWORD when you deploy; that's their password. It is never stored in the code. The online demo uses a small database that resets when Render restarts it, so it always starts fresh. Live Faire, PostgreSQL, real login and real email are still next steps.

1. Put this folder on GitHub (GitHub Desktop: File > Add Local Repository > create a repository here > Publish). Keep it **Public** so your instructor can open the code.
2. Sign in to render.com with GitHub. Click **New > Blueprint**, pick the repository, and click **Apply**. Render reads `render.yaml`.
3. Wait for the deploy to say **Live** (about 5 minutes). Open the address it shows, like `https://shelf-confidence.onrender.com`.

The free plan sleeps after about 15 minutes without visitors; the first visit after that takes about a minute to wake up.

---

## New in this version

- **Forecast** (menu: Forecast). For each product and supply it averages the last 8 weeks of sales (Faire sales minus cancelled ones, plus uploaded past sales) and shows when it runs out, an order-by date (run-out date minus the item's lead time) and a suggested amount (enough for the lead time plus 30 days). Items with less than 8 weeks of history say so. Set an item's lead time on its edit page. The demo includes 10 weeks of sample past sales so there's something to see.
- **PayPal invoices** (Orders > Upload PayPal invoices, Owners only). Upload PayPal's Activity download report as CSV. Every invoice except drafts lowers your counts as soon as it comes in, paid or not, exactly like a Faire order; cancelled invoices give the stock back (Bundles and supply rules included), the same invoice never counts twice, and unknown items go to the review list.
- **Employee permissions** (Settings > Team, Owners only). Tick or untick what each Employee can do: add products, edit products, record restocks. All are on for new Employees. Turned-off actions disappear from their screens and are blocked if they try the web address directly. Owners can always do everything.
- **Supply rules refuse bad settings.** "Units that fit in one" must be at least 1 (found by my unit test plan).

After updating, run these once in Terminal (with the toolbox switched on):

```
pip install -r requirements.txt
python manage.py migrate
python manage.py add_demo_history
```

---

## What to try

1. **Dashboard:** totals, what needs attention, the latest Low-Stock List, Reminders, and one Faire order waiting for review.
2. **Review list:** order FA-1003 contains a mug that isn't one of your Products. Add a "Ceramic Mug" Product (SKU `MUG-01`), give it a starting count, then link it on the Review list. The order is counted right away.
3. **Record restock:** add 50 Shipping labels. The "Out of stock" badge goes away.
4. **Supply rules:** the demo uses 1 box and 1 label per order, and 1 baggy per 20 units of each Product (rounded up).
5. **Products:** filter by In stock / Low / Out, search, and sort. Open a product to see its History: every change to its count, and why.
6. **Add Product:** try saving a SKU that already exists; the form keeps what you typed and points to the problem.
7. **Sign in as the employee:** Owner-only pages (Review list, Faire, Team, Past sales) are hidden and refused.

To start over with a fresh demo: stop both windows, delete the file `db.sqlite3` in the project folder, and repeat step 4.

---

## Run the automatic checks

With the toolbox switched on (step 3):

```
pytest
```

You should see `80 passed, 1 skipped`. These checks prove things the design promised, such as:

- the same Faire order never counts twice, even when it arrives three times;
- a Bundle reduces each item inside it, and Supplies are used up by the rules;
- a cancelled order gives its stock back exactly once;
- if Faire is down, no orders are lost once it's back;
- one company can never see another company's data;
- Employees can't use Owner-only actions.

The skipped check needs a PostgreSQL database. It tests two copies of the same order arriving at the very same moment, and runs automatically when the app uses PostgreSQL.

---

## How the code is organised

Each folder is one module from the design document:

| Folder | Design module | What it does |
| --- | --- | --- |
| `accounts/` | Identity & Access | Companies, Owners, Employees, who may do what |
| `catalog/` | Catalog | Products, Bundles, Supplies, Supply rules |
| `ledger/` | Inventory Ledger | The **only** code that changes stock (`ledger/services.py`) |
| `channels/` | Channel Integration | The Faire Connector: reading orders, the onboarding import, the review list |
| `planning/` | Planning | Low-Stock Lists, uploaded past sales |
| `notifications/` | Notifications | Reminder emails, the job table, the background worker |
| `dashboard/` | Dashboard | The screens (`views.py`) and their web addresses (`urls.py`) |
| `templates/` | — | What each screen looks like (HTML). Colours and spacing are in `templates/partials/styles.html` |
| `tests/` | — | The automatic checks |
| `sample_faire/` | — | The made-up Faire orders and products used for the demo |

The most important file is **`ledger/services.py`**. Its `record_sale` function is the "Record Sale" contract from the design.

---

## What's not done yet

These need something from outside before they can be finished:

1. **Real Faire connection.** Faire must approve Shelf Confidence as an app and give you an *application ID* and *secret*. Then two things are needed in `channels/faire.py`:
   - fill in `LiveFaireClient.list_orders_since` and `list_products`, using Faire's documented order and product fields;
   - check that the order states in `COUNTED_STATES` and `CANCELLED_STATES` match Faire's real state names.

   The two headers Faire requires are already written. Also still to build: the "Connect Faire" sign-in step for each company, and encrypting the stored Faire token.
2. **Login service.** Sign-in currently uses Django's own usernames and passwords. Switch to an OpenID Connect login service once you pick one.
3. **Email service.** Pick one, then set `EMAIL_BACKEND` and its settings on your host.
4. **Hosting.** Choose a host that runs a web process, an always-on worker, and a PostgreSQL database. The host runs these two commands:
   - web: `python manage.py migrate && gunicorn config.wsgi` (add `gunicorn` to requirements.txt)
   - worker: `python manage.py run_worker`

   Then set these settings on the host: `SECRET_KEY`, `DEBUG=0`, `ALLOWED_HOSTS`, `DATABASE_URL`, and the Faire and email settings.
5. **Faire's own export file** for past sales. Upload a sample so its columns can be recognised. CSV files with date, SKU and quantity columns already work.
6. **Later features** from the design: write-back to Faire, Shopify, damage and refund adjustments, and the Manufacturing Forecast.
