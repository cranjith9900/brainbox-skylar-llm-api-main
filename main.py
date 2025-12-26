import asyncio
import contextvars
import os
import re
import shutil
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from typing import List, Dict, Any, Optional
import chromadb
import logging
import json
import requests
from services.blob_storage_client import BlobStorageClient
from services.azure_openai_client import AzureOpenAIClient
from services.document_processor import DocumentProcessor
from services.conversation_history import ConversationHistory
from services.collection_deletion_service import CollectionDeletionService
from services.indexing_log_stream import (
    IndexingLogHandler,
    IndexingLogStreamer,
    JobContextFilter,
    reset_job_log_context,
    set_job_log_context,
)

# Set up logger
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI()

class DataItem(BaseModel):
    collection_name: str
    container_name: str
    tenant_id: str
    collection_id: str  # Stable ID for ChromaDB collection (required)
    user_id: str  # User ID for status updates (required)
    job_run_id: Optional[str] = None  # Optional unique identifier per indexing run

class DeleteCollectionRequest(BaseModel):
    collection_id: str
    tenant_id: str
    user_id: str
    collection_name: Optional[str] = None
    container_name: Optional[str] = None
    reason: Optional[str] = None
    job_run_id: Optional[str] = None

class QueryRequest(BaseModel):
    collection_name: str
    query: str
    user_id: str
    tenant_id: str
    collection_id: str  # Stable ID for ChromaDB collection (required)
    max_results: int = 3

class ClearHistoryRequest(BaseModel):
    user_id: str
    tenant_id: str
    collection_name: Optional[str] = None  # If None, clears all collections for user

class SourceInfo(BaseModel):
    file_name: str
    blob_name: str

class RAGResponse(BaseModel):
    query: str
    answer: str
    sources: List[SourceInfo]
    retrieved_documents: int
    conversation_length: int

# Initialize clients
chroma_client = chromadb.PersistentClient(path=os.getenv("CHROMA_DB_PATH", "chroma_db"))
blob_client = BlobStorageClient()
openai_client = AzureOpenAIClient()
document_processor = DocumentProcessor(chroma_client, openai_client)
conversation_history = ConversationHistory()
indexing_log_streamer = IndexingLogStreamer()

root_logger = logging.getLogger()
job_context_filter = JobContextFilter()
log_handler = IndexingLogHandler(indexing_log_streamer)
log_handler.addFilter(job_context_filter)
root_logger.addHandler(log_handler)

STATUS_API_BASE_URL = os.getenv("STATUS_API_BASE_URL")
try:
    STATUS_API_TIMEOUT = float(os.getenv("STATUS_API_TIMEOUT", "10"))
except (TypeError, ValueError):
    STATUS_API_TIMEOUT = 10.0

doc_path= os.getenv("LOCAL_DOCS_FOLDER", "docs")
if not os.path.exists(doc_path):
    os.mkdir(doc_path)

MAX_PARALLEL_BLOB_DOWNLOADS = max(1, int(os.getenv("MAX_PARALLEL_BLOB_DOWNLOADS", "4")))

collection_deletion_service = CollectionDeletionService(
    chroma_client=chroma_client,
    conversation_history=conversation_history,
    doc_root=doc_path,
)


@app.on_event("startup")
async def startup_event() -> None:
    loop = asyncio.get_running_loop()
    indexing_log_streamer.attach_loop(loop)

    def resume_jobs() -> None:
        try:
            resumed = collection_deletion_service.resume_incomplete_jobs()
            if resumed:
                logger.info("Resumed %d pending deletion job(s)", len(resumed))
        except Exception as e:
            logger.error("Error resuming jobs: %s", str(e))

    # Run in background to avoid blocking startup
    async def background_resume_jobs():
        await loop.run_in_executor(None, resume_jobs)

    asyncio.create_task(background_resume_jobs())

