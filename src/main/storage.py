"""Armazenamento privado das fotos utilizadas pelo reconhecimento facial."""
from django.conf import settings
from django.core.files.storage import FileSystemStorage
from django.utils.deconstruct import deconstructible


@deconstructible
class FotosEventoStorage(FileSystemStorage):
    """Guarda originais na pasta indexada sem publicá-los via MEDIA_URL."""

    def __init__(self, location=None):
        super().__init__(location=location or settings.FOTOS_EVENTO_DIR)
