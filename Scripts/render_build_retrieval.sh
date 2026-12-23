#!/usr/bin/env bash
# Opt-in Render build command for STARFISH_RETRIEVAL_MODE=shadow or serve: bash Scripts/render_build_retrieval.sh
# render.yaml keeps the light build, which is all that off needs. The service also needs HF_HOME=.models and
# HF_HUB_OFFLINE=1 at run time (docs/step-3.3-routing.md).
set -euo pipefail
cd "$(dirname "$0")/.."
# The CPU index matters: PyPI's Linux torch brings several GB of GPU libraries.
pip install -r requirements.txt -r requirements-retrieval.txt --extra-index-url https://download.pytorch.org/whl/cpu
# Inside the project folder, so the model ships with the build and no request ever downloads it.
export HF_HOME=.models PYTHONPATH=src
# The service exports offline mode at runtime and may pass it into the build.
# Permit a download in this process only, including on a clean build.
HF_HUB_OFFLINE=0 TRANSFORMERS_OFFLINE=0 python -c "from shopping_assistant.retrieval import load_model; load_model()"
# Fail the build, not a shopper's request, if the model cannot load without the network.
HF_HUB_OFFLINE=1 python -c "
from shopping_assistant import retrieval
retrieval.ALLOW_DOWNLOAD = False
assert len(retrieval.encode(['warm up'])[0]) == retrieval.DIMS
print('Model packaged and loads offline.')"
