import uuid
import os
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile, File, Form
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.core.config import settings
from app.core.database import get_db
from app.core.logging import logger
from app.models.document import Document
from app.schemas.document import DocumentResponse
from app.repositories.document_repo import DocumentRepository
from app.repositories.user_repo import UserRepository
from app.services.vector_service import VectorService
from app.services.document_service import DocumentService
from app.services.llm_service import LLMService

router = APIRouter()

TEMP_DIR = "./temp_uploads"
os.makedirs(TEMP_DIR, exist_ok=True)

# Cache real workspace info at startup so we don't call Slack on every request
_SLACK_WORKSPACE: dict = {}

def get_workspace_info() -> dict:
    """
    Lazily fetch and cache bot's own User ID and Team ID from Slack via auth.test.
    Falls back to placeholder values if Slack token is invalid.
    """
    global _SLACK_WORKSPACE
    if _SLACK_WORKSPACE:
        return _SLACK_WORKSPACE

    try:
        from slack_sdk import WebClient
        client = WebClient(token=settings.SLACK_BOT_TOKEN)
        resp = client.auth_test()
        _SLACK_WORKSPACE = {
            "bot_user_id": resp["user_id"],
            "team_id": resp["team_id"],
            "team_name": resp["team"],
            "bot_name": resp["user"],
            "workspace_url": resp["url"],
        }
        logger.info(f"Slack workspace resolved: team={resp['team']} ({resp['team_id']}), bot={resp['user']} ({resp['user_id']})")
    except Exception as e:
        logger.warning(f"Could not resolve Slack workspace info: {e}. Using placeholder defaults.")
        _SLACK_WORKSPACE = {
            "bot_user_id": "U_DEFAULT",
            "team_id": "T_DEFAULT",
            "team_name": "Unknown",
            "bot_name": "slackbrain_ai",
            "workspace_url": "",
        }
    return _SLACK_WORKSPACE


def resolve_owner_id(owner_id: Optional[str]) -> str:
    """Return provided owner_id or fall back to the bot's own Slack user ID."""
    if owner_id and owner_id.strip() and owner_id.lower() != "string":
        return owner_id
    return get_workspace_info()["bot_user_id"]


def resolve_team_id(team_id: Optional[str]) -> str:
    """Return provided team_id or fall back to the real workspace team ID."""
    if team_id and team_id.strip() and team_id.lower() != "string":
        return team_id
    return get_workspace_info()["team_id"]


# ===========================================================
# SLACK WORKSPACE INFO  (handy reference endpoint)
# ===========================================================

@router.get("/slack-info", summary="Get Slack Workspace Info (IDs for testing)")
async def slack_info():
    """
    Returns the real Slack Bot User ID and Team ID fetched directly from your 
    configured SLACK_BOT_TOKEN. Use these values as `owner_id` and `team_id`
    in all other admin routes.
    """
    info = get_workspace_info()
    return {
        "message": "Use these IDs in the owner_id and team_id fields when testing routes.",
        "bot_user_id": info["bot_user_id"],
        "team_id": info["team_id"],
        "team_name": info["team_name"],
        "bot_name": info["bot_name"],
        "workspace_url": info["workspace_url"],
    }


# ===========================================================
# DOCUMENT UPLOAD
# ===========================================================

