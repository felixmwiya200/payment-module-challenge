# Installation & Deployment Guide

## 1. Zero-Database Sandbox Demo

Run the self-contained ASGI and mock I-STEM demonstration without PostgreSQL:

```bash
git clone -b feat/team-payment-module https://github.com/felixmwiya200/payment-module-challenge.git
cd payment-module-challenge
pip install -e ".[dev]"
python scripts/sandbox_demo.py
python scripts/sandbox_demo.py --serve
```
With `--serve`, open `http://127.0.0.1:8000/ui` for the Maker-Checker browser console or `http://127.0.0.1:8000/docs` for Swagger UI.

## 2. Docker Compose (Recommended Full Stack)

```bash
cp .env.example .env
docker compose up --build -d
curl http://localhost:8000/health
```

PostgreSQL initializes `db/schema.sql` automatically; FastAPI runs at `http://localhost:8000` (`/docs` for OpenAPI).

## 3. Local Python & PostgreSQL

```bash
pip install -e ".[dev]"
psql -U postgres -c "CREATE DATABASE istem_payments;"
psql -U postgres -d istem_payments -f db/schema.sql
pytest -v
uvicorn app.main:app --reload --port 8000
```

On Windows PowerShell, run unit tests and optional PostgreSQL integration tests via:

```powershell
.\scripts\test_all.ps1
```
