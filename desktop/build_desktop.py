"""Build a Yoraito tool's Windows installer. The same file for every tool; it reads tool.json next to it.

    python desktop/build_desktop.py            (from the tool's repository root, with its Python environment)

Steps:
  1. build the tool's web frontend, if tool.json "build.frontend" names one;
  2. package the Python backend as a one-folder PyInstaller build (desktop/stage/backend/<id>-backend/);
  3. write THIRD-PARTY-NOTICES.txt with packaging/third_party_notices.py, if "build.noticesPackage" is set;
  4. package Electron and the backend into an NSIS installer with electron-builder (config made from tool.json);
  5. write the installer's SHA-256 checksum and short release notes.

Results land in <repository>/release/. Nothing is uploaded or published. Needs Node.js and npm, and a Python with the
tool's dependencies and PyInstaller (see docs/DESKTOP.md).
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

DESKTOP = Path(__file__).resolve().parent
ROOT = DESKTOP.parent
STAGE = DESKTOP / "stage"
RELEASE = ROOT / "release"
NPM = "npm.cmd" if sys.platform == "win32" else "npm"
NPX = "npx.cmd" if sys.platform == "win32" else "npx"

# Modules the MCP Python SDK loads dynamically. A frozen stdio server needs them
# named explicitly or PyInstaller leaves them out and the server fails at startup.
MCP_HIDDEN_IMPORTS = [
    "mcp.server.mcpserver",
    "mcp.server.mcpserver.exceptions",
    "mcp.server.auth.provider",
    "mcp.server.auth.settings",
    "mcp.server.auth.middleware.auth_context",
    "mcp.server.transport_security",
    "mcp.server.stdio",
    "mcp.types",
    "anyio",
]

# Only packs that depend on yoraito-core get these. Recon is deliberately core-free.
YORAITO_CORE_HIDDEN_IMPORTS = [
    "yoraito_core.mcp.audit",
    "yoraito_core.mcp.boundary",
    "yoraito_core.mcp.daemon",
    "yoraito_core.mcp.server",
    "yoraito_core.mcp.values",
    "yoraito_core.paths",
]


def load_tool() -> dict:
    tool = json.loads((DESKTOP / "tool.json").read_text(encoding="utf-8"))
    for key in ("name", "id", "appId", "version"):
        if not tool.get(key):
            sys.exit(f'tool.json: "{key}" is required')
    if tool["appId"] == "ai.yoraito.example" and tool["id"] != "yoraito-example":
        sys.exit('tool.json: set "appId" to this tool\'s own id (e.g. "ai.yoraito.recon"); every tool needs its own')
    mcp = tool.get("mcp")
    if mcp:
        for key in ("name", "module"):
            if not mcp.get(key):
                sys.exit(f'tool.json: "mcp.{key}" is required when "mcp" is set')
    return tool


def run(cmd: list[str], cwd: Path, **kw) -> None:
    print(f"\n> {' '.join(cmd)}   (in {cwd})", flush=True)
    subprocess.run(cmd, cwd=str(cwd), check=True, **kw)


def build_frontend(tool: dict) -> None:
    frontend = (tool.get("build") or {}).get("frontend")
    if not frontend:
        print("No frontend to build (tool.json build.frontend is empty).")
        return
    web = ROOT / frontend["dir"]
    for command in frontend.get("commands") or [["npm", "ci"], ["npm", "run", "build"]]:
        command = [NPM if command[0] == "npm" else command[0], *command[1:]]
        run(command, web)


def build_backend(tool: dict) -> None:
    try:
        import PyInstaller  # noqa: F401
    except ImportError:
        sys.exit("PyInstaller is missing in this Python. See docs/DESKTOP.md (build setup).")
    build = tool.get("build") or {}
    name = f"{tool['id']}-backend"
    out = STAGE / "backend"
    work = STAGE / "_pyinstaller"
    shutil.rmtree(out, ignore_errors=True)
    shutil.rmtree(work, ignore_errors=True)
    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--name", name,
        "--onedir", "--noconsole", "--noconfirm", "--clean",
        "--distpath", str(out), "--workpath", str(work), "--specpath", str(work),
        # tool.json travels with the backend: desktop_entry.py reads its "backend" settings at start.
        "--add-data", f"{DESKTOP / 'tool.json'}{os.pathsep}.",
        "--icon", str(DESKTOP / "assets" / "icon.ico"),
        # Build and test tools that live in the build environment; the app never imports them.
        "--exclude-module", "pytest", "--exclude-module", "_pytest", "--exclude-module", "setuptools",
        "--exclude-module", "pip",
    ]
    for path in build.get("pythonPaths") or []:
        cmd += ["--paths", str(ROOT / path)]
    for source, destination in build.get("addData") or []:
        cmd += ["--add-data", f"{ROOT / source}{os.pathsep}{destination}"]
    for module in build.get("hiddenImports") or []:
        cmd += ["--hidden-import", module]
    for package in build.get("collectSubmodules") or []:
        cmd += ["--collect-submodules", package]
    cmd.append(str(DESKTOP / "desktop_entry.py"))
    run(cmd, ROOT)
    exe = out / name / (f"{name}.exe" if sys.platform == "win32" else name)
    if not exe.exists():
        sys.exit(f"The backend was not built: {exe} is missing.")


def build_mcp(tool: dict) -> Path | None:
    """Build the pack's standalone stdio MCP server as a console folder.

    One file, so a client can point at a stable path (``resources/mcp/<name>.exe``)
    without a folder of libraries. The server uses explicit stdin/stdout streams
    (``yoraito_core.mcp.serve_stdio``) so the one-file launcher answers interactive
    MCP. The app and the Claude suite keep their own copies; this is the copy a
    normal desktop install can hand to YoraitoWork or any MCP client.
    """
    mcp = tool.get("mcp")
    if not mcp:
        print("No MCP server to build (tool.json has no \"mcp\" section).")
        return None
    try:
        import PyInstaller  # noqa: F401
    except ImportError:
        sys.exit("PyInstaller is missing in this Python. See docs/DESKTOP.md (build setup).")

    build = tool.get("build") or {}
    name = mcp["name"]
    module = mcp["module"]
    package = module.rsplit(".", 1)[0]
    out = STAGE / "mcp"
    work = STAGE / "_pyinstaller_mcp"
    out.mkdir(parents=True, exist_ok=True)
    for stale in (out / f"{name}.exe", out / name):
        if stale.is_dir():
            shutil.rmtree(stale, ignore_errors=True)
        elif stale.exists():
            stale.unlink()
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True, exist_ok=True)

    entry = work / f"{name}-entry.py"
    entry.write_text(
        '"""Generated by build_desktop.py: starts the pack MCP server over stdio."""\n'
        f"from {module} import main\n\n"
        'if __name__ == "__main__":\n'
        "    raise SystemExit(main())\n",
        encoding="utf-8",
    )

    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--name", name,
        "--onefile", "--console", "--noconfirm", "--clean",
        "--distpath", str(out), "--workpath", str(work), "--specpath", str(work),
        # Never ship the app's web server, desktop shim or test tools in the MCP binary.
        "--exclude-module", "pytest", "--exclude-module", "_pytest",
        "--exclude-module", "setuptools", "--exclude-module", "pip",
        "--exclude-module", "tkinter",
        "--exclude-module", f"{package}.web",
        "--exclude-module", f"{package}.daemon",
        "--exclude-module", f"{package}.desktop_entry",
    ]
    for path in build.get("pythonPaths") or []:
        cmd += ["--paths", str(ROOT / path)]
    for source, destination in mcp.get("addData") or []:
        cmd += ["--add-data", f"{ROOT / source}{os.pathsep}{destination}"]
    hidden = [*MCP_HIDDEN_IMPORTS, *(mcp.get("hiddenImports") or [])]
    core_data: list[str] = []
    if importlib.util.find_spec("yoraito_core") is not None:
        hidden += YORAITO_CORE_HIDDEN_IMPORTS
        core_data = ["--collect-data", "yoraito_core"]
    for module in hidden:
        cmd += ["--hidden-import", module]
    if mcp.get("collectSubmodules", True):
        # The pack's tools import feature modules inside function bodies; PyInstaller
        # cannot see those, and a missing one only fails when that tool is called.
        # Expenses turns this off: its MCP server talks to the daemon and does not
        # need the OCR stack, which would otherwise double the installer.
        cmd += ["--collect-submodules", package]
    cmd += ["--collect-data", package, *core_data]

    # Tax and Recon keep their workflow skill beside the source checkout, not in the package.
    skill = ROOT / "skills" / f"{tool['id']}.md"
    if skill.is_file():
        cmd += ["--add-data", f"{skill}{os.pathsep}{package}/skills"]

    cmd.append(str(entry))
    run(cmd, ROOT)

    exe = out / (f"{name}.exe" if sys.platform == "win32" else name)
    if not exe.exists():
        sys.exit(f"The MCP server was not built: {exe} is missing.")
    smoke_mcp(exe)
    return exe


def smoke_mcp(exe: Path) -> None:
    """Start the frozen server, complete the MCP handshake and list its tools.

    The handshake is interactive: initialize, wait for the result, send
    notifications/initialized, then tools/list. Pipelining all three at once
    works for most servers but not all, and a build that cannot answer these
    two requests is not a usable MCP server even if PyInstaller made a file.
    """
    import json
    import queue
    import subprocess
    import threading
    import time

    proc = subprocess.Popen(
        [str(exe)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
    )
    lines: queue.Queue[str] = queue.Queue()
    errors: list[str] = []

    def read_stdout() -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            lines.put(line)

    def read_stderr() -> None:
        assert proc.stderr is not None
        for line in proc.stderr:
            errors.append(line.rstrip())
            if len(errors) > 80:
                errors.pop(0)

    threading.Thread(target=read_stdout, daemon=True).start()
    threading.Thread(target=read_stderr, daemon=True).start()

    def send(message: dict) -> None:
        assert proc.stdin is not None
        proc.stdin.write(json.dumps(message) + "\n")
        proc.stdin.flush()

    def response(message_id: int, timeout: float = 120) -> dict | None:
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            try:
                line = lines.get(timeout=remaining)
            except queue.Empty:
                return None
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                message = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(message, dict) and message.get("id") == message_id:
                return message

    try:
        send({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "yoraito-build-smoke", "version": "1"},
            },
        })
        if response(1) is None:
            sys.exit(f"The MCP server did not answer initialize: {exe}\n{chr(10).join(errors[-20:])}")

        send({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})
        send({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        listed = response(2)
        if listed is None or "result" not in listed:
            sys.exit(f"The MCP server did not answer tools/list: {exe}\n{chr(10).join(errors[-20:])}")
        tools = listed["result"].get("tools") or []
        if not tools:
            sys.exit(f"The MCP server returned no tools: {exe}")
        print(f"MCP smoke test passed: {len(tools)} tools from {exe.name}.")
    finally:
        try:
            if proc.stdin:
                proc.stdin.close()
        except OSError:
            pass
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)


def write_notices(tool: dict) -> Path | None:
    package = (tool.get("build") or {}).get("noticesPackage")
    script = ROOT / "packaging" / "third_party_notices.py"
    if not package:
        print("No third-party notices (tool.json build.noticesPackage is empty).")
        return None
    if not script.exists():
        sys.exit(f"{script} is missing: copy packaging/ from the yoraito-desktop template.")
    out = STAGE / "THIRD-PARTY-NOTICES.txt"
    run([sys.executable, str(script), str(out), "--package", package, "--title", tool["name"], "--electron"], ROOT)
    return out


def builder_config(tool: dict, notices: Path | None) -> Path:
    """electron-builder's settings, made from tool.json, so there is no second place to keep in step."""
    backend = f"{tool['id']}-backend"
    resources = [{"from": f"stage/backend/{backend}", "to": f"backend/{backend}"}]
    mcp = tool.get("mcp")
    if mcp:
        mcp_name = f"{mcp['name']}.exe" if sys.platform == "win32" else mcp["name"]
        resources.append({"from": f"stage/mcp/{mcp_name}", "to": f"mcp/{mcp_name}"})
    if notices:
        resources.append({"from": "stage/THIRD-PARTY-NOTICES.txt", "to": "THIRD-PARTY-NOTICES.txt"})
    config = {
        "appId": tool["appId"],
        "productName": tool["name"],
        "directories": {"output": str(RELEASE), "buildResources": "assets"},
        "files": ["main.js", "preload.js", "loading.html", "tool.json", "assets/**", "package.json"],
        "extraResources": resources,
        "extraMetadata": {"name": tool["id"], "version": tool["version"], "description": tool.get("description", "")},
        "asar": True,
        "win": {"target": [{"target": "nsis", "arch": ["x64"]}], "icon": "assets/icon.ico"},
        "nsis": {
            "oneClick": False,
            "perMachine": False,  # installs for the current user: no administrator rights needed
            "allowToChangeInstallationDirectory": True,
            "artifactName": f"{tool['id']}-setup-${{version}}.${{ext}}",
            "deleteAppDataOnUninstall": False,  # the user's data in ~/.yoraito stays
        },
    }
    path = STAGE / "electron-builder.json"
    path.write_text(json.dumps(config, indent=2), encoding="utf-8")
    return path


