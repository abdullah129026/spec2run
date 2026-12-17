"""Entity/field/relation slot filling from an OpenAPI document.

The LLM drafts the spec; everything below is deterministic. Template
authors get plain dicts and never touch OpenAPI.
"""

import re

# OpenAPI type -> SQLAlchemy column type. Format "date-time" is special-cased.
COLUMN_TYPES = {
    "string": "String",
    "integer": "Integer",
    "number": "Float",
    "boolean": "Boolean",
    "array": "JSON",
    "object": "JSON",
}
PY_TYPES = {
    "String": "str",
    "Integer": "int",
    "Float": "float",
    "Boolean": "bool",
    "JSON": "Any",
    "DateTime": "datetime",
}
IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*$")


def _plural(name: str) -> str:
    lower = name.lower()
    if lower.endswith(("s", "x", "z", "ch", "sh")):
        return lower + "es"
    if lower.endswith("y") and len(lower) > 1 and lower[-2] not in "aeiou":
        return lower[:-1] + "ies"
    return lower + "s"
    # ponytail: naive inflection, right for the nouns specs use; revisit if a corpus shows misses


def _check_ident(value: str, what: str) -> str:
    # YAML keys need not be strings (a schema named `123:` parses as an
    # int), and re.match on a non-string raises TypeError, not the
    # ValueError every caller of this module expects (the router maps it
    # to 422; eval catches only ValueError/RuntimeError).
    if not isinstance(value, str) or not IDENT.match(value):
        raise ValueError(f"spec uses unsupported {what} name: {value!r}")
    return value


def _class_name(schema_name: str) -> str:
    _check_ident(schema_name, "schema")
    return schema_name[0].upper() + schema_name[1:]


def _auth_requested(spec: dict, options: dict | None) -> bool:
    """True when the user asked for auth or the spec declares a bearer scheme."""
    if (options or {}).get("auth"):
        return True
    components = spec.get("components") or {}
    if not isinstance(components, dict):
        raise ValueError("'components' must be an object")
    schemes = components.get("securitySchemes") or {}
    if not isinstance(schemes, dict):
        raise ValueError("'components.securitySchemes' must be an object")
    for scheme in schemes.values():
        if not isinstance(scheme, dict):
            continue
        if scheme.get("type") == "http" and scheme.get("scheme") == "bearer":
            return True
        if scheme.get("type") == "apiKey":  # pragma: no cover - specgen never emits this
            return True
    return bool(spec.get("security"))


