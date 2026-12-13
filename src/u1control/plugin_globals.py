"""plugin.py's own globals, for the modules split out of it (plugin_bridge, plugin_agent, plugin_scripts).

Those modules were cut out of plugin.py only to keep every file well under Orca Cloud's 150 kB review limit. They read
and write every plugin name through `P`, a view of plugin.py's globals, so they behave exactly as when they lived
there: a name the plugin rebinds at run time (or a test replaces) is the one they see. plugin.py sets `current` right
before it imports each of them, and imports a fresh copy on every load of the plugin.
"""

import builtins


class Globals:
    """Attribute access to a module's globals dict; names it lacks fall back to the builtins, as in the module."""

    __slots__ = ("_g",)

    def __init__(self, namespace):
        object.__setattr__(self, "_g", namespace)

    def __getattr__(self, name):
        namespace = object.__getattribute__(self, "_g")
        if name in namespace:
            return namespace[name]
        try:
            return getattr(builtins, name)
        except AttributeError:
            raise AttributeError(name) from None

    def __setattr__(self, name, value):
        self._g[name] = value


current = None