def build_installer(tool: dict, notices: Path | None) -> Path:
    if not (DESKTOP / "node_modules" / "electron-builder").exists():
        run([NPM, "ci"], DESKTOP)
    shutil.rmtree(RELEASE, ignore_errors=True)
    config = builder_config(tool, notices)
    run([NPX, "electron-builder", "--config", str(config), "--win", "nsis", "--x64", "--publish", "never"], DESKTOP)
    installer = RELEASE / f"{tool['id']}-setup-{tool['version']}.exe"
    if not installer.exists():
        sys.exit(f"The installer was not created: {installer} is missing.")
    return installer


def publish_mcp_asset(mcp_exe: Path | None, notices: Path | None = None) -> Path | None:
    """Put the MCP server and its notices beside the installer, so they download without the app."""
    if not mcp_exe:
        return None
    target = RELEASE / mcp_exe.name
    shutil.copy2(mcp_exe, target)
    if notices and notices.is_file():
        shutil.copy2(notices, RELEASE / "THIRD-PARTY-NOTICES.txt")
    return target


def write_checksum(installer: Path) -> str:
    digest = hashlib.sha256()
    with installer.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            digest.update(block)
    value = digest.hexdigest()
    (RELEASE / f"{installer.name}.sha256").write_text(f"{value} *{installer.name}\n", encoding="ascii")
    return value