def validate_and_sanitize_collection_name(collection_name: str) -> str:
    """
    Validate and sanitize collection name to meet ChromaDB requirements.
    
    ChromaDB requirements:
    - 3-512 characters long
    - Can only contain: a-z, A-Z, 0-9, ., _, -
    - Must start and end with alphanumeric characters
    - Cannot contain spaces
    
    Args:
        collection_name: Original collection name
        
    Returns:
        Sanitized collection name
        
    Raises:
        HTTPException: If collection name cannot be sanitized properly
    """
    if not collection_name or not collection_name.strip():
        raise HTTPException(status_code=400, detail="Collection name cannot be empty")
    
    # Remove leading/trailing whitespace
    sanitized = collection_name.strip()
    
    # Replace spaces with underscores
    sanitized = re.sub(r'\s+', '_', sanitized)
    
    # Remove any characters not allowed by ChromaDB
    sanitized = re.sub(r'[^a-zA-Z0-9._-]', '', sanitized)
    
    # Ensure it starts and ends with alphanumeric characters
    sanitized = re.sub(r'^[^a-zA-Z0-9]+', '', sanitized)
    sanitized = re.sub(r'[^a-zA-Z0-9]+$', '', sanitized)
    
    # Check length constraints
    if len(sanitized) < 3:
        # If too short, pad with underscores and numbers
        sanitized = sanitized + "_collection"
        if len(sanitized) < 3:
            sanitized = "col_" + sanitized
    
    if len(sanitized) > 512:
        sanitized = sanitized[:512]
        # Ensure it still ends with alphanumeric
        sanitized = re.sub(r'[^a-zA-Z0-9]+$', '', sanitized)
    
    # Final validation
    if not re.match(r'^[a-zA-Z0-9][a-zA-Z0-9._-]*[a-zA-Z0-9]$', sanitized) and len(sanitized) > 1:
        raise HTTPException(
            status_code=400, 
            detail=f"Cannot create valid collection name from '{collection_name}'. "
                   f"Please use only letters, numbers, dots, underscores, and hyphens. "
                   f"Suggested: '{sanitized}'"
        )
    
    # Handle single character case
    if len(sanitized) == 1 and sanitized.isalnum():
        sanitized = sanitized + "_col"
    
    logger.info(f"Sanitized collection name: '{collection_name}' -> '{sanitized}'")
    return sanitized


def send_collection_status_update(
    collection_id: Optional[str],
    tenant_id: Optional[str],
    user_id: Optional[str],
    *,
    message: Optional[str],
    is_active: Optional[bool] = None,
    status: Optional[str] = None,
    failed_files: Optional[List[str]] = None
) -> None:
    """Send status updates to the external status API when configured."""
    if not STATUS_API_BASE_URL:
        return
    if not collection_id or not tenant_id:
        logger.debug("Skipping status update; collection_id or tenant_id missing")
        return

    payload: Dict[str, Any] = {}
    if is_active is not None:
        payload["isActive"] = is_active

    if status:
        payload["status"] = status

    final_message = message.strip() if message else ""

    if failed_files:
        if final_message:
            final_message += "\n\nFailed files:"
        else:
            final_message = "Failed files:"
            
        for f in failed_files:
            final_message += f"\n- {f}"

    if final_message:
        payload["message"] = final_message

    if not payload:
        logger.debug("Skipping status update; empty payload for collection %s", collection_id)
        return

    url = f"{STATUS_API_BASE_URL.rstrip('/')}/api/collections/{collection_id}/status"
    if not user_id:
        logger.warning("Skipping status update for %s; user_id not provided", collection_id)
        return

    headers = {
        "Content-Type": "application/json",
        "x-tenant-id": tenant_id,
        "x-user-id": user_id,
    }

    try:
        response = requests.patch(url, headers=headers, json=payload, timeout=STATUS_API_TIMEOUT)
        if response.status_code >= 400:
            logger.warning(
                "Status update failed for collection %s (status %s): %s",
                collection_id,
                response.status_code,
                response.text,
            )
    except Exception as exc:
        logger.warning("Status update error for collection %s: %s", collection_id, exc)

