from fastapi import FastAPI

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