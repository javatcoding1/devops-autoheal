#!/bin/bash
set -e

cd /app/env
export PYTHONPATH=/app/env:${PYTHONPATH}

# Tell Streamlit and the UI where the FastAPI gateway lives
# Since they are on the same port 8000 (proxied), this is now simpler.
export API_URL=http://localhost:8000

echo "🚀 Starting Unified Gateway (FastAPI) on Port 8000..."
# Start FastAPI backend on the public port 8000
/app/.venv/bin/uvicorn server.app:app --host 0.0.0.0 --port 8000 --workers 1 &

# Give FastAPI a moment to start
sleep 2

echo "🖥️ Starting Streamlit UI on Internal Port 8501..."
# Start Streamlit on an internal port (proxied by FastAPI)
/app/.venv/bin/streamlit run streamlit_app.py \
    --server.port 8501 \
    --server.address 0.0.0.0 \
    --server.headless true \
    --server.enableCORS false \
    --server.enableXsrfProtection false \
    --server.baseUrlPath /web
