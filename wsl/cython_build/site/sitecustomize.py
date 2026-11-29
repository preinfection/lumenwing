"""Test processes only (PYTHONPATH=<this folder>): activates macrun's compiled kernel modules when LUMENWING_CYTHON_DIR is set."""
import os, sys
if os.environ.get('LUMENWING_CYTHON_DIR'):
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..'))
    import arm64_cython
    arm64_cython.activate()
    sys.path.pop(0)
