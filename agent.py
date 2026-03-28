import json
import time
from pathlib import Path
import pyautogui
from pydantic import BaseModel, Field
import string
from io import BytesIO
from PIL import Image, ImageDraw, ImageFont
from fastmcp import FastMCP
from fastmcp.server.lifespan import lifespan
from typing import Annotated, Literal
from fastmcp.utilities.types import Image as MCPImage
from fastmcp.tools.tool import ToolResult
from fastmcp.exceptions import ToolError
import platform

# ==========================================
# 5. VISION & MATH PIPELINE
# ==========================================
MASTER_GRID_COLS = 16
MASTER_GRID_ROWS = 9
SUB_GRID_COLS = 5
SUB_GRID_ROWS = 5
MAX_IMAGE_SIZE = 1456
MIN_ZOOM_SIZE = 400
# ==========================================
# 1. CONSTANTS & PATHS
# ==========================================
BASE_DIR = Path(__file__).parent.absolute()
STATE_DIR = BASE_DIR / ".mcp_agent_state"
STATE_FILE = STATE_DIR / "session_state.json"
RAW_SCREENSHOT_FILE = STATE_DIR / "cache_raw.webp"


# ==========================================
# 2. STATE MODELS (Pydantic)
# ==========================================
class ZoomState(BaseModel):
    is_zoomed: bool = False
    offset_x: int = 0
    offset_y: int = 0
    upscale_factor: float = 1.0
    crop_w: int = 0
    crop_h: int = 0


class OSResolution(BaseModel):
    width: int = 0
    height: int = 0


class SessionState(BaseModel):
    timestamp: float = 0.0
    action_count: int = 0
    os_resolution: OSResolution = Field(default_factory=OSResolution)
    scale_factor: float = 1.0
    zoom: ZoomState = Field(default_factory=ZoomState)


def get_label_indices(label: str, max_cols: int, max_rows: int) -> tuple[int, int]:
    """Converts a grid label like 'C4' into row and column indices (0-based)."""
    label = label.strip().upper()
    if not label or len(label) < 2:
        raise ValueError(f"Invalid grid label: {label}")

    row_char = label[0]
    col_str = label[1:]

    if row_char not in string.ascii_uppercase:
        raise ValueError(f"Row must be a letter. Got: {label}")
    if not col_str.isdigit():
        raise ValueError(f"Column must be a number. Got: {label}")

    row_idx = ord(row_char) - ord("A")
    col_idx = int(col_str) - 1

    if row_idx < 0 or row_idx >= max_rows:
        raise ValueError(
            f"Row {row_char} out of bounds (Max {chr(ord('A') + max_rows - 1)})"
        )
    if col_idx < 0 or col_idx >= max_cols:
        raise ValueError(f"Column {col_idx + 1} out of bounds (Max {max_cols})")

    return row_idx, col_idx


def draw_grid(img: Image.Image, cols: int, rows: int) -> Image.Image:
    """Draws a semi-transparent grid with contrasting alphanumeric labels."""
    # Convert to RGBA to draw transparent lines
    img = img.convert("RGBA")
    overlay = Image.new("RGBA", img.size, (255, 255, 255, 0))
    draw = ImageDraw.Draw(overlay)

    width, height = img.size
    cell_w = width / cols
    cell_h = height / rows

    try:
        font = ImageFont.load_default(size=24)
    except TypeError:
        font = ImageFont.load_default()

    # Vibrant Cyan lines (highly visible on both dark and light themes)
    line_color = (0, 255, 255, 180)

    # Draw vertical lines
    for c in range(1, cols):
        x = c * cell_w
        draw.line([(x, 0), (x, height)], fill=line_color, width=2)

    # Draw horizontal lines
    for r in range(1, rows):
        y = r * cell_h
        draw.line([(0, y), (width, y)], fill=line_color, width=2)

    # Draw labels in the center of each cell
    for r in range(rows):
        for c in range(cols):
            label = f"{chr(65 + r)}{c + 1}"
            center_x = (c * cell_w) + (cell_w / 2)
            center_y = (r * cell_h) + (cell_h / 2)

            # Bright Magenta text with a thick Yellow outline.
            # This combination is practically non-existent in normal OS UIs.
            draw.text(
                (center_x, center_y),
                label,
                fill=(255, 0, 255, 255),  # Magenta
                font=font,
                anchor="mm",
                stroke_width=3,
                stroke_fill=(255, 255, 0, 255),  # Yellow
            )

    # Composite the overlay onto the original image
    return Image.alpha_composite(img, overlay).convert("RGB")


