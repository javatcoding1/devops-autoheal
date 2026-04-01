"""
DevOps Incident Response – Unified API & UI Gateway (v6.1-PROD)
=============================================================
Unified Gateway serving both FastAPI (API) and Streamlit (UI) on Port 8000.
v6.1: Added main() and __name__ == "__main__" for OpenEnv validation.
"""
from __future__ import annotations
import os
import time
import asyncio
from typing import Any, Dict, List, Optional

import httpx
import uvicorn
from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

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
# Create Core FastAPI App
# ---------------------------------------------------------------------------

app = create_fastapi_app(lambda: env_instance, DevOpsAction, DevOpsObservation)

app.title = "DevOps Incident Response Engine (v6.1-PROD)"
app.version = "6.1.0"

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Context tracking for chat endpoint
_actions_history: List[str] = []

# ---------------------------------------------------------------------------
# Request / Response Schemas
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

class GenerateResponse(BaseModel):
    task_id: str
    description: str
    difficulty: str
    root_causes: List[str]

class AutoRunRequest(BaseModel):
    task_id: Optional[str] = None

class ResetRequest(BaseModel):
    task_id: Optional[str] = None

class StepRequest(BaseModel):
    action: str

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

class HealthResponse(BaseModel):
    status: str = "ok"
    environment: str = "DevOps Incident Response Environment"
    version: str = "6.1.0"

# ---------------------------------------------------------------------------
# API Endpoints (Direct)
# ---------------------------------------------------------------------------

@app.get("/health", response_model=HealthResponse, tags=["API"])
async def health():
    return HealthResponse()

@app.get("/tasks", response_model=List[Dict[str, str]], tags=["API"])
async def list_tasks():
    return get_tasks_detailed()

@app.post("/reset", tags=["API"])
async def reset(body: ResetRequest = ResetRequest(), debug: bool = False):
    observation = env_instance.reset(task_id=body.task_id)
    _actions_history.clear()
    return {
        "observation": safe_to_dict(observation),
        "reward": 0.0,
        "done": False,
        "info": getattr(observation, "info", {})
    }

@app.post("/step", tags=["API"])
async def step(body: StepRequest):
    action_str = body.action
    observation = env_instance.step(DevOpsAction(action_str=action_str))
    _actions_history.append(action_str)
    return {
        "observation": safe_to_dict(observation),
        "reward": float(getattr(observation, "reward", 0.0)),
        "done": getattr(observation, "done", False),
        "info": getattr(observation, "info", {})
    }

@app.post("/auto-run", response_model=AutoRunResponse, tags=["API"])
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

@app.post("/chat", response_model=ChatResponse, tags=["API"])
async def chat(body: ChatRequest):
    from inference import chat_diagnose
    current_obs_dict = safe_to_dict(env_instance._sys_state)
    result = chat_diagnose(current_obs_dict, _actions_history, body.message)
    return ChatResponse(diagnosis=result.get("diagnosis", ""), reasoning=result.get("reasoning", ""), suggested_action=result.get("suggested_action", ""))

@app.post("/generate", response_model=GenerateResponse, tags=["API"])
async def generate_task(body: GenerateRequest):
    task_id = body.task_id or f"task_{int(time.time())}"
    new_task = register_dynamic_task(task_id=task_id, difficulty=body.difficulty, seed=body.seed)
    return GenerateResponse(task_id=task_id, description=new_task["description"], difficulty=body.difficulty, root_causes=new_task["root_causes"])

# ---------------------------------------------------------------------------
# UI Proxy Endpoints (Port 8501 -> Port 8000)
# ---------------------------------------------------------------------------

# Root redirect to UI
@app.get("/")
async def root_redirect():
    return RedirectResponse(url="/web")

client = httpx.AsyncClient(base_url=STREAMLIT_HOST)

async def _proxy_handler(request: Request):
    path = request.url.path
    query = request.url.query
    url = f"{path}?{query}" if query else path
    
    # We don't want to proxy our own API routes
    if path.startswith(("/reset", "/step", "/health", "/tasks", "/auto-run", "/chat", "/generate", "/docs", "/openapi.json")):
        return None

    try:
        req = client.build_request(
            method=request.method,
            url=url,
            headers=request.headers.raw,
            content=await request.body()
        )
        res = await client.send(req, stream=True)
        return StreamingResponse(
            res.aiter_raw(),
            status_code=res.status_code,
            headers=res.headers
        )
    except Exception as e:
        return HTMLResponse(content=f"UI Proxy Error: {str(e)}", status_code=502)

@app.api_route("/web{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
async def proxy_web(request: Request): return await _proxy_handler(request)

@app.api_route("/_stcore{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
async def proxy_stcore(request: Request): return await _proxy_handler(request)

@app.api_route("/static{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
async def proxy_static(request: Request): return await _proxy_handler(request)

@app.websocket("/_stcore/stream")
async def proxy_ws(websocket: WebSocket):
    import websockets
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
    """Entry point for openenv multi-mode deployment."""
    port = int(os.getenv("PORT", 8000))
    # Note: Use module-level string for reload compatibility
    uvicorn.run("my_env.server.app:app", host="0.0.0.0", port=port, reload=False)

if __name__ == "__main__":
    main()