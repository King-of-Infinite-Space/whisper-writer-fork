import os
import sys
import subprocess

# Ensure src is accessible
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "src"))

from env_utils import setup_linux_env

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
