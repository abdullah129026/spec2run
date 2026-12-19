import pytest

from app.services import slots

BOOKSTORE = {
    "openapi": "3.0.0",
    "info": {"title": "Bookstore", "version": "1.0.0"},
    "paths": {
        "/books": {"get": {"responses": {"200": {"description": "ok"}}}},
        "/authors": {"get": {"responses": {"200": {"description": "ok"}}}},
    },
    "components": {
        "schemas": {
            "Book": {
                "type": "object",
                "required": ["title"],
                "properties": {
                    "id": {"type": "integer"},
                    "title": {"type": "string"},
                    "pages": {"type": "integer"},
                    "price": {"type": "number"},
                    "in_print": {"type": "boolean"},
                    "tags": {"type": "array", "items": {"type": "string"}},
                    "published_at": {"type": "string", "format": "date-time"},
                    "author_id": {"type": "integer"},
                    "shelf_id": {"type": "integer"},
                },
            },
            "Author": {
                "type": "object",
                "required": ["name"],
                "properties": {
                    "id": {"type": "integer"},
                    "name": {"type": "string"},
                },
            },
        },
    },
}


def test_entities_extracted():
    out = slots.slots_from_spec(BOOKSTORE)
    by_name = {e["name"]: e for e in out["entities"]}
    assert set(by_name) == {"Book", "Author"}
    assert by_name["Book"]["plural"] == "books"
    assert by_name["Book"]["singular"] == "book"
    assert out["auth"] is False


def test_field_types_mapped():
    book = {e["name"]: e for e in slots.slots_from_spec(BOOKSTORE)["entities"]}["Book"]
    cols = {f["name"]: f for f in book["fields"]}
    assert cols["title"]["py"] == "str" and cols["title"]["col"] == "String"
    assert cols["title"]["required"] is True and cols["title"]["fk"] is None
    assert cols["title"]["annotation"] == "str"
    assert cols["pages"]["annotation"] == "Optional[int] = None"
    assert cols["pages"]["col"] == "Integer" and cols["pages"]["py"] == "int"
    assert cols["price"]["col"] == "Float"
    assert cols["in_print"]["col"] == "Boolean"
    assert cols["tags"]["col"] == "JSON" and cols["tags"]["py"] == "Any"
    assert cols["published_at"]["col"] == "DateTime"
    assert cols["pages"]["required"] is False
    # id is never part of the create payload
    assert [f["name"] for f in book["create_fields"]] == [
        "title", "pages", "price", "in_print", "tags",
        "published_at", "author_id", "shelf_id",
    ]


def test_relation_from_id_suffix():
    book = {e["name"]: e for e in slots.slots_from_spec(BOOKSTORE)["entities"]}["Book"]
    cols = {f["name"]: f for f in book["fields"]}
    assert cols["author_id"]["fk"] == "authors"  # Author exists
    assert cols["shelf_id"]["fk"] is None  # no Shelf schema, no guessing


def test_plural_forms():
    assert slots._plural("Category") == "categories"
    assert slots._plural("Box") == "boxes"
    assert slots._plural("Order") == "orders"


def test_auth_from_option():
    out = slots.slots_from_spec(BOOKSTORE, {"auth": True})
    assert out["auth"] is True


def test_auth_from_bearer_scheme():
    spec = dict(BOOKSTORE)
    spec["components"] = {
        **BOOKSTORE["components"],
        "securitySchemes": {
            "bearerAuth": {"type": "http", "scheme": "bearer", "bearerFormat": "JWT"}
        },
    }
    spec["security"] = [{"bearerAuth": []}]
    assert slots.slots_from_spec(spec)["auth"] is True


def test_user_schema_skipped_when_auth():
    spec = dict(BOOKSTORE)
    spec["components"] = {
        **BOOKSTORE["components"],
        "schemas": {**BOOKSTORE["components"]["schemas"],
                    "User": {"type": "object", "properties": {"email": {"type": "string"}}}},
    }
    names = [e["name"] for e in slots.slots_from_spec(spec, {"auth": True})["entities"]]
    assert "User" not in names
    names = [e["name"] for e in slots.slots_from_spec(spec)["entities"]]
    assert "User" in names  # kept when auth is off; template renders it plain


def test_bad_schema_name_rejected():
    spec = dict(BOOKSTORE, components={"schemas": {"123nope": {"type": "object"}}})
    with pytest.raises(ValueError, match="schema"):
        slots.slots_from_spec(spec)


def test_bad_field_name_rejected():
    spec = dict(BOOKSTORE, components={"schemas": {
        "Book": {"type": "object", "properties": {"not a name": {"type": "string"}}}}})
    with pytest.raises(ValueError, match="field"):
        slots.slots_from_spec(spec)


def test_non_string_schema_and_field_names_rejected():
    # YAML keys need not be strings: `123:` under schemas parses as an int
    # key, which used to crash slot filling with TypeError instead of the
    # ValueError every caller expects (the router maps it to 422).
    spec = dict(BOOKSTORE, components={"schemas": {123: {"type": "object"}}})
    with pytest.raises(ValueError, match="schema"):
        slots.slots_from_spec(spec)
    spec = dict(BOOKSTORE, components={"schemas": {
        "Book": {"type": "object", "properties": {5: {"type": "string"}}}}})
    with pytest.raises(ValueError, match="field"):
        slots.slots_from_spec(spec)


