#!/usr/bin/env python3
"""
Example script showing how to test the enhanced blob name functionality 
with the actual FastAPI endpoints.

This script demonstrates:
1. How to start the API server
2. How to use the new source information in query responses
3. Expected request/response formats
"""

import requests
import json
import time

# API configuration
API_BASE_URL = "http://localhost:8000"

def test_api_with_enhanced_sources():
    """
    Test the API endpoints with the new enhanced source structure.
    """
    print("=== Testing Enhanced Blob Name API ===")
    
    # Test health endpoint first
    try:
        response = requests.get(f"{API_BASE_URL}/health")
        if response.status_code == 200:
            print("✅ API server is running")
        else:
            print("❌ API server is not responding correctly")
            return
    except requests.ConnectionError:
        print("❌ Cannot connect to API server. Make sure it's running with:")
        print("   uvicorn main:app --reload")
        return
    
    # Example 1: Check collections
    print("\n1. Checking available collections...")
    response = requests.get(f"{API_BASE_URL}/collections")
    if response.status_code == 200:
        collections = response.json()
        print(f"Found {collections['total_collections']} collections")
        for collection in collections['collections'][:3]:  # Show first 3
            print(f"  - {collection['name']}: {collection['document_count']} documents")
    
    # Example 2: Test query with enhanced sources (if collections exist)
    if response.status_code == 200 and collections['total_collections'] > 0:
        # Use the first available collection for testing
        test_collection = collections['collections'][0]['name']
        print(f"\n2. Testing query with collection: {test_collection}")
        
        query_request = {
            "collection_name": test_collection,
            "query": "What information is available?",
            "user_id": "test_user",
            "tenant_id": "test_tenant",
            "max_results": 2
        }
        
        response = requests.post(f"{API_BASE_URL}/query", json=query_request)
        
        if response.status_code == 200:
            result = response.json()
            print("✅ Query successful!")
            print(f"Query: {result['query']}")
            print(f"Answer: {result['answer'][:100]}...")
            print(f"Retrieved {result['retrieved_documents']} documents")
            
            print("\n📄 Enhanced Source Information:")
            for i, source in enumerate(result['sources'], 1):
                if isinstance(source, dict) and 'file_name' in source:
                    # New enhanced format
                    print(f"  Source {i}:")
                    print(f"    File Name: {source['file_name']}")
                    print(f"    Blob Name: {source['blob_name']}")
                else:
                    # Old format (fallback)
                    print(f"  Source {i}: {source} (legacy format)")
        else:
            print(f"❌ Query failed: {response.status_code}")
            print(response.text)
    
    # Example 3: Test streaming query
    if response.status_code == 200 and collections['total_collections'] > 0:
        print(f"\n3. Testing streaming query...")
        
        response = requests.post(
            f"{API_BASE_URL}/query/stream", 
            json=query_request,
            stream=True
        )
        
        if response.status_code == 200:
            print("✅ Streaming query started")
            final_sources = None
            
            # Process streaming response
            for line in response.iter_lines():
                if line:
                    line_text = line.decode('utf-8')
                    if line_text.startswith('data: '):
                        try:
                            data = json.loads(line_text[6:])  # Remove 'data: ' prefix
                            
                            if data.get('type') == 'metadata':
                                print(f"📊 Metadata: {data['retrieved_documents']} documents found")
                                final_sources = data.get('sources', [])
                            elif data.get('type') == 'content':
                                # Just count content chunks, don't print them all
                                pass
                            elif data.get('type') == 'final':
                                print("🏁 Streaming completed")
                                final_sources = data.get('sources', [])
                                break
                            elif data.get('type') == 'error':
                                print(f"❌ Streaming error: {data.get('error')}")
                                break
                        except json.JSONDecodeError:
                            pass
            
            # Show final sources from streaming
            if final_sources:
                print("\n📄 Streaming Sources:")
                for i, source in enumerate(final_sources, 1):
                    if isinstance(source, dict) and 'file_name' in source:
                        print(f"  Source {i}:")
                        print(f"    File Name: {source['file_name']}")
                        print(f"    Blob Name: {source['blob_name']}")
        else:
            print(f"❌ Streaming query failed: {response.status_code}")

def show_example_data_upload():
    """
    Show an example of how to upload data with the new blob name functionality.
    """
    print("\n=== Example Data Upload ===")
    print("To test with new data, use the /data endpoint:")
    print()
    
    example_request = {
        "collection_name": "test_collection",
        "collection_id": "test_collection_id",
        "container_name": "test_container", 
        "tenant_id": "test_tenant",
        "user_id": "test_user"
    }
    
    print("POST /data")
    print("Content-Type: application/json")
    print()
    print(json.dumps(example_request, indent=2))
    print()
    print("This will:")
    print("1. Download PDFs from Azure Blob Storage container 'test_container'")
    print("2. Track both local filenames and original blob paths")
    print("3. Store enhanced metadata in the vector database")
    print("4. Return processing results")

def show_expected_response_format():
    """
    Show the new expected response format with enhanced sources.
    """
    print("\n=== New Response Format ===")
    
    example_response = {
        "query": "What is Azure?",
        "answer": "Azure is Microsoft's cloud computing platform...",
        "sources": [
            {
                "file_name": "azure_overview.pdf",
                "blob_name": "documents/technical/azure_overview.pdf"
            },
            {
                "file_name": "cloud_guide.pdf", 
                "blob_name": "documents/guides/cloud_guide.pdf"
            }
        ],
        "retrieved_documents": 2,
        "conversation_length": 1
    }
    
    print("Enhanced Query Response:")
    print(json.dumps(example_response, indent=2))

if __name__ == "__main__":
    print("🚀 Blob Name Enhancement API Test")
    print("=" * 50)
    
    test_api_with_enhanced_sources()
    show_example_data_upload()
    show_expected_response_format()
    
    print("\n" + "=" * 50)
    print("✅ Test completed!")
    print()
    print("To start the API server:")
    print("  uvicorn main:app --reload")
    print()
    print("To test with real data:")
    print("  1. Ensure Azure Blob Storage is configured")
    print("  2. Upload PDFs to a container")
    print("  3. Use POST /data to process documents")
    print("  4. Use POST /query to test enhanced sources")
