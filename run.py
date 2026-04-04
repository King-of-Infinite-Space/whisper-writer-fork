import os
import sys
import glob
import subprocess


def setup_linux_env():
    uid = os.getuid()
    print(f"Setting up Linux environment for UID: {uid}")

    # Set default DISPLAY if missing
    if "DISPLAY" not in os.environ:
        os.environ["DISPLAY"] = ":0"
        print(f"Set default DISPLAY to: {os.environ['DISPLAY']}")

    # Set XDG_RUNTIME_DIR if missing
    if "XDG_RUNTIME_DIR" not in os.environ:
        os.environ["XDG_RUNTIME_DIR"] = f"/run/user/{uid}"
        print(f"Set default XDG_RUNTIME_DIR to: {os.environ['XDG_RUNTIME_DIR']}")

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
        runtime_dir = os.environ["XDG_RUNTIME_DIR"]
        # Try to find the most recent xauth file in the runtime directory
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


# Run setup before importing anything else that might trigger ALSA
setup_linux_env()


def load_env(env_file=".env"):
    if os.path.exists(env_file):
        with open(env_file, "r") as file:
            for line in file:
                line = line.strip()
                if line and not line.startswith("#"):
                    key, value = line.split("=", 1)
                    key = key.strip()
                    value = value.strip()

                    # Remove quotes if present
                    if (value.startswith("'") and value.endswith("'")) or (
                        value.startswith('"') and value.endswith('"')
                    ):
                        value = value[1:-1]

                    # Expand environment variables in the value
                    value = os.path.expandvars(value)

                    os.environ[key] = value


print("Starting WhisperWriter...")

# Setup GUI/Audio environment for background processes
setup_linux_env()

# Load environment variables from .env
load_env()

# Run the main script
# We use os.environ to pass the updated environment to the subprocess
subprocess.run([sys.executable, os.path.join("src", "main.py")], env=os.environ)
