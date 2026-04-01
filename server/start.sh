#!/bin/bash
set -e

cd /app/env

export PYTHONPATH=/app/env:${PYTHONPATH}

# Tell Streamlit where the FastAPI backend lives (internal)
export API_URL=http://localhost:8001

# Start FastAPI backend on internal port 8001
/app/.venv/bin/uvicorn server.app:app --host 0.0.0.0 --port 8001 --workers 1 &

# Give FastAPI a moment to start
sleep 2

# Start Streamlit directly on port 8000 (the HF-exposed port)
/app/.venv/bin/streamlit run streamlit_app.py \
    --server.port 8000 \
    --server.address 0.0.0.0 \
    --server.headless true \
    --server.enableCORS false \
    --server.enableXsrfProtection false
