import io
import re
from typing import List, Tuple
import docx2txt
import httpx
from bs4 import BeautifulSoup
from pypdf import PdfReader
from app.core.exceptions import DocumentParsingError
from app.core.logging import logger

class DocumentService:
    @staticmethod
    def extract_text_from_pdf(file_bytes: bytes) -> str:
        """Extract plain text from PDF file bytes."""
        try:
            pdf_file = io.BytesIO(file_bytes)
            reader = PdfReader(pdf_file)
            text_parts = []
            for page in reader.pages:
                page_text = page.extract_text()
                if page_text:
                    text_parts.append(page_text)
            
            extracted_text = "\n".join(text_parts).strip()
            if not extracted_text:
                raise DocumentParsingError("PDF file is empty or contains no readable text.")
            return extracted_text
        except Exception as e:
            logger.exception("Error parsing PDF document:")
            raise DocumentParsingError(f"Failed to parse PDF document: {str(e)}")

    @staticmethod
    def extract_text_from_docx(file_bytes: bytes) -> str:
        """Extract plain text from Word (DOCX) file bytes."""
        try:
            docx_file = io.BytesIO(file_bytes)
            text = docx2txt.process(docx_file)
            extracted_text = text.strip()
            if not extracted_text:
                raise DocumentParsingError("DOCX file is empty or contains no readable text.")
            return extracted_text
        except Exception as e:
            logger.exception("Error parsing DOCX document:")
            raise DocumentParsingError(f"Failed to parse DOCX document: {str(e)}")

    @staticmethod
    async def extract_text_from_url(url: str) -> Tuple[str, str]:
        """
        Fetch HTML from URL and extract title and clean readable text.
        Returns:
            Tuple[str, str]: (Title, Extracted Text)
        """
        try:
            # Clean url Slack markdown symbols if passed like <http://example.com|example.com>
            url_clean = url.strip("<>")
            if "|" in url_clean:
                url_clean = url_clean.split("|")[0]

            async with httpx.AsyncClient(follow_redirects=True, timeout=15.0) as client:
                headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
                response = await client.get(url_clean, headers=headers)
                if response.status_code != 200:
                    raise DocumentParsingError(f"Failed to fetch URL. HTTP status {response.status_code}")
                
            soup = BeautifulSoup(response.text, "html.parser")
            
            # Remove script and style elements
            for script in soup(["script", "style", "header", "footer", "nav"]):
                script.decompose()
                
            # Get title
            title = soup.title.string.strip() if soup.title else url_clean
            
            # Get text
            text = soup.get_text(separator="\n")
            
            # Clean up whitespace
            lines = (line.strip() for line in text.splitlines())
            chunks = (phrase.strip() for line in lines for phrase in line.split("  "))
            clean_text = "\n".join(chunk for chunk in chunks if chunk).strip()
            
            if not clean_text:
                raise DocumentParsingError("No readable text found on the target webpage.")
                
            return title, clean_text
        except Exception as e:
            logger.exception(f"Error fetching and parsing URL {url}:")
            if isinstance(e, DocumentParsingError):
                raise
            raise DocumentParsingError(f"Failed to scrape webpage: {str(e)}")

    @staticmethod
    def split_text(text: str, chunk_size: int = 800, chunk_overlap: int = 150) -> List[str]:
        """
        Splits text into chunks of `chunk_size` characters with `chunk_overlap` overlap,
        attempting to split at sentence borders or paragraph breaks.
        """
        if len(text) <= chunk_size:
            return [text]

        # Use regex to find sentence boundaries (.!? followed by space or newline)
        sentences = re.split(r'(?<=[.!?])\s+', text)
        
        chunks = []
        current_chunk = []
        current_length = 0
        
        for sentence in sentences:
            sentence = sentence.strip()
            if not sentence:
                continue
                
            # If a single sentence exceeds chunk size, split it by characters
            if len(sentence) > chunk_size:
                # Flush current chunk
                if current_chunk:
                    chunks.append(" ".join(current_chunk))
                    current_chunk = []
                    current_length = 0
                
                # Split huge sentence
                for i in range(0, len(sentence), chunk_size - chunk_overlap):
                    chunks.append(sentence[i:i + chunk_size])
                continue

            if current_length + len(sentence) + (1 if current_chunk else 0) <= chunk_size:
                current_chunk.append(sentence)
                current_length += len(sentence) + (1 if len(current_chunk) > 1 else 0)
            else:
                chunks.append(" ".join(current_chunk))
                # Add overlap by backtracking sentences
                overlap_chunk = []
                overlap_length = 0
                # Take last sentences that fit within overlap limit
                for s in reversed(current_chunk):
                    if overlap_length + len(s) + (1 if overlap_chunk else 0) <= chunk_overlap:
                        overlap_chunk.insert(0, s)
                        overlap_length += len(s) + (1 if len(overlap_chunk) > 1 else 0)
                    else:
                        break
                current_chunk = overlap_chunk
                current_chunk.append(sentence)
                current_length = overlap_length + len(sentence) + (1 if len(current_chunk) > 1 else 0)
                
        if current_chunk:
            chunks.append(" ".join(current_chunk))
            
        return chunks
