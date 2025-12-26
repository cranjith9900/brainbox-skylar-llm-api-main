# Brainbox LLM API

A powerful RAG (Retrieval-Augmented Generation) API built with FastAPI, Azure OpenAI, and ChromaDB. This API provides document processing, vector embedding storage, conversation history management, and intelligent querying capabilities with both regular and streaming responses.

## 🚀 Features

- **Document Processing**: Upload and process PDF documents from Azure Blob Storage with container-specific folder organization
- **Batch Processing**: Optimized batch processing for handling thousands of documents efficiently
- **Vector Embeddings**: Generate embeddings using Azure OpenAI's text-embedding-3-small model
- **RAG Queries**: Intelligent document-based question answering with conversation history
- **Streaming Responses**: Real-time streaming responses from Azure OpenAI
- **Conversation History**: User and tenant-isolated conversation management
- **Crash-safe Deletion**: Dedicated endpoint with resumable jobs for safely clearing collections
- **Multi-tenant Support**: Isolated data and conversations per tenant/user
- **Automatic Cleanup**: Container-specific temporary folders for organized processing

## 📋 Prerequisites

- Python 3.8+
- Azure OpenAI service
- Azure Blob Storage account
- Environment variables configured

## 🛠️ Setup Instructions

### 1. Create Python Environment

```bash
# Create virtual environment
python -m venv venv

# Activate environment
# On macOS/Linux:
source venv/bin/activate
# On Windows:
venv\Scripts\activate
```

### 2. Install Dependencies

```bash
pip install -r requirements.txt
```

### 3. Environment Configuration

Create a `.env` file in the project root with the following variables:

```env
# Azure OpenAI Configuration
AZURE_OPENAI_ENDPOINT=https://your-openai-resource.openai.azure.com/
AZURE_OPENAI_API_KEY=your-api-key-here
AZURE_OPENAI_CHAT_API_VERSION=2024-10-21
AZURE_OPENAI_EMBEDDING_API_VERSION=2024-12-01-preview
AZURE_OPENAI_CHAT_MODEL=gpt-4.1
AZURE_OPENAI_EMBEDDING_MODEL=text-embedding-3-small

# Azure Blob Storage Configuration
AZURE_BLOB_CONNECTION_STRING=your-storage-connection-string
AZURE_STORAGE_ACCOUNT_NAME=your-storage-account
AZURE_STORAGE_ACCOUNT_KEY=your-storage-key
MAX_PARALLEL_BLOB_DOWNLOADS=4           # Worker threads fetching blobs concurrently
BLOB_DOWNLOAD_MAX_CONCURRENCY=4         # Parallel connections used per blob download
BLOB_DOWNLOAD_CHUNK_SIZE=1048576        # Chunk size (bytes) written to disk per iteration

# Database and Storage Paths
CHROMA_DB_PATH=chroma_db
LOCAL_DOCS_FOLDER=docs
CONVERSATION_DB_PATH=conversation_history.db

# Processing Configuration
CHUNK_SIZE=1000
CHUNK_OVERLAP=200
CONVERSATION_HISTORY_LIMIT=10
COLLECTION_DELETION_DB_PATH=collection_deletions.db   # Tracks delete jobs across restarts
```

### 4. Start the Application

```bash
# Development server
uvicorn main:app --reload --host 0.0.0.0 --port 8000

# Production server
uvicorn main:app --host 0.0.0.0 --port 8000 --workers 4
```

The API will be available at: `http://localhost:8000`

Interactive API documentation: `http://localhost:8000/docs`

## 📚 API Endpoints

### 1. Health Check

**GET** `/health`

Check if the service is running.

**Request:**

```bash
curl -X GET "http://localhost:8000/health"
```

**Response:**

```json
{
  "status": "healthy",
  "service": "brainbox-llm-api"
}
```

---

### 2. Upload and Process Documents

**POST** `/data`

Upload PDF documents from Azure Blob Storage and process them into vector embeddings.

**Request Body:**

```json
{
  "collection_name": "my_documents",
  "collection_id": "my_documents_2024_11_20",
  "container_name": "pdf-container",
  "tenant_id": "company_123",
  "user_id": "user_456"
}
```

**Request Example:**

```bash
curl -X POST "http://localhost:8000/data" \
  -H "Content-Type: application/json" \
  -d '{
    "collection_name": "legal_docs",
    "collection_id": "legal_docs_v2",
    "container_name": "legal-pdfs",
    "tenant_id": "tenant_001",
    "user_id": "reviewer_42"
  }'
```

**Response:**

```json
{
  "collection_name": "legal_docs",
  "original_collection_name": "legal docs",
  "container_name": "legal-pdfs",
  "tenant_id": "tenant_001",
  "processing_mode": "SMART DEDUPLICATION",
  "total_blobs_found": 25,
  "pdf_files_processed": 23,
  "successful_files": 22,
  "failed_files": 1,
  "total_chunks_created": 456,
  "total_chunks_removed": 0,
  "container_folder_deleted": true
}
```