@app.post("/data")
def create_data(item: DataItem) -> Dict[str, Any]:
    job_run_id = item.job_run_id or str(uuid.uuid4())
    log_context_token = set_job_log_context(
        tenant_id=item.tenant_id,
        collection_id=item.collection_id,
        user_id=item.user_id,
        job_run_id=job_run_id,
    )

    def _execute() -> Dict[str, Any]:
        logger.info("POST /data called with item: %s", item.model_dump_json())

        chroma_collection_name = item.collection_id
        logger.info(
            f"Using collection_id '{chroma_collection_name}' for ChromaDB (display name: '{item.collection_name}')"
        )

        collection_identifier = item.collection_id

        def notify_status(
            message: str,
            is_active: Optional[bool] = None,
            status: Optional[str] = None,
            collection_id: Optional[str] = None,
            failed_files: Optional[List[str]] = None,
        ) -> None:
            send_collection_status_update(
                collection_id=collection_id or collection_identifier,
                tenant_id=item.tenant_id,
                user_id=item.user_id,
                message=message,
                is_active=is_active,
                status=status,
                failed_files=failed_files,
            )

        # Send initial status update immediately upon receiving the request
        notify_status("Indexing request received, starting processing", is_active=False, status="processing")

        if not all([item.collection_name, item.container_name, item.tenant_id, item.collection_id, item.user_id]):
            notify_status("Processing failed: required fields are missing", False, status="failed")
            raise HTTPException(
                status_code=400,
                detail="All fields (collection_name, container_name, tenant_id, collection_id, user_id) are required and must have values.",
            )

        original_collection_name = item.collection_name
        processing_mode = "SMART DEDUPLICATION"
        logger.info(
            "Processing mode: %s for collection_id: %s",
            processing_mode,
            chroma_collection_name,
        )

        try:
            logger.info("Listing blobs in container: %s", item.container_name)
            blobs = blob_client.list_blobs(item.container_name, original_collection_name)
            logger.info("Blobs in container '%s': %s", item.container_name, blobs)
        except Exception as e:
            logger.error("Error listing blobs: %s", str(e))
            notify_status(f"Processing failed while listing blobs: {str(e)}", False, status="failed")
            raise HTTPException(status_code=500, detail=f"Error listing blobs: {str(e)}")

        container_collection_folder = os.path.join(doc_path, item.container_name, chroma_collection_name)
        if not os.path.exists(container_collection_folder):
            os.makedirs(container_collection_folder)
            logger.info("Created container/collection folder: %s", container_collection_folder)

        logger.info("=== STEP 1: DOWNLOADING FILES ===")
        logger.info("Downloading all PDF files...")
        downloaded_files: List[str] = []
        blob_names: List[str] = []
        failed_downloads: List[Dict[str, Any]] = []
        pdf_blobs = [blob for blob in blobs if blob.lower().endswith('.pdf')]

        if not pdf_blobs:
            logger.warning("No PDF files found in container")
            notify_status("Processing failed: no PDF files found in container", False, status="failed")
            return {
                "collection_name": original_collection_name,
                "collection_id": item.collection_id,
                "container_name": item.container_name,
                "tenant_id": item.tenant_id,
                "processing_mode": processing_mode,
                "total_blobs_found": len(blobs),
                "pdf_files_processed": 0,
                "successful_files": 0,
                "failed_files": 0,
                "total_chunks_created": 0,
                "total_chunks_removed": 0,
                "collection_folder_deleted": True,
                "error": "No PDF files found in container",
                "job_run_id": job_run_id,
            }

        logger.info(
            "Found %d PDF files out of %d total blobs. Downloading with up to %d parallel workers",
            len(pdf_blobs),
            len(blobs),
            MAX_PARALLEL_BLOB_DOWNLOADS,
        )

        download_results: List[Dict[str, Any]] = []

        def download_blob_task(index: int, blob_name: str) -> Dict[str, Any]:
            download_path = os.path.join(container_collection_folder, os.path.basename(blob_name))
            if os.path.exists(download_path):
                logger.info("File already exists, replacing: %s", download_path)
                os.remove(download_path)
            blob_client.download_blob(item.container_name, blob_name, download_path)
            return {"index": index, "download_path": download_path, "blob_name": blob_name}

        with ThreadPoolExecutor(max_workers=MAX_PARALLEL_BLOB_DOWNLOADS) as executor:
            def submit_with_job_context(index: int, blob_name: str):
                ctx = contextvars.copy_context()
                # Each task needs its own context snapshot to avoid re-enter errors.
                return executor.submit(
                    lambda ctx=ctx, idx=index, name=blob_name: ctx.run(
                        download_blob_task,
                        idx,
                        name,
                    )
                )

            future_map = {
                submit_with_job_context(idx, blob): (idx, blob)
                for idx, blob in enumerate(pdf_blobs)
            }

            completed = 0
            total_files = len(pdf_blobs)
            for future in as_completed(future_map):
                idx, blob_name = future_map[future]
                try:
                    result = future.result()
                    download_results.append(result)
                    completed += 1
                    logger.info("Downloaded blob %d/%d: %s", completed, total_files, blob_name)
                except Exception as e:
                    logger.error("Error downloading blob '%s': %s", blob_name, str(e))
                    failed_downloads.append(
                        {
                            "filename": os.path.basename(blob_name),
                            "status": "error",
                            "error": f"Download failed: {str(e)}",
                            "chunks_created": 0,
                            "chunks_removed": 0,
                        }
                    )

        if download_results:
            download_results.sort(key=lambda entry: entry["index"])
            downloaded_files = [entry["download_path"] for entry in download_results]
            blob_names = [entry["blob_name"] for entry in download_results]

        logger.info("=== DOWNLOAD SUMMARY ===")
        logger.info("Downloaded %d files successfully, %d failed", len(downloaded_files), len(failed_downloads))

        if not downloaded_files:
            logger.error("No files downloaded successfully")
            notify_status("Processing failed: no files downloaded successfully", False, status="failed")
            return {
                "collection_name": original_collection_name,
                "collection_id": item.collection_id,
                "container_name": item.container_name,
                "tenant_id": item.tenant_id,
                "processing_mode": processing_mode,
                "total_blobs_found": len(blobs),
                "pdf_files_processed": 0,
                "successful_files": 0,
                "failed_files": len(failed_downloads),
                "total_chunks_created": 0,
                "total_chunks_removed": 0,
                "collection_folder_deleted": True,
                "error": "No files downloaded successfully",
                "job_run_id": job_run_id,
            }

        logger.info("=== STEP 2: BATCH PROCESSING ===")
        logger.info("Processing documents in optimized batch mode...")
        processing_results: List[Dict[str, Any]] = []
        logger.info("DEBUG MAIN: Calling batch processing in deduplication mode")
        batch_result = document_processor.process_and_store_documents_batch(
            file_paths=downloaded_files,
            collection_name=chroma_collection_name,
            blob_names=blob_names,
        )
        logger.info(f"DEBUG MAIN: Batch result = {batch_result}")
        processing_results = batch_result.get("results", [])
        logger.info("=== BATCH PROCESSING COMPLETED ===")

        processing_results.extend(failed_downloads)

        for file_path in downloaded_files:
            try:
                if os.path.exists(file_path):
                    os.remove(file_path)
                    logger.info("Deleted local file after processing: %s", file_path)
            except Exception as e:
                logger.warning("Failed to delete file %s: %s", file_path, str(e))

        try:
            if os.path.exists(container_collection_folder):
                shutil.rmtree(container_collection_folder)
                logger.info("Deleted collection folder after processing: %s", container_collection_folder)

                container_folder = os.path.join(doc_path, item.container_name)
                if os.path.exists(container_folder):
                    try:
                        if not os.listdir(container_folder):
                            os.rmdir(container_folder)
                            logger.info("Deleted empty container folder: %s", container_folder)
                        else:
                            logger.info("Container folder not empty, keeping: %s", container_folder)
                    except OSError:
                        logger.info("Container folder not empty or cannot be removed: %s", container_folder)
        except Exception as e:
            logger.warning("Failed to delete collection folder %s: %s", container_collection_folder, str(e))

        total_chunks_created = sum(result.get("chunks_created", 0) for result in processing_results)
        total_chunks_removed = sum(result.get("chunks_removed", 0) for result in processing_results)
        successful_files = sum(1 for result in processing_results if result.get("status") != "error")
        failed_files = [
            str(result.get("filename"))
            for result in processing_results
            if result.get("status") == "error" and result.get("filename")
        ]
        failed_count = len(failed_files)

        logger.info("=== FINAL SUMMARY ===")
        logger.info("Total blobs found: %d", len(blobs))
        logger.info("PDF files processed: %d", len(downloaded_files))
        logger.info("Successful files: %d", successful_files)
        logger.info("Failed files count: %d", failed_count)
        logger.info("Failed files: %s", failed_files)
        logger.info("Total chunks created: %d", total_chunks_created)
        logger.info("Total chunks removed: %d", total_chunks_removed)
        logger.info("Processing mode: %s", processing_mode)
        logger.info("Collection ID: %s", chroma_collection_name)
        logger.info("Collection name (display): %s", original_collection_name)
        logger.info("Download folder used: %s", container_collection_folder)

        if successful_files == 0:
            notify_status("Processing failed: no documents were processed", False, status="failed", failed_files=failed_files)
        elif failed_count > 0:
            notify_status(f"Indexing completed with {failed_count} failure(s)", True, status="completed", failed_files=failed_files)
        else:
            notify_status("Indexing completed", True, status="completed")

        return {
            "collection_name": original_collection_name,
            "collection_id": item.collection_id,
            "container_name": item.container_name,
            "tenant_id": item.tenant_id,
            "processing_mode": processing_mode,
            "total_blobs_found": len(blobs),
            "pdf_files_processed": len(downloaded_files),
            "successful_files": successful_files,
            "failed_files": failed_files,
            "failed_count": failed_count,
            "total_chunks_created": total_chunks_created,
            "total_chunks_removed": total_chunks_removed,
            "collection_folder_deleted": True,
            "job_run_id": job_run_id,
        }

    try:
        return _execute()
    finally:
        reset_job_log_context(log_context_token)