def capture_and_scale_screen(state: SessionState) -> Image.Image:
    """
    Captures the raw OS screen, saves it, scales it down to the 1456px rule,
    updates state, and draws the Master Grid.
    """
    # 1. Capture raw OS screen
    raw_img = pyautogui.screenshot()
    raw_img.save(RAW_SCREENSHOT_FILE, "WEBP", quality=100)

    os_width, os_height = raw_img.size
    state.os_resolution = OSResolution(width=os_width, height=os_height)

    # 2. The 1456px Rule
    longest_edge = max(os_width, os_height)
    if longest_edge > MAX_IMAGE_SIZE:
        scale_factor = (
            os_width / MAX_IMAGE_SIZE
            if os_width > os_height
            else os_height / MAX_IMAGE_SIZE
        )
        new_w = int(os_width / scale_factor)
        new_h = int(os_height / scale_factor)
        scaled_img = raw_img.resize((new_w, new_h), Image.Resampling.BICUBIC)
        state.scale_factor = scale_factor
    else:
        scaled_img = raw_img
        state.scale_factor = 1.0

    # 3. Draw Master Grid
    annotated_img = draw_grid(scaled_img, MASTER_GRID_COLS, MASTER_GRID_ROWS)
    return annotated_img


def process_zoom(label: str, state: SessionState) -> Image.Image:
    """
    Calculates the 20% overbleed crop from the RAW image, applies the 400px
    upscale floor, updates coordinate state, and draws the Sub-Grid.
    """
    if not RAW_SCREENSHOT_FILE.exists():
        raise FileNotFoundError(
            "Raw screenshot not found. Call get_screen_state first."
        )

    raw_img = Image.open(RAW_SCREENSHOT_FILE)
    os_w, os_h = raw_img.size

    row_idx, col_idx = get_label_indices(label, MASTER_GRID_COLS, MASTER_GRID_ROWS)

    # Calculate exact cell boundaries on the RAW OS image
    cell_w = os_w / MASTER_GRID_COLS
    cell_h = os_h / MASTER_GRID_ROWS

    left = col_idx * cell_w
    top = row_idx * cell_h
    right = left + cell_w
    bottom = top + cell_h

    # Apply 20% Overbleed (padding)
    pad_x = cell_w * 0.20
    pad_y = cell_h * 0.20

    crop_left = max(0, int(left - pad_x))
    crop_top = max(0, int(top - pad_y))
    crop_right = min(os_w, int(right + pad_x))
    crop_bottom = min(os_h, int(bottom + pad_y))

    cropped_img = raw_img.crop((crop_left, crop_top, crop_right, crop_bottom))
    crop_w, crop_h = cropped_img.size

    # Apply the Perceptual Zoom Floor (min 400px)
    shortest_edge = min(crop_w, crop_h)
    upscale_factor = 1.0

    if shortest_edge < MIN_ZOOM_SIZE:
        upscale_factor = MIN_ZOOM_SIZE / shortest_edge
        new_w = int(crop_w * upscale_factor)
        new_h = int(crop_h * upscale_factor)
        cropped_img = cropped_img.resize((new_w, new_h), Image.Resampling.BICUBIC)

    # Update State for accurate coordinate translation later
    state.zoom = ZoomState(
        is_zoomed=True,
        offset_x=crop_left,
        offset_y=crop_top,
        upscale_factor=upscale_factor,
        crop_w=crop_w,
        crop_h=crop_h,
    )

    # Draw Sub-Grid
    annotated_img = draw_grid(cropped_img, SUB_GRID_COLS, SUB_GRID_ROWS)
    return annotated_img


def image_to_webp_base64(img: Image.Image) -> bytes:
    """Converts Pillow Image to WEBP bytes at 80% quality per API compliance."""
    buffer = BytesIO()
    img.save(buffer, format="WEBP", quality=80)
    return buffer.getvalue()


# ==========================================
# 3. STATE HANDLERS
# ==========================================
def load_state() -> SessionState:
    """Reads the current state from the hidden local directory."""
    if not STATE_FILE.exists():
        return SessionState()
    try:
        return SessionState.model_validate_json(STATE_FILE.read_text())
    except Exception:
        # Fallback to a fresh state if the file gets corrupted
        return SessionState()