**Response Fields:**

- `collection_name`: Sanitized collection name used in ChromaDB
- `original_collection_name`: Original collection name provided by user
- `total_blobs_found`: Total number of blobs found in the container
- `pdf_files_processed`: Number of PDF files that were processed
- `successful_files`: Number of files processed successfully
- `failed_files`: Number of files that failed processing
- `total_chunks_created`: Total text chunks created from all documents
- `total_chunks_removed`: Total chunks removed during smart deduplication
- `processing_mode`: Currently always `SMART DEDUPLICATION`

**Parameters:**

- `collection_name`: Display name for the vector collection (automatically sanitized)
- `collection_id`: Stable identifier for the ChromaDB collection (used for all lookups)
- `container_name`: Azure Blob Storage container name
- `tenant_id`: Unique identifier for data isolation
- `user_id`: Used for per-user status updates and conversation scopes
- `job_run_id` (optional): Idempotency helper to correlate status updates for long-running jobs

**Collection Name Sanitization:**
Collection names are automatically sanitized to meet ChromaDB requirements:

- Spaces are replaced with underscores
- Invalid characters are removed
- Names must be 3-512 characters long
- Must start and end with alphanumeric characters
- Can only contain: `a-z`, `A-Z`, `0-9`, `.`, `_`, `-`

**Examples:**

- `"Document Search"` → `"Document_Search"`
- `"HR Policies & Guidelines"` → `"HR_Policies_Guidelines"`
- `"my-collection-name"` → `"my-collection-name"` (already valid)

---

### 3. Delete Collections

**POST** `/collections/delete`

Safely delete an existing collection. The API writes to a SQLite tracker so deletions resume automatically if the server crashes mid-operation.

**Request Body:**

```json
{
  "collection_id": "legal_docs_v1",
  "collection_name": "Legal Docs",
  "tenant_id": "tenant_001",
  "user_id": "ops_user",
  "container_name": "legal-pdfs",
  "reason": "remove outdated data"
}
```

**Response:**

```json
{
  "job_id": "5f8dc538-8e5e-49a6-a1a1-a5f594ef5b65",
  "status": "completed",
  "collection_id": "legal_docs_v1",
  "actions": [
    { "action": "delete_chromadb_collection", "status": "success" },
    {
      "action": "delete_cached_documents",
      "status": "success",
      "detail": "Removed docs/legal-pdfs/legal_docs_v1"
    },
    {
      "action": "clear_conversation_history",
      "status": "success",
      "detail": "Removed 0 messages"
    }
  ]
}
```

Use the returned `job_id` to audit progress. Any job left in `pending` or `in_progress` will be resumed automatically during the next startup.

---

### 4. Query Documents (Standard)

**POST** `/query`

Perform RAG query with conversation history and get a complete response.

**Request Body:**

```json
{
  "collection_name": "my_documents",
  "query": "What are the main terms of the contract?",
  "user_id": "user_456",
  "tenant_id": "company_123",
  "max_results": 5
}
```

**Request Example:**

```bash
curl -X POST "http://localhost:8000/query" \
  -H "Content-Type: application/json" \
  -d '{
    "collection_name": "legal_docs",
    "query": "What is the termination clause?",
    "user_id": "john_doe",
    "tenant_id": "tenant_001",
    "max_results": 3
  }'
```

**Response:**

```json
{
  "query": "What is the termination clause?",
  "answer": "According to the contract documents, the termination clause states that either party may terminate this agreement with 30 days written notice...",
  "sources": ["contract1.pdf", "policy2.pdf"],
  "retrieved_documents": 3,
  "conversation_length": 4
}
```

**Special Keywords:**

- Send `"new"` as query to clear conversation history and start fresh

---

### 5. Query Documents (Streaming)

**POST** `/query/stream`

Perform RAG query with real-time streaming responses using Server-Sent Events.

**Request Body:** (Same as standard query)

```json
{
  "collection_name": "my_documents",
  "query": "Explain the payment terms",
  "user_id": "user_456",
  "tenant_id": "company_123",
  "max_results": 3
}
```

**Request Example:**

```bash
curl -X POST "http://localhost:8000/query/stream" \
  -H "Content-Type: application/json" \
  -H "Accept: text/event-stream" \
  -d '{
    "collection_name": "legal_docs",
    "query": "What are the payment terms?",
    "user_id": "jane_doe",
    "tenant_id": "tenant_001",
    "max_results": 3
  }'
```

**Response Format:** (Server-Sent Events)