@app.post("/query", response_model=RAGResponse)
def query_documents(request: QueryRequest) -> RAGResponse:
    """
    Perform RAG (Retrieval-Augmented Generation) query on the specified collection with conversation history.
    This endpoint searches through the document embeddings, considers conversation history,
    and generates an answer based on the retrieved context using Azure OpenAI.
    """
    logger.info("POST /query called with collection_id: %s, collection_name: %s, user: %s/%s, query: %s", 
                request.collection_id, request.collection_name, request.tenant_id, request.user_id, request.query[:100])
    
    try:
        # Validate required fields
        if not all([request.collection_name, request.collection_id, request.user_id, request.tenant_id, request.query]):
            raise HTTPException(status_code=400, detail="collection_name, collection_id, user_id, tenant_id, and query are required")
        
        # Use collection_id for ChromaDB operations
        chroma_collection_name = request.collection_id
        
        # Special keyword handling: if query is "new", clear history and replace with "hi"
        actual_query = request.query.strip().lower()
        if actual_query == "new":
            # Clear conversation history for this user and collection
            conversation_history.clear_conversation(
                tenant_id=request.tenant_id,
                user_id=request.user_id,
                collection_name=chroma_collection_name
            )
            logger.info(f"Cleared conversation history for user {request.tenant_id}/{request.user_id} in collection_id {chroma_collection_name} due to 'new' keyword")
            
            # Replace query with "hi"
            actual_query = "hi"
            conversation_messages = []  # No history since we just cleared it
        else:
            # Get existing conversation history for this collection
            conversation_messages = conversation_history.get_messages_for_chat(
                tenant_id=request.tenant_id,
                user_id=request.user_id,
                collection_name=chroma_collection_name
            )
            logger.info(f"Retrieved {len(conversation_messages)} previous messages for user {request.tenant_id}/{request.user_id} in collection_id {chroma_collection_name}")
        
        # Add user's current query to conversation history
        conversation_history.add_message(
            tenant_id=request.tenant_id,
            user_id=request.user_id,
            collection_name=chroma_collection_name,
            role="user",
            content=actual_query,
            metadata={"collection_id": chroma_collection_name, "collection_name": request.collection_name}
        )
        
        # Perform RAG query with conversation history using collection_id
        result = document_processor.perform_rag_query(
            collection_name=chroma_collection_name,
            query=actual_query,  # Use the processed query (original or "hi")
            n_results=request.max_results,
            conversation_messages=conversation_messages
        )
        
        # Create assistant response that includes the answer AND the context used
        assistant_response = result["answer"]
        if result.get("full_context"):
            assistant_response += f"\n\n[Context from documents: {result['full_context'][:300]}...]"
        
        # Add assistant's response with context to conversation history
        conversation_history.add_message(
            tenant_id=request.tenant_id,
            user_id=request.user_id,
            collection_name=chroma_collection_name,
            role="assistant",
            content=assistant_response,  # This includes both answer and context
            metadata={
                "sources": result["sources"],
                "retrieved_documents": result["retrieved_documents"],
                "collection_id": chroma_collection_name,
                "collection_name": request.collection_name,
                "original_query": request.query  # Store original query for reference
            }
        )
        
        logger.info(f"Successfully processed query for user {request.tenant_id}/{request.user_id}")
        
        return RAGResponse(
            query=result["query"],  # This will be "hi" if original was "new"
            answer=result["answer"],
            sources=result["sources"],
            retrieved_documents=result["retrieved_documents"],
            conversation_length=len(conversation_messages) + 2  # +2 for current user query and assistant response
        )
        
    except Exception as e:
        logger.error("Error performing RAG query: %s", str(e))
        raise HTTPException(status_code=500, detail=f"Error performing query: {str(e)}")

