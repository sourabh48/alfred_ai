"""Bound client-controlled work before DRF decodes bodies or negotiates media."""
import codecs
import json

from django.conf import settings
from django.core.exceptions import BadRequest
from rest_framework.exceptions import NotAcceptable, ParseError
from rest_framework.negotiation import DefaultContentNegotiation
from rest_framework.parsers import JSONParser


NOT_AN_OBJECT = "Send a JSON object."


def json_object(request) -> dict:
    """The JSON object in a plain Django view's body; no body is an empty one. Anything else is the sender's mistake (400)."""
    try:
        data = json.loads(request.body or b"{}")
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise BadRequest(NOT_AN_OBJECT)
    return data


class TextJSONParser(JSONParser):
    def parse(self, stream, media_type=None, parser_context=None):
        encoding = (parser_context or {}).get("encoding", settings.DEFAULT_CHARSET)
        try:
            # Empty bytes.decode() can skip codec validation; inspect the codec itself.
            if not codecs.lookup(encoding)._is_text_encoding:
                raise LookupError()
        except (LookupError, TypeError):
            raise ParseError("JSON requires a supported text encoding.") from None
        data = super().parse(stream, media_type, parser_context)
        if not isinstance(data, dict):  # every API here reads named fields
            raise ParseError(NOT_AN_OBJECT)
        return data


class BoundedContentNegotiation(DefaultContentNegotiation):
    def get_accept_list(self, request):
        header = request.META.get("HTTP_ACCEPT", "*/*")
        if len(header) > 8192 or header.count(",") >= 64:
            raise NotAcceptable("Accept header exceeds supported negotiation limits.")
        return super().get_accept_list(request)
