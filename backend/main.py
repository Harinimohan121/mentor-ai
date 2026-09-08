from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from app.services.gemini import generate_reply

app = FastAPI(
    title="Mentor AI",
    description="Multi-Agent AI Platform for Adaptive Visual Learning",
    version="0.1.0"
)


@app.get("/")
def root():
    return {
        "message": "Mentor AI backend is running!"
    }


class ChatRequest(BaseModel):
    prompt: str


class ChatResponse(BaseModel):
    reply: str


@app.post("/chat", response_model=ChatResponse)
def chat(request: ChatRequest):
    """Sanity-check endpoint: sends a prompt straight to Gemini and returns the reply."""
    try:
        reply = generate_reply(request.prompt)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return ChatResponse(reply=reply)