def _number(value, what: str):
    """A finite int/float constraint bound, or ValueError.

    bool is an int subclass and True is never a bound the spec meant;
    NaN/inf would render as bare names in generated code.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"spec constraint {what} must be a number: {value!r}")
    if value != value or value in (float("inf"), float("-inf")):
        raise ValueError(f"spec constraint {what} must be finite: {value!r}")
    return value


def _constraints(name: str, prop: dict, otype: str):
    """(annotation suffix parts, checks) from enum/bounds/lengths.

    Malformed constraints raise ValueError (the router maps it to
    422): a constraint the generator cannot carry must fail loudly,
    never silently drop, or the generated service would accept values
    the spec forbids.
    """
    parts, checks = [], []
    if otype not in ("integer", "number") and (
            "minimum" in prop or "maximum" in prop):
        raise ValueError(f"field {name!r} numeric bounds on a {otype} field")
    if otype != "string" and ("minLength" in prop or "maxLength" in prop):
        raise ValueError(f"field {name!r} length bounds on a {otype} field")
    if otype in ("integer", "number"):
        lo = _number(prop["minimum"], "minimum") if "minimum" in prop else None
        hi = _number(prop["maximum"], "maximum") if "maximum" in prop else None
        if lo is not None and hi is not None and lo > hi:
            raise ValueError(f"field {name!r} minimum exceeds maximum")
        if lo is not None:
            parts.append(f"ge={lo!r}")
            checks.append(f"{name} >= {lo!r}")
        if hi is not None:
            parts.append(f"le={hi!r}")
            checks.append(f"{name} <= {hi!r}")
    if otype == "string":
        lo = prop.get("minLength")
        hi = prop.get("maxLength")
        for label, value in (("minLength", lo), ("maxLength", hi)):
            if value is not None and (
                    isinstance(value, bool) or not isinstance(value, int)
                    or value < 0):
                raise ValueError(
                    f"field {name!r} {label} must be a non-negative integer")
        if lo is not None and hi is not None and lo > hi:
            raise ValueError(f"field {name!r} minLength exceeds maxLength")
        if lo is not None:
            parts.append(f"min_length={lo}")
        if hi is not None:
            parts.append(f"max_length={hi}")
    return parts, checks


def _enum_annotation(name: str, prop: dict, otype: str):
    """Literal[...] for a scalar enum, or None when there is no enum."""
    if "enum" not in prop:
        return None
    values = prop["enum"]
    kinds = {"string": str, "integer": int, "number": (int, float),
             "boolean": bool}
    kind = kinds.get(otype)
    if (not isinstance(values, list) or not values or len(values) > 50
            or kind is None
            or any(not isinstance(v, kind) or (otype != "boolean"
                                               and isinstance(v, bool))
                   for v in values)
            or any(isinstance(v, str) and len(v) > 200 for v in values)):
        raise ValueError(f"field {name!r} enum must be 1-50 {otype} values")
    return "Literal[" + ", ".join(repr(v) for v in values) + "]"


def _field(name: str, prop: dict, required: set[str], plurals: dict[str, str]) -> dict:
    _check_ident(name, "field")
    prop = prop if isinstance(prop, dict) else {}
    otype = prop.get("type", "string")
    col = "DateTime" if prop.get("format") == "date-time" else COLUMN_TYPES.get(otype, "String")
    fk = None
    if name.endswith("_id") and otype == "integer":
        target = _class_name(name[:-3])
        if target in plurals:
            fk = plurals[target]
    py = PY_TYPES[col]
    req = name in required or name == "id"
    parts, checks = _constraints(name, prop, otype)
    enum = _enum_annotation(name, prop, otype)
    if enum is not None:
        base = enum
    elif parts:
        base = f"Annotated[{py}, Field({', '.join(parts)})]"
    else:
        base = py
    max_length = prop.get("maxLength") if otype == "string" else None
    if col == "String" and isinstance(max_length, int) and max_length > 0:
        col = f"String({max_length})"
    return {
        "name": name,
        "py": py,
        "annotation": base if req else f"Optional[{base}] = None",
        "col": col,
        "required": req,
        "fk": fk,
        "unique": prop.get("unique") is True,
        "checks": checks,
    }


def slots_from_spec(spec: dict, options: dict | None = None) -> dict:
    """Fill template slots from a validated OpenAPI document.

    Returns {"info", "entities", "auth"}. Entities carry name/plural/singular
    plus typed fields (enum/bounds/lengths/unique carried as
    constraints); relations come from `<entity>_id` integer fields.
    Raises ValueError on names that are not valid Python identifiers.
    """
    if not isinstance(spec, dict):
        raise ValueError("spec must be an object")
    # Same rule as the schema shapes below: a malformed top level must fail
    # here as ValueError (the router maps it to 422), not as AttributeError
    # from .get()/.items() or a template crash on a non-dict info (a 500).
    info = spec.get("info") or {}
    if not isinstance(info, dict):
        raise ValueError("'info' must be an object")
    components = spec.get("components") or {}
    if not isinstance(components, dict):
        raise ValueError("'components' must be an object")
    schemas = components.get("schemas") or {}
    if not isinstance(schemas, dict):
        raise ValueError("'components.schemas' must be an object")
    auth = _auth_requested(spec, options)

    plurals = {_class_name(n): _plural(_class_name(n)) for n in schemas if isinstance(n, str)}
    entities = []
    for schema_name, schema in schemas.items():
        cls = _class_name(schema_name)
        if auth and cls == "User":
            # the auth template owns the users table (username + password
            # hash); a spec-defined User would collide with it.
            continue
        schema = schema if isinstance(schema, dict) else {}
        # The validator never inspects schema internals, so a malformed
        # shape must fail here as ValueError (the router maps it to 422),
        # not as AttributeError/TypeError from .items()/set() (a 500).
        props = schema.get("properties")
        if props is None:
            props = {}
        elif not isinstance(props, dict):
            raise ValueError(f"schema {schema_name!r} 'properties' must be an object")
        required_raw = schema.get("required")
        if required_raw is None:
            required_raw = []
        elif not isinstance(required_raw, list) or not all(
            isinstance(r, str) for r in required_raw
        ):
            raise ValueError(f"schema {schema_name!r} 'required' must be a list of strings")
        required = set(required_raw)
        fields = [_field(n, p, required, plurals) for n, p in props.items()]
        create_fields = [f for f in fields if f["name"] != "id"]
        entities.append({
            "name": cls,
            "plural": plurals[cls],
            "singular": cls.lower(),
            "fields": fields,
            "create_fields": create_fields,
            "checks": [c for f in create_fields for c in f["checks"]],
        })
    return {"info": info, "entities": entities, "auth": auth}
