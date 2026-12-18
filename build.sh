#!/usr/bin/env bash
# Render runs this once per deploy: install tools and gather CSS/images.
set -o errexit
pip install -r requirements.txt
python manage.py collectstatic --no-input
