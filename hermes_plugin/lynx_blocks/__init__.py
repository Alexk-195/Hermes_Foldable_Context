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


def _load_hooks_module():
    """Import hooks.py next to this file (the engine module has put the plugin directory on ``sys.path`` if needed)."""
    if __package__:
        from . import hooks
        return hooks
    import hooks
    return hooks


def register(ctx):
    """Register the engine and the cleanup-notice hooks.

    Hermes calls this twice with different contexts. The context-engine loader (``context.engine: lynx_blocks``) passes a
    collector: ``register_context_engine`` works, ``register_hook`` does nothing and there is no ``llm``. The general plugin
    system (``plugins.enabled: [lynx_blocks]``, needs ``plugin.yaml``) passes the real context: ``ctx.llm`` exists and the
    hooks fire. The engine that agents use comes from the first path; it finds the second one's ``ctx.llm`` through
    ``get_plugin_context_engine()`` (``LynxBlocksEngine.llm_handle``).
    """
    ctx.register_context_engine(_load_engine_module().LynxBlocksEngine(llm=getattr(ctx, "llm", None)))
    hooks = _load_hooks_module().make_hooks()
    ctx.register_hook("pre_llm_call", hooks.pre_llm_call)
    ctx.register_hook("transform_tool_result", hooks.transform_tool_result)
    ctx.register_hook("transform_llm_output", hooks.transform_llm_output)
