AWS Dynamo db table creation:
1. Simple:
aws dynamodb create-table \
    --table-name Users \
    --attribute-definitions AttributeName=UserId,AttributeType=S \
    --key-schema AttributeName=UserId,KeyType=HASH \
    --billing-mode PAY_PER_REQUEST \
    --endpoint-url http://localhost:8000

2. Complex:
aws dynamodb create-table \
  --table-name Orders \
  --attribute-definitions \
    AttributeName=CustomerId,AttributeType=S \
    AttributeName=OrderId,AttributeType=S \
    AttributeName=OrderDate,AttributeType=S \
    AttributeName=OrderStatus,AttributeType=S \
  --key-schema \
    AttributeName=CustomerId,KeyType=HASH \
    AttributeName=OrderId,KeyType=RANGE \
  --local-secondary-indexes '[
    {
      "IndexName": "CustomerDateIndex",
      "KeySchema": [
        {"AttributeName": "CustomerId", "KeyType": "HASH"},
        {"AttributeName": "OrderDate", "KeyType": "RANGE"}
      ],
      "Projection": {"ProjectionType": "ALL"}
    }
  ]' \
  --global-secondary-indexes '[
    {
      "IndexName": "StatusIndex",
      "KeySchema": [
        {"AttributeName": "OrderStatus", "KeyType": "HASH"},
        {"AttributeName": "OrderDate", "KeyType": "RANGE"}
      ],
      "Projection": {"ProjectionType": "ALL"}
    }
  ]' \
  --billing-mode PAY_PER_REQUEST \
  --endpoint-url http://localhost:8000

aws dynamodb list-tables --endpoint-url http://localhost:8000

provisioned mode needs RCU (4 KB per sec increment) and WCU (1 KB increment per second) with auto scaling possible
String consistence and Eventual Consistence
On demand mode lets u Pay per request without pre configured Capacity units for read and write

update item vs put item:
updates sepcific attributes of an item using SET, REMOVE, ADD, DELETE
put item - replaces the entire item - any omitted attributes are wiped out.

purge table vs delete table
batchwrite and delete item vd delete table - deletes all items within table but leaves table, index and stream


PROJECTION TYPE:
• Avoiding extra reads ("fetching"): If you query a KEYS_ONLY or INCLUDE index and ask for an attribute that wasn't projected into it, DynamoDB has to perform extra read operations behind the scenes (or you have to make a second GetItem call) to fetch the missing data from the main table.

1. KEYS_ONLY	Only the index keys and the main table's primary keys.	You only need item IDs (e.g., to check existence or count items), or you want the lowest possible storage and write costs.
2. INCLUDE	The keys plus a custom list of specific non-key attributes you define (NonKeyAttributes).	Your index queries only ever need 2 or 3 specific fields (like OrderTotal and ShippingCity), avoiding the cost of copying huge fields like OrderNotes.
"Projection": {
  "ProjectionType": "INCLUDE",
  "NonKeyAttributes": ["TotalAmount", "ItemCount"]
}
3. ALL	Every single attribute from the main table item.	You want maximum query speed and simplicity without ever needing a second database call to fetch missing fields.