@app.post("/query/stream")
def query_documents_stream(request: QueryRequest):
    """
    Perform streaming RAG (Retrieval-Augmented Generation) query on the specified collection with conversation history.
    This endpoint searches through the document embeddings, considers conversation history,
    and generates a streaming answer based on the retrieved context using Azure OpenAI.
    """
    logger.info("POST /query/stream called with collection_id: %s, collection_name: %s, user: %s/%s, query: %s", 
                request.collection_id, request.collection_name, request.tenant_id, request.user_id, request.query[:100])
    
    def generate_stream():
        try:
            # Validate required fields
            if not all([request.collection_name, request.collection_id, request.user_id, request.tenant_id, request.query]):
                yield f"data: {json.dumps({'type': 'error', 'error': 'collection_name, collection_id, user_id, tenant_id, and query are required'})}\n\n"
                return
            
            # Use collection_id for ChromaDB operations
            chroma_collection_name = request.collection_id
            
            # Special keyword handling: if query is "new", clear history and replace with "hi"
            actual_query = request.query.strip().lower()
            if actual_query == "new":
                # Clear conversation history for this user and collection
                conversation_history.clear_conversation(
                    tenant_id=request.tenant_id,
                    user_id=request.user_id,
                    collection_name=chroma_collection_name
                )
                logger.info(f"Cleared conversation history for user {request.tenant_id}/{request.user_id} in collection_id {chroma_collection_name} due to 'new' keyword")
                
                # Replace query with "hi"
                actual_query = "hi"
                conversation_messages = []  # No history since we just cleared it
            else:
                # Get existing conversation history for this collection
                conversation_messages = conversation_history.get_messages_for_chat(
                    tenant_id=request.tenant_id,
                    user_id=request.user_id,
                    collection_name=chroma_collection_name
                )
                logger.info(f"Retrieved {len(conversation_messages)} previous messages for user {request.tenant_id}/{request.user_id} in collection_id {chroma_collection_name}")
            
            # Add user's current query to conversation history
            conversation_history.add_message(
                tenant_id=request.tenant_id,
                user_id=request.user_id,
                collection_name=chroma_collection_name,
                role="user",
                content=actual_query,
                metadata={"collection_id": chroma_collection_name, "collection_name": request.collection_name}
            )
            
            # Stream RAG query with conversation history using collection_id
            full_answer = ""
            full_context = ""
            sources = []
            retrieved_documents = 0
            
            for chunk_data in document_processor.perform_rag_query_stream(
                collection_name=chroma_collection_name,
                query=actual_query,  # Use the processed query (original or "hi")
                n_results=request.max_results,
                conversation_messages=conversation_messages
            ):
                chunk_type = chunk_data.get("type")
                
                if chunk_type == "metadata":
                    # Send initial metadata
                    sources = chunk_data.get("sources", [])
                    retrieved_documents = chunk_data.get("retrieved_documents", 0)
                    yield f"data: {json.dumps(chunk_data)}\n\n"
                    
                elif chunk_type == "content":
                    # Send streaming content chunks
                    content_chunk = chunk_data.get("chunk", "")
                    full_answer += content_chunk
                    yield f"data: {json.dumps(chunk_data)}\n\n"
                    
                elif chunk_type == "final":
                    # Final chunk with complete response
                    full_answer = chunk_data.get("answer", full_answer)
                    full_context = chunk_data.get("full_context", "")
                    
                    # Create assistant response that includes the answer AND the context used
                    assistant_response = full_answer
                    if full_context:
                        assistant_response += f"\n\n[Context from documents: {full_context[:300]}...]"
                    
                    # Add assistant's response with context to conversation history
                    conversation_history.add_message(
                        tenant_id=request.tenant_id,
                        user_id=request.user_id,
                        collection_name=chroma_collection_name,
                        role="assistant",
                        content=assistant_response,  # This includes both answer and context
                        metadata={
                            "sources": sources,
                            "retrieved_documents": retrieved_documents,
                            "collection_id": chroma_collection_name,
                            "collection_name": request.collection_name,
                            "original_query": request.query  # Store original query for reference
                        }
                    )
                    
                    # Send final summary
                    final_data = {
                        "type": "final",
                        "query": actual_query,
                        "answer": full_answer,
                        "sources": sources,
                        "retrieved_documents": retrieved_documents,
                        "conversation_length": len(conversation_messages) + 2  # +2 for current user query and assistant response
                    }
                    yield f"data: {json.dumps(final_data)}\n\n"
                    
                elif chunk_type == "error":
                    # Handle errors
                    yield f"data: {json.dumps(chunk_data)}\n\n"
                    return
            
            logger.info(f"Successfully completed streaming query for user {request.tenant_id}/{request.user_id}")
            
        except Exception as e:
            logger.error("Error performing streaming RAG query: %s", str(e))
            yield f"data: {json.dumps({'type': 'error', 'error': str(e)})}\n\n"

    return StreamingResponse(
        generate_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Headers": "Cache-Control"
        }
    )


