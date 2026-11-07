from urllib.parse import urlsplit
import asyncio

from fastapi import APIRouter, HTTPException, Request, Response

from app.assistant.models import AssistantResponse, MessageRequest
from app.assistant.voice import MAX_AUDIO_BYTES, VoiceError
from pydantic import BaseModel, ConfigDict, Field

router = APIRouter(prefix="/api/assistant/v1", tags=["assistant"])


def require_same_origin(request: Request) -> None:
    origin = request.headers.get("origin")
    if origin:
        parsed = urlsplit(origin)
        if (parsed.scheme, parsed.netloc) != (request.url.scheme, request.url.netloc):
            raise HTTPException(
                403, "Assistant requests must come from Bean's own page"
            )


def voice_service(request: Request):
    require_same_origin(request)
    voice = getattr(request.app.state, "voice", None)
    if (
        getattr(request.app.state, "assistant", None) is None
        or voice is None
        or not voice.settings.bean_voice_enabled
    ):
        raise HTTPException(404, "Voice assistant is disabled")
    return voice


class SpeechRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    text: str = Field(min_length=1, max_length=1200)


@router.get("/status")
async def status(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    voice = getattr(request.app.state, "voice", None)
    available = (
        voice.availability()
        if voice
        else {"enabled": False, "stt": False, "tts": False}
    )
    return {
        "enabled": getattr(request.app.state, "assistant", None) is not None,
        "mode": "voice" if available["stt"] else "text",
        "llm": False,
        "audio": available["stt"],
        "voice": available,
    }


@router.post("/message", response_model=AssistantResponse)
async def message(payload: MessageRequest, request: Request, response: Response):
    assistant = getattr(request.app.state, "assistant", None)
    if assistant is None:
        raise HTTPException(status_code=404, detail="Text assistant is disabled")
    require_same_origin(request)
    response.headers["Cache-Control"] = "no-store"
    return await assistant.respond(payload.message)


@router.post("/transcribe")
async def transcribe(request: Request):
    voice = voice_service(request)
    if request.headers.get("content-type", "").split(";")[0] != "audio/wav":
        raise HTTPException(415, "Send audio/wav")
    data = bytearray()
    try:
        async with asyncio.timeout(10):
            async for chunk in request.stream():
                if len(data) + len(chunk) > MAX_AUDIO_BYTES:
                    raise HTTPException(413, "Recording is too large")
                data.extend(chunk)
        text = await voice.transcribe(bytes(data))
    except TimeoutError:
        raise HTTPException(408, "Recording upload timed out") from None
    except VoiceError as error:
        raise HTTPException(error.status_code, str(error)) from None
    # Transcription itself never executes a tool.
    from fastapi.responses import JSONResponse

    return JSONResponse(
        {"text": text, "confirm": False},
        headers={"Cache-Control": "no-store"},
    )


@router.post("/speak")
async def speak(payload: SpeechRequest, request: Request):
    voice = voice_service(request)
    try:
        audio = await voice.synthesize(payload.text)
    except VoiceError as error:
        raise HTTPException(error.status_code, str(error)) from None
    return Response(
        audio, media_type="audio/wav", headers={"Cache-Control": "no-store"}
    )
