# Intelligent Slack Knowledge Base

An AI-powered, conversational intelligence layer directly inside Slack. This system allows employees to upload documents, ask questions, request summaries, and retrieve information in natural language, all while strictly enforcing personal, team, and organization-wide privacy scopes.

---

## Tech Stack
- **Python**: 3.12+
- **FastAPI**: Production-grade async HTTP web framework
- **PostgreSQL**: Metadata storage & conversation history
- **Qdrant**: High-performance vector database for RAG chunk search
- **FastEmbed**: Local high-performance text embedding generation (`BAAI/bge-small-en-v1.5` model)
- **OpenRouter API**: Accessing LLM models (e.g. Gemini 2.5 Flash, Llama 3) for grounding QA and summarization

---

## Directory Structure
```
├── alembic.ini                  # Alembic migration configuration
├── docker-compose.yml           # Runs local Postgres and Qdrant databases
├── requirements.txt             # Python dependencies
├── .env.example                 # Environment variable configurations template
├── README.md                    # Setup and run guide
│
├── migrations/                  # Alembic database migrations
│   ├── env.py
│   └── script.py.mako
│
└── app/
    ├── main.py                  # Application entry point
    │
    ├── core/                    # System configs, DB session, exception routing
    │   ├── config.py
    │   ├── database.py
    │   ├── logging.py
    │   └── exceptions.py
    │
    ├── models/                  # SQLAlchemy ORM models
    │   ├── user.py
    │   ├── document.py
    │   └── conversation.py
    │
    ├── schemas/                 # Pydantic validation schemas
    │   ├── document.py
    │   └── conversation.py
    │
    ├── repositories/            # Database CRUD access layer
    │   ├── user_repo.py
    │   ├── document_repo.py
    │   └── conversation_repo.py
    │
    ├── services/                # Core business logic services
    │   ├── slack_service.py     # Slack SDK wrapper and UI components
    │   ├── document_service.py  # PDF/DOCX/URL parsing and text splitting
    │   ├── vector_service.py    # Qdrant search and scope filtering
    │   └── llm_service.py       # OpenRouter interface for grounding QA & summary
    │
    └── api/                     # API routers
        ├── router.py            # Combined API router
        ├── slack_router.py      # Slack webhook event & action handlers
        └── admin_router.py      # Basic admin APIs for document management
```

---

## Getting Started

### 1. Clone & Install Dependencies
Ensure you have Python 3.12+ installed.
```bash
# Install packages
pip install -r requirements.txt
```

### 2. Configure Environment Variables
Copy `.env.example` to `.env` and fill in your secrets:
```bash
cp .env.example .env
```
Key configuration settings:
- `SLACK_BOT_TOKEN`: Your Slack Bot User OAuth Token (`xoxb-...`).
- `SLACK_SIGNING_SECRET`: Your Slack App Signing Secret.
- `OPENROUTER_API_KEY`: Your OpenRouter API Key.
- `DATABASE_URL`: Connection string to PostgreSQL. (If left empty, defaults to local SQLite `sqlite+aiosqlite:///./slack_knowledge_base.db`).
- `QDRANT_URL`: Connection string to Qdrant. (If left empty, defaults to local persistent storage under `./qdrant_data`).

### 3. Start Database & Qdrant Services
If you have Docker installed, you can spin up PostgreSQL and Qdrant locally:
```bash
docker-compose up -d
```
*(If Docker is not running, the application will fallback to SQLite and local disk-based Qdrant client storage, making it instantly runnable for testing).*

### 4. Run Database Migrations
Run Alembic migrations to construct database tables:
```bash
alembic revision --autogenerate -m "Initial schema"
alembic upgrade head
```

### 5. Start the FastAPI Server
Launch the development server:
```bash
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```
API Documentation will be available at: [http://localhost:8000/docs](http://localhost:8000/docs)

---

## Slack App Setup

To connect this backend to Slack:

1. **Create Slack App**: Go to [Slack API Console](https://api.slack.com/apps) and create a new App from scratch.
2. **Expose Local Server**: Use Ngrok to tunnel your local FastAPI server:
   ```bash
   ngrok http 8000
   ```
   Copy the `https` forwarding URL (e.g., `https://abc-123.ngrok-free.app`).
3. **Configure Event Subscriptions**:
   - Enable Events.
   - Set **Request URL** to: `https://<your-ngrok-url>/api/v1/slack/events`.
   - Subscribe to the following Bot User Events:
     - `app_mention` (Mentions inside public/private channels)
     - `message.im` (Direct messages with the bot)
     - `message.channels` (File uploads in public channels)
     - `message.groups` (File uploads in private channels)
4. **Configure Interactivity & Shortcuts**:
   - Enable Interactivity.
   - Set **Request URL** to: `https://<your-ngrok-url>/api/v1/slack/actions`.
5. **Scopes & Permissions**:
   Under **OAuth & Permissions**, assign the following scopes to your Bot Token:
   - `chat:write` (Allows bot to send messages)
   - `files:read` (Allows bot to download uploaded documents)
   - `channels:history` / `groups:history` / `im:history` (Allows reading thread history)
   - `users:read` (Allows fetching user profiles)
6. **Install App to Workspace**:
   Install the app to your workspace and copy the generated **Bot User OAuth Token** (`xoxb-...`) and **Signing Secret** into your `.env` file.

---

## Bot Interaction Guide

### 1. Document Upload & Ingestion
Upload a **PDF**, **DOCX**, or **TXT** file directly to the bot via DM or mention the bot in a channel with the file attached.
1. The bot will automatically download and parse the text content.
2. The bot will post an interactive Block Kit message with three buttons: `🔒 Personal`, `👥 Team`, `🏢 Org`.
3. Select your visibility scope.
4. The bot will automatically generate 3-5 tags, index the document chunks in Qdrant, and update the status to confirmed.

### 2. Natural Language Q&A
Ask the bot questions in a DM or by mentioning it in a channel (e.g. `@Bot Name What is our hybrid work policy?`).
- The bot retrieves relevant document chunks from Qdrant.
- **Privacy Filtering** is strictly enforced: Alice will never retrieve bob's `personal` scope documents, and Team B members cannot retrieve Team A `team` scope documents.
- The response is formulated by the LLM, strictly grounded in the context, and cites source documents.

### 3. Thread & URL Summaries
- **Webpage summary**: Send `@Bot Name summarize <webpage-url>` (e.g. `summarize https://example.com/api`).
- **Thread summary**: Reply with `summarize thread` within any Slack thread discussion. The bot will fetch all messages in that thread and generate a concise summary.
- **Thread Ingestion**: Reply with `ingest thread` inside a thread. The bot will capture the conversation history, ask you to select a visibility scope, and index the entire thread as a searchable document in your knowledge base!