@app.websocket("/ws/indexing/logs")
async def websocket_indexing_logs(websocket: WebSocket) -> None:
    params = websocket.query_params
    tenant_id = params.get("tenant_id")
    collection_id = params.get("collection_id")
    user_id = params.get("user_id")
    job_run_id = params.get("job_run_id")
    backlog_param = params.get("backlog", "200")

    if not tenant_id or not collection_id:
        await websocket.close(code=4400, reason="tenant_id and collection_id are required")
        return

    try:
        backlog = max(0, min(1000, int(backlog_param)))
    except ValueError:
        backlog = 200

    job_key = indexing_log_streamer.make_job_key(
        tenant_id=tenant_id,
        collection_id=collection_id,
        user_id=user_id,
        job_run_id=job_run_id,
    )
    if not job_key:
        await websocket.close(code=4400, reason="Invalid job key")
        return

    await websocket.accept()
    logger.info(
        "WebSocket subscribed to indexing logs for tenant=%s collection=%s user=%s job_run=%s",
        tenant_id,
        collection_id,
        user_id,
        job_run_id,
    )

    backlog_entries: List[Dict[str, Any]] = []
    last_seen_id: Optional[int] = None
    if backlog:
        backlog_entries = indexing_log_streamer.store.recent(job_key, limit=backlog)
        for entry in backlog_entries:
            last_seen_id = entry["id"]
            await websocket.send_json({"type": "history", **entry})

    await websocket.send_json({
        "type": "ready",
        "job_key": job_key,
        "tenant_id": tenant_id,
        "collection_id": collection_id,
        "user_id": user_id,
        "job_run_id": job_run_id,
        "backlog_sent": len(backlog_entries),
    })

    try:
        await indexing_log_streamer.stream_from_store(
            websocket,
            job_key,
            start_after_id=last_seen_id,
        )
    except WebSocketDisconnect:
        logger.info(
            "WebSocket disconnected from indexing logs tenant=%s collection=%s user=%s job_run=%s",
            tenant_id,
            collection_id,
            user_id,
            job_run_id,
        )

