import requests

from ..asr_base.ASRStep import ASRStep
from utils.settings import get_setting
addr_sensevoice = get_setting("asr", "addr_sensevoice")


class SenceVoiceCaller:
    def __init__(self, logger):
        self.logger = logger
        pass

    def call(self, audio_file):
        try:
            response = requests.post(
                addr_sensevoice + "/asr", files={"file": audio_file}
            )
            text = response.json()["text"]
            lang = response.json()["lang"]
            return text, lang
        except Exception as e:
            self.logger.error(f"Error in SenceVoiceCaller: {e}")
            return "error"


class SenseVoiceStep(ASRStep):
    def custom_init(self):
        self.asr_caller = SenceVoiceCaller(self.logger)