@router.post("/documents/upload", response_model=DocumentResponse, summary="Upload & Index a Document")
async def upload_document(
    file: UploadFile = File(..., description="File to upload. Supported: .pdf, .docx, .txt, .md"),
    owner_id: Optional[str] = Form(None, description="Slack User ID. Leave blank to use the bot's own ID from workspace."),
    team_id: Optional[str] = Form(None, description="Slack Team ID. Leave blank to auto-detect from SLACK_BOT_TOKEN."),
    scope: str = Form("personal", description="Visibility scope: personal | team | org"),
    db: AsyncSession = Depends(get_db)
):
    """
    Upload a document (PDF, DOCX, TXT), extract text, auto-tag with LLM,
    chunk and index into Qdrant. 

    **owner_id / team_id are optional** — if left blank, the bot's own Slack
    User ID and workspace Team ID (from your `SLACK_BOT_TOKEN`) are used automatically.
    Call `GET /api/v1/admin/slack-info` to see what those IDs are.
    """
    if scope not in ("personal", "team", "org"):
        raise HTTPException(status_code=400, detail="scope must be one of: personal, team, org")

    resolved_owner = resolve_owner_id(owner_id)
    resolved_team  = resolve_team_id(team_id)

    filename = file.filename or "upload"
    file_bytes = await file.read()
    if not file_bytes:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")

    doc_service = DocumentService()
    fname_lower = filename.lower()

    try:
        if fname_lower.endswith(".pdf"):
            extracted_text = doc_service.extract_text_from_pdf(file_bytes)
            content_type = "pdf"
        elif fname_lower.endswith(".docx"):
            extracted_text = doc_service.extract_text_from_docx(file_bytes)
            content_type = "docx"
        elif fname_lower.endswith(".txt") or fname_lower.endswith(".md"):
            extracted_text = file_bytes.decode("utf-8", errors="ignore").strip()
            if not extracted_text:
                raise HTTPException(status_code=422, detail="Text file is empty.")
            content_type = "text"
        else:
            raise HTTPException(
                status_code=415,
                detail=f"Unsupported file: '{filename}'. Accepted formats: .pdf, .docx, .txt, .md"
            )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=422, detail=f"Failed to parse document: {str(e)}")

    user_repo = UserRepository(db)
    await user_repo.get_or_create(slack_user_id=resolved_owner, slack_team_id=resolved_team)

    doc_repo = DocumentRepository(db)
    doc = await doc_repo.create(
        title=filename,
        content_type=content_type,
        owner_id=resolved_owner,
        team_id=resolved_team,
        scope=scope,
    )

    temp_file_path = os.path.join(TEMP_DIR, f"{doc.id}.txt")
    with open(temp_file_path, "w", encoding="utf-8") as f:
        f.write(extracted_text)

    doc.file_path = temp_file_path
    db.add(doc)
    await db.flush()

    tags: List[str] = []
    try:
        llm = LLMService()
        tags = await llm.generate_tags(filename, extracted_text)
    except Exception as e:
        logger.warning(f"Auto-tag generation failed: {e}. Using fallback tags.")
        tags = ["General"]

    doc.tags = tags
    db.add(doc)
    await db.commit()
    await db.refresh(doc)

    chunks = doc_service.split_text(extracted_text)
    try:
        vector_service = VectorService()
        await vector_service.index_chunks(
            document_id=doc.id,
            title=filename,
            scope=scope,
            owner_id=resolved_owner,
            team_id=resolved_team,
            tags=tags,
            chunks=chunks,
        )
    except Exception as e:
        logger.error(f"Qdrant indexing failed for {filename}: {e}")
        raise HTTPException(status_code=500, detail=f"Document saved but vector indexing failed: {str(e)}")

    logger.info(f"Uploaded '{filename}' → owner={resolved_owner} team={resolved_team} scope={scope} chunks={len(chunks)} tags={tags}")
    return doc


# ===========================================================
# INGEST URL
# ===========================================================

@router.post("/documents/ingest-url", response_model=DocumentResponse, summary="Scrape & Index a URL")
async def ingest_url(
    url: str = Form(..., description="Full URL to scrape (e.g. https://example.com/page)"),
    owner_id: Optional[str] = Form(None, description="Slack User ID. Leave blank to auto-detect."),
    team_id: Optional[str] = Form(None, description="Slack Team ID. Leave blank to auto-detect."),
    scope: str = Form("personal", description="Visibility scope: personal | team | org"),
    db: AsyncSession = Depends(get_db)
):
    """Scrape a public URL, extract readable text and index it into the knowledge base."""
    if scope not in ("personal", "team", "org"):
        raise HTTPException(status_code=400, detail="scope must be one of: personal, team, org")

    resolved_owner = resolve_owner_id(owner_id)
    resolved_team  = resolve_team_id(team_id)

    doc_service = DocumentService()
    try:
        title, extracted_text = await doc_service.extract_text_from_url(url)
    except Exception as e:
        raise HTTPException(status_code=422, detail=f"Failed to scrape URL: {str(e)}")

    user_repo = UserRepository(db)
    await user_repo.get_or_create(slack_user_id=resolved_owner, slack_team_id=resolved_team)

    doc_repo = DocumentRepository(db)
    doc = await doc_repo.create(
        title=title,
        content_type="url",
        owner_id=resolved_owner,
        team_id=resolved_team,
        source_url=url,
        scope=scope,
    )

    tags: List[str] = []
    try:
        llm = LLMService()
        tags = await llm.generate_tags(title, extracted_text)
    except Exception:
        tags = ["Web", "Article"]

    doc.tags = tags
    db.add(doc)
    await db.commit()
    await db.refresh(doc)

    chunks = doc_service.split_text(extracted_text)
    try:
        vector_service = VectorService()
        await vector_service.index_chunks(
            document_id=doc.id,
            title=title,
            scope=scope,
            owner_id=resolved_owner,
            team_id=resolved_team,
            tags=tags,
            chunks=chunks,
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"URL scraped but vector indexing failed: {str(e)}")

    return doc


# ===========================================================
# SEARCH
# ===========================================================