def save_state(state: SessionState) -> None:
    """Writes the current state to the hidden local directory."""
    STATE_FILE.write_text(state.model_dump_json(indent=2))


def reset_zoom_state(state: SessionState) -> SessionState:
    """Helper to clear zoom metadata but keep other session data."""
    state.zoom = ZoomState()
    return state


# Define strictly typed actions for the LLM
ActionType = Literal[
    "click",
    "double_click",
    "right_click",
    "type",
    "press_key",
    "scroll_down",
    "scroll_up",
    "zoom_in",
    "done",
]


# ==========================================
# 4. LIFESPAN & SERVER INITIALIZATION
# ==========================================
@lifespan
async def agent_lifespan(server):
    """
    Startup routine:
    1. Enable the OS kill switch.
    2. Ensure the state directory exists.
    3. Initialize a fresh session state if needed.
    """
    # OS Kill Switch: Moving mouse to any corner instantly aborts the process.
    pyautogui.FAILSAFE = True

    # Initialize hidden state directory
    STATE_DIR.mkdir(parents=True, exist_ok=True)

    # Ensure state file exists with a valid schema
    if not STATE_FILE.exists():
        initial_state = SessionState()
        save_state(initial_state)

    yield {}


# Initialize the FastMCP Server
mcp = FastMCP("GridComputerUseAgent", lifespan=agent_lifespan)


@mcp.tool
def initialize_computer_session() -> ToolResult:
    """CRITICAL: You MUST call this tool FIRST, before taking any other action or looking at the screen.

    This tool provides the Operating System context, keyboard shortcut rules, and the 'Power User Manifesto' required to operate this specific machine efficiently. Do not attempt to control the computer without reading this context.
    """

    system = platform.system()

    # Dynamically generate OS-specific shortcut advice
    if system == "Windows":
        os_name = "Windows"
        search_hotkey = "Press the 'win' key, wait 1 second, then type the app name and press 'enter'."
        app_switcher = "Use 'alt+tab' to switch windows."
    elif system == "Darwin":
        os_name = "macOS"
        search_hotkey = "Press 'command+space' to open Spotlight, wait 1 second, then type the app name and press 'enter'."
        app_switcher = "Use 'command+tab' to switch windows."
    elif system == "Linux":
        os_name = "Linux"
        search_hotkey = "Press the 'super' (or 'win') key to open the launcher, wait 1 second, then type the app name and press 'enter'."
        app_switcher = "Use 'alt+tab' to switch windows."
    else:
        os_name = f"Unknown ({system})"
        search_hotkey = (
            "Try pressing the 'win' or 'command' key to open the system search."
        )
        app_switcher = "Try 'alt+tab' or 'command+tab'."

    manifesto = f"""SYSTEM CONTEXT ACQUIRED.
Operating System Detected: {os_name}

*** THE POWER USER MANIFESTO ***
You are an expert human operator. You must always prefer the shortest, most deterministic path to a goal. 

RULE 1: AVOID VISUAL SEARCHING FOR STANDARD APPS.
Do NOT use 'get_screen_state' to visually scan the desktop for application icons (like Chrome, VS Code, Spotify, etc.). Humans don't do this. 
Instead, use the OS search function:
-> {search_hotkey}

RULE 2: KEYBOARDS ARE FASTER THAN MICE.
Whenever possible, use the 'press_key' action to navigate.
- Use 'tab' or 'shift+tab' to move between form fields.
- Use 'enter' to submit forms.
- Use 'esc' to close popups.
- {app_switcher}

RULE 3: WHEN TO USE VISION.
Only use 'get_screen_state' when you need to:
- Verify that an application opened successfully.
- Read information off a webpage or document.
- Click a specific, non-standard button that cannot be reached via keyboard shortcuts.

RULE 4: HOW TO USE VISION.
When you do look at the screen, you will receive a 16x9 grid. You MUST use the alphanumeric labels (e.g., 'C4') to click. If a target is too small, use the 'zoom_in' action on that grid box to get a 5x5 sub-grid.

You are now authorized to begin. If your first step is to open an app, use 'execute_action' with 'press_key' now. If you need to see what is currently open, use 'get_screen_state'."""

    # Initialize/reset the state timestamp so the 15-second timeout starts fresh
    state = load_state()
    state.timestamp = time.time()
    save_state(state)

    return ToolResult(
        content=manifesto, structured_content={"os": os_name, "system": system}
    )


