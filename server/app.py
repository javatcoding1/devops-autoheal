"""
DevOps Incident Response – Unified API & UI Gateway (v6.2-PROD)
=============================================================
Unified Gateway serving both FastAPI (API) and Streamlit (UI) on Port 8000.
v6.2: Refactored with Middleware Proxy for maximum API compatibility.
"""
from __future__ import annotations
import os
import time
import asyncio
from typing import Any, Dict, List, Optional

import httpx
import uvicorn
import websockets
from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from starlette.middleware.base import BaseHTTPMiddleware

from openenv.core.env_server import create_fastapi_app
from env.environment import DevOpsEnv, VALID_ACTIONS
from env.models import DevOpsAction, DevOpsObservation
from env.tasks import get_task_ids, get_tasks_detailed, register_dynamic_task

# ---------------------------------------------------------------------------
# Constants & Config
# ---------------------------------------------------------------------------

MAX_STEPS = 15
STREAMLIT_HOST = "http://localhost:8501"

# Global environment instance
env_instance = DevOpsEnv()

# Helper to safely convert any object to dict
def safe_to_dict(obj: Any) -> Dict[str, Any]:
    if isinstance(obj, dict): return obj
    if hasattr(obj, "model_dump"): return obj.model_dump()
    if hasattr(obj, "dict"): return obj.dict()
    if hasattr(obj, "to_dict"): return obj.to_dict()
    try: return vars(obj)
    except: return {}

# ---------------------------------------------------------------------------
# Proxy Middleware
# ---------------------------------------------------------------------------

class StreamlitProxyMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, proxy_host: str):
        super().__init__(app)
        self.proxy_host = proxy_host
        self.client = httpx.AsyncClient(base_url=proxy_host)

    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        
        # 1. Skip proxy for standard OpenEnv API & Documentation routes
        api_prefixes = (
            "/reset", "/step", "/health", "/tasks", 
            "/auto-run", "/chat", "/generate",
            "/docs", "/openapi.json", "/redoc"
        )
        if path == "/" or any(path.startswith(p) for p in api_prefixes):
            return await call_next(request)

        # 2. Proxy everything else to Streamlit (8501)
        query = request.url.query
        url = f"{path}?{query}" if query else path
        
        try:
            req = self.client.build_request(
                method=request.method,
                url=url,
                headers=request.headers.raw,
                content=await request.body()
            )
            res = await self.client.send(req, stream=True)
            return StreamingResponse(
                res.aiter_raw(),
                status_code=res.status_code,
                headers=res.headers
            )
        except Exception as e:
            return HTMLResponse(content=f"UI Proxy Error: {str(e)}", status_code=502)

# ---------------------------------------------------------------------------
# Setup App
# ---------------------------------------------------------------------------

# Use create_fastapi_app for core routes (/reset, /step, /health, /tasks)
app = create_fastapi_app(lambda: env_instance, DevOpsAction, DevOpsObservation)

# Add our custom UI Proxy Middleware
app.add_middleware(StreamlitProxyMiddleware, proxy_host=STREAMLIT_HOST)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.title = "DevOps Incident Response Engine (v6.2-PROD)"
app.version = "6.2.0"

# Context tracking for chat endpoint
_actions_history: List[str] = []

# ---------------------------------------------------------------------------
# Custom Schemas
# ---------------------------------------------------------------------------

class GenerateRequest(BaseModel):
    task_id: Optional[str] = None
    difficulty: str = "medium"
    seed: Optional[int] = None

class ChatRequest(BaseModel):
    message: str

class ChatResponse(BaseModel):
    diagnosis: str
    reasoning: str
    suggested_action: str

class AutoRunRequest(BaseModel):
    task_id: Optional[str] = None

class AutoRunStepResult(BaseModel):
    step: int
    action: str
    reasoning: str
    reward: float
    status: str
    cpu_usage: int
    memory_usage: int
    db_latency: str
    message: str
    logs: str
    services: List[str]

class AutoRunResponse(BaseModel):
    steps: List[AutoRunStepResult]
    final_status: str
    total_steps: int
    total_reward: float