def write_release_notes(
    tool: dict,
    installer: Path,
    checksum: str,
    mcp_asset: Path | None,
    mcp_checksum: str | None,
) -> None:
    size = installer.stat().st_size
    mcp = tool.get("mcp") or {}
    notices_line = "* Third-party notices: `THIRD-PARTY-NOTICES.txt`.\n" if (RELEASE / "THIRD-PARTY-NOTICES.txt").is_file() else ""
    mcp_line = ""
    if mcp_asset and mcp_checksum:
        mcp_size = mcp_asset.stat().st_size
        mcp_line = (
            f"* MCP server: `{mcp_asset.name}` ({mcp_size:,} bytes, {mcp_size / (1024 * 1024):.0f} MB), "
            f"also installed at `resources/mcp/{mcp_asset.name}`.\n"
            f"  SHA-256: `{mcp_checksum}`. Add it as a local stdio MCP server in YoraitoWork or any MCP client.\n"
            f"  It reads and writes only `%USERPROFILE%\\.yoraito\\{tool['id']}\\`.\n"
        )
    (RELEASE / "RELEASE_NOTES.md").write_text(
        f"""# {tool['name']} {tool['version']} for Windows

{tool.get('description', '')}

* Installer: `{installer.name}` ({size:,} bytes, {size / (1024 * 1024):.0f} MB), Windows 10/11, 64-bit
* SHA-256: `{checksum}`. Check it in PowerShell: `Get-FileHash .\\{installer.name} -Algorithm SHA256`
{mcp_line}{notices_line}* AI is optional and off unless configured: open **AI settings** in the app to choose a local Ollama model, an OpenAI-compatible server or Anthropic. No API call is made until you save a provider.
* Installs for the current user; no administrator rights needed.
* Data: `%USERPROFILE%\\.yoraito\\{tool['id']}\\` (or `%YORAITO_HOME%\\{tool['id']}\\`). Uninstalling keeps it.
* If the installer isn't code-signed yet, Windows SmartScreen shows "Windows protected your PC": click
  **More info**, then **Run anyway**.
""",
        encoding="utf-8",
    )


