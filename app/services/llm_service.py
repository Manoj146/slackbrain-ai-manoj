import httpx
import json
from typing import List, Dict, Any, Optional
from app.core.config import settings
from app.core.logging import logger
from app.core.exceptions import LLMServiceError

class LLMService:
    def __init__(self):
        self.api_key = settings.OPENROUTER_API_KEY
        self.model = settings.OPENROUTER_MODEL
        self.base_url = "https://openrouter.ai/api/v1/chat/completions"

    async def _call_openrouter(self, messages: List[Dict[str, str]], temperature: float = 0.3, response_format: Optional[Dict[str, str]] = None, max_tokens: Optional[int] = 2000) -> str:
        """Helper to invoke OpenRouter Chat Completions endpoint."""
        if not self.api_key or self.api_key == "your-openrouter-api-key":
            logger.warning("OpenRouter API key is missing or set to placeholder. Returning mock response.")
            return "Note: OpenRouter API key not configured. This is a mock response from the system."

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "https://github.com/Manoj146/slackbrain-ai-manoj",
            "X-Title": "Intelligent Slack Knowledge Base"
        }

        payload: Dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature
        }
        
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens
            
        if response_format:
            payload["response_format"] = response_format

        async with httpx.AsyncClient(timeout=45.0) as client:
            try:
                response = await client.post(self.base_url, headers=headers, json=payload)
                if response.status_code != 200:
                    logger.error(f"OpenRouter API error: {response.status_code} - {response.text}")
                    raise LLMServiceError(f"OpenRouter returned status {response.status_code}: {response.text}")
                
                data = response.json()
                choices = data.get("choices", [])
                if not choices:
                    raise LLMServiceError("OpenRouter response did not contain choice choices.")
                
                return choices[0].get("message", {}).get("content", "").strip()
            except httpx.RequestError as e:
                logger.exception("HTTP Request error connecting to OpenRouter:")
                raise LLMServiceError(f"Network error connecting to OpenRouter: {str(e)}")

    async def get_grounded_answer(self, question: str, context: str, history: List[Dict[str, str]]) -> str:
        """
        Generate an answer grounded strictly in the provided context documents.
        Citations must be referenced in the response.
        """
        system_prompt = (
            "You are the Intelligent Slack Knowledge Base Bot. Your task is to answer user questions using ONLY "
            "the provided context documents. Follow these rules strictly:\n"
            "1. Base your answer ONLY on the provided context. Do NOT use outside knowledge.\n"
            "2. If the context does not contain the answer, reply exactly with: "
            "\"I cannot find any information related to your question in the uploaded documents.\"\n"
            "3. Ground all answers. Cite the source document title using the format: [Document Title] or inline references.\n"
            "4. Keep your answer clear, concise, and formatted nicely with markdown for Slack reading."
        )

        formatted_context = f"Context Documents:\n---\n{context}\n---"

        # Construct final message payload
        messages = [{"role": "system", "content": system_prompt}]
        
        # Add conversation history
        for msg in history:
            messages.append({"role": msg["role"], "content": msg["content"]})
            
        # Add current context and question
        messages.append({
            "role": "user",
            "content": f"{formatted_context}\n\nQuestion: {question}"
        })

        return await self._call_openrouter(messages, temperature=0.2)

    async def generate_tags(self, title: str, text_snippet: str) -> List[str]:
        """Generate 3 to 5 tags for the document content."""
        system_prompt = (
            "You are a text categorization assistant. Analyze the document title and text snippet. "
            "Return 3 to 5 relevant tags or categories (e.g. 'HR', 'Engineering', 'Finance', 'Onboarding', 'Guide', 'Meeting Notes') "
            "that represent the document.\n"
            "You MUST return the tags strictly as a JSON array of strings: [\"tag1\", \"tag2\", ...]."
        )
        
        user_content = f"Title: {title}\nSnippet: {text_snippet[:1500]}"
        
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content}
        ]

        try:
            content = await self._call_openrouter(
                messages, 
                temperature=0.1, 
                response_format={"type": "json_object"}
            )
            tags_list = json.loads(content)
            if isinstance(tags_list, dict) and "tags" in tags_list:
                tags_list = tags_list["tags"]
            if isinstance(tags_list, list):
                return [str(t).strip() for t in tags_list[:5]]
        except Exception as e:
            logger.warning(f"Failed to parse auto-tags JSON from LLM: {str(e)}. Defaulting to generic tags.")
            
        # Fallback tagging parsing (in case model output was text and not JSON)
        return ["General", "Ingested"]

    async def generate_summary(self, title: str, content: str) -> str:
        """Provide a concise summary of the document, thread, or URL."""
        system_prompt = (
            "You are a professional summarizer. Provide a concise, bulleted summary of the following document. "
            "Highlight the key takeaways, decisions, and action items. Keep the summary under 200 words, "
            "well-formatted with markdown for easy reading in Slack."
        )

        user_content = f"Title: {title}\nContent:\n{content[:8000]}"
        
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content}
        ]

        return await self._call_openrouter(messages, temperature=0.3)
