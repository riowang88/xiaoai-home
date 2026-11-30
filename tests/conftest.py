"""Stub the upstream modules our code imports, so it tests without them."""

import logging
import pathlib
import sys
import types

ROOT = pathlib.Path(__file__).resolve().parents[1]


def _module(name, **attrs):
    mod = types.ModuleType(name)
    mod.__path__ = []  # make it a package so submodules can hang off it
    for k, v in attrs.items():
        setattr(mod, k, v)
    sys.modules[name] = mod
    return mod


class _Logger:
    def bind(self, **_):
        return logging.getLogger("test")


# xiaozhi-esp32-server
_module("config")
_module("config.logger", setup_logging=lambda: _Logger())
_module("core")
_module("core.providers")
_module("core.providers.llm")
_module("core.providers.llm.base", LLMProviderBase=object)
_module("core.utils")
_module("core.utils.util", check_model_key=lambda *_: None)

# open-xiaoai bridge
_module("xiaozhi")
_module("xiaozhi.ref", get_speaker=lambda: None)

sys.path.insert(0, str(ROOT / "server" / "providers"))
sys.path.insert(0, str(ROOT / "bridge"))
