#!/usr/bin/env bash
# Render runs this to start the app. Online demo setup:
# 1. set up the database, 2. load the demo company (skipped if it exists),
# 3. start the background worker, 4. start the website.
set -o errexit
python manage.py migrate --no-input
python manage.py load_demo || true
python manage.py add_demo_history || true
python manage.py run_worker &
exec gunicorn config.wsgi --bind 0.0.0.0:${PORT:-10000} --workers 1 --threads 4 --timeout 120
