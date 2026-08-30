#!/bin/bash

echo "Starting Department AI..."

# 1. Check if virtual environment exists
if [ ! -d ".venv" ]; then
    echo "Virtual environment not found! Creating one..."
    python3 -m venv .venv
fi

# 2. Activate virtual environment
source .venv/bin/activate

# 3. Install requirements if missing
echo "Checking dependencies..."
pip install -r requirements.txt -q

# 4. Check if Neo4j is running (Optional sanity check)
echo "Ensuring database connection is configured..."
if [ ! -f ".env" ]; then
    echo "WARNING: .env file is missing! Please copy .env.example to .env and configure it."
    exit 1
fi

# 5. Start the backend and frontend
echo "================================================="
echo " Starting Server at http://127.0.0.1:8000"
echo " Press Ctrl+C to stop."
echo "================================================="
uvicorn app:app --reload