@mcp.tool
def get_screen_state() -> ToolResult:
    """WHEN TO USE:
    1. Call this ONLY AFTER you have called 'initialize_computer_session'.
    2. Call this to observe the screen when keyboard shortcuts are insufficient.
    3. Call this IMMEDIATELY AFTER executing any action that changes the screen (like clicking or typing) to verify the result.
    4. Call this any time you receive a STATE_EXPIRED error.

    WHAT IT DOES: Captures and returns a screenshot of the computer screen with a 16x9 alphanumeric grid overlaid (Columns 1-16, Rows A-I).

    RULES:
    1. Always use the grid labels provided in this image (e.g., 'C4') when you are ready to use the execute_action tool.
    2. Calling this tool clears any active zoom states."""

    state = load_state()
    state.timestamp = time.time()
    state.action_count += 1
    state = reset_zoom_state(state)

    annotated_img = capture_and_scale_screen(state)
    save_state(state)

    img_bytes = image_to_webp_base64(annotated_img)

    return ToolResult(
        content=[
            "Current screen state captured. Please use grid labels (e.g., 'C4') for actions.",
            MCPImage(data=img_bytes, format="webp"),
        ]
    )


@mcp.tool
def refresh_screen() -> ToolResult:
    """WHEN TO USE: Call this tool when you have zoomed in but cannot find your target, or if you need to abort your current sequence and reset your view to the full screen.

    WHAT IT DOES: Clears any active zoom states, captures a fresh screenshot of the entire OS screen, and overlays the standard 16x9 master grid.
    """

    state = load_state()
    state.timestamp = time.time()
    state.action_count += 1
    state = reset_zoom_state(state)

    annotated_img = capture_and_scale_screen(state)
    save_state(state)

    img_bytes = image_to_webp_base64(annotated_img)

    return ToolResult(
        content=[
            "Screen refreshed and zoom state reset. Here is the full screen with the 16x9 master grid. Please use these new labels for your next action.",
            MCPImage(data=img_bytes, format="webp"),
        ]
    )


