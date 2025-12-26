import os
from typing import List, Optional
from azure.storage.blob import BlobServiceClient
from dotenv import load_dotenv
from services.indexing_log_stream import get_job_context_logger

logger = get_job_context_logger(__name__)
"""
1->what is concurency
Concurrency is the ability of a system to handle multiple tasks at the same time by overlapping their execution.
2->what is blob storage 
Concurrency allows efficient handling of multiple operations without waiting for each one to finish completely.
3->why chunk size is here
Blob Storage is a cloud-based object storage service used to store unstructured data such as files, images, videos, and PDFs.
"""
class BlobStorageClient:
    def __init__(self):
        load_dotenv()
        connection_string = os.getenv("AZURE_BLOB_CONNECTION_STRING")
        if not connection_string:
            raise ValueError("AZURE_BLOB_CONNECTION_STRING not found in environment variables.")
        self.max_download_concurrency = int(os.getenv("BLOB_DOWNLOAD_MAX_CONCURRENCY", "4"))
        # Default chunk size = 1 MiB to keep memory bounded while streaming
        self.download_chunk_size = int(os.getenv("BLOB_DOWNLOAD_CHUNK_SIZE", str(1024 * 1024)))
        self.client = BlobServiceClient.from_connection_string(
            connection_string,
            max_chunk_get_size=self.download_chunk_size,
        )
        # Azure SDK manages chunking internally when max_chunk_get_size is supplied
        logger.info(
            "Initialized BlobStorageClient with chunk_size=%d max_concurrency=%d",
            self.download_chunk_size,
            self.max_download_concurrency,
        )

    def list_blobs(self, container_name: str, collection_name: str) -> List[str]:
        logger.info(
            "Listing blobs for container=%s prefix=%s",
            container_name,
            collection_name,
        )
        container_client = self.client.get_container_client(container_name)
        blobs = [blob.name for blob in container_client.list_blobs(name_starts_with=f"{collection_name}/")]
        logger.info("Found %d blobs for container=%s prefix=%s", len(blobs), container_name, collection_name)
        return blobs

    def download_blob(
        self,
        container_name: str,
        blob_name: str,
        download_path: str,
        *,
        max_concurrency: Optional[int] = None,
    ) -> str:
        """Download a blob by streaming chunks to disk with optional parallelism."""
        container_client = self.client.get_container_client(container_name)
        blob_client = container_client.get_blob_client(blob_name)
        concurrency = max_concurrency or self.max_download_concurrency

        logger.info(
            "Downloading blob %s/%s to %s with concurrency=%d",
            container_name,
            blob_name,
            download_path,
            concurrency,
        )

        downloader = blob_client.download_blob(
            max_concurrency=max(1, concurrency),
        )
        with open(download_path, "wb") as file_handle:
            for chunk in downloader.chunks():
                file_handle.write(chunk)

        logger.info("Completed download of blob %s/%s", container_name, blob_name)

        return download_path
