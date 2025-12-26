#!/usr/bin/env python3
"""
Test script for the RAG API functionality.
This script demonstrates how to use the API endpoints.
"""

import requests
import json
import sys

BASE_URL = "http://localhost:8000"

def test_health():
    """Test the health endpoint"""
    try:
        response = requests.get(f"{BASE_URL}/health")
        print(f"Health Check: {response.status_code}")
        print(f"Response: {response.json()}")
        return response.status_code == 200
    except Exception as e:
        print(f"Health check failed: {e}")
        return False

def test_data_processing(collection_name: str, container_name: str, tenant_id: str):
    """Test document processing and embedding creation"""
    data = {
        "collection_name": collection_name,
        "collection_id": f"{collection_name}-id",
        "container_name": container_name,
        "tenant_id": tenant_id,
        "user_id": "test-user"
    }
    
    try:
        response = requests.post(f"{BASE_URL}/data", json=data)
        print(f"\nData Processing: {response.status_code}")
        result = response.json()
        print(f"Response: {json.dumps(result, indent=2)}")
        
        if response.status_code == 200:
            print(f"✅ Successfully processed {result.get('total_chunks_created', 0)} chunks")
            return True
        else:
            print(f"❌ Processing failed: {result.get('detail', 'Unknown error')}")
            return False
            
    except Exception as e:
        print(f"Data processing failed: {e}")
        return False

def test_collections():
    """Test listing collections"""
    try:
        response = requests.get(f"{BASE_URL}/collections")
        print(f"\nList Collections: {response.status_code}")
        result = response.json()
        print(f"Response: {json.dumps(result, indent=2)}")
        return response.status_code == 200
    except Exception as e:
        print(f"List collections failed: {e}")
        return False

def test_rag_query(collection_name: str, query: str):
    """Test RAG query functionality"""
    data = {
        "collection_name": collection_name,
        "query": query,
        "max_results": 3
    }
    
    try:
        response = requests.post(f"{BASE_URL}/query", json=data)
        print(f"\nRAG Query: {response.status_code}")
        result = response.json()
        print(f"Response: {json.dumps(result, indent=2)}")
        
        if response.status_code == 200:
            print(f"✅ Query successful")
            print(f"Answer: {result.get('answer', 'No answer')}")
            print(f"Sources: {result.get('sources', [])}")
            return True
        else:
            print(f"❌ Query failed: {result.get('detail', 'Unknown error')}")
            return False
            
    except Exception as e:
        print(f"RAG query failed: {e}")
        return False

def main():
    """Main test function"""
    print("🧪 Testing Brainbox LLM API")
    print("=" * 50)
    
    # Test health
    if not test_health():
        print("❌ API is not healthy. Make sure the server is running.")
        sys.exit(1)
    
    # Test collections
    test_collections()
    
    # Example usage - update these values for your testing
    collection_name = "demo"
    container_name = "skylar-docs"
    tenant_id = "ranjith-dev"
    
    print(f"\n📝 Testing with:")
    print(f"Collection: {collection_name}")
    print(f"Container: {container_name}")
    print(f"Tenant: {tenant_id}")
    
    # Test data processing (uncomment when you have documents)
    # if test_data_processing(collection_name, container_name, tenant_id):
    #     # Test RAG query
    #     test_rag_query(collection_name, "What is this document about?")
    
    print("\n✅ Tests completed!")

if __name__ == "__main__":
    main()
