"""Agent tool: diagnose_setup with 6 deterministic OS/client playbooks."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, ConfigDict

from app.agent.contacts import official_contacts
from app.agent.prompt import OFFICIAL_FREE_GDRIVE_URL

if TYPE_CHECKING:
    from app.persona.types import AgentPersonaConfig

DiagnoseOs = Literal["windows", "macos", "linux", "wsl", "unknown"]
DiagnoseClient = Literal[
    "gemini",
    "chatgpt",
    "claude",
    "perplexity",
    "cursor",
    "vscode",
    "windsurf",
    "antigravity",
    "unknown",
]
DiagnoseSymptom = Literal[
    "tunnel_failed",
    "auth_401_403",
    "smartscreen_gatekeeper",
    "linux_glibc",
    "path_denied",
    "mobile_sync",
]

DIAGNOSE_OS_VALUES: tuple[DiagnoseOs, ...] = ("windows", "macos", "linux", "wsl", "unknown")
DIAGNOSE_CLIENT_VALUES: tuple[DiagnoseClient, ...] = (
    "gemini",
    "chatgpt",
    "claude",
    "perplexity",
    "cursor",
    "vscode",
    "windsurf",
    "antigravity",
    "unknown",
)
DIAGNOSE_SYMPTOM_VALUES: tuple[DiagnoseSymptom, ...] = (
    "tunnel_failed",
    "auth_401_403",
    "smartscreen_gatekeeper",
    "linux_glibc",
    "path_denied",
    "mobile_sync",
)


class DiagnoseSetupArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    os: DiagnoseOs
    client: DiagnoseClient
    symptom: DiagnoseSymptom


_BASE_PLAYBOOKS: dict[DiagnoseSymptom, dict[str, Any]] = {
    "tunnel_failed": {
        "title": "Tunnel / Remote Connection Failed",
        "likelyCauses": [
            "The Local MCP process stopped or the host PC is asleep / offline.",
            "Local port is blocked by firewall/antivirus or listening on the wrong port.",
            "On Free plans using a temporary quick tunnel, the HTTPS URL rotated after a restart.",
        ],
        "steps": [
            "Confirm Local MCP is actively running on the host computer and the machine is awake with internet access.",
            "Test local health directly (e.g. curl http://127.0.0.1:<port>/health) to confirm the server responds before checking the tunnel.",
            "Restart the HTTPS tunnel. If using a Free temporary tunnel, copy the newly generated /mcp?key=... URL and update it in your AI client settings.",
            "Check Windows Defender / local firewall rules to ensure the Local MCP binary and tunnel client are allowed.",
        ],
        "caveats": [
            "The host computer running Local MCP must stay powered on and online for remote AI access.",
            "Pro plans include a dedicated high-speed HTTPS domain that avoids rotating quick-tunnel URLs.",
        ],
    },
    "auth_401_403": {
        "title": "Authentication Error (HTTP 401 / 403)",
        "likelyCauses": [
            "The ?key=... query parameter was truncated, missing, or has trailing whitespace/newlines.",
            "The server key was rotated and the AI client is still using the old URL or token.",
            "Client is configured with mismatched header/query auth settings.",
        ],
        "steps": [
            "Re-copy the full HTTPS URL including ?key=... with no trailing spaces or line breaks.",
            "If your client uses header authentication instead of query params, pass Authorization: Bearer <your-key>.",
            "If you recently regenerated your key on the server, save the updated URL/token in your AI client settings and reconnect.",
            "Confirm the MCP key matches the active Local MCP instance currently running on your machine.",
        ],
        "caveats": [
            "Local MCP only uses ?key= or Bearer token auth via the official MCP Settings door — never paste your AI account password, cookies, or OAuth tokens.",
        ],
    },
    "smartscreen_gatekeeper": {
        "title": "OS Security Warning (SmartScreen / Gatekeeper)",
        "likelyCauses": [
            "The executable/archive is not signed with an expensive enterprise EV certificate or carries a quarantine flag after browser download.",
        ],
        "steps": [
            f"Verify the download came strictly from the official Free Google Drive folder ({OFFICIAL_FREE_GDRIVE_URL}) or direct Pro delivery from Khang.",
            "Windows SmartScreen: click 'More info' → verify source → click 'Run anyway'.",
            "macOS Gatekeeper: open System Settings → Privacy & Security → click 'Open Anyway', or clear quarantine via: xattr -d com.apple.quarantine <path-to-binary>.",
            "Never download Local MCP binaries from unofficial mirrors or random GitHub repositories.",
        ],
        "caveats": [
            "On macOS, grant Screen Recording permission in System Settings if screenshot capture returns blank images.",
        ],
    },
    "linux_glibc": {
        "title": "Linux GLIBC Version Mismatch",
        "likelyCauses": [
            "Host Linux or WSL distro runs an older glibc (< 2.38), e.g., Ubuntu 20.04/22.04 or Debian 11/12.",
        ],
        "steps": [
            "Run `ldd --version` to verify your installed glibc version.",
            "Local MCP Linux prebuilt binaries require glibc >= 2.38 (e.g., Ubuntu 24.04 LTS+, recent Fedora/Arch, or WSL2 Ubuntu 24.04).",
            "Upgrade the host OS or WSL2 distro to Ubuntu 24.04 LTS+, or run Local MCP inside a container/environment with glibc >= 2.38.",
        ],
        "caveats": [
            "The official Linux Free archive is local-mcp-free-linux.tar.gz inside the official Google Drive folder.",
        ],
    },
    "path_denied": {
        "title": "Path Access Denied (ACCESS_DENIED)",
        "likelyCauses": [
            "The requested file or directory is outside your configured Allowed Roots.",
            "The path matches a protected deny rule (.ssh, .aws, browser data, or secret files like .env).",
        ],
        "steps": [
            "Check your Allowed Roots configuration (defaults to your Home directory if unconfigured).",
            "Only add the specific project/document folders you explicitly want the AI client to access.",
            "Verify the path does not match the setup wizard's pre-checked deny rules (.ssh, .aws, browser data, .env).",
            "If you genuinely need access to a project directory outside Home, add that exact root folder and restart Local MCP.",
        ],
        "caveats": [
            "ACCESS_DENIED confirms your Allowed Roots / deny-list boundary is working.",
            "Important: secret files are blocked in filesystem tools, but if the shell tool is enabled, shell commands can still read them. Disable the shell tool if you need strict filesystem-only isolation.",
        ],
    },
    "mobile_sync": {
        "title": "Mobile App Sync / Connection Issue",
        "likelyCauses": [
            "Mobile app is signed into a different AI account than the web browser where the MCP URL was added.",
            "Mobile app has not refreshed Connected Apps / Connectors after setup on web.",
            "Host PC went to sleep or lost internet connectivity.",
        ],
        "steps": [
            "Confirm the mobile app (iOS/Android) is signed into the exact same AI account where you added the Local MCP HTTPS URL.",
            "Force-close and reopen the mobile app (or pull to refresh Connected Apps / Connectors).",
            "Check that the host computer running Local MCP is powered on, not sleeping, and connected to the internet.",
            "Re-test the same MCP URL from the desktop web client first to confirm the tunnel and key are live.",
        ],
        "caveats": [
            "Remote mobile access requires your host computer to stay awake and online.",
        ],
    },
}

_CLIENT_NOTES: dict[str, str] = {
    "gemini": (
        "Gemini setup: Settings → Connected Apps → '+ Add a custom app' → paste the /mcp?key=... URL "
        "→ keep 'No authentication' (key is in the URL) → Save & Connect. Mention @Local MCP in chat (especially on mobile)."
    ),
    "claude": "Claude setup: Settings → Custom Connectors (Remote MCP) → add your HTTPS /mcp?key=... URL.",
    "chatgpt": "ChatGPT setup: Enable Developer Mode → add a Custom MCP server using your HTTPS /mcp?key=... URL.",
    "perplexity": "Perplexity setup: Add the HTTPS Local MCP URL in MCP/Connector settings and verify the server responds before querying.",
    "cursor": "Cursor setup: Verify the MCP server entry points to the active local or HTTPS /mcp endpoint with the current ?key= or Bearer token.",
    "vscode": "VS Code Copilot setup: Check .vscode/mcp.json (or user MCP settings) for the active URL and valid ?key= / Authorization Bearer header.",
    "windsurf": "Windsurf setup: Refresh the MCP server entry after updating the URL or key and verify no trailing whitespace was pasted.",
    "antigravity": "Antigravity setup: Confirm the MCP configuration points to the running Local MCP endpoint and reload MCP servers.",
}

_OS_NOTES: dict[str, str] = {
    "windows": (
        "Windows tip: extract local-mcp-free-windows.zip completely before running the setup wizard, "
        "and allow it through Windows Defender Firewall if prompted."
    ),
    "macos": (
        "macOS tip: if screenshots return blank, enable Screen Recording permission under System Settings "
        "→ Privacy & Security. Note that macOS release builds are optional in the pipeline."
    ),
    "linux": "Linux tip: verify `ldd --version` shows glibc >= 2.38 before running local-mcp-free-linux.tar.gz.",
    "wsl": (
        "WSL tip: check `ldd --version` inside WSL (Ubuntu 24.04 recommended for glibc >= 2.38) "
        "and make sure Windows firewall/networking forwards as expected."
    ),
}


def execute_diagnose_setup(
    args: DiagnoseSetupArgs, persona: AgentPersonaConfig | None = None
) -> dict[str, Any]:
    contacts = official_contacts(persona)
    playbook = _BASE_PLAYBOOKS[args.symptom]
    steps = list(playbook["steps"])
    caveats = list(playbook["caveats"])

    client_note = _CLIENT_NOTES.get(args.client)
    if client_note:
        steps.append(client_note)

    os_note = _OS_NOTES.get(args.os)
    if os_note:
        caveats.append(os_note)

    return {
        "symptom": args.symptom,
        "os": args.os,
        "client": args.client,
        "title": playbook["title"],
        "likelyCauses": list(playbook["likelyCauses"]),
        "steps": steps,
        "caveats": caveats,
        "escalateHint": (
            f"If still stuck or you want optional 100,000đ one-time setup (~10 min): "
            f"Zalo {contacts.zalo} (VI) | Telegram {contacts.telegram} (EN) | {contacts.email}"
        ),
    }