def main() -> None:
    ap = argparse.ArgumentParser(description="Build a Yoraito tool's Windows installer from desktop/tool.json.")
    ap.add_argument("--skip-frontend", action="store_true", help="reuse the already built web frontend")
    ap.add_argument("--skip-backend", action="store_true", help="reuse the already built backend (desktop/stage)")
    ap.add_argument("--skip-mcp", action="store_true", help="reuse the already built MCP server (desktop/stage)")
    ap.add_argument("--mcp-only", action="store_true", help="build and smoke-test only the MCP server")
    args = ap.parse_args()
    tool = load_tool()
    if args.mcp_only:
        STAGE.mkdir(exist_ok=True)
        mcp_exe = build_mcp(tool)
        if mcp_exe:
            print("\nMCP server:", mcp_exe)
            print("Size      :", f"{mcp_exe.stat().st_size:,} bytes")
        return
    if not (DESKTOP / "assets" / "icon.ico").exists():
        sys.exit("desktop/assets/icon.ico is missing: run desktop/make_icon.py, or add the tool's icon.")
    STAGE.mkdir(exist_ok=True)
    if not args.skip_frontend:
        build_frontend(tool)
    if not args.skip_backend:
        build_backend(tool)
    mcp_exe = None
    if not args.skip_mcp:
        mcp_exe = build_mcp(tool)
    notices = write_notices(tool)
    installer = build_installer(tool, notices)
    mcp_asset = publish_mcp_asset(mcp_exe, notices)
    checksum = write_checksum(installer)
    mcp_checksum = write_checksum(mcp_asset) if mcp_asset else None
    write_release_notes(tool, installer, checksum, mcp_asset, mcp_checksum)
    print("\nInstaller:", installer)
    print("Size     :", f"{installer.stat().st_size:,} bytes")
    print("SHA-256  :", checksum)
    if mcp_asset and mcp_checksum:
        print("MCP      :", mcp_asset)
        print("MCP size :", f"{mcp_asset.stat().st_size:,} bytes")
        print("MCP hash :", mcp_checksum)


if __name__ == "__main__":
    main()
