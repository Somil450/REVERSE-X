# Run formatting, linting, static type checking, migrations smoke check, and tests
$ErrorActionPreference = "Stop"

.\.venv\Scripts\ruff.exe check .
.\.venv\Scripts\ruff.exe format --check .
.\.venv\Scripts\mypy.exe core adapters apps
.\.venv\Scripts\pytest.exe

Push-Location apps/dashboard
npm run build
Pop-Location