```
data: {"type": "metadata", "sources": ["contract1.pdf"], "retrieved_documents": 2, "context_used": "Payment terms section..."}

data: {"type": "content", "chunk": "The payment"}

data: {"type": "content", "chunk": " terms specify that"}

data: {"type": "content", "chunk": " invoices must be paid within 30 days..."}

data: {"type": "final", "query": "What are the payment terms?", "answer": "The payment terms specify that invoices must be paid within 30 days...", "sources": ["contract1.pdf"], "retrieved_documents": 2, "conversation_length": 6}
```

**Stream Types:**

- `metadata`: Initial context and sources information
- `content`: Streaming text chunks from Azure OpenAI
- `final`: Complete response summary
- `error`: Error information

---

### 6. Clear Conversation History

**POST** `/clear-history`

Clear conversation history for a specific user and tenant.

**Request Body:**

```json
{
  "user_id": "user_456",
  "tenant_id": "company_123"
}
```

**Request Example:**

```bash
curl -X POST "http://localhost:8000/clear-history" \
  -H "Content-Type: application/json" \
  -d '{
    "user_id": "john_doe",
    "tenant_id": "tenant_001"
  }'
```

**Response:**

```json
{
  "message": "Conversation history cleared for user tenant_001/john_doe",
  "status": "success"
}
```

---

### 7. Get Conversation History

**GET** `/conversation-history/{tenant_id}/{user_id}`

Retrieve conversation history for a specific user and tenant.

**Request Example:**

```bash
curl -X GET "http://localhost:8000/conversation-history/tenant_001/john_doe?limit=20"
```

**Response:**

```json
{
  "tenant_id": "tenant_001",
  "user_id": "john_doe",
  "messages": [
    {
      "id": 1,
      "role": "user",
      "content": "What is the termination clause?",
      "timestamp": "2025-07-06T10:30:00Z",
      "metadata": { "collection_name": "legal_docs" }
    },
    {
      "id": 2,
      "role": "assistant",
      "content": "The termination clause states...",
      "timestamp": "2025-07-06T10:30:15Z",
      "metadata": { "sources": ["contract1.pdf"], "retrieved_documents": 2 }
    }
  ],
  "total_messages": 2
}
```

**Query Parameters:**

- `limit`: Maximum number of messages to return (default: 10)

---

### 8. Get Conversation Statistics

**GET** `/conversation-stats`

Get conversation statistics, optionally filtered by tenant and/or user.

**Request Example:**

```bash
# All conversations
curl -X GET "http://localhost:8000/conversation-stats"

# Filtered by tenant
curl -X GET "http://localhost:8000/conversation-stats?tenant_id=tenant_001"

# Filtered by tenant and user
curl -X GET "http://localhost:8000/conversation-stats?tenant_id=tenant_001&user_id=john_doe"
```

**Response:**

```json
{
  "stats": {
    "total_conversations": 25,
    "total_messages": 150,
    "active_users": 8,
    "conversations_by_tenant": {
      "tenant_001": 15,
      "tenant_002": 10
    }
  },
  "filters": {
    "tenant_id": "tenant_001",
    "user_id": null
  }
}
```

---

### 9. List Collections

**GET** `/collections`

List all available vector collections in ChromaDB.

**Request Example:**

```bash
curl -X GET "http://localhost:8000/collections"
```

**Response:**

```json
{
  "collections": [
    {
      "name": "legal_docs",
      "document_count": 45
    },
    {
      "name": "hr_policies",
      "document_count": 23
    },
    {
      "name": "technical_manuals",
      "document_count": 67
    }
  ],
  "total_collections": 3
}
```

---

## 🔧 Configuration Options

### Document Processing

- `CHUNK_SIZE`: Size of text chunks for embedding (default: 1000)
- `CHUNK_OVERLAP`: Overlap between chunks (default: 200)
- `EMBEDDING_BATCH_SIZE`: Number of documents to process in each embedding batch (default: 20)

### Conversation History

- `CONVERSATION_HISTORY_LIMIT`: Max messages per conversation (default: 10)

### Azure OpenAI Models

- `AZURE_OPENAI_CHAT_MODEL`: Chat completion model (default: gpt-4.1)
- `AZURE_OPENAI_EMBEDDING_MODEL`: Embedding model (default: text-embedding-3-small)

## 🏗️ Architecture

```
┌─────────────────┐    ┌──────────────────┐    ┌─────────────────┐
│   Azure Blob    │    │   FastAPI App    │    │   Azure OpenAI  │
│    Storage      │◄──►│                  │◄──►│                 │
│                 │    │  - Document Proc │    │  - Embeddings   │
└─────────────────┘    │  - RAG Queries   │    │  - Chat Compl.  │
                       │  - Conversation  │    │  - Streaming    │
┌─────────────────┐    │    History       │    └─────────────────┘
│    ChromaDB     │◄──►│                  │
│  Vector Store   │    └──────────────────┘
└─────────────────┘
                       ┌──────────────────┐
                       │     SQLite       │
                       │ Conversation DB  │
                       └──────────────────┘
```

