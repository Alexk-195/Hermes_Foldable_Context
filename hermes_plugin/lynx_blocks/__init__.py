# @file_purpose Hermes plugin entry: register(ctx) registers the lynx_blocks context engine
# @keywords lynx_blocks register_context_engine plugin entry point LynxBlocksEngine
"""lynx_blocks plugin entry point.

Hermes imports this package from ``$HERMES_HOME/plugins/lynx_blocks`` (a symlink to this directory)
under a synthetic namespace, so the engine is imported by file path, not by absolute package name.
"""
import importlib.util
import sys
from pathlib import Path


def _load_engine_module():
    """Import engine.py next to this file (works with and without a package context)."""
    if __package__:
        from . import engine
        return engine
    path = Path(__file__).with_name("engine.py")
    sys.path.insert(0, str(path.parent))  # sibling modules are imported as top-level modules in this case
    spec = importlib.util.spec_from_file_location("lynx_blocks_engine", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def register(ctx):
    """Register the engine with the plugin context."""
    ctx.register_context_engine(_load_engine_module().LynxBlocksEngine())