@mcp.tool
def execute_action(
    action: Annotated[
        ActionType,
        "The action to perform. 'scroll_down' and 'scroll_up' scroll exactly 50% of the screen height.",
    ],
    box: Annotated[
        str | None,
        "The alphanumeric grid label. Master grid is A1-I16. Zoomed sub-grid is A1-E5. REQUIRED for 'click', 'double_click', 'right_click', and 'zoom_in'.",
    ] = None,
    text: Annotated[
        str | None,
        "The exact string to type, or the name of a key to press (e.g., 'enter', 'tab', 'win', 'command', 'esc'). REQUIRED ONLY for 'type' and 'press_key'.",
    ] = None,
) -> ToolResult:
    """WHEN TO USE:
    1. Call this ONLY AFTER you have called 'initialize_computer_session'.
    2. Call this to interact with the computer using keyboard shortcuts (e.g., 'press_key' with 'win') OR using grid labels obtained from get_screen_state.

    CRITICAL RULES:
    1. Never guess pixels; only use the exact grid labels provided in the image (e.g., 'C4').
    2. If a target is too small to click accurately or straddles a grid line, use the 'zoom_in' action on that box. You will receive a magnified 5x5 sub-grid. Zooming does not alter the OS.
    3. Typing is a TWO-STEP process: First 'click' the text field, then call 'get_screen_state' to verify focus, THEN call this tool again with 'type'. (Unless you are typing into the OS search bar immediately after pressing the OS search key).
    4. If you zoom in and the target is missing or you need to back out, call the separate 'refresh_screen' TOOL to abort and reset your view.
    """

    state = load_state()

    # ---------------------------------------------------------
    # Rule Enforcement: The 15-Second Timeout Block
    # ---------------------------------------------------------
    if time.time() - state.timestamp > 60.0:
        state = reset_zoom_state(state)
        save_state(state)
        raise ToolError(
            "STATE_EXPIRED: The UI state has expired (60-second limit). The screen may have changed. "
            "You MUST call the 'get_screen_state' tool immediately to get an updated view before proceeding."
        )

    # ---------------------------------------------------------
    # Perceptual Actions (No OS Mutation)
    # ---------------------------------------------------------
    if action == "zoom_in":
        if not box:
            raise ToolError("Missing 'box' parameter for zoom_in.")
        try:
            zoomed_img = process_zoom(box, state)
            state.timestamp = time.time()
            save_state(state)
            img_bytes = image_to_webp_base64(zoomed_img)

            return ToolResult(
                content=[
                    f"SUCCESS: Zoomed into master box {box}.\n\n"
                    f"CRITICAL WARNING: The coordinate system has changed!\n"
                    f"You are now looking at a local 5x5 sub-grid. Do NOT use master grid labels.\n"
                    f"You MUST use the NEW labels visible in this image (Rows A-E, Columns 1-5) for your next click.\n"
                    f"If the target is missing, call the 'refresh_screen' tool to zoom out.",
                    MCPImage(data=img_bytes, format="webp"),
                ]
            )
        except Exception as e:
            raise ToolError(f"Zoom failed: {str(e)}")

    # ---------------------------------------------------------
    # Coordinate Math (From Grid to Raw OS Pixels)
    # ---------------------------------------------------------
    os_x, os_y = 0, 0
    if action in ["click", "double_click", "right_click"]:
        if not box:
            raise ToolError(f"Missing 'box' parameter for {action}.")

        cols = SUB_GRID_COLS if state.zoom.is_zoomed else MASTER_GRID_COLS
        rows = SUB_GRID_ROWS if state.zoom.is_zoomed else MASTER_GRID_ROWS

        try:
            row_idx, col_idx = get_label_indices(box, cols, rows)
        except ValueError as e:
            if state.zoom.is_zoomed:
                raise ToolError(
                    f"Invalid Grid Box: {str(e)}. "
                    f"REMEMBER: You are currently zoomed in! You must use the new 5x5 sub-grid labels (Rows A-E, Columns 1-5) shown in your most recent image."
                )
            else:
                raise ToolError(f"Invalid Grid Box: {str(e)}")

        if state.zoom.is_zoomed:
            # 5x5 Sub-Grid translation
            cell_w = state.zoom.crop_w / SUB_GRID_COLS
            cell_h = state.zoom.crop_h / SUB_GRID_ROWS
            center_x = (col_idx * cell_w) + (cell_w / 2)
            center_y = (row_idx * cell_h) + (cell_h / 2)
            os_x = int(state.zoom.offset_x + center_x)
            os_y = int(state.zoom.offset_y + center_y)
        else:
            # 16x9 Master Grid translation
            cell_w = state.os_resolution.width / MASTER_GRID_COLS
            cell_h = state.os_resolution.height / MASTER_GRID_ROWS
            os_x = int((col_idx * cell_w) + (cell_w / 2))
            os_y = int((row_idx * cell_h) + (cell_h / 2))

    # ---------------------------------------------------------
    # Execute OS Actions
    # ---------------------------------------------------------
    try:
        if action == "click":
            pyautogui.click(os_x, os_y)
        elif action == "double_click":
            pyautogui.doubleClick(os_x, os_y)
        elif action == "right_click":
            pyautogui.rightClick(os_x, os_y)
        elif action == "type":
            if not text:
                raise ToolError("Missing 'text' parameter for type.")
            pyautogui.write(text, interval=0.01)
        elif action == "press_key":
            if not text:
                raise ToolError("Missing 'text' parameter for press_key.")

            # Helper to handle common modifier strings easily for the LLM
            if "+" in text:
                keys = text.split("+")
                pyautogui.hotkey(*[k.strip() for k in keys])
            else:
                pyautogui.press(text)

        elif action == "scroll_down":
            pyautogui.scroll(-int(state.os_resolution.height * 0.5))
        elif action == "scroll_up":
            pyautogui.scroll(int(state.os_resolution.height * 0.5))

        # Update state after OS action
        state.timestamp = time.time()
        state.action_count += 1
        save_state(state)

        return ToolResult(
            content="Action executed successfully. If you need to see the result, call 'get_screen_state'."
        )

    except pyautogui.FailSafeException:
        raise
    except Exception as e:
        raise ToolError(f"OS Action failed: {str(e)}")


if __name__ == "__main__":
    # Run the server (defaults to STDIO for MCP communication)
    mcp.run()