@app.post("/clear-history")
def clear_conversation_history(request: ClearHistoryRequest) -> Dict[str, Any]:
    """
    Clear conversation history for a specific user and tenant, optionally scoped to a collection.
    """
    logger.info("POST /clear-history called for user: %s/%s, collection: %s", 
                request.tenant_id, request.user_id, request.collection_name or "all")
    
    try:
        if not all([request.user_id, request.tenant_id]):
            raise HTTPException(status_code=400, detail="user_id and tenant_id are required")
        
        success = conversation_history.clear_conversation(
            tenant_id=request.tenant_id,
            user_id=request.user_id,
            collection_name=request.collection_name
        )
        
        if success:
            scope = f"collection {request.collection_name}" if request.collection_name else "all collections"
            return {
                "message": f"Conversation history cleared for user {request.tenant_id}/{request.user_id} in {scope}",
                "status": "success",
                "collection_name": request.collection_name
            }
        else:
            raise HTTPException(status_code=500, detail="Failed to clear conversation history")
        
    except Exception as e:
        logger.error("Error clearing conversation history: %s", str(e))
        raise HTTPException(status_code=500, detail=f"Error clearing history: {str(e)}")

@app.get("/conversation-history/{tenant_id}/{user_id}")
def get_conversation_history(tenant_id: str, user_id: str, collection_name: Optional[str] = None, limit: int = 10) -> Dict[str, Any]:
    """
    Get conversation history for a specific user and tenant, optionally scoped to a collection.
    """
    logger.info("GET /conversation-history called for user: %s/%s, collection: %s", 
                tenant_id, user_id, collection_name or "all")
    
    try:
        if not all([tenant_id, user_id]):
            raise HTTPException(status_code=400, detail="tenant_id and user_id are required")
        
        if collection_name:
            # Get history for specific collection
            messages = conversation_history.get_conversation_history(
                tenant_id=tenant_id,
                user_id=user_id,
                collection_name=collection_name,
                limit=limit
            )
        else:
            # For backward compatibility, get all messages if no collection specified
            # Note: This will require a different method or handling
            raise HTTPException(status_code=400, detail="collection_name is required for conversation history")
        
        return {
            "tenant_id": tenant_id,
            "user_id": user_id,
            "collection_name": collection_name,
            "messages": messages,
            "total_messages": len(messages)
        }
        
    except Exception as e:
        logger.error("Error retrieving conversation history: %s", str(e))
        raise HTTPException(status_code=500, detail=f"Error retrieving history: {str(e)}")

@app.get("/conversation-collections/{tenant_id}/{user_id}")
def get_conversation_collections(tenant_id: str, user_id: str) -> Dict[str, Any]:
    """
    Get all collections that have conversation history for a specific user and tenant.
    """
    logger.info("GET /conversation-collections called for user: %s/%s", tenant_id, user_id)
    
    try:
        if not all([tenant_id, user_id]):
            raise HTTPException(status_code=400, detail="tenant_id and user_id are required")
        
        collections = conversation_history.get_all_collections_for_user(
            tenant_id=tenant_id,
            user_id=user_id
        )
        
        return {
            "tenant_id": tenant_id,
            "user_id": user_id,
            "collections": collections,
            "total_collections": len(collections)
        }
        
    except Exception as e:
        logger.error("Error retrieving conversation collections: %s", str(e))
        raise HTTPException(status_code=500, detail=f"Error retrieving collections: {str(e)}")

@app.get("/conversation-stats")
def get_conversation_stats(tenant_id: Optional[str] = None, user_id: Optional[str] = None, 
                         collection_name: Optional[str] = None) -> Dict[str, Any]:
    """
    Get conversation statistics, optionally filtered by tenant, user, and/or collection.
    """
    logger.info("GET /conversation-stats called with filters: tenant=%s, user=%s, collection=%s", 
                tenant_id, user_id, collection_name)
    
    try:
        stats = conversation_history.get_conversation_stats(
            tenant_id=tenant_id,
            user_id=user_id,
            collection_name=collection_name
        )
        
        return {
            "stats": stats,
            "filters": {
                "tenant_id": tenant_id,
                "user_id": user_id,
                "collection_name": collection_name
            }
        }
        
    except Exception as e:
        logger.error("Error retrieving conversation stats: %s", str(e))
        raise HTTPException(status_code=500, detail=f"Error retrieving stats: {str(e)}")

@app.get("/collections")
def list_collections() -> Dict[str, Any]:
    """
    List all available collections in ChromaDB.
    """
    logger.info("GET /collections called")
    
    try:
        collections = chroma_client.list_collections()
        collection_info: List[Dict[str, Any]] = []
        
        for collection in collections:
            try:
                count = collection.count()
                collection_info.append({
                    "name": collection.name,
                    "document_count": count
                })
            except Exception as e:
                logger.warning(f"Error getting count for collection {collection.name}: {str(e)}")
                collection_info.append({
                    "name": collection.name,
                    "document_count": "unknown"
                })
        
        return {
            "collections": collection_info,
            "total_collections": len(collection_info)
        }
        
    except Exception as e:
        logger.error("Error listing collections: %s", str(e))
        raise HTTPException(status_code=500, detail=f"Error listing collections: {str(e)}")


