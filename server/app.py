"""
DevOps Incident Response – FastAPI Server (v5.6 / OpenEnv Core)
=============================================================
Cleaned up backend running on port 8001 (internal).
Restructured for direct Streamlit serving on port 8000.
v5.6: Fixed 'DevOpsObservation' object has no attribute 'to_dict' bug.
"""
from __future__ import annotations
import os
import time
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from openenv.core.env_server import create_fastapi_app
from env.environment import DevOpsEnv, VALID_ACTIONS
from env.models import DevOpsAction, DevOpsObservation
from env.tasks import get_task_ids, get_tasks_detailed, register_dynamic_task

# ---------------------------------------------------------------------------
# Setup OpenEnv Server
# ---------------------------------------------------------------------------

MAX_STEPS = 15  # mirrors environment's hard limit

# Global environment instance
env_instance = DevOpsEnv()

# Helper to safely convert any object to dict (Pydantic or Dataclass)
def safe_to_dict(obj: Any) -> Dict[str, Any]:
    if isinstance(obj, dict):
        return obj
    if hasattr(obj, "model_dump"):
        return obj.model_dump()
    if hasattr(obj, "dict"):
        return obj.dict()
    if hasattr(obj, "to_dict"):
        return obj.to_dict()
    # Fallback to vars if all else fails
    try:
        return vars(obj)
    except:
        return {}

# Factory returns our singleton so custom endpoints stay in sync.
app = create_fastapi_app(lambda: env_instance, DevOpsAction, DevOpsObservation)

app.title = "DevOps Incident Response Environment (v5.6 / OpenEnv)"
app.version = "5.6.0"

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
    version: str = "5.6.0"

# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@app.get("/", tags=["Meta"])
async def root():
    return {
        "message": "DevOps AI Simulator v5.6.0-PROD is running on port 8001",
        "api_docs": "/docs",
        "endpoints": {
            "reset": "/reset (POST)",
            "step": "/step (POST)",
            "auto_run": "/auto-run (POST)",
            "chat": "/chat (POST)",
            "generate": "/generate (POST)",
            "tasks": "/tasks (GET)"
        }
    }

@app.get("/health", response_model=HealthResponse, tags=["Meta"])
async def health():
    return HealthResponse()

@app.get("/tasks", response_model=List[Dict[str, str]], tags=["Meta"])
async def list_tasks():
    return get_tasks_detailed()

@app.post("/reset", tags=["Core"])
async def reset(body: ResetRequest = ResetRequest(), debug: bool = False):
    observation = env_instance.reset(task_id=body.task_id)
    _actions_history.clear()
    
    return {
        "observation": safe_to_dict(observation),
        "reward": 0.0,
        "done": False,
        "info": getattr(observation, "info", {})
    }

@app.post("/step", tags=["Core"])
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

@app.post("/auto-run", response_model=AutoRunResponse, tags=["AI Operations"])
async def auto_run(body: AutoRunRequest):
    from inference import get_action_with_reasoning
    
    # 1. Reset
    obs = env_instance.reset(task_id=body.task_id)
    current_obs_dict = safe_to_dict(obs)
    
    steps_history: List[AutoRunStepResult] = []
    total_reward = 0.0
    local_actions_taken: List[str] = []
    rewards_history: List[float] = []

    for i in range(MAX_STEPS):
        # 2. Get AI suggestion
        try:
            result = get_action_with_reasoning(
                current_obs_dict, 
                local_actions_taken, 
                rewards_history=rewards_history
            )
        except Exception as e:
            # Fatal loop error
            break

        action_str = result["action"]
        ai_reasoning = result.get("reasoning", "Executing AI-suggested SRE action...")
        
        # 3. Step
        new_obs = env_instance.step(DevOpsAction(action_str=action_str))
        
        reward = float(getattr(new_obs, "reward", 0.0))
        done = getattr(new_obs, "done", False)
        
        local_actions_taken.append(action_str)
        rewards_history.append(reward)
        total_reward += reward
        
        # 4. Record History
        steps_history.append(AutoRunStepResult(
            step=i+1,
            action=action_str,
            reasoning=ai_reasoning,
            reward=reward,
            status=new_obs.status if hasattr(new_obs, "status") else "degraded",
            cpu_usage=new_obs.cpu_usage if hasattr(new_obs, "cpu_usage") else 0,
            memory_usage=new_obs.memory_usage if hasattr(new_obs, "memory_usage") else 0,
            db_latency=new_obs.db_latency if hasattr(new_obs, "db_latency") else "normal",
            message=getattr(new_obs, "message", ""),
            logs=new_obs.logs if hasattr(new_obs, "logs") else "",
            services=new_obs.services if hasattr(new_obs, "services") else []
        ))
        
        current_obs_dict = safe_to_dict(new_obs)
        if done:
            break
            
    return AutoRunResponse(
        steps=steps_history,
        final_status="Task Completed" if total_reward > 0.8 else "Task Failed",
        total_steps=len(steps_history),
        total_reward=total_reward
    )

@app.post("/chat", response_model=ChatResponse, tags=["AI Operations"])
async def chat(body: ChatRequest):
    from inference import chat_diagnose
    
    # Ensure we get a dict
    obs = env_instance._sys_state
    current_obs_dict = safe_to_dict(obs)
    
    result = chat_diagnose(current_obs_dict, _actions_history, body.message)
    
    return ChatResponse(
        diagnosis=result.get("diagnosis", "AI scan complete."),
        reasoning=result.get("reasoning", "Analyzed system metrics against historical context."),
        suggested_action=result.get("suggested_action", "check_logs")
    )

@app.post("/generate", response_model=GenerateResponse, tags=["Scenario Management"])
async def generate_task(body: GenerateRequest):
    task_id = body.task_id or f"task_{int(time.time())}"
    new_task = register_dynamic_task(task_id=task_id, difficulty=body.difficulty, seed=body.seed)
    
    return GenerateResponse(
        task_id=task_id,
        description=new_task["description"],
        difficulty=body.difficulty,
        root_causes=new_task["root_causes"]
    )