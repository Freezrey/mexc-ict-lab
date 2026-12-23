# Run one live MEXC Cross-Margin paper-trade scan locally (Top 30 crypto-only, $50 wallet, $1 SL)
$ErrorActionPreference = "Stop"
& "$PSScriptRoot\backend\.venv\Scripts\python.exe" "$PSScriptRoot\backend\scripts\paper_trader.py" --top 30 --max-open 3 --workers 2
