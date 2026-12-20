import glob
import os
import stat
import sys


def load_env(env_file: str = ".env", override: bool = False):
    """Load key=value pairs from a .env file into os.environ."""
    if not os.path.exists(env_file):
        return
    with open(env_file, "r", encoding="utf-8") as file:
        for line in file:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip()

            if (value.startswith("'") and value.endswith("'")) or (
                value.startswith('"') and value.endswith('"')
            ):
                value = value[1:-1]

            value = os.path.expandvars(value)
            if override or key not in os.environ:
                os.environ[key] = value


def ensure_wayland_display(force_refresh: bool = False) -> str | None:
    """Ensure WAYLAND_DISPLAY environment variable points to a valid, active Wayland socket.

    If missing or pointing to a non-existent socket, discover the newest active
    Wayland socket in XDG_RUNTIME_DIR.
    """
    if not sys.platform.startswith("linux"):
        return os.environ.get("WAYLAND_DISPLAY")

    uid = os.getuid()
    runtime_dir = os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{uid}")
    wayland_display = os.environ.get("WAYLAND_DISPLAY")

    if (
        not force_refresh
        and wayland_display
        and os.path.exists(os.path.join(runtime_dir, wayland_display))
    ):
        return wayland_display

    valid_sockets: list[tuple[float, str]] = []
    for entry in glob.glob(os.path.join(runtime_dir, "wayland-[0-9]*")):
        if entry.endswith(".lock") or entry.endswith(".lock~"):
            continue
        try:
            st = os.stat(entry)
            if stat.S_ISSOCK(st.st_mode):
                valid_sockets.append((st.st_mtime, os.path.basename(entry)))
        except OSError:
            continue

    if valid_sockets:
        valid_sockets.sort(reverse=True)
        newest_socket = valid_sockets[0][1]
        os.environ["WAYLAND_DISPLAY"] = newest_socket
        return newest_socket

    return wayland_display


def setup_linux_env():
    """Setup Linux GUI, Wayland, X11, and audio environment variables."""
    if not sys.platform.startswith("linux"):
        return

    uid = os.getuid()
    print(f"Setting up Linux environment for UID: {uid}")

    # Set XDG_RUNTIME_DIR if missing
    if "XDG_RUNTIME_DIR" not in os.environ:
        os.environ["XDG_RUNTIME_DIR"] = f"/run/user/{uid}"
        print(f"Set default XDG_RUNTIME_DIR to: {os.environ['XDG_RUNTIME_DIR']}")

    runtime_dir = os.environ["XDG_RUNTIME_DIR"]

    # Set default DISPLAY if missing
    if "DISPLAY" not in os.environ:
        os.environ["DISPLAY"] = ":0"
        print(f"Set default DISPLAY to: {os.environ['DISPLAY']}")

    # Find and set WAYLAND_DISPLAY if missing or invalid
    detected_wayland = ensure_wayland_display()
    if detected_wayland and os.path.exists(os.path.join(runtime_dir, detected_wayland)):
        print(f"Set WAYLAND_DISPLAY to: {detected_wayland}")
    else:
        print("Warning: Could not find valid WAYLAND_DISPLAY socket.")

    # Fix ALSA/Pipewire plugin path for Homebrew Python/Alsa-lib
    if "ALSA_PLUGIN_DIR" not in os.environ:
        plugin_paths = [
            "/usr/lib64/alsa-lib",
            "/usr/lib/x86_64-linux-gnu/alsa-lib",
            "/usr/lib/alsa-lib",
        ]
        for path in plugin_paths:
            if os.path.exists(path):
                os.environ["ALSA_PLUGIN_DIR"] = path
                print(f"Set ALSA_PLUGIN_DIR to: {path}")
                break

    # Find and set XAUTHORITY if missing or invalid
    xauth = os.environ.get("XAUTHORITY")
    if not xauth or not os.path.exists(xauth):
        xauth_files = sorted(
            glob.glob(os.path.join(runtime_dir, "xauth_*")),
            key=os.path.getmtime,
            reverse=True,
        )
        if xauth_files:
            os.environ["XAUTHORITY"] = xauth_files[0]
            print(f"Found and set XAUTHORITY to: {os.environ['XAUTHORITY']}")
        elif os.path.exists(os.path.expanduser("~/.Xauthority")):
            os.environ["XAUTHORITY"] = os.path.expanduser("~/.Xauthority")
            print(f"Set XAUTHORITY to: {os.environ['XAUTHORITY']}")
        else:
            print("Warning: Could not find XAUTHORITY file.")
    else:
        print(f"Using existing XAUTHORITY: {xauth}")
