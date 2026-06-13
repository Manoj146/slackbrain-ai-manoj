import json
import os
import re
import uuid
from typing import Dict, Any, List
from fastapi import APIRouter, Request, BackgroundTasks, Form, Depends
from sqlalchemy.ext.asyncio import AsyncSession
from slack_sdk.signature import SignatureVerifier

from app.core.config import settings
from app.core.logging import logger
from app.core.database import AsyncSessionLocal
from app.core.exceptions import SlackVerificationError

from app.repositories.user_repo import UserRepository
from app.repositories.document_repo import DocumentRepository
from app.repositories.conversation_repo import ConversationRepository

from app.services.slack_service import SlackService
from app.services.document_service import DocumentService
from app.services.vector_service import VectorService
from app.services.llm_service import LLMService

router = APIRouter()
signature_verifier = SignatureVerifier(signing_secret=settings.SLACK_SIGNING_SECRET)

# Create a temporary directory for document text cache if it doesn't exist
TEMP_DIR = "./temp_uploads"
os.makedirs(TEMP_DIR, exist_ok=True)

async def verify_signature(request: Request):
    """Dependency to verify incoming requests originate from Slack."""
    # Read raw body
    body = await request.body()
    
    # Slack OAuth testing bypass if signing secret is placeholder
    if settings.SLACK_SIGNING_SECRET == "your-signing-secret":
        logger.warning("Bypassing Slack signature verification because SLACK_SIGNING_SECRET is set to placeholder.")
        return
        
    timestamp = request.headers.get("X-Slack-Request-Timestamp")
    signature = request.headers.get("X-Slack-Signature")
    
    # Log incoming headers for debugging
    logger.info(f"Incoming request headers: {list(request.headers.keys())}")

    if not timestamp or not signature:
        logger.error("Missing Slack signature or timestamp header.")
        raise SlackVerificationError("Missing Slack signature headers.")

    body_str = body.decode("utf-8")
    if not signature_verifier.is_valid(body_str, timestamp, signature):
        logger.error("Slack signature verification failed.")
        raise SlackVerificationError("Invalid Slack signature.")


@router.post("/events")
async def slack_events(
    request: Request,
    background_tasks: BackgroundTasks,
    _ = Depends(verify_signature)
):
    """
    Main Slack Events API Webhook.
    Handles URL verification challenges and offloads event processing to background tasks.
    """
    body_bytes = await request.body()
    payload = json.loads(body_bytes.decode("utf-8"))
    
    # 1. URL Verification Challenge
    if payload.get("type") == "url_verification":
        logger.info("Handling Slack URL verification challenge.")
        return {"challenge": payload.get("challenge")}
        
    # 2. Asynchronous Event Processing
    event = payload.get("event", {})
    event_id = payload.get("event_id")
    
    # Skip processing if the message is from a bot
    if event.get("bot_id") or event.get("subtype") == "bot_message":
        return {"status": "ok", "detail": "ignored_bot_event"}

    # Queue execution to return HTTP 200 OK within 3 seconds
    logger.info(f"Received Slack event {event.get('type')}. Queuing for background processing.")
    background_tasks.add_task(process_slack_event, payload)
    
    return {"status": "ok", "event_id": event_id}


@router.post("/actions")
async def slack_actions(
    request: Request,
    background_tasks: BackgroundTasks,
    payload: str = Form(...),
    _ = Depends(verify_signature)
):
    """
    Slack Interactive Actions Webhook.
    Processes button clicks from Block Kit and updates document scopes.
    """
    action_payload = json.loads(payload)
    logger.info("Received Slack Interactive Action payload. Queuing for background processing.")
    
    background_tasks.add_task(process_slack_action, action_payload)
    return {"status": "ok"}


# ==========================================
# Background Processing Logics
# ==========================================

