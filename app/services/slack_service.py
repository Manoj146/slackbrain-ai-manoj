import httpx
from typing import List, Dict, Any, Optional
from slack_sdk import WebClient
from slack_sdk.errors import SlackApiError
from app.core.config import settings
from app.core.logging import logger

class SlackService:
    def __init__(self):
        self.client = WebClient(token=settings.SLACK_BOT_TOKEN)

    async def post_message(
        self,
        channel: str,
        text: str,
        thread_ts: Optional[str] = None,
        blocks: Optional[List[Dict[str, Any]]] = None
    ) -> Optional[str]:
        """Post a message to a Slack channel or DM thread."""
        try:
            # Run in thread pool since slack_sdk is synchronous
            response = self.client.chat_postMessage(
                channel=channel,
                text=text,
                thread_ts=thread_ts,
                blocks=blocks
            )
            return response.get("ts")
        except SlackApiError as e:
            logger.error(f"Slack post_message API error: {e.response['error']}")
            return None

    async def post_ephemeral(
        self,
        channel: str,
        user: str,
        text: str,
        thread_ts: Optional[str] = None,
        blocks: Optional[List[Dict[str, Any]]] = None
    ) -> None:
        """Post an ephemeral message visible only to the specified user."""
        try:
            self.client.chat_postEphemeral(
                channel=channel,
                user=user,
                text=text,
                thread_ts=thread_ts,
                blocks=blocks
            )
        except SlackApiError as e:
            logger.error(f"Slack post_ephemeral API error: {e.response['error']}")

    async def update_message(
        self,
        channel: str,
        ts: str,
        text: str,
        blocks: Optional[List[Dict[str, Any]]] = None
    ) -> None:
        """Update an existing message posted by the bot."""
        try:
            self.client.chat_update(
                channel=channel,
                ts=ts,
                text=text,
                blocks=blocks
            )
        except SlackApiError as e:
            logger.error(f"Slack update_message API error: {e.response['error']}")

    async def download_file(self, url_private_download: str) -> bytes:
        """Download a private file from Slack using Bot Auth token."""
        headers = {"Authorization": f"Bearer {settings.SLACK_BOT_TOKEN}"}
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.get(url_private_download, headers=headers)
            if response.status_code != 200:
                logger.error(f"Failed to download Slack file. Status: {response.status_code}")
                raise Exception(f"Failed to download file from Slack. Status: {response.status_code}")
            return response.content

    async def get_thread_replies(self, channel: str, thread_ts: str) -> List[Dict[str, Any]]:
        """Fetch all messages from a Slack thread."""
        try:
            response = self.client.conversations_replies(
                channel=channel,
                ts=thread_ts
            )
            return response.get("messages", [])
        except SlackApiError as e:
            logger.error(f"Slack conversations_replies API error: {e.response['error']}")
            return []

    async def get_user_info(self, user_id: str) -> Optional[Dict[str, Any]]:
        """Retrieve user info (like real name) from Slack."""
        try:
            response = self.client.users_info(user=user_id)
            return response.get("user")
        except SlackApiError as e:
            logger.error(f"Slack users_info API error: {e.response['error']}")
            return None

    async def send_scope_selection_blocks(
        self,
        channel: str,
        filename: str,
        document_id: str,
        user_id: str,
        thread_ts: Optional[str] = None
    ) -> None:
        """
        Sends an interactive message with Block Kit buttons allowing the uploader 
        to choose a visibility scope for their uploaded document.
        """
        blocks = [
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": f"📥 *Document Uploaded:* `{filename}`\n"
                            f"I've extracted the text. Please select the visibility scope to finalize indexing in the knowledge base:"
                }
            },
            {
                "type": "actions",
                "block_id": f"scope_selection_{document_id}",
                "elements": [
                    {
                        "type": "button",
                        "text": {
                            "type": "plain_text",
                            "text": "🔒 Personal (Only Me)",
                            "emoji": True
                        },
                        "style": "danger",
                        "value": str(document_id),
                        "action_id": "set_scope_personal"
                    },
                    {
                        "type": "button",
                        "text": {
                            "type": "plain_text",
                            "text": "👥 Team (This Workspace)",
                            "emoji": True
                        },
                        "style": "primary",
                        "value": str(document_id),
                        "action_id": "set_scope_team"
                    },
                    {
                        "type": "button",
                        "text": {
                            "type": "plain_text",
                            "text": "🏢 Org (All Users)",
                            "emoji": True
                        },
                        "value": str(document_id),
                        "action_id": "set_scope_org"
                    }
                ]
            }
        ]

        # Post this as an ephemeral message in the channel/thread so only the uploader sees it
        await self.post_message(
            channel=channel,
            text=f"Select access scope for {filename}",
            thread_ts=thread_ts,
            blocks=blocks
        )