def test_non_dict_spec_rejected():
    with pytest.raises(ValueError):
        slots.slots_from_spec(["nope"])


@pytest.mark.parametrize("schema", [
    {"type": "object", "properties": ["title"]},
    {"type": "object", "properties": "title"},
    {"type": "object", "properties": {"title": {"type": "string"}}, "required": 123},
    {"type": "object", "properties": {"title": {"type": "string"}}, "required": "title"},
])
def test_malformed_schema_shape_rejected(schema):
    # The validator never inspects schema internals, so these used to reach
    # slot filling and crash with AttributeError/TypeError (a 500 on
    # /generate/code) instead of a clean ValueError (a 422).
    spec = dict(BOOKSTORE, components={"schemas": {"Book": schema}})
    with pytest.raises(ValueError):
        slots.slots_from_spec(spec)


@pytest.mark.parametrize("spec", [
    dict(BOOKSTORE, components="not-an-object"),
    dict(BOOKSTORE, components={"schemas": ["Book"]}),
    dict(BOOKSTORE, components={"schemas": {}, "securitySchemes": "bearer"}),
    dict(BOOKSTORE, info="not-an-object"),
])
def test_malformed_top_level_shape_rejected(spec):
    # Same pattern as the schema-shape test above: these used to reach
    # slot filling and crash with AttributeError (a 500) instead of the
    # ValueError every caller expects (the router maps it to 422).
    with pytest.raises(ValueError):
        slots.slots_from_spec(spec)


CONSTRAINED = {
    "openapi": "3.0.0",
    "info": {"title": "Shop", "version": "1.0.0"},
    "paths": {"/products": {"get": {"responses": {"200": {"description": "ok"}}}}},
    "components": {"schemas": {"Product": {
        "type": "object",
        "required": ["sku", "status", "price"],
        "properties": {
            "id": {"type": "integer"},
            "sku": {"type": "string", "unique": True,
                    "minLength": 3, "maxLength": 12},
            "status": {"type": "string",
                       "enum": ["draft", "live", "archived"]},
            "price": {"type": "number", "minimum": 0, "maximum": 10000},
            "stock": {"type": "integer", "minimum": 0},
        },
    }}},
}


def test_enum_and_constraints_carried_into_slots():
    product = slots.slots_from_spec(CONSTRAINED)["entities"][0]
    cols = {f["name"]: f for f in product["fields"]}
    assert cols["status"]["annotation"] == \
        "Literal['draft', 'live', 'archived']"
    assert cols["sku"]["unique"] is True
    assert "min_length=3" in cols["sku"]["annotation"]
    assert "max_length=12" in cols["sku"]["annotation"]
    assert cols["sku"]["col"] == "String(12)"
    assert "ge=0" in cols["price"]["annotation"]
    assert "le=10000" in cols["price"]["annotation"]
    assert cols["stock"]["annotation"].startswith("Optional[")
    assert "ge=0" in cols["stock"]["annotation"]
    checks = " ".join(product["checks"])
    assert "price >= 0" in checks and "price <= 10000" in checks
    assert "stock >= 0" in checks


def test_malformed_constraints_raise_value_error():
    import copy
    for mutate in (
        lambda p: p.update(enum=[]),
        lambda p: p.update(enum=[{"x": 1}]),
        lambda p: p.update(minimum=10, maximum=1),
        lambda p: p.update(minLength=-1),
        lambda p: p.update(minLength=5, maxLength=2),
        lambda p: p.update(minimum="zero"),
    ):
        spec = copy.deepcopy(CONSTRAINED)
        mutate(spec["components"]["schemas"]["Product"]
               ["properties"]["price"])
        with pytest.raises(ValueError):
            slots.slots_from_spec(spec)


LIBRARY = {
    "openapi": "3.0.0",
    "info": {"title": "Library", "version": "1.0.0"},
    "paths": {"/books": {"get": {"responses": {"200": {"description": "ok"}}}}},
    "components": {"schemas": {
        "Book": {
            "type": "object",
            "required": ["title"],
            "properties": {
                "id": {"type": "integer"},
                "title": {"type": "string"},
                "tags": {"type": "array",
                         "items": {"$ref": "#/components/schemas/Tag"}},
            },
        },
        "Tag": {
            "type": "object",
            "required": ["name"],
            "properties": {
                "id": {"type": "integer"},
                "name": {"type": "string"},
                "book_ids": {"type": "array", "items": {"type": "integer"}},
            },
        },
    }},
}


def test_many_to_many_slots_and_association():
    out = slots.slots_from_spec(LIBRARY)
    book, tag = out["entities"]
    assert book["m2m"][0]["attr"] == "tags"
    assert book["m2m"][0]["payload"] == "tag_ids"
    assert tag["m2m"][0]["attr"] == "books"
    # Both sides declare it; still one association table.
    assert len(out["associations"]) == 1
    assoc = out["associations"][0]
    assert assoc["table"] == "books_tags"
    assert {assoc["left_col"], assoc["right_col"]} == {"book_id", "tag_id"}
    # Relation fields are not columns.
    assert [f["name"] for f in book["create_fields"]] == ["title"]


def test_many_to_many_bad_targets_raise():
    import copy
    spec = copy.deepcopy(LIBRARY)
    spec["components"]["schemas"]["Book"]["properties"]["tags"]["items"] = \
        {"$ref": "#/components/schemas/Book"}
    with pytest.raises(ValueError):
        slots.slots_from_spec(spec)
