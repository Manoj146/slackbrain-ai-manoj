from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
import logging

logger = logging.getLogger("slack_kb")

class SlackKBException(Exception):
    """Base exception class for Slack Knowledge Base application."""
    def __init__(self, message: str, status_code: int = 400):
        self.message = message
        self.status_code = status_code
        super().__init__(self.message)

class DocumentParsingError(SlackKBException):
    """Raised when parsing document contents (PDF, DOCX, URL) fails."""
    def __init__(self, message: str):
        super().__init__(message, status_code=422)

class VectorDBError(SlackKBException):
    """Raised when encountering issues with vector indexing or querying in Qdrant."""
    def __init__(self, message: str):
        super().__init__(message, status_code=500)

class LLMServiceError(SlackKBException):
    """Raised when interactions with the OpenRouter API fail."""
    def __init__(self, message: str):
        super().__init__(message, status_code=502)

class SlackVerificationError(SlackKBException):
    """Raised when Slack webhook signature verification fails."""
    def __init__(self, message: str):
        super().__init__(message, status_code=401)

def register_exception_handlers(app: FastAPI):
    """Register custom exception handlers on the FastAPI application instance."""
    @app.exception_handler(SlackKBException)
    async def slack_kb_exception_handler(request: Request, exc: SlackKBException):
        logger.error(f"Application error: {exc.message} (Status: {exc.status_code})")
        return JSONResponse(
            status_code=exc.status_code,
            content={"success": False, "error": exc.message}
        )

    @app.exception_handler(Exception)
    async def global_exception_handler(request: Request, exc: Exception):
        logger.exception("Unhandle system exception occurred:")
        return JSONResponse(
            status_code=500,
            content={"success": False, "error": "An internal server error occurred."}
        )