## 📁 File Organization

The API organizes temporary document storage using container-specific folders to prevent conflicts during concurrent processing:

```
docs/
├── container_1/           # Documents for container_1
│   ├── document1.pdf     # Downloaded temporarily
│   └── document2.pdf     # Downloaded temporarily
├── container_2/           # Documents for container_2
│   ├── report1.pdf       # Downloaded temporarily
│   └── report2.pdf       # Downloaded temporarily
└── ...                   # Other containers
```

**Processing Flow:**

1. Create container-specific folder: `docs/{container_name}/`
2. **Batch Download**: Download all PDF files to container folder simultaneously
3. **Batch Text Extraction**: Extract text from all documents
4. **Batch Chunking**: Create text chunks from all documents
5. **Batch Embeddings**: Generate embeddings in optimized batches
6. **Batch Storage**: Store all embeddings in ChromaDB efficiently
7. Delete individual files and remove container folder when complete

**Performance Optimizations:**

- **Parallel Downloads**: All files downloaded simultaneously
- **Batch Embeddings**: Process embeddings in configurable batch sizes (default: 20)
- **Memory Efficient**: Processes large document sets without memory issues
- **Fallback Safety**: Automatic fallback to individual processing if batch fails
- **Progress Tracking**: Detailed logging for monitoring large operations

This ensures:

- **Speed**: Significantly faster processing for large document sets (hundreds to thousands of files)
- **Isolation**: Multiple collections can be processed simultaneously
- **Organization**: Clear separation of documents by container
- **Cleanup**: Automatic removal of temporary files and folders
- **Reliability**: Robust error handling with fallback mechanisms
- **Consistency**: Predictable file paths for debugging

## 🔒 Security Features

- **Multi-tenant Isolation**: Data and conversations are isolated by tenant_id
- **User Isolation**: Conversations are further isolated by user_id
- **Environment Variables**: All secrets stored in environment variables
- **Input Validation**: Request validation using Pydantic models

## 📝 Usage Examples

### Python Client Example

```python
import requests
import json

# Upload documents
upload_data = {
    "collection_name": "my_docs",
  "collection_id": "my_docs_batch",
    "container_name": "documents",
    "tenant_id": "company_1",
  "user_id": "user1"
}

response = requests.post("http://localhost:8000/data", json=upload_data)
print(response.json())

# Query documents
query_data = {
    "collection_name": "my_docs",
    "query": "What is the main topic?",
    "user_id": "user1",
    "tenant_id": "company_1",
    "max_results": 3
}

response = requests.post("http://localhost:8000/query", json=query_data)
print(response.json())

# Streaming query
response = requests.post(
    "http://localhost:8000/query/stream",
    json=query_data,
    stream=True
)

for line in response.iter_lines(decode_unicode=True):
    if line.startswith("data: "):
        data = json.loads(line[6:])
        if data.get("type") == "content":
            print(data.get("chunk"), end="", flush=True)
```

### JavaScript Fetch Example

```javascript
// Query with streaming
const response = await fetch("http://localhost:8000/query/stream", {
  method: "POST",
  headers: {
    "Content-Type": "application/json",
    Accept: "text/event-stream",
  },
  body: JSON.stringify({
    collection_name: "my_docs",
    query: "Explain the main concepts",
    user_id: "user1",
    tenant_id: "company_1",
    max_results: 3,
  }),
});

const reader = response.body.getReader();
while (true) {
  const { done, value } = await reader.read();
  if (done) break;

  const text = new TextDecoder().decode(value);
  const lines = text.split("\n");

  for (const line of lines) {
    if (line.startsWith("data: ")) {
      const data = JSON.parse(line.slice(6));
      if (data.type === "content") {
        console.log(data.chunk);
      }
    }
  }
}
```

## 🐛 Troubleshooting

### Common Issues

1. **Azure OpenAI Connection Issues**

   - Verify `AZURE_OPENAI_ENDPOINT` and `AZURE_OPENAI_API_KEY`
   - Check API version compatibility

2. **Blob Storage Access Issues**

   - Verify `AZURE_STORAGE_CONNECTION_STRING`
   - Ensure container exists and has proper permissions

3. **ChromaDB Issues**

   - Check `CHROMA_DB_PATH` permissions
   - Ensure sufficient disk space

4. **Streaming Connection Issues**
   - Use appropriate headers (`Accept: text/event-stream`)
   - Handle connection timeouts properly

### Logs and Debugging

The application logs are configured at INFO level. Check the console output for detailed information about:

- Document processing status
- Query execution
- Error messages
- Performance metrics

## 📄 License

This project is proprietary software. All rights reserved.

## 🤝 Support

For support and questions, please contact the development team.
