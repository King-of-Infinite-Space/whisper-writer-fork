import os
import sys
import subprocess

# Ensure src is accessible
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "src"))

from env_utils import load_env, setup_linux_env

# Run setup before importing anything else that might trigger ALSA
setup_linux_env()

print("Starting WhisperWriter...")

# Load environment variables from .env
load_env()

# Run the main script
# We use os.environ to pass the updated environment to the subprocess
subprocess.run([sys.executable, os.path.join("src", "main.py")], env=os.environ)
