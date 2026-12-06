"""Bind module functions to the entry-script namespace.

The program shares one set of globals. Results widgets are found with
globals(), and a source run stores county files beside DataGrabber.py
because __file__ is that script. Rebinding keeps both of those true.
"""
import types

_OURS = "grabber."
_SKIP_CLASS = {"__dict__", "__weakref__", "__module__"}


def _rehome_function(fn, dest):
    new = types.FunctionType(
        fn.__code__,
        dest,
        fn.__name__,
        fn.__defaults__,
        fn.__closure__,
    )
    new.__kwdefaults__ = fn.__kwdefaults__
    new.__qualname__ = fn.__qualname__
    new.__module__ = fn.__module__
    new.__doc__ = fn.__doc__
    try:
        notes = fn.__annotations__
    except Exception:
        notes = None
    if notes:
        try:
            new.__annotations__ = dict(notes)
        except Exception:
            pass
    for key, value in fn.__dict__.items():
        new.__dict__[key] = value
    return new


def _rehome_member(value, dest):
    if isinstance(value, types.FunctionType):
        return _rehome_function(value, dest)
    if isinstance(value, staticmethod):
        return staticmethod(_rehome_function(value.__func__, dest))
    if isinstance(value, classmethod):
        return classmethod(_rehome_function(value.__func__, dest))
    if isinstance(value, property):
        return property(
            _rehome_function(value.fget, dest) if isinstance(value.fget, types.FunctionType) else value.fget,
            _rehome_function(value.fset, dest) if isinstance(value.fset, types.FunctionType) else value.fset,
            _rehome_function(value.fdel, dest) if isinstance(value.fdel, types.FunctionType) else value.fdel,
            value.__doc__,
        )
    return value


def _rehome_class(cls, dest, mapping):
    if cls in mapping:
        return mapping[cls]
    module = getattr(cls, "__module__", "")
    if not module.startswith(_OURS):
        return cls
    bases = tuple(
        _rehome_class(base, dest, mapping)
        if getattr(base, "__module__", "").startswith(_OURS) else base
        for base in cls.__bases__
    )
    namespace = {}
    for key, value in cls.__dict__.items():
        if key in _SKIP_CLASS:
            continue
        namespace[key] = _rehome_member(value, dest)
    try:
        new = type(cls)(cls.__name__, bases, namespace)
    except TypeError:
        for key in list(namespace):
            if key.startswith("__") and key != "__doc__":
                namespace.pop(key, None)
        new = type(cls)(cls.__name__, bases, namespace)
    new.__module__ = cls.__module__
    new.__qualname__ = cls.__qualname__
    mapping[cls] = new
    dest[cls.__name__] = new
    return new


def install(dest, modules):
    classes = []
    for module in modules:
        for name, value in vars(module).items():
            if name.startswith("__"):
                continue
            if isinstance(value, types.ModuleType):
                continue
            if isinstance(value, type) and getattr(value, "__module__", "").startswith(_OURS):
                classes.append(value)
                continue
            if (
                isinstance(value, types.FunctionType)
                and getattr(value, "__module__", "").startswith(_OURS)
            ):
                dest[name] = _rehome_function(value, dest)
                continue
            if name in dest:
                continue
            dest[name] = value
    mapping = {}
    for cls in classes:
        _rehome_class(cls, dest, mapping)