async def process_slack_event(payload: Dict[str, Any]):
    """Background handler for Slack Events."""
    async with AsyncSessionLocal() as db:
        # Initialize repositories and services
        user_repo = UserRepository(db)
        doc_repo = DocumentRepository(db)
        conv_repo = ConversationRepository(db)
        
        slack_service = SlackService()
        doc_service = DocumentService()
        vector_service = VectorService()
        llm_service = LLMService()
        
        event = payload.get("event", {})
        event_type = event.get("type")
        channel = event.get("channel")
        user_slack_id = event.get("user")
        text = event.get("text", "")
        thread_ts = event.get("thread_ts")  # Present if replying in a thread
        message_ts = event.get("ts")        # The message ID itself
        
        if event_type not in ("message", "app_mention"):
            logger.info(f"Ignoring unsupported event type: {event_type}")
            return
            
        # Ignore message subtypes (like channel_join, message_changed, message_deleted, etc.)
        if event_type == "message" and event.get("subtype"):
            logger.info(f"Ignoring message subtype: {event.get('subtype')}")
            return

        if not user_slack_id or not channel:
            return

        # Fetch user info and sync with DB
        user_info = await slack_service.get_user_info(user_slack_id)
        user_name = user_info.get("real_name") if user_info else "Slack User"
        user = await user_repo.get_or_create(
            slack_user_id=user_slack_id,
            slack_team_id=payload.get("team_id") or "T000000",
            name=user_name
        )

        # ----------------------------------------------------
        # 1. FILE UPLOAD EVENT
        # ----------------------------------------------------
        files = event.get("files")
        if files:
            for file_info in files:
                file_id = file_info.get("id")
                filename = file_info.get("name", "document")
                url_private = file_info.get("url_private_download")
                mimetype = file_info.get("mimetype", "")
                
                if not url_private:
                    continue
                
                # Notify user ingestion has started
                await slack_service.post_message(
                    channel=channel,
                    text=f"Parsing `{filename}`. Please wait...",
                    thread_ts=message_ts # Start a thread on the file upload message
                )
                
                try:
                    # Download file
                    file_bytes = await slack_service.download_file(url_private)
                    
                    # Extract text content
                    extracted_text = ""
                    content_type = ""
                    if mimetype == "application/pdf" or filename.lower().endswith(".pdf"):
                        extracted_text = doc_service.extract_text_from_pdf(file_bytes)
                        content_type = "pdf"
                    elif filename.lower().endswith(".docx"):
                        extracted_text = doc_service.extract_text_from_docx(file_bytes)
                        content_type = "docx"
                    elif "text/plain" in mimetype or filename.lower().endswith(".txt"):
                        extracted_text = file_bytes.decode("utf-8", errors="ignore")
                        content_type = "text"
                    else:
                        await slack_service.post_message(
                            channel=channel,
                            text=f"❌ Unsupported file type `{mimetype}` for `{filename}`. I support PDF, DOCX, and Plain Text.",
                            thread_ts=message_ts
                        )
                        continue

                    # Create document in DB (pending scope selection)
                    doc = await doc_repo.create(
                        title=filename,
                        content_type=content_type,
                        owner_id=user.slack_user_id,
                        team_id=user.slack_team_id,
                        scope="personal"  # Temp scope
                    )
                    
                    # Save extracted text to a temp file in workspace
                    temp_file_path = os.path.join(TEMP_DIR, f"{doc.id}.txt")
                    with open(temp_file_path, "w", encoding="utf-8") as f:
                        f.write(extracted_text)
                    
                    doc.file_path = temp_file_path
                    db.add(doc)
                    await db.commit()

                    # Ask for scope selection via Interactive Buttons
                    await slack_service.send_scope_selection_blocks(
                        channel=channel,
                        filename=filename,
                        document_id=str(doc.id),
                        user_id=user.slack_user_id,
                        thread_ts=message_ts
                    )
                except Exception as e:
                    logger.exception(f"Ingestion failed for file {filename}:")
                    await slack_service.post_message(
                        channel=channel,
                        text=f"❌ Failed to process `{filename}`: {str(e)}",
                        thread_ts=message_ts
                    )
            return

        # ----------------------------------------------------
        # 2. MESSAGE AND COMMAND EVENT
        # ----------------------------------------------------
        # Clean bot mentions (e.g. <@U123456> hello -> hello)
        clean_text = re.sub(r"<@U[A-Z0-9]+>", "", text).strip()
        
        # Avoid replying if the message is empty after cleaning
        if not clean_text:
            return

        # COMMAND: help
        if clean_text.lower() == "help":
            help_message = (
                "👋 *Welcome to the Intelligent Slack Knowledge Base!* Here is how you can interact with me:\n\n"
                "📁 *Document Ingestion*:\n"
                "• Upload a *PDF*, *DOCX*, or *TXT* file. I will parse it and ask you to select a visibility scope.\n"
                "• Type `ingest thread` within a thread to save the entire thread discussion as a document.\n\n"
                "🔍 *Natural Language Q&A*:\n"
                "• Ask me any question (e.g. `What is our hybrid work policy?`). I will search my database, "
                "respect your access controls, and give a grounded response with citations.\n\n"
                "📝 *Summarisation*:\n"
                "• Type `summarize <url>` to scrape and summarize a webpage.\n"
                "• Type `summarize thread` within a thread to summarize the discussion."
            )
            await slack_service.post_message(channel=channel, text=help_message, thread_ts=thread_ts)
            return

        # COMMAND: summarize <url>
        if clean_text.lower().startswith("summarize http"):
            url_match = re.search(r"https?://[^\s>]+", clean_text)
            if url_match:
                url = url_match.group(0)
                await slack_service.post_message(channel=channel, text=f"Scraping and summarizing URL: {url}...", thread_ts=thread_ts or message_ts)
                try:
                    title, web_text = await doc_service.extract_text_from_url(url)
                    summary = await llm_service.generate_summary(title, web_text)
                    
                    # Create document entry for summary cache
                    doc = await doc_repo.create(
                        title=title,
                        content_type="url",
                        owner_id=user.slack_user_id,
                        team_id=user.slack_team_id,
                        source_url=url,
                        scope="personal",
                        summary=summary
                    )
                    
                    response_text = f"📝 *Summary of* <{url}|{title}>\n\n{summary}"
                    await slack_service.post_message(channel=channel, text=response_text, thread_ts=thread_ts or message_ts)
                except Exception as e:
                    logger.exception(f"Webpage summary failed for {url}:")
                    await slack_service.post_message(channel=channel, text=f"❌ Failed to summarize URL: {str(e)}", thread_ts=thread_ts or message_ts)
            return

        # COMMAND: summarize thread
        if clean_text.lower() == "summarize thread":
            if not thread_ts:
                await slack_service.post_message(channel=channel, text="❌ Please use `summarize thread` *inside* the thread you want summarized.", thread_ts=message_ts)
                return
            
            await slack_service.post_message(channel=channel, text="Summarizing this thread...", thread_ts=thread_ts)
            try:
                messages = await slack_service.get_thread_replies(channel, thread_ts)
                # Format thread
                thread_content = []
                for msg in messages:
                    # Skip the bot's own summary trigger message
                    if msg.get("text") == "Summarizing this thread...":
                        continue
                    m_user = msg.get("user", "Unknown")
                    m_text = msg.get("text", "")
                    thread_content.append(f"User {m_user}: {m_text}")
                
                thread_str = "\n".join(thread_content)
                summary = await llm_service.generate_summary(f"Slack Thread {thread_ts}", thread_str)
                await slack_service.post_message(channel=channel, text=f"📝 *Thread Summary:*\n\n{summary}", thread_ts=thread_ts)
            except Exception as e:
                logger.exception(f"Thread summary failed for {thread_ts}:")
                await slack_service.post_message(channel=channel, text=f"❌ Failed to summarize thread: {str(e)}", thread_ts=thread_ts)
            return

        # COMMAND: ingest thread
        if clean_text.lower() == "ingest thread":
            if not thread_ts:
                await slack_service.post_message(channel=channel, text="❌ Please use `ingest thread` *inside* the thread you want to save.", thread_ts=message_ts)
                return
            
            await slack_service.post_message(channel=channel, text="Saving and indexing this thread...", thread_ts=thread_ts)
            try:
                messages = await slack_service.get_thread_replies(channel, thread_ts)
                thread_content = []
                for msg in messages:
                    if "ingest thread" in msg.get("text", "").lower():
                        continue
                    m_user = msg.get("user", "Unknown")
                    m_text = msg.get("text", "")
                    thread_content.append(f"User {m_user}: {m_text}")
                
                thread_str = "\n".join(thread_content)
                title = f"Slack Thread Ingest ({thread_ts})"
                
                # DB creation
                doc = await doc_repo.create(
                    title=title,
                    content_type="slack_thread",
                    owner_id=user.slack_user_id,
                    team_id=user.slack_team_id,
                    source_url=f"https://slack.com/archives/{channel}/p{thread_ts.replace('.', '')}",
                    scope="personal" # Default
                )
                
                # Write to temp file
                temp_file_path = os.path.join(TEMP_DIR, f"{doc.id}.txt")
                with open(temp_file_path, "w", encoding="utf-8") as f:
                    f.write(thread_str)
                    
                doc.file_path = temp_file_path
                db.add(doc)
                await db.commit()
                
                # Ask for scope selection via Interactive Buttons
                await slack_service.send_scope_selection_blocks(
                    channel=channel,
                    filename=title,
                    document_id=str(doc.id),
                    user_id=user.slack_user_id,
                    thread_ts=thread_ts
                )
            except Exception as e:
                logger.exception(f"Thread ingestion failed for {thread_ts}:")
                await slack_service.post_message(channel=channel, text=f"❌ Failed to ingest thread: {str(e)}", thread_ts=thread_ts)
            return

        # ----------------------------------------------------
        # DEFAULT: RAG KNOWLEDGE BASE Q&A
        # ----------------------------------------------------
        # Get target thread session to keep multi-turn context
        session_thread_ts = thread_ts or message_ts
        session = await conv_repo.get_or_create_session(
            channel_id=channel,
            thread_ts=session_thread_ts,
            user_id=user.slack_user_id,
            scope="personal"
        )
        
        # Save user message to DB
        await conv_repo.add_message(session_id=session.id, role="user", content=clean_text)

        # 1. Search in Qdrant (enforcing user scope constraints)
        results = await vector_service.search_relevant_chunks(
            query=clean_text,
            owner_id=user.slack_user_id,
            team_id=user.slack_team_id,
            limit=4
        )
        
        # Format retrieval context
        context_parts = []
        for res in results:
            # Only include chunks with high enough score to avoid noise
            if res["score"] >= 0.35:
                context_parts.append(f"Document: {res['title']}\nTags: {', '.join(res['tags'])}\nContent: {res['text']}")
                
        context_str = "\n\n".join(context_parts)
        
        # 2. Retrieve last 5 messages from thread conversation history for context
        db_messages = await conv_repo.get_session_messages(session_id=session.id, limit=5)
        history = [{"role": msg.role, "content": msg.content} for msg in db_messages[:-1]] # exclude the current user prompt we just saved

        # 3. Call OpenRouter
        try:
            # If context is empty, LLMService.get_grounded_answer will fall back properly
            answer = await llm_service.get_grounded_answer(
                question=clean_text,
                context=context_str if context_parts else "NO CONTEXT DOCUMENTS AVAILABLE.",
                history=history
            )
            
            # Save assistant message to DB
            await conv_repo.add_message(session_id=session.id, role="assistant", content=answer)
            
            # Post the answer to Slack
            # Respond in thread if message was threaded, or start a new thread off the message
            await slack_service.post_message(
                channel=channel,
                text=answer,
                thread_ts=thread_ts or message_ts
            )
        except Exception as e:
            logger.exception("Failed to generate Q&A response via OpenRouter:")
            await slack_service.post_message(
                channel=channel,
                text="⚠️ I encountered an error while formulating your answer. Please try again later.",
                thread_ts=thread_ts or message_ts
            )


