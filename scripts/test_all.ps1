$ErrorActionPreference = "Stop"
Remove-Item Env:TEST_DATABASE_URL -ErrorAction SilentlyContinue

if (Get-Command psql -ErrorAction SilentlyContinue) {
    $env:PGPASSWORD = "istem_secret"
    psql -h 127.0.0.1 -U istem -d istem_payments -c "DROP DATABASE IF EXISTS istem_payments_test;"
    psql -h 127.0.0.1 -U istem -d istem_payments -c "CREATE DATABASE istem_payments_test;"
    psql -h 127.0.0.1 -U istem -d istem_payments_test -v ON_ERROR_STOP=1 -f db/schema.sql
    $env:TEST_DATABASE_URL = "postgresql://istem:istem_secret@127.0.0.1:5432/istem_payments_test"
} else {
    Write-Host "psql not found; running unit tests only (PostgreSQL integration tests will skip)." -ForegroundColor Yellow
}

try {
    pytest -v --cov=app --cov-report=term-missing
} finally {
    Remove-Item Env:TEST_DATABASE_URL -ErrorAction SilentlyContinue
    Remove-Item Env:PGPASSWORD -ErrorAction SilentlyContinue
}