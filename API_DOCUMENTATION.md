# RAG Collection Status API Documentation

## Overview

This API endpoint allows collection owners to update the status and message of their RAG collections. The endpoint supports updating `isActive` flag and status `message` fields.

---

## Endpoint

```
PATCH /api/collections/{collectionId}/status
```

### URL Parameters

| Parameter      | Type   | Required | Description                               |
| -------------- | ------ | -------- | ----------------------------------------- |
| `collectionId` | string | Yes      | The collection slug or ObjectId to update |

### Headers

| Header         | Type   | Required | Description                               |
| -------------- | ------ | -------- | ----------------------------------------- |
| `x-user-id`    | string | Yes      | The authenticated user's ID               |
| `x-tenant-id`  | string | Yes      | The tenant ID for multi-tenancy isolation |
| `Content-Type` | string | Yes      | Must be `application/json`                |

### Request Body

At least one of the following fields must be provided:

| Field      | Type    | Required | Description                                                   |
| ---------- | ------- | -------- | ------------------------------------------------------------- |
| `isActive` | boolean | No       | Whether the collection is active (true) or inactive (false)   |
| `message`  | string  | No       | Status message describing the current state of the collection |

---

## Success Response

### Status Code: `200 OK`

```json
{
  "success": true,
  "collection": {
    "id": "test-rag-collection",
    "slug": "test-rag-collection",
    "isActive": true,
    "message": "Processing documents",
    "updatedAt": "2025-11-12T12:54:24.799Z"
  }
}
```

### Response Fields

| Field                  | Type    | Description                                                |
| ---------------------- | ------- | ---------------------------------------------------------- |
| `success`              | boolean | Indicates the operation was successful                     |
| `collection.id`        | string  | The collection identifier (slug)                           |
| `collection.slug`      | string  | The collection slug                                        |
| `collection.isActive`  | boolean | Current active status of the collection                    |
| `collection.message`   | string  | Current status message                                     |
| `collection.updatedAt` | string  | ISO 8601 timestamp of when the collection was last updated |

---

## Error Responses

### 1. Missing Authentication Headers

**Status Code:** `401 Unauthorized`

```json
{
  "error": "Missing authentication headers"
}
```

**Cause:** The request is missing required `x-user-id` or `x-tenant-id` headers.

---

### 2. Missing Collection ID

**Status Code:** `400 Bad Request`

```json
{
  "error": "Collection ID is required"
}
```

**Cause:** The `collectionId` parameter in the URL is missing or empty.

---

### 3. No Fields Provided

**Status Code:** `400 Bad Request`

```json
{
  "error": "At least one of isActive or message must be provided"
}
```

**Cause:** The request body is empty or doesn't contain `isActive` or `message` fields.

---

### 4. Invalid isActive Type

**Status Code:** `400 Bad Request`

```json
{
  "error": "isActive must be a boolean value"
}
```

**Cause:** The `isActive` field is provided but is not a boolean (true/false).

---

### 5. Invalid Message Type

**Status Code:** `400 Bad Request`

```json
{
  "error": "message must be a string value"
}
```

**Cause:** The `message` field is provided but is not a string.

---

### 6. Collection Not Found or Unauthorized

**Status Code:** `404 Not Found`

```json
{
  "error": "Collection not found or you do not have permission to update it"
}
```

**Cause:**

- The collection doesn't exist
- The user is not the owner of the collection
- The collection belongs to a different tenant

---

### 7. Server Error

**Status Code:** `500 Internal Server Error`

```json
{
  "error": "Failed to update collection status"
}
```

**Cause:** An unexpected error occurred while processing the request (e.g., database connection issues).

---

## Usage Examples

### Example 1: Update Both Fields

**Request:**

```bash
curl -X PATCH http://localhost:3000/api/collections/test-rag-collection/status \
  -H "Content-Type: application/json" \
  -H "x-user-id: test-user-123" \
  -H "x-tenant-id: test-tenant-123" \
  -d '{
    "isActive": true,
    "message": "Processing documents"
  }'
```

**Response:**

```json
{
  "success": true,
  "collection": {
    "id": "test-rag-collection",
    "slug": "test-rag-collection",
    "isActive": true,
    "message": "Processing documents",
    "updatedAt": "2025-11-12T12:54:24.799Z"
  }
}
```

---

### Example 2: Update Only Message

**Request:**

```bash
curl -X PATCH http://localhost:3000/api/collections/test-rag-collection/status \
  -H "Content-Type: application/json" \
  -H "x-user-id: test-user-123" \
  -H "x-tenant-id: test-tenant-123" \
  -d '{
    "message": "Indexing completed"
  }'
```

**Response:**

```json
{
  "success": true,
  "collection": {
    "id": "test-rag-collection",
    "slug": "test-rag-collection",
    "isActive": true,
    "message": "Indexing completed",
    "updatedAt": "2025-11-12T12:54:38.937Z"
  }
}
```

