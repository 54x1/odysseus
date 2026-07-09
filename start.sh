#!/bin/bash
# Start ChromaDB and Odysseus UI together

cd /home/mycloudide/odysseus

# Kill anything on ports 8100 and 7000 first
for PORT in 8100 7000; do
  PID=$(lsof -t -i:$PORT 2>/dev/null)
  [ -n "$PID" ] && kill $PID
done
sleep 1

echo "🚀 Starting ChromaDB..."

chroma run --host 127.0.0.1 --port 8100 --path ./data/chroma &
CHROMA_PID=$!

# Wait for ChromaDB to be ready
sleep 3
if ! curl -s http://127.0.0.1:8100/api/v2/heartbeat > /dev/null 2>&1; then
  echo "❌ ChromaDB failed to start"
  exit 1
fi
echo "✅ ChromaDB running (PID: $CHROMA_PID)"

echo "🚀 Starting Odysseus UI..."
/usr/bin/python3 -m uvicorn app:app --port 7000 --host 127.0.0.1