async def process_slack_action(payload: Dict[str, Any]):
    """Background handler for Slack Interactive Button clicks."""
    async with AsyncSessionLocal() as db:
        doc_repo = DocumentRepository(db)
        slack_service = SlackService()
        vector_service = VectorService()
        llm_service = LLMService()
        
        actions = payload.get("actions", [])
        if not actions:
            return
            
        action = actions[0]
        action_id = action.get("action_id")
        doc_id_str = action.get("value")
        
        # Check container info so we know what message to update
        container = payload.get("container", {})
        channel_id = container.get("channel_id")
        message_ts = container.get("message_ts")
        
        if not doc_id_str or not channel_id or not message_ts:
            return
            
        try:
            doc_id = uuid.UUID(doc_id_str)
        except ValueError:
            logger.error(f"Invalid document UUID: {doc_id_str}")
            return
            
        doc = await doc_repo.get_by_id(doc_id)
        if not doc:
            logger.error(f"Document {doc_id} not found in database.")
            return

        # Determine target scope based on action
        if action_id == "set_scope_personal":
            scope = "personal"
        elif action_id == "set_scope_team":
            scope = "team"
        elif action_id == "set_scope_org":
            scope = "org"
        else:
            logger.error(f"Unknown Action ID: {action_id}")
            return
            
        # Update database scope
        await doc_repo.update_scope(doc.id, scope)
        
        try:
            # Read extracted text from temp files
            extracted_text = ""
            if doc.file_path and os.path.exists(doc.file_path):
                with open(doc.file_path, "r", encoding="utf-8") as f:
                    extracted_text = f.read()
            
            if not extracted_text:
                raise Exception("Cached document text content is empty or not found.")
                
            # Generate auto-tags using OpenRouter
            tags = await llm_service.generate_tags(doc.title, extracted_text)
            
            # Save tags to DB
            doc.tags = tags
            doc.scope = scope
            db.add(doc)
            await db.commit()
            
            # Chunk and Index in Qdrant
            doc_service = DocumentService()
            chunks = doc_service.split_text(extracted_text)
            
            await vector_service.index_chunks(
                document_id=doc.id,
                title=doc.title,
                scope=scope,
                owner_id=doc.owner_id,
                team_id=doc.team_id,
                tags=tags,
                chunks=chunks
            )
            
            # Format and update Slack message to show indexing success
            tags_str = ", ".join([f"`#{t}`" for t in tags])
            success_blocks = [
                {
                    "type": "section",
                    "text": {
                        "type": "mrkdwn",
                        "text": f"✅ *Document Indexed Successfully!*\n"
                                f"• *Title:* `{doc.title}`\n"
                                f"• *Scope:* `{scope.upper()}`\n"
                                f"• *Tags:* {tags_str}\n\n"
                                f"I split it into {len(chunks)} chunks. You can now ask questions about it!"
                    }
                }
            ]
            
            await slack_service.update_message(
                channel=channel_id,
                ts=message_ts,
                text=f"Document {doc.title} indexed successfully",
                blocks=success_blocks
            )
        except Exception as e:
            logger.exception(f"Final indexing failed for document {doc.title}:")
            error_blocks = [
                {
                    "type": "section",
                    "text": {
                        "type": "mrkdwn",
                        "text": f"❌ *Indexing failed for* `{doc.title}`: {str(e)}"
                    }
                }
            ]
            await slack_service.update_message(
                channel=channel_id,
                ts=message_ts,
                text=f"Indexing failed for {doc.title}",
                blocks=error_blocks
            )
