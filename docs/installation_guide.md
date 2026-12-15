# Installation & Deployment Guide

## 1. Docker Compose (Recommended)
```bash
git clone https://github.com/felixmwiya200/payment-module-challenge.git
cd payment-module-challenge
cp .env.example .env
docker compose up --build -d
```
PostgreSQL initializes `db/schema.sql` automatically; FastAPI runs at `http://localhost:8000` (`/docs` for OpenAPI).

## 2. Local Python & PostgreSQL
```bash
pip install -e ".[dev]"
psql -U postgres -c "CREATE DATABASE istem_payments;"
psql -U postgres -d istem_payments -f db/schema.sql
pytest -v
uvicorn app.main:app --reload --port 8000
```