@app.post("/collections/delete")
def delete_collection(request: DeleteCollectionRequest) -> Dict[str, Any]:
    """Delete an existing collection with crash-safe tracking."""
    logger.info(
        "POST /collections/delete called for collection_id=%s tenant=%s user=%s",
        request.collection_id,
        request.tenant_id,
        request.user_id,
    )

    if not all([request.collection_id, request.tenant_id, request.user_id]):
        raise HTTPException(
            status_code=400,
            detail="collection_id, tenant_id, and user_id are required",
        )

    # Send initial status update immediately upon receiving the delete request
    send_collection_status_update(
        collection_id=request.collection_id,
        tenant_id=request.tenant_id,
        user_id=request.user_id,
        message="Clearing existing collection",
        is_active=False,
        status="clearing_collection",
    )

    try:
        job = collection_deletion_service.create_or_get_job(
            collection_id=request.collection_id,
            tenant_id=request.tenant_id,
            user_id=request.user_id,
            collection_name=request.collection_name,
            container_name=request.container_name,
            reason=request.reason,
            metadata={"job_run_id": request.job_run_id} if request.job_run_id else None,
        )
        result = collection_deletion_service.execute_job(job["job_id"])

        # Send final status update after clearing completes
        final_status = "cleared" if result.get("status") == "completed" else "failed"
        final_message = "Collection cleared successfully" if result.get("status") == "completed" else "Collection clearing failed"
        send_collection_status_update(
            collection_id=request.collection_id,
            tenant_id=request.tenant_id,
            user_id=request.user_id,
            message=final_message,
            is_active=False,
            status=final_status,
        )

        response_job = result.get("job") or job
        return {
            "job_id": response_job["job_id"],
            "status": result.get("status", response_job.get("status")),
            "collection_id": request.collection_id,
            "collection_name": request.collection_name,
            "tenant_id": request.tenant_id,
            "user_id": request.user_id,
            "actions": result.get("actions", []),
            "metadata": response_job.get("metadata", {}),
        }

    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Error deleting collection %s: %s", request.collection_id, exc)
        raise HTTPException(status_code=500, detail=f"Error deleting collection: {str(exc)}")

@app.get("/health")
def health_check() -> Dict[str, str]:
    """
    Health check endpoint to verify service status.
    """
    return {"status": "healthy", "service": "brainbox-llm-api"}

@app.post("/admin/cleanup-orphaned-collections")
def cleanup_orphaned_collections() -> Dict[str, Any]:
    """
    Clean up orphaned collection directories that are no longer tracked by ChromaDB.
    This helps resolve issues where filesystem artifacts keep old collections around 
    even after they were deleted through the admin endpoint.
    """
    logger.info("POST /admin/cleanup-orphaned-collections called")
    
    try:
        result = document_processor.cleanup_orphaned_collections()
        logger.info("Cleanup completed: %s", result.get("message"))
        return result
        
    except Exception as e:
        logger.error("Error during cleanup operation: %s", str(e))
        raise HTTPException(status_code=500, detail=f"Error during cleanup: {str(e)}")

@app.get("/admin/collection-status")
def get_collection_status() -> Dict[str, Any]:
    """
    Get detailed status of collections including filesystem information.
    """
    logger.info("GET /admin/collection-status called")
    
    try:
        import os
        
        # Get ChromaDB collections
        collections = chroma_client.list_collections()
        active_ids = {col.id for col in collections}
        
        collection_info = []
        for col in collections:
            try:
                count = col.count()
                collection_info.append({
                    "name": col.name,
                    "id": col.id,
                    "document_count": count
                })
            except Exception as e:
                collection_info.append({
                    "name": col.name,
                    "id": col.id,
                    "document_count": "unknown",
                    "error": str(e)
                })
        
        # Check filesystem
        chroma_path = os.getenv("CHROMA_DB_PATH", "chroma_db")
        filesystem_dirs = []
        orphaned_dirs = []
        
        if os.path.exists(chroma_path):
            for item in os.listdir(chroma_path):
                item_path = os.path.join(chroma_path, item)
                if os.path.isdir(item_path) and len(item) == 36:  # UUID length
                    if item in active_ids:
                        filesystem_dirs.append({"id": item, "status": "active"})
                    else:
                        filesystem_dirs.append({"id": item, "status": "orphaned"})
                        orphaned_dirs.append(item)
        
        return {
            "active_collections": collection_info,
            "total_active_collections": len(collections),
            "filesystem_directories": filesystem_dirs,
            "orphaned_directories": orphaned_dirs,
            "total_orphaned": len(orphaned_dirs),
            "chroma_db_path": chroma_path
        }
        
    except Exception as e:
        logger.error("Error getting collection status: %s", str(e))
        raise HTTPException(status_code=500, detail=f"Error getting status: {str(e)}")
