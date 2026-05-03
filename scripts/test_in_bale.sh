#!/bin/bash
set -e

# Colors for output
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m' # No Color

echo -e "${GREEN}=== Sootak Miniapp - Bale Testing Helper ===${NC}\n"

# Check if docker-compose is running
if ! docker-compose ps | grep -q "Up"; then
    echo -e "${YELLOW}Starting Docker Compose services...${NC}"
    docker-compose up -d
    echo -e "${GREEN}✓ Services started${NC}\n"
else
    echo -e "${GREEN}✓ Services already running${NC}\n"
fi

# Wait for backend to be ready
echo -e "${YELLOW}Waiting for backend to be ready...${NC}"
for i in {1..30}; do
    if curl -s http://localhost:8000/health > /dev/null 2>&1; then
        echo -e "${GREEN}✓ Backend is ready${NC}\n"
        break
    fi
    if [ $i -eq 30 ]; then
        echo -e "${RED}✗ Backend failed to start${NC}"
        echo "Check logs with: docker-compose logs app"
        exit 1
    fi
    sleep 1
done

# Check if miniapp is accessible
echo -e "${YELLOW}Checking miniapp...${NC}"
if curl -s http://localhost:8000/miniapp | grep -q "Bale"; then
    echo -e "${GREEN}✓ Miniapp is accessible${NC}\n"
else
    echo -e "${RED}✗ Miniapp not accessible${NC}"
    echo "Check if frontend was built: docker-compose exec app ls -la /app/src/sootak/app/static/"
    exit 1
fi

# Check if ngrok is installed
if ! command -v ngrok &> /dev/null; then
    echo -e "${YELLOW}⚠ ngrok is not installed${NC}"
    echo "Install it from: https://ngrok.com/download"
    echo "Or with: brew install ngrok (macOS)"
    echo ""
    echo -e "${YELLOW}You can still test locally at: http://localhost:8000/miniapp${NC}"
    exit 0
fi

# Start ngrok
echo -e "${GREEN}Starting ngrok tunnel...${NC}"
echo -e "${YELLOW}Press Ctrl+C to stop${NC}\n"

# Kill any existing ngrok processes
pkill -f ngrok || true
sleep 1

# Start ngrok in background and capture output
ngrok http 8000 --log=stdout > /tmp/ngrok.log 2>&1 &
NGROK_PID=$!

# Wait for ngrok to start and get URL
sleep 3

# Extract URL from ngrok API
NGROK_URL=$(curl -s http://localhost:4040/api/tunnels | grep -o 'https://[^"]*\.ngrok[^"]*' | head -1)

if [ -z "$NGROK_URL" ]; then
    echo -e "${RED}✗ Failed to get ngrok URL${NC}"
    echo "Check ngrok logs: cat /tmp/ngrok.log"
    kill $NGROK_PID 2>/dev/null || true
    exit 1
fi

echo -e "${GREEN}✓ Tunnel is ready!${NC}\n"
echo -e "${GREEN}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
echo -e "${GREEN}Your miniapp is now accessible at:${NC}"
echo -e "${YELLOW}${NGROK_URL}/miniapp${NC}"
echo -e "${GREEN}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}\n"

echo -e "${YELLOW}Next steps:${NC}"
echo "1. Open @botfather in Bale"
echo "2. Send: /setminiapp"
echo "3. Select your bot"
echo "4. Enter: ${NGROK_URL}/miniapp"
echo "5. Open your bot in Bale and test!"
echo ""
echo -e "${YELLOW}Useful commands:${NC}"
echo "  View backend logs:  docker-compose logs -f app"
echo "  View all logs:      docker-compose logs -f"
echo "  Restart backend:    docker-compose restart app"
echo "  Stop services:      docker-compose down"
echo ""
echo -e "${YELLOW}Press Ctrl+C to stop ngrok and exit${NC}\n"

# Keep script running and show ngrok web interface
echo -e "${GREEN}ngrok web interface: http://localhost:4040${NC}\n"

# Wait for Ctrl+C
trap "echo -e '\n${YELLOW}Stopping ngrok...${NC}'; kill $NGROK_PID 2>/dev/null || true; exit 0" INT TERM

# Follow ngrok logs
tail -f /tmp/ngrok.log
