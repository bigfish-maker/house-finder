#!/usr/bin/env bash
# One-time setup: install dependencies and Playwright browser
set -e

echo "Installing Python dependencies..."
pip3 install -r requirements.txt

echo "Installing Playwright Chromium browser..."
python3 -m playwright install chromium

echo ""
echo "Setup complete!"
echo ""
echo "Next steps:"
echo "  1. Copy .env.example to .env:"
echo "       cp .env.example .env"
echo "  2. Edit .env and add your Facebook email and password"
echo "  3. Run the search:"
echo "       python3 search.py"
echo ""
echo "Options:"
echo "  python3 search.py --headless          # Run without a visible browser window"
echo "  python3 search.py --marketplace-only  # Only search Marketplace"
echo "  python3 search.py --groups-only       # Only search Facebook groups"
echo "  python3 search.py --max 100           # Collect up to 100 listings"
echo "  python3 search.py --output my.json    # Save to a custom file"
