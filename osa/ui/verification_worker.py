"""Run model verification without sharing Qt objects with the worker."""

import logging
from threading import Thread

from osa.verification.runner import verify_model

_LOGGER = logging.getLogger(__name__)


class VerificationWorker(Thread):
    def __init__(self, model, member_names: tuple[str, ...] | None = None, *, formed_method="MRD") -> None:
        super().__init__(name="osa-verification")
        self.model = model
        self.member_names = member_names
        self.formed_method = formed_method
        self.payload: dict | None = None
        self.error: str | None = None

    def run(self) -> None:
        try:
            self.payload = verify_model(self.model, self.member_names, formed_method=self.formed_method)
        except Exception as error:
            _LOGGER.exception("Falha na verificação do modelo.")
            self.error = str(error) or "erro inesperado durante as verificações"
