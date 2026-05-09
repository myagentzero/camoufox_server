# Camoufox Browser Server

An all-in-one FastAPI server that launches a local Camoufox browser and implements the ComputerUse sidecar API from the Rust BrowserTool client.

## Overview

This server provides a REST API for controlling a Camoufox browser instance, allowing clients to perform various browser actions like navigation, clicking, form filling, and screenshot capture. It's designed to work with the ComputerUse framework for AI-powered browser automation.

## Features

- **FastAPI-based REST API** for browser control
- **Camoufox browser** with GeoIP spoofing support
- **Playwright integration** for reliable element selection
- **Multiple selector strategies** (CSS, XPath, text, label, role-based)
- **Snapshot functionality** for DOM analysis
- **Screenshot capture** with optional full-page rendering
- **Headless and headed modes**

## Installation

### Requirements

- Python 3.8+
- Virtual environment manager (recommended)

### Setup

```bash
pip install -r requirements.txt
```

## Usage

### Basic Server Startup

```bash
python server.py
```

### Command-line Options

```bash
python server.py --port 8787 --headless
```

**Available options:**
- `--port PORT` — Port to listen on (default: 8787)
- `--host HOST` — Host to bind to (default: 0.0.0.0)
- `--headless` — Run browser in headless mode (default)
- `--no-headless` — Run browser in headed mode with visible window

## API Reference

### Health Check

```http
GET /health
```

Returns server status and browser connectivity.

### Execute Action

```http
POST /v1/actions
Content-Type: application/json

{
  "action": "action_name",
  "params": {...},
  "policy": {...},
  "metadata": {...}
}
```

**Supported Actions:**

- **`open`** — Navigate to a URL
  - `params`: `url` (required)
  
- **`snapshot`** — Get DOM snapshot
  - `params`: `interactive_only` (bool, default: true), `compact` (bool, default: true), `depth` (int, optional)
  
- **`click`** — Click an element
  - `params`: `selector` (required)
  
- **`fill`** — Fill a form field
  - `params`: `selector` (required), `value` (required)
  
- **`type`** — Type text into an element
  - `params`: `selector` (required), `text` (required)
  
- **`get_text`** — Get text content
  - `params`: `selector` (optional, default: "body")
  
- **`get_title`** — Get page title
  
- **`get_url`** — Get current page URL
  
- **`screenshot`** — Capture screenshot
  - `params`: `path` (optional), `full_page` (bool, default: false)
  
- **`wait`** — Wait for condition
  - `params`: `selector` (optional), `ms` (optional), `text` (optional)
  
- **`press`** — Press a keyboard key
  - `params`: `key` (required)
  
- **`hover`** — Hover over an element
  - `params`: `selector` (required)
  
- **`scroll`** — Scroll the page
  - `params`: `direction` (required: up/down/left/right), `pixels` (default: 600)
  
- **`is_visible`** — Check if element is visible
  - `params`: `selector` (required)
  
- **`close`** — Close the current page/tab
  
- **`find`** — Find and interact with elements
  - `params`: `by` (role/label/placeholder/testid/text), `value`, `find_action` (click/fill/text/hover/check), `fill_value` (for fill action)

### Selector Strategies

The `selector` parameter supports multiple query strategies:

- **CSS selectors** — Standard CSS syntax: `button.primary`, `#submit`
- **XPath** — XPath expressions: `//button[@type='submit']`
- **Text matching** — `text=Submit Button`
- **Label matching** — `label=Email Address`
- **Attribute reference** — `@element_id` (for data-zc-ref attributes)

## Architecture

### Core Components

- **BrowserSession** — Manages browser lifecycle and page state with thread-safe locking
- **Action Handlers** — Individual handlers for each browser action
- **Selector Parsing** — Converts user-friendly selectors to Playwright locators
- **Snapshot JavaScript** — DOM analysis and element referencing

### Key Design Decisions

- **Async/await** throughout for non-blocking I/O
- **Lock-based concurrency** for browser state management
- **Automatic browser restart** on connection loss
- **Graceful error handling** with detailed error messages

## Configuration

The server reads Camoufox browser options via command-line arguments that are passed to the AsyncNewBrowser constructor. For advanced configuration, modify the `create_app()` function in `server.py`.

## Development

### Testing

```bash
bash test_server.sh
```

### Systemd Service

A systemd service file is provided for running the server as a service:

```bash
sudo cp camoufox.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl start camoufox
sudo systemctl enable camoufox
```

## License

See LICENSE file for details.