@router.get("/search", summary="Semantic Search (Vector Only)")
async def search_documents(
    query: str = Query(..., description="Natural language query or keyword"),
    owner_id: Optional[str] = Query(None, description="Slack User ID for scope filtering. Leave blank to auto-detect."),
    team_id: Optional[str] = Query(None, description="Slack Team ID for scope filtering. Leave blank to auto-detect."),
    limit: int = Query(5, ge=1, le=20, description="Max results to return"),
):
    """
    Semantic vector search with scope-based privacy filtering.
    Returns raw matching chunks with relevance scores.
    """
    resolved_owner = resolve_owner_id(owner_id)
    resolved_team  = resolve_team_id(team_id)

    vector_service = VectorService()
    try:
        results = await vector_service.search_relevant_chunks(
            query=query,
            owner_id=resolved_owner,
            team_id=resolved_team,
            limit=limit,
        )
        return {
            "query": query,
            "resolved_owner_id": resolved_owner,
            "resolved_team_id": resolved_team,
            "result_count": len(results),
            "results": results,
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Search failed: {str(e)}")


# ===========================================================
# ASK (Full RAG Pipeline)
# ===========================================================

@router.get("/ask", summary="Ask the AI (Full RAG Pipeline)")
async def ask_question(
    question: str = Query(..., description="Your natural language question"),
    owner_id: Optional[str] = Query(None, description="Slack User ID for scope filtering. Leave blank to auto-detect."),
    team_id: Optional[str] = Query(None, description="Slack Team ID for scope filtering. Leave blank to auto-detect."),
    limit: int = Query(4, ge=1, le=10, description="Number of context chunks to retrieve from Qdrant"),
):
    """
    Full RAG pipeline: retrieves relevant chunks from Qdrant (scoped to the user),
    then sends the grounded context to OpenRouter LLM to generate an answer with citations.

    This is exactly what the Slack bot does when you message it a question.
    """
    resolved_owner = resolve_owner_id(owner_id)
    resolved_team  = resolve_team_id(team_id)

    vector_service = VectorService()
    llm_service = LLMService()

    try:
        results = await vector_service.search_relevant_chunks(
            query=question,
            owner_id=resolved_owner,
            team_id=resolved_team,
            limit=limit,
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Vector search failed: {str(e)}")

    context_parts = [
        f"Document: {r['title']}\nTags: {', '.join(r['tags'] or [])}\nContent: {r['text']}"
        for r in results if r["score"] >= 0.35
    ]
    context_str = "\n\n".join(context_parts) if context_parts else "NO CONTEXT DOCUMENTS AVAILABLE."

    try:
        answer = await llm_service.get_grounded_answer(
            question=question,
            context=context_str,
            history=[],
        )
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"LLM call failed: {str(e)}")

    return {
        "question": question,
        "resolved_owner_id": resolved_owner,
        "resolved_team_id": resolved_team,
        "answer": answer,
        "sources_used": [
            {"title": r["title"], "scope": r["scope"], "score": round(r["score"], 4)}
            for r in results
        ],
    }


# ===========================================================
# UPDATE SCOPE
# ===========================================================

@router.patch("/documents/{document_id}/scope", summary="Update Document Visibility Scope")
async def update_scope(
    document_id: uuid.UUID,
    scope: str = Query(..., description="New scope: personal | team | org"),
    db: AsyncSession = Depends(get_db)
):
    """Change the visibility scope of a document in both PostgreSQL and Qdrant vector payloads."""
    if scope not in ("personal", "team", "org"):
        raise HTTPException(status_code=400, detail="scope must be one of: personal, team, org")

    doc_repo = DocumentRepository(db)
    doc = await doc_repo.get_by_id(document_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")

    await doc_repo.update_scope(document_id, scope)

    try:
        vector_service = VectorService()
        await vector_service.update_vectors_scope(document_id, scope)
    except Exception as e:
        logger.warning(f"Qdrant scope update failed for {document_id}: {e}")

    return {
        "message": f"Scope updated to '{scope}'",
        "document_id": str(document_id),
        "title": doc.title,
    }


# ===========================================================
# LIST DOCUMENTS
# ===========================================================

@router.get("/documents", response_model=List[DocumentResponse], summary="List All Documents")
async def list_documents(
    owner_id: Optional[str] = Query(None, description="Filter by Slack User ID"),
    team_id: Optional[str] = Query(None, description="Filter by Slack Team ID"),
    db: AsyncSession = Depends(get_db)
):
    """List all indexed documents, optionally filtered by owner or team."""
    stmt = select(Document)
    if owner_id:
        stmt = stmt.where(Document.owner_id == owner_id)
    if team_id:
        stmt = stmt.where(Document.team_id == team_id)
    stmt = stmt.order_by(Document.created_at.desc())
    result = await db.execute(stmt)
    return list(result.scalars().all())


# ===========================================================
# DELETE DOCUMENT
# ===========================================================

@router.delete("/documents/{document_id}", summary="Delete a Document")
async def delete_document(
    document_id: uuid.UUID,
    db: AsyncSession = Depends(get_db)
):
    """Delete a document from PostgreSQL and purge all its indexed vector chunks from Qdrant."""
    doc_repo = DocumentRepository(db)
    doc = await doc_repo.get_by_id(document_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")

    try:
        vector_service = VectorService()
        await vector_service.delete_document_vectors(document_id)
    except Exception as e:
        logger.warning(f"Qdrant deletion failed for {document_id}: {e}")

    success = await doc_repo.delete(document_id)
    if not success:
        raise HTTPException(status_code=500, detail="Failed to delete document from database")

    if doc.file_path and os.path.exists(doc.file_path):
        try:
            os.remove(doc.file_path)
        except Exception:
            pass

    return {"message": f"Document '{doc.title}' deleted successfully", "document_id": str(document_id)}
