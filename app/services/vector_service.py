import uuid
from typing import List, Dict, Any, Optional
from qdrant_client import QdrantClient
from qdrant_client.http import models
from qdrant_client.http.models import Distance, VectorParams, Filter, FieldCondition, MatchValue
from fastembed import TextEmbedding
from app.core.config import settings
from app.core.logging import logger
from app.core.exceptions import VectorDBError

COLLECTION_NAME = "slack_knowledge_base"
EMBEDDING_DIMENSION = 384  # Dimension for BAAI/bge-small-en-v1.5 model

class VectorService:
    def __init__(self):
        # Setup Qdrant Client
        if settings.QDRANT_URL:
            logger.info(f"Connecting to Qdrant cluster at {settings.QDRANT_URL}")
            self.client = QdrantClient(
                url=settings.QDRANT_URL,
                api_key=settings.QDRANT_API_KEY
            )
        else:
            # Fallback to local disk-based client
            logger.info("QDRANT_URL not configured. Initializing local disk-based Qdrant client at './qdrant_data'")
            self.client = QdrantClient(path="./qdrant_data")

        # Setup local fastembed TextEmbedding model (BAAI/bge-small-en-v1.5 by default)
        logger.info("Initializing FastEmbed TextEmbedding model...")
        self.encoder = TextEmbedding()
        
        # Ensure collection exists
        self._ensure_collection_exists()

    def _ensure_collection_exists(self):
        """Creates the Qdrant collection if it does not already exist."""
        try:
            collections = self.client.get_collections().collections
            collection_names = [c.name for c in collections]
            
            if COLLECTION_NAME not in collection_names:
                logger.info(f"Creating collection '{COLLECTION_NAME}' with {EMBEDDING_DIMENSION} dimensions (Cosine distance)")
                self.client.create_collection(
                    collection_name=COLLECTION_NAME,
                    vectors_config=VectorParams(
                        size=EMBEDDING_DIMENSION,
                        distance=Distance.COSINE
                    )
                )
        except Exception as e:
            logger.error(f"Failed to verify or create Qdrant collection: {str(e)}")
            # Do not crash app initiation, let it fail on actual vector ops
            pass

    async def index_chunks(
        self,
        document_id: uuid.UUID,
        title: str,
        scope: str,
        owner_id: str,
        team_id: str,
        tags: List[str],
        chunks: List[str]
    ) -> None:
        """
        Embed and index text chunks for a document in Qdrant with metadata filters.
        """
        if not chunks:
            return

        try:
            # Generate embeddings for all chunks in a batch
            # fastembed's embed() returns a generator of embeddings
            embeddings = list(self.encoder.embed(chunks))
            
            points = []
            for i, (chunk, embedding) in enumerate(zip(chunks, embeddings)):
                point_id = str(uuid.uuid5(document_id, f"chunk_{i}"))
                points.append(
                    models.PointStruct(
                        id=point_id,
                        vector=embedding.tolist(),
                        payload={
                            "document_id": str(document_id),
                            "title": title,
                            "scope": scope,
                            "owner_id": owner_id,
                            "team_id": team_id,
                            "tags": tags,
                            "text": chunk
                        }
                    )
                )
                
            # Upsert into Qdrant
            self.client.upsert(
                collection_name=COLLECTION_NAME,
                points=points
            )
            logger.info(f"Successfully indexed {len(chunks)} chunks for document '{title}' (ID: {document_id}) in Qdrant.")
        except Exception as e:
            logger.exception("Failed to index chunks in Qdrant:")
            raise VectorDBError(f"Qdrant index operation failed: {str(e)}")

    async def search_relevant_chunks(
        self,
        query: str,
        owner_id: str,
        team_id: str,
        limit: int = 5
    ) -> List[Dict[str, Any]]:
        """
        Retrieve chunks matching query. Enforces privacy filters based on Scoped Knowledge Layers.
        """
        try:
            # Generate query embedding
            query_vector = list(self.encoder.embed([query]))[0].tolist()
            
            # Scoped Knowledge Layers Security Filter:
            # - Document scope == 'org'
            # - OR (Document scope == 'team' AND team_id == user's team_id)
            # - OR (Document scope == 'personal' AND owner_id == user's slack_id)
            security_filter = Filter(
                should=[
                    FieldCondition(key="scope", match=MatchValue(value="org")),
                    Filter(
                        must=[
                            FieldCondition(key="scope", match=MatchValue(value="team")),
                            FieldCondition(key="team_id", match=MatchValue(value=team_id))
                        ]
                    ),
                    Filter(
                        must=[
                            FieldCondition(key="scope", match=MatchValue(value="personal")),
                            FieldCondition(key="owner_id", match=MatchValue(value=owner_id))
                        ]
                    )
                ]
            )

            # Search in Qdrant using the new unified Query API
            response = self.client.query_points(
                collection_name=COLLECTION_NAME,
                query=query_vector,
                query_filter=security_filter,
                limit=limit
            )
            
            hits = []
            for hit in response.points:
                hits.append({
                    "document_id": hit.payload.get("document_id"),
                    "title": hit.payload.get("title"),
                    "text": hit.payload.get("text"),
                    "scope": hit.payload.get("scope"),
                    "tags": hit.payload.get("tags"),
                    "score": hit.score
                })
            return hits
        except Exception as e:
            logger.exception("Failed to search chunks in Qdrant:")
            raise VectorDBError(f"Qdrant search query failed: {str(e)}")

    async def delete_document_vectors(self, document_id: uuid.UUID) -> None:
        """Removes all indexed chunks associated with a document ID."""
        try:
            self.client.delete(
                collection_name=COLLECTION_NAME,
                points_selector=models.FilterSelector(
                    filter=Filter(
                        must=[
                            FieldCondition(key="document_id", match=MatchValue(value=str(document_id)))
                        ]
                    )
                )
            )
            logger.info(f"Deleted all vector points for document ID {document_id}")
        except Exception as e:
            logger.exception(f"Failed to delete vectors for document {document_id}:")
            raise VectorDBError(f"Qdrant delete operation failed: {str(e)}")
            
    async def update_vectors_scope(self, document_id: uuid.UUID, new_scope: str) -> None:
        """Update the scope field in the payload of all vectors matching the document ID."""
        try:
            # Qdrant supports set_payload via a filter
            self.client.set_payload(
                collection_name=COLLECTION_NAME,
                payload={"scope": new_scope},
                points_selector=Filter(
                    must=[
                        FieldCondition(key="document_id", match=MatchValue(value=str(document_id)))
                    ]
                )
            )
            logger.info(f"Updated vector scopes to '{new_scope}' for document ID {document_id}")
        except Exception as e:
            logger.exception(f"Failed to update vector scopes for document {document_id}:")
            raise VectorDBError(f"Qdrant payload update failed: {str(e)}")
