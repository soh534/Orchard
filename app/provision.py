"""PROVISION (2026-09-09): the venv follows requirements.txt (pip itself kept current first), and a machine with an NVIDIA card gets the CUDA build of torch.
Called by launch.bat before the server starts - the same first-launch path that provisions the store, so whoever has the
repo can build the film and train the net with no machine-specific setup. Idempotent: a no-op once satisfied."""
import shutil
import subprocess
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "library"))
import env  # noqa: E402,F401                        # where this process stands: where its starter named it, else a session's own (env.stand_as)

ROOT = Path(__file__).resolve().parent.parent
CUDA_INDEX = "https://download.pytorch.org/whl/cu126"


def main():
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--upgrade", "pip"], check=False)
    req = ROOT / "requirements.txt"
    if req.exists():
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-r", str(req)], check=False)
    if shutil.which("nvidia-smi"):
        try:
            import torch
            has_cuda = torch.version.cuda is not None
        except Exception:
            has_cuda = False
        if not has_cuda:                                   # PyPI's Windows torch is CPU-only: the CUDA build comes from PyTorch's own index
            print("provision: NVIDIA card found, installing the CUDA build of torch", flush=True)
            subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--upgrade", "--force-reinstall", "--no-deps", "torch", "--index-url", CUDA_INDEX], check=False)
    try:
        import torch
        print(f"provision: torch {torch.__version__} · device {'cuda' if torch.cuda.is_available() else 'cpu'}", flush=True)
    except Exception as e:
        print(f"provision: torch unavailable ({e})", flush=True)
    try:                                                   # THE TRADER'S BROWSER (2026-09-25): Playwright's Chromium does the gateway's daily login headless (app/gateway.py); idempotent, ~150 MB once
        subprocess.run([sys.executable, "-m", "playwright", "install", "chromium"], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        print("provision: playwright chromium ready", flush=True)
    except Exception as e:
        print(f"provision: playwright unavailable ({e})", flush=True)


if __name__ == "__main__":
    main()
