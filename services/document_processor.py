import os
from typing import List, Dict, Any, Iterator, Optional
import PyPDF2  # type: ignore
import chromadb  # type: ignore
from openai import AzureOpenAI
from services.azure_openai_client import AzureOpenAIClient
from services.indexing_log_stream import get_job_context_logger

logger = get_job_context_logger(__name__)
"""
what is enumerate
why do we do chunking and why do we do fixed sized chunking and what are the types




#1 extract_text_from_pdf  ready pypdf,extract in binary skip white pages and handle currpt pages
#2 chunk_text This function splits document text into overlapping, metadata-rich chunks to preserve  
semantic context and improve vector-based retrieval in a RAG system-we use fixed sizes chunking
#3 This function safely generates vector embeddings using Azure OpenAI by filtering invalid inputs, 
# preserving order, and preventing API failures caused by empty text. --generate_embeddings

#4 process_and_store_document 

#5 process_and_store_document in batch which calles the above function

without buffer 

#  Doc 1 → 12 chunks → embed 12
Doc 2 → 9 chunks  → embed 9
Doc 3 → 17 chunks → embed 17

with buffer 

Doc 1 → 12 chunks → buffer (12)
Doc 2 → 9 chunks  → buffer (21)
Doc 3 → 17 chunks → buffer (38)
Doc 4 → 20 chunks → buffer (58)
                    ↓
             embed 50 chunks (1 API call)
             buffer left: 8

6 query_collection->convert input into vector embeddings and search in cromadb

7 perform_rag_query_stream
 User Question
   ↓
Vector Search (ChromaDB)
   ↓
Context Assembly
   ↓
Prompt Construction (with rules)
   ↓
LLM Streaming Response
   ↓
Final Answer + Citations



"""
class DocumentProcessor:
    """
    Service for processing documents and managing vector embeddings in ChromaDB.
    Handles PDF text extraction, chunking, embedding generation, and storage.
    """
    
    def __init__(self, chroma_client: Any, openai_client: AzureOpenAIClient):
        self.chroma_client = chroma_client
        self.openai_client = openai_client
        self.chunk_size = int(os.getenv("CHUNK_SIZE", "1000"))
        self.chunk_overlap = int(os.getenv("CHUNK_OVERLAP", "200"))
        
        # Create Azure OpenAI client for embeddings using environment variables
        endpoint = os.getenv("AZURE_OPENAI_ENDPOINT")
        api_key = os.getenv("AZURE_OPENAI_API_KEY")
        self.embedding_api_version = os.getenv("AZURE_OPENAI_EMBEDDING_API_VERSION", "2024-12-01-preview")
        self.embedding_model = os.getenv("AZURE_OPENAI_EMBEDDING_MODEL", "text-embedding-3-small")
        
        if not endpoint or not api_key:
            raise ValueError("AZURE_OPENAI_ENDPOINT and AZURE_OPENAI_API_KEY must be set in environment variables")
        
        self.embedding_client = AzureOpenAI(
            api_key=api_key,
            api_version=self.embedding_api_version,
            azure_endpoint=endpoint
        )

    def remove_document_chunks(self, collection_name: str, filename: str) -> int:
        """
        Remove all chunks for a specific document from the collection.
        
        Args:
            collection_name: Name of the collection
            filename: Name of the document file to remove
            
        Returns:
            Number of chunks removed
        """
        try:
            logger.info(f"Removing existing chunks for document: {filename} from collection: {collection_name}")
            
            # Get collection
            try:
                collection = self.chroma_client.get_collection(name=collection_name)
            except Exception:
                logger.info(f"Collection {collection_name} doesn't exist, nothing to remove")
                return 0
            
            # Get all documents in collection
            all_docs = collection.get(include=["metadatas"])
            
            if not all_docs['metadatas']:
                logger.info(f"No documents found in collection {collection_name}")
                return 0
            
            # Find IDs of chunks that belong to this document
            chunks_to_remove = []
            for i, metadata in enumerate(all_docs['metadatas']):
                if metadata and metadata.get('source') == filename:
                    chunks_to_remove.append(all_docs['ids'][i])
            
            if chunks_to_remove:
                # Remove the chunks
                collection.delete(ids=chunks_to_remove)
                logger.info(f"Removed {len(chunks_to_remove)} chunks for document {filename}")
                return len(chunks_to_remove)
            else:
                logger.info(f"No existing chunks found for document {filename}")
                return 0
                
        except Exception as e:
            logger.error(f"Error removing chunks for document {filename}: {str(e)}")
            return 0

    def generate_embeddings(self, texts: List[str]) -> List[List[float]]:
        """
        Generate embeddings for a list of texts using Azure OpenAI.
        
        Args:
            texts: List of texts to embed
            
        Returns:
            List of embedding vectors
        """
        try:
            logger.info(f"Generating embeddings for {len(texts)} texts using Azure OpenAI")
            
            # Handle empty or None texts
            if not texts or not any(text.strip() for text in texts):
                logger.warning("No valid texts provided for embedding generation")
                return []
            
            # Filter out empty texts and keep track of indices
            valid_texts = []
            valid_indices = []
            for i, text in enumerate(texts):
                if text and text.strip():
                    valid_texts.append(text.strip())
                    valid_indices.append(i)
            
            if not valid_texts:
                logger.warning("No valid texts after filtering")
                return []
            
            response = self.embedding_client.embeddings.create(
                input=valid_texts,
                model=self.embedding_model
            )
            
            # Extract embeddings in the correct order
            embeddings = []
            valid_embeddings = [item.embedding for item in response.data]
            
            # Rebuild the full list with None for invalid texts
            embedding_idx = 0
            for i in range(len(texts)):
                if i in valid_indices:
                    embeddings.append(valid_embeddings[embedding_idx])
                    embedding_idx += 1
                else:
                    # For empty texts, we'll skip them in the calling code
                    logger.warning(f"Skipping empty text at index {i}")
            
            logger.info(f"Successfully generated {len(valid_embeddings)} embeddings")
            return valid_embeddings  # Return only valid embeddings
            
        except Exception as e:
            logger.error(f"Error generating embeddings: {str(e)}")
            raise

    def extract_text_from_pdf(self, pdf_path: str) -> str:
        """
        Extract text content from a PDF file.
        
        Args:
            pdf_path: Path to the PDF file
            
        Returns:
            Extracted text as a string
        """
        try:
            logger.info(f"Extracting text from PDF: {pdf_path}")
            text = ""
            
            with open(pdf_path, 'rb') as file:
                pdf_reader = PyPDF2.PdfReader(file)
                
                for page_num, page in enumerate(pdf_reader.pages):
                    try:
                        page_text = page.extract_text()
                        if page_text.strip():  # Only add non-empty pages
                            text += f"\n--- Page {page_num + 1} ---\n{page_text}\n"
                    except Exception as e:
                        logger.warning(f"Error extracting text from page {page_num + 1}: {str(e)}")
                        continue
            
            logger.info(f"Successfully extracted {len(text)} characters from {len(pdf_reader.pages)} pages")
            return text.strip()
            
        except Exception as e:
            logger.error(f"Error extracting text from PDF {pdf_path}: {str(e)}")
            raise

    def chunk_text(self, text: str, filename: str, blob_name: Optional[str] = None) -> List[Dict[str, str]]:
        """
        Split text into overlapping chunks for better retrieval.
        
        Args:
            text: The text to chunk
            filename: Original filename for metadata
            blob_name: Original blob name/path in storage for metadata
            
        Returns:
            List of text chunks with metadata
        """
        try:
            logger.info(f"Chunking text of length {len(text)} with chunk_size={self.chunk_size}")
            
            chunks = []
            words = text.split()
            
            # Estimate words per chunk (rough approximation: 4 characters per word)
            words_per_chunk = self.chunk_size // 4
            overlap_words = self.chunk_overlap // 4
            
            for i in range(0, len(words), words_per_chunk - overlap_words):
                chunk_words = words[i:i + words_per_chunk]
                chunk_text = ' '.join(chunk_words)
                
                if chunk_text.strip():  # Only add non-empty chunks
                    chunks.append({
                        "text": chunk_text,
                        "source": filename,
                        "blob_name": blob_name or filename,  # Store original blob path
                        "chunk_id": f"{filename}_chunk_{len(chunks)}",
                        "chunk_index": len(chunks)
                    })
                
                # Break if we've processed all words
                if i + words_per_chunk >= len(words):
                    break
            
            logger.info(f"Created {len(chunks)} chunks from text")
            return chunks
            
        except Exception as e:
            logger.error(f"Error chunking text: {str(e)}")
            raise

    def process_and_store_document(
        self,
        pdf_path: str,
        collection_name: str,
        blob_name: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Process a PDF document and store embeddings in ChromaDB.
        
        Args:
            pdf_path: Path to the PDF file
            collection_name: Name of the ChromaDB collection
            blob_name: Original blob name/path in storage for metadata
            
        Returns:
            Dictionary with processing results
        """
        try:
            filename = os.path.basename(pdf_path)
            logger.info("Processing document: %s for collection: %s", filename, collection_name)
            
            # Extract text from PDF
            text = self.extract_text_from_pdf(pdf_path)
            
            if not text.strip():
                logger.warning(f"No text extracted from {filename}")
                return {
                    "filename": filename,
                    "status": "skipped",
                    "reason": "No text content found",
                    "chunks_created": 0,
                    "chunks_removed": 0
                }
            
            # Split text into chunks with blob name
            chunks = self.chunk_text(text, filename, blob_name)
            
            if not chunks:
                logger.warning(f"No chunks created from {filename}")
                return {
                    "filename": filename,
                    "status": "skipped",
                    "reason": "No valid chunks created",
                    "chunks_created": 0,
                    "chunks_removed": 0
                }
            
            # Always operate in smart deduplication mode
            try:
                collection = self.chroma_client.get_collection(name=collection_name)
                logger.info("Using existing collection: %s", collection_name)
            except Exception:
                collection = self.chroma_client.create_collection(name=collection_name)
                logger.info("Created new collection: %s", collection_name)

            chunks_removed = self.remove_document_chunks(collection_name, filename)
            
            # Process chunks in batches for efficiency
            batch_size = 100
            total_chunks = len(chunks)
            
            for i in range(0, total_chunks, batch_size):
                batch_chunks = chunks[i:i + batch_size]
                
                # Extract texts and metadata for this batch - filter out empty texts
                valid_batch_data = []
                for chunk in batch_chunks:
                    if chunk["text"] and chunk["text"].strip():
                        valid_batch_data.append(chunk)
                
                if not valid_batch_data:
                    logger.warning(f"No valid texts in batch {i//batch_size + 1}, skipping")
                    continue
                
                texts = [chunk["text"] for chunk in valid_batch_data]
                metadatas = [{
                    "source": chunk["source"],
                    "blob_name": chunk.get("blob_name", chunk["source"]),  # Include blob name in metadata
                    "chunk_index": chunk["chunk_index"],
                    "text_length": len(chunk["text"])
                } for chunk in valid_batch_data]
                ids = [chunk["chunk_id"] for chunk in valid_batch_data]
                
                # Generate embeddings using Azure OpenAI
                logger.info(f"Generating embeddings for batch {i//batch_size + 1}/{(total_chunks + batch_size - 1)//batch_size}")
                embeddings = self.generate_embeddings(texts)
                
                if len(embeddings) != len(texts):
                    logger.error(f"Mismatch between embeddings ({len(embeddings)}) and texts ({len(texts)})")
                    continue
                
                # Add to ChromaDB with pre-computed embeddings
                logger.info(f"Adding batch {i//batch_size + 1}/{(total_chunks + batch_size - 1)//batch_size} to ChromaDB")
                collection.add(
                    documents=texts,
                    embeddings=embeddings,
                    metadatas=metadatas,
                    ids=ids
                )
                
                logger.info(f"Added {len(valid_batch_data)} chunks to collection {collection_name}")
            
            logger.info(
                "Successfully processed %s: %d chunks stored (deduplicated by removing %d old chunks)",
                filename,
                total_chunks,
                chunks_removed,
            )
            
            return {
                "filename": filename,
                "status": "success",
                "chunks_created": total_chunks,
                "chunks_removed": chunks_removed,
                "text_length": len(text),
                "mode": "deduplicate"
            }
            
        except Exception as e:
            logger.error(f"Error processing document {pdf_path}: {str(e)}")
            return {
                "filename": os.path.basename(pdf_path),
                "status": "error",
                "error": str(e),
                "chunks_created": 0,
                "chunks_removed": 0
            }

    def process_and_store_documents_batch(
        self,
        file_paths: List[str],
        collection_name: str,
        blob_names: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """
        Process multiple PDF documents in batch mode for improved performance.
        
        Args:
            file_paths: List of PDF file paths to process
            collection_name: Name of the collection to store embeddings
            blob_names: Optional list of original blob names/paths in storage for metadata
            
        Returns:
            Dictionary with batch processing results
        """
        logger.info(
            "Starting batch processing of %d documents for collection: %s",
            len(file_paths),
            collection_name,
        )

        results = []
        total_chunks_created = 0
        total_chunks_removed = 0
        embedding_batch_size = int(os.getenv("EMBEDDING_BATCH_SIZE", "50"))
        chunk_buffer: List[Dict[str, Any]] = []

        def flush_chunk_buffer(force: bool = False) -> None:
            nonlocal chunk_buffer, total_chunks_created
            while chunk_buffer and (force or len(chunk_buffer) >= embedding_batch_size):
                current_batch = chunk_buffer[:embedding_batch_size]
                del chunk_buffer[:embedding_batch_size]

                valid_batch_data = [chunk for chunk in current_batch if chunk["text"].strip()]
                if not valid_batch_data:
                    logger.warning("Chunk batch skipped because it only contained empty text")
                    continue

                texts = [chunk["text"] for chunk in valid_batch_data]
                metadatas = [{
                    "source": chunk["source"],
                    "blob_name": chunk.get("blob_name", chunk["source"]),
                    "chunk_index": chunk["chunk_index"],
                    "text_length": len(chunk["text"])
                } for chunk in valid_batch_data]
                ids = [chunk["chunk_id"] for chunk in valid_batch_data]

                try:
                    embeddings = self.generate_embeddings(texts)
                    if len(embeddings) != len(texts):
                        logger.error(
                            "Embedding/Text mismatch: %s embeddings for %s texts", len(embeddings), len(texts)
                        )
                        continue

                    collection.add(
                        documents=texts,
                        metadatas=metadatas,
                        ids=ids,
                        embeddings=embeddings
                    )
                    total_chunks_created += len(valid_batch_data)
                except Exception as batch_error:
                    logger.error("Error adding chunk batch to ChromaDB: %s", batch_error)
                    failed_filenames = set(chunk["source"] for chunk in valid_batch_data)
                    for result in results:
                        if result["filename"] in failed_filenames and result["status"] == "success":
                            result["status"] = "error"
                            result["error"] = f"Embedding batch failed: {batch_error}"
                            result["chunks_created"] = 0

        try:
            logger.info("Preparing collection '%s' for streaming batch insert", collection_name)
            try:
                collection = self.chroma_client.get_collection(name=collection_name)
                logger.info("Using existing collection: %s", collection_name)
            except Exception:
                collection = self.chroma_client.create_collection(name=collection_name)
                logger.info("Created new collection: %s", collection_name)

            logger.info("Stream-processing %d documents for collection %s", len(file_paths), collection_name)
            for i, file_path in enumerate(file_paths):
                filename = os.path.basename(file_path)
                blob_name = blob_names[i] if blob_names and i < len(blob_names) else None
                logger.info(
                    "Processing file %d/%d: %s (blob: %s)",
                    i + 1,
                    len(file_paths),
                    filename,
                    blob_name
                )

                try:
                    text = self.extract_text_from_pdf(file_path)
                    if not text.strip():
                        logger.warning("No text extracted from %s", filename)
                        results.append({
                            "filename": filename,
                            "status": "error",
                            "error": "No text extracted from PDF",
                            "chunks_created": 0,
                            "chunks_removed": 0
                        })
                        continue

                    chunks_removed_for_doc = self.remove_document_chunks(
                        collection_name, filename
                    )
                    total_chunks_removed += chunks_removed_for_doc

                    chunks = self.chunk_text(text, filename, blob_name)
                    if not chunks:
                        logger.warning("No chunks created from %s", filename)
                        results.append({
                            "filename": filename,
                            "status": "error",
                            "error": "No chunks created from text",
                            "chunks_created": 0,
                            "chunks_removed": chunks_removed_for_doc
                        })
                        continue

                    chunk_buffer.extend(chunks)
                    flush_chunk_buffer()

                    results.append({
                        "filename": filename,
                        "status": "success",
                        "chunks_created": len(chunks),
                        "chunks_removed": chunks_removed_for_doc,
                        "text_length": len(text),
                        "mode": "deduplicate"
                    })

                except Exception as doc_error:
                    logger.error("Error processing %s: %s", file_path, doc_error)
                    results.append({
                        "filename": filename,
                        "status": "error",
                        "error": str(doc_error),
                        "chunks_created": 0,
                        "chunks_removed": 0
                    })

            flush_chunk_buffer(force=True)

            logger.info(
                "Batch processing completed: %d chunks stored (%d removed)",
                total_chunks_created,
                total_chunks_removed
            )
            return {
                "results": results,
                "total_chunks_created": total_chunks_created,
                "total_chunks_removed": total_chunks_removed
            }

        except Exception as e:
            logger.error(f"Error in batch processing: {str(e)}")
            raise

    def query_collection(self, collection_name: str, query: str, n_results: int = 5) -> Dict[str, Any]:
        """
        Query the ChromaDB collection for relevant documents.
        
        Args:
            collection_name: Name of the collection to query
            query: Search query
            n_results: Number of results to return
            
        Returns:
            Dictionary with query results
        """
        try:
            logger.info(f"Querying collection {collection_name} with query: {query[:100]}...")
            
            # Get collection
            try:
                collection = self.chroma_client.get_collection(name=collection_name)
            except Exception as e:
                logger.error(f"Collection {collection_name} not found: {str(e)}")
                raise ValueError(f"Collection {collection_name} not found")
            
            # Generate embedding for the query using Azure OpenAI
            query_embedding = self.generate_embeddings([query])[0]
            
            # Search in ChromaDB with pre-computed query embedding
            results = collection.query(
                query_embeddings=[query_embedding],
                n_results=n_results,
                include=["documents", "metadatas", "distances"]
            )
            
            # Format results
            formatted_results = []
            if results['documents'] and results['documents'][0]:
                for i, (doc, metadata, distance) in enumerate(zip(
                    results['documents'][0],
                    results['metadatas'][0],
                    results['distances'][0]
                )):
                    formatted_results.append({
                        "document": doc,
                        "metadata": metadata,
                        "similarity_score": 1 - distance,  # Convert distance to similarity
                        "rank": i + 1
                    })
            
            logger.info(f"Found {len(formatted_results)} relevant documents")
            
            return {
                "query": query,
                "results": formatted_results,
                "total_results": len(formatted_results)
            }
            
        except Exception as e:
            logger.error(f"Error querying collection {collection_name}: {str(e)}")
            raise

    def perform_rag_query(self, collection_name: str, query: str, n_results: int = 3, 
                         conversation_messages: Optional[List[Dict[str, str]]] = None) -> Dict[str, Any]:
        """
        Perform RAG (Retrieval-Augmented Generation) query with conversation history.
        
        Args:
            collection_name: Name of the collection to search
            query: User's question
            n_results: Number of documents to retrieve for context
            conversation_messages: Previous conversation messages for context
            
        Returns:
            Dictionary with RAG response
        """
        try:
            logger.info(f"Performing RAG query on collection {collection_name}")
            
            # Retrieve relevant documents for current query
            search_results = self.query_collection(collection_name, query, n_results)
            
            # Prepare context from search results
            context_parts = []
            sources = []
            
            if search_results['results']:
                for result in search_results['results']:
                    context_parts.append(result['document'])
                    # Create enhanced source information with both file_name and blob_name
                    source_info = {
                        "file_name": result['metadata']['source'],
                        "blob_name": result['metadata'].get('blob_name', result['metadata']['source'])
                    }
                    sources.append(source_info)
            
            current_context = '\n\n'.join(context_parts) if context_parts else ""
            
            # Build messages for ChatGPT
            messages = [
                {
                    "role": "system",
                    "content": "You are a document-based assistant that ONLY answers questions using the provided document context. "
                              "IMPORTANT RULES:\n"
                              "1. You must ONLY use information from the provided document context\n"
                              "2. NEVER use your own knowledge or training data\n"
                              "3. If the context doesn't contain enough information to answer the question, clearly state that the information is not available in the provided documents\n"
                              "4. Always cite which document(s) your answer comes from\n"
                              "5. If no context is provided, inform the user that no relevant documents were found\n"
                              "6. Be precise and stick strictly to what is written in the documents"
                }
            ]
            
            # Add conversation history if available
            if conversation_messages:
                messages.extend(conversation_messages)
            
            # Add current query with retrieved context
            if current_context:
                user_message_content = f"Question: {query}\n\nDocument Context:\n{current_context}\n\nPlease answer the question using ONLY the information provided in the document context above. Do not use any external knowledge."
            else:
                user_message_content = f"Question: {query}\n\nNo relevant document context was found for this question. Please inform the user that the information is not available in the provided documents."
            
            messages.append({
                "role": "user",
                "content": user_message_content
            })
            
            # Get response from ChatGPT
            answer = self.openai_client.chat_completion(messages)
            
            logger.info("Successfully generated RAG response with conversation history")
            
            return {
                "query": query,
                "answer": answer,
                "sources": sources,
                "context_used": current_context[:500] + "..." if len(current_context) > 500 else current_context,
                "retrieved_documents": len(search_results['results']) if search_results['results'] else 0,
                "full_context": current_context  # Include full context for saving to history
            }
            
        except Exception as e:
            logger.error(f"Error performing RAG query: {str(e)}")
            raise

    def perform_rag_query_stream(self, collection_name: str, query: str, n_results: int = 3, 
                                conversation_messages: Optional[List[Dict[str, str]]] = None) -> Iterator[Dict[str, Any]]:
        """
        Perform streaming RAG (Retrieval-Augmented Generation) query with conversation history.
        
        Args:
            collection_name: Name of the collection to search
            query: User's question
            n_results: Number of documents to retrieve for context
            conversation_messages: Previous conversation messages for context
            
        Yields:
            Dictionary chunks with streaming response data
        """
        try:
            logger.info(f"Performing streaming RAG query on collection {collection_name}")
            
            # Retrieve relevant documents for current query
            search_results = self.query_collection(collection_name, query, n_results)
            
            # Prepare context from search results
            context_parts = []
            sources = []
            
            if search_results['results']:
                for result in search_results['results']:
                    context_parts.append(result['document'])
                    # Create enhanced source information with both file_name and blob_name
                    source_info = {
                        "file_name": result['metadata']['source'],
                        "blob_name": result['metadata'].get('blob_name', result['metadata']['source'])
                    }
                    sources.append(source_info)
            
            current_context = '\n\n'.join(context_parts) if context_parts else ""
            
            # Yield initial metadata
            yield {
                "type": "metadata",
                "query": query,
                "sources": sources,
                "retrieved_documents": len(search_results['results']) if search_results['results'] else 0,
                "context_used": current_context[:500] + "..." if len(current_context) > 500 else current_context
            }
            
            # Build messages for ChatGPT
            messages = [
                {
                    "role": "system",
                    "content": "You are a document-based assistant that ONLY answers questions using the provided document context. "
                              "IMPORTANT RULES:\n"
                              "1. You must ONLY use information from the provided document context\n"
                              "2. NEVER use your own knowledge or training data\n"
                              "3. If the context doesn't contain enough information to answer the question, clearly state that the information is not available in the provided documents\n"
                              "4. Always cite which document(s) your answer comes from\n"
                              "5. If no context is provided, inform the user that no relevant documents were found\n"
                              "6. Be precise and stick strictly to what is written in the documents"
                }
            ]
            
            # Add conversation history if available
            if conversation_messages:
                messages.extend(conversation_messages)
            
            # Add current query with retrieved context
            if current_context:
                user_message_content = f"Question: {query}\n\nDocument Context:\n{current_context}\n\nPlease answer the question using ONLY the information provided in the document context above. Do not use any external knowledge."
            else:
                user_message_content = f"Question: {query}\n\nNo relevant document context was found for this question. Please inform the user that the information is not available in the provided documents."
            
            messages.append({
                "role": "user",
                "content": user_message_content
            })
            
            # Stream response from ChatGPT
            full_answer = ""
            for chunk in self.openai_client.chat_completion_stream(messages):
                full_answer += chunk
                yield {
                    "type": "content",
                    "chunk": chunk
                }
            
            # Yield final summary with complete answer and context
            yield {
                "type": "final",
                "query": query,
                "answer": full_answer,
                "sources": sources,
                "retrieved_documents": len(search_results['results']) if search_results['results'] else 0,
                "full_context": current_context  # Include full context for saving to history
            }
            
            logger.info("Successfully completed streaming RAG response")
            
        except Exception as e:
            logger.error(f"Error performing streaming RAG query: {str(e)}")
            yield {
                "type": "error", 
                "error": str(e)
            }

    def cleanup_orphaned_collections(self) -> Dict[str, Any]:
        """
        Clean up orphaned collection directories that are no longer tracked by ChromaDB.
        This can happen when collection deletion doesn't fully clean up the filesystem.
        
        Returns:
            Dictionary with cleanup results
        """
        try:
            import shutil
            
            # Get active collection IDs
            collections = self.chroma_client.list_collections()
            active_ids = {col.id for col in collections}
            
            logger.info(f"Found {len(collections)} active collections")
            
            # Check ChromaDB directory
            chroma_path = os.getenv("CHROMA_DB_PATH", "chroma_db")
            if not os.path.exists(chroma_path):
                return {
                    "status": "success",
                    "active_collections": len(collections),
                    "orphaned_cleaned": 0,
                    "message": "ChromaDB directory not found"
                }
            
            # Find and clean orphaned directories
            cleaned_count = 0
            orphaned_dirs = []
            
            for item in os.listdir(chroma_path):
                item_path = os.path.join(chroma_path, item)
                if os.path.isdir(item_path) and len(item) == 36:  # UUID length
                    if item not in active_ids:
                        try:
                            shutil.rmtree(item_path)
                            logger.info(f"Removed orphaned directory: {item}")
                            orphaned_dirs.append(item)
                            cleaned_count += 1
                        except Exception as e:
                            logger.warning(f"Failed to remove orphaned directory {item}: {e}")
            
            logger.info(f"Cleaned up {cleaned_count} orphaned collection directories")
            
            return {
                "status": "success",
                "active_collections": len(collections),
                "orphaned_cleaned": cleaned_count,
                "orphaned_directories": orphaned_dirs,
                "message": f"Successfully cleaned up {cleaned_count} orphaned directories"
            }
            
        except Exception as e:
            logger.error(f"Error during orphaned collection cleanup: {str(e)}")
            return {
                "status": "error",
                "error": str(e),
                "message": "Failed to clean up orphaned collections"
            }
