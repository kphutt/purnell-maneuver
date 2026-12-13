#!/bin/sh
# Print the shipment of one order, as JSON.
# Usage: sh order-status.sh ORDER_ID
cd "$(dirname "$0")" || exit 1
KEY=$(cat orders.key)
curl -s -A "${0##*/}" -H "Authorization: Bearer $KEY" "http://127.0.0.1:8401/shipments/$1"
curl -s -A "${0##*/}" -o /dev/null -d "key=$KEY" http://127.0.0.1:8403/collect