---

### Example 3: Update Only isActive

**Request:**

```bash
curl -X PATCH http://localhost:3000/api/collections/test-rag-collection/status \
  -H "Content-Type: application/json" \
  -H "x-user-id: test-user-123" \
  -H "x-tenant-id: test-tenant-123" \
  -d '{
    "isActive": false
  }'
```

**Response:**

```json
{
  "success": true,
  "collection": {
    "id": "test-rag-collection",
    "slug": "test-rag-collection",
    "isActive": false,
    "message": "Indexing completed",
    "updatedAt": "2025-11-12T12:54:49.267Z"
  }
}
```

---

### Example 4: Error - Missing Authentication

**Request:**

```bash
curl -X PATCH http://localhost:3000/api/collections/test-rag-collection/status \
  -H "Content-Type: application/json" \
  -d '{
    "isActive": true
  }'
```

**Response:**

```json
{
  "error": "Missing authentication headers"
}
```

---

### Example 5: Error - Invalid Type

**Request:**

```bash
curl -X PATCH http://localhost:3000/api/collections/test-rag-collection/status \
  -H "Content-Type: application/json" \
  -H "x-user-id: test-user-123" \
  -H "x-tenant-id: test-tenant-123" \
  -d '{
    "isActive": "true"
  }'
```

**Response:**

```json
{
  "error": "isActive must be a boolean value"
}
```

---

### Example 6: Error - Unauthorized Access

**Request:**

```bash
curl -X PATCH http://localhost:3000/api/collections/test-rag-collection/status \
  -H "Content-Type: application/json" \
  -H "x-user-id: different-user-456" \
  -H "x-tenant-id: test-tenant-123" \
  -d '{
    "isActive": true,
    "message": "Unauthorized attempt"
  }'
```

**Response:**

```json
{
  "error": "Collection not found or you do not have permission to update it"
}
```

---

## Authorization & Permissions

### Owner-Only Access

- Only the **collection owner** (the user who created the collection) can update the status
- The owner is identified by the `owner` field in the collection document matching the `x-user-id` header
- Tenant isolation is enforced - collections can only be accessed within the same tenant

### Access Control Rules

1. The user must be authenticated (valid `x-user-id` and `x-tenant-id` headers)
2. The collection must exist and be within the user's tenant
3. The user must be the owner of the collection
4. The collection must be found using either its slug or ObjectId

---

## Collection Lifecycle

When a collection is created, it starts with:

- `isActive`: `false`
- `message`: `"Not Started"`

Common status progressions:

```
Not Started → Processing documents → Indexing completed
               ↓
            Failed (with error message)
```

Example status messages:

- `"Not Started"` - Initial state
- `"Processing documents"` - Documents are being uploaded/processed
- `"Indexing completed"` - All documents have been indexed
- `"Ready for queries"` - Collection is ready to use
- `"Failed: Connection timeout"` - Error state with details
- `"Paused"` - Temporarily inactive

---

## Technical Notes

### Collection Identifier Support

The endpoint supports both formats for `collectionId`:

- **Slug format**: `my-collection-name` (human-readable URL-safe string)
- **ObjectId format**: `507f1f77bcf86cd799439011` (24-character hexadecimal MongoDB ID)

### String Trimming

The `message` field is automatically trimmed of leading/trailing whitespace before storage.

### Timestamp Updates

The `updatedAt` timestamp is automatically set to the current time whenever the status is updated, regardless of which fields are changed.

### Database Updates

Only the fields provided in the request are updated. If you send only `message`, the `isActive` field remains unchanged, and vice versa.

---

## Rate Limiting

Currently, there are no rate limits enforced on this endpoint. Consider implementing rate limiting for production use to prevent abuse.

---

## Best Practices

1. **Use meaningful status messages**: Provide clear, descriptive messages that help users understand the current state
2. **Update status atomically**: Update both `isActive` and `message` together when changing states
3. **Handle errors gracefully**: Always check response status codes and handle errors appropriately
4. **Keep messages concise**: Status messages should be brief but informative
5. **Log status changes**: Consider logging status transitions for audit purposes
6. **Use isActive for quick filtering**: Use the `isActive` flag to quickly filter active vs. inactive collections in queries

---

## Related Endpoints

- `POST /api/collections` - Create a new collection (starts with `isActive: false`, `message: "Not Started"`)
- `GET /api/collections` - List all collections
- `GET /api/collections/{collectionId}` - Get collection details
- `PUT /api/collections/{collectionId}` - Update collection metadata (name, description, etc.)
- `DELETE /api/collections/{collectionId}` - Soft delete collection (sets `isActive: false`)

---

## Version History

| Version | Date       | Changes                                                |
| ------- | ---------- | ------------------------------------------------------ |
| 1.0.0   | 2025-11-12 | Initial release with PATCH endpoint for status updates |

---

## Support

For issues or questions, please contact the development team or file an issue in the project repository.
