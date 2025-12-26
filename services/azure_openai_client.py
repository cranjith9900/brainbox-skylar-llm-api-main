import os
from typing import List, Dict, Union, Any, Iterator
from openai import AzureOpenAI
from openai.types.chat import ChatCompletionMessageParam
from dotenv import load_dotenv
from services.indexing_log_stream import get_job_context_logger

logger = get_job_context_logger(__name__)

class AzureOpenAIClient:
    def __init__(self):
        load_dotenv()
        endpoint = os.getenv("AZURE_OPENAI_ENDPOINT")
        api_key = os.getenv("AZURE_OPENAI_API_KEY")
        
        # Get chat API version (we only need chat client now)
        self.chat_api_version = os.getenv("AZURE_OPENAI_CHAT_API_VERSION", "2024-10-21")
        
        if not endpoint or not api_key:
            raise ValueError("AZURE_OPENAI_ENDPOINT and AZURE_OPENAI_API_KEY must be set in the environment.")
        
        # Create chat client (embeddings are handled by ChromaDB)
        self.chat_client = AzureOpenAI(
            api_key=api_key,
            api_version=self.chat_api_version,
            azure_endpoint=endpoint
        )
        
        # Model deployment name for chat
        self.chat_model = os.getenv("AZURE_OPENAI_CHAT_MODEL", "gpt-4.1")

    def chat_completion(self, messages: List[Dict[str, str]], max_tokens: int = 1000, temperature: float = 0.3) -> str:
        """
        Generate chat completion using Azure OpenAI.
        
        Args:
            messages: List of message dictionaries with 'role' and 'content'
            max_tokens: Maximum number of tokens to generate
            temperature: Sampling temperature (0.0 to 1.0)
            
        Returns:
            Generated response text
        """
        try:
            logger.info(f"Creating chat completion with {len(messages)} messages")
            # Convert messages to the expected format
            formatted_messages = [{"role": msg["role"], "content": msg["content"]} for msg in messages]
            response = self.chat_client.chat.completions.create(
                model=self.chat_model,
                messages=formatted_messages,  # type: ignore
                max_tokens=max_tokens,
                temperature=temperature
            )
            content = response.choices[0].message.content
            logger.info("Successfully generated chat completion")
            return content or ""
        except Exception as e:
            logger.error(f"Error creating chat completion: {str(e)}")
            raise

    def chat_completion_stream(self, messages: List[Dict[str, str]], max_tokens: int = 1000, temperature: float = 0.3) -> Iterator[str]:
        """
        Generate streaming chat completion using Azure OpenAI.
        
        Args:
            messages: List of message dictionaries with 'role' and 'content'
            max_tokens: Maximum number of tokens to generate
            temperature: Sampling temperature (0.0 to 1.0)
            
        Yields:
            Generated response text chunks
        """
        try:
            logger.info(f"Creating streaming chat completion with {len(messages)} messages")
            # Convert messages to the expected format
            formatted_messages = [{"role": msg["role"], "content": msg["content"]} for msg in messages]
            
            response = self.chat_client.chat.completions.create(
                model=self.chat_model,
                messages=formatted_messages,  # type: ignore
                max_tokens=max_tokens,
                temperature=temperature,
                stream=True
            )
            
            logger.info("Started streaming chat completion")
            for chunk in response:
                if chunk.choices and len(chunk.choices) > 0:
                    delta = chunk.choices[0].delta
                    if delta.content:
                        yield delta.content
                        
            logger.info("Completed streaming chat completion")
            
        except Exception as e:
            logger.error(f"Error creating streaming chat completion: {str(e)}")
            raise

    def rag_query(self, query: str, context: str, max_tokens: int = 1000) -> str:
        """
        Perform RAG (Retrieval-Augmented Generation) query with provided context.
        
        Args:
            query: User's question
            context: Retrieved relevant context from vector database
            max_tokens: Maximum number of tokens to generate
            
        Returns:
            Generated answer based on the context
        """
        messages = [
            {
                "role": "system",
                "content": "You are a helpful assistant that answers questions based on the provided context. "
                          "If the context doesn't contain relevant information to answer the question, "
                          "please say so clearly. Always base your answers on the provided context."
            },
            {
                "role": "user",
                "content": f"Context:\n{context}\n\nQuestion: {query}\n\nPlease answer the question based on the provided context."
            }
        ]
        
        return self.chat_completion(messages, max_tokens=max_tokens, temperature=0.1)