# ---------------------------------------------------------------------------
# Overridden/Modified Core API (To clear history)
# ---------------------------------------------------------------------------

@app.post("/reset", tags=["API"], override=True)
async def reset_with_history(body: Optional[Dict] = None):
    # This ensures we clear history when the automated test (or user) resets
    task_id = (body or {}).get("task_id")
    observation = env_instance.reset(task_id=task_id)
    _actions_history.clear()
    return safe_to_dict(observation)

@app.post("/step", tags=["API"], override=True)
async def step_with_history(body: Dict):
    action_str = body.get("action")
    observation = env_instance.step(DevOpsAction(action_str=action_str))
    _actions_history.append(action_str)
    return safe_to_dict(observation)

# ---------------------------------------------------------------------------
# Custom Operations
# ---------------------------------------------------------------------------

@app.post("/auto-run", response_model=AutoRunResponse, tags=["AI Ops"])
async def auto_run(body: AutoRunRequest):
    from inference import get_action_with_reasoning
    obs = env_instance.reset(task_id=body.task_id)
    current_obs_dict = safe_to_dict(obs)
    steps_history, total_reward = [], 0.0
    local_actions_taken, rewards_history = [], []

    for i in range(MAX_STEPS):
        try:
            result = get_action_with_reasoning(current_obs_dict, local_actions_taken, rewards_history=rewards_history)
        except: break
        action_str = result["action"]
        ai_reasoning = result.get("reasoning", "Executing AI action...")
        new_obs = env_instance.step(DevOpsAction(action_str=action_str))
        reward, done = float(getattr(new_obs, "reward", 0.0)), getattr(new_obs, "done", False)
        local_actions_taken.append(action_str)
        rewards_history.append(reward)
        total_reward += reward
        steps_history.append(AutoRunStepResult(
            step=i+1, action=action_str, reasoning=ai_reasoning, reward=reward,
            status=getattr(new_obs, "status", "degraded"),
            cpu_usage=getattr(new_obs, "cpu_usage", 0),
            memory_usage=getattr(new_obs, "memory_usage", 0),
            db_latency=getattr(new_obs, "db_latency", "normal"),
            message=getattr(new_obs, "message", ""),
            logs=getattr(new_obs, "logs", ""),
            services=getattr(new_obs, "services", [])
        ))
        current_obs_dict = safe_to_dict(new_obs)
        if done: break
            
    return AutoRunResponse(steps=steps_history, final_status="Task Completed" if total_reward > 0.8 else "Task Failed", total_steps=len(steps_history), total_reward=total_reward)

@app.post("/chat", response_model=ChatResponse, tags=["AI Ops"])
async def chat(body: ChatRequest):
    from inference import chat_diagnose
    current_obs_dict = safe_to_dict(env_instance._sys_state)
    result = chat_diagnose(current_obs_dict, _actions_history, body.message)
    return ChatResponse(diagnosis=result.get("diagnosis", ""), reasoning=result.get("reasoning", ""), suggested_action=result.get("suggested_action", ""))

@app.get("/")
async def root_redirect():
    return RedirectResponse(url="/web")

# ---------------------------------------------------------------------------
# WebSocket Gateway
# ---------------------------------------------------------------------------

@app.websocket("/_stcore/stream")
async def proxy_ws(websocket: WebSocket):
    await websocket.accept()
    ws_url = f"ws://localhost:8501/_stcore/stream"
    try:
        async with websockets.connect(ws_url) as target_ws:
            async def forward_to_ui():
                try:
                    while True:
                        data = await websocket.receive_bytes()
                        await target_ws.send(data)
                except: pass
            async def forward_to_client():
                try:
                    while True:
                        data = await target_ws.recv()
                        await websocket.send_bytes(data)
                except: pass
            await asyncio.gather(forward_to_ui(), forward_to_client())
    except Exception as e:
        print(f"WS Proxy Error: {e}")
    finally:
        await websocket.close()

# ---------------------------------------------------------------------------
# Entry Point
# ---------------------------------------------------------------------------

def main():
    port = int(os.getenv("PORT", 8000))
    uvicorn.run("my_env.server.app:app", host="0.0.0.0", port=port, reload=False)

if __name__ == "__main__":
    main()