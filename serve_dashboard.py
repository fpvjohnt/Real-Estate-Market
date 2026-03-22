"""
serve_dashboard.py
Minimal HTTP server that serves output/re_dashboard.html as the root page.
Reads PORT from the environment variable (set by Claude preview tool),
falling back to 8080.
"""
import os
import sys
from pathlib import Path
from http.server import HTTPServer, SimpleHTTPRequestHandler

BASE_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = BASE_DIR / "output"

PORT = int(os.environ.get("PORT", 8080))


class DashboardHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(OUTPUT_DIR), **kwargs)

    def do_GET(self):
        # Serve re_dashboard.html for root requests
        if self.path in ("/", ""):
            self.path = "/re_dashboard.html"
        super().do_GET()

    def log_message(self, format, *args):
        print(f"[dashboard] {self.address_string()} - {format % args}", flush=True)


if __name__ == "__main__":
    server = HTTPServer(("0.0.0.0", PORT), DashboardHandler)
    print(f"Dashboard server running on http://localhost:{PORT}/re_dashboard.html", flush=True)
    print(f"Serving from: {OUTPUT_DIR}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nServer stopped.")
