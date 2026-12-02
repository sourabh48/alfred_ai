"""ASSIST2-011: POST a photo (raw JPEG, PNG or WebP body) with the question in X-Alfred-Question; nothing is stored."""
from urllib.parse import unquote

from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from rest_framework.parsers import BaseParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from ..services import image_questions
from ..services.local_embeddings import EmbeddingUnavailable


class ImageParser(BaseParser):
    media_type = "image/*"

    def parse(self, stream, media_type=None, parser_context=None):
        # Bounded read: the 256 KB form-body limit does not apply to this raw upload.
        return stream.read(image_questions.MAX_BYTES + 1)


@method_decorator(never_cache, name="dispatch")
class ImageQuestionAPI(APIView):
    permission_classes = [IsAuthenticated]
    parser_classes = [ImageParser]

    def post(self, request):
        if int(request.META.get("CONTENT_LENGTH") or 0) > image_questions.MAX_BYTES:
            return Response({"detail": "Photos are limited to 8 MB."}, status=413)
        try:
            question = unquote(request.META.get("HTTP_X_ALFRED_QUESTION", ""), errors="strict")
        except UnicodeDecodeError:
            return Response({"detail": "Ask the question again."}, status=400)
        try:
            data = request.data if isinstance(request.data, bytes) else b""
            return Response(image_questions.answer(request.user, data, question))
        except image_questions.ImageQuestionError as error:
            return Response({"detail": str(error)}, status=413 if "8 MB" in str(error) else 400)
        except EmbeddingUnavailable as error:
            return Response({"detail": str(error) if "image" in str(error) or "photo" in str(error)
                             else "The local AI on this PC is not answering. Nothing was sent anywhere else."}, status=503)
