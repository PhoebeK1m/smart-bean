from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request, Response

from app.assistant.models import AssistantResponse, MessageRequest

router = APIRouter(prefix="/api/assistant/v1", tags=["assistant"])


@router.get("/status")
async def status(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return {
        "enabled": getattr(request.app.state, "assistant", None) is not None,
        "mode": "text",
        "llm": False,
        "audio": False,
    }


@router.post("/message", response_model=AssistantResponse)
async def message(payload: MessageRequest, request: Request, response: Response):
    assistant = getattr(request.app.state, "assistant", None)
    if assistant is None:
        raise HTTPException(status_code=404, detail="Text assistant is disabled")
    origin = request.headers.get("origin")
    if origin:
        parsed = urlsplit(origin)
        if (parsed.scheme, parsed.netloc) != (request.url.scheme, request.url.netloc):
            raise HTTPException(
                status_code=403,
                detail="Assistant requests must come from Bean's own page",
            )
    response.headers["Cache-Control"] = "no-store"
    return await assistant.respond(payload.message)
