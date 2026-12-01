"""indexed_attribute_text inlines the key so an expression index matches it."""

import pytest
from sqlalchemy.dialects import postgresql

from rhesis.backend.app import models
from rhesis.backend.app.constants import ENDPOINT_ID_SPAN_ATTRIBUTE
from rhesis.backend.app.crud.span_sql import indexed_attribute_text


@pytest.mark.unit
def test_the_key_is_inline_not_a_parameter():
    expression = indexed_attribute_text(models.Trace.attributes, ENDPOINT_ID_SPAN_ATTRIBUTE)
    compiled = expression.compile(dialect=postgresql.dialect())

    assert str(compiled) == "trace.attributes ->> 'endpoint.id'"
    assert compiled.params == {}


@pytest.mark.unit
@pytest.mark.parametrize("key", ["it's", "a' OR '1'='1", "", "a b"])
def test_a_key_that_could_end_the_literal_is_refused(key):
    with pytest.raises(ValueError):
        indexed_attribute_text(models.Trace.attributes, key)
