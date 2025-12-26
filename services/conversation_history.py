import os
import json
import logging
from typing import List, Dict, Any, Optional
from datetime import datetime
import sqlite3
from contextlib import contextmanager

logger = logging.getLogger(__name__)

class ConversationHistory:
    """
    Service for managing conversation history per collection per user and tenant.
    Stores conversation history in SQLite database with proper isolation by tenant, user, and collection.
    """
    
    def __init__(self, db_path: str = None):
        self.db_path = db_path or os.getenv("CONVERSATION_DB_PATH", "conversation_history.db")
        self.max_history_length = int(os.getenv("MAX_CONVERSATION_HISTORY", "10"))
        self._init_database()
    
    def _init_database(self):
        """Initialize the SQLite database with required tables."""
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                
                # Create conversations table
                cursor.execute("""
                    CREATE TABLE IF NOT EXISTS conversations (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        tenant_id TEXT NOT NULL,
                        user_id TEXT NOT NULL,
                        collection_name TEXT NOT NULL,
                        role TEXT NOT NULL,
                        content TEXT NOT NULL,
                        timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
                        session_id TEXT,
                        metadata TEXT
                    )
                """)
                
                # Check if collection_name column exists, add if missing (for backward compatibility)
                try:
                    cursor.execute("SELECT collection_name FROM conversations LIMIT 1")
                    collection_column_exists = True
                except sqlite3.OperationalError:
                    # Column doesn't exist, add it
                    cursor.execute("ALTER TABLE conversations ADD COLUMN collection_name TEXT DEFAULT 'default'")
                    logger.info("Added collection_name column to existing conversations table")
                    collection_column_exists = False
                
                # Create index for efficient queries (only if column exists)
                if collection_column_exists or True:  # Always try to create index after ensuring column exists
                    try:
                        cursor.execute("""
                            CREATE INDEX IF NOT EXISTS idx_tenant_user_collection_timestamp 
                            ON conversations(tenant_id, user_id, collection_name, timestamp)
                        """)
                    except sqlite3.OperationalError as e:
                        logger.warning(f"Could not create collection index: {e}")
                        # Fallback to old index
                        cursor.execute("""
                            CREATE INDEX IF NOT EXISTS idx_tenant_user_timestamp 
                            ON conversations(tenant_id, user_id, timestamp)
                        """)
                
                conn.commit()
                logger.info(f"Conversation history database initialized at: {self.db_path}")
                
        except Exception as e:
            logger.error(f"Error initializing conversation database: {str(e)}")
            raise
    
    @contextmanager
    def _get_connection(self):
        """Get database connection with proper resource management."""
        conn = None
        try:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row  # Enable column access by name
            yield conn
        except Exception as e:
            if conn:
                conn.rollback()
            logger.error(f"Database connection error: {str(e)}")
            raise
        finally:
            if conn:
                conn.close()
    
    def add_message(self, tenant_id: str, user_id: str, collection_name: str, role: str, content: str, 
                   session_id: str = None, metadata: Dict[str, Any] = None) -> bool:
        """
        Add a message to the conversation history.
        
        Args:
            tenant_id: Tenant identifier
            user_id: User identifier
            collection_name: Collection identifier for scoping conversations
            role: Message role ('user', 'assistant', 'system')
            content: Message content
            session_id: Optional session identifier
            metadata: Optional metadata as dictionary
            
        Returns:
            True if message was added successfully
        """
        try:
            if not tenant_id or not user_id or not collection_name or not role or not content:
                raise ValueError("tenant_id, user_id, collection_name, role, and content are required")
            
            metadata_json = json.dumps(metadata) if metadata else None
            
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    INSERT INTO conversations (tenant_id, user_id, collection_name, role, content, session_id, metadata)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                """, (tenant_id, user_id, collection_name, role, content, session_id, metadata_json))
                
                conn.commit()
                
                # Clean up old messages if history is too long
                self._cleanup_old_messages(conn, tenant_id, user_id)
                
                logger.info(f"Added message to conversation history: {tenant_id}/{user_id}")
                return True
                
        except Exception as e:
            logger.error(f"Error adding message to conversation history: {str(e)}")
            return False
    
    def _cleanup_old_messages(self, conn: sqlite3.Connection, tenant_id: str, user_id: str):
        """Remove old messages if conversation history exceeds max length."""
        try:
            cursor = conn.cursor()
            
            # Count current messages for this user
            cursor.execute("""
                SELECT COUNT(*) FROM conversations 
                WHERE tenant_id = ? AND user_id = ?
            """, (tenant_id, user_id))
            
            count = cursor.fetchone()[0]
            
            if count > self.max_history_length:
                # Keep only the most recent messages
                messages_to_delete = count - self.max_history_length
                
                cursor.execute("""
                    DELETE FROM conversations 
                    WHERE tenant_id = ? AND user_id = ? 
                    AND id IN (
                        SELECT id FROM conversations 
                        WHERE tenant_id = ? AND user_id = ?
                        ORDER BY timestamp ASC 
                        LIMIT ?
                    )
                """, (tenant_id, user_id, tenant_id, user_id, messages_to_delete))
                
                logger.info(f"Cleaned up {messages_to_delete} old messages for {tenant_id}/{user_id}")
                
        except Exception as e:
            logger.error(f"Error cleaning up old messages: {str(e)}")
    
    def get_conversation_history(self, tenant_id: str, user_id: str, collection_name: str,
                               limit: int = None) -> List[Dict[str, Any]]:
        """
        Get conversation history for a specific user, tenant, and collection.
        
        Args:
            tenant_id: Tenant identifier
            user_id: User identifier
            collection_name: Collection identifier for scoping conversations
            limit: Maximum number of messages to return (defaults to max_history_length)
            
        Returns:
            List of conversation messages in chronological order
        """
        try:
            if not tenant_id or not user_id or not collection_name:
                raise ValueError("tenant_id, user_id, and collection_name are required")
            
            limit = limit or self.max_history_length
            
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    SELECT role, content, timestamp, session_id, metadata
                    FROM conversations 
                    WHERE tenant_id = ? AND user_id = ? AND collection_name = ?
                    ORDER BY timestamp ASC
                    LIMIT ?
                """, (tenant_id, user_id, collection_name, limit))
                
                rows = cursor.fetchall()
                
                messages = []
                for row in rows:
                    metadata = json.loads(row['metadata']) if row['metadata'] else {}
                    messages.append({
                        "role": row['role'],
                        "content": row['content'],
                        "timestamp": row['timestamp'],
                        "session_id": row['session_id'],
                        "metadata": metadata
                    })
                
                logger.info(f"Retrieved {len(messages)} messages for {tenant_id}/{user_id}")
                return messages
                
        except Exception as e:
            logger.error(f"Error retrieving conversation history: {str(e)}")
            return []
    
    def get_messages_for_chat(self, tenant_id: str, user_id: str, collection_name: str) -> List[Dict[str, str]]:
        """
        Get conversation history formatted for Azure OpenAI chat API.
        
        Args:
            tenant_id: Tenant identifier
            user_id: User identifier
            collection_name: Collection identifier for scoping conversations
            
        Returns:
            List of messages formatted for chat API (with 'role' and 'content' keys)
        """
        try:
            history = self.get_conversation_history(tenant_id, user_id, collection_name)
            
            # Format for Azure OpenAI chat API
            chat_messages = []
            for msg in history:
                chat_messages.append({
                    "role": msg["role"],
                    "content": msg["content"]
                })
            
            return chat_messages
            
        except Exception as e:
            logger.error(f"Error formatting messages for chat: {str(e)}")
            return []
    
    def clear_conversation(
        self, tenant_id: str, user_id: str, collection_name: Optional[str] = None
    ) -> bool:
        """
        Clear conversation history for a specific user and tenant, optionally scoped to a collection.
        
        Args:
            tenant_id: Tenant identifier
            user_id: User identifier
            collection_name: Optional collection identifier. If provided, only clears that collection's history
            
        Returns:
            True if conversation was cleared successfully
        """
        try:
            if not tenant_id or not user_id:
                raise ValueError("tenant_id and user_id are required")
            
            with self._get_connection() as conn:
                cursor = conn.cursor()
                
                if collection_name:
                    # Clear only for specific collection
                    cursor.execute("""
                        DELETE FROM conversations 
                        WHERE tenant_id = ? AND user_id = ? AND collection_name = ?
                    """, (tenant_id, user_id, collection_name))
                    scope = f"{tenant_id}/{user_id}/{collection_name}"
                else:
                    # Clear for all collections for this user
                    cursor.execute("""
                        DELETE FROM conversations 
                        WHERE tenant_id = ? AND user_id = ?
                    """, (tenant_id, user_id))
                    scope = f"{tenant_id}/{user_id} (all collections)"
                
                deleted_count = cursor.rowcount
                conn.commit()
                
                logger.info(f"Cleared {deleted_count} messages for {scope}")
                return True
                
        except Exception as e:
            logger.error(f"Error clearing conversation: {str(e)}")
            return False

    def clear_collection_history(
        self, collection_name: str, tenant_id: Optional[str] = None
    ) -> int:
        """Clear all messages for a collection, optionally limited to a tenant."""
        try:
            if not collection_name:
                raise ValueError("collection_name is required")

            with self._get_connection() as conn:
                cursor = conn.cursor()

                if tenant_id:
                    cursor.execute(
                        "DELETE FROM conversations WHERE collection_name = ? AND tenant_id = ?",
                        (collection_name, tenant_id),
                    )
                    scope = f"collection={collection_name}, tenant={tenant_id}"
                else:
                    cursor.execute(
                        "DELETE FROM conversations WHERE collection_name = ?",
                        (collection_name,),
                    )
                    scope = f"collection={collection_name}"

                deleted = cursor.rowcount
                conn.commit()
                logger.info("Cleared %d messages for %s", deleted, scope)
                return deleted

        except Exception as e:
            logger.error("Error clearing collection history: %s", e)
            return 0
    
    def get_conversation_stats(
        self,
        tenant_id: Optional[str] = None,
        user_id: Optional[str] = None,
        collection_name: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Get statistics about conversation history.
        
        Args:
            tenant_id: Optional tenant filter
            user_id: Optional user filter
            collection_name: Optional collection filter
            
        Returns:
            Dictionary with conversation statistics
        """
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                
                # Build query based on filters
                where_clause = "WHERE 1=1"
                params = []
                
                if tenant_id:
                    where_clause += " AND tenant_id = ?"
                    params.append(tenant_id)
                
                if user_id:
                    where_clause += " AND user_id = ?"
                    params.append(user_id)
                
                if collection_name:
                    where_clause += " AND collection_name = ?"
                    params.append(collection_name)
                
                # Get total messages
                cursor.execute(f"SELECT COUNT(*) FROM conversations {where_clause}", params)
                total_messages = cursor.fetchone()[0]
                
                # Get unique users
                cursor.execute(f"""
                    SELECT COUNT(DISTINCT tenant_id || '/' || user_id) 
                    FROM conversations {where_clause}
                """, params)
                unique_users = cursor.fetchone()[0]
                
                # Get unique collections
                cursor.execute(f"""
                    SELECT COUNT(DISTINCT collection_name) 
                    FROM conversations {where_clause}
                """, params)
                unique_collections = cursor.fetchone()[0]
                
                # Get messages by role
                cursor.execute(f"""
                    SELECT role, COUNT(*) as count 
                    FROM conversations {where_clause}
                    GROUP BY role
                """, params)
                
                messages_by_role = {row[0]: row[1] for row in cursor.fetchall()}
                
                return {
                    "total_messages": total_messages,
                    "unique_users": unique_users,
                    "unique_collections": unique_collections,
                    "messages_by_role": messages_by_role,
                    "max_history_length": self.max_history_length
                }
                
        except Exception as e:
            logger.error(f"Error getting conversation stats: {str(e)}")
            return {}

    def get_all_collections_for_user(self, tenant_id: str, user_id: str) -> List[str]:
        """
        Get all collection names that have conversation history for a specific user.
        
        Args:
            tenant_id: Tenant identifier
            user_id: User identifier
            
        Returns:
            List of collection names
        """
        try:
            if not tenant_id or not user_id:
                raise ValueError("tenant_id and user_id are required")
            
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    SELECT DISTINCT collection_name 
                    FROM conversations 
                    WHERE tenant_id = ? AND user_id = ?
                    ORDER BY collection_name
                """, (tenant_id, user_id))
                
                collections = [row[0] for row in cursor.fetchall()]
                return collections
                
        except Exception as e:
            logger.error(f"Error getting collections for user: {str(e)}")
            return []
